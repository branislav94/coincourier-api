'''Recognize crypto illustrations that can stand in for a more specific stock photo.'''
from __future__ import annotations

import re
from typing import Any

from .queries import university_research
from .subject import (
    _ASSET_COMPARISON, _SECONDARY_CONTEXT, _assets, _visible_text, depicts_wild_bird,
    primary_article_assets, subject_article_headline, subject_article_lead,
)


_CREDIT = re.compile(
    r'©|\b(?:courtesy of\b|(?:photo(?:graph(?:y)?)?|image|illustration) by\b|'
    r'(?:credit|attribution|artist|photographer|creator|copyright|source|keywords?|tags?)\s*:)',
    re.I,
)
_CRYPTO = re.compile(
    r'\b(?:crypto(?:currenc(?:y|ies))?|blockchains?|decentralized finance|defi|web3|'
    r'stablecoins?|altcoins?|non[ -]fungible tokens?|nfts?|distributed ledgers?|hardware wallets?)\b', re.I,
)
# These names can denote a place, an agency or a natural event.
_QUALIFIED_PROJECT = re.compile(r'\b(?:Solana|SOL|Cardano|ADA|Avalanche|AVAX|Polkadot|DOT|Ether)\b')
_PROJECT_NAMES = {'sol': 'solana', 'ada': 'cardano', 'avax': 'avalanche', 'dot': 'polkadot', 'ether': 'ethereum'}
_TOKENIZED_EQUITY = re.compile(
    r'\b(?:tokeni[sz]ed|on[ -]?chain)[ -](?:equit(?:y|ies)|stocks?|shares?)\b', re.I,
)
_ASSET_CONTEXT = re.compile(
    r'\b(?:tokens?|tokeni[sz]ed|on[ -]?chain|validators?|staking|airdrops?|mint(?:s|ing)?|mainnet|prices?|'
    r'network upgrade|liquidations?|selloffs?|traders?|trad(?:es?|ing)|rall(?:y|ies)|'
    r'post[ -]quantum|falcon[ -]512|signatures?|treasury|holdings?|etfs?|inflows?|outflows?)\b|\$\d', re.I,
)
_WALLET_SOFTWARE = re.compile(
    r'\bledger\b.{0,60}\b(?:os|firmware|hardware wallets?|nano [sx]|signing|schnorr)\b', re.I,
)
_WALLET_BREACH = re.compile(
    r'\b(?:wallet (?:drains?|drainers?|hacks?|exploits?)|data (?:was |is )?'
    r'(?:breach(?:es)?|leaks?|leaked|exposure|exposed)|phishing|'
    r'(?:exposes?|leaks?|exposed|leaked) (?:\w+ ){0,4}(?:data|records))\b', re.I,
)
_LEDGER_DEVICE = re.compile(r'(?<!xrp )(?<!distributed )(?<!accounting )\bledger\b(?!\s+(?:entries|books))', re.I)
_CORPORATE_EVENT = re.compile(
    r'\b(?:spac|sponsors?(?:hip)?|mergers?|acquisitions?|takeovers?|ipo|initial public offering|'
    r'bankruptcy|share (?:repurchases?|buybacks?)|board appointments?|preferred (?:stock|shares?)|STRC)\b', re.I,
)
_TECHNICAL_EVENT = re.compile(
    r'\b(?:post[ -]quantum (?:signatures?|signing|transactions?|security|cryptography|implementation)|'
    r'quantum resistance|falcon[ -]512|(?:digital|schnorr) signatures?|firmware|'
    r'bugs?|security (?:flaws?|patches?)|(?:network|mainnet|protocol) (?:upgrades?|updates?))\b', re.I,
)
_STAKED_ETH = frozenset({'lseth', 'steth', 'wsteth', 'cbeth'})
_SUBJECT_BREAK = re.compile(
    r'[,;.!?#|]|\s+(?:and|on|beside|next to|in front of|against|with|alongside|surrounded by|in the foreground)\s+', re.I,
)
_PROJECT_MARK = re.compile(r'\b(solana|sol|cardano|ada|polkadot|avax)\s+(?:logos?|symbols?|emblems?)\b', re.I)
# Stock captions often call XRP a Ripple coin. The company name alone is ambiguous.
_RIPPLE_COIN = re.compile(
    r'\bripple[ -](?:(?:crypto(?:currency)?|digital[ -]currency)[ -])?(?:coins?|tokens?)\b', re.I,
)
_PROJECT_DEPICTION = re.compile(r'\b(?:coins?|tokens?|staking|mainnet|on[ -]chain)\b', re.I)
_VISUAL_NOUN = (
    r'(?:coins?|tokens?|logos?|emblems?|symbols?|illustrations?|diagrams?|networks?|'
    r'wallets?|ledgers?|miners?|mining(?: rigs?| hardware| farms?)?|trading (?:screens?|charts?)|'
    r'price charts?|atms?|balances?|exchanges?)'
)
_DEPICTION = re.compile(rf'\b{_VISUAL_NOUN}\b', re.I)
_ASSET_CHART = re.compile(
    r'\b(?:charts?|graphs?|candlesticks?|tickers?|trading (?:screens?|pairs?|dashboards?|terminals?)|'
    r'(?:up(?:ward)?|down(?:ward)?|ascending|descending) arrows?)\b|\b\w{2,12}/\w{2,12}\b',
    re.I,
)
# A quote currency is not the subject of a trading pair. Do not split
# staking tokens (e.g. stETH) or prose such as "holds BTC".
_TRADING_PAIR = re.compile(
    r'\b([A-Z0-9]{2,10}?)(?:\s*[/_-]\s*(?:BTC|ETH|USD[TC]?|EUR|GBP)|USD[TC]?)\b', re.I,
)
_DATA_GRAPHIC = re.compile(r'\b(?:market cap(?:italization)?|price targets?|\d+(?:\.\d+)?%)|\$\s*\d', re.I)
_DISPLAY = re.compile(
    r'\b(?:screens?|screenshots?|displays?|monitors?|laptops?|(?:smart)?phones?|dashboards?|terminals?)\b', re.I,
)
_TRADING_UI = re.compile(
    r'\b(?:trading|exchange)[ -](?:apps?|applications?|platforms?|websites?|interfaces?|'
    r'screens?|dashboards?|terminals?)\b', re.I,
)
_PLURAL_ASSET = re.compile(
    r'\b(?:coins|tokens|cryptocurrencies|altcoins|stablecoins|multi[ -]?coin|'
    r'(?:digital|virtual|crypto) (?:currencies|assets)|(?:crypto(?:currency)?|coin|token) (?:symbols|logos|icons))\b',
    re.I,
)
_MIXED_ASSETS = re.compile(
    r'\b(?:various|different|diverse|other|mixed|assorted|assortment of|mix of|variety of|multi[ -]?coin)\b', re.I,
)
# "Other crypto" denotes other assets. "Other crypto wallets" describes the devices.
_CRYPTO_NOUN = re.compile(
    r'\b(?:cryptos?|crypto[ -]?currency)\s*(?:$|(?:in|at|as|for|over|under|around|including)\b)', re.I,
)
_QUOTES = re.compile(r'\b(?:prices?(?! (?:charts?|graphs?)\b)|quotes?|market data|exchange rates?)\b', re.I)
_QUOTED_VALUE = re.compile(r'[$€£]\s*\d|\d\s*(?:USD[CT]?|EUR|GBP)\b|\b\d+\.\d+\b', re.I)
_FOREGROUND_COIN = re.compile(
    r'\b(?:coins?|tokens?)\s+(?:beside|around|next to|in front of|against|on)\b', re.I,
)
_LABELED_CHART = re.compile(
    r'\b([A-Z]{2,8})/[A-Z]{2,8}\b|\b([A-Z]{2,8}) (?=(?i:(?:(?:stock|price|trading) )*(?:chart|graph)))'
)
_ASSET_ON_CHART = re.compile(
    r'\b(\w+)\s+(?:(?:stock|price|trading|candlestick)\s+)*(?:chart|graph|trading screen)s?\b', re.I,
)
_OBITUARY = re.compile(r'\b(?:obituary|dies|died|death of|dead at|passed away)\b', re.I)
_BASIC_SUBJECT = re.compile(r'(?:an? |the )?(?:(?:photo|image|illustration) of )?(?:an? |the )?(\w+)', re.I)
_PHYSICAL_ASSET = re.compile(
    r'\b(?:physical|gold(?:en)?|silver|stacked|holding|holds?|(?:pile|stack|close[ -]up) of)'
    r'\s+(?:(?:an?|the|assorted|shiny|physical|gold(?:en)?|silver)\s+)*(\w+)\b'
    r'|\b(\w+) (?:on|beside|resting on) (?:an? |the )?(?:circuit board|desk|table|keyboard)\b', re.I,
)
_NEUTRAL_OBJECT = re.compile(
    r'(?:physical |digital |gold(?:en)? |silver |metal )*'
    r'(?:coins?|tokens?|hardware wallets?|trading screens?|network diagrams?)', re.I,
)


