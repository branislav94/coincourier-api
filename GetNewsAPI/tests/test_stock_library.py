'''Verify that the reusable WordPress pool respects photo evidence and recent use.'''

from __future__ import annotations

import hashlib
from datetime import datetime
import json
import unittest
from typing import Any
from unittest.mock import patch

from image_search.models import ImageSearchResult, StockRescueContext
from image_search.reuse import UsageIndex
from publishing.wordpress import stock_library as library

from .test_featured_image_rescue import ARTICLE, stock


def _row(
    media: int, description: str = 'Bitcoin coin', *, provider: str = 'pexels', **fields: Any,
) -> dict[str, Any]:
    '''Model a V2 publication saved before crop hashes were introduced.'''
    photo = stock(provider, str(media), 0.94)
    photo.source_page_url = fields.pop('source_page_url', photo.source_page_url)
    credit = f'Photo by {photo.creator_name} on Pexels: {photo.source_page_url}'
    if provider == 'pixabay':
        credit = f'Image by {photo.creator_name} on Pixabay: {photo.source_page_url}'
    metadata = {
        'provider': photo.provider, 'asset_id': photo.asset_id, 'asset_key': photo.asset_key,
        'photo_description': description, 'image_url': photo.usable_url, 'image_url_hash': photo.url_hash,
        'creator_name': photo.creator_name, 'source_page_url': photo.source_page_url,
        'license_url': photo.license_url, 'license_name': photo.license_name,
        'attribution_text': credit,
        'width': 1600, 'height': 900, 'query': 'Bitcoin', 'score': 0.94, **fields,
    }
    return {
        'stock_used_at': '2020-01-01',
        'wp_media_id': media, 'wp_post_url': 'https://dev.example/post/',
        'wp_media_metadata_json': json.dumps(metadata),
    }


def _history(*rows: dict[str, Any]) -> library.StockHistory:
    '''Build the same index used by the publisher with a fixed UTC boundary.'''
    return library.index_stock_history(
        list(rows), lambda url: url.startswith('https://dev.example/'), datetime(2026, 12, 1), 'test',
    )


