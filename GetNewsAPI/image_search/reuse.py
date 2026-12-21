from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

import mysql.connector

from config import (
    STOCK_IMAGE_REUSE_CHECK_WP_HISTORY,
    STOCK_IMAGE_REUSE_WINDOW_DAYS,
    STOCK_IMAGE_USAGE_PATH,
    WP_DB_CONFIG,
)

from .commons_identity import commons_identities, commons_identities_from_text
from .models import DownloadedImage, ImageCandidate


logger = logging.getLogger(__name__)
PHASH_REUSE_DISTANCE = 5


def _usage_path() -> Path:
    return Path(STOCK_IMAGE_USAGE_PATH)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _parse_used_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _image_url_hash(value: str | None) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def prune_image_usage(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cutoff = _utc_now() - timedelta(days=STOCK_IMAGE_REUSE_WINDOW_DAYS)
    return [
        entry
        for entry in entries
        if (_parse_used_at(str(entry.get("used_at") or "")) or datetime.min.replace(tzinfo=timezone.utc))
        >= cutoff
    ]


def load_image_usage() -> list[dict[str, Any]]:
    path = _usage_path()
    try:
        if not path.exists():
            return []
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, list):
            return []
        return prune_image_usage([entry for entry in payload if isinstance(entry, dict)])
    except Exception:
        logger.exception("[IMG-V2] image usage read failed path=%s", path)
        return []


def _write_image_usage(entries: list[dict[str, Any]]) -> None:
    path = _usage_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(entries, ensure_ascii=True, indent=2), encoding="utf-8")
        temporary.replace(path)
    except Exception:
        logger.exception("[IMG-V2] image usage write failed path=%s", path)


def record_image_usage(meta: dict[str, Any], post_id: int, title: str) -> None:
    provider = str(meta.get("provider") or "").lower()
    if provider not in {"pexels", "pixabay", "openverse", "wikimedia"}:
        return
    asset_id = str(meta.get("asset_id") or meta.get("provider_asset_id") or "")
    source_page = str(meta.get("source_page_url") or meta.get("credit_url") or "")
    image_url = str(meta.get("image_url") or "")
    entry = {
        "provider": provider,
        "asset_id": asset_id,
        "asset_key": meta.get("asset_key") or (f"{provider}:{asset_id}" if asset_id else ""),
        "canonical_source": meta.get("canonical_source") or "",
        "identity_aliases": sorted(_string_aliases(meta.get("identity_aliases"))),
        "source_page_url": source_page,
        "image_url_hash": meta.get("image_url_hash") or _image_url_hash(image_url),
        'prepared_sha256': meta.get('prepared_sha256') or '',
        "content_sha256": meta.get("content_sha256") or "",
        "perceptual_hash": meta.get("perceptual_hash") or "",
        "creator_name": meta.get("creator_name") or meta.get("credit_name") or "",
        "creator_url": meta.get("creator_url") or "",
        "license_name": meta.get("license_name") or "",
        "license_version": meta.get("license_version") or "",
        "license_url": meta.get("license_url") or "",
        "attribution_text": meta.get("attribution_text") or "",
        "query": meta.get("query") or "",
        "score": meta.get("score"),
        "post_id": post_id,
        "title": title,
        "used_at": _utc_now().isoformat().replace("+00:00", "Z"),
        # Preserve fields written and read by V1 during the rollback window.
        "provider_asset_id": asset_id,
        "credit_url": source_page,
        "credit_name": meta.get("creator_name") or meta.get("credit_name") or "",
    }
    entries = prune_image_usage(load_image_usage())
    entries.append(entry)
    _write_image_usage(entries)
    logger.info("[IMG-V2] recorded image usage provider=%s asset_key=%s post_id=%s", provider, entry["asset_key"], post_id)


def _string_aliases(value: Any) -> set[str]:
    return {item for item in value if isinstance(item, str) and item} if isinstance(value, (list, tuple, set)) else set()


def candidate_identity_values(candidate: ImageCandidate) -> set[str]:
    values = {
        candidate.asset_key, candidate.canonical_source, candidate.source_page_url,
        candidate.usable_url, candidate.url_hash,
    } | _string_aliases(candidate.identity_aliases)
    values.discard("")
    source = candidate.metadata.get("source") or ("wikimedia" if candidate.provider == "wikimedia" else "")
    foreign_id = candidate.metadata.get("foreign_identifier") or (candidate.asset_id if candidate.provider == "wikimedia" else "")
    return values | commons_identities(*values, source=source, foreign_identifier=foreign_id)


def _history_identity_values(entry: dict[str, Any]) -> set[str]:
    values = {
        str(entry.get(key) or "")
        for key in ("asset_key", "canonical_source", "source_page_url", "credit_url", "image_url")
    } | _string_aliases(entry.get("identity_aliases"))
    provider = entry.get('provider')
    asset = entry.get('asset_id') or entry.get('provider_asset_id')
    if provider and asset:
        values.add(f'{provider}:{asset}')
    values.discard("")
    source = entry.get("source") or ("wikimedia" if entry.get("provider") == "wikimedia" else "")
    foreign_id = entry.get("foreign_identifier") or (entry.get("asset_id") if entry.get("provider") == "wikimedia" else "")
    return values | commons_identities(*values, source=source, foreign_identifier=foreign_id)