def descriptive_text(description: str, *, creator_name: str = '') -> str:
    '''Use visible provider subject copy without credit, URLs or appended keyword fields.'''
    text = _CREDIT.split(_visible_text(description, limit=1200), maxsplit=1)[0]
    creator = _visible_text(creator_name, limit=200)
    if creator:
        text = re.sub(rf'(?<!\w){re.escape(creator)}(?!\w)', ' ', text, flags=re.I)
    return text.strip()


def _story_text(article: dict[str, Any]) -> str:
    '''Constrain broad topic evidence to the headline and opening sentence.'''
    lead = re.split(r'(?<=[.!?])\s+', subject_article_lead(article), maxsplit=1)[0]
    return f'{subject_article_headline(article)} {lead}'.strip()


def crypto_story(article: dict[str, Any]) -> bool:
    '''Check the actual story for crypto or qualified asset evidence, independent of search metadata.'''
    story = _story_text(article)
    if _OBITUARY.search(subject_article_headline(article)):
        return False
    return bool(_CRYPTO.search(story) or _WALLET_SOFTWARE.search(story) or _assets(story) or (
        _QUALIFIED_PROJECT.search(story) and _ASSET_CONTEXT.search(story)
    ))


def specific_stock_topic(article: dict[str, Any]) -> str:
    '''Identify events for which a generic crypto illustration has little editorial value.'''
    story = _story_text(article)
    if university_research(subject_article_headline(article)):
        return 'research'
    if _WALLET_SOFTWARE.search(story) and _LEDGER_DEVICE.search(story):
        return 'wallet'
    if _WALLET_BREACH.search(story):
        if _LEDGER_DEVICE.search(story):
            return 'wallet'
        if crypto_story(article) or re.search(r'\bwallets?\b', story, re.I):
            return 'security'
    if _CORPORATE_EVENT.search(story):
        return 'corporate'
    if _TECHNICAL_EVENT.search(story):
        return 'technical'
    if _TOKENIZED_EQUITY.search(story):
        return 'tokenized_equity'
    return ''


