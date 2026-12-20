'''Replay the reported DEV rescue decisions with offline provider and WordPress fixtures.'''

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
import sys
from typing import Any
import unittest
from unittest.mock import Mock, patch

from GetNewsAPI.tests.environment_isolation import install_test_environment

install_test_environment()
PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from image_search import emergency, selection
from image_search.downloader import ImageDownloader
from image_search.models import DownloadedImage, ImageCandidate
from image_search.provider import ImageSearchProvider
from image_search.providers.pexels import PexelsProvider
from image_search.providers.pixabay import PixabayProvider
from image_search.subject_policy import article_correlation_id
from publishing import PublicationArticle, PublicationContext, PublicationImage
from publishing.wordpress import publisher
from GetNewsAPI.tests.test_stock_image_vision import fixture_jpeg
from GetNewsAPI.tests.test_stock_subject_selection import FixtureResponses, pexels_photo, pixabay_hit


BOAT_ASSET = 'pixabay:2784250'
CHART_ASSET = 'pexels:8369588'
NEXT_ASSET = 'pexels:2784251'
MEDIA_ID = 701
BOAT_QUERIES = ['bitcoin november performance', 'bitcoin nears worst november since', 'bitcoin cryptocurrency']
WP_FIXTURE = {
    'category': 'Markets', 'hashtags': 'bitcoin,markets', 'seo_meta': 'Bitcoin markets in November.',
}
BOAT_ARTICLE = {
    **WP_FIXTURE, 'id': 6852, 'title': 'Bitcoin Nears Worst November Since June 2022',
    'seo_focus': 'Bitcoin November performance',
    'full_text': '<p>Bitcoin fell in November as investors pulled money out of spot Bitcoin ETFs.</p>',
    'news_url': 'https://dev.coincourier.io/bitcoin-november-drop-etf-outflows/',
}
CHART_ARTICLE = {
    **WP_FIXTURE, 'id': 6843, 'title': 'Bitcoin ETF Outflows Top $5.78 Billion in November 2026',
    'seo_focus': 'Bitcoin ETF outflows November',
    'full_text': '<p>Spot Bitcoin ETFs recorded outflows above $5.78 billion in November 2026.</p>',
    'news_url': 'https://dev.coincourier.io/bitcoin-etf-outflows-november-2026-5/',
}
# DEV supplied the two production scores. The remaining data is a deterministic offline replay.
SCORES = {BOAT_ASSET: 0.3967, CHART_ASSET: 0.6105, NEXT_ASSET: 0.3500}


def racing_boat_hit() -> dict[str, Any]:
    '''Keep the reported Pixabay ID and subject in a reconstructed search hit.'''
    return {
        **pixabay_hit(2784250, 'racing boat'),
        'pageURL': 'https://pixabay.com/photos/racing-boat-2784250/',
    }


@dataclass(frozen=True)
class PublishedFixture:
    '''The transport attempts and real publisher outputs from one offline run.'''

    metadata: dict[str, Any]
    media_details: dict[str, Any]
    post_payload: dict[str, Any]
    queries: dict[str, list[str]]
    downloads: list[tuple[str, str]]
    generation: Mock
    logs: list[str]


