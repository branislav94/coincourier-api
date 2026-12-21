'''Replay stock selection for the Ledger Taproot report on DEV post 7320.'''
from __future__ import annotations

import unittest

from GetNewsAPI.tests import test_rescue_relevance_publishing as fixtures
from image_search.subject import primary_article_assets
from image_search.topic_relevance import crypto_story, misleading_asset_chart
from image_search.vision_policy import build_stock_vision_rule


HEADLINE = 'Ledger Details Randomness Flaw Affecting Taproot Users'


class TaprootStockTests(unittest.TestCase):
    '''Require Bitcoin protocol evidence before applying the crypto stock fallback.'''

    def test_protocol_context_identifies_bitcoin_without_a_ticker(self) -> None:
        '''Either the visible headline or opening sentence can establish the topic.'''
        for article in (
            {'title': HEADLINE},
            {'title': 'Wallet software update', 'lead': 'Ledger advises Taproot users to update.'},
            {'title': 'A change to signing Taproot transactions'},
            {'title': 'How to verify a Taproot address'},
            {'title': 'Pay-to-Taproot outputs reach a new high'},
        ):
            with self.subTest(article=article):
                self.assertTrue(crypto_story(article))
                self.assertIsNotNone(build_stock_vision_rule(article))
                self.assertTrue(misleading_asset_chart(article, 'Ethereum price chart'))
                self.assertFalse(misleading_asset_chart(article, 'BTC price chart'))
        self.assertEqual(primary_article_assets({'title': HEADLINE}), {'bitcoin'})

    def test_ledger_and_botanical_taproot_are_insufficient(self) -> None:
        '''Exclude general ledgers, literal roots and irrelevant tags or later mentions.'''
        for title in (
            'Ledger Details New Accounting Rules for Users',
            'A dandelion taproot grows deep in the soil',
            'A taproot spends the winter underground',
            'Farm ledger records taproot growth',
            'Gardeners update planting schedules',
        ):
            with self.subTest(title=title):
                article = {
                    'title': title, 'lead': 'A local news report. Ledger recommends checking Taproot addresses.',
                    'hashtags': 'bitcoin', 'seo_focus': 'Taproot transaction', 'tickers': 'BTC',
                }
                self.assertFalse(crypto_story(article))
                self.assertIsNone(build_stock_vision_rule(article))

    def test_7320_prefers_fresh_relevant_stock_during_provider_outage(self) -> None:
        '''Block repeated uploads while retaining a fresh relevant photo during an outage.'''
        article = fixtures.identity_review_article(
            7320, HEADLINE, 'Ledger detailed a flaw affecting users of Taproot wallets.',
        )
        article.update(hashtags='', category='Security', seo_focus='Ledger Taproot randomness flaw')
        chart = fixtures.pexels_photo(73201, 'Ethereum price chart on an ETH/USDT trading screen')
        bird = fixtures.pexels_photo(73202, 'A wild curlew on a fence')
        for currency, match in (('Bitcoin', 'direct'), ('cryptocurrency', 'thematic')):
            with self.subTest(currency=currency):
                recent = fixtures.pexels_photo(73203, f'A physical {currency} coin on a desk')
                coin = fixtures.pexels_photo(73204, f'A physical {currency} coin on a desk')
                result = fixtures.EmergencyRescueRelevancePublicationTests().publish_fixture(
                    article, photos=(chart, bird, recent, coin), failed_provider=True, generated=True,
                    scores={'pexels:73201': 0.98, 'pexels:73202': 0.95, 'pexels:73203': 0.88, 'pexels:73204': 0.60},
                    local_usage=[{'asset_key': 'pexels:73203'}],
                )
                self.assertEqual(result.downloads, [('pexels:73204', coin['src']['large2x'])])
                self.assertEqual(result.metadata['stock_relevance'], match)
                self.assertEqual(result.metadata['emergency_original_rejection_reason'], 'score_below_threshold')
                self.assertEqual(result.post_payload['featured_media'], fixtures.MEDIA_ID)
                self.assertEqual(result.media_details['alt_text'], coin['alt'])
                result.generation.assert_not_called()
