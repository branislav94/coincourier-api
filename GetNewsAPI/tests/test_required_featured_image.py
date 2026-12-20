'''Offline publication checks for required automatic V2 images.'''

from contextlib import ExitStack
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from GetNewsAPI.tests.test_durable_state import ARTICLE, FakeClaimDatabase
from publishing.models import PublicationResult
from publishing.service import RequiredFeaturedImageUnavailable, build_publication_key
from publishing.wordpress import publisher
from repositories.publication import PublicationRepository
from repositories.publication_capacity import CapacityAlreadyAttempted


MISSING = (None, {'final_image_failure': True})
SELECTED = (71, {'final_image_failure': False})


class RequiredFeaturedImageTests(unittest.TestCase):
    '''Exercise real claims and reconciliation without a database or network.'''

    def setUp(self) -> None:
        '''Keep the two entry paths isolated from external services.'''
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.database = FakeClaimDatabase()
        self.row = self.database.rich
        self.row['publication_key'] = build_publication_key(8, 3, ARTICLE['news_url'])
        self.repository = Mock(wraps=PublicationRepository(connect=self.database.connect))
        self.repository.save_identity.return_value = True
        self.repository.save_media.return_value = True
        self.repository.require_manual_reconciliation.return_value = True
        self.repository.get_external_post_state.return_value = ARTICLE
        stack.enter_context(patch.multiple(
            publisher, IMAGE_REQUIRE_FEATURED_IMAGE=True, IMAGE_SEARCH_ENGINE='v2',
            IMAGE_SOURCE_MODE='hybrid', IMAGE_SOURCE_PRIORITY='stock_first',
            PUBLISH_DURABLE_STATE_ENABLED=True, PUBLISH_DAILY_HARD_CAP_ENABLED=False,
            DUPLICATE_ENFORCEMENT_MODE='off', PublicationRepository=Mock(return_value=self.repository),
            _get_lock=Mock(return_value=True), _release_lock=Mock(return_value=True),
            _count_due_now=Mock(return_value=2),
        ))
        stack.enter_context(patch.dict(publisher.os.environ, {'PUBLISH_BATCH_MAX': '2'}))
        stack.enter_context(patch.object(publisher.mysql.connector, 'connect'))
        stack.enter_context(patch.multiple(
            publisher.WordPressPublisher, _validate_yoast=Mock(),
            find_external_media=Mock(return_value=None), persist_external_media_identity=Mock(),
        ))
        self.mark = stack.enter_context(patch.object(publisher, 'mark_news_as_published'))
        self.upload = stack.enter_context(patch.object(publisher, 'upload_image', return_value=MISSING))
        self.publish = stack.enter_context(patch.object(
            publisher.WordPressPublisher, 'publish',
            return_value=PublicationResult(success=True, external_id=72, media_external_id=71),
        ))

    def test_retry_in_later_invocation_only(self) -> None:
        '''One fresh image failure is retryable without publishing or consuming a CREATE.'''
        self.upload.side_effect = [MISSING, SELECTED]
        result = publisher.publish_news_to_wp()
        self.assertEqual(result, {'status': 'failed', 'attempted': 1, 'failed': 1, 'succeeded': 0})
        self.assertEqual(self.row['publish_status'], 'retryable')
        self.assertEqual(self.row['publish_last_error'], RequiredFeaturedImageUnavailable.code)
        self.assertEqual(self.row['publish_attempt_count'], 1)
        self.assertIsNone(self.row['publish_claim_token'])
        self.publish.assert_not_called()
        self.repository.save_media.assert_not_called()
        self.repository.complete.assert_not_called()
        self.assertEqual(publisher.publish_news_to_wp()['succeeded'], 1)
        self.assertEqual(self.row['publish_attempt_count'], 2)
        self.assertEqual(self.row['published'], 1)
        self.assertEqual(self.publish.call_args.args[1].external_id, 71)
        self.publish.assert_called_once()

    def test_second_image_failure_requires_review(self) -> None:
        '''No unbounded automatic retries if media remain unavailable.'''
        for _ in range(2):
            self.assertEqual(publisher.publish_news_to_wp()['failed'], 1)
        self.publish.assert_not_called()
        self.repository.fail.assert_called_once()
        self.repository.require_manual_reconciliation.assert_called_once_with(
            8, self.row['publish_claim_token'], 'required_featured_image_retry_exhausted',
        )

    def test_interrupted_or_ambiguous_attempt_never_gets_creation_permission(self) -> None:
        '''Stale markers cannot override prior creation or a recovered claim.'''
        initial = dict(self.row)
        for change in (
            {'publish_status': 'pending'}, {'publish_status': 'claimed', 'publish_claimed_at': 'expired'},
            {'wp_post_url': 'https://example.invalid/post'}, {'wp_post_created_at': 'unknown'},
            {'publication_key': None}, {'publish_attempt_count': 2}, {'raw_article_id': 99},
            {'publish_last_error': 'TimeoutError: publication failed'},
        ):
            with self.subTest(change=change):
                self.row.update(initial)
                self.row.update(publish_status='retryable', publish_attempt_count=1,
                                publish_last_error=RequiredFeaturedImageUnavailable.code)
                self.row.update(change)
                self.assertEqual(publisher.publish_news_to_wp()['failed'], 1)
        self.upload.assert_not_called()
        self.publish.assert_not_called()

    def test_uncertain_create_after_retry_is_never_repeated(self) -> None:
        '''A remote operation cannot renew the pre-CREATE marker, even with the same exception.'''
        self.upload.side_effect = [MISSING, SELECTED]
        self.publish.side_effect = RequiredFeaturedImageUnavailable()
        for _ in range(3):
            self.assertEqual(publisher.publish_news_to_wp()['failed'], 1)
        self.assertEqual(self.upload.call_count, 2)
        self.publish.assert_called_once()
        self.repository.require_manual_reconciliation.assert_called_once()

    def test_retry_obeys_capacity_fence(self) -> None:
        '''A committed CREATE reservation blocks a retry before any more image work.'''
        self.row['source_publish_date'] = datetime.now(timezone.utc)
        capacity = Mock()
        capacity.snapshot.return_value.remaining = 1
        capacity.reserve.side_effect = [object(), CapacityAlreadyAttempted()]
        with (
            patch.object(publisher, 'PUBLISH_DAILY_HARD_CAP_ENABLED', True),
            patch('publishing.service.CapacityRepository', return_value=capacity),
        ):
            for _ in range(2):
                self.assertEqual(publisher.publish_news_to_wp()['failed'], 1)
        self.assertEqual(capacity.reserve.call_count, 2)
        capacity.begin_create.assert_not_called()
        self.upload.assert_called_once()
        self.publish.assert_not_called()
        self.repository.require_manual_reconciliation.assert_called_once()

    def test_linked_post_still_reconciles_first(self) -> None:
        '''An existing post always takes priority over an image retry marker.'''
        self.row.update(publish_status='retryable', publish_attempt_count=1, wp_post_id=72,
                        publish_last_error=RequiredFeaturedImageUnavailable.code)
        self.repository.save_external_post.return_value = True
        response = Mock(status_code=200)
        response.json.return_value = {
            'id': 72, 'type': 'post', 'status': 'publish', 'link': 'https://example.invalid/story',
        }
        with (
            patch.object(publisher, 'WP_API_URL', 'https://example.invalid'),
            patch.object(publisher.session, 'get', return_value=response) as get,
            patch.object(publisher.WordPressPublisher, '_write_yoast'),
        ):
            self.assertEqual(publisher.publish_news_to_wp()['succeeded'], 1)
        get.assert_called_once()
        self.upload.assert_not_called()
        self.publish.assert_not_called()

    def test_legacy_continues_without_marking_missing_image_published(self) -> None:
        '''Allow the next article in the batch to succeed.'''
        second = dict(ARTICLE, id=9, raw_article_id=4, news_url='https://example.invalid/second')
        self.upload.side_effect = [MISSING, SELECTED]
        with (
            patch.object(publisher, 'PUBLISH_DURABLE_STATE_ENABLED', False),
            patch.object(publisher, 'fetch_unpublished', return_value=[ARTICLE, second]),
        ):
            result = publisher.publish_news_to_wp()
        self.assertEqual(result, {'status': 'failed', 'attempted': 2, 'failed': 1, 'succeeded': 1})
        self.publish.assert_called_once()
        self.assertEqual(self.publish.call_args.args[2].rich_article_id, 9)
        self.mark.assert_called_once_with(second['news_url'])

    def test_nonautomatic_or_optional_paths_unchanged(self) -> None:
        '''Only terminal failures of required automatic V2 routes block publication.'''
        for settings in (
            {'IMAGE_REQUIRE_FEATURED_IMAGE': False}, {'IMAGE_SEARCH_ENGINE': 'v1'},
            {'IMAGE_SOURCE_MODE': 'source'}, {'IMAGE_SOURCE_MODE': 'openai'},
            {'IMAGE_SOURCE_PRIORITY': 'grok_only'}, {'IMAGE_SOURCE_PRIORITY': 'openai_only'},
        ):
            with self.subTest(settings=settings), patch.multiple(publisher, **settings):
                self.assertEqual(publisher._prepare_publication_image(ARTICLE), MISSING)

    def test_missing_or_invalid_media_cannot_pass_with_incomplete_metadata(self) -> None:
        '''Unknown outcomes must fail closed even if terminal diagnostics are missing.'''
        for outcome in ((None, {}), (0, {}), (-1, {}), (True, {}), (71, {'final_image_failure': True})):
            with self.subTest(outcome=outcome), self.assertRaises(RequiredFeaturedImageUnavailable):
                self.upload.return_value = outcome
                publisher._prepare_publication_image(ARTICLE)
