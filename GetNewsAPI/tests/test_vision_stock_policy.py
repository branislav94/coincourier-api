'''Independent checks for the opt-in stock image pixel policy.'''
from __future__ import annotations

import unittest
from typing import Any

from image_search.vision_policy import StockVisionRule, build_stock_vision_rule, build_vision_conflict_rule


class StockVisionPolicyTests(unittest.TestCase):
    '''Use synthetic Google labels, separate from live-provider observations.'''

    def rule_for(self, article: dict[str, Any]) -> StockVisionRule:
        '''Require a supported story and return its selected rule.'''
        rule = build_stock_vision_rule(article)
        if rule is None:
            self.fail(f'Expected a supported story: {article!r}')
        return rule

    def test_liquid_staking_tickers_require_a_whole_word(self) -> None:
        '''The published loan headline qualifies without treating ordinary loans as crypto.'''
        for name in ('LsETH', 'stETH', 'wstETH', 'cbETH'):
            with self.subTest(name=name):
                rule = self.rule_for({'title': f'Bit Digital Repays Galaxy Loan With {name} Sale'})
                self.assertIsNone(rule((('Ethereum', 0.97),)))
                self.assertEqual(rule((('Curlew', 0.96),)), 'wildlife_bird')
        self.assertIsNone(build_stock_vision_rule({'title': 'Bit Digital repays loan through asset sale'}))
        self.assertIsNone(build_stock_vision_rule({'title': 'Hospital buys stethoscopes with loan proceeds'}))

    def test_strong_unrelated_pixels_on_a_crypto_story(self) -> None:
        '''Specific labels cross the rejection threshold at 0.90.'''
        rule = self.rule_for({'title': 'XRP trading volumes rise'})
        for label, reason in (
            ('Eurasian curlew', 'wildlife_bird'), ('Bird', 'wildlife_bird'),
            ('Red fox', 'wildlife_fox'), ('Farmer’s market', 'produce_market'),
            ('Dandelion', 'botanical_subject'), ('Record player', 'vinyl_record_subject'),
        ):
            with self.subTest(label=label):
                self.assertEqual(rule(((label, 0.90),)), reason)
                self.assertIsNone(rule(((label, 0.899),)))

    def test_plausible_or_generic_labels_preserve_stock(self) -> None:
        '''A plausible illustration vetoes contradiction; generic labels cannot cause rejection.'''
        rule = self.rule_for({'title': 'XRP trading volumes rise'})
        for label in ('Bitcoin', 'Coin', 'Currency', 'Finance', 'Bar chart', 'Electronics', 'Logo'):
            with self.subTest(label=label):
                self.assertIsNone(rule((('Curlew', 0.99), (label, 0.70))))
        self.assertEqual(rule((('Curlew', 0.99), ('Coin', 0.69))), 'wildlife_bird')
        self.assertIsNone(rule((('Cryptocurrency', 0.99),)))
        self.assertIsNone(rule((('market', 0.99), ('plant', 0.99), ('animal', 0.99), ('record', 0.99))))
        self.assertIsNone(rule(()))

    def test_single_named_asset_conflicts_require_specific_high_confidence_labels(self) -> None:
        '''A generic coin label cannot undo an explicit mismatch or establish one by itself.'''
        for headline, label in (
            ('BitMine reports 6.1 million ETH', 'Bitcoin'),
            ('Bitcoin ETF sets inflow record', 'Ethereum logo'),
            ('Solana mainnet upgrade', 'Bitcoin coin'),
            ('XRP trading volumes rise', 'Solana'),
        ):
            with self.subTest(headline=headline):
                rule = self.rule_for({'title': headline})
                self.assertEqual(rule(((label, 0.90), ('Coin', 0.99))), 'asset_mismatch')
                self.assertIsNone(rule(((label, 0.899),)))
                self.assertIsNone(rule((('Coin', 0.99), ('Finance', 0.99))))
                self.assertIsNone(rule((('Bitcoin mining equipment', 0.99),)))

    def test_abstentions_distinguish_context_counterevidence_and_uncertainty(self) -> None:
        '''Do not treat ambiguous stories, mixed crops or weak labels as hard contradictions.'''
        rule = self.rule_for({'title': 'BitMine reports 6.1 million ETH', 'tickers': 'BTC'})
        for labels, evidence in (
            ((), 'no_usable_labels'),
            ((('Ethereum', 0.70), ('Bitcoin', 0.99)), 'mixed_assets'),
            ((('Ethereum', 0.91),), 'matching_asset'),
            ((('Coin', 0.92), ('Curlew', 0.97)), 'counterevidence'),
            ((('Bitcoin', 0.89),), 'below_threshold'),
            ((('Curlew', 0.89),), 'below_threshold'),
            ((('Handshake', 0.99),), 'no_matching_rule'),
        ):
            with self.subTest(labels=labels):
                self.assertEqual(rule.assess(labels), (None, evidence))
        for headline in ('BTC versus ETH', 'Crypto markets rally'):
            self.assertEqual(self.rule_for({'title': headline}).assess((('XRP', 0.99),)), (None, 'ambiguous_subject'))

    def test_mixed_editorial_subjects_abstain_before_google(self) -> None:
        '''Headline or visible lead may legitimately establish the otherwise unrelated subject.'''
        for article in (
            {'title': 'Bitcoin charity funds curlew habitat'},
            {'title': 'Merchants take Bitcoin', 'full_text': '<p>Local farmers’ markets now accept BTC.</p>'},
            {'title': 'Crypto collectors back a vinyl record release'},
            {'title': 'Ethereum initiative funds conservation of dandelions'},
            {'title': 'Coldcard seed backup and wildflowers feature in an exhibit'},
            {'title': 'MetaMask unveils a new fox mascot'},
        ):
            with self.subTest(article=article):
                self.assertIsNone(build_stock_vision_rule(article))
        metamask = self.rule_for({'title': 'MetaMask adds new Ethereum wallet features'})
        self.assertIsNone(metamask((('Red fox', 0.99),)))
        self.assertEqual(metamask((('Curlew', 0.98),)), 'wildlife_bird')

    def test_eligibility_uses_only_the_article_headline_and_lead(self) -> None:
        '''Search terms, credits and publisher metadata do not manufacture article context.'''
        self.assertIsNone(build_stock_vision_rule({
            'title': 'Museum reopens for winter', 'seo_focus': 'Bitcoin', 'query': 'crypto',
            'creator_name': 'Bitcoin', 'tags': ['Ethereum'], 'category': 'Crypto',
            'news_url': 'https://example.test/crypto/',
        }))
        rule = self.rule_for({'title': 'The board announces its plan', 'excerpt': '<p>Bitcoin funds the expansion.</p>'})
        self.assertEqual(rule((('Curlew', 0.91),)), 'wildlife_bird')

    def test_older_pilot_remains_narrow_and_financial_control_is_preserved(self) -> None:
        '''Non-crypto records qualify for their existing pilot conflict; the original API stays valid.'''
        financial = self.rule_for({'title': 'US equity ETF sets a record for fund inflows'})
        self.assertEqual(financial((('Turntable', 0.98),)), 'vinyl_record_subject')
        self.assertIsNone(financial((('Curlew', 0.98),)))
        self.assertIsNone(financial((('Turntable', 0.98), ('Market chart', 0.83))))
        hardware = build_vision_conflict_rule('hardware_wallet')
        self.assertEqual(hardware((('Dandelion', 0.92),)), 'botanical_subject')
        self.assertIsNone(hardware((('Curlew', 0.99),)))
        self.assertIsNone(hardware((('Dandelion', 0.97), ('USB flash drive', 0.83))))
