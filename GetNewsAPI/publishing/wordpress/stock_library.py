'''Select a previously published, still credited WordPress photo before generation.'''

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import urlsplit

from config import (
    IMAGE_LICENSE_ALLOWLIST, IMAGE_SEARCH_PROVIDERS, PEXELS_ENABLED, PIXABAY_ENABLED,
    STOCK_IMAGE_REUSE_WINDOW_DAYS, STOCK_IMAGE_SUBJECT_MODE,
)
from image_search.emergency import VISION_CONTEXT_MISMATCH, stock_safety_reason
from image_search.license_policy import ImageLicensePolicy
from image_search.models import ImageCandidate, ImageSearchResult, StockRescueContext
from image_search.photo_description import normalize_photo_description, photo_subject_from_tags
from image_search.rescue_relevance import rescue_relevance_match
from image_search.reuse import UsageIndex, load_image_usage, load_recent_wp_image_usage
from image_search.selection import group_ranked_candidates
from image_search.subject_policy import article_correlation_id, subject_rejection_reason
from repositories.publication import PublicationRepository

from .stock_attachment import load_stock_attachment


logger = logging.getLogger(__name__)
_MAX_ATTACHMENT_CHECKS = 3
# Never carry the earlier article's query, scores, route or decision into a new publication.
_STOCK_FIELDS = (
    'provider', 'asset_id', 'asset_key', 'photo_description', 'subject_text', 'image_url',
    'image_url_hash', 'canonical_source', 'identity_aliases', 'source_page_url', 'creator_name',
    'creator_url', 'license_name', 'license_version', 'license_url', 'attribution_text',
    'content_sha256', 'perceptual_hash', 'width', 'height', 'stock_relevance',
)


@dataclass(frozen=True)
class StockLibraryResult:
    '''Only an exhausted search can authorize a paid fallback.'''

    status: Literal['selected', 'exhausted', 'unavailable', 'check_limit', 'attachment_unavailable']
    selected: tuple[int, dict[str, Any]] | None = None


@dataclass
class StockHistory:
    '''One same-site snapshot drives fresh selection and shared attachment checks.'''

    rows: list[dict[str, Any]]
    known: UsageIndex
    recent: UsageIndex
    recent_media: set[int]


def load_stock_history(same_origin: Callable[[str], bool], correlation: str) -> StockHistory | None:
    '''Separate the recent-use veto from the older stock available for reuse.'''
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0) - timedelta(
        days=max(0, STOCK_IMAGE_REUSE_WINDOW_DAYS),
    )
    try:
        rows = PublicationRepository().recent_published_stock(recent_since=cutoff)
        return index_stock_history(rows, same_origin, cutoff, correlation)
    except Exception as exc:
        logger.warning('[IMG-LIBRARY] article=%s unavailable error_type=%s', correlation, type(exc).__name__)
        return None


def index_stock_history(
    rows: list[dict[str, Any]], same_origin: Callable[[str], bool], cutoff: datetime, correlation: str,
) -> StockHistory:
    '''Index published metadata without trusting an earlier selection decision.'''
    stored: list[dict[str, Any]] = []
    known: list[dict[str, Any]] = []
    recent: list[dict[str, Any]] = []
    recent_media: set[int] = set()
    malformed = 0
    for row in rows:
        try:
            media_id = row['wp_media_id']
            if type(media_id) is not int or media_id <= 0 or not same_origin(row.get('wp_post_url') or ''):
                continue
            used = row.get('stock_used_at')
            if isinstance(used, str):
                try:
                    used = datetime.fromisoformat(used)
                except ValueError:
                    used = None
            if isinstance(used, datetime) and used.tzinfo:
                used = used.astimezone(timezone.utc).replace(tzinfo=None)
            cooling = not isinstance(used, datetime) or used >= cutoff
            if cooling:
                recent_media.add(media_id)
            raw = row['wp_media_metadata_json']
            meta = raw if isinstance(raw, dict) else json.loads(raw)
            if not isinstance(meta, dict):
                continue
            if meta.get('provider') in ('pexels', 'pixabay'):
                stored.append({**row, 'wp_media_metadata_json': meta})
            elif cooling:
                recent.append(meta)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            malformed += 1
    if malformed:
        logger.info('[IMG-LIBRARY] article=%s invalid_history_rows=%s', correlation, malformed)
    # A recent reference can lack metadata. Recover its identities and hashes
    # from older uses of that same attachment before considering a new upload.
    for row in stored:
        meta = row['wp_media_metadata_json']
        if row['wp_media_id'] in recent_media:
            recent.append(meta)
        else:
            known.append(meta)
    return StockHistory(
        stored, UsageIndex(known + recent, [], source='published_stock'),
        UsageIndex(recent, [], source='published_stock'), recent_media,
    )


@dataclass
class _Photo:
    '''One published attachment, with rank zero denoting the most recent use.'''

    media_id: int
    rank: int
    candidate: ImageCandidate
    metadata: dict[str, Any]
    source_post_id: int | None