def candidate_recent_local_usage(
    candidate: ImageCandidate,
    entries: list[dict[str, Any]],
) -> dict[str, Any] | None:
    '''Return the matching row for callers that need the original record.'''
    return next((row for row in entries if UsageIndex([row], []).identity_reason(candidate)), None)


def downloaded_recent_local_usage(
    downloaded: DownloadedImage,
    entries: list[dict[str, Any]],
) -> dict[str, Any] | None:
    '''Return the first matching file or perceptual hash.'''
    return next((row for row in entries if UsageIndex([row], []).content_reason(
        downloaded.content_sha256, downloaded.perceptual_hash,
    )), None)


def candidate_recent_wp_usage(
    candidate: ImageCandidate,
    rows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    '''Return a matching WordPress attachment row, preserving complete Commons IDs.'''
    return next((row for row in rows if UsageIndex([], [row]).identity_reason(candidate)), None)


def _get_wp_prefix(conn: Any) -> str:
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name LIKE %s LIMIT 1",
            ("%options",),
        )
        row = cursor.fetchone()
        return row[0].replace("options", "") if row else "wp_"
    finally:
        cursor.close()


def load_recent_wp_image_usage() -> list[dict[str, Any]]:
    if not STOCK_IMAGE_REUSE_CHECK_WP_HISTORY:
        return []
    cutoff = (_utc_now() - timedelta(days=STOCK_IMAGE_REUSE_WINDOW_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        with mysql.connector.connect(**WP_DB_CONFIG) as conn:
            prefix = _get_wp_prefix(conn)
            cursor = conn.cursor(dictionary=True)
            try:
                cursor.execute(
                    f"SELECT ID, post_date_gmt, post_excerpt, post_content, guid "
                    f"FROM `{prefix}posts` WHERE post_type = 'attachment' AND post_date_gmt >= %s",
                    (cutoff,),
                )
                return list(cursor.fetchall())
            finally:
                cursor.close()
    except Exception:
        logger.warning("[IMG-V2] WP-history reuse check failed; using local image usage only", exc_info=True)
        return []


class UsageIndex:
    '''Index provider aliases and content once per article, including older shared media.'''

    def __init__(
        self, entries: list[dict[str, Any]], wp_rows: list[dict[str, Any]], *,
        source: Literal['local_history', 'published_stock'] = 'local_history',
    ) -> None:
        '''Preserve V1 credits and Commons identities without matching partial page IDs.'''
        self.source = source
        self.identities: set[str] = set()
        self.sha: set[str] = set()
        self.hashes: set[int] = set()
        for entry in entries:
            self.identities.update(_history_identity_values(entry))
            if entry.get('image_url_hash'):
                self.identities.add(str(entry['image_url_hash']))
            for key in ('content_sha256', 'prepared_sha256'):
                if entry.get(key):
                    self.sha.add(str(entry[key]))
            fingerprint = str(entry.get('perceptual_hash') or '')
            if re.fullmatch(r'[0-9a-fA-F]{16}', fingerprint):
                self.hashes.add(int(fingerprint, 16))
        self.wp_ids = {row.get('ID') for row in wp_rows}
        self.wp_text = '\n'.join(
            ' '.join(str(row.get(key) or '') for key in ('post_excerpt', 'post_content', 'guid'))
            for row in wp_rows
        )
        self.commons = commons_identities_from_text(self.wp_text)

    def identity_reason(self, candidate: ImageCandidate) -> str:
        '''Do not repeat a known photo under a different URL or provider.'''
        terms = candidate_identity_values(candidate)
        if self.identities & terms or _image_url_hash(candidate.usable_url) in self.identities:
            return f'{self.source}_identity_reuse'
        if self.wp_text:
            aliases = commons_identities(*terms)
            if aliases & self.commons or any(
                term in self.wp_text for term in terms
                if not commons_identities(term) and not (aliases and term[:5].lower() == 'file:')
            ):
                return 'wordpress_history_reuse'
        return ''

    def content_reason(self, sha: str | None, fingerprint: str | None) -> str:
        '''Recognize a new delivery of the same photo, including re-encodings.'''
        if isinstance(sha, str) and sha and sha in self.sha:
            return f'{self.source}_sha_reuse'
        if isinstance(fingerprint, str) and re.fullmatch(r'[0-9a-fA-F]{16}', fingerprint):
            value = int(fingerprint, 16)
            if any((value ^ previous).bit_count() <= PHASH_REUSE_DISTANCE for previous in self.hashes):
                return f'{self.source}_dhash_reuse'
        return ''
