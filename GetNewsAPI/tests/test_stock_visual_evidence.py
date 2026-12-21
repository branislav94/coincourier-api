'''Offline replays of the four editorial failures from the December 15 DEV audit.'''
from __future__ import annotations

import unittest
from unittest.mock import patch

from image_search import emergency, selection
from image_search.models import ImageCandidate
from image_search.providers.pixabay import PixabayProvider
from image_search.rescue_relevance import rescue_relevance_match
from image_search.subject import assess_subject
from image_search.vision_policy import build_stock_vision_rule

from . import test_rescue_relevance_publishing as publishing
from .test_stock_subject_selection import FixtureDownloads, pexels_photo, pixabay_hit, providers_for, select


# Public source IDs and headlines are from DEV. Tags are reconstructed from the
# published photo descriptions and source slugs. Scores deliberately favor the bad image.
_CASES = (
    (
        'BitMine Reports 6.1 Million ETH Holdings and Share Repurchases',
        'BitMine Immersion Technologies disclosed that it held 6,109,405 ETH.',
        'pixabay', 6231930, 'bitcoin, litecoin, cryptocurrency, ethereum, eth',
        'Ethereum coin on a desk',
    ),
    (
        'Ledger Reports OS Randomness Bug Fixed in December 2026',
        'Ledger confirmed that an operating system randomness issue had been resolved.',
        'pixabay', 8575459, 'man, drinking, whiskey, brandy, liquor, trading',
        'A hardware wallet on a desk',
    ),
    (
        'Kraken Parent Completes Exit from KRAKacquisition SPAC Sponsor',
        'Payward, Inc., the parent company of the Kraken cryptocurrency exchange, exited the sponsor role.',
        'pexels', 6764230, 'Closeup of three Bitcoin coins on a shimmering gold glitter background, symbolizing digital wealth.',
        'Kraken logo on the exchange building',
    ),
    (
        'Solana Shows Falcon-512 on Mainnet in Quantum Resistance Push',
        'The Solana Foundation reported a working post-quantum signing implementation on mainnet.',
        'pixabay', 2850276, 'blockchain, people, shaking hands, partnership',
        'Solana logo on a computer screen',
    ),
)