def depicts_tokenized_equity(description: str) -> bool:
    '''Require a depiction of the instrument itself, independent of trailing search tags.'''
    caption = re.split(r'[,;|]', description, maxsplit=1)[0]
    return bool(_TOKENIZED_EQUITY.search(caption) and _DEPICTION.search(caption))


def _named_assets(text: str, *, article: bool = False) -> set[str]:
    '''Resolve ambiguous project labels only when the surrounding text establishes their crypto sense.'''
    text = _TRADING_PAIR.sub(lambda pair: pair[1].upper() + ' token', text)
    assets = _assets(re.sub(r'\bbitcoins\b', 'bitcoin', text, flags=re.I))
    if not article and _RIPPLE_COIN.search(text):
        assets.add('xrp')
    qualified = _CRYPTO.search(text) or _PROJECT_DEPICTION.search(text) or (assets and _ASSET_COMPARISON.search(text))
    for mark in _PROJECT_MARK.finditer(text):
        name = mark[1].lower()
        assets.add(_PROJECT_NAMES.get(name, name))
    if qualified or (article and _ASSET_CONTEXT.search(text)):
        for match in _QUALIFIED_PROJECT.finditer(text):
            name = match[0].lower()
            assets.add(_PROJECT_NAMES.get(name, name))
    return assets


