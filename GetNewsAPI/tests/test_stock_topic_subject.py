'''DEV stock-topic reproductions through V2 selection, rescue and WordPress.'''
from __future__ import annotations

from typing import Any
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

from GetNewsAPI.tests import test_rescue_watercraft_subject as rescue_fixtures
from GetNewsAPI.tests.test_stock_subject_selection import FixtureResponses, pexels_photo, pixabay_hit
from GetNewsAPI.tests.test_wikimedia_provider import page as commons_page
from image_search.providers.pexels import PexelsProvider
from image_search.providers.pixabay import PixabayProvider
from image_search.providers.wikimedia import WikimediaProvider
from image_search.subject_policy import article_correlation_id


OBITUARY = {
    **rescue_fixtures.WP_FIXTURE, 'id': 6984,
    'title': 'Berkshire Hathaway Confirms Warren Buffett Death at 96',
    'seo_focus': 'Warren Buffett death', 'hashtags': 'Berkshire Hathaway, Warren Buffett, Bitcoin',
    'seo_meta': 'Berkshire Hathaway confirms the death of Warren Buffett at 96.',
    'news_url': 'https://dev.coincourier.io/berkshire-hathaway-confirms-warren-buffett-death/',
    'full_text': (
        '<p>Berkshire Hathaway announced the death of Warren E. Buffett on December 1, 2026. '
        'The company identified him as chairman emeritus in its official release. '
        'He was 96 years old at the time of death. The release established Tuesday as the '
        'date of the announcement rather than Monday.</p>'
        '<p>Reports issued after the announcement have referenced Buffett long-standing comments on Bitcoin.</p>'
    ),
}
XRP = {
    **rescue_fixtures.WP_FIXTURE, 'id': 6987,
    'title': 'XRP Price Steadies Near $0.96 Amid Liquidations',
    'seo_focus': 'XRP price liquidations', 'hashtags': 'XRP, markets, liquidations',
    'seo_meta': 'XRP steadies near $0.96 amid liquidations and lower futures interest.',
    'news_url': 'https://dev.coincourier.io/xrp-price-steadies-near-0-96-liquidations/',
    'full_text': (
        '<p>XRP&#8217;s price stabilization near the $0.96 reference point drew attention in early December 2026. '
        'A report published on December 1 noted traders cashing out while futures interest declined, '
        'pointing to cautious sentiment ahead.</p>'
    ),
}
FIREBLOCKS = {
    **rescue_fixtures.WP_FIXTURE, 'id': 6990,
    'title': 'Fireblocks Releases Open-Source Post-Quantum Bitcoin Format',
    'seo_focus': 'Fireblocks post quantum Bitcoin', 'hashtags': 'Fireblocks, Bitcoin, post quantum',
    'seo_meta': 'Fireblocks released an open-source post-quantum transaction format for Bitcoin.',
    'news_url': 'https://dev.coincourier.io/fireblocks-post-quantum-bitcoin-pqb/',
    'full_text': (
        '<p>Fireblocks released Post-Quantum <a href="/category/bitcoin/">Bitcoin</a> (PQB) on December 1, 2026, '
        'an open-source transaction format designed to protect Bitcoin holdings against quantum computing threats '
        'while operating entirely within the network’s existing consensus rules. The research builds on '
        'StarkWare&#8217;s earlier transaction format used for the first-ever quantum-safe bitcoin transaction '
        'on mainnet.</p>'
    ),
}
COLD_WALLETS = {
    **rescue_fixtures.WP_FIXTURE, 'id': 10540,
    'title': 'Binance Relocates Bitcoin to New Cold Wallets After Quantum Warnings',
    'seo_focus': 'Binance Bitcoin quantum migration', 'hashtags': 'Bitcoin, Binance, cold wallets',
    'seo_meta': 'Binance reorganized its cold wallet storage after quantum computing warnings.',
    'news_url': 'https://coincourier.io/binance-bitcoin-migration-quantum-security/',
    'full_text': (
        '<p>Binance completed a large-scale reorganization of its <a href="/category/bitcoin/">Bitcoin</a> '
        'cold-storage infrastructure over the weekend of December 6–7, 2026.</p>'
    ),
}
BITCOIN_PRICE = {
    **rescue_fixtures.WP_FIXTURE, 'id': 10532,
    'title': 'Bitcoin Remains Below $50,000 as Whale Selling Claim Emerges',
    'seo_focus': 'Bitcoin below $50,000', 'hashtags': 'Bitcoin, market prices, whales',
    'seo_meta': 'Bitcoin stayed below $50,000 amid reports of large-wallet selling.',
    'news_url': 'https://coincourier.io/bitcoin-below-50000-whale-selling-claim/',
    'full_text': (
        '<p><a href="/category/bitcoin/">Bitcoin</a> remained below $50,000 on December 8, 2026, '
        'after a sharp decline earlier in the month and a reported reduction in holdings among large wallets.</p>'
    ),
}
HAND_ASSET = 'wikimedia:128701877'
VEGETABLE_ASSET = 'pixabay:4354598'
KEYBOARD_ASSET = 'wikimedia:128702274'
HAND_TITLE = 'Holding Bitcoin cryptocurrency coin'
HAND_DESCRIPTION = 'Holding Bitcoin cryptocurrency coin in hand. Stock photography by Satheesh Sankaran'
KEYBOARD_TITLE = 'Bitcoin on Laptop Keyboard'
ARTIST = 'Satheesh Sankaran'
HAND_FLICKR = 'https://www.flickr.com/photos/justanothercreativesoul/52687909661/'
KEYBOARD_FLICKR = 'https://www.flickr.com/photos/justanothercreativesoul/52687474922/'
LICENSE = 'https://creativecommons.org/licenses/by/2.0/'
PORTRAIT_ASSET = 'pexels:13984000'
UNDERSIZED_ASSET = 'pexels:13984001'
XRP_CHART_ASSET = 'pexels:13987000'
OBITUARY_QUERIES = ['warren buffett death', 'berkshire hathaway confirms warren buffett', 'bitcoin cryptocurrency']
XRP_QUERIES = ['xrp price liquidations', 'xrp price steadies near 96', 'crypto market']
FIREBLOCKS_QUERIES = ['fireblocks post quantum bitcoin', 'fireblocks releases open source post', 'bitcoin cryptocurrency']


