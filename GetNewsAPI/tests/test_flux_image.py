'''Exercise the BFL request, polling and delivery contract without network access.'''
from __future__ import annotations

import io
import json
import unittest
from unittest.mock import patch

from PIL import Image
import requests

import provider_smoke
from publishing import flux
from publishing.wordpress import publisher
from tests import test_featured_image_rescue as fixtures


_KEY = 'bfl_test_fixture_only'
_POLL = 'https://api.eu1.bfl.ai/v1/get_result?id=job-1'
_SAMPLE = 'https://delivery.eu1.bfl.ai/results/test/sample.jpeg?sig=test-private'
_SUBMITTED = {'id': 'job-1', 'polling_url': _POLL, 'cost': 7}
_READY = {'id': 'job-1', 'status': 'Ready', 'result': {'sample': _SAMPLE}, 'cost': 1.1}


def response(body: dict | bytes, status: int = 200) -> requests.Response:
    '''Provide a real streaming Response to the requests transport boundary.'''
    reply = requests.Response()
    reply.status_code = status
    reply.raw = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    return reply


def jpeg(size: tuple[int, int] = (1536, 1024)) -> bytes:
    '''Create an inert fixture in memory with the contracted dimensions.'''
    stream = io.BytesIO()
    Image.new('RGB', size, 'green').save(stream, 'JPEG')
    return stream.getvalue()


