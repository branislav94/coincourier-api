'''Exercise the DEV editorial failure modes without fetching live media or calling models.'''
from __future__ import annotations

import unittest

from image_search.models import ImageCandidate, ImageSearchResult
from image_search.queries import build_image_queries
from image_search.rescue_relevance import rescue_relevance_match
from image_search.topic_relevance import primary_story_assets, specific_stock_topic
from publishing.wordpress.publisher import build_image_prompt
from publishing.wordpress.stock_library import _ranked

from . import test_rescue_relevance_publishing as fixtures
from .test_stock_library import _history, _row
from .test_stock_subject_selection import pexels_photo


# Captions reconstructed from the DEV audit. Scores deliberately favor the
# incorrect picture. The alternative photos are synthetic test fixtures.
_REPLAYS = (
    (
        7647, 'Bybit Study Details 1,562 USDT Wallet Drains on Ethereum',
        'A Bybit study examined how wallets lost funds to malicious approvals.',
        'A close-up of a hand pointing at cryptocurrency charts on a monitor, indicating market analysis.',
        'A digital wallet guarded by a padlock',
    ),
    (
        7641, 'SEC Proposes Net Capital Rules for Crypto Assets',
        'The SEC proposed new requirements for broker-dealers.',
        'Bitcoin coins on wooden surface with chart showing market cap growth to 1.1T.',
        'Physical cryptocurrency coins on a desk',
    ),
    (
        7431, 'Strategy Details STRC Preferred Shares',
        'Strategy reported its latest financing terms.',
        'BNBUSDT candlestick chart on a laptop',
        'Strategy headquarters',
    ),
    (
        7539, 'Metaplanet Transfers Bitcoin to Coinbase Prime',
        'Metaplanet moved BTC to an institutional custody service.',
        'CoinCloud Bitcoin ATM inside a store',
        'Bitcoin coin on a desk',
    ),
    (
        7629, 'ETH Zurich Researchers Study Self-Activating LLM Backdoors',
        'The research team examined hidden behavior in language models.',
        'Ethereum coin, black money',
        'Neural network diagram',
    ),
    (
        7638, 'Ledger Customer Data Exposed via Yotpo',
        'The exposure affected Ledger customers.',
        'Ethereum cryptocurrency coin',
        'Hardware wallet on a desk',
    ),
)


