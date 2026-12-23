"""CMS-neutral orchestration for durable publication attempts."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from dataclasses import replace
from typing import Any, Callable, Mapping

from config import (
    DUPLICATE_ENFORCEMENT_MODE, PIPELINE_FRESH_START_AFTER_UTC_SQL, PUBLISH_CLAIM_TIMEOUT_MINUTES,
    PUBLISH_DAILY_HARD_CAP_ENABLED, PUBLISH_DAILY_HARD_CAP,
)
from duplicate_detection.enforcement import DUPLICATE_COUNTER_NAMES, DuplicateDecision
from duplicate_detection.publication import (
    PublicationDuplicateGuard, PublicationDuplicateRejected, PublicationDuplicateUnavailable,
)
from repositories.publication import PublicationClaim, PublicationRepository
from repositories.publication_capacity import (
    CapacityRepository, CapacityUnavailable, CapacityAlreadyAttempted,
)
from repositories.state import claim_prefix, safe_error_message

from .base import Publisher
from .capacity import CAPACITY_UNAVAILABLE, QUOTA_EXHAUSTED, STALE_BACKLOG, needs_freshness_review
from .models import (
    PublicationArticle, PublicationContext, PublicationImage, PublicationResult,
    is_fresh_publication_state,
)


logger = logging.getLogger(__name__)
ImagePreparer = Callable[[Mapping[str, Any]], tuple[int | None, dict[str, Any]]]


class RequiredFeaturedImageUnavailable(RuntimeError):
    '''A mandatory image was unavailable before any post creation attempt.'''

    code = 'required_featured_image_missing_before_create'


def build_publication_key(
    rich_article_id: int,
    raw_article_id: int | None,
    source_url: str | None,
) -> str:
    """Build stable identity from durable IDs, with an orphan-only URL fallback."""
    if raw_article_id is not None:
        return f"coincourier:{rich_article_id}:{raw_article_id}"
    normalized_url = (source_url or "").strip().lower()
    source_hash = hashlib.sha256(normalized_url.encode("utf-8")).hexdigest()
    return f"coincourier:rich:{rich_article_id}:source:{source_hash}"


def publication_key_prefix(publication_key: str) -> str:
    return hashlib.sha256(publication_key.encode("utf-8")).hexdigest()[:12]


def _is_first_image_retry(claim: PublicationClaim) -> bool:
    '''Allow one image retry only when the first claim stopped before CREATE.

    Claim acquisition consumes the marker atomically. Interrupted claims and
    generic publication errors must still go through normal reconciliation.
    '''
    row = claim.article
    raw_id = row.get('raw_article_id')
    return (
        claim.attempt == 2 and not claim.recovered
        and row.get('publish_status') == 'retryable'
        and row.get('publish_last_error') == RequiredFeaturedImageUnavailable.code
        and type(row.get('publish_attempt_count')) is int and row['publish_attempt_count'] == 1
        and row.get('published') == 0
        and raw_id is not None and raw_id == row.get('durable_raw_article_id')
        and row.get('publication_key') == build_publication_key(row['id'], raw_id, row.get('news_url'))
        and all(name in row and row[name] is None for name in (
            'wp_post_id', 'wp_post_url', 'wp_post_created_at', 'wp_media_id',
            'publish_claim_token', 'publish_claimed_at',
        ))
    )


class PublishingService:
    """Claim, reconcile, invoke one publisher, and complete local state."""

    def __init__(
        self,
        repository: PublicationRepository,
        publisher: Publisher,
        image_preparer: ImagePreparer,
        *,
        claim_timeout_minutes: int = PUBLISH_CLAIM_TIMEOUT_MINUTES,
        fresh_start_after: str | None = PIPELINE_FRESH_START_AFTER_UTC_SQL,
        duplicate_mode: str | None = None,
        duplicate_guard_factory: Callable[[int | None], PublicationDuplicateGuard] | None = None,
        capacity_repository: CapacityRepository | None = None,
        capacity_enabled: bool | None = None,
    ) -> None:
        self.repository = repository
        self.publisher = publisher
        self.image_preparer = image_preparer
        self.claim_timeout_minutes = claim_timeout_minutes
        self.fresh_start_after = fresh_start_after
        self.duplicate_mode = str(DUPLICATE_ENFORCEMENT_MODE if duplicate_mode is None else duplicate_mode).strip().lower()
        if self.duplicate_mode not in {"off", "shadow", "enforce"}:
            raise ValueError("invalid duplicate enforcement mode")
        self.duplicate_guard_factory = duplicate_guard_factory
        self.capacity_enabled = (
            PUBLISH_DAILY_HARD_CAP_ENABLED if capacity_enabled is None else capacity_enabled
        )
        self.capacity = (
            capacity_repository or CapacityRepository(PUBLISH_DAILY_HARD_CAP)
            if self.capacity_enabled else None
        )

    def publish_due(self, limit: int) -> dict[str, int]:
        if self.duplicate_mode == "off" or limit <= 0:
            return self._publish_due_locked(limit)
        guard = (self.duplicate_guard_factory or (
            lambda raw_id: PublicationDuplicateGuard(raw_id, mode=self.duplicate_mode)
        ))(None)
        # Enforcement claims while holding the cluster mutex. Two fresh claims
        # could mistake one another for an unresolved external CREATE attempt.
        try:
            with guard.hold():
                return self._publish_due_locked(limit, duplicate_guard=guard)
        except PublicationDuplicateUnavailable as exc:
            logger.warning("[DUPLICATE-PUBLISH] stage=pre_publish decision=defer code=%s", exc.code)
            return {
                "attempted": 0, "succeeded": 0, "failed": 0,
                "duplicates_rejected": 0, "duplicate_guard_deferred": 1,
                **dict.fromkeys(DUPLICATE_COUNTER_NAMES, 0),
            }

    def _publish_due_locked(self, limit: int, *, duplicate_guard: PublicationDuplicateGuard | None = None) -> dict[str, int]:
        result = {"attempted": 0, "succeeded": 0, "failed": 0}
        if self.duplicate_mode != "off":
            result.update(duplicates_rejected=0, duplicate_guard_deferred=0)
            result.update(dict.fromkeys(DUPLICATE_COUNTER_NAMES, 0))
        if self.capacity_enabled:
            result.update(quota_deferred=0, quota_exhausted=0, capacity_unavailable=0, freshness_deferred=0)
        attempted_rich_ids: set[int] = set()
        for _ in range(max(0, limit)):
            claim_options: dict[str, Any] = {}
            if self.capacity_enabled:
                existing_only = False
                schema_available = False
                try:
                    existing_only = self.capacity.snapshot().remaining <= 0
                    schema_available = True
                    if existing_only:
                        result['quota_exhausted'] = 1
                except CapacityUnavailable:
                    existing_only = True
                    result['capacity_unavailable'] = 1
                if existing_only:
                    logger.info(
                        '[PUBLICATION-CAPACITY] phase=publish decision=deferred reason=%s existing_posts_only=true',
                        CAPACITY_UNAVAILABLE if result['capacity_unavailable'] else QUOTA_EXHAUSTED,
                    )
                claim_options.update(
                    capacity_guard=True, existing_posts_only=existing_only,
                    reserved_posts_allowed=existing_only and schema_available,
                )
            claim = self.repository.claim_next(
                timeout_minutes=self.claim_timeout_minutes,
                fresh_start_after=self.fresh_start_after,
                exclude_rich_article_ids=tuple(sorted(attempted_rich_ids)),
                **claim_options,
            )
            if claim is None:
                break
            # A failed claim can become retryable immediately; reserve it for a later invocation.
            attempted_rich_ids.add(int(claim.article["id"]))
            result["attempted"] += 1
            if duplicate_guard is not None:
                duplicate_guard.decision = None
                raw_id = claim.article.get("raw_article_id") or claim.article.get("durable_raw_article_id")
                duplicate_guard.raw_article_id = _optional_int(raw_id)
                duplicate_guard.rich_article = claim.article
            outcome = self._publish_claim(claim, duplicate_guard=duplicate_guard)
            if duplicate_guard is not None and duplicate_guard.decision is not None:
                for name, count in duplicate_guard.decision.counters.items():
                    if name in DUPLICATE_COUNTER_NAMES:
                        result[name] += count
            if isinstance(outcome, DuplicateDecision):
                result["duplicates_rejected" if outcome.reject else "duplicate_guard_deferred"] += 1
            elif outcome is True:
                result["succeeded"] += 1
            elif outcome is None:
                if self._last_deferral == STALE_BACKLOG:
                    result['freshness_deferred'] += 1
                else:
                    result['quota_deferred'] += 1
                    if self._last_deferral == CAPACITY_UNAVAILABLE:
                        result['capacity_unavailable'] = 1
            else:
                result["failed"] += 1
        return result

    def _publish_claim(self, claim: PublicationClaim, *, duplicate_guard: PublicationDuplicateGuard | None = None) -> bool | DuplicateDecision | None:
        self._last_deferral = None
        row = claim.article
        rich_id = int(row["id"])
        raw_id_value = row.get("raw_article_id") or row.get("durable_raw_article_id")
        raw_id = int(raw_id_value) if raw_id_value is not None else None
        key = row.get("publication_key") or build_publication_key(
            rich_id,
            raw_id,
            row.get("news_url"),
        )
        logger.info(
            "[PUBLISH-CLAIM] rich_article_id=%s attempt=%s claim=%s decision=%s",
            rich_id,
            claim.attempt,
            claim_prefix(claim.token),
            "reclaimed-expired" if claim.recovered else "claimed",
        )

        context = None
        try:
            if raw_id is None:
                raise ValueError("durable raw article identity is unavailable")
            if not self.repository.save_identity(
                rich_id, claim.token, raw_id, key,
                expected_post_id=_optional_int(row.get('wp_post_id')),
                expected_post_url=row.get('wp_post_url'),
            ):
                raise RuntimeError("publication claim ownership was lost while saving identity")

            def persist_external(post_id: int, post_url: str | None) -> None:
                if not self.repository.save_external_post(
                    rich_id,
                    claim.token,
                    post_id,
                    post_url,
                ):
                    raise RuntimeError("publication claim ownership was lost while saving post ID")
                if self.capacity_enabled:
                    try:
                        self.capacity.record_created(rich_id, key, post_id)
                    except CapacityUnavailable:
                        # Existing pre-activation IDs may have no ledger entry.
                        logger.info('[PUBLICATION-CAPACITY] rich_article_id=%s decision=identity-record-pending', rich_id)

            def authorize_capacity_create() -> datetime | None:
                return self.capacity.begin_create(rich_id, key)

            context = PublicationContext(
                published_at_utc=datetime.now(timezone.utc),
                publication_key=key,
                raw_article_id=raw_id,
                rich_article_id=rich_id,
                source_url=row.get("news_url"),
                existing_external_id=_optional_int(row.get("wp_post_id")),
                persist_external_state=persist_external,
                existing_external_url=row.get('wp_post_url'),
                creation_is_fresh=(
                    (claim.attempt == 1 and not claim.recovered and is_fresh_publication_state(row))
                    or _is_first_image_retry(claim)
                ),
                authorize_capacity_create=(authorize_capacity_create if self.capacity_enabled else None),
            )
            article = PublicationArticle.from_mapping(row)

            reconciled = self.publisher.reconcile(article, context)
            if reconciled is not None:
                return self._complete_result(claim, reconciled)

            if duplicate_guard is not None:
                duplicate_guard.check()
                context = replace(context, pre_create_duplicate_guard=duplicate_guard.check)
            if self.capacity_enabled:
                if needs_freshness_review(row):
                    return self._complete_result(claim, PublicationResult(
                        success=False, deferred=True, error=STALE_BACKLOG,
                    ))
                try:
                    reservation = self.capacity.reserve(rich_id, key)
                except CapacityAlreadyAttempted:
                    return self._complete_result(claim, PublicationResult(
                        success=False, error='post_identity_manual_reconciliation_required',
                    ))
                except CapacityUnavailable:
                    return self._complete_result(claim, PublicationResult(
                        success=False, deferred=True, error=CAPACITY_UNAVAILABLE,
                    ))
                if reservation is None:
                    return self._complete_result(claim, PublicationResult(
                        success=False, deferred=True, error=QUOTA_EXHAUSTED,
                    ))
            try:
                image = self._prepare_image(claim, key)
            except RequiredFeaturedImageUnavailable:
                if claim.attempt == 1 and context.creation_is_fresh:
                    code = RequiredFeaturedImageUnavailable.code
                    state = 'retryable'
                    saved = self.repository.fail(rich_id, claim.token, code)
                else:
                    code = 'required_featured_image_retry_exhausted'
                    state = 'manual_review'
                    saved = self.repository.require_manual_reconciliation(rich_id, claim.token, code)
                if not saved:
                    raise RuntimeError('publication claim ownership was lost while recording image failure')
                logger.error('[WP-PUBLISH] rich_article_id=%s state=%s code=%s', rich_id, state, code)
                return False
            publish_result = self.publisher.publish(article, image, context)
            return self._complete_result(claim, publish_result)
        except PublicationDuplicateRejected as exc:
            try:
                if raw_id is None or not self.repository.reject_duplicate(rich_id, raw_id, exc.decision, token=claim.token):
                    raise RuntimeError("duplicate disposition ownership was lost")
                logger.info("[DUPLICATE-PUBLISH] rich_article_id=%s raw_article_id=%s stage=pre_publish decision=reject_duplicate canonical_wp_id=%s",
                            rich_id, raw_id, exc.decision.canonical_wp_id)
                return exc.decision
            except Exception as error:
                self.repository.fail(rich_id, claim.token, safe_error_message(error, "duplicate disposition"))
                return False
        except PublicationDuplicateUnavailable as exc:
            if exc.code == "prior_publication_unresolved":
                saved = self.repository.require_manual_reconciliation(rich_id, claim.token, "duplicate_prior_publication_unresolved")
            else:
                saved = self.repository.defer_duplicate_guard(
                    rich_id, claim.token, creation_is_fresh=bool(context and context.creation_is_fresh),
                )
            if not saved:
                self.repository.fail(rich_id, claim.token, "duplicate guard deferral ownership was lost")
                return False
            logger.warning("[DUPLICATE-PUBLISH] rich_article_id=%s stage=pre_publish decision=defer code=%s", rich_id, exc.code)
            return exc.decision or DuplicateDecision(mode="enforce", stage="pre_publish", article_id=raw_id or 0, available=False, error=exc.code)
        except Exception as exc:
            logger.exception(
                "[WP-PUBLISH] rich_article_id=%s state=retryable error_type=%s",
                rich_id,
                type(exc).__name__,
            )
            self.repository.fail(
                rich_id,
                claim.token,
                safe_error_message(exc, "publication"),
            )
            return False
        except BaseException:
            try:
                self.repository.release_interrupted(rich_id, claim.token)
            except Exception:
                logger.exception(
                    "[PUBLISH-CLAIM] rich_article_id=%s claim=%s decision=release-failed",
                    rich_id,
                    claim_prefix(claim.token),
                )
            raise

    def _prepare_image(
        self,
        claim: PublicationClaim,
        publication_key: str,
    ) -> PublicationImage | None:
        row = claim.article
        rich_id = int(row["id"])
        media_id = _optional_int(row.get("wp_media_id"))
        metadata = _metadata_from_row(row)

        shared = media_id is not None and metadata.get('stock_library_reused') is True
        if media_id is not None:
            valid = (
                self.publisher.validate_shared_stock(media_id, metadata, row)
                if shared else self.publisher.external_media_exists(media_id)
            )
            if valid:
                logger.info(
                    '[WP-PUBLISH] rich_article_id=%s wp_media_id=%s state=reuse-media-local',
                    rich_id,
                    media_id,
                )
                return PublicationImage(external_id=media_id, metadata=metadata)
            if not self.repository.clear_media(rich_id, claim.token):
                raise RuntimeError("publication claim ownership was lost while clearing stale media")
            metadata = {}

        # Shared stock has no attachment key for this article. Select again if it changed.
        recovered_media_id = None if shared else self.publisher.find_external_media(publication_key)
        if recovered_media_id is not None:
            if not self.repository.save_media(
                rich_id,
                claim.token,
                recovered_media_id,
                metadata,
            ):
                raise RuntimeError("publication claim ownership was lost while recovering media")
            logger.info(
                "[WP-PUBLISH] rich_article_id=%s wp_media_id=%s state=reuse-media-wp-meta",
                rich_id,
                recovered_media_id,
            )
            return PublicationImage(external_id=recovered_media_id, metadata=metadata)

        uploaded_id, uploaded_metadata = self.image_preparer(row)
        if uploaded_id is None:
            return None

        external_error: Exception | None = None
        # A shared attachment's WordPress retry key belongs to its original publication.
        if uploaded_metadata.get('stock_library_reused') is not True:
            try:
                self.publisher.persist_external_media_identity(uploaded_id, publication_key)
            except Exception as exc:
                external_error = exc
        local_saved = self.repository.save_media(
            rich_id,
            claim.token,
            uploaded_id,
            uploaded_metadata,
        )
        if not local_saved:
            raise RuntimeError("uploaded media exists but local media state could not be saved")
        if external_error is not None:
            raise external_error
        return PublicationImage(external_id=uploaded_id, metadata=uploaded_metadata)

    def _complete_result(
        self,
        claim: PublicationClaim,
        result: PublicationResult,
    ) -> bool | None:
        rich_id = int(claim.article["id"])
        if not result.success:
            if result.deferred:
                self._last_deferral = result.error
                if result.error == STALE_BACKLOG:
                    changed = self.repository.require_manual_reconciliation(
                        rich_id, claim.token, STALE_BACKLOG,
                    )
                else:
                    changed = self.repository.defer_capacity(
                        rich_id, claim.token, result.error or QUOTA_EXHAUSTED,
                    )
                if not changed:
                    raise RuntimeError('publication claim ownership was lost while deferring creation')
                logger.info(
                    '[PUBLICATION-CAPACITY] rich_article_id=%s decision=deferred reason=%s',
                    rich_id, result.error,
                )
                return None
            if result.error == 'post_identity_manual_reconciliation_required':
                if not self.repository.require_manual_reconciliation(
                    rich_id, claim.token, result.error,
                ):
                    raise RuntimeError('publication ownership was lost while deferring reconciliation')
                logger.error(
                    '[WP-PUBLISH] rich_article_id=%s state=manual_review code=%s',
                    rich_id, result.error,
                )
                return False
            error = RuntimeError(result.error or "publisher returned an unsuccessful result")
            self.repository.fail(
                rich_id,
                claim.token,
                safe_error_message(error, "publication"),
            )
            return False
        if not self.repository.complete(rich_id, claim.token):
            raise RuntimeError("publication claim ownership was lost before completion")
        logger.info(
            "[WP-PUBLISH] rich_article_id=%s wp_post_id=%s wp_media_id=%s state=published",
            rich_id,
            result.external_id,
            result.media_external_id or claim.article.get("wp_media_id"),
        )
        return True


def _optional_int(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


def _metadata_from_row(row: Mapping[str, Any]) -> dict[str, Any]:
    value = row.get("wp_media_metadata_json")
    if not value:
        return {}
    if isinstance(value, dict):
        return dict(value)
    try:
        decoded = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}
