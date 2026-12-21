'''Exercise the V2 stock library through the WordPress image selection boundary.'''

from __future__ import annotations

import hashlib
import io
import json
import unittest
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from image_search import emergency, selection, vision
from image_search.downloader import inspect_image_bytes
from image_search.providers.pexels import PexelsProvider
from image_search.providers.pixabay import PixabayProvider
from publishing.wordpress import publisher, stock_library
from repositories.publication import PublicationRepository

from .test_featured_image_rescue import ARTICLE, FixtureProvider, stock
from .test_stock_image_vision import API_KEY, FixtureDownloads, google_response
from .test_stock_library import _row


_SITE = 'https://wp.example.org'


def _published_photo(media_id: int, asset: str, color: str) -> tuple[dict[str, Any], bytes]:
    '''Build a historical publication from normalized Pexels evidence and real JPEG bytes.'''
    source = f'https://www.pexels.com/photo/{asset.lower()}-coin-{media_id}/'
    candidate = PexelsProvider(enabled=False).normalize_candidate({
        'id': media_id, 'url': source, 'alt': f'{asset} coin',
        'src': {'large2x': f'https://images.pexels.com/photos/{media_id}/pexels-photo-{media_id}.jpeg'},
        'photographer': 'Fixture Creator', 'photographer_url': 'https://www.pexels.com/@fixture/',
        'width': 1536, 'height': 1024,
    }, f'{asset} coin', 0)
    assert candidate is not None
    candidate.final_score = 0.95
    photo = Image.new('RGB', (1536, 1024), 'gray')
    ImageDraw.Draw(photo).ellipse((100, 100, 900, 900), fill=color)
    buffer = io.BytesIO()
    photo.save(buffer, 'JPEG')
    crop = buffer.getvalue()
    downloaded = inspect_image_bytes(crop)
    _, _, metadata = publisher._candidate_stock_content(
        candidate, downloaded, (crop, {'width': 1536, 'height': 1024}),
    )
    return {
        'wp_post_id': media_id + 100, 'wp_post_url': f'{_SITE}/articles/{media_id}/',
        'stock_used_at': '2020-01-01',
        'wp_media_id': media_id, 'wp_media_metadata_json': json.dumps(metadata),
    }, crop


