'''Replay the four confirmed production stock mismatches with reconstructed Pixabay hits.'''
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any
import unittest
from unittest.mock import Mock, patch

from GetNewsAPI.tests import test_rescue_watercraft_subject as publishing_fixtures
from GetNewsAPI.tests import test_featured_image_rescue as rescue_fixtures
from GetNewsAPI.tests.test_stock_image_vision import fixture_jpeg
from GetNewsAPI.tests.test_stock_subject_selection import FixtureResponses, pexels_photo, pixabay_hit
from image_search import emergency, selection
from image_search.models import DownloadedImage, ImageCandidate, ImageSearchResult
from image_search.providers.pexels import PexelsProvider
from image_search.providers.pixabay import PixabayProvider
from image_search.queries import build_image_queries
from image_search.subject_policy import article_correlation_id
from publishing import PublicationArticle, PublicationContext, PublicationImage
from publishing.wordpress import publisher


@dataclass(frozen=True)
class Incident:
    post_id: int
    title: str
    permalink: str
    lead: str
    focus: str
    asset_id: int
    slug: str
    author: str
    tags: str

    @property
    def asset(self) -> str:
        return f'pixabay:{self.asset_id}'

    def article(self) -> dict[str, Any]:
        return {
            **publishing_fixtures.WP_FIXTURE, 'id': self.post_id, 'title': self.title,
            'seo_focus': self.focus, 'seo_meta': self.title, 'news_url': self.permalink,
            'full_text': f'<p>{self.lead}</p>',
        }

    def hit(self) -> dict[str, Any]:
        return {
            **pixabay_hit(self.asset_id, self.tags),
            'pageURL': f'https://pixabay.com/photos/{self.slug}-{self.asset_id}/',
            'user': self.author,
        }


INCIDENTS = (
    Incident(
        10572, 'Bitcoin Consortium Pledges Post-Quantum Signature Support',
        'https://coincourier.io/bitcoin-consortium-post-quantum-signatures-pledge/',
        (
            'The Bitcoin Security Consortium announced on December 7, 2026, that its nine members would fund, '
            'review and test post-quantum-signature proposals from developers. The group also stated it would '
            'prepare its own systems and support any upgrades that achieve Bitcoin consensus. The pledge does '
            'not activate a protocol change on its own. Members listed in the announcement include BlackRock, '
            'Fidelity Digital Assets, Coinbase, Strategy, ARK Invest, Anchorage Digital, Block, Blockstream '
            'and Galaxy Digital. Their role centers on assisting external developer work rather than initiating '
            'rule changes directly.'
        ),
        'Bitcoin Consortium post quantum signatures', 7929733, 'bird-curlew-nature-wildlife', 'adege',
        'bird, curlew, nature, wildlife',
    ),
    Incident(
        10596, 'Strategy Inc. Files 8-K Detailing 500 BTC Purchase',
        'https://coincourier.io/strategy-inc-bitcoin-purchase-sec-filing/',
        (
            'Strategy Inc., formerly known as MicroStrategy, submitted a Form 8-K to the U.S. Securities and '
            'Exchange Commission on December 7, 2026. The filing disclosed the acquisition of 500 Bitcoin '
            'between November 30 and December 6, 2026, for a total of $24.1 million at an average price of '
            '$48,270 per coin.'
        ),
        'Strategy 500 BTC purchase', 1841132, 'apples-farmers-market-buy-buying', 'Pexels',
        "apples, farmer's market, buy, buying",
    ),
    Incident(
        10588, 'Bitcoin Drops Below $50,000 Amid Post-Quantum Crypto Discussions',
        'https://coincourier.io/bitcoin-post-quantum-cryptography-drop/',
        (
            'Bitcoin traded below $50,000 on December 4, 2026, according to multiple market reports. '
            'One account recorded an intraday decline of 8.1 percent to $48,260 on that date. Another report '
            'noted a low near $47,603 on December 3. These price observations occurred against the backdrop '
            'of federal statements on post-quantum cryptography.'
        ),
        'Bitcoin below $50,000', 3698073, 'drop-splash-water-liquid-wallpaper', 'qimono',
        'drop, splash, water, liquid, wallpaper',
    ),
    Incident(
        10576, 'CoinShares: Bitcoin Quantum Selloff Appears Disproportionate',
        'https://coincourier.io/coinshares-bitcoin-quantum-selloff-overdone/',
        (
            'CoinShares assessed on December 3, 2026, that recent Bitcoin price pressure tied to quantum '
            'computing concerns did not align with available technical evidence. The firm noted the absence '
            'of any demonstrated attack on Bitcoin, any sudden cryptographic breakdown, or any publicly '
            'known quantum computer able to break Bitcoin signatures.'
        ),
        'CoinShares Bitcoin quantum selloff', 5319178, 'wormhole-black-hole-galaxy-space', 'AlexAntropov86',
        'wormhole, black hole, galaxy, space',
    ),
)


