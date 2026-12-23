'''One FLUX 3 Image Klein submission per mandatory V2 generation attempt.'''
from __future__ import annotations

import io
import json
import logging
import math
import re
from time import monotonic, sleep
from typing import Any
from urllib.parse import parse_qs, urlsplit

import requests
from PIL import Image


MODEL = 'flux-3-image-klein'
logger = logging.getLogger(__name__)
_ENDPOINT = f'https://api.bfl.ai/v1/{MODEL}'
_SIZE = (1536, 1024)
_MAX_SECONDS = 90
_MAX_JSON = 256 * 1024
_MAX_BYTES = 10 * 1024 * 1024
_PENDING = {'Pending', 'Reasoning', 'Generating'}
_MODERATED = {'Request Moderated', 'Content Moderated'}


class FluxFailure(RuntimeError):
    '''Expose only a bounded reason to the publisher, never provider text or URLs.'''

    def __init__(self, reason: str) -> None:
        '''Keep the internal failure code separate from the HTTP exception.'''
        self.reason = reason
        super().__init__(reason)


def rescue_order(enabled: bool, api_key: str) -> tuple[str, ...]:
    '''Preserve the existing mandatory fallback chain without a configured key.'''
    return ('flux', 'grok', 'openai') if enabled and api_key else ('grok', 'openai')


def _checked_url(url: Any, task_id: str | None = None) -> str:
    '''Constrain authenticated polling and signed downloads to separate BFL hosts.'''
    if not isinstance(url, str) or not url.isascii() or re.search(r'[\s\\\x00-\x1f\x7f]', url):
        raise FluxFailure('invalid_url')
    parts = urlsplit(url)
    service = 'api' if task_id is not None else 'delivery'
    if (parts.scheme != 'https' or parts.fragment or not parts.path.startswith('/')
            or not re.fullmatch(service + r'(?:[.-][a-z0-9][a-z0-9-]{0,62})?\.bfl\.ai', parts.netloc)):
        raise FluxFailure('invalid_url')
    if task_id is not None and (
        parts.path != '/v1/get_result' or parse_qs(parts.query, keep_blank_values=True).get('id') != [task_id]
    ):
        raise FluxFailure('poll_identity')
    return url


def _remaining(deadline: float) -> float:
    '''Bound each connection and read by the remaining job budget.'''
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise FluxFailure('timeout')
    return min(15.0, seconds)


def _read(response: requests.Response, limit: int, deadline: float) -> bytes:
    '''Reject redirects, oversized responses and late data before decoding.'''
    with response:
        if not 200 <= response.status_code < 300:
            raise FluxFailure(f'http_{response.status_code}')
        data = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            _remaining(deadline)
            if len(data) + len(chunk) > limit:
                raise FluxFailure('oversized_response')
            data.extend(chunk)
        return bytes(data)


def _get(client: requests.Session, url: str, deadline: float, headers: dict[str, str] | None = None) -> bytes:
    '''Retry one transient read on the same job. Never repeat a generation POST.'''
    def once() -> bytes:
        '''Keep delivery requests free of the API session credentials.'''
        if headers is None:
            client.cookies.clear()
        response = client.get(url, headers=headers, stream=True, allow_redirects=False, timeout=_remaining(deadline))
        return _read(response, _MAX_JSON if headers else _MAX_BYTES, deadline)

    try:
        return once()
    except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError):
        reason = 'network'
    except FluxFailure as exc:
        if exc.reason not in {'http_408', 'http_500', 'http_502', 'http_503', 'http_504'}:
            raise
        reason = exc.reason
    logger.info('[IMG] provider=flux retry_read=%s reason=%s', 'poll' if headers else 'delivery', reason)
    sleep(min(1.0, _remaining(deadline)))
    return once()


def _payload(raw: bytes) -> dict[str, Any]:
    '''Only accept compact JSON objects from the API.'''
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise FluxFailure('invalid_response')
    return value


def _validated_jpeg(raw: bytes) -> bytes:
    '''Check the requested dimensions before decoding, then remove provider metadata.'''
    with Image.open(io.BytesIO(raw), formats=('JPEG',)) as source:
        if source.size != _SIZE:
            raise FluxFailure('wrong_dimensions')
        output = io.BytesIO()
        source.convert('RGB').save(output, 'JPEG', quality=90, optimize=True)
        return output.getvalue()


def generate_hero(prompt: str, api_key: str) -> tuple[bytes, float | None]:
    '''Submit once, poll the assigned task and fetch one JPEG without the API key.'''
    if not api_key.strip() or not prompt.strip():
        raise FluxFailure('missing_input')
    deadline = monotonic() + _MAX_SECONDS
    headers = {'x-key': api_key, 'Accept': 'application/json'}
    payload = {'prompt': prompt, 'width': _SIZE[0], 'height': _SIZE[1], 'output_format': 'jpeg'}
    try:
        with requests.Session() as client:
            client.trust_env = False
            submission = client.post(
                _ENDPOINT, headers=headers, json=payload, stream=True,
                allow_redirects=False, timeout=_remaining(deadline),
            )
            submitted = _payload(_read(submission, _MAX_JSON, deadline))
            task_id = submitted.get('id')
            if not isinstance(task_id, str) or not task_id.strip():
                raise FluxFailure('missing_id')
            poll = _checked_url(submitted.get('polling_url'), task_id)
            while True:
                sleep(min(1.0, _remaining(deadline)))
                state = _payload(_get(client, poll, deadline, headers))
                status = state.get('status')
                if status in _MODERATED:
                    raise FluxFailure('moderated')
                if (status == 'Ready' or 'id' in state) and state.get('id') != task_id:
                    raise FluxFailure('poll_identity')
                if status in _PENDING:
                    continue
                if status != 'Ready' or not isinstance(state.get('result'), dict):
                    raise FluxFailure('task_failed')
                break
            cost = state.get('cost')
            credits = float(cost) if type(cost) in (int, float) and 0 <= cost < math.inf else None
            logger.info('[IMG] provider=flux model=%s status=ready reported_credits=%s',
                        MODEL, credits if credits is not None else 'unknown')
            sample = _checked_url(state['result'].get('sample'))
            raw = _get(client, sample, deadline)
        return _validated_jpeg(raw), credits
    except requests.Timeout:
        raise FluxFailure('timeout') from None
    except requests.RequestException:
        raise FluxFailure('network') from None
    except (ValueError, TypeError, OSError, Image.DecompressionBombError):
        raise FluxFailure('invalid_response') from None
