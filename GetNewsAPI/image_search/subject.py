'''Assess clear subject conflicts using article and provider descriptions.'''
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from .context import ORDINARY_WORD_PROJECTS, PROJECT_ALIASES, STRONG_CRYPTO_CONTEXT, _plain_text
from .queries import ETH_ZURICH, MARKET_TERMS, normalize_terms


_ASSET_ALIASES = {
    'bitcoin': {'bitcoin', 'btc'},
    'bitcoin cash': {'bch'},
    'ethereum': {'ethereum', 'eth'},
    # Liquid staking tokens can share a thematic illustration with ETH,
    # but a price chart for one instrument must not stand in for another.
    'lseth': {'lseth'},
    'steth': {'steth'},
    'wsteth': {'wsteth'},
    'cbeth': {'cbeth'},
    'xrp': {'xrp'},
    'tether': {'usdt'},
    'usd coin': {'usdc'},
    'bnb': {'bnb'},
    'dogecoin': {'dogecoin', 'doge'},
    'litecoin': {'litecoin', 'ltc'},
    'monero': {'monero', 'xmr'},
    'zcash': {'zcash', 'zec'},
    'chainlink': {'chainlink'},
    'chainflip': {'chainflip'},
    'avalanche': {'avax'},
    'polygon': {'matic'},
    'stacks': {'stx'},
    'stellar': {'xlm'},
}
_AMBIGUOUS_ASSETS = {
    **PROJECT_ALIASES,
    'cyber': {'cyber'},
    'dash': {'dash'},
    'ethereum': {'ether'},
    'tether': {'tether'},
}
_KNOWN_ALIASES = frozenset().union(*_ASSET_ALIASES.values(), *_AMBIGUOUS_ASSETS.values())
_DISTINCT_ALIASES = frozenset().union(*_ASSET_ALIASES.values())
_ASSET_CUES = frozenset({'blockchain', 'coin', 'coins', 'cryptocurrency', 'crypto', 'ledger', 'protocol', 'token', 'tokens'})
_TAPROOT_PROTOCOL = re.compile(
    r'\b(?:pay[ -]to[ -]taproot|taproot[ -](?:address(?:es)?|keys?|outputs?|signatures?|transactions?|wallets?))\b',
    re.I,
)
_TAPROOT_USERS = re.compile(r'\btaproot users?\b', re.I)
_PAIR = re.compile(r'\b([a-z0-9]+)\s*/\s*([a-z0-9]+)\b', re.IGNORECASE)
_CASHTAG = re.compile(r'(?<!\w)\$([a-z][a-z0-9]{1,9})\b', re.IGNORECASE)
_TICKER = re.compile(r'(?<!\w)[A-Z][A-Z0-9]{1,9}(?!\w)')
_NAMED_ENTITY = re.compile(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b')
_CROSS_CHAIN = re.compile(r'\bcross[ -]chain\b', re.IGNORECASE)
_ASSET_COMPARISON = re.compile(
    r'\b(?:vs|versus|(?:out|under)perform\w*|compar(?:es?|ing|ed with|ed to)|relative to|trad(?:es|ing) against)\b',
    re.IGNORECASE,
)
_SECONDARY_CONTEXT = re.compile(r'\b(?:amid|against the backdrop of|following|despite)\b', re.IGNORECASE)
_SENTENCE_BREAK = re.compile(r'(?<!\bvs)[.!?]\s', re.IGNORECASE)
_MARKET_TERMS = frozenset({'futures', 'liquidation', 'liquidations', 'market', 'markets', 'trading'})
_FINANCIAL_MARKET_TERMS = _MARKET_TERMS | MARKET_TERMS | {'etfs', 'inflows', 'outflows', 'prices', 'selloff', 'rally'}
# An ETF can establish market context, but only other terms establish crypto context.
_CRYPTO_SUBJECT_TERMS = STRONG_CRYPTO_CONTEXT - {'etf'}
_PERCENTAGE_MOVE = re.compile(
    r'\b(?P<asset>[a-z0-9]+)(?:[’\']s)?(?: prices?)?\s+(?:(?:has|had|is|was)\s+)?'
    r'(?:fell|falls?|fallen|drop(?:ped|s)?|slid|declin(?:e|ed|es)|'
    r'rose|ris(?:e|en|es)|gain(?:ed|s)?|lost|los(?:e|es)|jump(?:ed|s)?|'
    r'surg(?:e|ed|es)|plung(?:e|ed|es)|slip(?:ped|s)?|climb(?:ed|s)?|up|down)'
    r'\s+(?:by\s+)?\d+(?:[.,]\d+)?\s*(?:%|percent\b)',
    re.I,
)
_RACING_WATERCRAFT = re.compile(r'\b(?:racing[ -]boats?|power[ -]?boats?|speed[ -]?boats?)\b', re.I)
_WATERCRAFT_CONNECTION = re.compile(
    r'\b(?:motor[ -]?boats?|boat races?|boat racing|boating|sailing|sailboats?|yachts?|regattas?|watercraft)\b',
    re.I,
)

_PERSON_INITIAL = re.compile(r'\b[A-Z]\.\s+(?=[A-Z][a-z])')
_NAME_PART = r"[A-Z][a-z]+(?:[’'-][A-Za-z]+)*"
_PERSON_NAME = rf'{_NAME_PART}(?:\s+{_NAME_PART}){{1,3}}'
_OBITUARY_HEADLINE = re.compile(r'\b(?:death|dies|died|dead at|pass(?:es|ed) away|obituary)\b', re.I)
_OBITUARY_PERSON = re.compile(
    rf"\b(?:(?i:death of)\s+({_PERSON_NAME})|({_PERSON_NAME})"
    r"(?:[’']s\s+(?i:death)|(?:, [^.!?]{1,100},)?\s+(?i:dies|(?:has )?died|passes away|passed away|is dead)))\b",
)
_COIN_DEPICTION = re.compile(r'\b(?:coins?|holding (?:an? )?(?:physical )?bitcoin)\b', re.I)
_PRODUCE = re.compile(r'\b(?:vegetables?|eggplants?|fruit|fruits|fresh produce)\b', re.I)
_MARKET_STALL = re.compile(r'\b(?:markets?|stalls?)\b', re.I)
_FOOD_MARKET = re.compile(
    r"\b(?:farmers?[’']?\s+markets?|(?:produce|grocery|food)\s+(?:markets?|stalls?|stands?))\b",
    re.I,
)
_FINANCIAL_MARKET = re.compile(
    r'\b(?:etfs?|(?:financial|stock|equity|bond|forex) markets?|(?:stock|equity|bond|index) futures)\b',
    re.I,
)

_FOX = re.compile(r'\bfox(?:es)?\b', re.I)
_FOX_ANIMAL = re.compile(r'\b(?:animals?|canines?|wildlife|fur|mammals?|habitats?|(?:arctic|red) fox(?:es)?)\b', re.I)
_FOX_GRAPHIC = re.compile(r'\b(?:logos?|mascots?|icons?)\b', re.I)
_BIRD_NOUN = r'(?:birds?|curlews?|sparrows?|robins?|herons?|gulls?|eagles?|owls?|finches|finch)'
_BIRD = re.compile(rf'\b{_BIRD_NOUN}\b', re.I)
_BIRD_GRAPHIC = re.compile(
    rf'\b(?:{_BIRD_NOUN} (?:logos?|emblems?|mascots?|icons?|engravings?)|'
    rf'(?:logos?|emblems?|mascots?|icons?|engravings?) (?:of|depicting) (?:an? |the )?{_BIRD_NOUN}|'
    rf'engraved {_BIRD_NOUN}|bird[’\']?s?[ -]eye)\b',
    re.I,
)
_PYLON = re.compile(r'\bpylons?\b', re.I)
_TRANSMISSION_TOWER = re.compile(
    r'\b(?:high[ -]voltage|transmission|power|electric(?:al|ity)?) towers?\b',
    re.I,
)
_ELECTRIC_INFRASTRUCTURE = re.compile(
    r'\b(?:electricity|electrical|electric power|electric(?:al)? grids?|'
    r'power (?:grids?|lines?|pylons?|transmission)|high[ -]voltage|transmission lines?|substations?|energy supply)\b',
    re.I,
)

# Only descriptions of concrete, unrelated subjects qualify. Words such as
# 'record', 'vault' and 'bridge' are insufficient on their own.
_LITERAL_SUBJECTS = {
    'religious_architecture': re.compile(r'\b(?:abbey|cloisters?|monaster(?:y|ies))\b'),
    'physical_bridge': re.compile(
        r'\b(?:footbridges?|(?:historic|pedestrian|suspension) bridges?'
        r'|bridges? .*\b(?:garden|park)|(?:garden|park) .*\bbridges?)\b'
    ),
    'record_player': re.compile(r'\b(?:record players?|turntables?|vinyl records?|vinyl .*\bmusic)\b'),
    'ammunition': re.compile(r'\b(?:ammunition|bullets? .*\bmagazines?|magazines? .*\bbullets?)\b'),
    'low_key_portrait': re.compile(r'\b(?:low key portraits?|portraits? .*\blow key)\b'),
    'laboratory': re.compile(r'\b(?:biochemistry|microscopes?|microscopy)\b'),
    'fruit': re.compile(r'\b(?:cherr(?:y|ies) .*\b(?:fruit|waterdrops?)|(?:fruits?|water|ripe|wet) .*\bcherr(?:y|ies))\b'),
}


class SubjectCandidate(Protocol):
    '''Provider description shared by modern and legacy candidates.'''

    @property
    def subject_text(self) -> str:
        '''Return descriptive provider text about the depicted subject.'''
        ...


@dataclass(frozen=True)
class SubjectAssessment:
    '''A clear rejection, with bounded labels for logs.'''

    reason: str = ''
    article_subject: str = ''
    image_subject: str = ''


def _visible_text(value: Any, *, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    try:
        return ' '.join(_plain_text(value[:limit * 8]).split())[:limit]
    except (AssertionError, ValueError):
        return ''  # Malformed HTML supplies no reliable subject evidence.


def subject_article_lead(article: dict[str, Any]) -> str:
    '''Retain a bounded visible lead for assessment during selection and rescue.'''
    for field in ('lead', 'excerpt', 'full_text'):
        lead = _visible_text(article.get(field), limit=600)
        if lead:
            return lead
    return ''


def subject_article_headline(article: dict[str, Any]) -> str:
    return _visible_text(article.get('title'), limit=400)


def _assets(text: str, *, tickers: frozenset[str] = frozenset()) -> set[str]:
    '''Resolve distinct ticker phrases before individual names, preserving explicit comparisons.'''
    text = ETH_ZURICH.sub(' ', text)
    text = re.sub(r'\bbitcoin cash\b', 'BCH', text, flags=re.I)
    words = re.findall(r'[a-z0-9]+', text.lower())
    terms = set(words)
    uppercase = {ticker.lower() for ticker in _TICKER.findall(text)}
    assets = {asset for asset, aliases in _ASSET_ALIASES.items() if aliases & terms}
    # Neither an accounting ledger nor a botanical taproot identifies Bitcoin.
    if 'taproot' in terms and (
        _TAPROOT_PROTOCOL.search(text)
        or (_TAPROOT_USERS.search(text) and terms & {'ledger', 'wallet', 'wallets', 'signing', 'schnorr'})
    ):
        assets.add('bitcoin')
    qualified_names = set(tickers) | {ticker.lower() for ticker in _CASHTAG.findall(text)}
    for pair in _PAIR.findall(text.lower()):
        if _DISTINCT_ALIASES.intersection(pair):
            qualified_names.update(pair)
    # Require an asset phrase for ordinary words, with stronger evidence for
    # words that commonly appear just before a noun (e.g. near a coin).
    for left, right in zip(words, words[1:]):
        if left in _ASSET_CUES and (right not in ORDINARY_WORD_PROJECTS or right in uppercase):
            qualified_names.add(right)
        if right in _ASSET_CUES and (left not in ORDINARY_WORD_PROJECTS or left in uppercase or right == 'protocol'):
            qualified_names.add(left)
    if terms & _ASSET_CUES and re.search(r'\bdash logo\b', text, re.IGNORECASE):
        qualified_names.add('dash')
    if re.search(r'\bon solana\b', text, re.IGNORECASE) and 'beach' not in terms:
        qualified_names.add('solana')
    if 'cyber' in uppercase and (_CROSS_CHAIN.search(text) or 'solana' in qualified_names or 'minting' in terms):
        qualified_names.add('cyber')
    assets.update(
        asset for asset, aliases in _AMBIGUOUS_ASSETS.items()
        if aliases & terms & qualified_names
    )
    # A supported uppercase ticker can establish a new asset without expanding
    # the alias list. Bare ticker fields and general article tags cannot.
    assets.update((uppercase & tickers) - _KNOWN_ALIASES)
    return assets


def _literal_subjects(text: str) -> set[str]:
    normalized = ' '.join(re.findall(r'[a-z0-9]+', text.lower()))
    return {subject for subject, pattern in _LITERAL_SUBJECTS.items() if pattern.search(normalized)}


def _shared_named_entity(article_text: str, image_text: str) -> bool:
    return any(
        re.search(r'\b' + re.escape(name) + r'\b', image_text, re.IGNORECASE)
        for name in _NAMED_ENTITY.findall(article_text)
    )


def _subject_label(assets: set[str]) -> str:
    return ','.join(sorted(assets)[:6]) or 'crypto'


def _has_produce_market(text: str) -> bool:
    return bool(_FOOD_MARKET.search(text) or (_PRODUCE.search(text) and _MARKET_STALL.search(text)))


def depicts_wild_bird(text: str) -> bool:
    '''Recognize a bird description while preserving illustrations of branded bird symbols.'''
    return bool(_BIRD.search(_BIRD_GRAPHIC.sub('', text)))


def _v2_subject_conflict(headline: str, lead: str, image: str) -> SubjectAssessment:
    produce_market = _has_produce_market(image)
    obituary_coin = _OBITUARY_HEADLINE.search(headline) and _COIN_DEPICTION.search(image)
    wildlife_fox = _FOX.search(image) and _FOX_ANIMAL.search(image) and not _FOX_GRAPHIC.search(image)
    wildlife_bird = depicts_wild_bird(image)
    power_transmission = (_PYLON.search(image) or _TRANSMISSION_TOWER.search(image)) and (
        _ELECTRIC_INFRASTRUCTURE.search(image)
    )
    if not (produce_market or obituary_coin or wildlife_fox or wildlife_bird or power_transmission):
        return SubjectAssessment()

    first_sentence = _SENTENCE_BREAK.split(_PERSON_INITIAL.sub('', lead), maxsplit=1)[0]
    primary_text = f'{headline} {first_sentence}'
    primary_terms = set(normalize_terms(primary_text))
    primary_assets = _assets(primary_text)
    story = f'{headline} {lead}'
    if wildlife_bird and not depicts_wild_bird(story):
        from .topic_relevance import crypto_story

        if crypto_story({'title': headline, 'lead': lead}):
            return SubjectAssessment('unrelated_subject', _subject_label(primary_assets), 'wildlife_bird')
    if primary_assets or primary_terms & _CRYPTO_SUBJECT_TERMS:
        if wildlife_fox and not _FOX_ANIMAL.search(story):
            return SubjectAssessment('unrelated_subject', _subject_label(primary_assets), 'wildlife_fox')
        if power_transmission and not (_ELECTRIC_INFRASTRUCTURE.search(story) or _TRANSMISSION_TOWER.search(story)):
            return SubjectAssessment('unrelated_subject', _subject_label(primary_assets), 'power_transmission')

    if produce_market and (
        _FINANCIAL_MARKET.search(primary_text) or (primary_assets and primary_terms & _FINANCIAL_MARKET_TERMS)
    ) and not _has_produce_market(story):
        article_subject = _subject_label(primary_assets) if primary_assets else 'financial_market'
        return SubjectAssessment('unrelated_subject', article_subject, 'produce_market')

    if (
        obituary_coin
        and not (primary_assets or primary_terms & _CRYPTO_SUBJECT_TERMS)
        and (_assets(image) or {'crypto', 'cryptocurrency'} & set(normalize_terms(image)))
    ):
        headline = _PERSON_INITIAL.sub('', headline)
        image = _PERSON_INITIAL.sub('', image)
        for match in _OBITUARY_PERSON.finditer(first_sentence):
            person = re.compile(rf'\b{re.escape(match[1] or match[2])}\b', re.I)
            if person.search(headline) and not person.search(image):
                return SubjectAssessment('unrelated_subject', 'person_obituary', 'generic_crypto_coin')
    return SubjectAssessment()


def primary_article_assets(article: dict[str, Any]) -> set[str]:
    '''Identify main assets, including explicit comparisons, excluding a market backdrop.'''
    headline, lead = subject_article_headline(article), subject_article_lead(article)
    lead_sentence = _SENTENCE_BREAK.split(lead, maxsplit=1)[0]
    tickers = frozenset(normalize_terms(str(article.get('tickers') or '')))
    article_assets = _assets(headline, tickers=tickers)
    headline_terms = set(normalize_terms(headline))
    crypto_headline = bool(headline_terms & STRONG_CRYPTO_CONTEXT or _CROSS_CHAIN.search(headline))
    if len(article_assets) > 1 and not _ASSET_COMPARISON.search(headline):
        primary_phrase = _SECONDARY_CONTEXT.split(headline, maxsplit=1)[0]
        article_assets = _assets(primary_phrase, tickers=tickers) or article_assets
    if not article_assets and (not headline or crypto_headline or headline_terms & _MARKET_TERMS):
        article_assets = _assets(lead_sentence, tickers=tickers)
    elif len(article_assets) == 1 and _ASSET_COMPARISON.search(lead_sentence):
        compared_assets = _assets(lead_sentence, tickers=tickers)
        if len(compared_assets) == 2 and article_assets & compared_assets:
            article_assets.update(compared_assets)
    return article_assets


def assess_subject(
    article: dict[str, Any], candidate: SubjectCandidate, *, route: str = 'strict',
) -> SubjectAssessment:
    '''Return a rejection only when the descriptive evidence supports a conflict.'''
    from .topic_relevance import conflicting_asset, depicted_assets, descriptive_text, primary_story_assets

    image = descriptive_text(candidate.subject_text, creator_name=getattr(candidate, 'creator_name', ''))
    if not image:
        return SubjectAssessment()
    headline = subject_article_headline(article)
    lead = subject_article_lead(article)
    tickers = frozenset(normalize_terms(str(article.get('tickers') or '')))
    article_assets = primary_story_assets(article)
    crypto_headline = bool(set(normalize_terms(headline)) & STRONG_CRYPTO_CONTEXT or _CROSS_CHAIN.search(headline))
    if route == 'rescue' and _RACING_WATERCRAFT.search(image):
        story = f'{headline} {lead}'
        story_terms = set(normalize_terms(story))
        crypto_market = (article_assets or story_terms & _CRYPTO_SUBJECT_TERMS) and story_terms & _FINANCIAL_MARKET_TERMS
        asset_moved = any(
            _assets(match['asset'], tickers=tickers)
            for sentence in (headline, lead)
            for match in _PERCENTAGE_MOVE.finditer(sentence)
        )
        if (crypto_market or asset_moved) and not (
            _RACING_WATERCRAFT.search(story) or _WATERCRAFT_CONNECTION.search(story)
        ):
            return SubjectAssessment('unrelated_subject', _subject_label(article_assets), 'racing_watercraft')
    if route in ('strict', 'rescue'):
        topic_conflict = _v2_subject_conflict(headline, lead, image)
        if topic_conflict.reason:
            return topic_conflict
    if not article_assets and not crypto_headline:
        return SubjectAssessment()

    article_subject = _subject_label(article_assets)
    public = descriptive_text(
        getattr(candidate, 'photo_description', ''), creator_name=getattr(candidate, 'creator_name', ''),
    )
    if conflict := conflicting_asset(article_assets, image, public):
        return SubjectAssessment('asset_mismatch', article_subject, _subject_label(conflict))
    image_assets = depicted_assets(image)
    if article_assets and image_assets:
        if article_assets & image_assets:
            return SubjectAssessment()
        if route == 'rescue':
            from .topic_relevance import crypto_image_match

            if crypto_image_match(article, image):
                return SubjectAssessment()
        return SubjectAssessment('asset_mismatch', article_subject, _subject_label(image_assets))

    if _shared_named_entity(f'{headline} {lead}', image):
        return SubjectAssessment()
    image_subjects = _literal_subjects(image)
    if image_subjects and not image_subjects & _literal_subjects(f'{headline} {lead}'):
        return SubjectAssessment('unrelated_subject', article_subject, _subject_label(image_subjects))
    return SubjectAssessment()