def _photo(row: dict[str, Any], rank: int) -> _Photo | None:
    '''Rebuild a provider candidate using the original photo evidence, never the old story.'''
    meta = row['wp_media_metadata_json']
    provider = meta.get('provider')
    if provider not in IMAGE_SEARCH_PROVIDERS or not {'pexels': PEXELS_ENABLED, 'pixabay': PIXABAY_ENABLED}.get(provider):
        return None
    asset, source, creator = meta['asset_id'], meta['source_page_url'], meta['creator_name']
    if not re.fullmatch(r'[1-9][0-9]*', asset) or creator.strip().lower() in {
        '', 'unknown', 'unknown creator', 'n/a', 'none',
    }:
        return None
    if meta['asset_key'] != f'{provider}:{asset}' or not re.search(rf'(?:-|/){asset}/?$', urlsplit(source).path):
        return None
    if meta.get('canonical_source') and meta['canonical_source'] != meta['asset_key']:
        return None
    aliases = meta.get('identity_aliases', [])
    if not isinstance(aliases, list) or not all(isinstance(alias, str) for alias in aliases):
        return None
    expected = (f'Photo by {creator} on Pexels: {source}' if provider == 'pexels'
                else f'Image by {creator} on Pixabay: {source}')
    if any(meta.get(key, expected) != expected for key in ('credit_text', 'provider_attribution_text')):
        return None
    if meta['attribution_text'] != expected or not normalize_photo_description(meta['photo_description']):
        return None
    if meta.get('final_image_failure') or meta.get('final_image_source', provider) != provider:
        return None
    # Older V2 publications stored only the provider-derived public description.
    subject = meta.get('subject_text') or meta['photo_description']
    if not isinstance(subject, str):
        return None
    description = photo_subject_from_tags(subject) if provider == 'pixabay' else subject
    if description != meta['photo_description']:
        return None
    candidate = ImageCandidate(
        provider=provider, asset_id=asset, canonical_source=meta.get('canonical_source') or meta['asset_key'],
        image_url=meta['image_url'], source_page_url=source, creator_name=creator,
        license_name=meta['license_name'], license_url=meta['license_url'], attribution_text=expected,
        identity_aliases=aliases, subject_text=subject,
        photo_description=meta['photo_description'], metadata={'alt': subject},
        width=meta['width'], height=meta['height'],
    )
    if not candidate.width or not candidate.height or candidate.url_hash != meta.get('image_url_hash'):
        return None
    # A subsequent reuse is not the original post. Leave legacy provenance
    # unknown when the first reference was not saved.
    source_post = meta.get('stock_library_source_post_id') if meta.get('stock_library_reused') else row.get('wp_post_id')
    return _Photo(
        row['wp_media_id'], rank, candidate, meta,
        source_post if type(source_post) is int and source_post > 0 else None,
    )


def _ranked(
    history: StockHistory, article: dict[str, Any], result: ImageSearchResult,
) -> list[_Photo]:
    '''Prefer direct stock and rotate by the most recent use of each linked asset.'''
    context = result.rescue_context or StockRescueContext()
    safety = StockRescueContext(
        article_context=article, license_policy=ImageLicensePolicy(IMAGE_LICENSE_ALLOWLIST),
    )
    blocked = {id(e.candidate) for e in context.entries if e.hard_reason in {
        VISION_CONTEXT_MISMATCH, 'context_mismatch',
    }}
    seen: dict[int, _Photo] = {}
    evidence: list[ImageCandidate] = []
    photos: dict[int, _Photo] = {}
    cooldown = [index for index in (history.recent, context.recent) if index]
    malformed = 0
    for rank, row in enumerate(history.rows):
        try:
            media_id = row['wp_media_id']
            photo = _photo(row, rank)
            if not photo:
                continue
            evidence.append(photo.candidate)
            meta = photo.metadata
            if media_id in history.recent_media or any(
                media_id in index.wp_ids
                or index.content_reason(meta.get('content_sha256'), meta.get('perceptual_hash'))
                or meta.get('prepared_sha256') in index.sha
                for index in cooldown
            ):
                blocked.add(id(photo.candidate))
                continue
            if stock_safety_reason(photo.candidate, safety):
                continue
            previous = seen.get(media_id)
            if previous:
                if previous.candidate.asset_key != photo.candidate.asset_key:
                    blocked.add(id(previous.candidate))
                    blocked.add(id(photo.candidate))
                continue
            seen[media_id] = photo
            photos[id(photo.candidate)] = photo
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            malformed += 1
    if malformed:
        logger.info('[IMG-LIBRARY] invalid_history_rows=%s', malformed)

    logger.info(
        '[IMG-LIBRARY] article=%s stock_rows=%s recent_media=%s excluded=%s',
        result.article_correlation_id, len(history.rows), len(history.recent_media), len(blocked),
    )
    candidates = [photo.candidate for photo in photos.values()]
    ranked: list[_Photo] = []
    for group in group_ranked_candidates(candidates, evidence + context.observed):
        # The same asset can appear under several delivery URLs. A failed CDN
        # download still permits a verified local copy. Contrary evidence does not.
        if any(
            id(c) in blocked or any(index.identity_reason(c) for index in cooldown)
            or rescue_relevance_match(c, article) == 'relevance_no_subject_match'
            or subject_rejection_reason(
                c, article, mode=STOCK_IMAGE_SUBJECT_MODE, route='rescue',
                correlation=result.article_correlation_id,
            )
            for c in group.members
        ):
            continue
        photo = photos[id(group.variants[0])]
        candidate = photo.candidate
        match = rescue_relevance_match(candidate, article)
        if match not in ('direct', 'thematic'):
            continue
        photo.metadata = {**photo.metadata, 'stock_relevance': match}
        ranked.append(photo)
    return sorted(ranked, key=lambda p: (p.metadata['stock_relevance'] == 'thematic', -p.rank))


