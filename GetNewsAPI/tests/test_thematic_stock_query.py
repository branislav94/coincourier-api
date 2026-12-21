'''Offline tests for the bounded thematic query in the V2 stock selector.'''
from __future__ import annotations

import unittest
from unittest.mock import patch

from GetNewsAPI.tests.test_featured_image_rescue import FixtureDownloader, FixtureProvider, stock
from image_search import emergency, selection
from image_search.models import ImageCandidate, ImageSearchResult
from image_search.provider import ProviderUnavailable
from image_search.queries import build_image_queries


ARTICLE = {'title': 'XRP Ledger activity rises', 'seo_focus': 'XRP settlement activity'}
THEMATIC_QUERY = 'cryptocurrency coins'


def photo(provider: str, asset: str, description: str, score: float = 0.95) -> ImageCandidate:
    '''Construct a licensed stock candidate with a provider-supplied description.'''
    candidate = stock(provider, asset, score)
    candidate.subject_text = description
    return candidate


class QueryProvider(FixtureProvider):
    '''Return known results or a sanitized provider failure for specific queries.'''

    def __init__(self, name: str, responses: dict[str, list[ImageCandidate] | None]) -> None:
        super().__init__(name)
        self.responses = responses

    def search(self, query: str) -> list[ImageCandidate]:
        self.calls.append(query)
        items = self.responses.get(query, [])
        if items is None:
            raise ProviderUnavailable(self.provider_name, 'edge_access_denied', status_code=403)
        for item in items:
            item.query = query
        return items


