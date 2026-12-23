"""Observe duplicate policy or serialize enforcement at publication."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import logging
from typing import Any, Callable, Iterator, Mapping

import config
import mysql.connector
from operations.locking import JobLockError, advisory_job_lock
from operations.models import DatabaseTarget
from repositories.duplicate_assessments import DuplicateAssessmentRepository

from .enforcement import DuplicateDecision, assess_duplicate_enforcement
from .filings import filing_reference, holding_report
from .lexical import token_set_jaccard
from .policy import AssessmentType, DuplicateAssessment


logger = logging.getLogger(__name__)


class PublicationDuplicateRejected(RuntimeError):
    def __init__(self, decision: DuplicateDecision) -> None:
        self.decision = decision
        super().__init__("publication_duplicate_rejected")


class PublicationDuplicateUnavailable(RuntimeError):
    def __init__(self, code: str, decision: DuplicateDecision | None = None) -> None:
        self.code = code
        self.decision = decision
        super().__init__(code)


class PublicationDuplicateGuard:
    """Enforcement holds one DB mutex through checks, media, CREATE and persistence.

    The additional conflict group also protects callers bypassing the ordinary
    one-shot job lock. A global publication mutex covers identical content with
    different or missing event IDs as well as shared provider-event identities.
    No SQL transaction remains open across image or WordPress network work.
    Shadow observes the semantic policy. The separate SEC filing opt-in
    also requires the mutex and respects the explicit off switch.
    """

    def __init__(
        self,
        raw_article_id: int | None,
        *,
        mode: str | None = None,
        repository: DuplicateAssessmentRepository | None = None,
        lock_factory: Callable[[], Any] | None = None,
        connection_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.raw_article_id = raw_article_id
        self.rich_article: Mapping[str, Any] = {}
        self.mode = str(config.DUPLICATE_ENFORCEMENT_MODE if mode is None else mode).strip().lower()
        if self.mode not in {"off", "shadow", "enforce"}:
            raise ValueError("invalid duplicate enforcement mode")
        self.filing_enabled = self.mode != 'off' and config.SEC_FILING_DEDUP_ENABLED
        self.repository = repository
        self.lock_factory = lock_factory
        self.connection_factory = connection_factory
        self.decision: DuplicateDecision | None = None
        self._held = False
        self._connection = None
        self._lock_name = ""

    @property
    def enabled(self) -> bool:
        return self.mode == 'enforce' or self.filing_enabled

    def _lock(self):
        def connect(_target):
            self._connection = (self.connection_factory or (lambda: mysql.connector.connect(**config.DB_CONFIG)))()
            return self._connection

        return advisory_job_lock(
            "duplicate-publication", DatabaseTarget.APP,
            environment={"DB_NAME": str(config.DB_CONFIG.get("database") or "")},
            timeout_seconds=1,
            connection_factory=connect,
        )

    @contextmanager
    def hold(self) -> Iterator["PublicationDuplicateGuard"]:
        if not self.enabled:
            yield self
            return
        with ExitStack() as stack:
            try:
                lock = stack.enter_context((self.lock_factory or self._lock)())
            except (mysql.connector.Error, JobLockError):
                raise PublicationDuplicateUnavailable("duplicate_publication_lock_unavailable") from None
            if not lock.acquired:
                raise PublicationDuplicateUnavailable("duplicate_publication_lock_busy")
            self._held = True
            self._lock_name = lock.name
            try:
                yield self
            finally:
                self._held = False

    def _check_filing(self) -> None:
        '''Audit a confirmed repeat separately from the raw-source policy.'''
        row, raw_id = self.rich_article, self.raw_article_id
        if not raw_id or (row.get('raw_article_id') or row.get('durable_raw_article_id')) != raw_id:
            return
        reference = filing_reference(row)
        if not reference:
            return
        cik, accession = reference
        holding = holding_report(row)
        repo = self.repository or DuplicateAssessmentRepository()
        for prior in repo.published_filings(raw_id, accession, config.DUPLICATE_LOOKBACK_HOURS):
            prior_raw, prior_rich, prior_wp = prior.get('raw_article_id'), prior.get('id'), prior.get('wp_post_id')
            if any(type(value) is not int or value <= 0 for value in (prior_raw, prior_rich, prior_wp)):
                continue
            if prior_raw == raw_id or prior_rich == row.get('id') or filing_reference(prior) != reference:
                continue
            exact = row['title'] == prior['title'] and row['full_text'] == prior['full_text']
            if not exact and (not holding or holding_report(prior) != holding):
                continue
            reason = 'identical_sec_copy' if exact else 'identical_sec_holding'
            assessment = DuplicateAssessment(
                assessment_type=AssessmentType.EXACT_DUPLICATE if exact else AssessmentType.SAME_EVENT_DUPLICATE,
                policy_version='sec-filing-v1', reason_codes=(reason,), event_identity_source='sec_accession',
                same_provider_article_id=False, same_event_id=False, same_canonical_url=False,
                same_content_hash=exact, title_token_jaccard=token_set_jaccard(row['title'], prior['title']),
                shared_entities=(holding.issuer, holding.asset) if holding else (),
                shared_numbers=(holding.amount,) if holding else (), shared_dates=(), publication_distance_hours=None,
            )
            audit = {
                'mode': 'enforce', 'stage': 'pre_publish', 'decision': 'reject_duplicate',
                'semantic_mode': self.mode, 'cik': cik, 'accession': accession,
                'canonical_rich_id': prior_rich, 'canonical_wp_id': prior_wp,
            }
            if repo.save_assessments(raw_id, [(prior_raw, assessment)], audit_context=audit) != 1:
                raise PublicationDuplicateUnavailable('filing_audit_unavailable')
            self.decision = DuplicateDecision(
                mode='enforce', stage='pre_publish', reject=True, article_id=raw_id,
                canonical_raw_id=prior_raw, canonical_rich_id=prior_rich, canonical_wp_id=prior_wp,
                assessment=assessment, audit=audit, counters={'exact_blocks' if exact else 'same_event_blocks': 1},
            )
            logger.info('[DUPLICATE-PUBLISH] raw_article_id=%s reason=%s canonical_wp_id=%s',
                        raw_id, reason, prior_wp)
            raise PublicationDuplicateRejected(self.decision)

    def check(self) -> None:
        if self.mode == "off":
            return
        if self.enabled and not self._held:
            raise PublicationDuplicateUnavailable("duplicate_publication_lock_not_held")
        if self.enabled and self._connection is not None:
            cursor = None
            try:
                cursor = self._connection.cursor()
                cursor.execute("SELECT IS_USED_LOCK(%s), CONNECTION_ID()", (self._lock_name,))
                owner = cursor.fetchone()
                if not owner or owner[0] != owner[1]:
                    raise PublicationDuplicateUnavailable("duplicate_publication_lock_lost")
            except mysql.connector.Error:
                raise PublicationDuplicateUnavailable("duplicate_publication_lock_lost") from None
            finally:
                if cursor is not None:
                    try:
                        cursor.close()
                    except mysql.connector.Error:
                        raise PublicationDuplicateUnavailable("duplicate_publication_lock_lost") from None
        if self.filing_enabled:
            try:
                self._check_filing()
            except mysql.connector.Error:
                raise PublicationDuplicateUnavailable('filing_assessment_unavailable') from None
        try:
            self.decision = assess_duplicate_enforcement(
                {"id": self.raw_article_id}, stage="pre_publish", mode=self.mode,
                repository=self.repository,
            )
        except Exception as error:
            if self.mode != "shadow":
                raise
            self.decision = None
            logger.warning(
                "[DUPLICATE-POLICY] article_id=%s stage=pre_publish mode=shadow "
                "decision=would_continue reason=assessment_unavailable error_type=%s",
                self.raw_article_id, type(error).__name__,
            )
            return
        if self.mode == "shadow":
            return
        if not self.decision.available:
            code = self.decision.error if self.decision.error == "prior_publication_unresolved" else "duplicate_assessment_unavailable"
            raise PublicationDuplicateUnavailable(code, self.decision)
        if self.decision.reject:
            raise PublicationDuplicateRejected(self.decision)
