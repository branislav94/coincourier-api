from __future__ import annotations

import hashlib
import io
import json
import logging
import sys
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from PIL import Image

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import publish_to_wp
import stock_images
from image_search.cache import CachedHttpClient
from image_search.downloader import ImageDownloadError, ImageDownloader, inspect_image_bytes, perceptual_hash_distance
from image_search.license_policy import ImageLicensePolicy
from image_search.models import DownloadedImage, ImageCandidate
from image_search.provider import ImageSearchProvider, ProviderUnavailable
from image_search.providers.openverse import OpenverseProvider
from image_search.providers.pexels import PexelsProvider
from image_search.providers.pixabay import PixabayProvider
from image_search.queries import build_image_queries
from image_search.registry import build_provider_registry
from image_search.reuse import (
    candidate_recent_local_usage,
    candidate_recent_wp_usage,
    downloaded_recent_local_usage,
    load_image_usage,
    prune_image_usage,
    record_image_usage,
)
from image_search.scoring import rank_candidates, score_candidate
from image_search.selection import search_images


ARTICLE = {
    "seo_focus": "Bitcoin ETF liquidity",
    "title": "Bitcoin ETF trading volume rises",
    "hashtags": "bitcoin, markets",
    "category": "Markets",
    "tickers": "BTC",
}


def candidate(
    provider: str = "openverse",
    asset_id: str = "asset-1",
    *,
    threshold: float = 0.70,
    canonical_source: str | None = None,
    image_url: str | None = None,
) -> ImageCandidate:
    source_page = f"https://source.example/{provider}/{asset_id}"
    license_url = "https://creativecommons.org/licenses/by/4.0/"
    return ImageCandidate(
        provider=provider,
        asset_id=asset_id,
        image_url=image_url or f"https://images.example/{provider}/{asset_id}.jpg",
        source_page_url=source_page,
        canonical_source=canonical_source or f"source:{provider}:{asset_id}",
        creator_name="Creator",
        creator_url="https://source.example/creator",
        license_name="cc-by",
        license_version="4.0",
        license_url=license_url,
        attribution_text=(
            f"Bitcoin image by Creator. Source: {source_page}. "
            f"License: CC BY 4.0 ({license_url})"
        ),
        width=1600,
        height=900,
        query="bitcoin etf liquidity",
        provider_threshold=threshold,
        metadata={
            "metadata_text": "bitcoin etf liquidity cryptocurrency blockchain trading markets",
            "views": 50000,
            "downloads": 10000,
            "likes": 1000,
            "attribution_complete": True,
            "attribution_authoritative": False,
        },
    )


def downloaded(seed: bytes = b"image", perceptual_hash: str | None = None) -> DownloadedImage:
    sha256 = hashlib.sha256(seed).hexdigest()
    return DownloadedImage(
        content=seed,
        mime_type="image/jpeg",
        width=1600,
        height=900,
        content_sha256=sha256,
        perceptual_hash=perceptual_hash or sha256[:16],
    )


def encoded_image_bytes(size: tuple[int, int] = (1600, 900)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color=(40, 100, 180)).save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


class StaticProvider(ImageSearchProvider):
    def __init__(self, name: str, candidates: list[ImageCandidate], *, fail: bool = False) -> None:
        self.provider_name = name
        self.enabled = True
        self.candidate_threshold = 0.0
        self._candidates = candidates
        self._fail = fail
        self._calls = 0

    def search(self, query: str) -> list[ImageCandidate]:
        self._calls += 1
        if self._fail:
            raise ProviderUnavailable(self.provider_name, "timeout", retry_exhausted=True)
        if self._calls > 1:
            return []
        for item in self._candidates:
            item.query = query
        return self._candidates

    def normalize_candidate(self, raw: dict, query: str, provider_rank: int) -> ImageCandidate | None:
        raise NotImplementedError


class DelayedStaticProvider(StaticProvider):
    def __init__(self, name: str, candidates: list[ImageCandidate], delay: float) -> None:
        super().__init__(name, candidates)
        self.delay = delay

    def search(self, query: str) -> list[ImageCandidate]:
        if self._calls == 0 and self.delay:
            time.sleep(self.delay)
        return super().search(query)


class StaticDownloader:
    def __init__(self, images: dict[str, DownloadedImage] | None = None) -> None:
        self.images = images or {}
        self.calls: list[str] = []

    def download(self, item: ImageCandidate) -> DownloadedImage:
        self.calls.append(item.asset_key)
        result = self.images.get(item.asset_key) or downloaded(item.asset_key.encode("utf-8"))
        item.content_sha256 = result.content_sha256
        item.perceptual_hash = result.perceptual_hash
        return result


class FakeJsonResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers: dict[str, str] = {}

    def json(self) -> dict:
        return self._payload


class FakeJsonSession:
    def __init__(self, responses: list[FakeJsonResponse]) -> None:
        self.responses = responses
        self.calls = 0
        self.requests: list[dict] = []

    def request(self, _method: str, _url: str, **_kwargs) -> FakeJsonResponse:
        self.requests.append({"method": _method, "url": _url, **_kwargs})
        response = self.responses[self.calls]
        self.calls += 1
        return response


class FakeDownloadResponse:
    def __init__(self, status_code: int, content: bytes = b"") -> None:
        self.status_code = status_code
        self.content = content


class QueueDownloadSession:
    def __init__(self, responses: list[FakeDownloadResponse | Exception]) -> None:
        self.responses = responses
        self.calls = 0

    def get(self, _url: str, **_kwargs) -> FakeDownloadResponse:
        response = self.responses[self.calls]
        self.calls += 1
        if isinstance(response, Exception):
            raise response
        return response


class RaisingJsonSession:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def request(self, _method: str, _url: str, **_kwargs) -> FakeJsonResponse:
        raise self.error


