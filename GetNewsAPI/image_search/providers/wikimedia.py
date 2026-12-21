from __future__ import annotations

import html
from html.parser import HTMLParser
import logging
import math
import re
from typing import Any
import unicodedata
from urllib.parse import parse_qsl, quote, urlsplit
from xml.etree import ElementTree

from config import IMAGE_SEARCH_RESULTS_PER_QUERY, WIKIMEDIA_ENABLED, WIKIMEDIA_MIN_SCORE, WIKIMEDIA_PER_PAGE

from ..cache import CachedHttpClient
from ..commons_identity import COMMONS_PAGE_HOSTS, commons_identities, commons_identity_conflict, normalize_commons_identity
from ..downloader import IMAGE_SEARCH_USER_AGENT, MAX_IMAGE_BYTES
from ..models import ImageCandidate
from ..photo_description import normalize_photo_description
from ..provider import ImageSearchProvider, ProviderUnavailable


WIKIMEDIA_SEARCH_URL = "https://commons.wikimedia.org/w/api.php"
WIKIMEDIA_USER_AGENT = IMAGE_SEARCH_USER_AGENT
logger = logging.getLogger(__name__)
# CirrusSearch signals timeouts as warnings even when it returns some pages.
# Treat those pages as incomplete until a fresh request succeeds.
_TRANSIENT_CODES = frozenset({
    'ratelimited', 'cirrussearch-backend-error', 'cirrussearch-too-busy-error',
    'cirrussearch-timed-out', 'search-error',
})
_SAFE_ERROR_CODES = _TRANSIENT_CODES | {
    'maxlag', 'badvalue', 'permissiondenied', 'readapidenied', 'badinteger',
    'nosrsearch', 'nogsrsearch', 'search-title-disabled', 'search-text-disabled',
    'cirrussearch-parse-error', 'cirrussearch-keyword-prefix-ns-mismatch',
}
EXTMETADATA_FIELDS = (
    "Artist|Credit|Attribution|AttributionRequired|LicenseShortName|LicenseUrl|UsageTerms|"
    "Copyrighted|NonFree|ObjectName|ImageDescription|Restrictions|DeletionReason"
)
SUPPORTED_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})
ORIGINAL_TRACKING_PARAMETERS = frozenset({"utm_source", "utm_campaign", "utm_content"})
_VERSIONS = r"(?:1\.0|2\.0|2\.5|3\.0|4\.0)"
_CC_BY_LABEL = re.compile(rf"(?:CC BY|Creative Commons Attribution) ({_VERSIONS})(?: International)?", re.I)
_URL_SUFFIX = r"(?:/(?:deed(?:\.[A-Za-z-]+)?|legalcode(?:\.[A-Za-z-]+)?))?/?"
FLICKR_PHOTO_URL = re.compile(r'https://(?:www\.)?flickr\.com/photos/[A-Za-z0-9][A-Za-z0-9_@.-]*/[1-9][0-9]*/?')
_CREDIT_OR_LINK = re.compile(
    r'[<>/@\\©]|&(?:#|\w+;)|\w\.\w|\b(?:credit\w*|attribut\w*|copyright\w*|courtesy|'
    r'licen[cs]\w*|permission\w*|rights?|link\w*|please|must|require\w*|only|terms|'
    r'no|not|use[ds]?|usage|commercial\w*|distribut\w*|reproduc\w*|modif\w*|mention\w*|'
    r'approv\w*|request\w*|payment|fee|embargo)\b',
    re.IGNORECASE,
)


class _MetadataText(HTMLParser):
    """Retain readable notices and safe links without retaining executable HTML."""

    def __init__(self, *, preserve_links: bool = True) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.suppressed = 0
        self.links: list[str] = []
        self.preserve_links = preserve_links

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.suppressed += 1
        if self.suppressed:
            return
        self.parts.append(" ")
        if tag == "a":
            href = str(dict(attrs).get("href") or "")
            if href.startswith("//"):
                href = "https:" + href
            try:
                url = urlsplit(href)
                valid = url.scheme in {"http", "https"} and bool(url.hostname) and not url.username and not url.password
            except ValueError:
                valid = False
            self.links.append(href if valid else "")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.suppressed = max(0, self.suppressed - 1)
            return
        if self.suppressed:
            return
        if tag == "a" and self.links:
            href = self.links.pop()
            if href and self.preserve_links:
                self.parts.append(f" ({href}) ")
        self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.suppressed:
            self.parts.append(data)


