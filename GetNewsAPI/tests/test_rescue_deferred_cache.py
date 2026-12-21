'''Exercise previously charged stock attempts when rescue exhausts its budget.'''
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from image_search.downloader import ImageDownloadError
from image_search.emergency import rescue_images
from image_search.models import DownloadedImage, ImageCandidate, ImageSearchResult, RescueValidationResult
from image_search.selection import search_images
from GetNewsAPI.tests import test_featured_image_rescue as publishing
from GetNewsAPI.tests.test_emergency_stock_rescue import StaticDownloader, StaticProvider, candidate, image


class DeferredCacheTests(unittest.TestCase):
    '''Keep stock attempts bounded and prevent previously used bytes from resurfacing.'''

    def stock(self, name: str, score: float) -> ImageCandidate:
        '''Build a described, below-threshold candidate for a crypto story.'''
        item = candidate('pexels', name, score=score)
        item.subject_text = 'A physical Bitcoin coin'
        return item

    def search(
        self, items: list[ImageCandidate], loader: StaticDownloader, recent: list[DownloadedImage],
    ) -> ImageSearchResult:
        '''Keep the test scores and exercise the real strict and rescue context.'''
        with patch('image_search.selection.score_candidate', side_effect=lambda item, _: item):
            return search_images(
                {'title': 'Bitcoin network upgrades'}, providers=[StaticProvider('pexels', items)],
                downloader=loader, local_usage=[{'content_sha256': photo.content_sha256} for photo in recent],
                recent_wp_usage=[],
            )

    def test_ten_attempts_exclude_recent_stock_without_an_eleventh_download(self) -> None:
        '''Eight duplicate photos and two failed downloads leave untried options and no usable crop.'''
        items = [self.stock(str(i), .70 - i / 100) for i in range(12)]
        cached = [image(item.asset_key.encode()) for item in items[:8]]
        loader = StaticDownloader({item.usable_url: ImageDownloadError('http_429') for item in items[8:10]})
        strict = self.search(items, loader, cached)
        validator = Mock(return_value=True)
        with patch('image_search.emergency.IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True):
            result = rescue_images(strict, post_download_validator=validator, limit=10)
        self.assertIsNone(result.candidate)
        self.assertEqual(loader.calls, [(item.provider, item.usable_url) for item in items[:10]])
        self.assertEqual(result.emergency_summary['emergency_attempts'], 10)
        self.assertEqual(result.emergency_summary['emergency_download_attempts'], 10)
        self.assertEqual(result.emergency_summary['emergency_cached_finishes'], 0)
        self.assertFalse(result.emergency_summary['emergency_exhausted'])
        for entry in result.rescue_context.entries[:8]:
            self.assertEqual(entry.hard_reason, 'local_history_sha_reuse')
            self.assertIsNone(entry.downloaded)
        validator.assert_not_called()

    def test_attribution_failure_advances_only_to_another_fresh_candidate(self) -> None:
        '''A failed metadata write never makes cached duplicates eligible to fill the gap.'''
        items = [self.stock(str(i), .70 - i / 100) for i in range(3)]
        loader = StaticDownloader()
        strict = self.search(items, loader, [image(items[0].asset_key.encode())])
        validator = Mock(side_effect=[RescueValidationResult(False, 'attribution_persistence_failed'), True])
        result = rescue_images(strict, post_download_validator=validator, limit=3)
        self.assertIs(result.candidate, items[2])
        self.assertEqual([call.args[0] for call in validator.call_args_list], items[1:])
        self.assertEqual(result.rescue_context.failed_transports[('pexels', items[1].usable_url)],
                         'attribution_persistence_failed')
        self.assertEqual(result.emergency_summary['emergency_cached_finishes'], 0)

    def test_failed_validation_and_recent_content_are_never_retried(self) -> None:
        '''Repeated rescue cannot retry a duplicate, a rejected image or an over-budget delivery.'''
        first, second, other = self.stock('recent', .65), self.stock('reject', .64), self.stock('untried', .63)
        downloaded = image(first.asset_key.encode())
        loader = StaticDownloader()
        strict = self.search([first, second, other], loader, [downloaded])
        validator = Mock(return_value=RescueValidationResult(False, 'vision_context_mismatch'))
        result = rescue_images(strict, post_download_validator=validator, limit=2)
        again = rescue_images(result, post_download_validator=validator, limit=2)
        self.assertIsNone(again.candidate)
        self.assertEqual(again.emergency_summary['emergency_cached_finishes'], 0)
        self.assertFalse(again.emergency_summary['emergency_exhausted'])
        self.assertEqual(loader.calls, [('pexels', first.usable_url), ('pexels', second.usable_url)])
        validator.assert_called_once()
        self.assertIs(validator.call_args.args[0], second)

    def test_publisher_never_uploads_a_cached_duplicate_after_limit(self) -> None:
        '''An untried fresh photo blocks paid fallback even after the allowed downloads were spent.'''
        items = [publishing.stock('pexels', str(i), .70 - i / 100) for i in range(2)]
        for item in items:
            item.subject_text = 'A gold Bitcoin coin'
        history = [{'content_sha256': image(items[0].asset_key.encode()).content_sha256}]
        fixture = publishing.FeaturedStockRescueTests()
        with (
            patch('image_search.emergency.IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True),
            fixture.route([publishing.FixtureProvider('pexels', items)], local_usage=history,
                          rescue_limit=1, require=True) as route,
        ):
            media_id, metadata = fixture.upload()
        self.assertIsNone(media_id)
        self.assertEqual(metadata['generation_blocked_reason'], 'stock_rescue_incomplete')
        self.assertTrue(metadata['final_image_failure'])
        self.assertEqual(metadata['emergency_cached_finishes'], 0)
        self.assertEqual(route.loader.calls, [('pexels', items[0].usable_url)])
        route.cover.assert_not_called()
        route.upload.assert_not_called()
        route.metadata.assert_not_called()
        route.generate.assert_not_called()

    def test_permissive_subject_settings_cannot_resurrect_a_duplicate(self) -> None:
        '''An unrelated cached photo stays excluded even if topic checks are disabled.'''
        bird, other = self.stock('bird', .65), self.stock('untried', .64)
        bird.subject_text = 'Curlew standing on a fence'
        loader = StaticDownloader()
        with (
            patch('image_search.emergency.IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', False),
            patch('image_search.emergency.STOCK_IMAGE_SUBJECT_MODE', 'off'),
        ):
            strict = self.search([bird, other], loader, [image(bird.asset_key.encode())])
            validator = Mock(return_value=True)
            result = rescue_images(strict, post_download_validator=validator, limit=1)
        self.assertIsNone(result.candidate)
        self.assertEqual(result.emergency_summary['emergency_cached_finishes'], 0)
        self.assertEqual(loader.calls, [('pexels', bird.usable_url)])
        validator.assert_not_called()