def primary_story_assets(article: dict[str, Any]) -> set[str]:
    '''Prefer the main reported asset, retaining support for lead-only or qualified project names.'''
    headline = subject_article_headline(article)
    primary = primary_article_assets(article)
    if _QUALIFIED_PROJECT.search(headline):
        focus = _SECONDARY_CONTEXT.split(headline, maxsplit=1)[0]
        if _ASSET_COMPARISON.search(headline):
            return primary | _named_assets(headline, article=True)
        if focused := _named_assets(focus, article=True):
            return focused
    return primary or _named_assets(headline, article=True) or _named_assets(_story_text(article), article=True)


def asset_family(assets: set[str]) -> set[str]:
    '''Group liquid staking tokens with ETH for illustrations only, never for chart data.'''
    return {'ethereum' if asset in _STAKED_ETH else asset for asset in assets}


def depicted_assets(description: str) -> set[str]:
    '''Prefer the foreground subject over background objects and trailing keyword tags.'''
    first = _SUBJECT_BREAK.split(description, maxsplit=1)[0]
    assets = _named_assets(first)
    if assets:
        return assets
    if _CRYPTO.search(description) or _PROJECT_DEPICTION.search(description):
        if name := re.fullmatch(r'solana|sol|cardano|ada|polkadot|avax', first.strip().lower()):
            return {_PROJECT_NAMES.get(name[0], name[0])}
    # Some tag lists begin with a neutral object, e.g. "coin, bitcoin, ethereum".
    for tag in re.split(r'[,;|]', description)[1:]:
        if assets := _named_assets(tag):
            return assets
    return _named_assets(description)


def conflicting_asset(expected: set[str], description: str, photo_description: str = '') -> set[str]:
    '''Either provider copy or the public alt can contradict the story. Neither can erase a conflict.'''
    if not expected:
        return set()
    families = asset_family(expected)
    for text in (description, photo_description):
        if not text:
            continue
        depicted = depicted_assets(text)
        if depicted and families.isdisjoint(asset_family(depicted)):
            return depicted
        # A competing coin in an unlabelled tag list still makes the crop uncertain.
        # The description parser has already discarded credits and explicit SEO fields.
        if other := asset_family(_named_assets(text)) - families:
            return other
    return set()


def ambiguous_asset_scene(expected: set[str], description: str, *, market: bool) -> bool:
    '''Require a focused asset for collections and trading displays, independent of search tags.'''
    if not expected:
        return False
    families = asset_family(expected)
    screen = _DISPLAY.search(description)
    for clause in _SUBJECT_BREAK.split(description):
        display = _TRADING_UI.search(clause) or (screen and re.search(r'\bexchanges?\b', clause, re.I))
        collection = _PLURAL_ASSET.search(clause)
        # A stack of ETH coins is focused. ETH among assorted crypto is not.
        if len(families) == 1 and (collection or _CRYPTO_NOUN.search(clause)) and _MIXED_ASSETS.search(clause):
            return True
        if not display and not collection:
            continue
        # A wallet transfer is not a trading story, even when the app mentions the right coin.
        if display and not market:
            return True
        if families.isdisjoint(asset_family(_named_assets(clause))):
            return True
    return False


def depicts_primary_asset(article: dict[str, Any], description: str) -> bool:
    '''Only the foreground subject can establish a direct asset match.'''
    return bool(primary_story_assets(article) & depicted_assets(description))


def primary_market_graphic(description: str) -> bool:
    '''Allow a secondary, unlabeled background chart behind a foreground coin.'''
    if _TRADING_PAIR.search(description):
        return True
    chart = _ASSET_CHART.search(description)
    return bool(chart and (_DATA_GRAPHIC.search(description) or
                           not _FOREGROUND_COIN.search(description[:chart.start()])))