def commons_record(page_id: int, title: str, description: str, flickr: str) -> dict[str, Any]:
    '''Reconstruct a Commons API row using the public file identity and attribution.'''
    raw = commons_page(page_id, license_name='CC BY 2.0', license_url=LICENSE)
    filename = quote(title.replace(' ', '_'), safe='()') + '.jpg'
    raw['title'] = f'File:{title}.jpg'
    image = raw['imageinfo'][0]
    image.update(
        canonicaltitle=raw['title'],
        url=f'https://upload.wikimedia.org/wikipedia/commons/a/ab/{filename}',
        descriptionurl=f'https://commons.wikimedia.org/wiki/File:{filename}',
        width=3248, height=2166, size=2389876,
    )
    metadata = image['extmetadata']
    metadata.update({
        'Artist': {'value': ARTIST},
        'Credit': {'value': f'<a href="{flickr}">{flickr}</a>'},
        'Attribution': {'value': ''},
        'ObjectName': {'value': title},
        'ImageDescription': {'value': description},
    })
    return raw


def hand_record() -> dict[str, Any]:
    return commons_record(128701877, HAND_TITLE, HAND_DESCRIPTION, HAND_FLICKR)


def keyboard_record() -> dict[str, Any]:
    return commons_record(128702274, KEYBOARD_TITLE, KEYBOARD_TITLE, KEYBOARD_FLICKR)


def vegetables_hit() -> dict[str, Any]:
    '''Use public source-page tags in a representative Pixabay search hit.'''
    return {
        **pixabay_hit(4354598, 'market, vegetables, eggplant, services, selection, price'),
        'pageURL': 'https://pixabay.com/photos/market-vegetables-eggplant-services-4354598/',
        'user': 'JaHo',
    }