def _text(value: object, *, preserve_links: bool = True) -> str:
    parser = _MetadataText(preserve_links=preserve_links)
    parser.feed(str(value or ""))
    parser.close()
    return re.sub(r"\s+", " ", "".join(parser.parts)).strip()


def _metadata_value(metadata: dict[str, Any], key: str) -> str:
    value = metadata.get(key)
    return str(value.get("value") or "") if isinstance(value, dict) else ""


def _flickr_source_url(metadata: dict[str, Any], artist: str) -> str:
    '''Recognize a source-only photo URL. The Commons description can carry separate credit instructions.'''
    credit = _metadata_value(metadata, 'Credit').strip()
    if 'flickr.com/photos/' not in credit:
        return ''
    url = credit
    if credit.startswith('<a '):
        # Inspect the original href before the general metadata normalizer strips markup.
        if credit.count('<') != 2:
            return ''
        try:
            anchor = ElementTree.fromstring(credit)
        except (ElementTree.ParseError, UnicodeError):
            return ''
        url = (anchor.text or '').strip()
        if (anchor.tag != 'a' or len(anchor) or anchor.get('href') != url
                or set(anchor.attrib) - {'href', 'rel', 'class'}):
            return ''
    if not FLICKR_PHOTO_URL.fullmatch(url) or _metadata_value(metadata, 'Attribution').strip():
        return ''
    description = _metadata_value(metadata, 'ImageDescription').strip()
    if not description or len(description) > 4000 or _CREDIT_OR_LINK.search(description):
        return ''
    title = _metadata_value(metadata, 'ObjectName').strip().rstrip('.').casefold()
    description = description.rstrip('.').casefold()
    if not title:
        return ''
    if description == title:
        return url
    # Only a short scene qualifier (e.g. "in hand") and the creator's byline
    # may add words beyond the title. Never infer terms from arbitrary prose.
    scene, _, byline = description.rpartition('. ')
    if not scene.startswith(title):
        return ''
    qualifier = scene[len(title):]
    if qualifier and not re.fullmatch(r' (?:in|on) (?:an? |the )?[a-z]+', qualifier):
        return ''
    byline_pattern = r'(?:stock )?(?:photography|photograph|photo|image) by ' + re.escape(artist.casefold())
    if not re.fullmatch(byline_pattern, byline):
        return ''
    return url


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value or "")):
        return None
    result = int(str(value))
    return result if result > 0 else None


def _valid_original_url(value: str) -> bool:
    """Accept original Commons files and only the API's observed tracking keys."""
    try:
        parts = urlsplit(value)
        if re.search(r"%(?![0-9A-Fa-f]{2})", parts.query):
            return False
        query = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=True, errors="strict")
        return bool(
            parts.scheme in {"http", "https"} and parts.hostname == "upload.wikimedia.org"
            and not parts.username and not parts.password and parts.port in {None, 80, 443}
            and re.fullmatch(r"/wikipedia/commons/[0-9a-f]/[0-9a-f]{2}/[^/]+", parts.path)
            and all(key in ORIGINAL_TRACKING_PARAMETERS for key, _ in query)
            and not parts.fragment
        )
    except (ValueError, UnicodeDecodeError):
        return False


def _license_label(value: str) -> tuple[str, str] | None:
    label = re.sub(r"\s+", " ", value).strip()
    if label.lower() in {"cc0", "cc0 1.0", "cc0 1.0 universal", "creative commons cc0 1.0 universal"}:
        return "cc0", "1.0"
    if label.lower() in {"public domain", "public domain mark", "public domain mark 1.0", "pdm", "pdm 1.0"}:
        return "pdm", "1.0"
    if match := _CC_BY_LABEL.fullmatch(label):
        return "cc-by", match.group(1)
    return None