def misleading_asset_chart(article: dict[str, Any], description: str) -> bool:
    '''Reject unverifiable stock price readouts and charts depicting a different instrument.'''
    # A provider caption cannot establish that a photographed quote is current.
    # Unpriced illustrative charts still pass through instrument checks below.
    screen = _DISPLAY.search(description)
    quotes = _QUOTES.search(description)
    if (screen and quotes) or (
        _QUOTED_VALUE.search(description) and (quotes or screen or _ASSET_CHART.search(description))
    ):
        return True
    pairs = list(_TRADING_PAIR.finditer(description))
    if not pairs and not _ASSET_CHART.search(description):
        return False
    story_assets = primary_story_assets(article)
    # A generic chart caption can hide a different trading pair on screen.
    # Require the instrument in the caption itself, not just a trailing tag.
    if not pairs and primary_market_graphic(description) and (story_assets or screen):
        caption = re.split(r'[,;.!?#|]', description, maxsplit=1)[0]
        if story_assets.isdisjoint(_named_assets(caption)):
            return True
    for pair in pairs:
        base = _named_assets(f'{pair[1].upper()} price', article=True)
        if base and story_assets:
            if base.isdisjoint(story_assets):
                return True
        elif not re.search(rf'\b{re.escape(pair[1])}\b', _story_text(article), re.I):
            return True
    # Only the base remains for subsequent chart-label checks. Otherwise
    # "ETH/USDT price chart" could be read as a second, independent USDT graph.
    description = _TRADING_PAIR.sub(r'\1', description)
    image_assets = _named_assets(description)
    if story_assets and image_assets and not story_assets & image_assets:
        return True
    # A foreground coin does not make another instrument's data representative.
    for match in _ASSET_ON_CHART.finditer(description):
        chart_assets = _named_assets(f'{match[1]} price', article=True)
        if story_assets and chart_assets and story_assets.isdisjoint(chart_assets):
            return True
    # A caption naming AAPL or EUR/USD describes a particular instrument. A
    # general market story does not turn that screenshot into an unlabeled chart.
    for match in _LABELED_CHART.finditer(description):
        label = match[1] or match[2]
        if label.lower() in {'stock', 'price', 'trading', 'market', 'financial', 'candlestick'}:
            continue
        label_assets = _named_assets(f'{label} price', article=True)
        if label_assets and story_assets:
            if not label_assets & story_assets:
                return True
        elif not re.search(rf'\b{re.escape(label)}\b', _story_text(article), re.I):
            return True
    return False


def _domain(text: str) -> bool:
    '''Recognize an unambiguous crypto topic or named asset in depicted subject text.'''
    return bool(_CRYPTO.search(text) or _named_assets(text))


def crypto_image_match(article: dict[str, Any], description: str, *, creator_name: str = '') -> bool:
    '''Accept concrete crypto illustrations as substitutes; guard asset-specific market data.'''
    if not crypto_story(article):
        return False
    text = descriptive_text(description, creator_name=creator_name)
    if not text or depicts_wild_bird(text):
        return False
    if misleading_asset_chart(article, text) or conflicting_asset(primary_story_assets(article), text):
        return False

    # A tag on a photo of a different subject cannot turn it into a crypto illustration.
    first = re.split(r'[,;.!?#|]', text, maxsplit=1)[0].strip()
    if _domain(first):
        # Tie the object to the domain in the caption. A crypto conference mentioned
        # in the background cannot qualify a photo of some other company's logo.
        for visual in _DEPICTION.finditer(first):
            nearby = first[:visual.start()].split()[-2:] + [visual[0]] + first[visual.end():].split()[:2]
            if _domain(' '.join(nearby)):
                return True
        if _ASSET_CHART.search(first) or _TRADING_PAIR.search(first):
            return True
        if any(_domain(match[1] or match[2]) for match in _PHYSICAL_ASSET.finditer(first)):
            return True
        bare_subject = _BASIC_SUBJECT.fullmatch(first)
        return bool(bare_subject and _domain(bare_subject[1]))
    # Some providers put the object first and its asset in a separate tag.
    return bool(_NEUTRAL_OBJECT.fullmatch(first) and _domain(text))