class AdapterTests(unittest.TestCase):
    def test_pexels_adapter_normalization_and_stable_key(self) -> None:
        raw = {
            "id": 123,
            "width": 2400,
            "height": 1350,
            "url": "https://www.pexels.com/photo/123/",
            "photographer": "Ada",
            "photographer_url": "https://www.pexels.com/@ada",
            "alt": "Bitcoin market trading",
            "src": {"large2x": "https://images.pexels.com/123.jpg"},
            "liked": True,
        }
        item = PexelsProvider(enabled=False).normalize_candidate(raw, "bitcoin market", 0)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.asset_key, "pexels:123")
        self.assertEqual(item.creator_name, "Ada")
        self.assertEqual(item.license_name, "pexels-license")
        self.assertIn(raw["url"], item.attribution_text)
        self.assertEqual(item.subject_text, 'Bitcoin market trading')
        raw.pop('alt')
        item = PexelsProvider(enabled=False).normalize_candidate(raw, 'ethereum', 0)
        assert item is not None
        self.assertEqual(item.subject_text, '')

    def test_pixabay_adapter_normalization_and_stable_key(self) -> None:
        raw = {
            "id": 456,
            "imageWidth": 1920,
            "imageHeight": 1080,
            "pageURL": "https://pixabay.com/photos/456/",
            "largeImageURL": "https://cdn.pixabay.com/456.jpg",
            "user": "Grace",
            "user_id": 42,
            "tags": "bitcoin, market",
            "views": 20000,
            "downloads": 5000,
            "likes": 400,
        }
        item = PixabayProvider(enabled=False).normalize_candidate(raw, "bitcoin market", 0)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.asset_key, "pixabay:456")
        self.assertEqual(item.creator_name, "Grace")
        self.assertEqual(item.license_name, "pixabay-content-license")
        self.assertEqual(item.subject_text, 'bitcoin, market')
        raw.pop('tags')
        item = PixabayProvider(enabled=False).normalize_candidate(raw, 'ethereum', 0)
        assert item is not None
        self.assertEqual(item.subject_text, '')

    def test_openverse_adapter_normalization(self) -> None:
        raw = {
            "id": "ov-7",
            "foreign_identifier": "foreign-7",
            "source": "flickr",
            "provider": "flickr",
            "url": "https://live.staticflickr.com/7.jpg",
            "thumbnail": "https://api.openverse.org/thumb/7",
            "foreign_landing_url": "https://flickr.com/photos/7",
            "creator": "Lin",
            "creator_url": "https://flickr.com/people/lin",
            "license": "by",
            "license_version": "4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "attribution": "Work by Lin, CC BY 4.0",
            "width": 2048,
            "height": 1152,
            "title": "Bitcoin network",
            "tags": [{"name": "bitcoin"}],
        }
        item = OpenverseProvider(enabled=False).normalize_candidate(raw, "bitcoin", 2)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.asset_key, "openverse:ov-7")
        self.assertEqual(item.canonical_source, "flickr:foreign-7")
        self.assertEqual(item.license_name, "cc-by")
        self.assertEqual(item.provider_rank, 2)
        self.assertIn(raw["foreign_landing_url"], item.attribution_text)
        self.assertIn(raw["license_url"], item.attribution_text)
        self.assertEqual(item.subject_text, 'Bitcoin network bitcoin')
        raw.pop('title')
        raw['tags'] = [{'name': None}, {'name': {'unrecognized': 'ethereum'}}]
        item = OpenverseProvider(enabled=False).normalize_candidate(raw, 'ethereum', 2)
        assert item is not None
        self.assertEqual(item.subject_text, '')

    def test_openverse_cc_by_unknown_creator_without_authoritative_attribution_is_rejected(self) -> None:
        raw = {
            "id": "ov-unknown",
            "foreign_identifier": "foreign-unknown",
            "source": "flickr",
            "url": "https://live.staticflickr.com/unknown.jpg",
            "foreign_landing_url": "https://flickr.com/photos/unknown",
            "license": "by",
            "license_version": "4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "width": 1600,
            "height": 900,
            "title": "Unknown work",
        }
        item = OpenverseProvider(enabled=False).normalize_candidate(raw, "bitcoin", 0)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.creator_name, "")
        self.assertEqual(item.attribution_text, "")
        self.assertFalse(ImageLicensePolicy(("cc-by",)).validate(item)[0])

    def test_openverse_complete_authoritative_attribution_can_supply_missing_creator(self) -> None:
        source_page = "https://flickr.com/photos/authoritative"
        license_url = "https://creativecommons.org/licenses/by/4.0/"
        attribution = (
            f'<a href="{source_page}">Work by Archive Contributor</a>. '
            f'Licensed <a href="{license_url}">CC BY 4.0</a>.'
        )
        raw = {
            "id": "ov-authoritative",
            "foreign_identifier": "foreign-authoritative",
            "source": "flickr",
            "url": "https://live.staticflickr.com/authoritative.jpg",
            "foreign_landing_url": source_page,
            "license": "by",
            "license_version": "4.0",
            "license_url": license_url,
            "attribution": attribution,
            "width": 1600,
            "height": 900,
            "title": "Authoritative work",
        }
        item = OpenverseProvider(enabled=False).normalize_candidate(raw, "bitcoin", 0)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item.attribution_text, attribution)
        self.assertTrue(item.metadata["attribution_authoritative"])
        self.assertTrue(ImageLicensePolicy(("cc-by",)).validate(item)[0])


class ParityAndPolicyTests(unittest.TestCase):
    def test_v1_and_v2_queries_are_equivalent(self) -> None:
        self.assertEqual(build_image_queries(ARTICLE), stock_images.build_stock_queries(ARTICLE))

    def test_v1_and_v2_scoring_threshold_parity(self) -> None:
        item = candidate("pexels", "99", threshold=0.72)
        item.license_name = "pexels-license"
        item.license_url = "https://www.pexels.com/license/"
        score_candidate(item, ARTICLE)
        old_score, _parts = stock_images._score_candidate(
            "pexels",
            item.query,
            ARTICLE,
            item.metadata["metadata_text"],
            item.width,
            item.height,
            item.metadata,
        )
        self.assertEqual(item.final_score, old_score)
        self.assertEqual(item.final_score >= item.provider_threshold, old_score >= 0.72)

    def test_pixabay_scoring_threshold_parity(self) -> None:
        item = candidate("pixabay", "88", threshold=0.78)
        item.license_name = "pixabay-content-license"
        item.license_url = "https://pixabay.com/service/license-summary/"
        score_candidate(item, ARTICLE)
        old_score, _parts = stock_images._score_candidate(
            "pixabay",
            item.query,
            ARTICLE,
            item.metadata["metadata_text"],
            item.width,
            item.height,
            item.metadata,
        )
        self.assertEqual(item.final_score, old_score)
        self.assertEqual(item.final_score >= item.provider_threshold, old_score >= 0.78)

    def test_shared_http_client_uses_bounded_retry(self) -> None:
        session = FakeJsonSession([
            FakeJsonResponse(503, {}),
            FakeJsonResponse(200, {"results": []}),
        ])
        client = CachedHttpClient(
            session=session,
            cache_hours=0,
            max_retries=1,
            sleeper=lambda _seconds: None,
        )
        self.assertEqual(
            client.get_json("openverse", "bitcoin", "https://api.example/search"),
            {"results": []},
        )
        self.assertEqual(session.calls, 2)

    def test_pixabay_request_failure_never_exposes_api_key(self) -> None:
        secret = "pixabay-super-secret-key"
        unsafe_error = requests.ConnectionError(
            f"connection failed for https://pixabay.com/api/?key={secret}&q=bitcoin"
        )
        client = CachedHttpClient(
            session=RaisingJsonSession(unsafe_error),
            cache_hours=0,
            max_retries=0,
            sleeper=lambda _seconds: None,
        )
        with self.assertRaises(ProviderUnavailable) as raised:
            client.get_json(
                "pixabay",
                "bitcoin",
                "https://pixabay.com/api/",
                params={"key": secret, "q": "bitcoin"},
            )
        self.assertNotIn(secret, str(raised.exception))

        provider = PixabayProvider(client=client, api_key=secret, enabled=True)
        with self.assertLogs("image_search.selection", level=logging.WARNING) as captured:
            result = search_images(
                ARTICLE,
                providers=[provider],
                downloader=StaticDownloader(),
                local_usage=[],
                recent_wp_usage=[],
            )
        failure_text = json.dumps(result.provider_failures, sort_keys=True)
        log_text = "\n".join(captured.output)
        self.assertNotIn(secret, failure_text)
        self.assertNotIn(secret, log_text)
        self.assertIn("connection_failure", failure_text)

    def test_license_allowlist_accepts_only_audited_licenses(self) -> None:
        policy = ImageLicensePolicy(("cc0", "pdm", "cc-by"))
        for license_name in ("cc0", "pdm", "cc-by"):
            item = candidate()
            item.license_name = license_name
            self.assertTrue(policy.validate(item)[0], license_name)
        for license_name in ("cc-by-nc", "cc-by-nd", "cc-by-nc-sa", "cc-by-nc-nd", "unknown", ""):
            item = candidate()
            item.license_name = license_name
            self.assertFalse(policy.validate(item)[0], license_name)

    def test_provider_threshold_rejects_below_threshold_without_stopping_other_candidate(self) -> None:
        rejected = candidate("openverse", "high-threshold", threshold=1.01)
        accepted = candidate("openverse", "accepted", threshold=0.70)
        result = search_images(
            ARTICLE,
            providers=[StaticProvider("openverse", [rejected, accepted])],
            downloader=StaticDownloader(),
            local_usage=[],
            recent_wp_usage=[],
        )
        self.assertEqual(result.candidate.asset_id if result.candidate else None, "accepted")
        self.assertEqual(result.rejection_counts.get("score_below_threshold"), 1)

    def test_global_ranking_normalizes_against_provider_threshold(self) -> None:
        pexels = candidate("pexels", "p", threshold=0.72)
        pixabay = candidate("pixabay", "x", threshold=0.78)
        pexels.final_score = 0.86
        pixabay.final_score = 0.88
        ranked = rank_candidates([pixabay, pexels])
        self.assertEqual(ranked[0].asset_key, "pexels:p")