class FluxImageTests(unittest.TestCase):
    '''Check actual prepared requests and all external trust boundaries.'''

    def setUp(self) -> None:
        '''Intercept the HTTP transport before any socket connection.'''
        self.send = self.enterContext(patch.object(requests.Session, 'send', autospec=True))
        self.sleep = self.enterContext(patch.object(flux, 'sleep'))
        self.enterContext(patch.multiple(publisher, BFL_IMAGE_ENABLED=True, BFL_API_KEY=_KEY))

    def test_real_route_submits_once_polls_regional_url_then_uploads_one_jpeg(self) -> None:
        '''Publish the first usable result without forwarding credentials or storing signed URLs.'''
        self.send.side_effect = [
            response(_SUBMITTED),
            *(response({'id': 'job-1', 'status': s}) for s in ('Pending', 'Reasoning', 'Generating')),
            response(_READY), response(jpeg()),
        ]
        fixture = fixtures.FeaturedStockRescueTests()
        generate = publisher._generated_image_content
        with (
            fixture.route([fixtures.FixtureProvider('pexels')], require=True) as route,
            self.assertLogs(publisher.logger, 'INFO') as logs,
        ):
            route.generate.side_effect = generate
            media_id, meta = fixture.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual(meta['generation_attempts'], ['flux'])
        self.assertEqual(meta['generation_succeeded'], 'flux')
        self.assertEqual(meta['final_image_source'], 'flux')
        self.assertEqual(meta['image_model'], 'flux-3-image-klein')
        self.assertEqual(meta['flux_reported_credits'], 1.1)
        self.assertFalse(meta['openai_fallback_used'])
        route.upload.assert_called_once()
        with Image.open(io.BytesIO(route.upload.call_args.args[0])) as img:
            self.assertEqual((img.size, img.format), ((1536, 1024), 'JPEG'))
        calls = self.send.call_args_list
        submitted, *polls, delivery = [call.args[1] for call in calls]
        self.assertEqual(submitted.method, 'POST')
        self.assertEqual(submitted.url, 'https://api.bfl.ai/v1/flux-3-image-klein')
        self.assertEqual(json.loads(submitted.body), {
            'prompt': publisher.build_image_prompt(fixtures.ARTICLE['title'], fixtures.ARTICLE['hashtags']),
            'width': 1536, 'height': 1024, 'output_format': 'jpeg',
        })
        self.assertEqual([(req.method, req.url) for req in polls], [('GET', _POLL)] * 4)
        self.assertEqual((delivery.method, delivery.url), ('GET', _SAMPLE))
        self.assertTrue(all(req.headers['x-key'] == _KEY for req in [submitted, *polls]))
        for name in ('x-key', 'Authorization', 'Cookie'):
            self.assertNotIn(name, delivery.headers)
        for call in calls:
            self.assertFalse(call.kwargs['allow_redirects'])
            self.assertTrue(call.kwargs['stream'])
            self.assertTrue(0 < call.kwargs['timeout'] <= 15)
        for private in (_KEY, _POLL, _SAMPLE, 'test-private'):
            self.assertNotIn(private, repr(meta) + str(logs.output))

    def test_untrusted_polling_or_wrong_task_never_receives_credentials(self) -> None:
        '''Reject origin, path and identity changes before a second HTTP call.'''
        for url in (
            _POLL.replace('https:', 'http:'), _POLL.replace('api.', 'delivery.'),
            _POLL.replace('bfl.ai', 'bfl.ai.invalid'), _POLL.replace('api.', 'user@api.'),
            _POLL.replace('bfl.ai', 'bfl.ai:8443'), _POLL.replace('get_result', 'other'),
            _POLL + '&id=other', _POLL.replace('job-1', 'other'), None,
        ):
            with self.subTest(url=url):
                self.send.reset_mock()
                self.send.side_effect = [response(dict(_SUBMITTED, polling_url=url))]
                with self.assertRaises(flux.FluxFailure):
                    flux.generate_hero('coin', _KEY)
                self.send.assert_called_once()

    def test_unusable_task_does_not_download_or_resubmit(self) -> None:
        '''Do not follow untrusted delivery URLs, moderated results or another task.'''
        for state, reason in (
            ({'status': 'Request Moderated'}, 'moderated'),
            ({'status': 'Content Moderated'}, 'moderated'),
            ({'status': 'Error'}, 'task_failed'), ({'status': 'Task not found'}, 'task_failed'),
            (dict(_READY, id='other'), 'poll_identity'),
            ({'status': 'Ready', 'result': {'sample': _SAMPLE}}, 'poll_identity'),
            (dict(_READY, result={}), 'invalid_url'),
            (dict(_READY, result={'sample': 'https://untrusted.example/file'}), 'invalid_url'),
            (dict(_READY, result={'sample': _POLL}), 'invalid_url'),
            (dict(_READY, result={'sample': 'http://127.0.0.1/file'}), 'invalid_url'),
        ):
            with self.subTest(reason=reason):
                self.send.reset_mock()
                self.send.side_effect = [response(_SUBMITTED), response(state)]
                with self.assertRaisesRegex(flux.FluxFailure, reason):
                    flux.generate_hero('coin', _KEY)
                self.assertEqual(self.send.call_count, 2)

    def test_non_image_wrong_dimensions_oversize_and_redirect_are_rejected(self) -> None:
        '''A successful HTTP status alone cannot produce an attachment.'''
        for reply, reason in (
            (response(b'not a jpeg'), 'invalid_response'),
            (response(jpeg((32, 32))), 'wrong_dimensions'),
            (response(b'x' * 2049), 'oversized_response'), (response(b'', 302), 'http_302'),
        ):
            with self.subTest(reason=reason), patch.object(flux, '_MAX_BYTES', 2048):
                self.send.side_effect = [response(_SUBMITTED), response(_READY), reply]
                with self.assertRaisesRegex(flux.FluxFailure, reason):
                    flux.generate_hero('coin', _KEY)

    def test_one_transient_retry_per_read_never_resubmits(self) -> None:
        '''Recover both a failed poll and a failed download without charging for a new task.'''
        self.send.side_effect = [
            response(_SUBMITTED), response({}, 503), response(_READY), requests.Timeout(_SAMPLE), response(jpeg()),
        ]
        with self.assertLogs(flux.logger, 'INFO') as logs:
            content, credits = flux.generate_hero('coin', _KEY)
        self.assertTrue(content)
        self.assertEqual(credits, 1.1)
        calls = [call.args[1] for call in self.send.call_args_list]
        self.assertEqual([req.method for req in calls], ['POST', 'GET', 'GET', 'GET', 'GET'])
        self.assertEqual([req.url for req in calls[1:]], [_POLL, _POLL, _SAMPLE, _SAMPLE])
        self.assertTrue(all('x-key' not in req.headers for req in calls[-2:]))
        self.assertNotIn(_SAMPLE, str(logs.output))

    def test_failed_delivery_retains_only_reported_credits(self) -> None:
        '''Keep provider completion distinct from a usable image or WordPress success.'''
        self.send.side_effect = [response(_SUBMITTED), response(_READY), response({}, 502), response({}, 502)]
        with self.assertLogs(flux.logger, 'INFO') as logs, self.assertRaisesRegex(flux.FluxFailure, 'http_502'):
            flux.generate_hero('coin', _KEY)
        self.assertEqual(self.send.call_count, 4)
        self.assertIn('reported_credits=1.1', str(logs.output))
        self.assertNotIn(_SAMPLE, str(logs.output))

    def test_timeout_bounds_pending_polls_without_another_submission(self) -> None:
        '''Stop waiting at the configured deadline even when the task stays pending.'''
        clock = [0.0]

        def advance(seconds: float) -> None:
            '''Advance fake monotonic time without sleeping.'''
            clock[0] += seconds

        self.sleep.side_effect = advance
        self.send.side_effect = [response(_SUBMITTED), response({'status': 'Pending'})]
        with patch.object(flux, 'monotonic', side_effect=lambda: clock[0]), patch.object(flux, '_MAX_SECONDS', 2):
            with self.assertRaisesRegex(flux.FluxFailure, 'timeout'):
                flux.generate_hero('coin', _KEY)
        self.assertEqual(self.send.call_count, 2)

    def test_provider_failures_are_sanitized_without_replaying_the_post(self) -> None:
        '''Ensure transport errors and HTTP bodies are never repeated in application logs.'''
        fixture = fixtures.FeaturedStockRescueTests()
        generate = publisher._generated_image_content
        for outcome in (
            response({'message': _KEY}, 402), response({'message': _KEY}, 429),
            response({'message': _KEY}, 503), response(b'invalid-json'),
            requests.Timeout(_SAMPLE), requests.ConnectionError(_KEY),
        ):
            with (
                self.subTest(outcome=type(outcome).__name__),
                fixture.route([fixtures.FixtureProvider('pexels')], require=True) as route,
                patch.object(publisher, '_grok_image_content', return_value=fixture.generated('grok')),
                self.assertLogs(publisher.logger, 'INFO') as logs,
            ):
                self.send.reset_mock()
                self.send.side_effect = [outcome]
                route.generate.side_effect = generate
                _, meta = fixture.upload()
                self.send.assert_called_once()
                self.assertEqual(meta['generation_attempts'], ['flux', 'grok'])
                self.assertEqual(meta['final_image_source'], 'grok-image')
                self.assertNotIn(_KEY, str(logs.output))
                self.assertNotIn(_SAMPLE, str(logs.output))

    def test_diagnostics_agree_with_required_route_without_api_calls(self) -> None:
        '''Report the effective provider order independently of legacy routing.'''
        with patch.multiple(
            provider_smoke, IMAGE_SEARCH_ENGINE='v2', IMAGE_SOURCE_MODE='hybrid',
            IMAGE_SOURCE_PRIORITY='stock_first', IMAGE_SEARCH_PROVIDERS=('pexels', 'pixabay'),
            IMAGE_REQUIRE_FEATURED_IMAGE=True, IMAGE_STOCK_LIBRARY_REUSE_ENABLED=True,
            IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED=True, IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT=10,
            BFL_API_KEY=_KEY, BFL_IMAGE_ENABLED=True,
        ):
            self.assertEqual(provider_smoke._expected_image_flow(),
                             'pexels -> pixabay -> wp-library -> emergency-stock -> flux -> grok-image -> openai')
            with patch.object(provider_smoke, 'BFL_IMAGE_ENABLED', False):
                self.assertNotIn('flux', provider_smoke._expected_image_flow())
        self.send.assert_not_called()
