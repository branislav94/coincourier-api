'''Exercise stock relevance for individual deliveries of one asset.'''

import unittest
from unittest.mock import patch

from GetNewsAPI.tests.test_emergency_stock_rescue import StaticDownloader, StaticProvider, candidate
from image_search import emergency, selection
from image_search.downloader import ImageDownloadError
from image_search.models import ImageCandidate, ImageSearchResult


class StockAliasEvidenceTests(unittest.TestCase):
    '''Exercise strict and rescue selection with the same provider evidence.'''

    def setUp(self) -> None:
        '''Require positive relevance and use fixture scores and download results.'''
        for module in (selection, emergency):
            self.enterContext(patch.object(module, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True))
            self.enterContext(patch.object(module, 'STOCK_IMAGE_SUBJECT_MODE', 'off'))
        self.enterContext(patch.object(selection, 'score_candidate', side_effect=lambda item, _: item))

    def select(self, items: list[ImageCandidate], loader: StaticDownloader, *, rescue: bool) -> ImageSearchResult:
        '''Set the score threshold to route the same candidates through either path.'''
        for item in items:
            item.provider_threshold = 1.0 if rescue else 0.5
        result = selection.search_images(
            {'title': 'XRP price outlook'},
            providers=[StaticProvider('pixabay', items)], downloader=loader,
            local_usage=[], recent_wp_usage=[],
        )
        if rescue:
            self.assertIsNone(result.candidate)
            return emergency.rescue_images(result, limit=1, enabled=True)
        return result

    def test_empty_record_preserves_eligible_alias(self) -> None:
        '''A higher-scoring empty record supplies neither evidence nor preferred delivery.'''
        for rescue in (False, True):
            for same_url in (False, True):
                with self.subTest(rescue=rescue, same_url=same_url):
                    empty = candidate('pixabay', 'empty', score=0.95, canonical='shared')
                    empty.subject_text = 'Photo by Fixture Creator'
                    described = candidate('pixabay', 'described', score=0.85, canonical='shared')
                    described.subject_text = 'A physical XRP coin on a desk'
                    if same_url:
                        empty.download_url = described.usable_url
                    downloader = StaticDownloader()
                    result = self.select([empty, described], downloader, rescue=rescue)
                    self.assertIs(result.candidate, described)
                    self.assertEqual(downloader.calls, [('pixabay', described.usable_url)])

    def test_empty_record_cannot_supply_alternate_url_after_download_failure(self) -> None:
        '''A credible description cannot be borrowed to retry an undescribed URL.'''
        for rescue in (False, True):
            with self.subTest(rescue=rescue):
                described = candidate('pixabay', 'described', score=0.95, canonical='shared')
                described.subject_text = 'XRP logo'
                empty = candidate('pixabay', 'empty', score=0.85, canonical='shared')
                downloader = StaticDownloader({described.usable_url: ImageDownloadError('http_404')})
                result = self.select([described, empty], downloader, rescue=rescue)
                result = emergency.rescue_images(result, enabled=True, limit=3)
                self.assertIsNone(result.candidate)
                self.assertEqual(downloader.calls, [('pixabay', described.usable_url)])

    def test_conflicting_description_blocks_transitively_linked_aliases(self) -> None:
        '''A mismatched caption blocks its asset regardless of score and provider order.'''
        for rescue in (False, True):
            for conflict in ('Curlew on a pond', 'BTC/USDT trading chart'):
                for reverse in (False, True):
                    with self.subTest(rescue=rescue, conflict=conflict, reverse=reverse):
                        good = candidate('pixabay', 'credible', score=0.95)
                        good.subject_text = 'XRP logo'
                        empty = candidate('pixabay', 'bridge', score=0.85)
                        bad = candidate('pixabay', 'conflict', score=0.75)
                        bad.subject_text = conflict
                        empty.identity_aliases = [good.asset_key, bad.asset_key]
                        alternative = candidate('pixabay', 'separate', score=0.65)
                        alternative.subject_text = 'XRP coin'
                        aliases = [bad, empty, good] if reverse else [good, empty, bad]
                        downloader = StaticDownloader()
                        result = self.select([*aliases, alternative], downloader, rescue=rescue)
                        self.assertIs(result.candidate, alternative)
                        self.assertEqual(downloader.calls, [('pixabay', alternative.usable_url)])