class LegacySubjectSelectionTests(unittest.TestCase):
    '''Exercise the V1 subject rule with provider-shaped responses.'''

    article = {
        'id': 42,
        'title': 'XRP long liquidations increase',
        'full_text': 'XRP futures traders saw their long positions liquidated.',
        'seo_focus': 'trading screen',
        'tickers': 'XRP',
    }

    def setUp(self) -> None:
        '''Fix the provider configuration and isolate both usage stores.'''
        self.enterContext(patch.multiple(
            stock_images, PEXELS_ENABLED=True, PEXELS_API_KEY='test-pexels', PEXELS_MIN_SCORE=0.72,
            PIXABAY_ENABLED=True, PIXABAY_API_KEY='test-pixabay', PIXABAY_MIN_SCORE=0.78,
        ))
        self.enterContext(patch.object(stock_images, 'load_stock_image_usage', return_value=[]))
        self.enterContext(patch.object(stock_images, 'load_recent_wp_stock_usage', return_value=[]))

    @staticmethod
    def _pexels_photo(asset_id: int, description: str, *, liked: bool = False) -> dict[str, object]:
        '''Supply Pexels alt text separately from creator and source URL.'''
        return {
            'id': asset_id,
            'width': 1920,
            'height': 1080,
            'alt': description,
            'liked': liked,
            'photographer': 'Bitcoin Photography',
            'url': f'https://www.pexels.com/photo/{asset_id}/',
            'src': {'large2x': f'https://images.pexels.com/photos/{asset_id}.jpg'},
        }

    def test_shadow_keeps_winner_and_requests_while_enforce_uses_next_photo(self) -> None:
        '''Run real query building, provider normalization, and candidate selection.'''
        payload = {'photos': [
            self._pexels_photo(10, 'Bitcoin/Tether trading screen', liked=True),
            self._pexels_photo(11, 'Neutral trading screen'),
        ]}
        request_calls = {}
        winners = {}
        for mode in ('off', 'shadow', 'enforce'):
            with (
                self.subTest(mode=mode),
                patch.object(stock_images, 'STOCK_IMAGE_SUBJECT_MODE', mode),
                patch.object(stock_images, '_get_json', return_value=payload) as request,
            ):
                if mode == 'off':
                    with self.assertNoLogs('image_search.subject_policy', level='INFO'):
                        winners[mode] = stock_images.find_stock_image(self.article)
                else:
                    with self.assertLogs('image_search.subject_policy', level='INFO') as captured:
                        winners[mode] = stock_images.find_stock_image(self.article)
                    decision = 'would_reject' if mode == 'shadow' else 'reject'
                    self.assertIn(
                        f'provider=pexels asset_id=10 route=legacy mode={mode} decision={decision}',
                        captured.output[0],
                    )
                request_calls[mode] = request.call_args_list
                request.assert_called_once()
        self.assertEqual(winners['off'], winners['shadow'])
        for mode, asset_id in (('off', '10'), ('shadow', '10'), ('enforce', '11')):
            item = winners[mode]
            assert item is not None
            self.assertEqual(item.provider_asset_id, asset_id)
        self.assertEqual(request_calls['off'], request_calls['shadow'])
        self.assertEqual(request_calls['off'], request_calls['enforce'])

    def test_enforce_checks_each_fetched_query_and_next_provider(self) -> None:
        '''Reject a reappearing photo and evaluate the next provider's tags.'''
        pexels_response = {'photos': [self._pexels_photo(10, 'Bitcoin/Tether trading screen')]}
        pixabay_response = {'hits': [
            {
                'id': asset_id,
                'imageWidth': 1920,
                'imageHeight': 1080,
                'tags': tags,
                'views': views,
                'user': 'Bitcoin Photography',
                'pageURL': f'https://pixabay.com/photos/{asset_id}/',
                'largeImageURL': f'https://cdn.pixabay.com/{asset_id}.jpg',
            }
            for asset_id, tags, views in (
                (20, 'bitcoin, tether, trading screen', 50000),
                (21, 'trading screen, candlesticks', 5000),
            )
        ]}
        queries = stock_images.build_stock_queries(self.article)
        with (
            patch.object(stock_images, 'STOCK_IMAGE_SUBJECT_MODE', 'enforce'),
            patch.object(
                stock_images, '_get_json',
                side_effect=[pexels_response] * len(queries) + [pixabay_response],
            ) as request,
            self.assertLogs('image_search.subject_policy', level='INFO') as captured,
        ):
            item = stock_images.find_stock_image(self.article)
        assert item is not None
        self.assertEqual(item.asset_key, 'pixabay:21')
        self.assertEqual(
            [call.args[:2] for call in request.call_args_list],
            [('pexels', query) for query in queries] + [('pixabay', queries[0])],
        )
        self.assertEqual(sum('provider=pexels asset_id=10' in line for line in captured.output), len(queries))
        self.assertEqual(sum('provider=pixabay asset_id=20' in line for line in captured.output), 1)


class SearchSemanticsTests(unittest.TestCase):
    def setUp(self) -> None:
        scorer = patch("image_search.selection.score_candidate", side_effect=lambda item, _article: item)
        scorer.start()
        self.addCleanup(scorer.stop)

    @staticmethod
    def item(provider: str, asset_id: str, score: float) -> ImageCandidate:
        item = candidate(provider, asset_id)
        item.final_score = score
        licenses = {
            "pexels": ("pexels-license", "https://www.pexels.com/license/"),
            "pixabay": ("pixabay-content-license", "https://pixabay.com/service/license-summary/"),
        }
        if provider in licenses:
            item.license_name, item.license_url = licenses[provider]
        return item

    def search(self, providers, **kwargs) -> object:
        return search_images(
            ARTICLE, providers=providers, local_usage=[], recent_wp_usage=[], **kwargs,
        )

    def test_registry_preserves_configured_order_and_ignores_duplicates_unknown_disabled(self) -> None:
        with (
            patch("image_search.registry.PexelsProvider", return_value=StaticProvider("pexels", [])),
            patch("image_search.registry.PixabayProvider", return_value=StaticProvider("pixabay", [])),
            patch("image_search.registry.OpenverseProvider", return_value=Mock(enabled=False)),
        ):
            providers = build_provider_registry(("pixabay", "pexels", "pixabay", "unknown", "openverse"))
        self.assertEqual([provider.provider_name for provider in providers], ["pixabay", "pexels"])

    def test_earlier_usable_provider_wins_despite_later_score_and_completion_order(self) -> None:
        for delays in ((0.03, 0.0), (0.0, 0.03)):
            with self.subTest(delays=delays):
                first = self.item("pexels", "first", 0.78)
                later = self.item("openverse", "later", 0.99)
                loader = StaticDownloader()
                result = self.search([
                    DelayedStaticProvider("pexels", [first], delays[0]),
                    DelayedStaticProvider("openverse", [later], delays[1]),
                ], downloader=loader)
                self.assertIs(result.candidate, first)
                self.assertEqual(loader.calls, [first.asset_key])

    def test_candidate_ranking_is_deterministic_within_provider(self) -> None:
        low = self.item("openverse", "low", 0.80)
        high = self.item("openverse", "high", 0.95)
        tied = self.item("openverse", "a-tied", 0.95)
        result = self.search([StaticProvider("openverse", [low, high, tied])], downloader=StaticDownloader())
        self.assertIs(result.candidate, tied)

    def test_later_provider_used_after_all_earlier_candidates_fail(self) -> None:
        first = self.item("pexels", "first", 0.90)
        second = self.item("pexels", "second", 0.85)
        later = self.item("openverse", "later", 0.95)
        loader = Mock()
        loader.download.side_effect = [ImageDownloadError("http_404"), ImageDownloadError("invalid_image"), downloaded(b"later")]
        result = self.search([
            StaticProvider("pexels", [second, first]), StaticProvider("openverse", [later]),
        ], downloader=loader)
        self.assertIs(result.candidate, later)
        self.assertEqual([call.args[0].asset_key for call in loader.download.call_args_list], [first.asset_key, second.asset_key, later.asset_key])

    def test_download_budget_with_untried_candidates_is_not_exhaustion(self) -> None:
        items = [self.item("openverse", str(index), .95 - index * .01) for index in range(2)]
        loader = StaticDownloader()
        result = self.search(
            [StaticProvider("openverse", items)], downloader=loader,
            post_download_validator=lambda *_args: False, global_candidate_limit=1,
        )
        self.assertIsNone(result.candidate)
        self.assertEqual(len(loader.calls), 1)
        self.assertTrue(result.search_budget_exhausted)
        self.assertFalse(result.all_available_providers_exhausted)
        self.assertFalse(result.generation_allowed)

    def test_true_exhaustion_when_attempt_budget_evaluates_all_candidates(self) -> None:
        item = self.item("openverse", "only", .95)
        result = self.search(
            [StaticProvider("openverse", [item])], downloader=StaticDownloader(),
            post_download_validator=lambda *_args: False, global_candidate_limit=1,
        )
        self.assertFalse(result.search_budget_exhausted)
        self.assertTrue(result.all_available_providers_exhausted)
        self.assertTrue(result.generation_allowed)

    def test_zero_budget_with_eligible_candidate_blocks_generation(self) -> None:
        loader = StaticDownloader()
        result = self.search(
            [StaticProvider("openverse", [self.item("openverse", "only", .95)])],
            downloader=loader, global_candidate_limit=0,
        )
        self.assertEqual(loader.calls, [])
        self.assertTrue(result.search_budget_exhausted)
        self.assertFalse(result.all_available_providers_exhausted)

    def test_no_enabled_providers_is_not_confirmed_exhaustion(self) -> None:
        result = self.search([], downloader=StaticDownloader())
        self.assertFalse(result.all_available_providers_exhausted)
        self.assertFalse(result.generation_allowed)
        self.assertIn("registry", result.provider_failures)

    def test_empty_valid_search_is_confirmed_exhaustion_with_terminal_summary(self) -> None:
        with self.assertLogs("image_search.selection", level="INFO") as captured:
            result = self.search([StaticProvider("openverse", [])], downloader=StaticDownloader())
        self.assertTrue(result.all_available_providers_exhausted)
        terminal = [line for line in captured.output if " terminal " in line]
        self.assertEqual(len(terminal), 1)
        self.assertIn("reason=all_providers_exhausted", terminal[0])
        self.assertIn(f"article={result.article_correlation_id}", terminal[0])
        self.assertEqual(result.provider_stats["openverse"]["raw"], 0)
        self.assertIn("provider_no_results", " ".join(captured.output))

    def test_search_failure_without_stock_success_blocks_generation(self) -> None:
        result = self.search([
            StaticProvider("pexels", [], fail=True), StaticProvider("openverse", []),
        ], downloader=StaticDownloader())
        self.assertFalse(result.all_available_providers_exhausted)
        self.assertFalse(result.generation_allowed)
        self.assertIn("pexels", result.provider_failures)

    def test_reuse_reasons_distinguish_identity_sha_dhash_and_wordpress(self) -> None:
        for expected in (
            "local_history_identity_reuse", "local_history_sha_reuse",
            "local_history_dhash_reuse", "wordpress_history_reuse",
        ):
            with self.subTest(reason=expected):
                item = self.item("openverse", "used", .95)
                image = downloaded(b"used image")
                local, wp = [], []
                if expected == "local_history_identity_reuse":
                    local = [{"asset_key": item.asset_key}]
                elif expected == "local_history_sha_reuse":
                    local = [{"content_sha256": image.content_sha256}]
                elif expected == "local_history_dhash_reuse":
                    local = [{"perceptual_hash": image.perceptual_hash}]
                else:
                    wp = [{"post_excerpt": item.source_page_url}]
                with self.assertLogs("image_search.selection", level="INFO") as captured:
                    result = search_images(
                        ARTICLE, providers=[StaticProvider("openverse", [item])],
                        downloader=StaticDownloader({item.asset_key: image}),
                        local_usage=local, recent_wp_usage=wp,
                    )
                self.assertEqual(result.rejection_counts.get(expected), 1)
                self.assertEqual(result.provider_stats["openverse"]["rejected_by_reason"][expected], 1)
                self.assertIn("all_high_scoring_candidates_recently_used", " ".join(captured.output))


