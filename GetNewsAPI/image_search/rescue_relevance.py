"""Affirmative subject evidence for emergency stock selection."""
from __future__ import annotations

import re
from typing import Any

from .context import GENERIC_CONCEPTS, STRONG_CRYPTO_CONTEXT, SUPPORTING_CONTEXT
from .models import ImageCandidate
from .queries import ETH_ZURICH, MARKET_TERMS
from .subject import depicts_wild_bird, subject_article_headline, subject_article_lead
from .topic_relevance import (
    ambiguous_asset_scene, conflicting_asset, crypto_image_match, crypto_story, depicted_assets,
    depicts_primary_asset, depicts_tokenized_equity,
    descriptive_text, misleading_asset_chart, primary_market_graphic, primary_story_assets, specific_stock_topic,
)


_NAME_PAIR = re.compile(r"(?=\b([A-Z][a-z]+)\s+([A-Z][a-z]+)\b)")
_NAME_WORD = re.compile(r"\b[A-Z][A-Za-z]+\b")
_PHOTO_SLUG = re.compile(
    r'https://(?:www\.)?(?:pixabay\.com/(?:[a-z]{2}/)?photos|pexels\.com/photo)/'
    r'([a-z0-9-]{1,250})-\d+/?(?:[?#].*)?', re.I,
)
_LOCATION_MENTION = re.compile(
    r"\b(?i:in|near|outside|around|at) (?:(?i:the) )?[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+)*\b",
)
_DEPICTION = r"(?:emblem|headshot|logo|portrait|seal|signage)"
_NAMED_SCENE = r"(?:addressing|building|headquarters|offices?|posing|speaking)"
_NON_NAME_WORDS = GENERIC_CONCEPTS | STRONG_CRYPTO_CONTEXT | SUPPORTING_CONTEXT | MARKET_TERMS | {
    "about", "amid", "below", "buy", "buying", "chart", "cold", "drop", "drops", "farmers", "for",
    "from", "graph", "hardware", "market", "markets", "of", "photo", "post", "price", "purchase",
    "quantum", "selloff", "signature", "storage", "support", "the", "trading", "wallet", "warnings",
}
_TRADING_CHART = re.compile(r"\b(?:candlestick|financial|price|stock|trading|market) (?:charts?|graphs?)\b", re.I)
# Unlabeled illustrations can only represent the broader market.
_GENERIC_CHART_WORDS = frozenset(
    'a an the of on and with in at showing displayed display screen screens monitor laptop '
    'red green blue black white lines candles candlestick candlesticks bars price stock market '
    'financial trading chart charts graph graphs generic unlabeled screenshot digital'.split()
)
_MARKET_EVENT = re.compile(
    r"\b(?:sell[ -]?offs?|liquidations?|trading (?:volume|activity)|"
    r"prices? (?:falls?|drops?|rises?|declines?|rebounds?|steadies)|(?:stocks?|shares?) (?:fall|drop|rise)s?)\b"
    r"|\b(?:fell|falls?|drop(?:ped|s)?|declines?|declined|rose|rises?|traded|trades?) "
    r"(?:by |to |below |above |near )?\$\s*\d",
    re.I,
)
_MARKET_ANALYSIS = re.compile(
    r'\b(?:price (?:outlooks?|forecasts?|targets?|predictions?|analysis)|technical analysis|'
    r'(?:trading|market) (?:outlooks?|forecasts?|analysis|trends?|updates?)|'
    r'price (?:action|movement|jumps?|surges?|rallies|slips?|slumps?)|rall(?:y|ies)|'
    r'(?:out|under)performs?|trad(?:es|ing) against|(?:support|resistance) levels?)\b|'
    r'\b(?:jumps?|surges?|slides?|slips?|drops?|falls?|gains?|rises?|down|up)\s+\d+(?:\.\d+)?%|'
    r'\b(?:hits?|breaks?|crosses?|reclaims?|tops?|reaches?|tests?)\s+(?:above |below )?\$\s*\d', re.I,
)
_ATM = re.compile(r'\b(?:ATMs?|cash machines?|cash kiosks?)\b', re.I)
_AI_ILLUSTRATION = re.compile(
    r'\b(?:neural networks?|artificial intelligence|machine learning|large language models?)\b'
    r'.{0,35}\b(?:diagrams?|illustrations?|visuali[sz]ations?|models?)\b', re.I,
)
_WALLET_SECURITY = re.compile(
    r'\b(?:crypto(?:currency)?|digital|hardware) wallets?\b.{0,40}\b(?:locks?|padlocks?|shields?|security)\b'
    r'|\b(?:locks?|padlocks?|shields?)\b.{0,40}\b(?:crypto(?:currency)?|digital|hardware) wallets?\b', re.I,
)
_GRID_STRUCTURE = re.compile(
    r"\b(?:power (?:grids?|lines?)|(?:electric(?:al)?|power|transmission) towers?|transmission pylons?|substations?)\b",
    re.I,
)
_ELECTRICITY = re.compile(
    r"\b(?:electricity|electrical|electric power|energy supply|high[ -]voltage|power (?:grids?|lines?))\b", re.I,
)
_PYLON = re.compile(r"\bpylons?\b", re.I)
_MINING = re.compile(r"\b(?:mining|mines?|miners?)\b", re.I)
_FARMERS_MARKET = re.compile(r"\bfarmer(?:s['’]?|['’]s)?\s+markets?\b", re.I)
_WALLET_DEVICE = re.compile(r"\bhardware wallets?\b", re.I)
_WALLET_STORY = re.compile(r"\b(?:hardware wallets?|cold wallets?|cold[ -]storage)\b", re.I)
_TECHNICAL_ILLUSTRATION = re.compile(
    r'\b(?:blockchain (?:network )?diagrams?|cryptographic (?:keys?|signatures?)|'
    r'(?:digital signature|public key|encryption) (?:diagram|illustration))\b', re.I,
)
_GENERIC_SCENE = re.compile(
    r'\b(?:hand[ -]?shakes?|shaking hands|people in (?:a |an )?(?:meeting|office)|'
    r'(?:man|woman|people|traders?) (?:drinking|watching|looking at))\b', re.I,
)
_MEDICAL = re.compile(
    r'\b(?:pills?|syringes?|vaccines?|medications?|medicines?|medical|health[ -]?care|'
    r'hospitals?|pharmac(?:y|ies|euticals?)|stethoscopes?)\b', re.I,
)
_COUNTRYSIDE = re.compile(
    r'\b(?:countryside|(?:rural|pastoral|scenic) (?:scenes?|landscapes?)|meadows?|pastures?)\b', re.I,
)
_FRAUD = re.compile(r'\b(?:fraud(?:ulent)?|scams?|ponzi|(?:investment|pyramid) schemes?)\b', re.I)


