from __future__ import annotations

import logging
import time
from _thread import LockType
from dataclasses import dataclass, field
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

from config import (
    IMAGE_SEARCH_RESULTS_PER_QUERY,
    OPENVERSE_ACCESS_TOKEN,
    OPENVERSE_API_BASE_URL,
    OPENVERSE_CLIENT_ID,
    OPENVERSE_CLIENT_SECRET,
    OPENVERSE_ENABLED,
    OPENVERSE_HTTPS_PROXY,
    OPENVERSE_MIN_SCORE,
    OPENVERSE_PER_PAGE,
    OPENVERSE_TOKEN_URL,
)

from ..cache import CachedHttpClient
from ..commons_identity import commons_identity_conflict, normalize_commons_identity
from ..models import ImageCandidate
from ..provider import ImageSearchProvider, ProviderUnavailable


logger = logging.getLogger(__name__)
OPENVERSE_SEARCH_URL = "https://api.openverse.org/v1/images/"
IDENTIFICATION_HEADERS = {
    'User-Agent': 'CoinCourierGetNewsAPI/1.0 (+https://github.com/branislav94/coincourier-api)',
    'Accept': 'application/json',
}


@dataclass(frozen=True, repr=False)
class _Grant:
    '''One in-memory grant bound to its credentials and approved endpoints.'''

    scope: tuple[str, ...]
    token: str
    renew_at: float


@dataclass
class OpenverseCooldown:
    '''Per-worker request limits and a single short-lived OAuth grant.'''

    blocked_until: float = 0.0
    grant: _Grant | None = field(default=None, repr=False)
    lock: LockType = field(default_factory=Lock, repr=False)


def _validated_endpoint(value: str, *, proxy: bool = False) -> str:
    """Allow approved HTTP transport settings without URL-carried credentials."""
    try:
        normalized = value.strip()
        parsed = urlsplit(normalized)
        allowed_schemes = {"http", "https"} if proxy else {"https"}
        if (
            parsed.scheme not in allowed_schemes or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment
            or any(character.isspace() or ord(character) < 32 for character in normalized)
            or (proxy and parsed.path not in {"", "/"})
        ):
            raise ValueError
        parsed.port  # Validate the port without retaining its raw failure message.
        return normalized
    except Exception:
        raise ProviderUnavailable("openverse", "invalid_configuration") from None


def _authentication_failure(error: ProviderUnavailable) -> ProviderUnavailable:
    reason = (
        "authentication_failed"
        if error.reason == "http_error" and error.status_code in {400, 401, 403}
        else error.reason
    )
    return ProviderUnavailable(
        "openverse", reason, status_code=error.status_code,
        retry_exhausted=error.retry_exhausted, content_type=error.content_type,
        server_cloudflare=error.server_cloudflare, cf_ray_present=error.cf_ray_present,
        cf_challenge=error.cf_challenge,
    )


def _license_label(name: str, version: str) -> str:
    labels = {"cc-by": "CC BY", "cc0": "CC0", "pdm": "PDM"}
    label = labels.get(name, name.upper())
    return f"{label} {version}".strip()


def _known_creator(value: str) -> bool:
    return bool(value and value.strip().lower() not in {"unknown", "unknown creator", "n/a", "none"})


def _authoritative_attribution_is_complete(
    attribution: str,
    *,
    source_page: str,
    license_name: str,
    license_url: str,
) -> bool:
    normalized = attribution.lower().replace("-", " ")
    license_text = _license_label(license_name, "").lower().replace("-", " ")
    return bool(
        attribution
        and source_page in attribution
        and license_url in attribution
        and license_text in normalized
    )


def _fallback_attribution(
    *,
    title: str,
    creator: str,
    source_page: str,
    license_name: str,
    license_version: str,
    license_url: str,
) -> str:
    creator_text = f" by {creator}" if _known_creator(creator) else ""
    return (
        f"{title}{creator_text}. Source: {source_page}. "
        f"License: {_license_label(license_name, license_version)} ({license_url})"
    )


