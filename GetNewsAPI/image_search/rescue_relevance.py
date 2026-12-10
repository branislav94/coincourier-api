"""Affirmative subject evidence for emergency stock selection."""
from __future__ import annotations

import re
from typing import Any

from .context import GENERIC_CONCEPTS, STRONG_CRYPTO_CONTEXT, SUPPORTING_CONTEXT
from .models import ImageCandidate
from .queries import MARKET_TERMS
from .subject import _assets, _visible_text, subject_article_headline, subject_article_lead


_CREDIT = re.compile(
    r"©|\b(?:(?:photo(?:graph(?:y)?)?|image|illustration) (?:by|courtesy of)\b|"
    r"(?:credit|attribution|artist|photographer|creator|copyright|source)\s*:)",
    re.I,
)
_NAME_PAIR = re.compile(r"(?=\b([A-Z][a-z]+)\s+([A-Z][a-z]+)\b)")
_COMPOUND_NAME = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b")
_NON_NAME_WORDS = GENERIC_CONCEPTS | STRONG_CRYPTO_CONTEXT | SUPPORTING_CONTEXT | MARKET_TERMS | {
    "about", "amid", "below", "buy", "buying", "chart", "cold", "drop", "drops", "farmers", "for",
    "from", "graph", "hardware", "market", "markets", "of", "photo", "post", "price", "purchase",
    "quantum", "selloff", "signature", "storage", "support", "the", "trading", "wallet", "warnings",
}
_TRADING_CHART = re.compile(r"\b(?:candlestick|financial|price|stock|trading|market) (?:charts?|graphs?)\b", re.I)
_MARKET_EVENT = re.compile(
    r"\b(?:sell[ -]?offs?|liquidations?|trading (?:volume|activity)|"
    r"prices? (?:falls?|drops?|rises?|declines?|rebounds?|steadies)|(?:stocks?|shares?) (?:fall|drop|rise)s?)\b"
    r"|\b(?:fell|falls?|drop(?:ped|s)?|declines?|declined|rose|rises?|traded|trades?) "
    r"(?:by |to |below |above |near )?\$\s*\d",
    re.I,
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


def _shares_named_subject(story: str, description: str) -> bool:
    for first, second in _NAME_PAIR.findall(story):
        if first.lower() in _NON_NAME_WORDS or second.lower() in _NON_NAME_WORDS:
            continue
        if re.search(rf"\b{re.escape(first)}\s+{re.escape(second)}\b", description, re.I):
            return True
    return any(
        re.search(rf"\b{re.escape(name)}\b", description, re.I)
        for name in _COMPOUND_NAME.findall(story)
    )


def rescue_relevance_reason(candidate: ImageCandidate, article: dict[str, Any]) -> str:
    """Return a bounded skip reason when provider text supplies no visual connection."""
    description = _CREDIT.split(_visible_text(candidate.subject_text, limit=1200), maxsplit=1)[0]
    creator = _visible_text(candidate.creator_name, limit=200)
    if creator:
        description = re.sub(rf"(?<!\w){re.escape(creator)}(?!\w)", " ", description, flags=re.I)
    if not re.search(r"\w", description):
        return "relevance_no_description"

    story = f"{subject_article_headline(article)} {subject_article_lead(article)}"
    if _assets(story) & _assets(description) or _shares_named_subject(story, description):
        return ""
    if _TRADING_CHART.search(description) and _MARKET_EVENT.search(story):
        return ""
    if _MINING.search(story) and _ELECTRICITY.search(story) and (
        _GRID_STRUCTURE.search(description) or (_PYLON.search(description) and _ELECTRICITY.search(description))
    ):
        return ""
    if _FARMERS_MARKET.search(story) and _FARMERS_MARKET.search(description):
        return ""
    if _WALLET_STORY.search(story) and _WALLET_DEVICE.search(description):
        return ""
    return "relevance_no_subject_match"
