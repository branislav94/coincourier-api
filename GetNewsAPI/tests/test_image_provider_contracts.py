'''Offline request and response checks for stock search and the OpenAI fallback.'''
from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx
from openai import OpenAI
from PIL import Image

from image_search.providers.pexels import PexelsProvider
from image_search.providers.pixabay import PixabayProvider
from publishing.wordpress import publisher


class ImageProviderTests(unittest.TestCase):
    '''Use the installed SDK with an in-memory HTTP transport.'''

    def test_each_stock_search_requests_twenty_candidates_in_one_page(self) -> None:
        '''Widen a page without scheduling another request.'''
        for provider, key in ((PexelsProvider, 'photos'), (PixabayProvider, 'hits')):
            with self.subTest(provider=provider.provider_name):
                client = Mock()
                client.get_json.return_value = {key: []}
                self.assertEqual(provider(client=client, enabled=True, api_key='fixture').search('ether'), [])
                client.get_json.assert_called_once()
                self.assertEqual(client.get_json.call_args.kwargs['params']['per_page'], 20)

    def _generate(self, response: httpx.Response) -> tuple[bytes, str, dict] | None:
        '''Capture the actual request and return an offline fixture through the SDK.'''
        requests: list[httpx.Request] = []

        def reply(request: httpx.Request) -> httpx.Response:
            '''Record every outbound attempt without a network connection.'''
            requests.append(request)
            return response

        title, tags = 'Bitcoin reserve rises', '#bitcoin'
        with OpenAI(api_key='fixture', base_url='https://example.invalid/v1',
                    http_client=httpx.Client(transport=httpx.MockTransport(reply))) as sdk:
            with patch.object(publisher, 'client', sdk):
                result = publisher._generated_image_content('openai', title, tags, fallback_used=True)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].method, 'POST')
        self.assertEqual(requests[0].url.path, '/v1/images/generations')
        self.assertEqual(json.loads(requests[0].content), {
            'model': 'gpt-image-2.6-flare', 'size': '1024x1024', 'quality': 'medium', 'n': 1,
            'prompt': publisher.build_image_prompt(title, tags),
        })
        return result

    def test_openai_decodes_base64_preserves_landscape_and_cleans_up(self) -> None:
        '''Upper edge of a landscape frame must survive the hero crop.'''
        source = Image.new('RGB', (900, 600), 'blue')
        source.paste('red', (0, 0, 900, 60))
        raw = io.BytesIO()
        source.save(raw, format='PNG')
        image = {'b64_json': base64.b64encode(raw.getvalue()).decode('ascii')}
        result = self._generate(httpx.Response(200, json={'created': 1, 'data': [image]}))
        self.assertIsNotNone(result)
        content, name, meta = result
        self.assertTrue(meta['openai_fallback_used'])
        self.assertEqual(meta['provider'], 'openai')
        self.assertEqual(meta['image_model'], 'gpt-image-2.6-flare')
        self.assertFalse((Path(tempfile.gettempdir()) / name).exists())
        with Image.open(io.BytesIO(content)) as hero:
            self.assertEqual((hero.format, hero.size), ('JPEG', (1536, 1024)))
            self.assertGreater(hero.getpixel((768, 20))[0], 220)

    def test_missing_image_or_server_error_does_not_replay_request(self) -> None:
        '''Leave failure handling to the existing publication policy without exposing error bodies.'''
        for response in (httpx.Response(200, json={'created': 1, 'data': []}),
                         httpx.Response(503, json={'error': {'message': 'fixture-private-detail'}})):
            with self.subTest(status=response.status_code), self.assertLogs(publisher.logger, 'WARNING') as logs:
                self.assertIsNone(self._generate(response))
                self.assertNotIn('fixture-private-detail', str(logs.output))