class StockLibraryTests(unittest.TestCase):
    '''Exercise bounded fallback against historical rows without a WordPress server.'''

    def setUp(self) -> None:
        '''Stub only history and read-only attachment retrieval.'''
        self.history = self.enterContext(patch.object(library.PublicationRepository, 'recent_published_stock'))
        self.read = self.enterContext(patch.object(library, 'load_stock_attachment', return_value=b'crop'))
        self.enterContext(patch.object(library, 'load_image_usage', return_value=[]))
        self.enterContext(patch.object(library, 'load_recent_wp_image_usage', return_value=[]))

    def _select(
        self, *rows: dict[str, Any], context: StockRescueContext | None = None,
        article: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]] | None:
        '''Ask for the best matching published attachment on the current site.'''
        self.history.return_value = list(rows)
        return library.reuse_published_stock(
            ARTICLE if article is None else article, ImageSearchResult(rescue_context=context),
            history=library.load_stock_history(lambda url: url.startswith('https://dev.example/'), 'test'),
        ).selected

    def test_direct_then_least_recent_last_use_per_asset(self) -> None:
        '''A recent repeat outranks neither an older direct match nor its own last use.'''
        selected = self._select(_row(1), _row(2), _row(1), _row(3, 'Cryptocurrency coin'))
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected[0], 2)
        self.assertEqual(selected[1]['stock_relevance'], 'direct')
        self.read.assert_called_once()

    def test_bitmine_rejects_bitcoin_despite_old_direct_grade_and_secondary_eth_tag(self) -> None:
        '''Reassess the original Pixabay tags before reading an existing attachment.'''
        article = {'title': 'BitMine reports 6.1 million ETH in its Ethereum treasury'}
        bitcoin = _row(
            21, 'bitcoin', provider='pixabay', subject_text='bitcoin, cryptocurrency, eth, ethereum',
            stock_relevance='direct',
        )
        ethereum = _row(22, 'Ethereum coin', source_page_url='https://www.pexels.com/photo/ethereum-22/')
        self.assertIsNone(self._select(bitcoin, article=article))
        self.read.assert_not_called()
        # The older Bitcoin row would win the rotation if both still ranked as direct.
        selected = self._select(ethereum, bitcoin, article=article)
        self.assertIsNotNone(selected)
        assert selected is not None
        media_id, metadata = selected
        self.assertEqual(media_id, 22)
        self.assertTrue(metadata['stock_library_reused'])
        self.assertEqual(metadata['stock_relevance'], 'direct')
        self.assertEqual(metadata['credit_text'], json.loads(ethereum['wp_media_metadata_json'])['attribution_text'])
        self.read.assert_called_once()
        self.assertEqual(self.read.call_args.args[0], 22)

    def test_saved_ripple_media_cannot_be_reused_for_solana_after_cooldown(self) -> None:
        '''Recheck the old grade before loading or publishing the attachment used by DEV post 7968.'''
        article = {'title': 'Particula Rates 12 Solana Tokenized Funds AAA to BBB+'}
        row = _row(6780914, 'A hand holding a Ripple cryptocurrency coin', stock_relevance='thematic')
        row.update(wp_media_id=6911, wp_post_id=6912)
        metadata = json.loads(row['wp_media_metadata_json'])
        self.assertIsNone(self._select(row, article=article))
        self.read.assert_not_called()
        self.assertFalse(library.saved_stock_eligible(_history(row), 6911, metadata, article))
        self.assertTrue(library.saved_stock_eligible(_history(row), 6911, metadata, {'title': 'XRP holdings'}))

    def test_legacy_row_seeds_crop_hash_without_the_previous_decision(self) -> None:
        '''Use the original credit while excluding the previous search and failure telemetry.'''
        selected = self._select(_row(1, mode='old', emergency_stock_rescue=True, stock_relevance='thematic'))
        self.assertIsNotNone(selected)
        assert selected is not None
        meta = selected[1]
        self.assertEqual(meta['prepared_sha256'], hashlib.sha256(b'crop').hexdigest())
        self.assertEqual(meta['credit_text'], meta['attribution_text'])
        self.assertEqual(meta['stock_relevance'], 'direct')
        self.assertTrue(meta['stock_library_reused'])
        self.assertTrue({'mode', 'query', 'score', 'emergency_stock_rescue'}.isdisjoint(meta))

    def test_conflict_in_either_live_or_old_evidence_vetoes_reuse(self) -> None:
        '''A second description of the same photo cannot erase contrary evidence.'''
        other = stock('pexels', '1', 0.93, variant='-different')
        other.subject_text = 'Curlew on a fence'
        self.assertIsNone(self._select(_row(1), context=StockRescueContext(observed=[other])))
        self.assertIsNone(self._select(_row(1), _row(1, other.subject_text)))
        self.assertIsNone(self._select(_row(1), _row(2, other.subject_text, identity_aliases=['pexels:1'])))
        self.read.assert_not_called()

    def test_bad_rows_do_not_suppress_eligible_history(self) -> None:
        '''Reject invalid evidence and foreign sites before making any network calls.'''
        rows = [
            _row(1, canonical_source={'invalid': True}),
            _row(2, license_url='https://invalid.example/'),
            _row(3, 'Curlew on a fence', subject_text='Bitcoin coin'),
            _row(4, 'Curlew on a fence', title='Bitcoin coin'),
            _row(5, credit_text='wrong'), _row(6, image_url_hash='wrong'),
            _row(7, final_image_failure=True), _row(8, provider='grok'),
            _row(9, ''), {**_row(10), 'wp_post_url': 'https://other.example/'},
            {**_row(11), 'wp_media_metadata_json': '{'},
        ]
        self.assertIsNone(self._select(*rows))
        self.read.assert_not_called()
        self.assertIsNotNone(self._select(*rows, _row(11)))
        self.assertEqual(self.read.call_args.args[0], 11)

    def test_checks_are_bounded_and_do_not_retry_duplicate_attachments(self) -> None:
        '''No provider outage can produce an unbounded number of attachment probes.'''
        self.read.return_value = None
        self.assertIsNone(self._select(_row(1), _row(2), _row(3), _row(3), _row(4)))
        self.assertEqual([call.args[0] for call in self.read.call_args_list], [4, 3, 2])

    def test_database_failure_is_reported_without_leaking_details(self) -> None:
        '''A failed history read yields no attachment or sensitive details.'''
        self.history.side_effect = RuntimeError('confidential connection details')
        with self.assertLogs(library.logger, level='WARNING') as records:
            self.assertIsNone(self._select())
        self.assertIn('RuntimeError', records.output[0])
        self.assertNotIn('confidential', records.output[0])
        self.read.assert_not_called()

    def test_recent_media_blocks_old_metadata_after_restart(self) -> None:
        '''A later use with lost credit information still resets the attachment cooldown.'''
        old = _row(1)
        recent = {**old, 'stock_used_at': '2026-12-10', 'wp_media_metadata_json': None}
        history = _history(recent, old)
        self.assertTrue(history.recent.identity_reason(stock('pexels', '1', 0.95)))
        self.assertIsNone(library.reuse_published_stock(ARTICLE, ImageSearchResult(), history=history).selected)
        self.read.assert_not_called()

    def test_retry_cooldown_covers_aliases_and_changed_delivery(self) -> None:
        '''Even a new WP ID cannot bypass a recent identity, crop or photo fingerprint.'''
        recent = _row(
            1, identity_aliases=['pixabay:7102'], prepared_sha256='a' * 64,
            content_sha256='b' * 64, perceptual_hash='ff00000000000000',
        )
        history = _history({**recent, 'stock_used_at': '2026-12-10'})
        pending = json.loads(_row(2)['wp_media_metadata_json'])
        for fields in (
            {'identity_aliases': ['pixabay:7102']}, {'identity_aliases': ['pexels:1']},
            {'prepared_sha256': 'a' * 64}, {'content_sha256': 'b' * 64},
            {'perceptual_hash': 'ff0000000000001f'},
        ):
            with self.subTest(fields=fields):
                self.assertFalse(library.saved_stock_eligible(history, 2, {**pending, **fields}, ARTICLE))
        self.assertTrue(library.saved_stock_eligible(history, 2, pending, ARTICLE))

    def test_retry_checks_indirect_alias_and_wordpress_cooldown(self) -> None:
        '''An older identity bridge or a recent upload must still exclude a pending shared photo.'''
        pending = json.loads(_row(1)['wp_media_metadata_json'])
        history = _history(
            {**_row(2), 'stock_used_at': '2026-12-10'}, _row(1),
            _row(3, identity_aliases=['pexels:1', 'pexels:2']),
        )
        self.assertFalse(library.saved_stock_eligible(history, 1, pending, ARTICLE))
        with patch.object(library, 'load_recent_wp_image_usage', return_value=[{'ID': 1}]):
            self.assertFalse(library.saved_stock_eligible(_history(_row(1)), 1, pending, ARTICLE))

    def test_second_reuse_keeps_original_source_post(self) -> None:
        '''The last post to reuse a shared attachment must not claim its provenance.'''
        prior = _row(10, stock_library_reused=True, stock_library_source_post_id=100)
        selected = self._select({**prior, 'wp_post_id': 200})
        assert selected is not None
        self.assertEqual(selected[0], 10)
        self.assertEqual(selected[1]['stock_library_source_post_id'], 100)

    def test_live_alias_cannot_bridge_to_a_recent_library_photo(self) -> None:
        '''A provider alias connecting two different media IDs preserves the most recent use.'''
        bridge = stock('pexels', '1', 0.9)
        bridge.identity_aliases = ['pexels:2']
        bridge.subject_text = bridge.photo_description = 'Bitcoin coin'
        history = _history({**_row(2), 'stock_used_at': '2026-12-10'}, _row(1))
        result = ImageSearchResult(rescue_context=StockRescueContext(observed=[bridge]))
        self.assertIsNone(library.reuse_published_stock(ARTICLE, result, history=history).selected)
        self.read.assert_not_called()

    def test_recent_content_and_attachment_ids_outweigh_library_age(self) -> None:
        '''Local hashes and WordPress IDs protect against duplicates across providers.'''
        recent = UsageIndex([{'content_sha256': 'a' * 64, 'perceptual_hash': 'ff00000000000000'}], [{'ID': 3}])
        context = StockRescueContext(recent=recent)
        selected = self._select(
            _row(4), _row(3), _row(2, perceptual_hash='ff0000000000001f'),
            _row(1, 'bitcoin', provider='pixabay', content_sha256='a' * 64), context=context,
        )
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected[0], 4)
        self.assertEqual([call.args[0] for call in self.read.call_args_list], [4])

    def test_legacy_crop_is_compared_to_recent_prepared_bytes(self) -> None:
        '''An old attachment without a stored crop hash must still clear the cooldown.'''
        current = {**_row(2, prepared_sha256=hashlib.sha256(b'crop').hexdigest()), 'stock_used_at': '2026-12-10'}
        history = _history(current, _row(1))
        outcome = library.reuse_published_stock(ARTICLE, ImageSearchResult(), history=history)
        self.assertEqual(outcome.status, 'exhausted')
        self.assertIsNone(outcome.selected)
        self.assertEqual([call.args[0] for call in self.read.call_args_list], [1])
