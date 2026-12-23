'''Replay DEV image mismatches using provider evidence and the published subjects.'''

from __future__ import annotations

import unittest

from image_search.models import ImageCandidate, ImageSearchResult
from image_search.photo_description import photo_subject_from_tags
from image_search.rescue_relevance import rescue_relevance_match
from image_search.topic_relevance import depicted_assets, primary_story_assets
from publishing.wordpress.stock_library import _ranked

from . import test_rescue_relevance_publishing as fixtures
from .test_stock_library import _history, _row
from .test_stock_subject_selection import pexels_photo, pixabay_hit


# Provider IDs, public alt text and article subjects are from DEV.
# Leads are shortened, Pixabay tags reconstructed and replacements synthetic.
_RIPPLE_ALT = (
    'A close-up view of a hand holding a Ripple cryptocurrency coin with a blurred computer in the background.'
)
_SOLANA_TITLE = 'Particula Rates 12 Solana Tokenized Funds AAA to BBB+'
_CASES = (
    (
        7881, 'Tornado Cash ETH Pools Record 22,898 ETH Outflow After Drake Webinar',
        'Ethereum Foundation researchers issued a security warning regarding the BN254 curve.',
        'pixabay', 6293700, 'ethereum, bitcoin, cryptocurrency', 'Ethereum coin on a desk',
    ),
    (
        7890, 'Ether Reaches Highest Price Since Early December',
        'Ether climbed more than 10 percent, moving above $1,570.',
        'pexels', 6478886, 'Close-up of cryptocurrency market data with Ethereum and Bitcoin prices on screen.',
        'A hand holding an Ethereum coin in front of a trading chart',
    ),
    (
        7905, 'Solana Reports $1.8 Billion Tokenized Equity Volume in November Week',
        'Solana recorded $1.8 billion in tokenized-equity spot volume during one week.',
        'pixabay', 3537389, 'blockchain, globe, network', 'Solana logo on a computer screen',
    ),
    (
        7968, _SOLANA_TITLE,
        'Particula rated twelve tokenized funds on Solana.',
        'pexels', 6780914, _RIPPLE_ALT, 'Solana cryptocurrency coin',
    ),
    (
        8002, 'DOJ Seizes 48 Domains Tied to Alleged Crypto Investment Scheme',
        'The US Department of Justice seized 48 web domains connected to an alleged crypto investment scheme.',
        'pexels', 1036638,
        'High-quality image of a Ripple (XRP) coin on a neutral backdrop, perfect for finance and cryptocurrency themes.',
        'Cryptocurrency coin',
    ),
    (
        8004, 'Anchorage Tests Post-Quantum Bitcoin Transactions',
        'Anchorage Digital completed a proof-of-concept test that moved bitcoin through a post-quantum vault.',
        'pexels', 5435969,
        'A close-up of a bitcoin, pills, and a syringe, highlighting intersections of finance and healthcare.',
        'Bitcoin coin on a desk',
    ),
    (
        8008, 'Ether Futures Open Interest Reported Near $19 Billion Amid Price Movement',
        'Ether traded at $1,478.90 while open interest changed.',
        'pexels', 39020468, 'Close-up of cryptocurrency chart on a monitor showing Binance data in Valencia, Spain.',
        'Ethereum coin in front of a trading chart',
    ),
)