class StockVisualEvidenceTests(unittest.TestCase):
    '''Check subject decisions before stock downloads, WordPress uploads and paid fallback.'''

    def test_audit_replays_preserve_only_the_right_crop_and_credit(self) -> None:
        '''Exercise both above-threshold and emergency provider results through publication.'''
        fixture = publishing.EmergencyRescueRelevancePublicationTests()
        for title, lead, provider, key, description, good in _CASES:
            article = publishing.identity_review_article(key, title, lead)
            hits = (pixabay_hit(key, description),) if provider == 'pixabay' else ()
            photos = (pexels_photo(key, description),) if provider == 'pexels' else ()
            replacement = pexels_photo(42001, good)
            for strict in (True, False):
                with self.subTest(title=title, strict=strict):
                    result = fixture.publish_fixture(
                        article, hits=hits, photos=(*photos, replacement),
                        scores={f'{provider}:{key}': 0.99 if strict else 0.65, 'pexels:42001': 0.83 if strict else 0.40},
                        generated=True,
                    )
                    self.assertEqual(result.downloads, [('pexels:42001', replacement['src']['large2x'])])
                    self.assertEqual(result.metadata['stock_relevance'], 'direct')
                    self.assertEqual(result.metadata['strict_stock_selected'], strict)
                    self.assertEqual(result.metadata['emergency_selected'], not strict)
                    self.assertEqual(result.media_details['alt_text'], good)
                    self.assertIn(replacement['url'], result.media_details['caption'])
                    self.assertEqual(result.post_payload['featured_media'], publishing.MEDIA_ID)
                    result.generation.assert_not_called()

    def test_invalid_only_results_leave_no_stock_escape_route(self) -> None:
        '''Rejected illustrations cannot return via rescue or trigger an upload.'''
        expected_queries = ('bitmine logo', 'cryptocurrency hardware wallet', 'kraken logo', 'blockchain network diagram')
        for (title, lead, provider, key, description, _), query in zip(_CASES, expected_queries, strict=True):
            with self.subTest(title=title):
                article = publishing.identity_review_article(key, title, lead)
                result = publishing.EmergencyRescueRelevancePublicationTests().publish_fixture(
                    article, hits=(pixabay_hit(key, description),) if provider == 'pixabay' else (),
                    photos=(pexels_photo(key, description),) if provider == 'pexels' else (),
                    scores={f'{provider}:{key}': 0.99}, generated=True,
                )
                self.assertEqual(result.downloads, [])
                for queries in result.queries.values():
                    self.assertEqual(queries[-1], query)
                    self.assertLessEqual(len(queries), 4)
                self.assertEqual(result.metadata['provider'], 'grok')
                result.generation.assert_called_once()

    def test_unclassified_strict_candidate_cannot_reach_the_upload_validator(self) -> None:
        '''An absent result cannot inherit an old positive grade or consume a download.'''
        providers, _ = providers_for(photos=[pexels_photo(42002, 'Bitcoin coin')])
        downloads = FixtureDownloads()
        with (
            patch.object(selection, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True),
            patch.object(selection, 'rescue_relevance_match', return_value=''),
            patch.object(emergency, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', True),
            patch.object(emergency, 'rescue_relevance_match', return_value=''),
        ):
            strict = select({'title': 'Unrecognized event'}, providers, downloads)
            self.assertIsNone(strict.candidate)
            self.assertEqual(strict.rejection_counts, {'relevance_no_subject_match': 1})
            self.assertIsNone(emergency.rescue_images(strict, enabled=True).candidate)
        self.assertEqual(downloads.calls, [])

    def test_subject_order_and_comparisons(self) -> None:
        '''A trailing label, a company name or a background object cannot undo a conflict.'''
        for title, caption in (
            ('ETH treasury update', 'Bitcoin coin in front of an Ethereum sign'),
            ('ETH treasury update', 'Bitcoin coin and Ethereum in the background'),
            ('Bitcoin Cash reaches $400', 'Bitcoin coin'),
            ('Bitcoin holdings grow', 'Bitcoin Cash coin'),
            ('Bitcoin adoption rises', 'Ethereum, Bitcoin, cryptocurrency'),
            ('XRP market update', 'coin, bitcoin, xrp'),
            ('Solana validators vote', 'Bitcoin coin, SOL'),
            ('Solana validators vote amid Bitcoin rally', 'Bitcoin coin'),
            ('Ethereum price rises', 'Solana logo'),
            ('BitMine Holdings reports ETH reserves', 'Bitcoin coin beside BitMine Holdings headquarters'),
        ):
            candidate = ImageCandidate('pixabay', subject_text=caption)
            article = {'title': title}
            with self.subTest(title=title, caption=caption):
                self.assertEqual(rescue_relevance_match(candidate, article), 'relevance_no_subject_match')
                for route in ('legacy', 'strict', 'rescue'):
                    self.assertEqual(assess_subject(article, candidate, route=route).reason, 'asset_mismatch')
        for title, caption, expected in (
            ('Solana versus Bitcoin', 'Solana cryptocurrency coin', 'direct'),
            ('Solana ETF inflows rise', 'SOL coin', 'direct'),
            ('Ether rises above $3000', 'Ethereum coin', 'direct'),
            ('Ethereum vs Bitcoin', 'Bitcoin coin', 'direct'),
            ('Ethereum treasury update', 'Ethereum coin, bitcoin, cryptocurrency', 'relevance_no_subject_match'),
            ('Ethereum treasury update', 'Ethereum coin, ether, cryptocurrency', 'direct'),
            ('Ethereum price jumps', 'Ethereum coin beside Bitcoin trading screen', 'relevance_no_subject_match'),
            ('Ethereum price jumps', 'Ethereum coin next to Bitcoin price chart', 'relevance_no_subject_match'),
            ('Solana network upgrade', 'blockchain, people, shaking hands', 'relevance_no_subject_match'),
            ('Solana post-quantum signing upgrade', 'Blockchain network diagram', 'thematic'),
            ('Ledger OS firmware update', 'Trading chart', 'relevance_no_subject_match'),
            ('Kraken exits SPAC sponsorship', 'Cryptocurrency coin', 'relevance_no_subject_match'),
            ('Solana mainnet implements Falcon-512', 'Digital handshake over a blockchain network', 'relevance_no_subject_match'),
        ):
            with self.subTest(title=title, caption=caption):
                candidate = ImageCandidate('pexels', subject_text=caption)
                self.assertEqual(rescue_relevance_match(candidate, {'title': title}), expected)
        rule = build_stock_vision_rule({'title': 'Solana versus Bitcoin'})
        assert rule is not None
        self.assertIsNone(rule((('Solana', 0.99),)))

    def test_pixabay_public_caption_can_contradict_the_first_tag(self) -> None:
        '''A specific caption beats an incidental asset keyword, in both tag orders.'''
        article = {'title': 'BitMine reports ETH treasury holdings'}
        provider = PixabayProvider(enabled=False)
        for tags in ('ethereum, bitcoin coin, cryptocurrency', 'cryptocurrency, ethereum, gold bitcoin coin'):
            with self.subTest(tags=tags):
                candidate = provider.normalize_candidate(pixabay_hit(6231930, tags), 'ethereum', 0)
                assert candidate is not None
                self.assertIn('bitcoin coin', candidate.photo_description)
                self.assertEqual(rescue_relevance_match(candidate, article), 'relevance_no_subject_match')
                for route in ('legacy', 'strict', 'rescue'):
                    self.assertEqual(assess_subject(article, candidate, route=route).reason, 'asset_mismatch')