def recent_topic_mismatches() -> tuple[tuple[dict[str, Any], dict[str, Any], str, str], ...]:
    '''Rebuild unavailable search responses from the public asset tags and observed WordPress credits.'''
    fox = {
        **pixabay_hit(1850186, 'fox, animal, canine, cold, frosty, fur'),
        'pageURL': 'https://pixabay.com/photos/fox-animal-canine-cold-frosty-fur-1850186/',
        'user': 'Pexels',
    }
    pylon = {
        **pixabay_hit(1610912, 'high voltage pylon, electricity, power pole, power line'),
        'pageURL': 'https://pixabay.com/photos/high-voltage-pylon-electricity-1610912/',
        'user': 'pixel2013',
    }
    return (
        (COLD_WALLETS, fox, 'wildlife_fox', 'fox'),
        (BITCOIN_PRICE, pylon, 'power_transmission', 'high voltage pylon'),
    )


def commons_provider(
    *records: dict[str, Any], query: str | None = None,
    extra_results: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[WikimediaProvider, Mock]:
    '''Return public-shaped responses only for the fixture's selected search queries.'''
    def get_json(_provider: str, current_query: str, _url: str, **kwargs: Any) -> dict[str, Any]:
        results = (extra_results or {}).get(current_query, [])
        if query is None or current_query == query:
            results = list(records)
        result = {'query': {'pages': results}} if results else {'batchcomplete': True}
        if not kwargs['payload_validator'](result):
            raise ValueError('invalid reconstructed Commons response')
        return result

    client = Mock()
    client.get_json.side_effect = get_json
    return WikimediaProvider(client=client, enabled=True, threshold=0.70), client.get_json


def pixabay_provider(*hits: dict[str, Any], next_hits: tuple[dict[str, Any], ...] = ()) -> tuple[PixabayProvider, FixtureResponses]:
    client = FixtureResponses('hits', hits, next_items=next_hits)
    return PixabayProvider(client=client, api_key='fixture', enabled=True, threshold=0.78), client


def pexels_provider(*photos: dict[str, Any]) -> tuple[PexelsProvider, FixtureResponses]:
    client = FixtureResponses('photos', photos)
    return PexelsProvider(client=client, api_key='fixture', enabled=True, threshold=0.72), client


class StockTopicSubjectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = rescue_fixtures.RescueWatercraftSubjectTests()

    def assert_subject_log(
        self, result: rescue_fixtures.PublishedFixture, article: dict[str, Any], *,
        asset: str, route: str, mode: str, decision: str, image_subject: str,
    ) -> None:
        provider, asset_id = asset.split(':', 1)
        event = (
            f'[IMG-SUBJECT] article={article_correlation_id(article)} provider={provider} '
            f'asset_id={asset_id} route={route} mode={mode} decision={decision}'
        )
        self.assertTrue(any(
            event in line and f'image_subject={image_subject} reason=unrelated_subject' in line
            for line in result.logs
        ), result.logs)

    def assert_publication_parity(
        self, off: rescue_fixtures.PublishedFixture, shadow: rescue_fixtures.PublishedFixture,
    ) -> None:
        self.assertEqual(off.downloads, shadow.downloads)
        self.assertEqual(off.media_details, shadow.media_details)
        self.assertEqual(off.post_payload, shadow.post_payload)
        off.generation.assert_not_called()
        shadow.generation.assert_not_called()

    def test_6984_off_and_shadow_preserve_the_original_strict_selection(self) -> None:
        hand = hand_record()
        results = {}
        for mode in ('off', 'shadow'):
            with self.subTest(mode=mode):
                provider, search = commons_provider(hand, query=OBITUARY_QUERIES[-1])
                result = self.fixture.publish_fixture(
                    OBITUARY, providers=(provider,), observed_scores={HAND_ASSET: 0.9150}, mode=mode,
                )
                results[mode] = result
                self.assertEqual([call.args[1] for call in search.call_args_list], OBITUARY_QUERIES)
                self.assertTrue(result.metadata['strict_stock_selected'])
                self.assertEqual(result.metadata['asset_key'], HAND_ASSET)
                self.assertEqual(result.metadata['query'], 'bitcoin cryptocurrency')
                self.assertEqual(result.metadata['score'], 0.9150)
                self.assertEqual(result.metadata['threshold'], 0.70)
                self.assertEqual(result.downloads, [(HAND_ASSET, hand['imageinfo'][0]['url'])])
                self.assertEqual(result.media_details['alt_text'], HAND_DESCRIPTION)
        self.assert_publication_parity(results['off'], results['shadow'])
        self.assertFalse(any('[IMG-SUBJECT]' in line for line in results['off'].logs))
        self.assert_subject_log(
            results['shadow'], OBITUARY, asset=HAND_ASSET, route='strict', mode='shadow',
            decision='would_reject', image_subject='generic_crypto_coin',
        )

    def test_6984_enforce_blocks_sparse_alternate_delivery_and_selects_a_portrait(self) -> None:
        alternate = hand_record()
        delivery = alternate['imageinfo'][0]
        delivery['url'] = delivery['url'].replace('/a/ab/', '/a/ac/')
        fields = delivery['extmetadata']
        fields.pop('ImageDescription')
        fields.pop('ObjectName')
        fields['Credit'] = {'value': 'Own work'}
        commons, search = commons_provider(
            hand_record(), query=OBITUARY_QUERIES[-1],
            extra_results={OBITUARY_QUERIES[0]: [alternate]},
        )
        normalized_alternate = commons.normalize_candidate(alternate, OBITUARY_QUERIES[0], 0)
        assert normalized_alternate is not None
        self.assertEqual(normalized_alternate.asset_key, HAND_ASSET)
        self.assertEqual(normalized_alternate.usable_url, delivery['url'])
        self.assertEqual(normalized_alternate.subject_text, '')

        portrait = pexels_photo(13984000, 'Warren Buffett at a Berkshire Hathaway meeting')
        undersized = {**pexels_photo(13984001, 'Warren Buffett at a meeting'), 'width': 640, 'height': 480}
        pexels, pexels_search = pexels_provider(portrait, undersized)
        attachment_id = 16983
        with patch.object(rescue_fixtures, 'MEDIA_ID', attachment_id):
            result = self.fixture.publish_fixture(
                OBITUARY, providers=(commons, pexels),
                observed_scores={HAND_ASSET: 0.9150, PORTRAIT_ASSET: 0.81, UNDERSIZED_ASSET: 0.89},
            )
        self.assertEqual([call.args[1] for call in search.call_args_list], OBITUARY_QUERIES)
        self.assertEqual(pexels_search.calls, [('pexels', query) for query in OBITUARY_QUERIES])
        self.assertTrue(result.metadata['strict_stock_selected'])
        self.assertEqual(result.metadata['asset_key'], PORTRAIT_ASSET)
        self.assertEqual(result.downloads, [(PORTRAIT_ASSET, portrait['src']['large2x'])])
        self.assertEqual(result.post_payload['featured_media'], attachment_id)
        self.assertEqual(result.media_details['alt_text'], portrait['alt'])
        credit = f'Photo by Fixture Contributor on Pexels: {portrait["url"]}'
        self.assertEqual(result.media_details['caption'], credit)
        self.assertEqual(result.media_details['description'], credit)
        self.assertEqual(result.metadata['license_name'], 'pexels-license')
        self.assertEqual(result.metadata['license_url'], 'https://www.pexels.com/license/')
        self.assertTrue(any(
            f'asset_key={UNDERSIZED_ASSET} reason=dimensions_rejected' in line for line in result.logs
        ), result.logs)
        self.assert_subject_log(
            result, OBITUARY, asset=HAND_ASSET, route='strict', mode='enforce',
            decision='reject', image_subject='generic_crypto_coin',
        )
        result.generation.assert_not_called()

    def test_6987_off_and_shadow_preserve_the_original_market_photo_rescue(self) -> None:
        hit = vegetables_hit()
        results = {}
        for mode in ('off', 'shadow'):
            with self.subTest(mode=mode):
                provider, search = pixabay_provider(hit)
                result = self.fixture.publish_fixture(
                    XRP, providers=(provider,), observed_scores={VEGETABLE_ASSET: 0.5280}, mode=mode,
                )
                results[mode] = result
                self.assertEqual(search.calls, [('pixabay', query) for query in XRP_QUERIES])
                self.assertFalse(result.metadata['strict_stock_selected'])
                self.assertTrue(result.metadata['emergency_selected'])
                self.assertEqual(result.metadata['asset_key'], VEGETABLE_ASSET)
                self.assertEqual(result.metadata['original_score'], 0.5280)
                self.assertEqual(result.metadata['original_threshold'], 0.78)
                self.assertEqual(result.metadata['original_rejection'], 'score_below_threshold')
                self.assertEqual(result.downloads, [(VEGETABLE_ASSET, hit['largeImageURL'])])
                self.assertEqual(result.media_details['alt_text'], 'market')
                self.assertEqual(
                    result.media_details['caption'],
                    'Image by JaHo on Pixabay: https://pixabay.com/photos/market-vegetables-eggplant-services-4354598/',
                )
        self.assert_publication_parity(results['off'], results['shadow'])
        self.assertFalse(any('[IMG-SUBJECT]' in line for line in results['off'].logs))
        self.assert_subject_log(
            results['shadow'], XRP, asset=VEGETABLE_ASSET, route='rescue', mode='shadow',
            decision='would_reject', image_subject='produce_market',
        )

    def test_6987_enforce_uses_next_eligible_rescue_or_the_existing_fallback(self) -> None:
        vegetable = vegetables_hit()
        alternate = {
            **vegetable, 'tags': 'market',
            'largeImageURL': vegetable['largeImageURL'].replace('.jpg', '-alternate.jpg'),
        }
        chart = pexels_photo(13987000, 'XRP cryptocurrency coin and candlestick trading chart')
        for next_available in (True, False):
            with self.subTest(next_available=next_available):
                pixabay, pixabay_search = pixabay_provider(vegetable, next_hits=(alternate,))
                pexels, pexels_search = pexels_provider(*((chart,) if next_available else ()))
                result = self.fixture.publish_fixture(
                    XRP, providers=(pixabay, pexels),
                    observed_scores={VEGETABLE_ASSET: 0.5280, XRP_CHART_ASSET: 0.46},
                    generated=True,
                )
                self.assertEqual(pixabay_search.calls, [('pixabay', query) for query in XRP_QUERIES])
                self.assertEqual(pexels_search.calls, [('pexels', query) for query in XRP_QUERIES])
                self.assert_subject_log(
                    result, XRP, asset=VEGETABLE_ASSET, route='rescue', mode='enforce',
                    decision='reject', image_subject='produce_market',
                )
                if next_available:
                    self.assertEqual(result.metadata['asset_key'], XRP_CHART_ASSET)
                    self.assertTrue(result.metadata['emergency_selected'])
                    self.assertEqual(result.downloads, [(XRP_CHART_ASSET, chart['src']['large2x'])])
                    result.generation.assert_not_called()
                else:
                    self.assertEqual(result.metadata['provider'], 'grok')
                    self.assertEqual(result.downloads, [])
                    result.generation.assert_called_once_with(
                        'grok', XRP['title'], XRP['hashtags'], fallback_used=False,
                    )

    def test_6990_keeps_strict_selection_and_exact_public_credit(self) -> None:
        keyboard = keyboard_record()
        results = {}
        for mode in ('off', 'shadow', 'enforce'):
            with self.subTest(mode=mode):
                provider, search = commons_provider(keyboard, query=FIREBLOCKS_QUERIES[-1])
                result = self.fixture.publish_fixture(
                    FIREBLOCKS, providers=(provider,), observed_scores={KEYBOARD_ASSET: 0.7225}, mode=mode,
                )
                results[mode] = result
                self.assertEqual([call.args[1] for call in search.call_args_list], FIREBLOCKS_QUERIES)
                self.assertTrue(result.metadata['strict_stock_selected'])
                self.assertEqual(result.metadata['asset_key'], KEYBOARD_ASSET)
                self.assertEqual(result.metadata['score'], 0.7225)
                self.assertEqual(result.metadata['threshold'], 0.70)
                self.assertEqual(result.downloads, [(KEYBOARD_ASSET, keyboard['imageinfo'][0]['url'])])
                self.assertEqual(result.media_details['alt_text'], KEYBOARD_TITLE)
                self.assertEqual(
                    result.media_details['caption'],
                    f'Photo: {ARTIST} · “{KEYBOARD_TITLE}” · Wikimedia Commons · CC BY 2.0 · Cropped · Flickr: {KEYBOARD_FLICKR}',
                )
                for item in (ARTIST, KEYBOARD_FLICKR, LICENSE, 'Changes: cropped and resized for publication.'):
                    self.assertIn(item, result.media_details['description'])
                self.assertFalse(any('[IMG-SUBJECT]' in line for line in result.logs))
        for mode in ('shadow', 'enforce'):
            self.assert_publication_parity(results['off'], results[mode])

    def test_same_6984_photo_is_eligible_when_a_company_buys_bitcoin(self) -> None:
        article = {
            **OBITUARY, 'id': 9700, 'title': 'Company buys Bitcoin for its corporate treasury',
            'full_text': '<p>The company bought 100 Bitcoin for its treasury after a funding round.</p>',
            'seo_focus': 'company buys Bitcoin', 'hashtags': 'bitcoin,treasury',
            'seo_meta': 'A company bought Bitcoin for its treasury after raising funds.',
            'news_url': 'https://news.example.org/company-buys-bitcoin',
        }
        hand = hand_record()
        provider, _ = commons_provider(hand)
        result = self.fixture.publish_fixture(
            article, providers=(provider,), observed_scores={HAND_ASSET: 0.9150},
        )
        self.assertTrue(result.metadata['strict_stock_selected'])
        self.assertEqual(result.metadata['asset_key'], HAND_ASSET)
        self.assertEqual(result.downloads, [(HAND_ASSET, hand['imageinfo'][0]['url'])])
        self.assertEqual(result.media_details['alt_text'], HAND_DESCRIPTION)
        self.assertFalse(any('[IMG-SUBJECT]' in line for line in result.logs))
        result.generation.assert_not_called()


    def test_vegetable_stall_is_eligible_when_the_actual_farmers_market_accepts_crypto(self) -> None:
        article = {
            **XRP, 'id': 9701, 'title': 'Farmers’ market accepts XRP payments as vegetable prices rise',
            'full_text': '<p>Vendors at the farmers’ market accept XRP payments at their vegetable stalls.</p>',
            'seo_focus': 'farmers market XRP payments', 'hashtags': 'XRP, farmers market',
            'seo_meta': 'Market vendors accept payments in XRP while vegetable prices rise.',
            'news_url': 'https://news.example.org/farmers-market-accepts-xrp',
        }
        hit = vegetables_hit()
        provider, _ = pixabay_provider(hit)
        result = self.fixture.publish_fixture(article, providers=(provider,), observed_scores={VEGETABLE_ASSET: 0.5280})
        self.assertTrue(result.metadata['emergency_selected'])
        self.assertEqual(result.metadata['asset_key'], VEGETABLE_ASSET)
        self.assertEqual(result.downloads, [(VEGETABLE_ASSET, hit['largeImageURL'])])
        self.assertEqual(result.media_details['alt_text'], 'market')
        self.assertFalse(any('[IMG-SUBJECT]' in line for line in result.logs))
        result.generation.assert_not_called()

    def test_10540_and_10532_off_and_shadow_preserve_both_v2_routes(self) -> None:
        for article, hit, image_subject, alt in recent_topic_mismatches():
            asset = f'pixabay:{hit["id"]}'
            credit = f'Image by {hit["user"]} on Pixabay: {hit["pageURL"]}'
            # Route-specific fixture scores do not represent historical provider telemetry.
            for route, score in (('strict', 0.85), ('rescue', 0.52)):
                with self.subTest(post=article['id'], route=route):
                    results = {}
                    searches = {}
                    for mode in ('off', 'shadow'):
                        provider, client = pixabay_provider(hit)
                        result = self.fixture.publish_fixture(
                            article, providers=(provider,), observed_scores={asset: score}, mode=mode,
                        )
                        results[mode] = result
                        searches[mode] = client.calls
                        self.assertEqual(result.metadata['asset_key'], asset)
                        self.assertEqual(result.metadata['strict_stock_selected'], route == 'strict')
                        self.assertEqual(result.metadata['emergency_selected'], route == 'rescue')
                        self.assertEqual(result.metadata['score'], score)
                        self.assertEqual(result.metadata['threshold'], 0.78)
                        self.assertEqual(result.downloads, [(asset, hit['largeImageURL'])])
                        self.assertEqual(result.media_details, {
                            'alt_text': alt, 'caption': credit, 'description': credit,
                        })
                    self.assertEqual(len(searches['off']), 3)
                    self.assertEqual(searches['off'], searches['shadow'])
                    self.assert_publication_parity(results['off'], results['shadow'])
                    self.assertFalse(any('[IMG-SUBJECT]' in line for line in results['off'].logs))
                    self.assert_subject_log(
                        results['shadow'], article, asset=asset, route=route, mode='shadow',
                        decision='would_reject', image_subject=image_subject,
                    )

    def test_10540_and_10532_enforce_skips_both_deliveries_then_uses_stock_or_fallback(self) -> None:
        next_photo = pexels_photo(110540, 'Bitcoin coins beside a cryptocurrency hardware wallet')
        next_asset = 'pexels:110540'
        for article, hit, image_subject, _ in recent_topic_mismatches():
            asset = f'pixabay:{hit["id"]}'
            alternate = {
                **hit, 'tags': '', 'largeImageURL': hit['largeImageURL'].replace('.jpg', '-alternate.jpg'),
            }
            for route, score, next_score in (('strict', 0.85, 0.81), ('rescue', 0.52, 0.46)):
                for next_available in (True, False):
                    with self.subTest(post=article['id'], route=route, next_available=next_available):
                        pixabay, pixabay_search = pixabay_provider(hit, next_hits=(alternate,))
                        pexels, pexels_search = pexels_provider(*((next_photo,) if next_available else ()))
                        result = self.fixture.publish_fixture(
                            article, providers=(pixabay, pexels),
                            observed_scores={asset: score, next_asset: next_score}, generated=True,
                        )
                        self.assertEqual(len(pixabay_search.calls), 3)
                        self.assertEqual(
                            [query for _, query in pixabay_search.calls],
                            [query for _, query in pexels_search.calls],
                        )
                        self.assert_subject_log(
                            result, article, asset=asset, route=route, mode='enforce',
                            decision='reject', image_subject=image_subject,
                        )
                        if next_available:
                            self.assertEqual(result.metadata['asset_key'], next_asset)
                            self.assertEqual(result.metadata['strict_stock_selected'], route == 'strict')
                            self.assertEqual(result.metadata['emergency_selected'], route == 'rescue')
                            self.assertEqual(result.downloads, [(next_asset, next_photo['src']['large2x'])])
                            self.assertEqual(result.media_details['alt_text'], next_photo['alt'])
                            result.generation.assert_not_called()
                        else:
                            self.assertEqual(result.metadata['provider'], 'grok')
                            self.assertEqual(result.downloads, [])
                            result.generation.assert_called_once_with(
                                'grok', article['title'], article['hashtags'], fallback_used=False,
                            )

    def test_metamask_logo_and_mining_electricity_images_remain_eligible(self) -> None:
        _, pylon, _, pylon_alt = recent_topic_mismatches()[1]
        logo = {
            **pixabay_hit(110541, 'MetaMask fox logo on a wallet screen, fox, animal'),
            'pageURL': 'https://pixabay.com/photos/metamask-fox-logo-110541/',
        }
        cases = (
            ({
                **COLD_WALLETS, 'id': 9704, 'title': 'MetaMask updates Bitcoin wallet safeguards',
                'full_text': '<p>MetaMask changed its Bitcoin wallet safeguards for asset transfers.</p>',
            }, logo, 'MetaMask fox logo on a wallet screen'),
            ({
                **BITCOIN_PRICE, 'id': 9705, 'title': 'New high-voltage power lines will supply a Bitcoin mining site',
                'full_text': '<p>The utility plans to supply the Bitcoin mine with electricity through new power lines.</p>',
            }, pylon, pylon_alt),
        )
        for article, hit, alt in cases:
            asset = f'pixabay:{hit["id"]}'
            for route, score in (('strict', 0.85), ('rescue', 0.52)):
                with self.subTest(title=article['title'], route=route):
                    provider, _ = pixabay_provider(hit)
                    result = self.fixture.publish_fixture(article, providers=(provider,), observed_scores={asset: score})
                    self.assertEqual(result.metadata['asset_key'], asset)
                    self.assertEqual(result.metadata['strict_stock_selected'], route == 'strict')
                    self.assertEqual(result.metadata['emergency_selected'], route == 'rescue')
                    self.assertEqual(result.downloads, [(asset, hit['largeImageURL'])])
                    self.assertEqual(result.media_details['alt_text'], alt)
                    self.assertFalse(any('[IMG-SUBJECT]' in line for line in result.logs))
                    result.generation.assert_not_called()