class ThematicStockQueryTests(unittest.TestCase):
    '''Exercise the extra search through the same ranking, download and rescue paths.'''

    def search(self, providers: list[FixtureProvider], *, article: dict[str, str] | None = None,
               enabled: bool = True, limit: int = 50,
               local_usage: list[dict[str, str]] | None = None) -> ImageSearchResult:
        '''Use deterministic scores and record every strict or rescue download.'''
        self.downloader = FixtureDownloader()

        def fixture_score(candidate: ImageCandidate, _article: dict) -> ImageCandidate:
            candidate.final_score = candidate.metadata['fixture_score']
            return candidate

        with patch.object(selection, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', enabled), \
                patch.object(selection, 'score_candidate', side_effect=fixture_score):
            return selection.search_images(
                article or ARTICLE, providers=providers, downloader=self.downloader,
                local_usage=local_usage or [], recent_wp_usage=[], global_candidate_limit=limit,
            )

    def test_staking_token_sale_uses_thematic_query_without_accepting_an_eth_chart(self) -> None:
        '''Replay DEV #7302 with a healthy provider and no exact stock illustration.'''
        article = {
            'title': 'Bit Digital Repays Galaxy Loan With LsETH Sale',
            'seo_focus': 'Bit Digital Galaxy loan repayment',
            'full_text': 'The company repaid its loan by selling 32,275.5 LsETH.',
        }
        queries = build_image_queries(article)
        chart = photo('pexels', '100', 'Ethereum price chart', 0.99)
        illustration = photo('pexels', '101', 'Ethereum coin', 0.84)
        provider = QueryProvider('pexels', {queries[0]: [chart], THEMATIC_QUERY: [illustration]})
        result = self.search([provider], article=article)
        self.assertEqual(provider.calls, [*queries, THEMATIC_QUERY])
        self.assertIs(result.candidate, illustration)
        self.assertEqual(illustration.metadata['stock_relevance'], 'thematic')
        self.assertEqual(self.downloader.calls, [('pexels', illustration.usable_url)])

    def test_new_healthy_results_share_the_existing_strict_gates_and_statistics(self) -> None:
        queries = build_image_queries(ARTICLE)
        small = photo('pexels', '10', 'Cryptocurrency coin')
        small.width = 200
        wrong = photo('pexels', '20', 'EUR/USD candlestick chart')
        no_license = photo('pexels', '30', 'Ethereum coin')
        no_license.license_url = ''
        good = photo('pexels', '40', 'Cryptocurrency coin')
        healthy = QueryProvider('pexels', {queries[0]: [small], THEMATIC_QUERY: [wrong, no_license, good]})
        unavailable = QueryProvider('pixabay', {queries[0]: None})
        with self.assertLogs(selection.logger, level='INFO') as logs:
            result = self.search([healthy, unavailable])
        self.assertEqual(healthy.calls, [*queries, THEMATIC_QUERY])
        self.assertEqual(unavailable.calls, [queries[0]])
        self.assertEqual(result.candidate, good)
        self.assertEqual(good.metadata['stock_relevance'], 'thematic')
        self.assertIn('pixabay', result.provider_failures)
        self.assertEqual(self.downloader.calls, [('pexels', good.usable_url)])
        stats = result.provider_stats['pexels']
        self.assertEqual((stats['raw'], stats['normalized'], stats['selected']), (4, 4, 1))
        self.assertEqual(stats['rejected_by_reason']['dimensions_rejected'], 1)
        self.assertEqual(stats['rejected_by_reason']['license_rejected'], 1)
        self.assertEqual(stats['rejected_by_reason']['relevance_no_subject_match'], 1)
        self.assertTrue(any('thematic_stock_query article=' in line for line in logs.output))

    def test_rescuable_result_from_any_provider_suppresses_extra_queries_for_all(self) -> None:
        queries = build_image_queries(ARTICLE)
        good = photo('pixabay', '5', 'Cryptocurrency coin', score=0.2)
        providers = [QueryProvider('pexels', {}), QueryProvider('pixabay', {queries[0]: [good]})]
        result = self.search(providers)
        self.assertEqual([p.calls for p in providers], [queries, queries])
        self.assertIsNone(result.candidate)
        with patch.object(emergency, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True):
            self.assertIs(emergency.rescue_images(result).candidate, good)

    def test_only_recent_stock_in_first_round_leaves_room_for_a_fresh_thematic_photo(self) -> None:
        '''A high-scoring duplicate cannot suppress discovery or spend the only download.'''
        queries = build_image_queries(ARTICLE)
        recent = photo('pexels', '15', 'Cryptocurrency coin', score=0.99)
        fresh = photo('pexels', '16', 'Cryptocurrency coin', score=0.85)
        provider = QueryProvider('pexels', {queries[0]: [recent], THEMATIC_QUERY: [fresh]})
        result = self.search([provider], local_usage=[{'asset_key': recent.asset_key}], limit=1)
        self.assertEqual(provider.calls, [*queries, THEMATIC_QUERY])
        self.assertEqual(result.rejection_counts['local_history_identity_reuse'], 1)
        self.assertIs(result.candidate, fresh)
        self.assertEqual(fresh.metadata['stock_relevance'], 'thematic')
        self.assertEqual(self.downloader.calls, [('pexels', fresh.usable_url)])

    def test_final_query_does_not_reintroduce_an_alias_of_a_rejected_photo(self) -> None:
        queries = build_image_queries(ARTICLE)
        original = photo('pexels', '17', 'Curlew wading at the edge of a pond')
        mislabeled = photo('pexels', '17', 'Cryptocurrency coin', score=0.99)
        good = photo('pexels', '18', 'Blockchain network diagram')
        provider = QueryProvider('pexels', {queries[0]: [original], THEMATIC_QUERY: [mislabeled, good]})
        result = self.search([provider])
        self.assertEqual(provider.calls, [*queries, THEMATIC_QUERY])
        self.assertIs(result.candidate, good)
        self.assertEqual(self.downloader.calls, [('pexels', good.usable_url)])

    def test_no_extra_query_for_rollback_noncrypto_or_an_already_sent_query(self) -> None:
        for article, enabled in (
            (ARTICLE, False),
            ({'title': 'City announces parks budget'}, True),
            ({**ARTICLE, 'seo_focus': THEMATIC_QUERY}, True),
        ):
            with self.subTest(article=article, enabled=enabled):
                provider = QueryProvider('pexels', {})
                self.search([provider], article=article, enabled=enabled)
                self.assertEqual(provider.calls, build_image_queries(article))

    def test_final_query_failure_preserves_initial_rows_and_incomplete_search(self) -> None:
        queries = build_image_queries(ARTICLE)
        bird = photo('pexels', '1', 'Curlew wading at the edge of a pond')
        provider = QueryProvider('pexels', {queries[0]: [bird], THEMATIC_QUERY: None})
        result = self.search([provider])
        self.assertEqual(provider.calls, [*queries, THEMATIC_QUERY])
        self.assertIsNone(result.candidate)
        self.assertEqual(result.provider_stats['pexels']['raw'], 1)
        self.assertEqual(result.provider_stats['pexels']['rejected_by_reason']['provider_failed'], 1)
        self.assertFalse(result.all_available_providers_exhausted)
        self.assertIn('status=403', result.provider_failures['pexels'])

    def test_extra_search_respects_existing_download_budget(self) -> None:
        good = photo('pexels', '4', 'Cryptocurrency coin')
        provider = QueryProvider('pexels', {THEMATIC_QUERY: [good]})
        result = self.search([provider], limit=0)
        self.assertIsNone(result.candidate)
        self.assertTrue(result.search_budget_exhausted)
        self.assertEqual(self.downloader.calls, [])
