'''Recognize crypto illustrations that can stand in for a more specific stock photo.'''
from __future__ import annotations

import re
from typing import Any

from .subject import (
    _assets, _visible_text, depicts_wild_bird, primary_article_assets, subject_article_headline, subject_article_lead,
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
_QUALIFIED_PROJECT = re.compile(r'\b(?:Solana|SOL|Cardano|ADA|Avalanche|AVAX|Polkadot|DOT)\b')
_PROJECT_NAMES = {'sol': 'solana', 'ada': 'cardano', 'avax': 'avalanche', 'dot': 'polkadot'}
_ASSET_CONTEXT = re.compile(
    r'\b(?:tokens?|validators?|staking|airdrops?|mint(?:s|ing)?|mainnet|prices?|'
    r'network upgrade|liquidations?|selloffs?|traders?|trad(?:es?|ing)|rall(?:y|ies))\b|\$\d', re.I,
)
_PROJECT_DEPICTION = re.compile(r'\b(?:coins?|tokens?|staking|mainnet|on[ -]chain)\b', re.I)
_VISUAL_NOUN = (
    r'(?:coins?|tokens?|logos?|emblems?|symbols?|illustrations?|diagrams?|networks?|'
    r'wallets?|ledgers?|miners?|mining(?: rigs?| hardware| farms?)?|trading (?:screens?|charts?)|'
    r'price charts?|atms?|balances?|exchanges?)'
)
_DEPICTION = re.compile(rf'\b{_VISUAL_NOUN}\b', re.I)
_ASSET_CHART = re.compile(
    r'\b(?:charts?|graphs?|candlesticks?|tickers?|trading (?:screens?|pairs?)|'
    r'(?:up(?:ward)?|down(?:ward)?|ascending|descending) arrows?)\b|\b\w{2,12}/\w{2,12}\b',
    re.I,
)
_LABELED_CHART = re.compile(
    r'\b([A-Z]{2,8})/[A-Z]{2,8}\b|\b([A-Z]{2,8}) (?=(?i:(?:(?:stock|price|trading) )*(?:chart|graph)))'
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
    return bool(_CRYPTO.search(story) or _assets(story) or (
        _QUALIFIED_PROJECT.search(story) and _ASSET_CONTEXT.search(story)
    ))


def _named_assets(text: str, *, article: bool = False) -> set[str]:
    '''Resolve ambiguous project labels only when the surrounding text establishes their crypto sense.'''
    assets = _assets(re.sub(r'\bbitcoins\b', 'bitcoin', text, flags=re.I))
    qualified = _CRYPTO.search(text) or _PROJECT_DEPICTION.search(text)
    if qualified or (article and _ASSET_CONTEXT.search(text)):
        for match in _QUALIFIED_PROJECT.finditer(text):
            name = match[0].lower()
            assets.add(_PROJECT_NAMES.get(name, name))
    return assets


def _primary_assets(article: dict[str, Any]) -> set[str]:
    '''Prefer the main reported asset, retaining support for lead-only or qualified project names.'''
    return primary_article_assets(article) or _named_assets(subject_article_headline(article), article=True) or _named_assets(
        _story_text(article), article=True
    )


def depicts_primary_asset(article: dict[str, Any], description: str) -> bool:
    '''Distinguish an illustration of the reported asset from one of a different cryptocurrency.'''
    return bool(_primary_assets(article) & _named_assets(description))


def misleading_asset_chart(article: dict[str, Any], description: str) -> bool:
    '''Detect a different named asset on a chart, pair or directional graphic.'''
    if not _ASSET_CHART.search(description):
        return False
    story_assets = _primary_assets(article)
    image_assets = _named_assets(description)
    if story_assets and image_assets and not story_assets & image_assets:
        return True
    # A caption naming AAPL or EUR/USD describes a particular instrument. A
    # general market story does not turn that screenshot into an unlabeled chart.
    for match in _LABELED_CHART.finditer(description):
        label = match[1] or match[2]
        if label.lower() in {'stock', 'price', 'trading', 'market', 'financial', 'candlestick'}:
            continue
        label_assets = _named_assets(label)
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
    if misleading_asset_chart(article, text):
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
        if _ASSET_CHART.search(first):
            return True
        if any(_domain(match[1] or match[2]) for match in _PHYSICAL_ASSET.finditer(first)):
            return True
        bare_subject = _BASIC_SUBJECT.fullmatch(first)
        return bool(bare_subject and _domain(bare_subject[1]))
    # Some providers put the object first and its asset in a separate tag.
    return bool(_NEUTRAL_OBJECT.fullmatch(first) and _domain(text))