class OpenverseProvider(ImageSearchProvider):
    provider_name = "openverse"

    def __init__(
        self,
        *,
        client: CachedHttpClient | None = None,
        client_id: str | None = OPENVERSE_CLIENT_ID,
        client_secret: str | None = OPENVERSE_CLIENT_SECRET,
        api_base_url: str = OPENVERSE_API_BASE_URL,
        token_url: str = OPENVERSE_TOKEN_URL,
        https_proxy: str = OPENVERSE_HTTPS_PROXY,
        access_token: str | None = OPENVERSE_ACCESS_TOKEN,
        enabled: bool = OPENVERSE_ENABLED,
        identify: bool = True,
        cooldown: OpenverseCooldown | None = None,
        per_page: int = min(OPENVERSE_PER_PAGE, IMAGE_SEARCH_RESULTS_PER_QUERY),
        threshold: float = OPENVERSE_MIN_SCORE,
    ) -> None:
        self.client = client or CachedHttpClient()
        self._oauth_configured = bool(client_id or client_secret)
        self.client_id = (client_id or '').strip()
        self.client_secret = (client_secret or '').strip()
        self.enabled = enabled
        access_limit = 50 if access_token or client_id else 20
        self.per_page = max(1, min(per_page, IMAGE_SEARCH_RESULTS_PER_QUERY, access_limit))
        self._identification = dict(IDENTIFICATION_HEADERS) if identify else {}
        self._cooldown = cooldown or OpenverseCooldown()
        self.candidate_threshold = threshold
        self._configured_access_token = access_token
        self._reused_grant = False
        self._phase = 'oauth'
        self._authentication_failure: ProviderUnavailable | None = None
        self._configuration_failure: ProviderUnavailable | None = None
        self.api_base_url = ""
        self.token_url = ""
        self.search_url = ""
        # Explicit per-request values prevent ambient proxies from silently
        # changing the Openverse route. Never mutate an injected/shared session.
        self.request_proxies = {"http": "", "https": "", "all": ""}
        try:
            self.api_base_url = _validated_endpoint(api_base_url).rstrip("/") + "/"
            self.token_url = _validated_endpoint(token_url)
            self.search_url = self.api_base_url + "images/"
            if https_proxy:
                self.request_proxies["https"] = _validated_endpoint(https_proxy, proxy=True)
        except ProviderUnavailable as exc:
            self._configuration_failure = exc

    def _headers(self) -> dict[str, str]:
        '''Serialize acquisition across articles without sharing sessions or caching secrets on disk.'''
        if self._configuration_failure is not None:
            raise self._configuration_failure
        if self._authentication_failure is not None:
            raise self._authentication_failure
        self._phase = 'oauth'
        self._reused_grant = False
        if self._configured_access_token:
            return {'Authorization': 'Bearer ' + self._valid_token(self._configured_access_token)}
        if not self._oauth_configured:
            return {}
        if not self.client_id or not self.client_secret:
            raise ProviderUnavailable(self.provider_name, 'authentication_failed')
        scope = (self.client_id, self.client_secret, self.token_url, self.search_url, self.request_proxies['https'])
        with self._cooldown.lock:
            now = time.monotonic()
            if now < self._cooldown.blocked_until:
                raise ProviderUnavailable(self.provider_name, 'edge_access_denied')
            grant = self._cooldown.grant
            if grant and grant.scope == scope and grant.renew_at > now:
                self._reused_grant = True
            else:
                self._cooldown.grant = None
                grant = self._request_grant(scope, now)
                self._cooldown.grant = grant
            return {'Authorization': 'Bearer ' + grant.token}

    def _request_grant(self, scope: tuple[str, ...], now: float) -> _Grant:
        '''Renew before expiry. Limit reuse when a server omits its token lifetime.'''
        try:
            payload = self.client.post_json(
                self.provider_name,
                self.token_url,
                headers=self._identification,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "client_credentials",
                },
                proxies=self.request_proxies,
                classify_edge_denials=True,
                allow_redirects=False,
            )
            if "error" in payload or "errors" in payload:
                raise ProviderUnavailable(self.provider_name, "authentication_failed")
            token = self._valid_token(payload.get('access_token'))
            ttl = payload.get('expires_in', 300)
            if isinstance(ttl, str) and ttl.isascii() and ttl.isdigit() and len(ttl) <= 10:
                ttl = int(ttl)
            if type(ttl) is not int or ttl <= 0 or str(payload.get('token_type', 'Bearer')).lower() != 'bearer':
                raise ProviderUnavailable(self.provider_name, 'authentication_failed')
            lifetime = min(ttl, 86400)
            return _Grant(scope, token, now + lifetime - min(60, lifetime / 10))
        except ProviderUnavailable as exc:
            if exc.reason == 'edge_access_denied':
                self._cooldown.blocked_until = time.monotonic() + 120
                raise
            self._authentication_failure = _authentication_failure(exc)
            raise self._authentication_failure from None

    @staticmethod
    def _valid_token(value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ProviderUnavailable("openverse", "authentication_failed")
        token = value.strip()
        if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in token):
            raise ProviderUnavailable("openverse", "authentication_failed")
        return token

    def search(self, query: str) -> list[ImageCandidate]:
        '''Identify the client and keep an edge denial visible as a provider failure.'''
        if not self.enabled:
            return []
        if time.monotonic() < self._cooldown.blocked_until:
            logger.warning('[IMG-V2] provider=openverse edge_cooldown=true')
            raise ProviderUnavailable(self.provider_name, 'edge_access_denied')
        try:
            return self._search(query)
        except ProviderUnavailable as exc:
            if exc.reason == 'edge_access_denied' and exc.status_code is not None:
                self._cooldown.blocked_until = time.monotonic() + 120
                logger.warning('[IMG-V2] provider=openverse edge_cooldown_seconds=120 phase=%s cf_challenge=%s',
                               self._phase, exc.cf_challenge)
            raise

    def _search(self, query: str) -> list[ImageCandidate]:
        '''Retry only a stale, previously reused OAuth grant, once, on a search 401.'''
        for attempt in range(2):
            headers = self._headers()
            self._phase = 'search'
            try:
                return self._fetch(query, headers)
            except ProviderUnavailable as exc:
                if exc.reason != 'http_error' or exc.status_code != 401 or self._configured_access_token or not headers:
                    raise
                with self._cooldown.lock:
                    grant = self._cooldown.grant
                    if grant and headers.get('Authorization') == 'Bearer ' + grant.token:
                        self._cooldown.grant = None
                if attempt or not self._reused_grant:
                    self._authentication_failure = _authentication_failure(exc)
                    raise self._authentication_failure from None
                logger.info('[IMG-V2] provider=openverse phase=search status=401 oauth_refresh=true')
        raise ProviderUnavailable(self.provider_name, 'authentication_failed')

    @classmethod
    def _valid_search(cls, payload: dict[str, Any]) -> bool:
        '''An incomplete first page cannot confirm stock exhaustion.'''
        if not cls.valid_result_list(payload, 'results'):
            return False
        if 'result_count' not in payload:
            return True
        count = payload['result_count']
        results = payload['results']
        return type(count) is int and count >= len(results) and bool(results) == bool(count)

    def _fetch(self, query: str, headers: dict[str, str]) -> list[ImageCandidate]:
        '''Only a validated network result confirms connectivity to the search endpoint.'''
        data = self.client.get_json(
            self.provider_name,
            query,
            self.search_url,
            headers={**self._identification, **headers},
            params={
                "q": query,
                "page_size": self.per_page,
                "license": "cc0,pdm,by",
                "mature": "false",
            },
            payload_validator=self._valid_search,
            proxies=self.request_proxies,
            classify_edge_denials=True,
            allow_redirects=False,
        )
        candidates = self.normalize_results(data['results'], query)
        if getattr(self.client, 'last_cache_hit', None) is False:
            logger.info('[IMG-V2] provider=openverse search_complete=true authenticated=%s raw=%d normalized=%d',
                        bool(headers), len(data['results']), len(candidates))
        return candidates

    def normalize_candidate(self, raw: dict[str, Any], query: str, provider_rank: int) -> ImageCandidate | None:
        image_url = raw.get("url") or raw.get("thumbnail")
        source_page = str(raw.get("foreign_landing_url") or raw.get("detail_url") or "")
        if not image_url or not source_page:
            return None
        asset_id = str(raw.get("id") or raw.get("foreign_identifier") or "")
        source = str(raw.get("source") or raw.get("provider") or "openverse")
        foreign_id = str(raw.get("foreign_identifier") or "")
        creator = str(raw.get("creator") or "").strip()
        license_name = str(raw.get("license") or "").lower()
        if license_name == "by":
            license_name = "cc-by"
        license_version = str(raw.get("license_version") or "")
        license_url = str(raw.get("license_url") or "")
        raw_title = raw.get('title')
        title = str(raw_title or "Untitled work").strip()
        raw_attribution = str(raw.get("attribution") or "").strip()
        authoritative_complete = _authoritative_attribution_is_complete(
            raw_attribution,
            source_page=source_page,
            license_name=license_name,
            license_url=license_url,
        )
        can_generate_attribution = license_name in {"cc0", "pdm"} or _known_creator(creator)
        if authoritative_complete:
            attribution = raw_attribution
        elif can_generate_attribution and license_url:
            attribution = _fallback_attribution(
                title=title,
                creator=creator,
                source_page=source_page,
                license_name=license_name,
                license_version=license_version,
                license_url=license_url,
            )
        else:
            attribution = ""
        tags = raw.get("tags") or []
        tag_text = " ".join(
            str(tag.get("name") if isinstance(tag, dict) else tag)
            for tag in tags
        )
        metadata_text = " ".join(
            [title, creator, source, tag_text]
        )
        canonical_source = f"{source}:{foreign_id}" if foreign_id else source_page
        identity_values = (
            f"{self.provider_name}:{asset_id}", canonical_source, source_page,
            str(image_url), str(raw.get("thumbnail") or ""),
        )
        if commons_identity_conflict(*identity_values, source=source, foreign_identifier=foreign_id):
            return None
        commons_source, identity_aliases = normalize_commons_identity(
            *identity_values, source=source, foreign_identifier=foreign_id,
        )
        if commons_source:
            canonical_source = commons_source
        else:
            identity_aliases = []
        subject_parts = [raw_title.strip()] if isinstance(raw_title, str) and raw_title.strip() else []
        if isinstance(tags, list):
            for tag in tags:
                name = tag.get('name') if isinstance(tag, dict) else tag
                if isinstance(name, str) and name.strip():
                    subject_parts.append(name.strip())
        return ImageCandidate(
            provider=self.provider_name,
            asset_id=asset_id,
            image_url=str(image_url),
            thumbnail_url=str(raw.get("thumbnail") or ""),
            source_page_url=source_page,
            canonical_source=canonical_source,
            identity_aliases=identity_aliases,
            creator_name=creator,
            creator_url=str(raw.get("creator_url") or ""),
            license_name=license_name,
            license_version=license_version,
            license_url=license_url,
            attribution_text=attribution,
            width=raw.get("width"),
            height=raw.get("height"),
            query=query,
            provider_rank=provider_rank,
            provider_threshold=self.candidate_threshold,
            metadata={
                "metadata_text": metadata_text,
                "foreign_identifier": foreign_id,
                "source": source,
                "provider": raw.get("provider"),
                "title": title,
                "tags": tags,
                "attribution_authoritative": authoritative_complete,
                "attribution_complete": bool(authoritative_complete or (attribution and can_generate_attribution)),
            },
            subject_text=' '.join(subject_parts),
            photo_description=raw_title if isinstance(raw_title, str) else '',
        )