class PayloadValidationTests(unittest.TestCase):
    @staticmethod
    def provider(payload: dict) -> tuple[OpenverseProvider, FakeJsonSession, CachedHttpClient]:
        session = FakeJsonSession([FakeJsonResponse(200, payload)])
        client = CachedHttpClient(session=session, cache_hours=0, max_retries=0)
        provider = OpenverseProvider(client=client, client_id=None, client_secret=None, enabled=True)
        return provider, session, client

    def test_legitimate_empty_openverse_response_is_valid_anonymous_search(self) -> None:
        provider, session, _client = self.provider({"results": []})
        self.assertEqual(provider.search("bitcoin"), [])
        self.assertEqual(session.calls, 1)
        self.assertEqual(session.requests[0]["method"], "GET")
        self.assertNotIn('Authorization', session.requests[0]['headers'])
        self.assertEqual(session.requests[0]['headers']['Accept'], 'application/json')
        self.assertEqual(provider.last_search_stats, {"raw": 0, "normalized": 0})

    def test_malformed_openverse_payload_and_http_200_error_fail_without_caching(self) -> None:
        for payload in ({}, {"results": None}, {"results": {}}, {"results": [None]}, {"error": {"detail": "private"}, "results": []}):
            with self.subTest(payload=payload):
                provider, _session, client = self.provider(payload)
                with patch.object(client, "_write_cache") as write:
                    with self.assertRaises(ProviderUnavailable) as raised:
                        provider.search("bitcoin")
                write.assert_not_called()
                self.assertEqual(raised.exception.reason, "invalid_response")
                self.assertNotIn("private", str(raised.exception))

    def test_invalid_cached_payload_is_not_returned_as_empty_search(self) -> None:
        provider, session, client = self.provider({"results": []})
        with (
            patch.object(client, "_read_cache", return_value={"error": "old cached failure"}),
            patch.object(client, "_write_cache") as write,
        ):
            self.assertEqual(provider.search("bitcoin"), [])
        self.assertEqual(session.calls, 1)
        self.assertEqual(write.call_args.args[1], {"results": []})

    def test_shared_http_client_remains_compatible_without_validator(self) -> None:
        _provider, _session, client = self.provider({"legacy": True})
        self.assertEqual(client.get_json("legacy", "query", "https://example.invalid"), {"legacy": True})