def _parse_license(label: str, url: str, usage_terms: str = "") -> tuple[str, str, str] | None:
    recognized = _license_label(label)
    if not recognized:
        return None
    if usage_terms and _license_label(usage_terms) != recognized:
        return None
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"https", "http"}
            or parsed.hostname not in {"creativecommons.org", "www.creativecommons.org"}
            or parsed.username or parsed.password or parsed.port not in {None, 80, 443}
            or parsed.query or parsed.fragment
        ):
            return None
    except ValueError:
        return None
    name, version = recognized
    path = {"cc0": "/publicdomain/zero/1.0", "pdm": "/publicdomain/mark/1.0"}.get(name)
    if name == "cc-by":
        path = f"/licenses/by/{version}"
    if not re.fullmatch(re.escape(str(path)) + _URL_SUFFIX, parsed.path):
        return None
    return name, version, f"https://creativecommons.org{path}/"


class WikimediaProvider(ImageSearchProvider):
    provider_name = "wikimedia"

    def __init__(
        self,
        *,
        client: CachedHttpClient | None = None,
        enabled: bool = WIKIMEDIA_ENABLED,
        per_page: int = min(WIKIMEDIA_PER_PAGE, IMAGE_SEARCH_RESULTS_PER_QUERY),
        threshold: float = WIKIMEDIA_MIN_SCORE,
    ) -> None:
        self.client = client or CachedHttpClient()
        self.enabled = enabled
        self.per_page = max(1, min(per_page, IMAGE_SEARCH_RESULTS_PER_QUERY, 50))
        self.candidate_threshold = threshold
        self.last_search_stats: dict[str, int] = {"raw": 0, "normalized": 0}
        self.last_search_rejections: dict[str, int] = {}

    @staticmethod
    def _api_error(data: dict[str, Any]) -> dict[str, Any] | None:
        '''Extract a single structured error from the raw or legacy MediaWiki contract.'''
        errors = data.get('errors')
        if 'error' in data and 'errors' in data:
            return None
        if isinstance(errors, list) and len(errors) == 1 and isinstance(errors[0], dict):
            return errors[0]
        error = data.get('error')
        return error if isinstance(error, dict) else None

    @classmethod
    def _payload_issue(cls, data: dict[str, Any]) -> str:
        '''Return a safe diagnostic, never API messages, titles or arbitrary upstream codes.'''
        if not isinstance(data, dict):
            return 'invalid_envelope'
        warnings = data.get('warnings', [])
        if not isinstance(warnings, list):
            return 'unexpected_warning'
        timed_out = False
        for item in warnings:
            code = item.get('code') if isinstance(item, dict) else None
            if code == 'cirrussearch-timed-out':
                timed_out = True
            elif code not in ('deprecation', 'deprecation-help'):
                return 'unexpected_warning'
        if 'error' in data or 'errors' in data:
            code = (cls._api_error(data) or {}).get('code')
            if isinstance(code, str) and code in _SAFE_ERROR_CODES:
                return code
            if isinstance(code, str) and code.startswith('internal_api_error_'):
                return 'internal_api_error'
            return 'api_error'
        if timed_out:
            return 'cirrussearch-timed-out'
        # An empty generator can omit query entirely or emit only searchinfo.
        # Never interpret a partial batch, ignored parameter, or malformed page list as exhaustion.
        complete = data.get('batchcomplete') is True or data.get('batchcomplete') == ''
        if 'batchcomplete' in data and not complete:
            return 'incomplete_batch'
        if 'query-continue' in data:
            return 'incomplete_batch'
        if 'continue' in data:
            # gsroffset advances to a new search page beyond our configured limit.
            # iicontinue indicates unfinished image metadata in the current batch.
            cursor = data['continue']
            if (not isinstance(cursor, dict) or set(cursor) - {'gsroffset', 'continue'}
                    or not _positive_int(cursor.get('gsroffset'))):
                return 'incomplete_batch'
            if 'continue' in cursor and (not isinstance(cursor['continue'], str) or not cursor['continue'].strip()):
                return 'incomplete_batch'
        if 'query' not in data:
            if complete and set(data) <= {'batchcomplete', 'warnings'}:
                return ''
            return 'missing_query'
        query = data['query']
        if not isinstance(query, dict):
            return 'invalid_query'
        pages = query.get('pages', [])
        if not isinstance(pages, list):
            return 'invalid_pages'
        if 'searchinfo' in query:
            info = query['searchinfo']
            hits = info.get('totalhits') if isinstance(info, dict) else None
            if type(hits) is not int or hits < 0 or bool(hits) != bool(pages):
                return 'invalid_hit_count'
            if not pages and info.get('approximate_totalhits'):
                return 'unconfirmed_empty'
        if not pages:
            if set(data) - {'query', 'batchcomplete', 'warnings'} or set(query) - {'pages', 'searchinfo'}:
                return 'incomplete_batch'
            if 'pages' in query or (complete and 'searchinfo' in query):
                return ''
            return 'missing_pages'
        for page in pages:
            if (
                not isinstance(page, dict)
                or page.get("ns") != 6 or not isinstance(page.get("title"), str)
                or not page["title"].startswith("File:")
            ):
                return 'invalid_file'
            # Deleted files can still be in the search index alongside valid files.
            if page.get('missing') is True and 'pageid' not in page and 'imageinfo' not in page:
                continue
            if 'missing' in page or not _positive_int(page.get('pageid')):
                return 'invalid_page_id'
            if "imageinfo" in page and (
                not isinstance(page["imageinfo"], list)
                or any(not isinstance(info, dict) for info in page["imageinfo"])
            ):
                return 'invalid_imageinfo'
        return ''

    @classmethod
    def _validate_payload(cls, data: dict[str, Any]) -> bool:
        '''Expose why a response was rejected while keeping the cache free of failures.'''
        issue = cls._payload_issue(data)
        if issue:
            logger.warning('[IMG-V2] provider=wikimedia payload_rejected=%s', issue)
        return not issue

    def _rejected(self, reason: str) -> None:
        self.last_search_rejections[reason] = self.last_search_rejections.get(reason, 0) + 1

    @classmethod
    def _payload_retry_delay(cls, data: dict[str, Any]) -> float | None:
        '''Share the HTTP retry limit and Retry-After policy for temporary API failures.'''
        issue = cls._payload_issue(data)
        if issue in _TRANSIENT_CODES:
            return 5.0
        if issue != 'maxlag':
            return None
        error = cls._api_error(data) or {}
        try:
            details = error.get('data')
            lag = float(error.get('lag', details.get('lag', 5.0) if isinstance(details, dict) else 5.0))
        except (TypeError, ValueError, OverflowError):
            return 5.0
        return min(30.0, max(5.0, lag)) if math.isfinite(lag) else 5.0

    def search(self, query: str) -> list[ImageCandidate]:
        '''Request a bounded File namespace batch with explicit full-text search and no snippets.'''
        self.last_search_stats = {"raw": 0, "normalized": 0}
        self.last_search_rejections = {}
        if not self.enabled:
            return []
        query = unicodedata.normalize('NFC', ' '.join(query.split()))
        if not query:
            raise ProviderUnavailable(self.provider_name, 'invalid_response')
        api_retries = 0

        def retry_delay(payload: dict[str, Any]) -> float | None:
            '''Only the HTTP request path invokes this hook, never cache validation.'''
            nonlocal api_retries
            delay = self._payload_retry_delay(payload)
            if delay is not None:
                api_retries += 1
            return delay

        data = self.client.get_json(
            self.provider_name, query, WIKIMEDIA_SEARCH_URL,
            headers={'User-Agent': WIKIMEDIA_USER_AGENT, 'Accept': 'application/json'},
            classify_edge_denials=True,
            allow_redirects=False,
            params={
                'action': 'query', 'format': 'json', 'formatversion': 2,
                'errorformat': 'raw', 'maxlag': 5,
                'generator': 'search', 'gsrsearch': query, 'gsrnamespace': 6,
                'gsrwhat': 'text', 'gsrinfo': 'totalhits', 'gsrprop': 'size',
                'gsrlimit': self.per_page, 'prop': 'imageinfo',
                'iiprop': 'url|size|mime|canonicaltitle|extmetadata', 'iilimit': 1,
                'iiextmetadatalanguage': 'en', 'iiextmetadatafilter': EXTMETADATA_FIELDS,
            },
            payload_validator=self._validate_payload,
            payload_retry_delay=retry_delay,
        )
        # Also validate injected/mock clients, without depending on their internals.
        if not self._validate_payload(data):
            raise ProviderUnavailable(self.provider_name, "invalid_response")
        pages = (data.get("query") or {}).get("pages") or []
        self.last_search_stats["raw"] = len(pages)
        pages = sorted(enumerate(pages), key=lambda pair: (_positive_int(pair[1].get("index")) or pair[0] + 1, pair[0]))
        candidates = [
            item for rank, (_, page) in enumerate(pages)
            if (item := self.normalize_candidate(page, query, rank)) is not None
        ]
        self.last_search_stats["normalized"] = len(candidates)
        if getattr(self.client, 'last_cache_hit', None) is False:
            logger.info('[IMG-V2] provider=wikimedia search_complete=true raw=%d normalized=%d',
                        len(pages), len(candidates))
        if api_retries:
            logger.info(
                '[IMG-V2] provider=wikimedia search_recovered=True api_retries=%d raw=%d normalized=%d',
                api_retries, len(pages), len(candidates),
            )
        return candidates

    def normalize_candidate(self, raw: dict[str, Any], query: str, provider_rank: int) -> ImageCandidate | None:
        if raw.get('missing') is True:
            self._rejected('missing_file')
            return None
        pageid = _positive_int(raw.get("pageid"))
        title = str(raw.get("title") or "")
        infos = raw.get("imageinfo")
        if not pageid:
            self._rejected("missing_page_id")
            return None
        if raw.get("ns") != 6:
            self._rejected("invalid_namespace")
            return None
        if not title.startswith("File:"):
            self._rejected("invalid_file_title")
            return None
        if not isinstance(infos, list) or not infos or not isinstance(infos[0], dict):
            self._rejected("missing_imageinfo")
            return None
        info = infos[0]
        canonical_title = ""
        if info.get("canonicaltitle"):
            canonical_title = str(info["canonicaltitle"])
            if not canonical_title.startswith("File:"):
                self._rejected("invalid_canonical_title")
                return None
        mime = str(info.get("mime") or "").lower()
        if mime not in SUPPORTED_MIMES:
            self._rejected("unsupported_format")
            return None
        size = _positive_int(info.get("size"))
        if not size or size > MAX_IMAGE_BYTES:
            self._rejected("invalid_size")
            return None
        image_url = str(info.get("url") or "")
        if not _valid_original_url(image_url):
            self._rejected("invalid_original_url")
            return None
        if not commons_identities(image_url):
            self._rejected("unrecognized_commons_identity")
            return None
        metadata = info.get("extmetadata")
        if not isinstance(metadata, dict):
            self._rejected("license_rejected")
            return None
        if any(len(_metadata_value(metadata, key)) > 24000 for key in ("Artist", "Credit", "Attribution")):
            self._rejected("license_rejected")
            return None
        fields = {key: _text(_metadata_value(metadata, key)) for key in EXTMETADATA_FIELDS.split("|")}
        if (
            fields["NonFree"].lower() not in {"", "false", "no", "0"}
            or fields["Restrictions"] or fields["DeletionReason"]
        ):
            self._rejected("license_rejected")
            return None
        license_info = _parse_license(fields["LicenseShortName"], fields["LicenseUrl"], fields["UsageTerms"])
        if not license_info:
            self._rejected("license_rejected")
            return None
        license_name, license_version, license_url = license_info
        copyright_flag = fields["Copyrighted"].lower()
        if (license_name in {"cc0", "pdm"} and copyright_flag not in {"", "false", "no", "0"}) or (license_name == "cc-by" and copyright_flag in {"false", "no", "0"}):
            self._rejected("license_rejected")
            return None
        artist, credit, custom = fields["Artist"], fields["Credit"], fields["Attribution"]
        artist_name = _text(_metadata_value(metadata, "Artist"), preserve_links=False)
        if license_name == "cc-by" and artist_name.lower() in {"", "unknown", "unknown creator", "n/a", "none"}:
            self._rejected("license_rejected")
            return None
        source_page = str(info.get("descriptionurl") or "")
        try:
            source_parts = urlsplit(source_page)
            source_page_valid = source_parts.hostname in COMMONS_PAGE_HOSTS and bool(commons_identities(source_page))
        except ValueError:
            source_page_valid = False
        if not source_page_valid:
            source_page = f"https://commons.wikimedia.org/wiki/{quote(title.replace(' ', '_'), safe=':()')}"
        width, height = _positive_int(info.get("width")), _positive_int(info.get("height"))
        if not width or not height:
            self._rejected("dimensions_rejected")
            return None
        identity_values = (
            f"wikimedia:{pageid}", title, canonical_title, source_page,
            str(info.get("descriptionshorturl") or ""), image_url,
        )
        if commons_identity_conflict(*identity_values, source="wikimedia", foreign_identifier=pageid):
            self._rejected("commons_identity_conflict")
            return None
        canonical, aliases = normalize_commons_identity(*identity_values, source="wikimedia", foreign_identifier=pageid)
        label = {"cc-by": "CC BY", "cc0": "CC0", "pdm": "PDM"}[license_name]
        parts = [_text(title)]
        parts.extend(f"{name}: {value}." for name, value in (("Artist", artist), ("Credit", credit), ("Attribution", custom)) if value)
        parts.extend((f"Source: {source_page}.", f"License: {label} {license_version} ({license_url})."))
        subject_fields = (metadata.get(key) for key in ('ObjectName', 'ImageDescription'))
        subject_parts = [
            _text(field['value'], preserve_links=False)[:4000]
            for field in subject_fields
            if isinstance(field, dict) and isinstance(field.get('value'), str)
        ]
        subject_text = ' '.join(subject_parts).strip()
        # Selection keeps ObjectName first. Alt gives ImageDescription priority.
        photo_description = next(
            (description for part in reversed(subject_parts) if (description := normalize_photo_description(part))),
            '',
        )
        candidate = ImageCandidate(
            provider=self.provider_name, asset_id=str(pageid), asset_key=f"wikimedia:{pageid}",
            image_url=image_url, source_page_url=source_page, canonical_source=canonical,
            identity_aliases=aliases, creator_name=artist, license_name=license_name,
            license_version=license_version, license_url=license_url, attribution_text=html.escape(" ".join(parts), quote=False),
            width=width, height=height, mime_type=mime, query=query, provider_rank=provider_rank,
            provider_threshold=self.candidate_threshold,
            metadata={
                "metadata_text": " ".join((title, fields["ObjectName"][:4000], fields["ImageDescription"][:4000])),
                "title": title, "credit": credit, "attribution_complete": True,
                "work_title": _text(_metadata_value(metadata, "ObjectName"), preserve_links=False) or title,
                "creator_display_name": artist_name,
                "attribution_notice": custom,
                "attribution_authoritative": False,
            },
            subject_text=subject_text,
            photo_description=photo_description,
        )
        if license_name == 'cc-by':
            flickr_url = _flickr_source_url(metadata, artist_name)
            if flickr_url:
                candidate.metadata['flickr_source_url'] = flickr_url
        return candidate
