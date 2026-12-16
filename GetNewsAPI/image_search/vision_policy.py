"""Conservative article and image subject checks for the Vision pilot."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .subject import subject_article_headline, subject_article_lead
from .topic_relevance import asset_family, crypto_story, primary_story_assets


_Labels = tuple[tuple[str, float], ...]
# Use exact names and unambiguous aliases. A bare "sol" or "ada" can denote other subjects.
_ASSET_LABELS = {
    'bitcoin': 'bitcoin', 'btc': 'bitcoin', 'bitcoin cash': 'bitcoin cash', 'bch': 'bitcoin cash',
    'ethereum': 'ethereum', 'eth': 'ethereum',
    'solana': 'solana', 'xrp': 'xrp', 'litecoin': 'litecoin', 'dogecoin': 'dogecoin',
    'cardano': 'cardano', 'lseth': 'lseth', 'steth': 'steth', 'wsteth': 'wsteth', 'cbeth': 'cbeth',
}
_HARDWARE_TOPIC = re.compile(
    r'\b(?:coldcard|hardware wallets?|recovery seeds?|seed phrases?|wallet seeds?)\b'
)
_FINANCIAL_TOPIC = re.compile(
    r'\b(?:etfs?|exchange traded funds?|fund (?:flows?|inflows?|outflows?)|'
    r'market cap(?:italization)?|financial (?:records?|markets?)|'
    r'(?:bitcoin|crypto|stock|share|bond|market) (?:prices?|funds?|inflows?|outflows?)|'
    r'earnings|trading volumes?|assets under management)\b'
)
_RECORD = re.compile(r'\brecords?\b')
_BOTANICAL_TOPIC = re.compile(
    r'\b(?:dandelions?|botan(?:y|ical)|wildflowers?|flowers?|plants? seeds?|'
    r'seed dispersal|pollen|germinat(?:e|ion)|seedlings?)\b'
)
_VINYL_TOPIC = re.compile(
    r'\b(?:vinyl|record players?|turntables?|phonographs?|albums?|record labels?)\b'
)

_BOTANICAL_LABELS = frozenset({
    'dandelion', 'dandelion seed', 'dandelion seeds', 'wildflower', 'flower bouquet',
    'cut flowers', 'flower petal', 'flower petals',
})
_HARDWARE_LABELS = frozenset({
    'usb', 'usb device', 'usb flash drive', 'usb drive', 'flash drive', 'usb hardware',
    'computer hardware', 'electronic device', 'electronics', 'electronic component',
    'printed circuit board', 'hardware wallet', 'metal seed backup plate', 'seed backup plate',
})
_VINYL_LABELS = frozenset({'vinyl record', 'vinyl records', 'record player', 'turntable', 'phonograph'})
_FINANCIAL_LABELS = frozenset({
    'market chart', 'stock chart', 'stock market', 'financial chart', 'financial document',
    'financial statement', 'financial report', 'line chart', 'bar chart', 'candlestick chart',
    'chart', 'graph', 'spreadsheet',
})

# The wider stock check uses exact visual labels, independent of provider descriptions.
_STOCK_CONFLICTS = {
    'wildlife_bird': frozenset({
        'bird', 'wild bird', 'curlew', 'eurasian curlew', 'long billed curlew',
        'shorebird', 'wading bird',
    }),
    'wildlife_fox': frozenset({'fox', 'red fox', 'arctic fox'}),
    'produce_market': frozenset({
        'produce market', 'vegetable market', 'farmers market', 'farmer s market',
        'fruit stand', 'vegetable stall', 'eggplant',
    }),
    'botanical_subject': _BOTANICAL_LABELS,
    'vinyl_record_subject': _VINYL_LABELS,
}
_STOCK_COUNTEREVIDENCE = _HARDWARE_LABELS | _FINANCIAL_LABELS | {
    'cryptocurrency', 'crypto', 'bitcoin', 'ethereum', 'xrp', 'blockchain', 'digital currency',
    'coin', 'coins', 'currency', 'money', 'finance', 'cash', 'trading screen', 'wallet',
    'computer', 'mobile phone', 'smartphone', 'circuit board', 'logo', 'emblem', 'icon', 'mascot',
}
_OTHER_STOCK_TOPIC = re.compile(
    r'\b(?:birds?|curlews?|shorebirds?|eagles?|herons?|owls?|sparrows?|avian|wildlife|fox(?:es)?|'
    r'farmers?(?: s)? markets?|agricultur(?:e|al)|farmland|(?:fresh|farm) produce|fruits?|vegetables?|eggplants?|'
    r'(?:produce|food) (?:markets?|stands?|stalls?))\b'
)


def _words(text: str) -> str:
    return ' '.join(re.findall(r'[a-z0-9]+', text.casefold()))


def classify_vision_topic(article: dict[str, Any]) -> str | None:
    """Identify a supported context using the visible headline and lead."""
    headline = _words(subject_article_headline(article))
    lead = _words(subject_article_lead(article))
    text = f'{headline} {lead}'
    hardware = bool(_HARDWARE_TOPIC.search(text))
    financial_record = any(_FINANCIAL_TOPIC.search(part) and _RECORD.search(part) for part in (headline, lead))
    if hardware and (_BOTANICAL_TOPIC.search(text) or financial_record):
        return 'mixed_topic'
    if financial_record and _VINYL_TOPIC.search(text):
        return 'mixed_topic'
    if hardware:
        return 'hardware_wallet'
    if financial_record:
        return 'financial_record'
    return None


def build_vision_conflict_rule(topic: str) -> Callable[[tuple[tuple[str, float], ...]], str | None]:
    """Return a conflict only for a specific label without plausible counterevidence."""
    conflicting, plausible, reason = {
        'hardware_wallet': (_BOTANICAL_LABELS, _HARDWARE_LABELS, 'botanical_subject'),
        'financial_record': (_VINYL_LABELS, _FINANCIAL_LABELS, 'vinyl_record_subject'),
    }[topic]

    def evaluate(labels: tuple[tuple[str, float], ...]) -> str | None:
        normalized = tuple((_words(label), score) for label, score in labels)
        if any(label in plausible and score >= 0.70 for label, score in normalized):
            return None
        if any(label in conflicting and score >= 0.90 for label, score in normalized):
            return reason
        return None

    return evaluate


@dataclass(frozen=True)
class StockVisionRule:
    '''Retain the conflict-only callback while exposing the evidence behind each stock decision.'''

    assess: Callable[[_Labels], tuple[str | None, str]]

    def __call__(self, labels: _Labels) -> str | None:
        '''Return only a supported contradiction to callers checking eligibility.'''
        return self.assess(labels)[0]


def build_stock_vision_rule(article: dict[str, Any]) -> StockVisionRule | None:
    '''Choose a conservative pixel-label check for an eligible strict or rescue stock candidate.'''
    subject = {'title': subject_article_headline(article), 'lead': subject_article_lead(article)}
    topic = classify_vision_topic(subject)
    is_crypto = crypto_story(subject)
    if topic == 'mixed_topic' or (topic is None and not is_crypto):
        return None

    story = _words(' '.join(subject.values()))
    if _OTHER_STOCK_TOPIC.search(story) or _BOTANICAL_TOPIC.search(story) or _VINYL_TOPIC.search(story):
        return None

    # Outside crypto stories retain only the specific conflict supported by the pilot.
    pilot_rule = build_vision_conflict_rule(topic) if topic is not None and not is_crypto else None
    fox_logo_story = 'metamask' in story.split()
    expected = asset_family(primary_story_assets(subject)) if is_crypto else set()

    def evaluate(labels: _Labels) -> tuple[str | None, str]:
        '''Generic finance labels can veto a wildlife conflict but cannot resolve a wrong asset.'''
        if not labels:
            return None, 'no_usable_labels'
        normalized = tuple((_words(label), score) for label, score in labels)
        named = [
            (asset, score) for label, score in normalized
            if (asset := _ASSET_LABELS.get(re.sub(r' (?:coin|logo|symbol|token)$', '', label)))
        ]
        visible = asset_family({asset for asset, score in named if score >= 0.70})
        if visible:
            if len(visible) > 1:
                return None, 'mixed_assets'
            if len(expected) != 1:
                return None, 'ambiguous_subject'
            if expected & visible:
                return None, 'matching_asset'
            if any(score >= 0.90 for _, score in named):
                return 'asset_mismatch', 'single_asset_conflict'
            return None, 'below_threshold'
        if any(label in _STOCK_COUNTEREVIDENCE and score >= 0.70 for label, score in normalized):
            return None, 'counterevidence'
        if pilot_rule is not None:
            return pilot_rule(labels), 'pilot_rule'
        weak = bool(named)
        for reason, conflicts in _STOCK_CONFLICTS.items():
            if reason == 'wildlife_fox' and fox_logo_story:
                continue
            for label, score in normalized:
                if label in conflicts:
                    if score >= 0.90:
                        return reason, 'subject_conflict'
                    weak = True
        return None, 'below_threshold' if weak else 'no_matching_rule'

    return StockVisionRule(evaluate)