class SelectionAndReuseTests(unittest.TestCase):
    @staticmethod
    def _ranked_duplicate_pair() -> tuple[ImageCandidate, ImageCandidate]:
        lower = candidate(
            "pixabay",
            "lower",
            threshold=0.70,
            canonical_source="flickr:shared-ranked",
            image_url="https://lower.example/image.jpg",
        )
        lower.license_name = "pixabay-content-license"
        lower.license_url = "https://pixabay.com/service/license-summary/"
        lower.final_score = 0.82
        higher = candidate(
            "openverse",
            "higher",
            threshold=0.70,
            canonical_source="flickr:shared-ranked",
            image_url="https://higher.example/image.jpg",
        )
        higher.final_score = 0.96
        return lower, higher

    def test_identity_group_prefers_earlier_provider_despite_later_higher_score(self) -> None:
        lower, higher = self._ranked_duplicate_pair()
        loader = StaticDownloader()
        with patch("image_search.selection.score_candidate", side_effect=lambda item, _article: item):
            result = search_images(
                ARTICLE,
                providers=[
                    DelayedStaticProvider("pixabay", [lower], 0.0),
                    DelayedStaticProvider("openverse", [higher], 0.03),
                ],
                downloader=loader,
                local_usage=[],
                recent_wp_usage=[],
            )
        self.assertEqual(result.candidate.asset_key if result.candidate else None, "pixabay:lower")
        self.assertEqual(loader.calls, ["pixabay:lower"])
        self.assertEqual(result.rejection_counts.get("duplicate_identity", 0), 0)

    def test_ranked_identity_dedup_is_independent_of_provider_completion_order(self) -> None:
        winners: list[str | None] = []
        for low_delay, high_delay in ((0.0, 0.03), (0.03, 0.0)):
            lower, higher = self._ranked_duplicate_pair()
            with patch("image_search.selection.score_candidate", side_effect=lambda item, _article: item):
                result = search_images(
                    ARTICLE,
                    providers=[
                        DelayedStaticProvider("pixabay", [lower], low_delay),
                        DelayedStaticProvider("openverse", [higher], high_delay),
                    ],
                    downloader=StaticDownloader(),
                    local_usage=[],
                    recent_wp_usage=[],
                )
            winners.append(result.candidate.asset_key if result.candidate else None)
        self.assertEqual(winners, ["pixabay:lower", "pixabay:lower"])

    def test_transitive_identity_group_selects_preferred_variant_once(self) -> None:
        winners: list[str | None] = []
        for delays in ((0.03, 0.0, 0.01), (0.0, 0.02, 0.03)):
            first = candidate("openverse", "component-winner", canonical_source="shared-source")
            first.final_score = 0.96
            bridge = candidate("pixabay", "component-bridge", canonical_source="shared-source")
            bridge.license_name = "pixabay-content-license"
            bridge.license_url = "https://pixabay.com/service/license-summary/"
            bridge.url_hash = "shared-url"
            bridge.final_score = 0.90
            third = candidate("pexels", "component-third", canonical_source="third-source")
            third.license_name = "pexels-license"
            third.license_url = "https://www.pexels.com/license/"
            third.url_hash = "shared-url"
            third.final_score = 0.85
            loader = StaticDownloader()
            with patch("image_search.selection.score_candidate", side_effect=lambda item, _article: item):
                result = search_images(
                    ARTICLE,
                    providers=[
                        DelayedStaticProvider("openverse", [first], delays[0]),
                        DelayedStaticProvider("pixabay", [bridge], delays[1]),
                        DelayedStaticProvider("pexels", [third], delays[2]),
                    ],
                    downloader=loader,
                    local_usage=[],
                    recent_wp_usage=[],
                )
            winners.append(result.candidate.asset_key if result.candidate else None)
            self.assertEqual(loader.calls, ["openverse:component-winner"])
            self.assertEqual(result.rejection_counts.get("duplicate_identity", 0), 0)
        self.assertEqual(
            winners,
            ["openverse:component-winner", "openverse:component-winner"],
        )

    def test_provider_failure_isolated_from_successful_provider(self) -> None:
        good = candidate("openverse", "good")
        result = search_images(
            ARTICLE,
            providers=[StaticProvider("pexels", [], fail=True), StaticProvider("openverse", [good])],
            downloader=StaticDownloader(),
            local_usage=[],
            recent_wp_usage=[],
        )
        self.assertEqual(result.candidate.asset_key if result.candidate else None, "openverse:good")
        self.assertIn("pexels", result.provider_failures)

    def test_http_404_rejects_candidate_and_tries_next_without_provider_failure(self) -> None:
        missing = candidate("openverse", "missing")
        missing.final_score = 0.96
        available = candidate("openverse", "available")
        available.final_score = 0.90
        session = QueueDownloadSession([
            FakeDownloadResponse(404),
            FakeDownloadResponse(200, encoded_image_bytes()),
        ])
        loader = ImageDownloader(session=session, max_retries=0, sleeper=lambda _seconds: None)
        with patch("image_search.selection.score_candidate", side_effect=lambda item, _article: item):
            result = search_images(
                ARTICLE,
                providers=[StaticProvider("openverse", [missing, available])],
                downloader=loader,
                local_usage=[],
                recent_wp_usage=[],
            )
        self.assertEqual(result.candidate.asset_key if result.candidate else None, "openverse:available")
        self.assertEqual(session.calls, 2)
        self.assertEqual(result.provider_failures, {})
        self.assertEqual(result.rejection_counts.get("download_failed"), 1)

    def test_timeout_is_provider_unavailable_and_not_confirmed_exhaustion(self) -> None:
        item = candidate("openverse", "timeout")
        session = QueueDownloadSession([requests.Timeout("unsafe authenticated image URL")])
        loader = ImageDownloader(session=session, max_retries=0, sleeper=lambda _seconds: None)
        result = search_images(
            ARTICLE,
            providers=[StaticProvider("openverse", [item])],
            downloader=loader,
            local_usage=[],
            recent_wp_usage=[],
        )
        self.assertIsNone(result.candidate)
        self.assertIn("openverse", result.provider_failures)
        self.assertIn("timeout", result.provider_failures["openverse"])
        self.assertNotIn("authenticated image URL", result.provider_failures["openverse"])
        self.assertFalse(result.all_available_providers_exhausted)

    def test_openverse_unknown_dimensions_are_validated_after_download(self) -> None:
        raw = {
            "id": "ov-no-dimensions",
            "foreign_identifier": "foreign-no-dimensions",
            "source": "flickr",
            "url": "https://live.staticflickr.com/no-dimensions.jpg",
            "foreign_landing_url": "https://flickr.com/photos/no-dimensions",
            "creator": "Known Creator",
            "license": "by",
            "license_version": "4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "title": "Bitcoin market",
            "tags": [{"name": "bitcoin"}, {"name": "market"}],
        }
        item = OpenverseProvider(enabled=False, threshold=0.30).normalize_candidate(raw, "bitcoin", 0)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertIsNone(item.width)
        self.assertIsNone(item.height)
        loader = ImageDownloader(
            session=QueueDownloadSession([FakeDownloadResponse(200, encoded_image_bytes())]),
            max_retries=0,
            sleeper=lambda _seconds: None,
        )
        result = search_images(
            ARTICLE,
            providers=[StaticProvider("openverse", [item])],
            downloader=loader,
            local_usage=[],
            recent_wp_usage=[],
        )
        self.assertEqual(result.candidate.asset_key if result.candidate else None, "openverse:ov-no-dimensions")
        self.assertEqual(result.downloaded.width if result.downloaded else None, 1600)
        self.assertEqual(result.downloaded.height if result.downloaded else None, 900)

    def test_same_canonical_image_under_different_urls_is_deduplicated(self) -> None:
        first = candidate("pexels", "101", canonical_source="flickr:shared", image_url="https://one/image.jpg")
        first.license_name = "pexels-license"
        first.license_url = "https://www.pexels.com/license/"
        second = candidate("openverse", "202", canonical_source="flickr:shared", image_url="https://two/image.jpg")
        loader = StaticDownloader()
        result = search_images(
            ARTICLE,
            providers=[StaticProvider("pexels", [first]), StaticProvider("openverse", [second])],
            downloader=loader,
            local_usage=[],
            recent_wp_usage=[],
        )
        self.assertIsNotNone(result.candidate)
        self.assertEqual(len(loader.calls), 1)
        self.assertEqual(result.rejection_counts.get("duplicate_identity", 0), 0)

    def test_sha256_duplicate_detection(self) -> None:
        image = downloaded(b"same bytes")
        entry = {"content_sha256": image.content_sha256}
        self.assertIs(downloaded_recent_local_usage(image, [entry]), entry)

    def test_perceptual_hash_duplicate_detection_across_encodings(self) -> None:
        base = Image.new("RGB", (32, 18), color=(40, 100, 180))
        png_buffer = io.BytesIO()
        jpeg_buffer = io.BytesIO()
        base.save(png_buffer, format="PNG")
        base.save(jpeg_buffer, format="JPEG", quality=90)
        png = inspect_image_bytes(png_buffer.getvalue(), min_width=1, min_height=1)
        jpeg = inspect_image_bytes(jpeg_buffer.getvalue(), min_width=1, min_height=1)
        self.assertNotEqual(png.content_sha256, jpeg.content_sha256)
        self.assertLessEqual(perceptual_hash_distance(png.perceptual_hash, jpeg.perceptual_hash), 5)
        entry = {"perceptual_hash": png.perceptual_hash}
        self.assertIs(downloaded_recent_local_usage(jpeg, [entry]), entry)

    def test_twenty_day_window_and_old_usage_fields_remain_compatible(self) -> None:
        now = datetime.now(timezone.utc)
        fresh = {"asset_key": "pexels:123", "used_at": (now - timedelta(days=19)).isoformat()}
        expired = {"asset_key": "pexels:456", "used_at": (now - timedelta(days=21)).isoformat()}
        self.assertEqual(prune_image_usage([fresh, expired]), [fresh])
        item = candidate("pexels", "123")
        self.assertIs(candidate_recent_local_usage(item, [fresh]), fresh)

    def test_old_json_and_wordpress_history_are_read(self) -> None:
        used_at = datetime.now(timezone.utc).isoformat()
        old_entry = {
            "provider": "pexels",
            "asset_key": "pexels:321",
            "provider_asset_id": "321",
            "credit_url": "https://www.pexels.com/photo/321/",
            "image_url_hash": "old-hash",
            "used_at": used_at,
        }
        path = Mock(spec=Path)
        path.exists.return_value = True
        path.read_text.return_value = json.dumps([old_entry])
        with patch("image_search.reuse._usage_path", return_value=path):
            self.assertEqual(load_image_usage(), [old_entry])
        item = candidate("pexels", "321")
        item.source_page_url = old_entry["credit_url"]
        self.assertIs(candidate_recent_local_usage(item, [old_entry]), old_entry)
        row = {"post_excerpt": f"Photo source {item.source_page_url}", "post_content": "", "guid": ""}
        self.assertIs(candidate_recent_wp_usage(item, [row]), row)

    def test_wordpress_history_ignores_unrelated_numeric_asset_id(self) -> None:
        item = candidate("pexels", "321")
        row = {
            "post_excerpt": "Camera resolution 321 pixels from an unrelated upload",
            "post_content": "Article number 321",
            "guid": "https://uploads.example/unrelated.jpg",
        }
        self.assertIsNone(candidate_recent_wp_usage(item, [row]))

    def test_usage_record_is_additive_and_v1_compatible(self) -> None:
        item = candidate("openverse", "recorded")
        image = downloaded(b"recorded")
        meta = {
            "provider": item.provider,
            "asset_id": item.asset_id,
            "asset_key": item.asset_key,
            "image_url": item.usable_url,
            "canonical_source": item.canonical_source,
            "source_page_url": item.source_page_url,
            "creator_name": item.creator_name,
            "creator_url": item.creator_url,
            "license_name": item.license_name,
            "license_version": "4.0",
            "license_url": item.license_url,
            "attribution_text": item.attribution_text,
            "content_sha256": image.content_sha256,
            "perceptual_hash": image.perceptual_hash,
            "query": item.query,
            "score": 0.9,
        }
        with (
            patch("image_search.reuse.load_image_usage", return_value=[]),
            patch("image_search.reuse._write_image_usage") as write_usage,
        ):
            record_image_usage(meta, 44, "Article")
        entry = write_usage.call_args.args[0][0]
        for field in (
            "provider", "asset_key", "asset_id", "canonical_source", "source_page_url",
            "creator_name", "creator_url", "license_name", "license_version", "license_url",
            "attribution_text", "content_sha256", "perceptual_hash", "query", "score",
            "post_id", "title", "used_at", "provider_asset_id", "credit_url", "credit_name",
        ):
            self.assertIn(field, entry)

    def test_v2_usage_record_round_trips_through_v1_reuse_check(self) -> None:
        image_url = "https://images.pexels.com/photos/987/hero.jpg"
        source_page = "https://www.pexels.com/photo/987/"
        written: list[dict] = []
        meta = {
            "provider": "pexels",
            "asset_id": "987",
            "asset_key": "pexels:987",
            "image_url": image_url,
            "canonical_source": "pexels:987",
            "source_page_url": source_page,
            "creator_name": "Ada",
            "creator_url": "https://www.pexels.com/@ada",
            "license_name": "pexels-license",
            "license_url": "https://www.pexels.com/license/",
            "attribution_text": f"Photo by Ada on Pexels: {source_page}",
            "query": "bitcoin market",
            "score": 0.91,
        }
        with (
            patch("image_search.reuse.load_image_usage", return_value=[]),
            patch("image_search.reuse._write_image_usage", side_effect=lambda entries: written.extend(entries)),
        ):
            record_image_usage(meta, 55, "Round trip")
        serialized = json.dumps(written)
        v1_path = Mock(spec=Path)
        v1_path.exists.return_value = True
        v1_path.read_text.return_value = serialized
        with patch("stock_images._usage_path", return_value=v1_path):
            v1_entries = stock_images.load_stock_image_usage()
        v1_candidate = stock_images.StockImageCandidate(
            provider="pexels",
            image_url=image_url,
            query="bitcoin market",
            score=0.91,
            threshold=0.72,
            credit_name="Ada",
            credit_url=source_page,
            provider_asset_id="987",
        )
        recent = stock_images._candidate_recent_local_usage(v1_candidate, v1_entries)
        self.assertIsNotNone(recent)
        self.assertEqual(recent[0]["post_id"] if recent else None, 55)


class PublisherRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(publish_to_wp.PublicationRepository, 'recent_published_stock', return_value=[]))
        self.routing = patch.multiple(
            publish_to_wp,
            IMAGE_STOCK_LIBRARY_REUSE_ENABLED=True,
            IMAGE_SEARCH_ENGINE="v2",
            IMAGE_SOURCE_MODE="hybrid",
            IMAGE_SOURCE_PRIORITY="stock_first",
            USE_SOURCE_IMAGES=False,
            PRIMARY_IMAGE_PROVIDER="grok",
            IMAGE_FALLBACK_PROVIDER="openai",
            OPENAI_IMAGE_FALLBACK=True,
            IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=True,
            IMAGE_GENERATION_ON_PROVIDER_ERROR=False,
            IMAGE_REQUIRE_FEATURED_IMAGE=False,
        )
        self.routing.start()
        self.session_post_patcher = patch.object(publish_to_wp.session, "post")
        self.session_post = self.session_post_patcher.start()
        self.session_post.return_value = Mock()

    def tearDown(self) -> None:
        self.session_post_patcher.stop()
        self.routing.stop()

    @staticmethod
    def _selected(provider: str = "openverse") -> tuple[bytes, str, dict]:
        metadata = {"provider": provider, "credit_text": "Credit"}
        if provider in {"openverse", "wikimedia"}:
            metadata.update(
                creator_name="Fixture Creator", work_title="Licensed image",
                source_page_url="https://source.example/licensed-image",
                license_name="cc-by", license_version="4.0",
                license_url="https://creativecommons.org/licenses/by/4.0/",
            )
        return b"licensed", "licensed.jpg", metadata

    def test_generated_fallback_not_reached_when_search_succeeds(self) -> None:
        response = Mock()
        response.json.return_value = {"id": 77}
        with (
            patch.object(publish_to_wp, "_search_stock_image_content", return_value=(self._selected(), False)),
            patch.object(publish_to_wp, "_generated_image_content") as generated,
            patch.object(publish_to_wp, "_post_with_retries", return_value=response),
        ):
            media_id, meta = publish_to_wp.upload_image(None, "Title", "bitcoin", article=ARTICLE)
        self.assertEqual(media_id, 77)
        self.assertEqual(meta["provider"], "openverse")
        generated.assert_not_called()

    def test_candidate_budget_exhaustion_blocks_generated_fallback(self) -> None:
        first, second = candidate("openverse", "budget-first"), candidate("openverse", "budget-second")
        search_result = search_images(
            ARTICLE, providers=[StaticProvider("openverse", [first, second])],
            downloader=StaticDownloader(), local_usage=[], recent_wp_usage=[],
            global_candidate_limit=1, post_download_validator=lambda *_args: False,
        )
        self.assertTrue(search_result.search_budget_exhausted)
        self.assertFalse(search_result.all_available_providers_exhausted)
        with (
            patch.object(
                publish_to_wp, "_search_stock_image_content",
                return_value=(None, search_result.all_available_providers_exhausted),
            ),
            patch.object(publish_to_wp, "_generated_image_content") as generated,
        ):
            media_id, _meta = publish_to_wp.upload_image(None, "Title", "bitcoin", article=ARTICLE)
        self.assertIsNone(media_id)
        generated.assert_not_called()

    def test_generated_fallback_reached_only_after_valid_exhaustion(self) -> None:
        response = Mock()
        response.json.return_value = {"id": 78}
        empty = search_images(
            ARTICLE, providers=[StaticProvider('openverse', [])], local_usage=[], recent_wp_usage=[],
        )
        with (
            patch.object(publish_to_wp, 'search_images', return_value=empty),
            patch.object(publish_to_wp, "_generated_image_content", return_value=self._selected("grok")) as generated,
            patch.object(publish_to_wp, "_post_with_retries", return_value=response),
        ):
            media_id, _meta = publish_to_wp.upload_image(None, "Title", "bitcoin", article=ARTICLE)
        self.assertEqual(media_id, 78)
        generated.assert_called_once_with("grok", "Title", "bitcoin", fallback_used=False)

        with (
            patch.object(publish_to_wp, "_search_stock_image_content", return_value=(None, False)),
            patch.object(publish_to_wp, "_generated_image_content") as unavailable_generated,
        ):
            media_id, _meta = publish_to_wp.upload_image(None, "Title", "bitcoin", article=ARTICLE)
        self.assertIsNone(media_id)
        unavailable_generated.assert_not_called()

    def test_http_404_candidate_exhaustion_allows_generated_fallback(self) -> None:
        item = candidate("openverse", "only-missing")
        search_result = search_images(
            ARTICLE,
            providers=[StaticProvider("openverse", [item])],
            downloader=ImageDownloader(
                session=QueueDownloadSession([FakeDownloadResponse(404)]),
                max_retries=0,
                sleeper=lambda _seconds: None,
            ),
            local_usage=[],
            recent_wp_usage=[],
        )
        self.assertTrue(search_result.all_available_providers_exhausted)
        response = Mock()
        response.json.return_value = {"id": 79}
        with (
            patch.object(publish_to_wp, 'search_images', return_value=search_result),
            patch.object(
                publish_to_wp,
                "_generated_image_content",
                return_value=self._selected("grok"),
            ) as generated,
            patch.object(publish_to_wp, "_post_with_retries", return_value=response),
        ):
            media_id, _meta = publish_to_wp.upload_image(None, "Title", "bitcoin", article=ARTICLE)
        self.assertEqual(media_id, 79)
        generated.assert_called_once_with("grok", "Title", "bitcoin", fallback_used=False)

    def test_provider_timeout_prevents_generation_when_override_is_false(self) -> None:
        item = candidate("openverse", "timed-out")
        search_result = search_images(
            ARTICLE,
            providers=[StaticProvider("openverse", [item])],
            downloader=ImageDownloader(
                session=QueueDownloadSession([requests.Timeout("authenticated URL")]),
                max_retries=0,
                sleeper=lambda _seconds: None,
            ),
            local_usage=[],
            recent_wp_usage=[],
        )
        self.assertFalse(search_result.all_available_providers_exhausted)
        with (
            patch.object(
                publish_to_wp,
                "_search_stock_image_content",
                return_value=(None, search_result.all_available_providers_exhausted),
            ),
            patch.object(publish_to_wp, "_generated_image_content") as generated,
        ):
            media_id, _meta = publish_to_wp.upload_image(None, "Title", "bitcoin", article=ARTICLE)
        self.assertIsNone(media_id)
        generated.assert_not_called()

    def test_final_conversion_failure_tries_second_candidate_without_generation(self) -> None:
        first = candidate("openverse", "conversion-fails")
        first.final_score = 0.96
        second = candidate("openverse", "conversion-succeeds")
        second.final_score = 0.90
        provider = StaticProvider("openverse", [first, second])
        loader = StaticDownloader()
        response = Mock()
        response.json.return_value = {"id": 80}
        converted = (
            b"prepared-hero",
            {"width": 1600, "height": 900, "output_width": 1536, "output_height": 1024},
        )
        with (
            patch("image_search.selection.build_provider_registry", return_value=[provider]),
            patch("image_search.selection.load_image_usage", return_value=[]),
            patch("image_search.selection.load_recent_wp_image_usage", return_value=[]),
            patch("image_search.selection.ImageDownloader", return_value=loader),
            patch("image_search.selection.score_candidate", side_effect=lambda item, _article: item),
            patch.object(
                publish_to_wp,
                "_cover_bytes_to_1536x1024",
                side_effect=[None, converted],
            ) as converter,
            patch.object(publish_to_wp, "_generated_image_content") as generated,
            patch.object(publish_to_wp, "_post_with_retries", return_value=response),
        ):
            media_id, meta = publish_to_wp.upload_image(None, "Title", "bitcoin", article=ARTICLE)
        self.assertEqual(media_id, 80)
        self.assertEqual(meta["asset_id"], "conversion-succeeds")
        self.assertEqual(converter.call_count, 2)
        generated.assert_not_called()

    def test_wordpress_media_metadata_payload_includes_complete_attribution(self) -> None:
        raw = {
            "id": "ov-media",
            "foreign_identifier": "foreign-media",
            "source": "flickr",
            "url": "https://live.staticflickr.com/media.jpg",
            "foreign_landing_url": "https://flickr.com/photos/media",
            "creator": "Media Creator",
            "license": "by",
            "license_version": "4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "title": "Media work",
            "width": 1600,
            "height": 900,
        }
        item = OpenverseProvider(enabled=False).normalize_candidate(raw, "bitcoin", 0)
        self.assertIsNotNone(item)
        assert item is not None
        response = Mock()
        with patch.object(publish_to_wp.session, "post", return_value=response) as post:
            publish_to_wp.set_media_details(
                81,
                "Bitcoin market",
                caption=item.attribution_text,
                description=item.attribution_text,
            )
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["caption"], item.attribution_text)
        self.assertEqual(payload["description"], item.attribution_text)
        self.assertIn(raw["foreign_landing_url"], payload["description"])
        self.assertIn(raw["license_url"], payload["description"])
        response.raise_for_status.assert_called_once_with()

    def test_openverse_attribution_flows_through_upload_image_to_wordpress_metadata(self) -> None:
        raw = {
            "id": "ov-integration",
            "foreign_identifier": "foreign-integration",
            "source": "flickr",
            "url": "https://live.staticflickr.com/integration.jpg",
            "foreign_landing_url": "https://flickr.com/photos/integration",
            "creator": "Integration Creator",
            "creator_url": "https://flickr.com/people/integration",
            "license": "by",
            "license_version": "4.0",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "title": "Bitcoin liquidity work",
            "tags": [{"name": "bitcoin"}, {"name": "liquidity"}],
        }
        item = OpenverseProvider(enabled=False, threshold=0.30).normalize_candidate(
            raw,
            "bitcoin liquidity",
            0,
        )
        self.assertIsNotNone(item)
        assert item is not None
        provider = StaticProvider("openverse", [item])
        loader = ImageDownloader(
            session=QueueDownloadSession([FakeDownloadResponse(200, encoded_image_bytes())]),
            max_retries=0,
            sleeper=lambda _seconds: None,
        )
        media_response = Mock()
        media_response.json.return_value = {"id": 82}
        with (
            patch("image_search.selection.build_provider_registry", return_value=[provider]),
            patch("image_search.selection.load_image_usage", return_value=[]),
            patch("image_search.selection.load_recent_wp_image_usage", return_value=[]),
            patch("image_search.selection.ImageDownloader", return_value=loader),
            patch.object(publish_to_wp, "_generated_image_content") as generated,
            patch.object(publish_to_wp, "_post_with_retries", return_value=media_response),
        ):
            media_id, meta = publish_to_wp.upload_image(
                None,
                "Article title",
                "bitcoin,liquidity",
                article={**ARTICLE, "seo_focus": "Bitcoin liquidity"},
            )
        self.assertEqual(media_id, 82)
        self.assertEqual(meta["provider"], "openverse")
        generated.assert_not_called()
        metadata_call = self.session_post.call_args
        self.assertTrue(metadata_call.args[0].endswith("/wp-json/wp/v2/media/82"))
        payload = metadata_call.kwargs["json"]
        attribution = payload["description"]
        self.assertNotEqual(payload["caption"], attribution)
        for expected in (raw["title"], raw["creator"], "CC BY 4.0", "Cropped"):
            self.assertIn(expected, payload["caption"])
        for forbidden in ("<", ">", "href=", "rel=", "https://", "http://"):
            self.assertNotIn(forbidden, payload["caption"])
        for expected in (
            raw["title"],
            raw["creator"],
            raw["foreign_landing_url"],
            "CC BY 4.0",
            raw["license_url"],
        ):
            self.assertIn(expected, attribution)

    def test_v1_rollback_calls_original_selector(self) -> None:
        selected = self._selected("pexels")
        with (
            patch.object(publish_to_wp, "IMAGE_SEARCH_ENGINE", "v1"),
            patch.object(publish_to_wp, "_stock_image_content_v1", return_value=selected) as v1,
            patch.object(publish_to_wp, "_stock_image_content_v2") as v2,
        ):
            result, exhausted = publish_to_wp._search_stock_image_content(ARTICLE)
        self.assertIs(result, selected)
        self.assertTrue(exhausted)
        v1.assert_called_once_with(ARTICLE)
        v2.assert_not_called()


class IdentityTransportFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        scorer = patch("image_search.selection.score_candidate", side_effect=lambda item, _article: item)
        scorer.start()
        self.addCleanup(scorer.stop)

    @staticmethod
    def variants(*, same_url: bool = False) -> tuple[ImageCandidate, ImageCandidate]:
        first = candidate("openverse", "indexed", canonical_source="wikimedia:123")
        alternate = candidate(
            "wikimedia", "123", canonical_source="wikimedia:123",
            image_url=first.usable_url if same_url else "https://images.example/wikimedia/original.jpg",
        )
        first.final_score, alternate.final_score = .95, .99
        return first, alternate

    @staticmethod
    def search(first, alternate, loader, *, other=None, **kwargs):
        return search_images(
            ARTICLE,
            providers=[StaticProvider("openverse", [first] + ([other] if other else [])),
                       StaticProvider("wikimedia", [alternate])],
            downloader=loader, local_usage=kwargs.pop("local_usage", []),
            recent_wp_usage=kwargs.pop("recent_wp_usage", []), **kwargs,
        )

    def test_preferred_variant_succeeds_without_downloading_alternate(self) -> None:
        first, alternate = self.variants()
        loader = Mock(download=Mock(return_value=downloaded(b"shared")))
        result = self.search(first, alternate, loader)
        self.assertIs(result.candidate, first)
        self.assertEqual([call.args[0] for call in loader.download.call_args_list], [first])

    def test_404_recovers_alternate_including_identical_provider_urls(self) -> None:
        for same_url in (False, True):
            with self.subTest(same_url=same_url):
                first, alternate = self.variants(same_url=same_url)
                loader = Mock(download=Mock(side_effect=[ImageDownloadError("http_404"), downloaded(b"shared")]))
                result = self.search(first, alternate, loader)
                self.assertIs(result.candidate, alternate)
                self.assertEqual([call.args[0] for call in loader.download.call_args_list], [first, alternate])
                self.assertEqual(result.candidate.provider, "wikimedia")
                self.assertEqual(result.candidate.usable_url, alternate.usable_url)
                self.assertEqual(result.candidate.attribution_text, alternate.attribution_text)
                self.assertEqual(result.candidate.license_url, alternate.license_url)
                self.assertEqual(result.provider_stats["openverse"]["download_attempted"], 1)
                self.assertEqual(result.provider_stats["wikimedia"]["download_attempted"], 1)

    def test_conversion_failure_does_not_poison_identical_content_alternate(self) -> None:
        for failure in (False, ValueError("conversion unavailable")):
            with self.subTest(failure=type(failure).__name__):
                first, alternate = self.variants()
                image = downloaded(b"identical bytes")
                loader = Mock(download=Mock(return_value=image))
                validator = Mock(side_effect=[failure, True])
                result = self.search(first, alternate, loader, post_download_validator=validator)
                self.assertIs(result.candidate, alternate)
                self.assertEqual(loader.download.call_count, 2)
                self.assertEqual(validator.call_count, 2)
                self.assertEqual(result.rejection_counts.get("conversion_failed"), 1)
                self.assertNotIn("duplicate_content", result.rejection_counts)

    def test_all_group_variants_fail_before_next_identity_is_tried(self) -> None:
        first, alternate = self.variants()
        other = candidate("openverse", "other", canonical_source="wikimedia:456")
        other.final_score = .9
        loader = Mock(download=Mock(side_effect=[
            ImageDownloadError("http_404"), ImageDownloadError("invalid_image"), downloaded(b"other"),
        ]))
        result = self.search(first, alternate, loader, other=other)
        self.assertIs(result.candidate, other)
        self.assertEqual([call.args[0] for call in loader.download.call_args_list], [first, alternate, other])

    def test_budget_ends_before_untried_same_asset_alternate(self) -> None:
        first, alternate = self.variants(same_url=True)
        loader = Mock(download=Mock(side_effect=ImageDownloadError("http_404")))
        result = self.search(first, alternate, loader, global_candidate_limit=1)
        self.assertEqual(loader.download.call_count, 1)
        self.assertTrue(result.search_budget_exhausted)
        self.assertFalse(result.all_available_providers_exhausted)
        self.assertFalse(result.generation_allowed)

    def test_later_variant_history_alias_blocks_whole_group_before_download(self) -> None:
        for history_kind in ("local_usage", "recent_wp_usage"):
            with self.subTest(history_kind=history_kind):
                first, alternate = self.variants()
                alternate.identity_aliases.append("https://source.example/legacy-only-alternate")
                entry = {"asset_key": alternate.identity_aliases[-1]} if history_kind == "local_usage" else {
                    "post_excerpt": alternate.identity_aliases[-1],
                }
                loader = Mock()
                result = self.search(first, alternate, loader, **{history_kind: [entry]})
                loader.download.assert_not_called()
                self.assertTrue(result.all_available_providers_exhausted)
                reason = "local_history_identity_reuse" if history_kind == "local_usage" else "wordpress_history_reuse"
                self.assertEqual(result.rejection_counts[reason], 2)

    def test_ineligible_linkage_member_still_carries_history(self) -> None:
        first, alternate = self.variants()
        alternate.final_score = .1
        alternate.identity_aliases.append("legacy:used-only-alternate")
        loader = Mock()
        result = self.search(first, alternate, loader, local_usage=[{"asset_key": "legacy:used-only-alternate"}])
        loader.download.assert_not_called()
        self.assertEqual(result.rejection_counts["score_below_threshold"], 1)
        self.assertEqual(result.rejection_counts["local_history_identity_reuse"], 1)

    def test_ineligible_earlier_member_does_not_promote_later_provider_group(self) -> None:
        first, alternate = self.variants()
        first.license_name = "cc-by-sa"
        other = candidate("openverse", "usable", canonical_source="wikimedia:456")
        other.final_score = .8
        loader = StaticDownloader()
        result = self.search(first, alternate, loader, other=other)
        self.assertIs(result.candidate, other)
        self.assertEqual(loader.calls, [other.asset_key])

    def test_downloaded_history_hash_blocks_all_remaining_group_variants(self) -> None:
        image = downloaded(b"already used")
        for entry, reason in (
            ({"content_sha256": image.content_sha256}, "local_history_sha_reuse"),
            ({"perceptual_hash": image.perceptual_hash}, "local_history_dhash_reuse"),
        ):
            with self.subTest(reason=reason):
                first, alternate = self.variants()
                loader = Mock(download=Mock(return_value=image))
                result = self.search(first, alternate, loader, local_usage=[entry], global_candidate_limit=1)
                self.assertEqual(loader.download.call_count, 1)
                self.assertEqual(result.rejection_counts[reason], 2)
                self.assertFalse(result.search_budget_exhausted)
                self.assertTrue(result.all_available_providers_exhausted)

    def test_transitive_history_identity_blocks_every_linked_variant(self) -> None:
        first, alternate = self.variants()
        other = candidate("openverse", "bridge-end", canonical_source="wikimedia:456")
        other.final_score = .9
        alternate.identity_aliases.append(other.canonical_source)
        loader = Mock()
        result = self.search(first, alternate, loader, other=other, local_usage=[{"asset_key": other.asset_key}])
        loader.download.assert_not_called()
        self.assertEqual(result.rejection_counts["local_history_identity_reuse"], 3)

    def test_conversion_failure_still_protects_against_cross_group_content_duplicates(self) -> None:
        first, alternate = self.variants()
        other = candidate("openverse", "different-identity", canonical_source="wikimedia:456")
        other.final_score = .9
        image = downloaded(b"same visual content")
        loader = Mock(download=Mock(side_effect=[image, ImageDownloadError("http_404"), image]))
        validator = Mock(return_value=False)
        result = self.search(first, alternate, loader, other=other, post_download_validator=validator)
        self.assertIsNone(result.candidate)
        self.assertEqual(loader.download.call_count, 3)
        validator.assert_called_once_with(first, image)
        self.assertEqual(result.rejection_counts["duplicate_content"], 1)

    def test_successful_alternate_variant_prevents_generated_fallback(self) -> None:
        from tests.test_wikimedia_provider import candidate as wikimedia_candidate
        first, _alternate = self.variants()
        alternate = wikimedia_candidate()
        alternate.final_score = .99
        loader = Mock(download=Mock(side_effect=[ImageDownloadError("http_404"), downloaded(b"shared")]))
        converted = (b"prepared-jpeg", {"width": 1600, "height": 900})
        with (
            patch.multiple(publish_to_wp, IMAGE_SEARCH_ENGINE="v2", IMAGE_SOURCE_MODE="hybrid",
                           IMAGE_SOURCE_PRIORITY="stock_first", USE_SOURCE_IMAGES=False,
                           IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=True, IMAGE_GENERATION_ON_PROVIDER_ERROR=False),
            patch("image_search.selection.build_provider_registry", return_value=[
                StaticProvider("openverse", [first]), StaticProvider("wikimedia", [alternate]),
            ]),
            patch("image_search.selection.load_image_usage", return_value=[]),
            patch("image_search.selection.load_recent_wp_image_usage", return_value=[]),
            patch("image_search.selection.ImageDownloader", return_value=loader),
            patch.object(publish_to_wp, "_cover_bytes_to_1536x1024", return_value=converted),
            patch.object(publish_to_wp, "upload_media", return_value=77),
            patch.object(publish_to_wp, "set_media_details", return_value=True),
            patch.object(publish_to_wp, "_generated_image_content") as generate,
        ):
            media_id, metadata = publish_to_wp.upload_image(None, ARTICLE["title"], "bitcoin", article=ARTICLE)
        self.assertEqual(media_id, 77)
        self.assertEqual(metadata["provider"], "wikimedia")
        self.assertEqual(metadata["image_url"], alternate.usable_url)
        self.assertEqual(metadata["provider_attribution_text"], alternate.attribution_text)
        self.assertEqual(loader.download.call_count, 2)
        generate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