class EditorialStockTests(unittest.TestCase):
    '''Require the same subject evidence from strict, rescue and published stock.'''

    def test_strict_and_rescue_prefer_safe_stock_before_upload(self) -> None:
        '''Assert the actual selected media payload, credit and alt in both paths.'''
        fixture = fixtures.EmergencyRescueRelevancePublicationTests()
        for post, title, lead, wrong, right in _REPLAYS:
            article = fixtures.identity_review_article(post, title, lead)
            replacement = pexels_photo(99002, right)
            for strict in (True, False):
                with self.subTest(post=post, strict=strict):
                    result = fixture.publish_fixture(
                        article, photos=(pexels_photo(99001, wrong), replacement),
                        scores={'pexels:99001': 0.99, 'pexels:99002': 0.83 if strict else 0.43},
                        generated=True,
                    )
                    self.assertEqual(result.downloads, [('pexels:99002', replacement['src']['large2x'])])
                    self.assertEqual(result.metadata['strict_stock_selected'], strict)
                    self.assertEqual(result.metadata['emergency_selected'], not strict)
                    self.assertEqual(result.media_details['alt_text'], right)
                    self.assertIn(replacement['url'], result.media_details['caption'])
                    self.assertEqual(result.post_payload['featured_media'], fixtures.MEDIA_ID)
                    result.generation.assert_not_called()

    def test_stale_grade_cannot_resurrect_a_conflict_from_the_library(self) -> None:
        '''Prior direct approvals do not qualify an image for a different story.'''
        for post, title, lead, wrong, right in _REPLAYS:
            with self.subTest(post=post):
                article = fixtures.identity_review_article(post, title, lead)
                photos = _ranked(
                    _history(_row(91, wrong, stock_relevance='direct'), _row(92, right)),
                    article, ImageSearchResult(),
                )
                self.assertEqual([photo.media_id for photo in photos], [92])

    def test_data_and_instruments_must_match_even_in_public_alt(self) -> None:
        '''A matching token or quote currency cannot excuse another instrument or event.'''
        for title, wrong in (
            ('USDT price outlook', 'BTCUSDT trading chart'),
            ('Ethereum price rises', 'Ethereum coin beside BTC-USDT candlesticks'),
            ('XRP price outlook', 'Bitcoin coin with XRP/USDT chart'),
            ('Bitcoin price outlook', 'Bitcoin coin beside a BNB_USDT chart'),
            ('BTC price outlook', 'ETH/BTC trading screen'),
            ('Ethereum wallet drains rise', 'Ethereum price chart'),
            ('Bitcoin security upgrade', 'Bitcoin trading dashboard'),
            ('Bitcoin custody update', 'Bitcoin coin beside a chart showing market cap growth'),
            ('Ledger reports customer data leak', 'Ledger logo on a trading screen'),
            ('ETH Zürich warns of LLM backdoors', 'ETH logo'),
        ):
            with self.subTest(title=title, wrong=wrong):
                for raw in (wrong, 'Cryptocurrency coin'):
                    candidate = ImageCandidate('pexels', subject_text=raw, photo_description=wrong)
                    self.assertEqual(rescue_relevance_match(candidate, {'title': title}), 'relevance_no_subject_match')

    def test_market_stories_and_secondary_backgrounds_still_qualify(self) -> None:
        '''Keep concrete crypto illustrations and market coverage usable.'''
        for title, caption in (
            ('Bitcoin price outlook', 'BTCUSDT candlestick chart'),
            ('Bitcoin reclaims $60,000', 'Bitcoin trading chart'),
            ('Ethereum rises above $3000', 'ETH-USDT price chart'),
            ('XRP price forecast', 'XRP/USDT trading screen'),
            ('Solana price forecast', 'SOLUSDT trading screen'),
            ('Bitcoin custody update', 'Bitcoin coin beside a trading chart'),
            ('Bitcoin adoption expands', 'A Bitcoin ATM on a street'),
            ('Bitcoin ATM fees rise', 'Bitcoin ATM inside a store'),
            ('ETH Zurich studies Ethereum staking', 'Ethereum coin'),
            ('ETH Zurich reports LLM backdoors', 'ETH Zurich campus building'),
        ):
            with self.subTest(title=title, caption=caption):
                candidate = ImageCandidate('pexels', subject_text=caption)
                self.assertEqual(rescue_relevance_match(candidate, {'title': title}), 'direct')

    def test_taproot_warnings_keep_bitcoin_and_thematic_stock(self) -> None:
        '''Reject wildlife and places without discarding valid thematic substitutes.'''
        for title in (
            'Ledger Taproot Key Exposure Warning',
            'Ledger Taproot Bitcoin Address Warning',
            'Ledger Taproot Address Claims Unconfirmed',
        ):
            article = {'title': title}
            for caption, grade in (
                ('Bitcoin coin', 'direct'), ('Cryptocurrency coin', 'thematic'),
                ('Cryptocurrency coins', 'relevance_no_subject_match'),
                ('A bird in a forest', 'relevance_no_subject_match'),
                ('Japan skyline at dusk', 'relevance_no_subject_match'),
                ('Ethereum coin', 'relevance_no_subject_match'),
            ):
                with self.subTest(title=title, caption=caption):
                    self.assertEqual(rescue_relevance_match(ImageCandidate('pexels', subject_text=caption), article), grade)

    def test_country_in_headline_does_not_qualify_tourist_stock(self) -> None:
        '''Location alone supplies no evidence of the reported subject.'''
        article = {'title': 'Japan considers new rules for cryptocurrency exchanges'}
        for caption, grade in (
            ('A crowded street in Japan', 'relevance_no_subject_match'),
            ('Mount Fuji, Japan, cryptocurrency', 'relevance_no_subject_match'),
            ('Japanese cherry blossoms in spring', 'relevance_no_subject_match'),
            ('Bitcoin coin on a desk', 'thematic'),
            ('Cryptocurrency exchange on a phone', 'thematic'),
        ):
            with self.subTest(caption=caption):
                self.assertEqual(rescue_relevance_match(ImageCandidate('pexels', subject_text=caption), article), grade)

    def test_research_queries_do_not_expand_a_university_to_ethereum(self) -> None:
        '''Ticker and SEO metadata cannot overwrite explicit research context.'''
        for name in ('ETH Zürich', 'ETH Zurich', 'ETH-Zuerich'):
            article = {'title': f'{name} reports LLM backdoors', 'tickers': 'ETH', 'seo_focus': 'Ethereum'}
            self.assertEqual(primary_story_assets(article), set())
            queries = build_image_queries(article)
            self.assertNotIn('ethereum', ' '.join(queries))
            self.assertIn('neural network diagram', queries)
        self.assertEqual(primary_story_assets({'title': 'ETH Zurich studies ETH staking'}), {'ethereum'})
        self.assertNotEqual(specific_stock_topic({'title': 'XRP Ledger data breach'}), 'wallet')
        self.assertNotEqual(specific_stock_topic({'title': 'XRP Ledger signing protocol update'}), 'wallet')
        conflicting = ImageCandidate('pexels', subject_text='Neural network diagram', photo_description='Ethereum coin')
        self.assertEqual(rescue_relevance_match(conflicting, article), 'relevance_no_subject_match')

    def test_generated_prompts_prioritize_the_event_over_tag_order(self) -> None:
        '''Use only fixed motifs in the prompt even when tags imply price coverage.'''
        for title, motif in (
            ('Ledger customer data leak via Yotpo', 'hardware wallet'),
            ('Yotpo breach exposes Ledger customer data', 'hardware wallet'),
            ('Bybit studies USDT wallet drains', 'digital wallet'),
            ('ETH Zurich finds LLM backdoors', 'neural network'),
            ('Strategy discusses STRC preferred shares', 'share certificates'),
            ('SEC proposes capital rules for crypto', 'scales of justice'),
            ('Metaplanet transfers BTC', 'digital asset vault'),
            ('Solana implements Falcon-512', 'cryptographic keys'),
            ('Ethereum network activity increases', 'faceted crystal'),
        ):
            with self.subTest(title=title):
                prompt = build_image_prompt(title + ' UNTRUSTED', '#btc,#eth,#price').lower()
                self.assertIn(motif, prompt)
                self.assertNotIn('untrusted', prompt)
                self.assertNotIn('candlestick', prompt)
