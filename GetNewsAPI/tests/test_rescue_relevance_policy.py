"""Offline coverage for evidence and attempt accounting in emergency rescue."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from image_search.emergency import rescue_images
from image_search.rescue_relevance import rescue_relevance_match, rescue_relevance_reason
from image_search.topic_relevance import crypto_story
from image_search.selection import search_images
from GetNewsAPI.tests.test_emergency_stock_rescue import StaticDownloader, StaticProvider, candidate, image


class RescueRelevanceEvidenceTests(unittest.TestCase):
    def test_crypto_topic_uses_the_headline_or_opening_news_facts(self) -> None:
        '''An actual crypto story qualifies independently of SEO and category fields.'''
        for title, lead, expected in (
            ('Preprint models quantum key recovery', 'Researchers evaluated Ethereum transactions.', True),
            ('Solana validators vote on a network upgrade', '', True),
            ('Solana network upgrade goes live', '', True),
            ('New protocol goes live', 'The developers launched their stablecoin on Friday.', True),
            ('City approves a higher budget', 'The proposal funded local roads.', False),
            ('Mara Quinn dies at 85', 'Quinn was an early Bitcoin investor.', False),
            ('Stocks climb after inflation report', 'Bond yields fell as well.', False),
        ):
            article = {'title': title, 'lead': lead, 'category': 'crypto', 'seo_focus': 'bitcoin'}
            with self.subTest(title=title):
                self.assertEqual(crypto_story(article), expected)

    def test_visual_evidence_grades_independent_of_query_and_credit(self) -> None:
        '''Distinguish direct matches, thematic illustrations and misleading or absent evidence.'''
        row = candidate('pixabay', asset_id='topic')
        row.query = 'Bitcoin cryptocurrency'
        row.attribution_text = 'Bitcoin coin from Crypto Studio'
        row.creator_name = 'Crypto Studio'
        for title, description, expected in (
            ('Ethereum project expands', 'Ethereum coins', 'direct'),
            ('XRP price outlook', 'DOT logo on a Department of Transportation truck', 'relevance_no_subject_match'),
            ('XRP price outlook', 'A delivery truck beside an Avalanche rescue network in the Rocky Mountains', 'relevance_no_subject_match'),
            ('Bitcoin adoption expands', 'A Bitcoin ATM inside a convenience store', 'direct'),
            ('XRP adoption expands', 'A Bitcoin ATM inside a convenience store', 'relevance_no_subject_match'),
            ('Bitcoin adoption expands', 'A smartphone showing a Bitcoin balance', 'direct'),
            ('XRP fundraising expands', 'A cryptocurrency exchange on a mobile phone', 'thematic'),
            ('Ethereum project expands', 'Gold Bitcoin coin', 'relevance_no_subject_match'),
            ('Solana validators vote on upgrade', 'A hand holding Bitcoin', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'A pile of shiny Bitcoins', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'Several Bitcoins on a desk', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'A pile of assorted cryptocurrencies', 'thematic'),
            ('Ethereum project expands', 'Close-up of a physical Bitcoin', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'Bitcoin on a circuit board', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'Blockchain network diagram', 'thematic'),
            ('Ethereum project expands', 'Gold coin, Bitcoin, digital currency', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'Cryptocurrency, blockchain, coin', 'thematic'),
            ('Ethereum project expands', 'A bird perched on a fence. Tags: bitcoin coin', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'curlew, bitcoin coin, cryptocurrency', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'city street, bitcoin coin, market', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'A cash register. Photo by Bitcoin Studio', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'Crypto Studio', 'relevance_no_description'),
            ('Ethereum project expands', 'A trader using a laptop', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'A logo on a delivery truck passing a Bitcoin conference', 'relevance_no_subject_match'),
            ('Ethereum project expands', 'Grass https://example.org/crypto-coins', 'relevance_no_subject_match'),
            ('Bank issues regional mortgage report', 'Bitcoin coin', 'relevance_no_subject_match'),
            ('XRP long liquidations rise', 'Bitcoin/Tether trading screen with a price chart', 'relevance_no_subject_match'),
            ('XRP Ledger activity declines', 'Bitcoin, upward arrow, cryptocurrency', 'relevance_no_subject_match'),
            ('XRP liquidations rise amid broader Bitcoin volatility', 'BTC/USDT trading chart', 'relevance_no_subject_match'),
            ('XRP liquidations rise amid broader Bitcoin volatility', 'A gold Bitcoin coin', 'relevance_no_subject_match'),
            ('XRP trades against Bitcoin', 'BTC trading chart', 'direct'),
            ('XRP price outlook', 'Candlestick chart on a screen', 'direct'),
            ('XRP price outlook', 'AAPL stock price chart', 'relevance_no_subject_match'),
            ('XRP price outlook', 'Apple stock candlestick chart', 'relevance_no_subject_match'),
            ('XRP price outlook', 'S&P 500 trading chart', 'relevance_no_subject_match'),
            ('XRP price outlook', 'A trading chart for crude oil prices', 'relevance_no_subject_match'),
            ('XRP price outlook', 'Ethereum price graph', 'relevance_no_subject_match'),
            ('XRP price outlook', 'EUR/USD candlestick chart', 'relevance_no_subject_match'),
        ):
            with self.subTest(title=title, description=description):
                row.subject_text = description
                self.assertEqual(rescue_relevance_match(row, {'title': title}), expected)

    def test_provider_description_needs_a_specific_visual_connection(self):
        row = candidate("pixabay", asset_id="fixture")
        row.query = "Bitcoin cryptocurrency"
        row.creator_name = "Federal Reserve"
        row.attribution_text = "Bitcoin coin credited to Federal Reserve"
        row.photo_description = "Bitcoin coin"
        cases = (
            ("Treasury company buys 500 BTC", "", "relevance_no_description"),
            ("Treasury company buys 500 BTC", "buy, market, apples", "relevance_no_subject_match"),
            ("Bitcoin drops amid a selloff", "drop, splash, water", "relevance_no_subject_match"),
            ("Bitcoin cold wallet update", "fox, cold, wildlife", "relevance_no_subject_match"),
            ("Bitcoin quantum concerns", "wormhole, galaxy, quantum", "relevance_no_subject_match"),
            ("Bitcoin Quantum Warnings", "space illustration, quantum warnings", "relevance_no_subject_match"),
            ("Bitcoin sells off", "wildlife https://photos.example/?subject=bitcoin", "relevance_no_subject_match"),
            ("Federal Reserve releases its statement", "bird photo by Federal Reserve", "relevance_no_subject_match"),
            ("Bitcoin reserves expanded", "A red fox. Photograph by Bitcoin Studio.", "relevance_no_subject_match"),
            ("Strategy Inc. buys 500 BTC", "Water on a window. Source: Strategy Inc.", "relevance_no_subject_match"),
            ("CoinShares publishes its Bitcoin report", "CoinShares office building", ""),
            ("Federal Reserve releases its statement", "Federal Reserve", "relevance_no_description"),
            ("Treasury company buys 500 BTC", "A gold Bitcoin coin", ""),
            ("Bitcoin falls in a selloff", "Candlestick trading chart", ""),
            ("Bitcoin drops below $50,000", "Financial graph", ""),
            ("Bitcoin network reports a $50,000 grant", "Financial graph", "relevance_no_subject_match"),
            ("Bitcoin changes its cold wallets", "Hardware wallet", ""),
            ("Officials open a farmers’ market", "apples, farmer's market, buy", ""),
        )
        for title, description, expected in cases:
            with self.subTest(title=title, description=description):
                row.subject_text = description
                self.assertEqual(rescue_relevance_reason(row, {"title": title}), expected)

        for title, lead, description in (
            ("Washington issues a statement", "The Federal Reserve released its report.",
             "Federal Reserve building in Washington"),
            ("Mine to expand its operations", "<p>Bitcoin miners secured a new electricity supply.</p>",
             "high voltage pylon, electricity"),
            ("Bitcoin mining and the local electricity grid", "", "Transmission pylons"),
            ("Executive explains the latest score", "Jamie Dimon discussed the forecasts.",
             "Jamie Dimon speaking at a podium"),
        ):
            with self.subTest(lead=lead, description=description):
                row.creator_name = "Fixture Photographer"
                row.subject_text = description
                self.assertEqual(rescue_relevance_reason(row, {"title": title, "full_text": lead}), "")


    def test_named_subject_needs_a_depiction_instead_of_a_location_or_credit(self):
        row = candidate("pixabay", asset_id="named-subject")
        for title, lead, description, expected in (
            ("Coinbase updates Bitcoin custody", "Coinbase issued its statement in San Francisco.",
             "A curlew wading at the edge of a pond in San Francisco", "relevance_no_subject_match"),
            ("Coinbase updates Bitcoin custody in San Francisco", "",
             "Official seal of San Francisco on a wall.", "relevance_no_subject_match"),
            ("Binance changes cold wallets", "The exchange reorganized its cold storage.",
             "Binance logo on the entrance to its offices.", ""),
            ("SEC revisits crypto custody", "The regulator proposed changes to its custody guidance.",
             "Official seal of the SEC on the wall of its headquarters.", ""),
            ("SEC revisits crypto custody", "", "A curlew on a pond near the SEC headquarters.",
             "relevance_no_subject_match"),
            ("Binance changes cold wallets", "", "A curlew at a pond. Photo by Binance Logo.",
             "relevance_no_subject_match"),
            ("SEC revisits crypto custody", "", "A curlew at a pond. Courtesy of the SEC Seal Archive.",
             "relevance_no_subject_match"),
        ):
            with self.subTest(title=title, description=description):
                row.subject_text = description
                self.assertEqual(rescue_relevance_reason(row, {"title": title, "lead": lead}), expected)


class RescueRelevanceBudgetTests(unittest.TestCase):
    def strict_search(self, items, loader, *, local_usage=()):
        with (
            patch("image_search.selection.score_candidate", side_effect=lambda item, _: item),
            patch("image_search.emergency.STOCK_IMAGE_SUBJECT_MODE", "off"),
        ):
            return search_images(
                {"id": "policy-test", "title": "Treasury update", "lead": "The company acquired 500 BTC."},
                providers=[StaticProvider("pixabay", items)], downloader=loader,
                local_usage=list(local_usage), recent_wp_usage=[],
            )

    def test_unrelated_strict_bytes_cannot_be_rescued_from_cache(self) -> None:
        '''An unrelated file also found in history must be discarded immediately.'''
        unrelated = candidate("pixabay", "cached-bird", score=.90)
        unrelated.subject_text = "curlew, bird, wildlife"
        downloaded = image(b"cached-bird")
        loader = StaticDownloader({unrelated.usable_url: downloaded})
        validator = Mock(return_value=True)
        with patch("image_search.emergency.IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE", True):
            strict = self.strict_search([unrelated], loader, local_usage=[
                {"content_sha256": downloaded.content_sha256},
            ])
            self.assertIsNone(strict.candidate)
            self.assertIsNone(strict.rescue_context.entries[0].downloaded)
            self.assertEqual(strict.rescue_context.entries[0].hard_reason, 'local_history_sha_reuse')
            result = rescue_images(strict, post_download_validator=validator, limit=1)
        self.assertIsNone(result.candidate)
        self.assertIsNone(strict.rescue_context.entries[0].downloaded)
        self.assertEqual(loader.calls, [(unrelated.provider, unrelated.usable_url)])
        self.assertEqual(result.emergency_summary["emergency_attempts"], 0)
        self.assertEqual(result.emergency_summary["emergency_download_attempts"], 0)
        validator.assert_not_called()

    def test_group_skip_preserves_budget_and_eligible_order(self):
        unrelated = candidate("pixabay", "related-deliveries", score=.77)
        unrelated.subject_text = "curlew, bird, wildlife"
        alias = candidate("pixabay", "different-key", score=.76, canonical=unrelated.canonical_source)
        alias.subject_text = "Bitcoin coin"
        best = candidate("pixabay", "first-relevant", score=.62)
        best.subject_text = "Bitcoin coin"
        next_best = candidate("pixabay", "second-relevant", score=.61)
        next_best.subject_text = best.subject_text
        loader = StaticDownloader()
        with patch("image_search.emergency.IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE", True):
            strict = self.strict_search([unrelated, alias, next_best, best], loader)
            result = rescue_images(strict, limit=1)
        self.assertIs(result.candidate, best)
        self.assertEqual(loader.calls, [(best.provider, best.usable_url)])
        self.assertEqual(result.emergency_summary["emergency_attempts"], 1)

    def test_irrelevant_alternative_never_reinstates_a_relevant_duplicate(self) -> None:
        '''Both the recent photo and the unrelated alternative stay excluded from publication.'''
        recent = candidate('pixabay', 'recent', score=.77)
        recent.subject_text = 'Bitcoin coin'
        unrelated = candidate('pixabay', 'other', score=.76)
        unrelated.subject_text = 'birds at sunrise'
        downloaded = image(b'previously-used')
        loader = StaticDownloader({recent.usable_url: downloaded})
        validator = Mock(return_value=True)
        with patch('image_search.emergency.IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True):
            strict = self.strict_search([recent, unrelated], loader, local_usage=[
                {'content_sha256': downloaded.content_sha256},
            ])
            with self.assertLogs('image_search.emergency', level='INFO') as logs:
                result = rescue_images(strict, post_download_validator=validator, limit=2)
        self.assertIsNone(result.candidate)
        self.assertEqual(strict.rescue_context.entries[0].hard_reason, 'local_history_sha_reuse')
        self.assertIn('asset_id=other reason=relevance_no_subject_match', '\n'.join(logs.output))
        self.assertEqual(loader.calls, [(recent.provider, recent.usable_url)])
        self.assertEqual(result.emergency_summary['emergency_attempts'], 1)
        self.assertEqual(result.emergency_summary['emergency_cached_finishes'], 0)
        validator.assert_not_called()