def _shares_named_subject(story: str, description: str) -> bool:
    story = _LOCATION_MENTION.sub(" ", story)
    names = set(_NAME_WORD.findall(story))
    names.update(f"{first} {second}" for first, second in _NAME_PAIR.findall(story))
    for name in names:
        if any(word.lower() in _NON_NAME_WORDS for word in name.split()):
            continue
        entity = rf"\b{re.escape(name)}\b"
        if re.search(
            rf"\b{_DEPICTION} of (?:the )?{entity}"
            rf"|{entity}(?:['’]s)? {_DEPICTION}\b"
            rf"|(?:^|[,;]\s*)(?:the )?{entity}(?:['’]s)? {_NAMED_SCENE}\b",
            description, re.I,
        ):
            return True
    return False


def rescue_relevance_match(candidate: ImageCandidate, article: dict[str, Any]) -> str:
    '''Classify provider evidence as direct, thematic, or a bounded rejection reason.'''
    description = descriptive_text(candidate.subject_text, creator_name=candidate.creator_name)
    headline, lead = subject_article_headline(article), subject_article_lead(article)
    story = f'{headline} {lead}'
    public = descriptive_text(candidate.photo_description, creator_name=candidate.creator_name)
    expected = primary_story_assets(article)
    evidence = {description, public}
    # A page slug may expose an omitted subject, never establish a positive match.
    if candidate.provider in {'pixabay', 'pexels'}:
        slug = _PHOTO_SLUG.fullmatch(candidate.source_page_url or '')
        if slug:
            evidence.add(slug[1].replace('-', ' '))

    event = specific_stock_topic(article)
    # Check both provider copy and public alt before any direct-match shortcut.
    # An asset mention in a headline does not justify unrelated market data.
    focus = headline or lead
    market_event = _MARKET_EVENT.search(focus)
    market = bool(market_event or _MARKET_ANALYSIS.search(focus))
    unnamed_fraud = not expected and _FRAUD.search(story)
    for text in evidence - {''}:
        if conflicting_asset(expected, text) or (unnamed_fraud and depicted_assets(text)):
            return 'relevance_no_subject_match'
        if any(scene.search(text) and not scene.search(story) for scene in (_MEDICAL, _COUNTRYSIDE)):
            return 'relevance_no_subject_match'
        if ambiguous_asset_scene(expected, text, market=market):
            return 'relevance_no_subject_match'
        if event == 'research' and depicted_assets(text):
            return 'relevance_no_subject_match'
        if misleading_asset_chart(article, text) or (not market and primary_market_graphic(text)):
            return 'relevance_no_subject_match'
        if _ATM.search(text) and not (_ATM.search(story) or re.search(r'\badoption\b', focus, re.I)):
            return 'relevance_no_subject_match'
        if depicts_wild_bird(text) and not depicts_wild_bird(story):
            return 'relevance_no_subject_match'
        if _GENERIC_SCENE.search(text) and not _GENERIC_SCENE.search(story):
            return 'relevance_no_subject_match'
    # Missing text permits another delivery. Check the alt and slug first so
    # an empty caption cannot conceal conflicting evidence from the group.
    if not re.search(r'\w', description):
        return 'relevance_no_description'
    if event == 'research':
        if ETH_ZURICH.search(description) and re.search(r'\b(?:campus|building|logo|university)\b', description, re.I):
            return 'direct'
        return 'thematic' if _AI_ILLUSTRATION.search(description) else 'relevance_no_subject_match'
    if event in {'wallet', 'security'} and _WALLET_SECURITY.search(description):
        return 'thematic'
    topic_match = crypto_image_match(article, description)
    if topic_match and depicts_primary_asset(article, description):
        return 'direct'
    if _shares_named_subject(ETH_ZURICH.sub(' ', f'{headline}. {lead}'), description):
        return 'direct'
    if event == 'tokenized_equity':
        return 'thematic' if depicts_tokenized_equity(description) else 'relevance_no_subject_match'
    generic_chart = _TRADING_CHART.search(description) and (
        set(re.findall(r'[\w]+', description.lower())) <= _GENERIC_CHART_WORDS
    )
    if generic_chart and market and (market_event or crypto_story(article)):
        return 'direct'
    if _MINING.search(story) and _ELECTRICITY.search(story) and (
        _GRID_STRUCTURE.search(description) or (_PYLON.search(description) and _ELECTRICITY.search(description))
    ):
        return 'direct'
    if _FARMERS_MARKET.search(story) and _FARMERS_MARKET.search(description):
        return 'direct'
    if (_WALLET_STORY.search(story) or event == 'wallet') and _WALLET_DEVICE.search(description):
        return 'direct'
    if event:
        if event == 'technical' and crypto_story(article) and _TECHNICAL_ILLUSTRATION.search(description):
            return 'thematic'
        return 'relevance_no_subject_match'
    return 'thematic' if topic_match else 'relevance_no_subject_match'


def rescue_relevance_reason(candidate: ImageCandidate, article: dict[str, Any]) -> str:
    '''Return an empty reason for either kind of usable illustration.'''
    match = rescue_relevance_match(candidate, article)
    return '' if match in {'direct', 'thematic'} else match