# This is a fixture score for all four cases. The rescue logs from publication are unavailable.
BELOW_THRESHOLD_SCORE = 0.25
MEDIA_ID = 701
GOOD_ASSET = 'pexels:14105000'


def identity_review_article(post_id: int, title: str, lead: str) -> dict[str, Any]:
    '''Keep the review's visible article subjects in reproducible, unsyndicated fixtures.'''
    return {
        **publishing_fixtures.WP_FIXTURE, 'id': post_id, 'title': title,
        'seo_focus': title, 'seo_meta': lead, 'full_text': f'<p>{lead}</p>',
        'news_url': f'https://news.example.org/rescue-identity-{post_id}',
    }


class CropDownloads:
    '''Give the actual hero crop generated JPEGs and record delivery attempts.'''

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.images = {
            'pixabay': fixture_jpeg('green'),
            'pexels': fixture_jpeg('blue'),
        }

    def download(self, candidate: ImageCandidate) -> DownloadedImage:
        self.calls.append((candidate.asset_key, candidate.usable_url))
        jpeg = self.images[candidate.provider]
        digest = sha256(jpeg).hexdigest()
        candidate.content_sha256, candidate.perceptual_hash = digest, digest[:16]
        return DownloadedImage(jpeg, 'image/jpeg', 1800, 800, digest, digest[:16])


@dataclass(frozen=True)
class PublicationReplay:
    '''Selection evidence and outgoing WordPress requests from one replay.'''

    metadata: dict[str, Any]
    media_details: dict[str, Any]
    post_payload: dict[str, Any]
    queries: dict[str, list[str]]
    downloads: list[tuple[str, str]]
    generation: Mock
    strict: ImageSearchResult
    logs: list[str]


