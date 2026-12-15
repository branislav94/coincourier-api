'''Verify the read-only WordPress attachment boundary offline.'''

from __future__ import annotations

import hashlib
import io
import unittest
from unittest.mock import patch

from PIL import Image
import requests

from GetNewsAPI.tests.environment_isolation import install_test_environment

install_test_environment()

from publishing.wordpress import stock_attachment as reader


_SITE = 'https://wordpress.example.invalid'
_URL = f'{_SITE}/wp-content/uploads/2026/12/pexels-search-image-91.jpg'
_CREDIT = 'Photo by Taylor on Pexels: https://www.pexels.com/photo/bitcoin-7333/'
_ALT = 'Close-up of a Bitcoin coin against a golden background. ' * 3


def _photo(fmt: str = 'JPEG', size: tuple[int, int] = (1536, 1024)) -> bytes:
    '''Build a real image for format and dimension checks.'''
    buffer = io.BytesIO()
    Image.new('RGB', size, 'gold').save(buffer, format=fmt)
    return buffer.getvalue()


class StockAttachmentTests(unittest.TestCase):
    '''Verify a previously uploaded photo before linking a shared media ID.'''

    def setUp(self) -> None:
        '''Separate authenticated REST metadata from anonymous JPEG transport.'''
        self.enterContext(patch.object(reader.client, 'API_BASE', _SITE))
        self.api = self.enterContext(patch.object(reader.client, 'session'))
        self.public = self.enterContext(patch.object(reader.requests, 'Session')).return_value.__enter__.return_value
        self.response = self.public.get.return_value.__enter__.return_value
        self.crop = _photo()
        self.response.status_code = 200
        self.response.headers = {}
        self.response.iter_content.return_value = [self.crop[:100], self.crop[100:]]
        self.metadata = {'provider': 'pexels', 'photo_description': f'<p>{_ALT}</p>', 'attribution_text': _CREDIT}
        self.payload = {
            'id': 7295, 'status': 'inherit', 'type': 'attachment', 'mime_type': 'image/jpeg',
            'media_details': {'width': 1536, 'height': 1024},
            'alt_text': _ALT[:120], 'caption': {'raw': _CREDIT}, 'description': {'raw': _CREDIT},
            'source_url': _URL,
        }
        self.api.get.return_value.status_code = 200
        self.api.get.return_value.json.return_value = self.payload

    def test_read_only_verified_legacy_and_hashed_crops(self) -> None:
        '''Read raw credits via authenticated REST and the exact JPEG with an isolated session.'''
        self.assertEqual(reader.load_stock_attachment(7295, self.metadata), self.crop)
        url = self.api.get.call_args.args[0]
        self.assertEqual(url, f'{_SITE}/wp-json/wp/v2/media/7295')
        options = self.api.get.call_args.kwargs
        self.assertEqual(options['params']['context'], 'edit')
        self.assertFalse(options['allow_redirects'])
        self.assertEqual(options['timeout'], reader.client.WP_HTTP_TIMEOUT)
        self.public.get.assert_called_once_with(
            _URL, stream=True, allow_redirects=False, timeout=reader.client.WP_HTTP_TIMEOUT,
        )
        self.assertFalse(self.public.trust_env)
        self.api.post.assert_not_called()
        self.public.post.assert_not_called()
        self.metadata['prepared_sha256'] = hashlib.sha256(self.crop).hexdigest()
        self.assertEqual(reader.load_stock_attachment(7295, self.metadata), self.crop)
        self.metadata['prepared_sha256'] = '0' * 64
        with self.assertLogs(reader.logger, level='WARNING'):
            self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))

    def test_pixabay_uses_its_own_credit_and_filename(self) -> None:
        '''Verify the second supported provider and the original unnumbered filename.'''
        credit = 'Image by Taylor on Pixabay: https://pixabay.com/photos/bitcoin-7333/'
        self.metadata.update(provider='pixabay', attribution_text=credit)
        self.payload.update(
            caption={'raw': credit}, description={'raw': credit},
            source_url=f'{_SITE}/wp-content/uploads/2026/12/pixabay-search-image.jpg',
        )
        self.assertEqual(reader.load_stock_attachment(7295, self.metadata), self.crop)

    def test_unverified_metadata_skips_download(self) -> None:
        '''Reject changed attribution, missing attachment identity and untrusted destinations.'''
        for field, value in (
            ('status', 'trash'), ('id', 7294), ('type', 'post'), ('mime_type', 'image/png'),
            ('media_details', {'width': 100, 'height': 60}), ('alt_text', 'Other picture'),
            ('caption', {'raw': 'missing'}), ('description', {'rendered': _CREDIT}),
            ('source_url', _URL.replace(_SITE, 'https://different.example.invalid')),
            ('source_url', _URL.replace(_SITE, f'{_SITE}:8181')),
            ('source_url', _URL.replace(_SITE, f'{_SITE}:0')),
            ('source_url', _URL.replace('https://', 'https://user@')),
            ('source_url', _URL.replace('https://', 'http://')),
            ('source_url', _URL.replace('2026/', '../')),
            ('source_url', _URL.replace('2026/', '%2e%2e/')),
            ('source_url', _URL.replace('pexels-', 'pixabay-')),
            ('source_url', _URL + '?token=private'),
        ):
            with self.subTest(field=field, value=value), self.assertLogs(reader.logger, level='WARNING'):
                self.api.get.return_value.json.return_value = {**self.payload, field: value}
                self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))
        self.public.get.assert_not_called()

    def test_invalid_or_oversized_crop_is_skipped(self) -> None:
        '''Check bytes independently of claimed dimensions and declared download size.'''
        with self.assertLogs(reader.logger, level='WARNING'):
            for invalid in (_photo('PNG'), _photo(size=(1600, 900)), b'broken'):
                self.response.iter_content.return_value = [invalid]
                self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))
            self.response.iter_content.return_value = [self.crop[:100], self.crop[100:]]
            with patch.object(reader, 'MAX_IMAGE_BYTES', len(self.crop) - 1):
                self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))
            self.response.headers = {'Content-Length': str(reader.MAX_IMAGE_BYTES + 1)}
            self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))

    def test_no_follow_and_sanitized_failure(self) -> None:
        '''Skip a lost attachment, redirect or timeout without leaking request details.'''
        with self.assertLogs(reader.logger, level='WARNING') as captured:
            self.api.get.return_value.status_code = 404
            self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))
            self.public.get.assert_not_called()
            self.api.get.return_value.status_code = 200
            self.response.status_code = 302
            self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))
            self.public.get.side_effect = requests.Timeout('private-request-data')
            self.assertIsNone(reader.load_stock_attachment(7295, self.metadata))
        self.assertNotIn('private-request-data', str(captured.output))
        self.assertIn('error_type=Timeout', str(captured.output))
