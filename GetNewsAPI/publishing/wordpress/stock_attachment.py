'''Read and verify an existing WordPress stock crop without modifying shared media.'''

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlsplit

import requests

from image_search.downloader import MAX_IMAGE_BYTES, inspect_image_bytes
from image_search.photo_description import normalize_photo_description

from . import client
from .media import validate_required_attribution


logger = logging.getLogger(__name__)
_CROP_SIZE = (1536, 1024)


def _trusted_upload(url: str, provider: str) -> bool:
    '''Accept only original V2 stock JPEGs in the configured site's uploads directory.'''
    target = urlsplit(client.API_BASE)
    source = urlsplit(url)
    default_port = 443 if target.scheme == 'https' else 80
    return (
        target.scheme in ('http', 'https') and source.scheme == target.scheme
        and source.hostname is not None and source.hostname == target.hostname
        and (source.port if source.port is not None else default_port) == (target.port or default_port)
        and source.username is None and source.password is None
        and not source.query and not source.fragment and not any(char.isspace() for char in url)
        and re.fullmatch(
            rf'/wp-content/uploads/(?:[\w-]+/)*{provider}-search-image(?:-\d+)?\.jpe?g',
            source.path, re.ASCII,
        ) is not None
    )


def _attachment_url(media_id: int, metadata: dict[str, Any]) -> str:
    '''Require the current attachment and credit to agree with the recorded publication.'''
    credit = metadata['attribution_text']
    validate_required_attribution(credit)
    # WordPress media.set_media_details stores the first 120 characters.
    alt = normalize_photo_description(metadata['photo_description'])[:120]
    provider = metadata['provider']
    if not alt or provider not in ('pexels', 'pixabay'):
        raise ValueError('missing_stock_evidence')
    response = client.session.get(
        f'{client.API_BASE}/wp-json/wp/v2/media/{media_id}',
        params={
            'context': 'edit',
            '_fields': 'id,status,type,mime_type,media_details,alt_text,caption,description,source_url',
        },
        timeout=client.WP_HTTP_TIMEOUT, allow_redirects=False,
    )
    if response.status_code != 200:
        raise ValueError('unavailable_attachment')
    data = response.json()
    details = data['media_details']
    if (
        type(data['id']) is not int or data['id'] != media_id
        or data['status'] != 'inherit' or data['type'] != 'attachment'
        or data['mime_type'] != 'image/jpeg' or (details['width'], details['height']) != _CROP_SIZE
        or data['alt_text'] != alt
        or data['caption']['raw'] != credit or data['description']['raw'] != credit
        or not _trusted_upload(data['source_url'], provider)
    ):
        raise ValueError('attachment_mismatch')
    return data['source_url']


def _read_crop(url: str) -> bytes:
    '''Read bounded image bytes without WordPress credentials, cookies or ambient netrc auth.'''
    with requests.Session() as public:
        public.trust_env = False
        with public.get(url, stream=True, allow_redirects=False, timeout=client.WP_HTTP_TIMEOUT) as response:
            if response.status_code != 200:
                raise ValueError('unavailable_crop')
            if int(response.headers.get('Content-Length', '0')) > MAX_IMAGE_BYTES:
                raise ValueError('oversized_crop')
            content = bytearray()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                if len(content) + len(chunk) > MAX_IMAGE_BYTES:
                    raise ValueError('oversized_crop')
                content.extend(chunk)
    return bytes(content)


def load_stock_attachment(media_id: int, metadata: dict[str, Any]) -> bytes | None:
    '''Return a verified, already prepared stock JPEG, or decline reuse on any read failure.'''
    if type(media_id) is not int or media_id <= 0:
        return None
    try:
        content = _read_crop(_attachment_url(media_id, metadata))
        crop = inspect_image_bytes(content)
        if crop.mime_type != 'image/jpeg' or (crop.width, crop.height) != _CROP_SIZE:
            raise ValueError('invalid_crop')
        if 'prepared_sha256' in metadata and crop.content_sha256 != metadata['prepared_sha256']:
            raise ValueError('changed_crop')
        return content
    except Exception as exc:
        # Network errors can include URLs, access credentials and raw response data.
        logger.warning(
            '[IMG-REUSE] attachment_unavailable media_id=%s error_type=%s',
            media_id, type(exc).__name__,
        )
        return None
