'''Verify that the reusable WordPress pool respects photo evidence and recent use.'''

from __future__ import annotations

import hashlib
import json
import unittest
from typing import Any
from unittest.mock import patch

from image_search.models import ImageSearchResult, StockRescueContext
from publishing.wordpress import stock_library as library

from .test_featured_image_rescue import ARTICLE, stock


def _row(media: int, description: str = 'Bitcoin coin', **fields: Any) -> dict[str, Any]:
    '''Model a V2 publication saved before crop hashes were introduced.'''
    photo = stock('pexels', str(media), 0.94)
    metadata = {
        'provider': photo.provider, 'asset_id': photo.asset_id, 'asset_key': photo.asset_key,
        'photo_description': description, 'image_url': photo.usable_url, 'image_url_hash': photo.url_hash,
        'creator_name': photo.creator_name, 'source_page_url': photo.source_page_url,
        'license_url': photo.license_url, 'license_name': photo.license_name,
        'attribution_text': f'Photo by {photo.creator_name} on Pexels: {photo.source_page_url}',
        'width': 1600, 'height': 900, 'query': 'Bitcoin', 'score': 0.94, **fields,
    }
    return {
        'wp_media_id': media, 'wp_post_url': 'https://dev.example/post/',
        'wp_media_metadata_json': json.dumps(metadata),
    }


class StockLibraryTests(unittest.TestCase):
    '''Exercise bounded fallback against historical rows without a WordPress server.'''

    def setUp(self) -> None:
        '''Stub only history and read-only attachment retrieval.'''
        self.history = self.enterContext(patch.object(library.PublicationRepository, 'recent_published_stock'))
        self.read = self.enterContext(patch.object(library, 'load_stock_attachment', return_value=b'crop'))

    def _select(
        self, *rows: dict[str, Any], context: StockRescueContext | None = None,
    ) -> tuple[int, dict[str, Any]] | None:
        '''Ask for the best matching published attachment on the current site.'''
        self.history.return_value = list(rows)
        return library.reuse_published_stock(
            ARTICLE, ImageSearchResult(rescue_context=context),
            same_origin=lambda url: url.startswith('https://dev.example/'),
        )

    def test_direct_then_least_recent_last_use_per_asset(self) -> None:
        '''A recent repeat outranks neither an older direct match nor its own last use.'''
        selected = self._select(_row(1), _row(2), _row(1), _row(3, 'Ethereum coin'))
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected[0], 2)
        self.assertEqual(selected[1]['stock_relevance'], 'direct')
        self.read.assert_called_once()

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

    def test_database_failure_permits_fallback_without_leaking_details(self) -> None:
        '''A library outage leaves existing last-resort generation available.'''
        self.history.side_effect = RuntimeError('confidential connection details')
        with self.assertLogs(library.logger, level='WARNING') as records:
            self.assertIsNone(self._select())
        self.assertIn('RuntimeError', records.output[0])
        self.assertNotIn('confidential', records.output[0])
        self.read.assert_not_called()