class EmergencyRescueRelevancePublicationTests(unittest.TestCase):
    def publish_fixture(
        self, article: dict[str, Any], *,
        hits: tuple[dict[str, Any], ...] = (), alternate: dict[str, Any] | None = None,
        photos: tuple[dict[str, Any], ...] = (), scores: dict[str, float],
        require_relevance: bool | None = True, require_featured: bool = True,
        failed_provider: bool = False, allow_generation_on_provider_error: bool = False,
        generated: bool = False, local_usage: list[dict[str, Any]] | None = None,
        attachment_id: int = MEDIA_ID,
    ) -> PublicationReplay:
        '''Run the existing V2 publisher fixture with real provider-shaped candidates and WordPress JSON.'''
        pixabay_client = FixtureResponses('hits', hits, next_items=(alternate,) if alternate is not None else ())
        pexels_client = FixtureResponses('photos', photos)
        providers = [
            PexelsProvider(client=pexels_client, api_key='fixture', enabled=True, threshold=0.72),
            PixabayProvider(client=pixabay_client, api_key='fixture', enabled=True, threshold=0.78),
        ]
        if failed_provider:
            providers.append(rescue_fixtures.FixtureProvider('openverse', failure=True))
        downloads = CropDownloads()
        actual_score = selection.score_candidate
        actual_upload = publisher.upload_media
        actual_details = publisher.set_media_details
        actual_crop = publisher._cover_bytes_to_1536x1024
        responses: dict[str, dict[str, Any]] = {}

        def score(candidate: ImageCandidate, current: dict[str, Any]) -> ImageCandidate:
            candidate = actual_score(candidate, current)
            candidate.final_score = scores.get(candidate.usable_url, scores[candidate.asset_key])
            return candidate

        def wordpress_post(url: str, **kwargs: Any) -> Mock:
            endpoint = url.rpartition('/wp-json/wp/v2/')[2]
            self.assertIn(endpoint, {'media', f'media/{attachment_id}', 'posts'})
            self.assertNotIn(endpoint, responses)
            responses[endpoint] = kwargs.get('json', {})
            reply = Mock(status_code=201)
            reply.json.return_value = {'id': article['id'] if endpoint == 'posts' else attachment_id}
            return reply

        generation_results = {'grok': (fixture_jpeg('red'), 'fixture.jpg', {'provider': 'grok'})} if generated else {}
        adapter = publisher.WordPressPublisher()
        route_fixture = rescue_fixtures.FeaturedStockRescueTests()
        with ExitStack() as stack:
            route = stack.enter_context(route_fixture.route(
                providers, downloader=downloads, local_usage=local_usage,
                require=require_featured, generation_results=generation_results,
                fallback_enabled=False,
            ))
            if require_relevance is not None:
                for module in (selection, emergency):
                    stack.enter_context(patch.object(
                        module, 'IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE', require_relevance,
                    ))
            for name, value in {
                'IMAGE_GENERATION_ON_PROVIDER_ERROR': allow_generation_on_provider_error,
                'STOCK_IMAGE_VISION_MODE': 'off', 'PUBLISH_DAILY_HARD_CAP_ENABLED': False,
                'upload_media': actual_upload, 'set_media_details': actual_details,
                '_cover_bytes_to_1536x1024': actual_crop,
            }.items():
                stack.enter_context(patch.object(publisher, name, value))
            stack.enter_context(patch.object(selection, 'STOCK_IMAGE_SUBJECT_MODE', 'shadow'))
            stack.enter_context(patch.object(emergency, 'STOCK_IMAGE_SUBJECT_MODE', 'shadow'))
            stack.enter_context(patch.object(selection, 'score_candidate', side_effect=score))
            stack.enter_context(patch.object(publisher, 'ensure_category', return_value=1))
            stack.enter_context(patch.object(publisher, 'ensure_term', return_value=2))
            stack.enter_context(patch.object(adapter, '_write_yoast'))
            usage = stack.enter_context(patch.object(publisher, 'record_image_usage'))
            vision = stack.enter_context(patch.object(publisher, 'VisionCheck'))
            stack.enter_context(patch(
                'requests.sessions.Session.request', side_effect=AssertionError('unexpected network request'),
            ))
            stack.enter_context(patch.object(publisher.session, 'post', side_effect=wordpress_post))
            stack.enter_context(patch('builtins.print'))
            trace = stack.enter_context(self.assertLogs(level='INFO'))
            media_id, metadata = publisher.upload_image(
                None, article['title'], article['hashtags'], article=article,
            )
            image = PublicationImage(media_id, metadata) if media_id is not None else None
            result = adapter.publish(
                PublicationArticle.from_mapping(article), image,
                PublicationContext(datetime(2026, 12, 1, tzinfo=UTC), creation_is_fresh=True),
            )

        self.assertTrue(result.success)
        self.assertEqual(responses['posts'].get('featured_media'), media_id)
        vision.assert_not_called()
        if media_id is not None:
            self.assertEqual(media_id, attachment_id)
            usage.assert_called_once_with(metadata, article['id'], article['title'])
        else:
            self.assertEqual(set(responses), {'posts'})
            usage.assert_not_called()
        queries = {
            'pixabay': [query for _, query in pixabay_client.calls],
            'pexels': [query for _, query in pexels_client.calls],
        }
        return PublicationReplay(
            metadata, responses.get(f'media/{attachment_id}', {}), responses['posts'], queries,
            downloads.calls, route.generate, route.results[0], trace.output,
        )


    def assert_relevance_skip(
        self, result: PublicationReplay, article: dict[str, Any], asset_id: int, reason: str, *, provider: str = 'pixabay',
    ) -> None:
        article_id = article_correlation_id(article)
        self.assertTrue(any(
            f'[IMG-RESCUE] excluded article={article_id} provider={provider} asset_id={asset_id} reason={reason}' in line
            for line in result.logs
        ), result.logs)

    def test_rollback_keeps_the_four_original_stock_rescue_and_wordpress_results(self) -> None:
        for incident, alt in zip(INCIDENTS, ('bird', "farmer's market", 'drop', 'black hole'), strict=True):
            with self.subTest(post=incident.post_id):
                hit = incident.hit()
                result = self.publish_fixture(
                    incident.article(), hits=(hit,), scores={incident.asset: BELOW_THRESHOLD_SCORE},
                    require_relevance=False,
                )
                self.assertEqual(result.metadata['asset_key'], incident.asset)
                self.assertFalse(result.metadata['strict_stock_selected'])
                self.assertTrue(result.metadata['emergency_selected'])
                self.assertEqual(result.metadata['original_score'], BELOW_THRESHOLD_SCORE)
                self.assertEqual(result.metadata['original_threshold'], 0.78)
                self.assertEqual(len(result.queries['pixabay']), 3)
                self.assertEqual(result.queries['pixabay'], result.queries['pexels'])
                self.assertEqual(result.downloads, [(incident.asset, hit['largeImageURL'])])
                credit = f'Image by {incident.author} on Pixabay: {hit["pageURL"]}'
                self.assertEqual(result.media_details, {'alt_text': alt, 'caption': credit, 'description': credit})
                self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                self.assertFalse(any('reason=relevance_' in line for line in result.logs))
                result.generation.assert_not_called()

    def test_four_mismatches_and_their_alternates_skip_before_next_stock_or_generation(self) -> None:
        good = pexels_photo(14105000, 'Bitcoin coin beside a trading chart')
        for incident in INCIDENTS:
            article = incident.article()
            hit = incident.hit()
            alternate = {
                **hit, 'tags': 'Bitcoin coin, cryptocurrency',
                'largeImageURL': hit['largeImageURL'].replace('.jpg', '-alternate.jpg'),
            }
            for relevant_stock in (True, False):
                with self.subTest(post=incident.post_id, relevant_stock=relevant_stock):
                    result = self.publish_fixture(
                        article, hits=(hit,), alternate=alternate, photos=(good,) if relevant_stock else (),
                        scores={
                            incident.asset: BELOW_THRESHOLD_SCORE, alternate['largeImageURL']: 0.24,
                            GOOD_ASSET: 0.20,
                        },
                        generated=True,
                    )
                    self.assert_relevance_skip(result, article, incident.asset_id, 'relevance_no_subject_match')
                    initial_queries = build_image_queries(article)
                    fallback = 'blockchain network diagram' if incident.post_id == 10572 else 'cryptocurrency coins'
                    self.assertEqual(result.queries['pixabay'], initial_queries if relevant_stock else [
                        *initial_queries, fallback,
                    ])
                    self.assertEqual(result.queries['pixabay'], result.queries['pexels'])
                    self.assertFalse(result.metadata['strict_stock_selected'])
                    self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                    self.assertTrue(result.metadata['emergency_completed'])
                    if relevant_stock:
                        self.assertEqual(result.metadata['asset_key'], GOOD_ASSET)
                        self.assertEqual(result.downloads, [(GOOD_ASSET, good['src']['large2x'])])
                        self.assertEqual(result.media_details['alt_text'], good['alt'])
                        self.assertEqual(result.metadata['emergency_attempts'], 1)
                        self.assertEqual(result.metadata['emergency_download_attempts'], 1)
                        result.generation.assert_not_called()
                    else:
                        self.assertEqual(result.metadata['provider'], 'grok')
                        self.assertEqual(result.media_details['alt_text'], incident.focus)
                        self.assertEqual(result.downloads, [])
                        self.assertEqual(result.metadata['emergency_attempts'], 0)
                        result.generation.assert_called_once_with(
                            'grok', article['title'], article['hashtags'], fallback_used=False,
                        )

    def test_sparse_stock_metadata_ignores_a_crypto_query_credit_and_url(self) -> None:
        incident = INCIDENTS[1]
        article = incident.article()
        sparse = {
            **pixabay_hit(14105001, ''),
            'pageURL': 'https://pixabay.com/photos/bitcoin-btc-trading-14105001/',
            'user': 'Bitcoin Trading Chart',
            'largeImageURL': 'https://cdn.pixabay.com/photo/2026/01/01/00/00/bitcoin-coins-14105001.jpg?topic=bitcoin',
        }
        coin = pexels_photo(14105000, 'Bitcoin coin')
        result = self.publish_fixture(
            article, hits=(sparse,), photos=(coin,), scores={'pixabay:14105001': 0.74, GOOD_ASSET: 0.25},
        )
        self.assertTrue(any('bitcoin' in query or 'btc' in query for query in result.queries['pixabay']))
        self.assert_relevance_skip(result, article, 14105001, 'relevance_no_description')
        self.assertEqual(result.downloads, [(GOOD_ASSET, coin['src']['large2x'])])
        self.assertEqual(result.metadata['asset_key'], GOOD_ASSET)
        self.assertEqual(result.metadata['emergency_attempts'], 1)
        result.generation.assert_not_called()

    def test_irrelevant_recent_image_is_never_downloaded_with_relevance_enabled(self) -> None:
        '''Even a high provider score cannot consume a download on the known bird photo.'''
        incident = INCIDENTS[0]
        article = incident.article()
        hit = incident.hit()
        saved_hash = sha256(CropDownloads().images['pixabay']).hexdigest()
        off, enabled = (
            self.publish_fixture(
                article, hits=(hit,), scores={incident.asset: 0.90},
                local_usage=[{'content_sha256': saved_hash}], require_relevance=relevance, generated=True,
            )
            for relevance in (False, True)
        )
        self.assertEqual(off.downloads, [(incident.asset, hit['largeImageURL'])])
        self.assertEqual(enabled.downloads, [])
        for result in (off, enabled):
            self.assertEqual(result.metadata['emergency_download_attempts'], 0)
            self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)

        self.assertEqual(off.metadata['asset_key'], incident.asset)
        self.assertEqual(off.metadata['emergency_attempts'], 1)
        self.assertEqual(off.media_details['alt_text'], 'bird')
        off.generation.assert_not_called()

        self.assert_relevance_skip(enabled, article, incident.asset_id, 'relevance_no_subject_match')
        self.assertEqual(enabled.metadata['provider'], 'grok')
        self.assertEqual(enabled.metadata['emergency_attempts'], 0)
        self.assertEqual(enabled.media_details['alt_text'], incident.focus)
        enabled.generation.assert_called_once()

    def test_exhaustion_respects_provider_error_and_required_image_fallback(self) -> None:
        incident = INCIDENTS[0]
        article = incident.article()
        for require_featured, allow_provider_error, generated, providers_called in (
            (False, False, True, []),
            (False, True, True, ['grok']),
            (True, False, False, ['grok', 'openai']),
        ):
            with self.subTest(require_featured=require_featured, allow_provider_error=allow_provider_error):
                result = self.publish_fixture(
                    article, hits=(incident.hit(),), scores={incident.asset: BELOW_THRESHOLD_SCORE},
                    require_featured=require_featured, failed_provider=True, generated=generated,
                    allow_generation_on_provider_error=allow_provider_error,
                )
                self.assert_relevance_skip(result, article, incident.asset_id, 'relevance_no_subject_match')
                self.assertIn('openverse', result.strict.provider_failures)
                self.assertFalse(result.strict.all_available_providers_exhausted)
                self.assertEqual(result.downloads, [])
                self.assertEqual([call.args[0] for call in result.generation.call_args_list], providers_called)
                self.assertTrue(result.metadata['emergency_completed'])
                self.assertEqual(result.metadata['final_generation_rescue_allowed'], require_featured)
                if allow_provider_error:
                    self.assertEqual(result.metadata['provider'], 'grok')
                    self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                    self.assertFalse(result.metadata['final_image_failure'])
                else:
                    self.assertEqual(result.media_details, {})
                    self.assertNotIn('featured_media', result.post_payload)
                    self.assertTrue(result.metadata['final_image_failure'])

    def test_high_scoring_bird_loses_to_a_relevant_stock_photo_before_generation(self) -> None:
        '''Use the same WordPress publication path and credit the selected photo.'''
        incident = INCIDENTS[0]
        hit = incident.hit()
        coin = pixabay_hit(14105012, 'Bitcoin coin, cryptocurrency')
        for enabled, expected in ((False, hit), (True, coin)):
            with self.subTest(enabled=enabled):
                result = self.publish_fixture(
                    incident.article(), hits=(hit, coin), scores={incident.asset: 0.99, 'pixabay:14105012': 0.80},
                    require_relevance=enabled,
                )
                expected_asset = f'pixabay:{expected["id"]}'
                self.assertTrue(result.metadata['strict_stock_selected'])
                self.assertFalse(result.metadata['emergency_stock_rescue_attempted'])
                self.assertEqual(result.metadata['asset_key'], expected_asset)
                self.assertEqual(result.downloads, [(expected_asset, expected['largeImageURL'])])
                self.assertEqual(result.media_details['alt_text'], 'Bitcoin coin' if enabled else 'bird')
                credit = f'Image by {expected["user"]} on Pixabay: {expected["pageURL"]}'
                self.assertEqual(result.media_details['caption'], credit)
                self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                result.generation.assert_not_called()

    def test_direct_asset_beats_higher_scoring_cross_provider_thematic_image_at_each_stage(self) -> None:
        '''Prefer the named asset within strict selection and within the same rescue reuse tier.'''
        article = identity_review_article(11401, 'XRP exchange updates its reserves', 'The company disclosed its XRP reserves.')
        illustration = pexels_photo(11402, 'A hand holding a cryptocurrency coin')
        xrp = pixabay_hit(11403, 'XRP coin, cryptocurrency')
        for strict, illustration_score, xrp_score in ((True, 0.99, 0.80), (False, 0.68, 0.48)):
            with self.subTest(strict=strict):
                result = self.publish_fixture(
                    article, photos=(illustration,), hits=(xrp,), scores={'pexels:11402': illustration_score, 'pixabay:11403': xrp_score},
                )
                self.assertEqual(result.metadata['strict_stock_selected'], strict)
                self.assertEqual(result.metadata['emergency_selected'], not strict)
                self.assertEqual(result.metadata['asset_key'], 'pixabay:11403')
                self.assertEqual(result.metadata['stock_relevance'], 'direct')
                self.assertEqual(result.downloads, [('pixabay:11403', xrp['largeImageURL'])])
                self.assertEqual(result.media_details['alt_text'], 'XRP coin')
                self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                result.generation.assert_not_called()

    def test_neutral_illustration_for_xrp_beats_wrong_data_and_generic_high_scoring_photos(self) -> None:
        '''Never spend a download or generation on the absence of an exact coin illustration.'''
        article = identity_review_article(11410, 'XRP drops in a market selloff', 'XRP fell below its weekly low.')
        wrong = pexels_photo(11411, 'Bitcoin trading screen with a BTC/USDT price chart')
        incidental = pexels_photo(11412, 'Pigeon perched on a fence. Tags: blockchain, crypto')
        generic = pexels_photo(11413, 'Several people sitting at a table in an office')
        neutral = pexels_photo(11414, 'A gold cryptocurrency coin beside a laptop')
        for score in (0.80, 0.45):
            with self.subTest(score=score):
                result = self.publish_fixture(
                    article, photos=(wrong, incidental, generic, neutral),
                    scores={'pexels:11411': 0.99, 'pexels:11412': 0.98, 'pexels:11413': 0.97, 'pexels:11414': score},
                )
                self.assertEqual(result.metadata['strict_stock_selected'], score >= 0.72)
                self.assertEqual(result.metadata['asset_key'], 'pexels:11414')
                self.assertEqual(result.metadata['stock_relevance'], 'thematic')
                self.assertTrue(any('image_terminal' in line and 'stock_relevance=thematic' in line for line in result.logs))
                self.assertEqual(result.downloads, [('pexels:11414', neutral['src']['large2x'])])
                self.assertEqual(result.media_details['alt_text'], neutral['alt'])
                self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                result.generation.assert_not_called()

    def test_dev_7302_lseth_loan_repayment_uses_thematic_stock_before_grok(self) -> None:
        '''Replay the DEV headline and lead with reconstructed, offline provider results.'''
        article = identity_review_article(
            7302, 'Bit Digital Repays Galaxy Loan With LsETH Sale',
            'Bit Digital repaid its Galaxy Digital loan by selling 32,275.5 LsETH at an average price of $1,549 per token.',
        )
        article['hashtags'] = ''
        eth_chart = pexels_photo(73021, 'Ethereum price chart on an ETH/USDT trading screen')
        bird = pexels_photo(73022, 'A curlew wading along a muddy shore')
        for currency, score in (('Ethereum', 0.80), ('cryptocurrency', 0.60)):
            with self.subTest(currency=currency):
                coin = pexels_photo(73023, f'A physical {currency} coin on a desk')
                result = self.publish_fixture(
                    article, photos=(eth_chart, bird, coin),
                    scores={'pexels:73021': 0.99, 'pexels:73022': 0.98, 'pexels:73023': score},
                    generated=True,
                )
                self.assertEqual(result.strict.rejection_counts.get('relevance_no_subject_match'), 2)
                self.assertEqual(result.metadata['strict_stock_selected'], score >= 0.72)
                self.assertEqual(result.metadata['stock_relevance'], 'thematic')
                self.assertEqual(result.downloads, [('pexels:73023', coin['src']['large2x'])])
                self.assertEqual(result.media_details['alt_text'], coin['alt'])
                self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                result.generation.assert_not_called()

    def test_noncrypto_story_requires_evidence_without_adding_a_crypto_search(self) -> None:
        '''Neither site tags nor a high score justify skipping the strict evidence check.'''
        article = identity_review_article(
            11420, 'Maritime Museum opens a coastal photography exhibit', 'The exhibit features local maritime history.',
        )
        article['hashtags'] = '#Bitcoin'
        coast = pexels_photo(11421, 'Fishing boats moored alongside a stone quay')
        museum = pexels_photo(11422, 'Maritime Museum building overlooking the water')
        result = self.publish_fixture(
            article, photos=(coast, museum), scores={'pexels:11421': 0.98, 'pexels:11422': 0.90},
        )
        self.assertTrue(result.metadata['strict_stock_selected'])
        self.assertEqual(result.metadata['stock_relevance'], 'direct')
        self.assertEqual(result.downloads, [('pexels:11422', museum['src']['large2x'])])
        self.assertEqual(result.media_details['alt_text'], museum['alt'])
        self.assertEqual(result.queries['pexels'], build_image_queries(article))
        result.generation.assert_not_called()

    def test_real_subject_examples_rescue_without_generating_an_image(self) -> None:
        purchase, selloff = INCIDENTS[1].article(), INCIDENTS[3].article()
        mining = {
            **purchase, 'id': 11101, 'title': 'Bitcoin mining company expands electricity supply',
            'full_text': '<p>The utility will supply a Bitcoin mining site through new power lines.</p>',
            'seo_meta': 'The utility plans to expand electricity supply to a Bitcoin mining site.',
            'seo_focus': 'Bitcoin mining electricity',
            'news_url': 'https://news.example.org/bitcoin-mining-electricity',
        }
        market = {
            **purchase, 'id': 11102, 'title': 'Greenmarket Opens at Staten Island Ferry Terminal',
            'full_text': (
                "<p>New York City opened a farmers' market at the Staten Island Ferry terminal at Whitehall. "
                'Fred Wilklow will sell fresh apples and cider there every Tuesday.</p>'
            ),
            'seo_meta': 'A new farmers’ market at the ferry terminal sells apples and cider.',
            'seo_focus': 'Staten Island Ferry farmers market', 'hashtags': 'farmers market, local produce',
            'news_url': 'https://www.nyc.gov/html/dot/html/pr2007/pr07_100.shtml',
        }
        cases = (
            (purchase, pixabay_hit(14105101, 'Bitcoin, cryptocurrency, coin'), None),
            (selloff, None, pexels_photo(14105102, 'Trading chart with red candlesticks')),
            (mining, pixabay_hit(1610912, 'high voltage pylon, electricity, power lines'), None),
            (market, INCIDENTS[1].hit(), None),
        )
        for article, hit, photo in cases:
            with self.subTest(title=article['title']):
                asset = f'pixabay:{hit["id"]}' if hit is not None else f'pexels:{photo["id"]}'
                delivery = hit['largeImageURL'] if hit is not None else photo['src']['large2x']
                result = self.publish_fixture(
                    article, hits=(hit,) if hit is not None else (), photos=(photo,) if photo is not None else (),
                    scores={asset: BELOW_THRESHOLD_SCORE},
                )
                self.assertEqual(result.metadata['asset_key'], asset)
                self.assertTrue(result.metadata['emergency_selected'])
                self.assertEqual(result.downloads, [(asset, delivery)])
                self.assertEqual(result.post_payload['featured_media'], MEDIA_ID)
                self.assertFalse(any('reason=relevance_' in line for line in result.logs))
                result.generation.assert_not_called()



    def test_location_match_does_not_qualify_a_curlew_for_coinbase_custody(self) -> None:
        article = identity_review_article(
            11201, 'Coinbase Expands Bitcoin Custody in San Francisco',
            'Coinbase expanded its Bitcoin custody service in San Francisco for institutional clients.',
        )
        curlew = pexels_photo(11201, 'A curlew wading at the edge of a pond in San Francisco')
        wallet = pexels_photo(11204, 'Bitcoin coins and a hardware wallet')
        scores = {'pexels:11201': 0.25, 'pexels:11204': 0.20}
        off = self.publish_fixture(
            article, photos=(curlew, wallet), scores=scores, require_relevance=False, attachment_id=71201,
        )
        enabled = self.publish_fixture(article, photos=(curlew, wallet), scores=scores, attachment_id=71204)
        self.assertEqual(off.queries, enabled.queries)
        self.assertEqual(off.downloads, [('pexels:11201', curlew['src']['large2x'])])
        self.assertEqual(off.metadata['asset_key'], 'pexels:11201')
        self.assertEqual(off.media_details['alt_text'], curlew['alt'])
        self.assertEqual(off.post_payload['featured_media'], 71201)

        self.assert_relevance_skip(enabled, article, 11201, 'relevance_no_subject_match', provider='pexels')
        self.assertEqual(enabled.downloads, [('pexels:11204', wallet['src']['large2x'])])
        self.assertEqual(enabled.metadata['asset_key'], 'pexels:11204')
        self.assertEqual(enabled.media_details['alt_text'], wallet['alt'])
        self.assertEqual(enabled.post_payload['featured_media'], 71204)
        for result in (off, enabled):
            self.assertTrue(result.metadata['emergency_selected'])
            self.assertEqual(result.metadata['emergency_download_attempts'], 1)
            result.generation.assert_not_called()

    def test_specific_binance_logo_and_sec_seal_keep_the_wordpress_media_and_credit(self) -> None:
        cases = (
            (
                11202, 'Binance Relocates Bitcoin to New Cold Wallets',
                'Binance moved Bitcoin to new cold wallets as part of a cold-storage reorganization.',
                'Binance logo on the entrance to its offices.',
            ),
            (
                11203, 'SEC Reviews Crypto Custody Rules',
                'The U.S. Securities and Exchange Commission (SEC) is reviewing crypto custody rules.',
                'Official seal of the SEC on the wall of its headquarters.',
            ),
        )
        for asset_id, title, lead, alt in cases:
            with self.subTest(title=title):
                article = identity_review_article(asset_id, title, lead)
                photo = pexels_photo(asset_id, alt)
                asset = f'pexels:{asset_id}'
                attachment_id = 60000 + asset_id
                off, enabled = (
                    self.publish_fixture(
                        article, photos=(photo,), scores={asset: 0.25},
                        require_relevance=relevance, attachment_id=attachment_id,
                    )
                    for relevance in (False, True)
                )
                self.assertTrue(enabled.metadata['emergency_selected'])
                self.assertEqual(enabled.metadata['asset_key'], asset)
                self.assertEqual(enabled.downloads, [(asset, photo['src']['large2x'])])
                self.assertEqual(off.downloads, enabled.downloads)
                self.assertEqual(off.queries, enabled.queries)
                self.assertFalse(any('reason=relevance_' in line for line in enabled.logs))
                credit = f'Photo by Fixture Contributor on Pexels: {photo["url"]}'
                self.assertEqual(enabled.media_details, {'alt_text': alt, 'caption': credit, 'description': credit})
                self.assertEqual(off.media_details, enabled.media_details)
                self.assertEqual(enabled.post_payload['featured_media'], attachment_id)
                self.assertEqual(off.post_payload, enabled.post_payload)
                off.generation.assert_not_called()
                enabled.generation.assert_not_called()

    def test_binance_and_sec_stock_credits_alone_cannot_qualify_a_photo(self) -> None:
        for asset_id, party, title, lead in (
            (
                11205, 'Binance', 'Binance Relocates Bitcoin to New Cold Wallets',
                'Binance moved Bitcoin to new cold wallets as part of a cold-storage reorganization.',
            ),
            (
                11206, 'SEC', 'SEC Reviews Crypto Custody Rules',
                'The U.S. Securities and Exchange Commission (SEC) is reviewing crypto custody rules.',
            ),
        ):
            with self.subTest(party=party):
                article = identity_review_article(asset_id, title, lead)
                photo = {
                    **pexels_photo(asset_id, f'Bird wading in a pond. Credit: {party}.'),
                    'photographer': party, 'url': f'https://www.pexels.com/photo/{party.lower()}-credit-{asset_id}/',
                }
                result = self.publish_fixture(
                    article, photos=(photo,), scores={f'pexels:{asset_id}': 0.25},
                    attachment_id=60000 + asset_id, generated=True,
                )
                self.assert_relevance_skip(result, article, asset_id, 'relevance_no_subject_match', provider='pexels')
                self.assertEqual(result.downloads, [])
                self.assertEqual(result.metadata['provider'], 'grok')
                self.assertEqual(result.media_details, {'alt_text': title})
                self.assertEqual(result.post_payload['featured_media'], 60000 + asset_id)
                result.generation.assert_called_once_with('grok', title, article['hashtags'], fallback_used=False)