class RescueWatercraftSubjectTests(unittest.TestCase):
    def publish_fixture(
        self, article: dict[str, Any], *,
        hits: tuple[dict[str, Any], ...] = (), next_hits: tuple[dict[str, Any], ...] = (),
        photos: tuple[dict[str, Any], ...] = (), mode: str = 'enforce',
        generated: bool = False, providers: tuple[ImageSearchProvider, ...] | None = None,
        observed_scores: dict[str, float] | None = None,
    ) -> PublishedFixture:
        '''Run real adapters, rescue, crop, and article publication with mocked I/O.'''
        pixabay_client = FixtureResponses('hits', hits, next_items=next_hits)
        pexels_client = FixtureResponses('photos', photos)
        if providers is None:
            providers = (
                PexelsProvider(client=pexels_client, api_key='fixture', enabled=True, threshold=0.72),
                PixabayProvider(client=pixabay_client, api_key='fixture', enabled=True, threshold=0.78),
            )
        scores = SCORES if observed_scores is None else observed_scores
        downloads: list[tuple[str, str]] = []
        stock_score = selection.score_candidate

        def score(candidate: ImageCandidate, current: dict[str, Any]) -> ImageCandidate:
            candidate = stock_score(candidate, current)
            candidate.final_score = scores[candidate.asset_key]
            return candidate

        def download(_downloader: ImageDownloader, candidate: ImageCandidate) -> DownloadedImage:
            downloads.append((candidate.asset_key, candidate.usable_url))
            # Generated pixels exercise the crop. Neither original image is downloaded.
            content = fixture_jpeg('red' if candidate.asset_key == BOAT_ASSET else 'green')
            digest = sha256(content).hexdigest()
            return DownloadedImage(content, 'image/jpeg', 1800, 800, digest, digest[:16])

        responses: dict[str, dict[str, Any]] = {}

        def wordpress_post(url: str, **kwargs: Any) -> Mock:
            endpoint = url.rpartition('/wp-json/wp/v2/')[2]
            self.assertIn(endpoint, {'media', f'media/{MEDIA_ID}', 'posts'})
            self.assertNotIn(endpoint, responses)
            responses[endpoint] = kwargs.get('json', {})
            response = Mock(status_code=201)
            response.json.return_value = {'id': article['id'] if endpoint == 'posts' else MEDIA_ID}
            return response

        adapter = publisher.WordPressPublisher()
        with ExitStack() as stack:
            stack.enter_context(patch.object(publisher.PublicationRepository, 'recent_published_stock', return_value=[]))
            for name, value in {
                'IMAGE_STOCK_LIBRARY_REUSE_ENABLED': True,
                'IMAGE_SEARCH_ENGINE': 'v2', 'IMAGE_SOURCE_MODE': 'stock',
                'IMAGE_SOURCE_PRIORITY': 'stock_first', 'USE_SOURCE_IMAGES': False,
                'PRIMARY_IMAGE_PROVIDER': 'grok', 'IMAGE_FALLBACK_PROVIDER': 'openai',
                'OPENAI_IMAGE_FALLBACK': False, 'IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED': True,
                'IMAGE_GENERATION_ON_PROVIDER_ERROR': False, 'IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED': True,
                'IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT': 10, 'IMAGE_REQUIRE_FEATURED_IMAGE': True,
                'STOCK_IMAGE_VISION_MODE': 'enforce', 'GOOGLE_CLOUD_VISION_API_KEY': 'fixture',
                'PUBLISH_DAILY_HARD_CAP_ENABLED': False,
            }.items():
                stack.enter_context(patch.object(publisher, name, value))
            stack.enter_context(patch.object(selection, 'STOCK_IMAGE_SUBJECT_MODE', mode))
            stack.enter_context(patch.object(emergency, 'STOCK_IMAGE_SUBJECT_MODE', mode))
            stack.enter_context(patch.object(selection, 'load_image_usage', return_value=[]))
            stack.enter_context(patch.object(selection, 'load_recent_wp_image_usage', return_value=[]))
            stack.enter_context(patch.object(selection, 'build_provider_registry', return_value=providers))
            stack.enter_context(patch.object(selection, 'score_candidate', side_effect=score))
            stack.enter_context(patch.object(ImageDownloader, 'download', autospec=True, side_effect=download))
            stack.enter_context(patch.object(publisher, 'ensure_category', return_value=1))
            stack.enter_context(patch.object(publisher, 'ensure_term', return_value=2))
            stack.enter_context(patch.object(adapter, '_write_yoast'))
            usage = stack.enter_context(patch.object(publisher, 'record_image_usage'))
            vision = stack.enter_context(patch.object(publisher, 'VisionCheck'))
            generation = stack.enter_context(patch.object(
                publisher, '_generated_image_content',
                return_value=(fixture_jpeg('blue'), 'fixture.jpg', {'provider': 'grok'}) if generated else None,
            ))
            stack.enter_context(patch(
                'requests.sessions.Session.request', side_effect=AssertionError('unexpected network request'),
            ))
            stack.enter_context(patch.object(publisher.session, 'post', side_effect=wordpress_post))
            stack.enter_context(patch('builtins.print'))
            logs = stack.enter_context(self.assertLogs(level='INFO'))
            media_id, metadata = publisher.upload_image(
                None, article['title'], article['hashtags'], article=article,
            )
            self.assertEqual(media_id, MEDIA_ID)
            result = adapter.publish(
                PublicationArticle.from_mapping(article), PublicationImage(media_id, metadata),
                PublicationContext(datetime(2026, 12, 1, tzinfo=UTC), creation_is_fresh=True),
            )

        vision.assert_not_called()
        self.assertTrue(result.success)
        self.assertEqual(responses['posts']['featured_media'], MEDIA_ID)
        usage.assert_called_once_with(metadata, article['id'], article['title'])
        queries = {
            'pixabay': [query for _, query in pixabay_client.calls],
            'pexels': [query for _, query in pexels_client.calls],
        }
        return PublishedFixture(
            metadata, responses[f'media/{MEDIA_ID}'], responses['posts'],
            queries, downloads, generation, logs.output,
        )


    def assert_boat_diagnostic(
        self, result: PublishedFixture, *, mode: str, decision: str,
        article: dict[str, Any] = BOAT_ARTICLE,
    ) -> None:
        '''Assert the observed boat and existing route are named in the decision.'''
        identity = f'[IMG-SUBJECT] article={article_correlation_id(article)} provider=pixabay asset_id=2784250'
        route = f'route=rescue mode={mode} decision={decision}'
        self.assertTrue(any(
            identity in line and route in line and 'image_subject=racing_watercraft reason=unrelated_subject' in line
            for line in result.logs
        ), result.logs)

    def test_6852_off_and_shadow_keep_the_same_rescue_and_attachment(self) -> None:
        hit = racing_boat_hit()
        off = self.publish_fixture(BOAT_ARTICLE, hits=(hit,), mode='off')
        shadow = self.publish_fixture(BOAT_ARTICLE, hits=(hit,), mode='shadow')
        for mode, result in (('off', off), ('shadow', shadow)):
            with self.subTest(mode=mode):
                self.assertEqual(result.metadata['asset_key'], BOAT_ASSET)
                self.assertTrue(result.metadata['emergency_stock_rescue'])
                self.assertFalse(result.metadata['strict_stock_selected'])
                self.assertEqual(result.metadata['original_score'], 0.3967)
                self.assertEqual(result.metadata['original_threshold'], 0.78)
                self.assertEqual(result.metadata['original_rejection'], 'score_below_threshold')
                self.assertEqual(result.metadata['query'], BOAT_QUERIES[0])
                self.assertEqual(result.queries, {'pixabay': BOAT_QUERIES, 'pexels': BOAT_QUERIES})
                self.assertEqual(result.downloads, [(BOAT_ASSET, hit['largeImageURL'])])
                self.assertEqual(result.media_details['alt_text'], 'racing boat')
                result.generation.assert_not_called()
        self.assertEqual(off.post_payload, shadow.post_payload)
        self.assertEqual(off.media_details, shadow.media_details)
        self.assertFalse(any('[IMG-SUBJECT]' in line for line in off.logs))
        self.assert_boat_diagnostic(shadow, mode='shadow', decision='would_reject')

    def test_6852_enforce_rejects_both_boat_urls_before_download_and_rescues_next_candidate(self) -> None:
        hit = racing_boat_hit()
        alternate = {
            **hit, 'tags': '',
            'largeImageURL': hit['largeImageURL'].replace('.jpg', '-alternate.jpg'),
        }
        next_photo = pexels_photo(2784251, 'Bitcoin coins beside a trading chart')
        result = self.publish_fixture(BOAT_ARTICLE, hits=(hit,), next_hits=(alternate,), photos=(next_photo,))
        self.assertEqual(result.queries, {'pixabay': BOAT_QUERIES, 'pexels': BOAT_QUERIES})
        self.assertEqual(result.metadata['asset_key'], NEXT_ASSET)
        self.assertTrue(result.metadata['emergency_stock_rescue'])
        self.assertEqual(result.downloads, [(NEXT_ASSET, next_photo['src']['large2x'])])
        self.assertEqual(result.media_details['alt_text'], 'Bitcoin coins beside a trading chart')
        self.assert_boat_diagnostic(result, mode='enforce', decision='reject')
        result.generation.assert_not_called()

    def test_6852_with_no_eligible_stock_uses_the_existing_generated_fallback(self) -> None:
        result = self.publish_fixture(BOAT_ARTICLE, hits=(racing_boat_hit(),), generated=True)
        self.assertEqual(result.queries, {'pixabay': BOAT_QUERIES, 'pexels': BOAT_QUERIES})
        self.assertEqual(result.downloads, [])
        self.assertFalse(result.metadata['emergency_selected'])
        self.assertTrue(result.metadata['final_generation_rescue_allowed'])
        self.assertEqual(result.metadata['provider'], 'grok')
        result.generation.assert_called_once_with(
            'grok', BOAT_ARTICLE['title'], BOAT_ARTICLE['hashtags'], fallback_used=False,
        )
        self.assert_boat_diagnostic(result, mode='enforce', decision='reject')

    def test_watercraft_rescue_distinguishes_market_moves_sponsorship_and_oil_etfs(self) -> None:
        cases = (
            (
                9201, 'Bitcoin fell 23% in November.', 'Bitcoin fell 23% in November.',
                'Bitcoin November performance', 'bitcoin,markets', True,
            ),
            (
                9202, 'Bitcoin trading platform sponsors offshore motorboat championship.',
                'A Bitcoin trading platform is sponsoring an offshore motorboat championship.',
                'offshore motorboat championship', 'bitcoin,motorboat', False,
            ),
            (
                9203, 'Oil ETF posts quarterly inflows.',
                'Investors put money into an oil ETF during the quarter.',
                'oil ETF quarterly inflows', 'oil,markets', False,
            ),
        )
        hit = racing_boat_hit()
        for article_id, title, lead, focus, tags, market_mismatch in cases:
            article = {
                **WP_FIXTURE, 'id': article_id, 'title': title, 'full_text': f'<p>{lead}</p>',
                'seo_focus': focus, 'hashtags': tags, 'seo_meta': lead,
                'news_url': f'https://news.example.org/article-{article_id}',
            }
            off = self.publish_fixture(article, hits=(hit,), mode='off', generated=True)
            for mode in ('off', 'shadow', 'enforce'):
                with self.subTest(title=title, mode=mode):
                    result = off if mode == 'off' else self.publish_fixture(
                        article, hits=(hit,), mode=mode, generated=True,
                    )
                    self.assertEqual(result.queries, off.queries)
                    if market_mismatch and mode == 'enforce':
                        self.assertEqual(result.downloads, [])
                        self.assertFalse(result.metadata['emergency_selected'])
                        self.assertEqual(result.metadata['provider'], 'grok')
                        result.generation.assert_called_once_with('grok', title, tags, fallback_used=False)
                    else:
                        self.assertEqual(result.metadata['asset_key'], BOAT_ASSET)
                        self.assertTrue(result.metadata['emergency_stock_rescue'])
                        self.assertEqual(result.downloads, [(BOAT_ASSET, hit['largeImageURL'])])
                        self.assertEqual(result.media_details['alt_text'], 'racing boat')
                        self.assertEqual(result.post_payload, off.post_payload)
                        self.assertEqual(result.media_details, off.media_details)
                        result.generation.assert_not_called()
                    if market_mismatch and mode != 'off':
                        decision = 'reject' if mode == 'enforce' else 'would_reject'
                        self.assert_boat_diagnostic(result, mode=mode, decision=decision, article=article)
                    else:
                        self.assertFalse(any('image_subject=racing_watercraft' in line for line in result.logs))

    def test_6843_keeps_the_eligible_chart_photo_and_featured_media(self) -> None:
        photo = pexels_photo(8369588, 'Bitcoin coins around a trading chart')
        result = self.publish_fixture(CHART_ARTICLE, photos=(photo,))
        self.assertTrue(result.metadata['emergency_stock_rescue'])
        self.assertFalse(result.metadata['strict_stock_selected'])
        self.assertEqual(result.metadata['asset_key'], CHART_ASSET)
        self.assertEqual(result.metadata['original_score'], 0.6105)
        self.assertEqual(result.metadata['original_threshold'], 0.72)
        self.assertEqual(result.downloads, [(CHART_ASSET, photo['src']['large2x'])])
        self.assertEqual(result.media_details['alt_text'], 'Bitcoin coins around a trading chart')
        self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
        self.assertFalse(any('[IMG-SUBJECT]' in line for line in result.logs))
        result.generation.assert_not_called()