def saved_stock_eligible(
    history: StockHistory, media_id: int, metadata: dict[str, Any], article: dict[str, Any],
) -> bool:
    '''Reapply current library checks to the exact saved evidence before post creation.'''
    # WordPress can already show another post while the application is still
    # finalizing SEO. The usage journal records that post immediately after CREATE.
    recent = UsageIndex(load_image_usage(), load_recent_wp_image_usage())
    result = ImageSearchResult(
        article_correlation_id=article_correlation_id(article), rescue_context=StockRescueContext(recent=recent),
    )
    # Keep the full history for transitive aliases. Only rank zero represents
    # the pending selection, even if an older row has the same media ID.
    pending = {'wp_media_id': media_id, 'wp_media_metadata_json': metadata}
    snapshot = replace(history, rows=[pending, *history.rows])
    return any(photo.rank == 0 for photo in _ranked(snapshot, article, result))


def reuse_published_stock(
    article: dict[str, Any], result: ImageSearchResult, *, history: StockHistory | None,
    reject_crop: Callable[[bytes, dict[str, Any]], bool] | None = None,
) -> StockLibraryResult:
    '''Report whether an eligible attachment was found or every choice was ruled out.'''
    correlation = result.article_correlation_id or article_correlation_id(article)
    if history is None:
        return StockLibraryResult('unavailable')
    try:
        choices = _ranked(history, article, result)
    except Exception as exc:
        logger.warning('[IMG-LIBRARY] article=%s unavailable error_type=%s', correlation, type(exc).__name__)
        return StockLibraryResult('unavailable')
    unavailable = 0
    for photo in choices[:_MAX_ATTACHMENT_CHECKS]:
        crop = load_stock_attachment(photo.media_id, photo.metadata)
        if not crop:
            # The read helper also returns None on timeouts. We cannot confirm
            # exhaustion, but a later attachment can still supply the image.
            unavailable += 1
            continue
        crop_hash = hashlib.sha256(crop).hexdigest()
        recent = result.rescue_context.recent if result.rescue_context else None
        if crop_hash in history.recent.sha or (recent and crop_hash in recent.sha):
            logger.info('[IMG-LIBRARY] article=%s recent_crop media_id=%s', correlation, photo.media_id)
            continue
        meta = {key: photo.metadata[key] for key in _STOCK_FIELDS if key in photo.metadata}
        meta.update(
            stock_library_reused=True, prepared_sha256=crop_hash,
            credit_text=meta['attribution_text'], provider_attribution_text=meta['attribution_text'],
            credit_url=meta['source_page_url'], credit_name=meta['creator_name'],
            provider_asset_id=meta['asset_id'], openai_fallback_used=False,
        )
        if photo.source_post_id is not None:
            meta['stock_library_source_post_id'] = photo.source_post_id
        if reject_crop and reject_crop(crop, meta):
            continue
        logger.info(
            '[IMG-LIBRARY] article=%s selected media_id=%s asset_key=%s relevance=%s '
            'source_post_id=%s cooldown_days=%s',
            correlation, photo.media_id, photo.candidate.asset_key, meta['stock_relevance'],
            photo.source_post_id or 'unknown', STOCK_IMAGE_REUSE_WINDOW_DAYS,
        )
        return StockLibraryResult('selected', (photo.media_id, meta))
    if len(choices) > _MAX_ATTACHMENT_CHECKS:
        outcome = StockLibraryResult('check_limit')
    elif unavailable:
        outcome = StockLibraryResult('attachment_unavailable')
    else:
        outcome = StockLibraryResult('exhausted')
    logger.info(
        '[IMG-LIBRARY] article=%s %s rows=%s eligible=%s checks=%s unavailable=%s',
        correlation, outcome.status, len(history.rows), len(choices), min(len(choices), _MAX_ATTACHMENT_CHECKS), unavailable,
    )
    return outcome