class StockEditorialPrecisionTests(unittest.TestCase):
    '''Check publication and library behavior for misleading or weak crypto stock.'''

    def test_alt_or_slug_can_disqualify_short_provider_copy(self) -> None:
        '''An incomplete caption must not mask an unsupported subject on another delivery.'''
        for title, subject, conflict in (
            ('Ethereum price outlook', 'Ethereum coin', 'cryptocurrency trading chart display in Valencia'),
            ('Bitcoin custody update', 'Bitcoin coin', 'bitcoin and syringe'),
            ('Crypto fraud investigation', 'Cryptocurrency coin', 'Ripple coin'),
        ):
            for alt, slug in ((conflict, 'image'), ('', conflict.replace(' ', '-'))):
                with self.subTest(title=title, alt=alt, slug=slug):
                    candidate = ImageCandidate(
                        'pexels', subject_text=subject, photo_description=alt,
                        source_page_url=f'https://www.pexels.com/photo/{slug}-39020468/',
                    )
                    self.assertEqual(rescue_relevance_match(candidate, {'title': title}), 'relevance_no_subject_match')

    def test_secondary_subject_requires_story_evidence(self) -> None:
        '''Keep ordinary crypto illustrations and scenes supported by the article.'''
        for title, subject, grade in (
            ('Bitcoin adoption expands', 'Bitcoin coin beside pills', 'relevance_no_subject_match'),
            ('Bitcoin miner gets a cash injection', 'Bitcoin coin beside a syringe', 'relevance_no_subject_match'),
            ('Bitcoin adoption expands', 'Bitcoin coin in a rural landscape', 'relevance_no_subject_match'),
            ('Bitcoin adoption expands', 'Bitcoin coin at a shop', 'direct'),
            ('Hospitals start accepting Bitcoin', 'Bitcoin coin with a syringe', 'direct'),
            ('Bitcoin investment fraud', 'A Bitcoin coin', 'direct'),
            ('Crypto investment fraud', 'A cryptocurrency coin', 'thematic'),
            ('Crypto market update', 'Ripple cryptocurrency coin', 'thematic'),
        ):
            with self.subTest(title=title, subject=subject):
                candidate = ImageCandidate('pexels', subject_text=subject)
                self.assertEqual(rescue_relevance_match(candidate, {'title': title}), grade)

    def test_bad_image_never_reaches_upload_on_strict_or_emergency_route(self) -> None:
        '''Reject high-scoring incorrect depictions before downloading them.'''
        fixture = fixtures.EmergencyRescueRelevancePublicationTests()
        for post, title, lead, provider, asset, wrong, good in _CASES:
            article = fixtures.identity_review_article(post, title, lead)
            replacement = pexels_photo(99200, good)
            for strict in (True, False):
                with self.subTest(post=post, strict=strict):
                    result = fixture.publish_fixture(
                        article,
                        hits=(pixabay_hit(asset, wrong),) if provider == 'pixabay' else (),
                        photos=(pexels_photo(asset, wrong), replacement) if provider == 'pexels' else (replacement,),
                        scores={f'{provider}:{asset}': 0.99 if strict else 0.60,
                                'pexels:99200': 0.84 if strict else 0.44},
                        generated=True,
                    )
                    self.assertEqual(result.downloads, [('pexels:99200', replacement['src']['large2x'])])
                    self.assertEqual(result.metadata['strict_stock_selected'], strict)
                    self.assertEqual(result.metadata['emergency_selected'], not strict)
                    self.assertEqual(result.media_details['alt_text'], good)
                    self.assertIn(replacement['url'], result.media_details['caption'])
                    result.generation.assert_not_called()

    def test_library_regrades_original_tags_even_when_alt_appears_safe(self) -> None:
        '''An earlier direct grade or a shortened public caption cannot override other evidence.'''
        for post, title, lead, provider, asset, wrong, good in _CASES:
            with self.subTest(post=post):
                alt = photo_subject_from_tags(wrong) if provider == 'pixabay' else wrong
                rejected = _row(asset, alt, provider=provider, subject_text=wrong, stock_relevance='direct')
                ranked = _ranked(
                    _history(rejected, _row(99201, good)), fixtures.identity_review_article(post, title, lead),
                    ImageSearchResult(),
                )
                self.assertEqual([item.media_id for item in ranked], [99201])

    def test_unsafe_images_alone_cannot_survive_as_thematic_stock(self) -> None:
        '''Remove the better candidate so ranking cannot mask an unsafe fallback.'''
        fixture = fixtures.EmergencyRescueRelevancePublicationTests()
        for post, title, lead, provider, asset, wrong, _ in _CASES:
            for score in (0.99, 0.60):
                with self.subTest(post=post, score=score):
                    result = fixture.publish_fixture(
                        fixtures.identity_review_article(post, title, lead),
                        hits=(pixabay_hit(asset, wrong),) if provider == 'pixabay' else (),
                        photos=(pexels_photo(asset, wrong),) if provider == 'pexels' else (),
                        scores={f'{provider}:{asset}': score}, generated=True,
                    )
                    self.assertEqual(result.downloads, [])
                    self.assertFalse(result.metadata['strict_stock_selected'])
                    self.assertFalse(result.metadata['emergency_selected'])
                    result.generation.assert_called_once()

    def test_ripple_coin_conflicts_in_each_source_of_photo_evidence(self) -> None:
        '''Even a matching caption cannot override a different coin in the alt text or slug.'''
        solana = {'title': _SOLANA_TITLE}
        for subject, alt, slug in (
            (_RIPPLE_ALT, '', 'image'),
            ('Solana logo', _RIPPLE_ALT, 'image'),
            ('Solana logo', '', 'hand-holding-a-ripple-cryptocurrency-coin'),
            ('Solana coin beside a Ripple token', '', 'image'),
            ('Ripple coin, cryptocurrency, Solana', '', 'image'),
            ('RIPPLE crypto tokens', '', 'image'),
            ('Ripple digital currency coin', '', 'image'),
        ):
            with self.subTest(subject=subject, alt=alt, slug=slug):
                candidate = ImageCandidate(
                    'pexels', subject_text=subject, photo_description=alt,
                    source_page_url=f'https://www.pexels.com/photo/{slug}-6780914/',
                )
                self.assertEqual(rescue_relevance_match(candidate, solana), 'relevance_no_subject_match')

    def test_ripple_asset_requires_a_coin_or_token_depiction(self) -> None:
        '''Protect XRP coverage without confusing the company or ordinary language with a coin.'''
        xrp = {'title': 'XRP escrow holdings change'}
        self.assertEqual(rescue_relevance_match(ImageCandidate('pexels', subject_text=_RIPPLE_ALT), xrp), 'direct')
        for text in ('Ripple', 'Ripple logo', 'Ripple Labs headquarters', 'A ripple effect on water'):
            with self.subTest(text=text):
                self.assertNotIn('xrp', depicted_assets(text))
        self.assertEqual(primary_story_assets({'title': 'Ripple launches a Solana token'}), {'solana'})

    def test_single_asset_coverage_and_comparisons(self) -> None:
        '''Reject coequal competing subjects while retaining comparisons, aliases and concrete focus.'''
        for title, subject, expected in (
            ('Ethereum holdings', 'Ethereum coin and Bitcoin coin', 'relevance_no_subject_match'),
            ('Ethereum holdings', 'ETH, BTC, cryptocurrency', 'relevance_no_subject_match'),
            ('Bitcoin custody', 'Gold Bitcoin and Ethereum coins', 'relevance_no_subject_match'),
            ('Ethereum holdings', 'ethereum, eth, cryptocurrency', 'direct'),
            ('Ethereum holdings', 'Ethereum coin, bitcoin, cryptocurrency', 'relevance_no_subject_match'),
            ('Ethereum holdings', 'Ethereum coin, ETH, cryptocurrency', 'direct'),
            ('Ethereum vs Bitcoin', 'Ethereum and Bitcoin coins', 'direct'),
            ('Ethereum holdings', 'Ethereum coin. Photo by Bitcoin', 'direct'),
        ):
            with self.subTest(title=title, subject=subject):
                candidate = ImageCandidate('pixabay', subject_text=subject)
                self.assertEqual(rescue_relevance_match(candidate, {'title': title}), expected)

    def test_sparse_pixabay_subject_cannot_hide_a_conflicting_photo_slug(self) -> None:
        '''A stored label alone must not resurrect mixed stock or gain evidence from a URL.'''
        article = {'title': 'Tornado Cash ETH Pools Record Outflow'}
        for label, slug, expected in (
            ('ethereum', 'ethereum-bitcoin-cryptocurrency', 'relevance_no_subject_match'),
            ('ethereum', 'ethereum-crypto', 'direct'),
            ('globe', 'ethereum-crypto', 'relevance_no_subject_match'),
        ):
            with self.subTest(label=label, slug=slug):
                candidate = ImageCandidate(
                    'pixabay', subject_text=label, photo_description=label,
                    source_page_url=f'https://pixabay.com/photos/{slug}-6293700/',
                )
                self.assertEqual(rescue_relevance_match(candidate, article), expected)

    def test_stock_price_quotes_are_unverified_even_for_the_right_asset(self) -> None:
        '''Treat a screen explicitly showing quotes differently from an illustrative chart.'''
        article = {'title': 'Ethereum price rises above $1,570'}
        for unsafe in (
            'Cryptocurrency chart on a monitor',
            'Cryptocurrency trading chart, Ethereum',
            'Cryptocurrency trading chart. Ethereum',
            'Cryptocurrency candlesticks on a phone',
            'Ethereum prices on a monitor',
            'Smartphone displaying the current ETH price',
            'A laptop displaying Ethereum market data',
            'Ethereum chart with price $1,077.24',
            'Ethereum coin showing price $1,077.24',
            'Ethereum trading screen showing 1077.24 USD',
        ):
            for subject in ('Ethereum coin', unsafe):
                with self.subTest(unsafe=unsafe, subject=subject):
                    candidate = ImageCandidate('pexels', subject_text=subject, photo_description=unsafe)
                    self.assertEqual(rescue_relevance_match(candidate, article), 'relevance_no_subject_match')
        for safe in ('ETH/USD price chart', 'Ethereum coin against a chart', 'Ethereum coin'):
            with self.subTest(safe=safe):
                candidate = ImageCandidate('pexels', subject_text=safe)
                self.assertEqual(rescue_relevance_match(candidate, article), 'direct')

    def test_tokenized_equities_need_a_project_or_equities_illustration(self) -> None:
        '''A blockchain tag alone fails to describe the equity market.'''
        article = {'title': 'Solana tokenized-equity volume hits a new high'}
        self.assertEqual(primary_story_assets(article), {'solana'})
        for subject, expected in (
            ('Bitcoin coin', 'relevance_no_subject_match'),
            ('Blockchain network', 'relevance_no_subject_match'),
            ('Trading chart', 'relevance_no_subject_match'),
            ('Solana cryptocurrency coin', 'direct'),
            ('Tokenized stocks illustration', 'thematic'),
        ):
            with self.subTest(subject=subject):
                candidate = ImageCandidate('pexels', subject_text=subject)
                self.assertEqual(rescue_relevance_match(candidate, article), expected)