class StockLibraryPublishingTests(unittest.TestCase):
    '''Search fresh providers, review reusable crops and observe the final media choice.'''

    def setUp(self) -> None:
        '''Isolate Vision state and replace network and database boundaries only.'''
        state = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(
            publisher, WP_API_URL=_SITE, IMAGE_SEARCH_ENGINE='v2',
            IMAGE_SOURCE_MODE='hybrid', IMAGE_SOURCE_PRIORITY='stock_first',
            USE_SOURCE_IMAGES=False, PRIMARY_IMAGE_PROVIDER='grok',
            IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=True,
            IMAGE_GENERATION_ON_PROVIDER_ERROR=False, IMAGE_REQUIRE_FEATURED_IMAGE=True,
            IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED=True, IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT=10,
            IMAGE_STOCK_LIBRARY_REUSE_ENABLED=True,
            STOCK_IMAGE_VISION_MODE='shadow', STOCK_IMAGE_VISION_SCOPE='stock',
            STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT=100, GOOGLE_CLOUD_VISION_API_KEY=API_KEY,
            WRITABLE_STATE_DIR=Path(state),
        ))
        for module in (selection, emergency):
            self.enterContext(patch.object(module, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True))
        self.provider = FixtureProvider('pexels')
        direct, self.direct_crop = _published_photo(701, 'Bitcoin', 'navy')
        thematic, self.thematic_crop = _published_photo(702, 'Cryptocurrency', 'yellow')
        self.history = self.enterContext(patch.object(
            PublicationRepository, 'recent_published_stock', return_value=[direct, thematic],
        ))
        self.load = self.enterContext(patch.object(
            stock_library, 'load_stock_attachment', side_effect=self._load_crop,
        ))
        self.google = self.enterContext(patch.object(vision.requests, 'post'))
        self.google.side_effect = [google_response(('Curlew', 0.98)), google_response(('Cryptocurrency', 0.94))]
        self.generate = self.enterContext(patch.object(publisher, '_generated_image_content', return_value=None))
        self.upload = self.enterContext(patch.object(publisher, 'upload_media'))
        self.details = self.enterContext(patch.object(publisher, 'set_media_details'))
        self.wp_post = self.enterContext(patch.object(publisher.session, 'post'))

    def _load_crop(self, media_id: int, metadata: dict[str, Any]) -> bytes:
        '''Return the exact crop for the selected attachment, independent of retrieval order.'''
        self.assertEqual(metadata['asset_key'], f'pexels:{media_id}')
        return {701: self.direct_crop, 702: self.thematic_crop}[media_id]

    def _select(self, downloads: FixtureDownloads | None = None) -> tuple[int | None, dict[str, Any]]:
        '''Use the public publisher path with the same Bitcoin story in each scenario.'''
        search = partial(
            selection.search_images, providers=[self.provider], downloader=downloads or FixtureDownloads([]),
            local_usage=[], recent_wp_usage=[],
        )
        with patch.object(publisher, 'search_images', side_effect=search):
            return publisher.upload_image(None, ARTICLE['title'], ARTICLE['hashtags'], article=ARTICLE)

    def _assert_reuse(self, metadata: dict[str, Any], media_id: int, relevance: str) -> None:
        '''Reusing an attachment must preserve the stock credit without writing shared media.'''
        self.assertTrue(self.provider.calls)
        self.history.assert_called_once()
        self.assertIs(metadata['stock_library_reused'], True)
        self.assertEqual(metadata['stock_library_status'], 'selected')
        self.assertEqual(metadata['stock_relevance'], relevance)
        self.assertEqual(metadata['asset_key'], f'pexels:{media_id}')
        self.assertEqual(metadata['final_image_source'], 'pexels')
        self.assertIn('Fixture Creator', metadata['attribution_text'])
        self.generate.assert_not_called()
        self.upload.assert_not_called()
        self.details.assert_not_called()
        self.wp_post.assert_not_called()

    def _try_recent_pixabay(self, threshold: float) -> None:
        '''A retained publication must prevent a fresh upload even with empty local state.'''
        item = stock('pixabay', '2007769', 0.92, variant='-new')
        item.provider_threshold = threshold
        item.subject_text, item.photo_description = 'bitcoin, cryptocurrency', 'bitcoin'
        self.provider = FixtureProvider('pixabay', [item])
        recent = _row(2007769, 'bitcoin', provider='pixabay', subject_text=item.subject_text)
        recent.update(wp_media_id=7910, wp_post_url=f'{_SITE}/last/', stock_used_at=datetime.now(timezone.utc))
        self.history.return_value.insert(0, recent)
        downloads = FixtureDownloads([(item, 'orange')])
        with self.assertLogs('image_search.selection', level='INFO') as records:
            media_id, metadata = self._select(downloads)
        self.assertTrue(any('pixabay' in line for line in records.output))
        self.assertEqual(downloads.calls, [])
        self.assertEqual(metadata['emergency_download_attempts'], 0)
        self.assertEqual(media_id, 701)
        self._assert_reuse(metadata, 701, 'direct')

    def test_recent_pixabay_cannot_be_uploaded_in_strict(self) -> None:
        '''A high score cannot authorize a sixth copy of the same Bitcoin asset.'''
        self._try_recent_pixabay(0.0)

    def test_recent_pixabay_cannot_be_uploaded_in_rescue(self) -> None:
        '''The below-threshold path must use the same durable cooldown.'''
        self._try_recent_pixabay(1.5)

    def test_fresh_strict_match_still_precedes_library(self) -> None:
        '''A new strict match needs no attachment lookups or emergency downloads.'''
        item = stock('pexels', '8521', 0.95)
        item.subject_text = item.photo_description = 'Bitcoin coin'
        self.provider.items = [item]
        self.upload.return_value = 8522
        with patch.object(publisher, 'STOCK_IMAGE_VISION_MODE', 'off'):
            media_id, metadata = self._select(FixtureDownloads([(item, 'orange')]))
        self.assertEqual(media_id, 8522)
        self.assertTrue(metadata['strict_stock_selected'])
        self.assertEqual(metadata['stock_library_status'], 'not_attempted')
        self.assertFalse(metadata['emergency_stock_rescue_attempted'])
        self.load.assert_not_called()
        self.upload.assert_called_once()
        self.generate.assert_not_called()

    def test_unverified_attachment_still_allows_fresh_safe_rescue(self) -> None:
        '''A broken attachment blocks generation without blocking a relevant rescue.'''
        item = stock('pexels', '8521', 0.65)
        item.subject_text = item.photo_description = 'Bitcoin coin'
        item.provider_threshold = 1.5
        self.provider.items = [item]
        self.upload.return_value = 8522
        self.load.side_effect = [None, None]
        with patch.object(publisher, 'STOCK_IMAGE_VISION_MODE', 'off'):
            media_id, metadata = self._select(FixtureDownloads([(item, 'orange')]))
        self.assertEqual(media_id, 8522)
        self.assertEqual(metadata['stock_library_status'], 'attachment_unavailable')
        self.assertTrue(metadata['emergency_selected'])
        self.assertEqual(metadata['stock_relevance'], 'direct')
        self.assertEqual(metadata['emergency_download_attempts'], 1)
        self.assertEqual(self.load.call_count, 2)
        self.upload.assert_called_once()
        self.generate.assert_not_called()

    def test_expired_pixabay_reuses_original_id_then_restarts_cooldown(self) -> None:
        '''Rediscover an older asset, reuse it once, then rotate without a new upload.'''
        photo = PixabayProvider(enabled=False).normalize_candidate({
            'id': 2007769, 'user': 'Fixture Creator', 'tags': 'bitcoin, cryptocurrency',
            'pageURL': 'https://pixabay.com/photos/bitcoin-2007769/',
            'largeImageURL': 'https://cdn.pixabay.com/photo/2017/01/01/00/00/bitcoin-2007769.jpg',
            'imageWidth': 2400, 'imageHeight': 1600,
        }, 'Bitcoin', 0)
        assert photo is not None
        photo.provider_threshold = 0.0
        self.provider = FixtureProvider('pixabay', [photo])
        downloads = FixtureDownloads([(photo, 'orange')])
        crop = self.direct_crop
        _, _, original = publisher._candidate_stock_content(
            photo, inspect_image_bytes(crop), (crop, {'width': 1536, 'height': 1024}),
        )
        other = self.history.return_value[1]
        original_row = {
            'wp_media_id': 7883, 'wp_post_url': f'{_SITE}/old/', 'stock_used_at': '2020-01-01',
            'wp_media_metadata_json': json.dumps(original),
        }
        self.history.return_value = [original_row, other]
        self.load.side_effect = [crop, self.thematic_crop]
        with self.assertLogs('image_search.selection', level='INFO') as logs:
            media_id, metadata = self._select(downloads)
        self.assertTrue(any('published_stock_identity_reuse' in line for line in logs.output))
        self.assertEqual(media_id, 7883)
        self.assertTrue(metadata['stock_library_reused'])
        self.assertEqual(metadata['stock_library_status'], 'selected')
        self.assertEqual(metadata['asset_key'], 'pixabay:2007769')
        self.assertEqual(metadata['credit_text'], photo.attribution_text)
        self.assertEqual(metadata['prepared_sha256'], original['prepared_sha256'])

        # Simulate another worker reading the published reference with an empty local cache.
        self.history.return_value.insert(0, {
            **original_row, 'wp_post_url': f'{_SITE}/new/', 'stock_used_at': datetime.now(timezone.utc),
            'wp_media_metadata_json': json.dumps(metadata),
        })
        self.provider = FixtureProvider('pixabay', [photo])
        second_id, second = self._select(downloads)
        self.assertEqual(second_id, 702)
        self.assertEqual(second['asset_key'], 'pexels:702')
        self.assertTrue(second['stock_library_reused'])
        self.assertEqual([call.args[0] for call in self.load.call_args_list], [7883, 702])
        self.assertEqual(downloads.calls, [])
        self.generate.assert_not_called()
        self.upload.assert_not_called()
        self.details.assert_not_called()
        self.wp_post.assert_not_called()

    def test_identical_final_crop_is_blocked_before_upload(self) -> None:
        '''An alternate frame can differ at download yet produce an identical final JPEG.'''
        item = stock('pexels', '799', 0.95)
        item.subject_text = item.photo_description = 'Bitcoin coin'
        item.provider_threshold = 0.0
        self.provider.items = [item]
        downloads = FixtureDownloads([(item, 'green')])
        crop = publisher._cover_bytes_to_1536x1024(
            downloads.images[item.usable_url], min_width=publisher.IMAGE_MIN_WIDTH, min_height=publisher.IMAGE_MIN_HEIGHT,
        )
        assert crop is not None
        old = _row(798, prepared_sha256=hashlib.sha256(crop[0]).hexdigest())
        old.update(wp_post_url=f'{_SITE}/last/', stock_used_at=datetime.now(timezone.utc))
        self.history.return_value.insert(0, old)
        with self.assertLogs('image_search.selection', level='INFO') as records:
            media_id, metadata = self._select(downloads)
        self.assertTrue(any('duplicate_content' in line for line in records.output))
        self.assertEqual(downloads.calls, [item.usable_url])
        self.assertEqual(media_id, 701)
        self._assert_reuse(metadata, 701, 'direct')
        self.google.assert_called_once()

    def test_history_outage_cannot_bypass_duplicate_checks(self) -> None:
        '''If durable history is unreadable, defer publication without making external calls.'''
        self.history.side_effect = RuntimeError('fixture outage')
        item = stock('pexels', '701', 0.98)
        item.subject_text = item.photo_description = 'Bitcoin coin'
        self.provider.items = [item]
        media_id, metadata = self._select(FixtureDownloads([(item, 'navy')]))
        self.assertIsNone(media_id)
        self.assertEqual(metadata['generation_blocked_reason'], 'stock_library_unavailable')
        self.assertFalse(metadata['stock_search_exhausted'])
        self.assertEqual(self.provider.calls, [])
        self.generate.assert_not_called()
        self.upload.assert_not_called()
        self.google.assert_not_called()

    def test_empty_search_shadow_keeps_original_attachment(self) -> None:
        '''Shadow reports the wildlife mismatch while keeping the direct image.'''
        with self.assertLogs('image_search.vision', level='INFO') as logs:
            media_id, metadata = self._select()
        self.assertEqual(media_id, 701)
        self._assert_reuse(metadata, 701, 'direct')
        self.google.assert_called_once()
        self.load.assert_called_once()
        self.assertEqual(self.load.call_args.args[0], 701)
        self.assertTrue(any(
            '[IMG-VISION]' in line and 'route=library' in line and 'decision=would_reject' in line
            and 'reason=wildlife_bird' in line for line in logs.output
        ))

    def test_unavailable_provider_enforce_uses_second_attachment_before_generation(self) -> None:
        '''A strong wildlife conflict moves to thematic stock even during a provider outage.'''
        self.provider.failure = True
        with (
            patch.object(publisher, 'STOCK_IMAGE_VISION_MODE', 'enforce'),
            self.assertLogs('image_search.vision', level='INFO') as logs,
        ):
            media_id, metadata = self._select()
        self.assertEqual(media_id, 702)
        self._assert_reuse(metadata, 702, 'thematic')
        self.assertEqual([call.args[0] for call in self.load.call_args_list], [701, 702])
        self.assertEqual(self.google.call_count, 2)
        decisions = [line for line in logs.output if '[IMG-VISION]' in line and 'route=library' in line]
        self.assertEqual(len(decisions), 2)
        self.assertIn('decision=reject', decisions[0])
        self.assertIn('reason=wildlife_bird', decisions[0])
        self.assertIn('decision=abstain', decisions[1])

    def test_rediscovered_photo_gets_one_vision_check_on_its_shared_attachment(self) -> None:
        '''A known photo must be checked on its actual crop without downloading another copy.'''
        item = stock('pexels', '701', 0.95, variant='-new')
        item.subject_text = item.photo_description = 'Bitcoin coin'
        item.provider_threshold = 0.0
        self.provider.items = [item]
        downloads = FixtureDownloads([(item, 'green')])
        with patch.object(publisher, 'STOCK_IMAGE_VISION_MODE', 'enforce'):
            media_id, metadata = self._select(downloads)
        self.assertEqual(downloads.calls, [])
        self.assertEqual(media_id, 702)
        self._assert_reuse(metadata, 702, 'thematic')
        self.assertEqual([call.args[0] for call in self.load.call_args_list], [701, 702])
        self.assertEqual(self.google.call_count, 2)

    def test_all_eligible_attachments_checked_before_generation(self) -> None:
        '''Confirmed mismatches, unlike read errors, can rule out the entire library.'''
        events = Mock()
        events.attach_mock(self.load, 'read')
        events.attach_mock(self.generate, 'generate')
        self.google.side_effect = [google_response(('Curlew', 0.98)), google_response(('Curlew', 0.98))]
        with patch.object(publisher, 'STOCK_IMAGE_VISION_MODE', 'enforce'):
            media_id, metadata = self._select()
        self.assertIsNone(media_id)
        self.assertFalse(metadata.get('stock_library_reused'))
        self.assertTrue(metadata['stock_search_exhausted'])
        self.assertTrue(metadata['emergency_exhausted'])
        self.assertEqual(metadata['stock_library_status'], 'exhausted')
        self.assertTrue(metadata['final_generation_rescue_allowed'])
        self.assertEqual(self.google.call_count, 2)
        self.assertEqual([(name, args[0]) for name, args, _ in events.mock_calls], [
            ('read', 701), ('read', 702), ('generate', 'grok'), ('generate', 'openai'),
        ])

    def test_unavailable_attachments_block_paid_fallback(self) -> None:
        '''Unverified WordPress crops do not count as evidence against stock.'''
        self.load.side_effect = [None, None]
        media_id, metadata = self._select()
        self.assertIsNone(media_id)
        self.assertEqual(metadata['generation_blocked_reason'], 'stock_library_attachment_unavailable')
        self.assertEqual(self.load.call_count, 2)
        self.google.assert_not_called()
        self.generate.assert_not_called()

    def test_attachment_limit_leaves_unchecked_options(self) -> None:
        '''An unchecked second eligible photo blocks paid generation after one rejection.'''
        with (
            patch.object(stock_library, '_MAX_ATTACHMENT_CHECKS', 1),
            patch.object(publisher, 'STOCK_IMAGE_VISION_MODE', 'enforce'),
        ):
            media_id, metadata = self._select()
        self.assertIsNone(media_id)
        self.assertEqual(metadata['generation_blocked_reason'], 'stock_library_check_limit')
        self.load.assert_called_once()
        self.google.assert_called_once()
        self.generate.assert_not_called()

    def test_failed_attachment_still_allows_another_valid_library_image(self) -> None:
        '''An unavailable direct crop should not hide a credited thematic alternative.'''
        self.load.side_effect = [None, self.thematic_crop]
        media_id, metadata = self._select()
        self.assertEqual(media_id, 702)
        self.assertEqual([call.args[0] for call in self.load.call_args_list], [701, 702])
        self._assert_reuse(metadata, 702, 'thematic')

    def test_unavailable_library_cannot_trigger_paid_fallback(self) -> None:
        '''Even permissive historical settings cannot turn a database error into a miss.'''
        self.history.side_effect = RuntimeError('confidential connection details')
        for required in (False, True):
            with (
                self.subTest(required=required),
                patch.multiple(
                    publisher, IMAGE_REQUIRE_FEATURED_IMAGE=required, IMAGE_GENERATION_ON_PROVIDER_ERROR=True,
                    IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=False,
                ),
                self.assertLogs(level='INFO') as records,
            ):
                media_id, metadata = self._select()
                self.assertIsNone(media_id)
                self.assertEqual(metadata['generation_blocked_reason'], 'stock_library_unavailable')
                self.assertFalse(metadata['final_generation_rescue_allowed'])
                terminal = next(line for line in records.output if 'image_terminal' in line)
                self.assertIn('generation_attempts=none', terminal)
                self.assertIn('stock_library_status=unavailable', terminal)
                self.assertNotIn('confidential', ' '.join(records.output))
                self.generate.assert_not_called()

    def test_disabled_stock_stages_block_generation(self) -> None:
        '''Opt-out, disabled emergency rescue and a zero rescue budget all leave stock unverified.'''
        for setting, value in (
            ('IMAGE_STOCK_LIBRARY_REUSE_ENABLED', False),
            ('IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED', False),
            ('IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT', 0),
        ):
            with self.subTest(setting=setting), patch.object(publisher, setting, value):
                self.generate.reset_mock()
                media_id, metadata = self._select()
                self.assertIsNone(media_id)
                self.assertFalse(metadata.get('stock_library_reused'))
                self.history.assert_not_called()
                self.load.assert_not_called()
                self.google.assert_not_called()
                self.assertFalse(metadata['final_generation_rescue_allowed'])
                self.assertIn(metadata['generation_blocked_reason'], {'stock_library_disabled', 'stock_rescue_disabled'})
                self.generate.assert_not_called()
