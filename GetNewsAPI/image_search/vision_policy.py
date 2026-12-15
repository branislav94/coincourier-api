"""Conservative article and image subject checks for the Vision pilot."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .subject import subject_article_headline, subject_article_lead
from .topic_relevance import crypto_story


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


def build_stock_vision_rule(article: dict[str, Any]) -> Callable[[tuple[tuple[str, float], ...]], str | None] | None:
    '''Choose a conservative pixel-label check for an eligible strict or rescue stock candidate.'''
    topic = classify_vision_topic(article)
    is_crypto = crypto_story(article)
    if topic == 'mixed_topic' or (topic is None and not is_crypto):
        return None

    story = _words(f'{subject_article_headline(article)} {subject_article_lead(article)}')
    if _OTHER_STOCK_TOPIC.search(story) or _BOTANICAL_TOPIC.search(story) or _VINYL_TOPIC.search(story):
        return None

    # Outside crypto stories retain only the specific conflict supported by the pilot.
    pilot_rule = build_vision_conflict_rule(topic) if topic is not None and not is_crypto else None
    fox_logo_story = 'metamask' in story.split()

    def evaluate(labels: tuple[tuple[str, float], ...]) -> str | None:
        '''Abstain on plausible crypto illustrations and uncertain or generic labels.'''
        normalized = tuple((_words(label), score) for label, score in labels)
        if any(label in _STOCK_COUNTEREVIDENCE and score >= 0.70 for label, score in normalized):
            return None
        if pilot_rule is not None:
            return pilot_rule(labels)
        for reason, conflicts in _STOCK_CONFLICTS.items():
            if reason == 'wildlife_fox' and fox_logo_story:
                continue
            if any(label in conflicts and score >= 0.90 for label, score in normalized):
                return reason
        return None

    return evaluate
