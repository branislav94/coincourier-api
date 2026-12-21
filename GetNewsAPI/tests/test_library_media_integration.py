'''Check the shared attachment from stored stock evidence through the post payload.'''

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from image_search import emergency, selection
from image_search.provider import ProviderUnavailable
from publishing.service import PublishingService, RequiredFeaturedImageUnavailable
from publishing.wordpress import client, publisher, stock_attachment, stock_library
from repositories.publication import PublicationClaim, PublicationRepository

from .test_durable_state import ARTICLE as FRESH
from .test_featured_image_rescue import ARTICLE, FixtureProvider, stock
from .test_stock_image_vision import FixtureDownloads
from .test_stock_library import _row
from .test_stock_library_publishing import _SITE, _published_photo


class LibraryMediaIntegrationTests(unittest.TestCase):
    '''Exercise the real JPEG, credit, media identity and required publication checks offline.'''

    def setUp(self) -> None:
        '''Simulate a stock provider outage with one older credited WordPress attachment.'''
        history, crop = _published_photo(7333, 'Bitcoin', 'gold')
        history.update(wp_media_id=6421, stock_used_at=datetime.now(timezone.utc) - timedelta(days=65))
        self.original = json.loads(history['wp_media_metadata_json'])
        self.history = self.enterContext(patch.object(
            PublicationRepository, 'recent_published_stock', return_value=[history],
        ))
        self.provider = FixtureProvider('openverse', failure=True)
        self.enterContext(patch.multiple(
            selection, build_provider_registry=Mock(return_value=[self.provider]),
            load_image_usage=Mock(return_value=[]), load_recent_wp_image_usage=Mock(return_value=[]),
            IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE=True,
        ))
        self.enterContext(patch.multiple(
            stock_library, load_image_usage=selection.load_image_usage,
            load_recent_wp_image_usage=selection.load_recent_wp_image_usage,
        ))
        self.enterContext(patch.object(emergency, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True))
        self.enterContext(patch.multiple(
            publisher, WP_API_URL=_SITE, IMAGE_SEARCH_ENGINE='v2', IMAGE_SOURCE_MODE='hybrid',
            IMAGE_SOURCE_PRIORITY='stock_first', USE_SOURCE_IMAGES=False, IMAGE_REQUIRE_FEATURED_IMAGE=True,
            IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED=True, IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT=10,
            IMAGE_STOCK_LIBRARY_REUSE_ENABLED=True, STOCK_IMAGE_VISION_MODE='off',
            PUBLISH_DAILY_HARD_CAP_ENABLED=False, ensure_category=Mock(return_value=1),
            ensure_term=Mock(return_value=2), write_yoast_metadata=Mock(), record_image_usage=Mock(),
        ))
        self.enterContext(patch.object(client, 'API_BASE', _SITE))
        self.url = f'{_SITE}/wp-content/uploads/2026/08/pexels-search-image-23.jpg'
        self.get = self.enterContext(patch.object(client.session, 'get'))
        self.get.return_value.status_code = 200
        self.attachment = {
            'id': 6421, 'type': 'attachment', 'status': 'inherit', 'mime_type': 'image/jpeg',
            'media_details': {'width': 1536, 'height': 1024}, 'source_url': self.url,
            'alt_text': self.original['photo_description'], 'caption': {'raw': self.original['credit_text']},
            'description': {'raw': self.original['credit_text']},
        }
        self.get.return_value.json.return_value = self.attachment
        http = self.enterContext(patch.object(stock_attachment.requests, 'Session'))
        self.download = http.return_value.__enter__.return_value.get
        response = self.download.return_value.__enter__.return_value
        response.status_code, response.headers = 200, {}
        response.iter_content.return_value = [crop]
        self.post = self.enterContext(patch.object(publisher.session, 'post'))
        self.post.return_value.status_code = 201
        self.post.return_value.json.return_value = {'id': 8812, 'link': f'{_SITE}/new-post/'}
        wordpress = publisher.WordPressPublisher()
        self.enterContext(patch.object(wordpress, 'find_external_media', return_value=None))
        self.identity = self.enterContext(patch.object(wordpress, 'persist_external_media_identity'))
        self.upload = self.enterContext(patch.object(publisher, 'upload_media'))
        self.details = self.enterContext(patch.object(publisher, 'set_media_details'))
        self.generate = self.enterContext(patch.object(publisher, '_generated_image_content', return_value=None))
        self.repo = Mock(spec=PublicationRepository)
        self.repo.claim_next.return_value = PublicationClaim('claim', {**FRESH, **ARTICLE}, 1)
        self.service = PublishingService(
            self.repo, wordpress, publisher._prepare_publication_image, duplicate_mode='off', capacity_enabled=False,
        )

    def tearDown(self) -> None:
        '''Neither outcome may generate a new image or alter the original attachment.'''
        self.assertTrue(self.provider.calls)
        self.get.assert_called_once()
        self.assertEqual(self.get.call_args.args[0], f'{_SITE}/wp-json/wp/v2/media/6421')
        self.generate.assert_not_called()
        self.upload.assert_not_called()
        self.details.assert_not_called()
        self.identity.assert_not_called()

    def test_publication_preserves_attachment_id_credit_and_crop(self) -> None:
        '''The post must reference the shared WordPress ID, distinct from the stock ID.'''
        self.assertEqual(self.service.publish_due(1), {'attempted': 1, 'succeeded': 1, 'failed': 0})
        self.download.assert_called_once()
        self.assertEqual(self.download.call_args.args[0], self.url)
        self.repo.save_media.assert_called_once()
        rich_id, token, media_id, meta = self.repo.save_media.call_args.args
        self.assertEqual((rich_id, token, media_id), (ARTICLE['id'], 'claim', 6421))
        self.assertIs(meta['stock_library_reused'], True)
        self.assertEqual(meta['stock_library_status'], 'selected')
        self.assertEqual(meta['asset_key'], 'pexels:7333')
        self.assertEqual(meta['stock_library_source_post_id'], 7433)
        for key in ('credit_text', 'attribution_text', 'prepared_sha256'):
            self.assertEqual(meta[key], self.original[key])
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[0], f'{_SITE}/wp-json/wp/v2/posts')
        self.assertEqual(self.post.call_args.kwargs['json']['featured_media'], 6421)
        self.repo.complete.assert_called_once_with(ARTICLE['id'], 'claim')

    def test_pending_post_rotates_after_another_post_uses_saved_photo(self) -> None:
        '''A prior media selection is no exemption from a later same-site cooldown.'''
        used = _row(7750, prepared_sha256='a' * 64, stock_library_reused=True)
        used.update(wp_post_id=7751, wp_post_url=f'{_SITE}/recent/', stock_used_at=datetime.now(timezone.utc))
        self.history.return_value.insert(0, used)
        self.repo.claim_next.return_value.article.update(
            publish_status='quota_deferred', wp_media_id=7750, wp_media_metadata_json=used['wp_media_metadata_json'],
        )
        self.assertEqual(self.service.publish_due(1), {'attempted': 1, 'succeeded': 1, 'failed': 0})
        self.repo.clear_media.assert_called_once_with(ARTICLE['id'], 'claim')
        self.assertEqual(self.post.call_args.kwargs['json']['featured_media'], 6421)
        self.assertEqual(self.repo.save_media.call_args.args[3]['credit_text'], self.original['credit_text'])

    def test_changed_credit_blocks_creation_before_download(self) -> None:
        '''A modified caption must never be accepted as a verified library success.'''
        self.attachment['caption'] = {'raw': 'Credit removed'}
        self.assertEqual(self.service.publish_due(1), {'attempted': 1, 'succeeded': 0, 'failed': 1})
        self.download.assert_not_called()
        self.repo.save_media.assert_not_called()
        self.post.assert_not_called()
        self.repo.fail.assert_called_once_with(ARTICLE['id'], 'claim', RequiredFeaturedImageUnavailable.code)

    def test_local_usage_blocks_saved_photo_before_database_finalization(self) -> None:
        '''Respect a post already on WordPress while its SEO update is still pending.'''
        old = _row(7750, prepared_sha256='a' * 64, stock_library_reused=True)
        old.update(wp_post_id=7751, wp_post_url=f'{_SITE}/old/')
        self.history.return_value.append(old)
        selection.load_image_usage.return_value = [{'asset_key': 'pexels:7750', 'post_id': 8080}]
        self.repo.claim_next.return_value.article.update(
            publish_status='quota_deferred', wp_media_id=7750, wp_media_metadata_json=old['wp_media_metadata_json'],
        )
        self.assertEqual(self.service.publish_due(1), {'attempted': 1, 'succeeded': 1, 'failed': 0})
        self.repo.clear_media.assert_called_once_with(ARTICLE['id'], 'claim')
        self.assertEqual(self.post.call_args.kwargs['json']['featured_media'], 6421)

    def test_pending_eth_post_cannot_keep_previously_accepted_mixed_coins(self) -> None:
        '''Reassess a deferred photo under current rules and keep the focused replacement’s credit.'''
        mixed = _row(
            11279906, 'A collection of cryptocurrency coins and a smartphone displaying a digital trading platform.',
            source_page_url='https://www.pexels.com/photo/cryptocurrency-11279906/',
            stock_library_reused=True, stock_relevance='thematic', prepared_sha256='b' * 64,
        )
        mixed.update(wp_media_id=7916, wp_post_url=f'{_SITE}/older-photo/')
        focused, _ = _published_photo(7333, 'Ethereum', 'gold')
        focused['wp_media_id'] = 6421
        self.history.return_value = [focused, mixed]
        meta = json.loads(focused['wp_media_metadata_json'])
        self.attachment.update(
            alt_text=meta['photo_description'], caption={'raw': meta['credit_text']},
            description={'raw': meta['credit_text']},
        )
        self.repo.claim_next.return_value.article.update(
            title='Ethereum Wallet Moves 100000 ETH After Six Years Dormant',
            full_text='A previously inactive Ethereum wallet transferred 100000 ETH to 20 new addresses.',
            seo_focus='Ethereum wallet', hashtags='ethereum', publish_status='quota_deferred',
            wp_media_id=7916, wp_media_metadata_json=mixed['wp_media_metadata_json'],
        )
        self.assertEqual(self.service.publish_due(1), {'attempted': 1, 'succeeded': 1, 'failed': 0})
        self.repo.clear_media.assert_called_once_with(ARTICLE['id'], 'claim')
        self.assertEqual(self.post.call_args.kwargs['json']['featured_media'], 6421)
        self.assertEqual(self.repo.save_media.call_args.args[3]['credit_text'], meta['credit_text'])

    def test_verified_attachment_precedes_below_threshold_rescue_during_outage(self) -> None:
        '''A fresh rescue candidate cannot displace a verified direct match after strict misses.'''
        wikimedia = FixtureProvider('wikimedia')
        unavailable = ProviderUnavailable('wikimedia', 'invalid_response')
        candidate = stock('pexels', '9923', 0.4)
        candidate.provider_threshold = 1.5
        candidate.subject_text = candidate.photo_description = 'Bitcoin coin'
        pexels = FixtureProvider('pexels', [candidate])
        downloads = FixtureDownloads([(candidate, 'orange')])
        selection.build_provider_registry.return_value = [self.provider, wikimedia, pexels]
        with (
            patch.object(wikimedia, 'search', side_effect=unavailable) as search,
            patch.object(selection, 'ImageDownloader', return_value=downloads),
        ):
            outcome = self.service.publish_due(1)
        self.assertEqual(outcome, {'attempted': 1, 'succeeded': 1, 'failed': 0})
        search.assert_called()
        self.assertTrue(pexels.calls)
        self.assertEqual(downloads.calls, [])
        self.assertEqual(self.post.call_args.kwargs['json']['featured_media'], 6421)
        meta = self.repo.save_media.call_args.args[3]
        self.assertEqual(meta['asset_key'], 'pexels:7333')
        self.assertEqual(meta['stock_relevance'], 'direct')
        self.assertEqual(meta['stock_library_status'], 'selected')
        self.assertFalse(meta['emergency_stock_rescue_attempted'])
        self.assertFalse(meta['stock_search_exhausted'])
        self.assertFalse(meta['generation_attempts'])
        self.assertFalse(meta['final_image_failure'])
