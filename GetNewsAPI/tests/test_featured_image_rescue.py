"""Offline tests of stock rescue through the publication boundary."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import hashlib
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from image_search import emergency, selection
from image_search.downloader import ImageDownloadError
from image_search.models import DownloadedImage, ImageCandidate
from image_search.provider import ImageSearchProvider, ProviderUnavailable
from publishing import PublicationArticle, PublicationContext, PublicationImage
from publishing.wordpress import media, publisher
from publishing.wordpress.stock_library import StockLibraryResult


ARTICLE = {
    "id": 101, "title": "Bitcoin market liquidity rises", "seo_focus": "Bitcoin market liquidity",
    "full_text": "Markets liquidity rises.", "category": "Markets", "hashtags": "bitcoin,markets",
    "seo_meta": "Bitcoin market liquidity improves.", "news_url": "https://news.example.org/bitcoin",
}


def stock(provider: str, asset_id: str, score: float, *, variant: str = "") -> ImageCandidate:
    if provider == "pexels":
        source = f'https://www.pexels.com/photo/image-{asset_id}/'
        url = f"https://images.pexels.com/photos/{asset_id}/bitcoin{variant}.jpg"
        license_name, license_url, threshold = "pexels-license", "https://www.pexels.com/license/", 0.72
    else:
        source = f'https://pixabay.com/photos/image-{asset_id}/'
        url = f"https://cdn.pixabay.com/photo/2026/01/01/00/00/bitcoin-{asset_id}{variant}.jpg"
        license_name, license_url, threshold = "pixabay-content-license", "https://pixabay.com/service/license-summary/", 0.78
    return ImageCandidate(
        provider=provider, asset_id=asset_id, canonical_source=f"{provider}:{asset_id}",
        image_url=url, source_page_url=source, creator_name="Fixture Creator",
        license_name=license_name, license_url=license_url,
        attribution_text=f"Photo by Fixture Creator. Source: {source}. License: {license_url}",
        width=1600, height=900, mime_type="image/jpeg", provider_threshold=threshold,
        metadata={"fixture_score": score, "metadata_text": "bitcoin market liquidity", "attribution_complete": True},
    )


class FixtureProvider(ImageSearchProvider):
    def __init__(self, name: str, items: list[ImageCandidate] | None = None, *, failure: bool = False) -> None:
        self.provider_name, self.enabled, self.candidate_threshold = name, True, 0.0
        self.items, self.failure, self.calls = items or [], failure, []

    def search(self, query: str) -> list[ImageCandidate]:
        self.calls.append(query)
        if self.failure:
            raise ProviderUnavailable("openverse", "edge_access_denied", status_code=403,
                                      content_type="text/html", server_cloudflare=True, cf_ray_present=True)
        if len(self.calls) > 1:
            return []
        for item in self.items:
            item.query = query
        return self.items

    def normalize_candidate(self, raw: dict, query: str, provider_rank: int) -> ImageCandidate | None:
        raise NotImplementedError


class FixtureDownloader:
    def __init__(self, failures: dict[tuple[str, str], ImageDownloadError] | None = None) -> None:
        self.failures, self.calls = failures or {}, []

    def download(self, candidate: ImageCandidate) -> DownloadedImage:
        transport = candidate.provider, candidate.usable_url
        self.calls.append(transport)
        if transport in self.failures:
            raise self.failures[transport]
        content = candidate.asset_key.encode()
        digest = hashlib.sha256(content).hexdigest()
        image = DownloadedImage(content, "image/jpeg", 1600, 900, digest, digest[:16])
        candidate.content_sha256, candidate.perceptual_hash = image.content_sha256, image.perceptual_hash
        return image


class FeaturedStockRescueTests(unittest.TestCase):
    @contextmanager
    def route(self, providers, *, downloader=None, local_usage=None, metadata_outcomes=None, engine="v2",
              require=False, generation_results=None, rescue_limit=10, rescue_enabled=True,
              fallback_enabled=True, mode="hybrid", priority="stock_first", strict_limit=None):
        loader = downloader or FixtureDownloader()
        results, events = [], []

        def score(candidate, _article):
            candidate.final_score = candidate.metadata["fixture_score"]
            return candidate

        def strict(article, **kwargs):
            if strict_limit is not None:
                kwargs["global_candidate_limit"] = strict_limit
            result = selection.search_images(article, providers=providers, downloader=loader,
                                             local_usage=local_usage or [], recent_wp_usage=[], **kwargs)
            results.append(result)
            events.append(("strict_completed", result.candidate is not None))
            return result

        def rescue(*args, **kwargs):
            result = emergency.rescue_images(*args, **kwargs)
            events.append(("rescue_completed", result.emergency_summary.get("emergency_completed", False)))
            return result

        def generate(provider, *_args, **_kwargs):
            events.append(("generated", provider))
            result = (generation_results or {}).get(provider)
            if isinstance(result, Exception):
                raise result
            if result is None:
                return None
            content, filename, metadata = result
            return content, filename, {**metadata, "openai_fallback_used": bool(_kwargs.get("fallback_used"))}

        with ExitStack() as stack:
            stack.enter_context(patch.object(publisher.PublicationRepository, 'recent_published_stock', return_value=[]))
            for name, value in {
                'IMAGE_STOCK_LIBRARY_REUSE_ENABLED': True,
                "IMAGE_SEARCH_ENGINE": engine, "IMAGE_SOURCE_MODE": mode, "IMAGE_SOURCE_PRIORITY": priority,
                "USE_SOURCE_IMAGES": False, "PRIMARY_IMAGE_PROVIDER": "grok", "IMAGE_FALLBACK_PROVIDER": "openai",
                "OPENAI_IMAGE_FALLBACK": fallback_enabled, "IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED": True,
                "IMAGE_GENERATION_ON_PROVIDER_ERROR": False, "IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED": rescue_enabled,
                "IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT": rescue_limit, "IMAGE_REQUIRE_FEATURED_IMAGE": require,
            }.items():
                stack.enter_context(patch.object(publisher, name, value))
            stack.enter_context(patch.object(selection, "score_candidate", side_effect=score))
            stack.enter_context(patch.object(publisher, "search_images", side_effect=strict))
            cover = stack.enter_context(patch.object(publisher, "_cover_bytes_to_1536x1024", return_value=(b"hero", {"width": 1536, "height": 1024})))
            upload = stack.enter_context(patch.object(publisher, "upload_media", side_effect=iter(range(701, 751))))
            metadata = stack.enter_context(patch.object(publisher, "set_media_details", return_value=True, side_effect=metadata_outcomes))
            generate = stack.enter_context(patch.object(publisher, "_generated_image_content", side_effect=generate))
            rescue = stack.enter_context(patch.object(publisher, "rescue_images", side_effect=rescue))
            yield SimpleNamespace(loader=loader, results=results, cover=cover, upload=upload,
                                  metadata=metadata, generate=generate, rescue=rescue, events=events)

    def upload(self):
        return publisher.upload_image(None, ARTICLE["title"], ARTICLE["hashtags"], article=ARTICLE)

    def test_exact_dev_failures_rescue_safe_pexels_and_publish_featured_media(self) -> None:
        low, best = stock("pexels", "101", 0.60), stock("pexels", "102", 0.71)
        pixabay = [stock("pixabay", "201", 0.90), stock("pixabay", "202", 0.91)]
        providers = [FixtureProvider("pexels", [low, best]), FixtureProvider("pixabay", pixabay),
                     FixtureProvider("openverse", failure=True), FixtureProvider("wikimedia")]
        loader = FixtureDownloader({(item.provider, item.usable_url): ImageDownloadError("http_429", provider_unavailable=True) for item in pixabay})
        with self.route(providers, downloader=loader) as route, self.assertLogs(level="INFO") as logs:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual(metadata["asset_key"], best.asset_key)
        self.assertTrue(metadata["emergency_stock_rescue"])
        self.assertFalse(metadata["strict_stock_selected"])
        self.assertEqual(metadata["emergency_original_rejection_reason"], "score_below_threshold")
        self.assertFalse(route.results[0].generation_allowed)
        self.assertFalse(route.results[0].all_available_providers_exhausted)
        self.assertIn("openverse", route.results[0].provider_failures)
        self.assertIn("pixabay", route.results[0].provider_failures)
        self.assertEqual(route.loader.calls[-1], ("pexels", best.usable_url))
        for item in pixabay:
            self.assertEqual(route.loader.calls.count((item.provider, item.usable_url)), 1)
        self.assertEqual(metadata["emergency_download_attempts"], 1)
        route.generate.assert_not_called()
        self.assertIn("reason=emergency_stock_selected", " ".join(logs.output))

        adapter = publisher.WordPressPublisher()
        post_response = Mock(status_code=201)
        post_response.json.return_value = {"id": 801, "link": "https://news.example.org/published"}
        with (
            patch.object(adapter, "_validate_yoast"), patch.object(adapter, "reconcile", return_value=None),
            patch.object(adapter, "_write_yoast"), patch.object(publisher, "ensure_category", return_value=1),
            patch.object(publisher, "ensure_term", return_value=2), patch.object(publisher.session, "post", return_value=post_response) as post,
            patch.object(publisher, "record_image_usage") as usage, patch("builtins.print"),
        ):
            result = adapter.publish(PublicationArticle.from_mapping(ARTICLE), PublicationImage(media_id, metadata),
                                     PublicationContext(datetime(2026, 10, 28, tzinfo=timezone.utc), creation_is_fresh=True))
        self.assertTrue(result.success)
        self.assertEqual(post.call_args.kwargs["json"]["featured_media"], 701)
        usage.assert_called_once_with(metadata, 801, ARTICLE["title"])
        self.assertEqual(usage.call_args.args[0]["license_name"], "pexels-license")

    def test_strict_success_does_not_attempt_rescue_or_upload_twice(self) -> None:
        item = stock("pexels", "111", 0.90)
        with self.route([FixtureProvider("pexels", [item])]) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertTrue(metadata["strict_stock_selected"])
        self.assertFalse(metadata["emergency_selected"])
        self.assertEqual(route.loader.calls, [(item.provider, item.usable_url)])
        route.upload.assert_called_once()
        route.metadata.assert_called_once()
        route.rescue.assert_not_called()
        route.generate.assert_not_called()

    def test_strict_budget_zero_rescues_fresh_above_threshold_and_publishes_featured_media(self) -> None:
        item = stock("pexels", "301", 0.99)
        with self.route([FixtureProvider("pexels", [item])], strict_limit=0, require=True,
                        generation_results={"grok": self.generated("grok"), "openai": self.generated("openai")}) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertIsNone(route.results[0].candidate)
        self.assertTrue(route.results[0].search_budget_exhausted)
        self.assertFalse(route.results[0].generation_allowed)
        self.assertEqual(route.results[0].rescue_context.strict_attempted_transports, set())
        self.assertEqual(metadata["provider"], "pexels")
        self.assertTrue(metadata["emergency_stock_rescue"])
        self.assertEqual(metadata["emergency_rescue_tier"], 0)
        self.assertEqual(metadata["emergency_original_rejection_reason"], "strict_unattempted")
        self.assertEqual(metadata["original_score"], 0.99)
        self.assertEqual(metadata["original_threshold"], 0.72)
        self.assertNotIn("score_below_threshold", metadata["emergency_original_rejection_reason"])
        self.assertEqual(route.loader.calls, [(item.provider, item.usable_url)])
        route.generate.assert_not_called()

        adapter = publisher.WordPressPublisher()
        response = Mock(status_code=201)
        response.json.return_value = {"id": 901, "link": "https://news.example.org/tier-zero"}
        with (
            patch.object(adapter, "_validate_yoast"), patch.object(adapter, "reconcile", return_value=None),
            patch.object(adapter, "_write_yoast"), patch.object(publisher, "ensure_category", return_value=1),
            patch.object(publisher, "ensure_term", return_value=2), patch.object(publisher.session, "post", return_value=response) as post,
            patch.object(publisher, "record_image_usage") as usage, patch("builtins.print"),
        ):
            result = adapter.publish(PublicationArticle.from_mapping(ARTICLE), PublicationImage(media_id, metadata),
                                     PublicationContext(datetime(2026, 10, 28, tzinfo=timezone.utc), creation_is_fresh=True))
        self.assertTrue(result.success)
        self.assertEqual(post.call_args.kwargs["json"]["featured_media"], 701)
        usage.assert_called_once_with(metadata, 901, ARTICLE["title"])
        self.assertEqual(usage.call_args.args[0]["emergency_rescue_tier"], 0)
        self.assertEqual(usage.call_args.args[0]["license_name"], item.license_name)

    def test_consumed_strict_budget_leaves_later_fresh_candidate_for_tier_zero(self) -> None:
        failed, unattempted = stock("pexels", "311", 0.99), stock("pexels", "312", 0.98)
        loader = FixtureDownloader({(failed.provider, failed.usable_url): ImageDownloadError("http_429", provider_unavailable=True)})
        with self.route([FixtureProvider("pexels", [failed, unattempted])], downloader=loader, strict_limit=1, require=True,
                        generation_results={"grok": self.generated("grok")}) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertTrue(route.results[0].search_budget_exhausted)
        self.assertEqual(route.results[0].provider_stats["pexels"]["download_attempted"], 1)
        self.assertEqual(route.results[0].rescue_context.strict_attempted_transports, {(failed.provider, failed.usable_url)})
        self.assertEqual(metadata["asset_key"], unattempted.asset_key)
        self.assertEqual(metadata["emergency_rescue_tier"], 0)
        self.assertEqual(metadata["emergency_original_rejection_reason"], "strict_unattempted")
        self.assertEqual(metadata["emergency_download_attempts"], 1)
        self.assertEqual(route.loader.calls, [(failed.provider, failed.usable_url), (unattempted.provider, unattempted.usable_url)])
        route.generate.assert_not_called()

    @patch.multiple(publisher, BFL_API_KEY='fixture', BFL_IMAGE_ENABLED=True)
    def test_metadata_failure_never_permits_reupload_or_generation_for_partial_search(self) -> None:
        '''Only fresh stock reaches WordPress even if metadata updates fail on both available photos.'''
        tier_zero = stock('pexels', '321', 0.97)
        tier_one = stock('pexels', '322', 0.71)
        recent_high = stock('pexels', '323', 0.96)
        recent_low = stock('pexels', '324', 0.70)
        duplicate = stock('pexels', '325', 0.99)
        items = [duplicate, recent_low, recent_high, tier_one, tier_zero]
        content_sha = hashlib.sha256(duplicate.asset_key.encode()).hexdigest()
        local_usage = [
            {'asset_key': recent_high.asset_key}, {'asset_key': recent_low.asset_key}, {'content_sha256': content_sha},
        ]
        failures = [media.MediaMetadataError('metadata_update_failed') for _ in range(2)]
        with self.route([FixtureProvider('pexels', items)], strict_limit=1, require=True,
                        local_usage=local_usage, metadata_outcomes=[*failures, True],
                        generation_results={'openai': self.generated('openai')}) as route:
            media_id, metadata = self.upload()
        self.assertIsNone(media_id)
        self.assertEqual([call.args[0] for call in route.cover.call_args_list],
                         [item.asset_key.encode() for item in (tier_zero, tier_one)])
        self.assertEqual([item.metadata['emergency_rescue_tier'] for item in (tier_zero, tier_one)], [0, 1])
        self.assertEqual(tier_zero.metadata['emergency_original_rejection_reason'], 'strict_unattempted')
        self.assertEqual(route.results[0].rescue_context.strict_attempted_transports,
                         {(duplicate.provider, duplicate.usable_url)})
        self.assertFalse(route.results[0].generation_allowed)
        self.assertEqual(route.loader.calls, [(item.provider, item.usable_url) for item in (duplicate, tier_zero, tier_one)])
        self.assertEqual(metadata['emergency_download_attempts'], 2)
        self.assertTrue(metadata['emergency_completed'])
        self.assertFalse(metadata['emergency_selected'])
        self.assertFalse(metadata['final_generation_rescue_allowed'])
        self.assertEqual(metadata['generation_blocked_reason'], 'stock_search_limit')
        self.assertTrue(metadata['final_image_failure'])
        route.generate.assert_not_called()
        self.assertEqual(route.upload.call_count, 2)
        self.assertEqual(route.metadata.call_count, 2)

    def test_strict_attribution_failure_tries_next_strict_candidate(self) -> None:
        first, second = stock("pexels", "121", 0.95), stock("pexels", "122", 0.90)
        with self.route([FixtureProvider("pexels", [first, second])],
                        metadata_outcomes=[media.MediaMetadataError("metadata_update_failed"), True]) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 702)
        self.assertEqual(metadata["asset_key"], second.asset_key)
        self.assertTrue(metadata["strict_stock_selected"])
        self.assertEqual(len(route.loader.calls), 2)
        self.assertEqual(route.metadata.call_count, 2)
        route.rescue.assert_not_called()
        route.generate.assert_not_called()

    def test_rescue_attribution_failure_tries_same_identity_alternate_transport(self) -> None:
        first, second = stock("pexels", "131", 0.71), stock("pexels", "131", 0.70, variant="-alternate")
        with self.route([FixtureProvider("pexels", [first, second])],
                        metadata_outcomes=[media.MediaMetadataError("metadata_update_failed"), True]) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 702)
        self.assertEqual(metadata["image_url"], second.usable_url)
        self.assertTrue(metadata["emergency_stock_rescue"])
        self.assertEqual(route.loader.calls, [(first.provider, first.usable_url), (second.provider, second.usable_url)])
        self.assertEqual(metadata["emergency_download_attempts"], 2)
        self.assertEqual(route.metadata.call_count, 2)
        route.generate.assert_not_called()

    def test_fresh_below_threshold_precedes_recent_above_threshold_rescue(self) -> None:
        fresh, recent = stock("pexels", "141", 0.69), stock("pexels", "142", 0.98)
        with self.route([FixtureProvider("pexels", [recent, fresh])], local_usage=[{"asset_key": recent.asset_key}]) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual(metadata["asset_key"], fresh.asset_key)
        self.assertEqual(route.loader.calls, [(fresh.provider, fresh.usable_url)])
        self.assertEqual(metadata["emergency_original_rejection_reason"], "score_below_threshold")
        route.generate.assert_not_called()

    def test_hard_unsafe_low_score_candidates_never_download_or_upload(self) -> None:
        for kind in ("license", "private_url", "wrong_cdn", "mime", "dimensions", "orientation", "attribution"):
            with self.subTest(kind=kind):
                item = stock("pexels", "151", 0.60)
                if kind == "license":
                    item.license_name = "unknown"
                elif kind == "private_url":
                    item.download_url = "http://127.0.0.1/private.jpg"
                elif kind == "wrong_cdn":
                    item.download_url = "https://images.pexels.com.evil.example/private.jpg"
                elif kind == "mime":
                    item.mime_type = "image/svg+xml"
                elif kind == "dimensions":
                    item.width = 1199
                elif kind == "orientation":
                    item.height = 1700
                else:
                    item.attribution_text = "x" * 17000
                with self.route([FixtureProvider("pexels", [item]), FixtureProvider("openverse", failure=True)]) as route:
                    media_id, metadata = self.upload()
                self.assertIsNone(media_id)
                self.assertEqual(route.loader.calls, [])
                route.upload.assert_not_called()
                self.assertFalse(metadata["emergency_selected"])

    def test_v1_rollback_stays_on_existing_image_route(self) -> None:
        selected = (b"v1", "pexels.jpg", {"provider": "pexels", "credit_text": "Complete existing Pexels credit"})
        with self.route([], engine="v1", require=True) as route, patch.object(publisher, "_stock_image_content_v1", return_value=selected) as v1:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual(metadata["provider"], "pexels")
        v1.assert_called_once()
        route.rescue.assert_not_called()
        route.generate.assert_not_called()

    @staticmethod
    def generated(provider: str) -> tuple[bytes, str, dict[str, str]]:
        '''Return the image metadata emitted by the chosen generator.'''
        meta = {'provider': 'grok-image' if provider == 'grok' else provider, 'credit_text': ''}
        if provider == 'flux':
            meta['image_model'] = 'flux-3-image-klein'
        return b'generated', f'{provider}.jpg', meta

    @patch.multiple(publisher, BFL_API_KEY='fixture', BFL_IMAGE_ENABLED=True)
    def test_required_generation_is_blocked_after_edge_failure(self) -> None:
        '''A blocked provider cannot count as an empty result, even with no safe local options.'''
        unsafe = stock("pexels", "161", 0.60)
        unsafe.license_name = "unknown"
        providers = [FixtureProvider("pexels", [unsafe]), FixtureProvider("pixabay"),
                     FixtureProvider("openverse", failure=True), FixtureProvider("wikimedia")]
        with self.route(providers, require=True, generation_results={"grok": self.generated("grok")}) as route:
            media_id, metadata = self.upload()
        self.assertIsNone(media_id)
        self.assertFalse(route.results[0].generation_allowed)
        self.assertFalse(route.results[0].all_available_providers_exhausted)
        self.assertEqual(metadata["emergency_candidates_available"], 0)
        self.assertTrue(metadata["emergency_completed"])
        self.assertFalse(metadata['final_generation_rescue_allowed'])
        self.assertEqual(metadata['generation_blocked_reason'], 'stock_provider_error')
        self.assertEqual(metadata['generation_attempts'], [])
        self.assertEqual(metadata['generation_succeeded'], '')
        self.assertEqual(metadata['stock_library_status'], 'exhausted')
        self.assertTrue(metadata['final_image_failure'])
        self.assertEqual(route.loader.calls, [])
        route.generate.assert_not_called()
        route.upload.assert_not_called()

    @patch.multiple(publisher, BFL_API_KEY='fixture', BFL_IMAGE_ENABLED=True)
    def test_flux_runs_first_once_after_all_stock_stages_exhausted(self) -> None:
        '''Stop at the first usable result and report exactly the providers attempted.'''
        for winner, attempts in (
            ('flux', ['flux']), ('grok', ['flux', 'grok']),
            ('openai', ['flux', 'grok', 'openai']), ('', ['flux', 'grok', 'openai']),
        ):
            results = {winner: self.generated(winner)} if winner else {}
            if winner != 'flux':
                results['flux'] = publisher.flux.FluxFailure('task_failed')
            with (
                self.subTest(winner=winner),
                self.route([FixtureProvider('pexels')], require=True, generation_results=results) as route,
            ):
                media_id, meta = self.upload()
                self.assertTrue(meta['stock_search_exhausted'])
                self.assertEqual(meta['stock_library_status'], 'exhausted')
                self.assertTrue(meta['emergency_exhausted'])
                self.assertEqual(meta['generation_blocked_reason'], '')
                self.assertEqual([call.args[0] for call in route.generate.call_args_list], attempts)
                self.assertLess(route.events.index(('rescue_completed', True)), route.events.index(('generated', 'flux')))
                self.assertEqual(meta['generation_attempts'], attempts)
                self.assertEqual(meta['generation_succeeded'], winner)
                self.assertEqual(meta['final_image_source'], 'grok-image' if winner == 'grok' else winner)
                self.assertEqual(meta['final_image_failure'], not winner)
                self.assertEqual(meta['openai_fallback_used'], winner == 'openai')
                self.assertEqual(media_id, 701 if winner else None)
                self.assertEqual(route.upload.call_count, 1 if winner else 0)
                if winner == 'flux':
                    self.assertEqual(meta['image_model'], 'flux-3-image-klein')

    @patch.multiple(publisher, BFL_API_KEY='fixture', BFL_IMAGE_ENABLED=True)
    def test_flux_upload_failure_cannot_trigger_more_generation(self) -> None:
        '''WordPress failure happens after FLUX has returned a usable image.'''
        results = {'flux': self.generated('flux'), 'grok': self.generated('grok')}
        with self.route([FixtureProvider('pexels')], require=True, generation_results=results) as route:
            route.upload.side_effect = RuntimeError('upload failed')
            media_id, meta = self.upload()
        self.assertIsNone(media_id)
        self.assertTrue(meta['final_image_failure'])
        self.assertEqual(meta['final_image_source'], '')
        self.assertEqual(meta['generation_succeeded'], 'flux')
        self.assertEqual(meta['generation_attempts'], ['flux'])
        route.generate.assert_called_once()
        route.upload.assert_called_once()

    @patch.multiple(publisher, BFL_API_KEY='fixture', BFL_IMAGE_ENABLED=True)
    def test_flux_moderation_stops_generation(self) -> None:
        '''A moderated prompt must never be forwarded to another image provider.'''
        results = {'flux': publisher.flux.FluxFailure('moderated'), 'grok': self.generated('grok')}
        with self.route([FixtureProvider('pexels')], require=True, generation_results=results) as route:
            media_id, meta = self.upload()
        self.assertIsNone(media_id)
        self.assertTrue(meta['final_image_failure'])
        self.assertEqual(meta['generation_attempts'], ['flux'])
        self.assertEqual(meta['generation_blocked_reason'], 'flux_moderated')
        self.assertEqual(meta['generation_succeeded'], '')
        route.upload.assert_not_called()

    def test_flux_requires_configured_key_and_mandatory_v2_route(self) -> None:
        '''Missing credentials, rollback or optional media retain the existing Grok route.'''
        for key, enabled, engine, required in (
            ('', True, 'v2', True), ('fixture', False, 'v2', True),
            ('fixture', True, 'v1', True), ('fixture', True, 'v2', False),
        ):
            with (
                self.subTest(key_present=bool(key), enabled=enabled, engine=engine, required=required),
                patch.multiple(publisher, BFL_API_KEY=key, BFL_IMAGE_ENABLED=enabled),
                patch.object(publisher, '_stock_image_content_v1', return_value=None),
                self.route([FixtureProvider('pexels')], engine=engine, require=required,
                           generation_results={'grok': self.generated('grok')}) as route,
            ):
                media_id, meta = self.upload()
                self.assertEqual(media_id, 701)
                self.assertEqual(meta['provider'], 'grok-image')
                self.assertEqual([call.args[0] for call in route.generate.call_args_list], ['grok'])

    @patch.multiple(publisher, BFL_API_KEY='fixture', BFL_IMAGE_ENABLED=True)
    def test_stock_library_and_rescue_take_priority_over_flux(self) -> None:
        '''A fresh candidate, verified attachment or rescue bypasses every generator.'''
        for stage, score in (('strict', 0.94), ('library', 0.68), ('rescue', 0.68)):
            provider = FixtureProvider('pexels', [stock('pexels', '162', score)])
            selected = (601, {'provider': 'pexels', 'stock_library_reused': True})
            library = StockLibraryResult('selected', selected) if stage == 'library' else StockLibraryResult('exhausted')
            with (
                self.subTest(stage=stage), self.route([provider], require=True) as route,
                patch.object(publisher, 'reuse_published_stock', return_value=library) as reuse,
            ):
                media_id, meta = self.upload()
                self.assertEqual(media_id, 601 if stage == 'library' else 701)
                self.assertEqual(meta['strict_stock_selected'], stage == 'strict')
                self.assertEqual(reuse.called, stage != 'strict')
                self.assertEqual(route.rescue.called, stage == 'rescue')
                self.assertEqual(meta['generation_attempts'], [])
                route.generate.assert_not_called()

    def test_required_stock_mode_grok_failure_uses_openai_even_normal_fallback_disabled(self) -> None:
        with self.route([FixtureProvider('pexels')], require=True, mode='stock', fallback_enabled=False,
                        generation_results={"openai": self.generated("openai")}) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual([call.args[0] for call in route.generate.call_args_list], ["grok", "openai"])
        self.assertEqual(metadata["final_image_source"], "openai")
        self.assertTrue(metadata["final_generation_rescue_allowed"])
        self.assertTrue(metadata["openai_fallback_used"])
        self.assertFalse(metadata["final_image_failure"])
        self.assertLess(route.events.index(("rescue_completed", True)), route.events.index(("generated", "grok")))

    def test_both_required_generators_failing_report_genuine_final_image_failure(self) -> None:
        '''Two attempts that return no bytes must report no generation or upload success.'''
        with self.route([FixtureProvider('pexels')], require=True, fallback_enabled=False) as route, self.assertLogs(level='INFO') as logs:
            media_id, metadata = self.upload()
        self.assertIsNone(media_id)
        self.assertEqual(metadata['generation_attempts'], ['grok', 'openai'])
        self.assertEqual(metadata['generation_succeeded'], '')
        self.assertIn('generation_attempts=grok,openai generation_succeeded=none', ' '.join(logs.output))
        self.assertEqual([call.args[0] for call in route.generate.call_args_list], ["grok", "openai"])
        self.assertTrue(metadata["final_generation_rescue_allowed"])
        self.assertTrue(metadata["final_image_failure"])
        self.assertEqual(metadata["final_image_source"], "")
        self.assertIn("reason=final_image_failure", " ".join(logs.output))
        route.upload.assert_not_called()

    def test_disabled_or_zero_budget_emergency_blocks_required_generation(self) -> None:
        '''A skipped emergency phase cannot authorize a paid fallback.'''
        for enabled, limit in ((True, 0), (False, 10)):
            with self.subTest(enabled=enabled, limit=limit):
                item = stock("pexels", "171", 0.69)
                with self.route([FixtureProvider('pexels', [item])],
                                require=True, rescue_enabled=enabled, rescue_limit=limit,
                                generation_results={"grok": self.generated("grok")}) as route:
                    media_id, metadata = self.upload()
                self.assertIsNone(media_id)
                self.assertFalse(metadata['emergency_exhausted'])
                self.assertFalse(metadata['final_generation_rescue_allowed'])
                self.assertEqual(metadata['generation_blocked_reason'], 'stock_rescue_disabled')
                self.assertEqual(metadata["emergency_download_attempts"], 0)
                self.assertEqual(route.loader.calls, [])
                route.generate.assert_not_called()

    @patch.multiple(publisher, BFL_API_KEY='fixture', BFL_IMAGE_ENABLED=True)
    def test_unchecked_stock_after_rescue_limit_blocks_both_generation_paths(self) -> None:
        '''One exhausted attempt does not rule out the next eligible stock image.'''
        for required in (False, True):
            first, pending = stock('pexels', '175', 0.70), stock('pexels', '176', 0.69)
            loader = FixtureDownloader({
                (first.provider, first.usable_url): ImageDownloadError('http_404'),
            })
            with (
                self.subTest(required=required),
                self.route([FixtureProvider('pexels', [first, pending])], require=required,
                           downloader=loader, rescue_limit=1) as route,
                patch.multiple(publisher, IMAGE_GENERATION_ON_PROVIDER_ERROR=True,
                               IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED=False),
            ):
                media_id, metadata = self.upload()
                self.assertIsNone(media_id)
                self.assertEqual(loader.calls, [(first.provider, first.usable_url)])
                self.assertTrue(metadata['stock_search_exhausted'])
                self.assertTrue(metadata['emergency_completed'])
                self.assertFalse(metadata['emergency_exhausted'])
                self.assertEqual(metadata['stock_library_status'], 'exhausted')
                self.assertEqual(metadata['generation_blocked_reason'], 'stock_rescue_incomplete')
                route.generate.assert_not_called()

    def test_missing_search_context_cannot_authorize_generation(self) -> None:
        '''An exhausted boolean by itself cannot stand in for a search and rescue history.'''
        with (
            self.route([], require=True) as route,
            patch.object(publisher, '_search_stock_image_content', return_value=(None, True)),
        ):
            media_id, metadata = self.upload()
        self.assertIsNone(media_id)
        self.assertFalse(metadata['emergency_exhausted'])
        self.assertEqual(metadata['generation_blocked_reason'], 'stock_search_incomplete')
        route.generate.assert_not_called()

    def test_all_stock_attribution_failures_block_generation(self) -> None:
        '''WordPress metadata failures must not trigger billing.'''
        strict, soft = stock("pexels", "181", 0.90), stock("pexels", "182", 0.69)
        providers = [FixtureProvider('pexels', [strict, soft])]
        with self.route(providers, require=True, generation_results={"grok": self.generated("grok")},
                        metadata_outcomes=[media.MediaMetadataError("metadata_update_failed"), media.MediaMetadataError("metadata_update_failed"), True]) as route:
            media_id, metadata = self.upload()
        self.assertIsNone(media_id)
        self.assertEqual(route.upload.call_count, 2)
        self.assertEqual(route.metadata.call_count, 2)
        self.assertEqual(route.loader.calls, [(strict.provider, strict.usable_url), (soft.provider, soft.usable_url)])
        self.assertFalse(metadata["strict_stock_selected"])
        self.assertFalse(metadata["emergency_selected"])
        self.assertTrue(metadata["emergency_completed"])
        self.assertFalse(metadata['emergency_exhausted'])
        self.assertTrue(metadata['final_image_failure'])
        route.generate.assert_not_called()

    def test_require_flag_false_preserves_provider_error_generation_block(self) -> None:
        with self.route([FixtureProvider("openverse", failure=True)], require=False,
                        generation_results={"grok": self.generated("grok")}) as route:
            media_id, metadata = self.upload()
        self.assertIsNone(media_id)
        self.assertTrue(metadata["emergency_completed"])
        self.assertFalse(metadata["final_generation_rescue_allowed"])
        self.assertTrue(metadata["final_image_failure"])
        route.generate.assert_not_called()
        route.upload.assert_not_called()

    def test_wordpress_upload_failure_is_explicit_without_extra_generation(self) -> None:
        '''Successful generation does not imply WordPress accepted the image.'''
        with self.route([FixtureProvider('pexels')], require=True,
                        generation_results={"grok": self.generated("grok"), "openai": self.generated("openai")}) as route, self.assertLogs(level="INFO") as logs:
            route.upload.side_effect = RuntimeError("private-upload-secret")
            media_id, metadata = self.upload()
        self.assertIsNone(media_id)
        self.assertTrue(metadata["final_image_failure"])
        self.assertIn("reason=final_image_failure", " ".join(logs.output))
        self.assertNotIn("private-upload-secret", " ".join(logs.output))
        self.assertEqual(metadata['generation_attempts'], ['grok'])
        self.assertEqual(metadata['generation_succeeded'], 'grok')
        self.assertEqual(metadata['final_image_source'], '')
        self.assertIn('generation_attempts=grok generation_succeeded=grok', ' '.join(logs.output))
        self.assertEqual([call.args[0] for call in route.generate.call_args_list], ["grok"])
        self.assertEqual(route.upload.call_count, 1)

    def test_generator_exception_is_sanitized_and_openai_fallback_continues(self) -> None:
        '''Only OpenAI returns bytes after the Grok attempt fails.'''
        with self.route([FixtureProvider('pexels')], require=True,
                        generation_results={"grok": RuntimeError("private-generator-secret"), "openai": self.generated("openai")}) as route, self.assertLogs(level="INFO") as logs:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual(metadata["final_image_source"], "openai")
        self.assertFalse(metadata["final_image_failure"])
        self.assertEqual([call.args[0] for call in route.generate.call_args_list], ["grok", "openai"])
        self.assertNotIn("private-generator-secret", " ".join(logs.output))
        self.assertEqual(metadata['generation_attempts'], ['grok', 'openai'])
        self.assertEqual(metadata['generation_succeeded'], 'openai')
        self.assertIn('generation_attempts=grok,openai generation_succeeded=openai', ' '.join(logs.output))

    def test_empty_generated_body_is_not_a_success(self) -> None:
        '''An empty provider response must never count as a successful generation.'''
        results = {'grok': (b'', 'empty.jpg', {'provider': 'grok-image'}), 'openai': self.generated('openai')}
        with self.route([FixtureProvider('pexels')], generation_results=results) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual(metadata['generation_attempts'], ['grok', 'openai'])
        self.assertEqual(metadata['generation_succeeded'], 'openai')
        self.assertEqual(metadata['final_image_source'], 'openai')
        self.assertEqual(route.upload.call_count, 1)

    def test_source_first_failed_upload_continues_to_strict_stock(self) -> None:
        item = stock("pexels", "191", 0.90)
        source = b"source", "source.jpg", {"provider": "source", "credit_text": ""}
        with (
            self.route([FixtureProvider("pexels", [item])], require=True, priority="source_first") as route,
            patch.object(publisher, "USE_SOURCE_IMAGES", True),
            patch.object(publisher, "_maybe_source_image_content", return_value=source),
        ):
            route.upload.side_effect = [RuntimeError("source upload failed"), 702]
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 702)
        self.assertEqual(metadata["provider"], "pexels")
        self.assertTrue(metadata["strict_stock_selected"])
        self.assertFalse(metadata["final_image_failure"])
        self.assertEqual(route.upload.call_count, 2)
        route.rescue.assert_not_called()
        route.generate.assert_not_called()

    def test_explicit_openai_only_route_is_unchanged_when_required_flag_enabled(self) -> None:
        with self.route([], require=True, priority="openai_only",
                        generation_results={"openai": self.generated("openai")}) as route:
            media_id, metadata = self.upload()
        self.assertEqual(media_id, 701)
        self.assertEqual(metadata["provider"], "openai")
        self.assertEqual(route.results, [])
        route.rescue.assert_not_called()
        self.assertEqual([call.args[0] for call in route.generate.call_args_list], ["openai"])


if __name__ == "__main__":
    unittest.main()
