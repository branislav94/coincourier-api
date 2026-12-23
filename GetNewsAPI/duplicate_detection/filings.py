'''Identify SEC filing citations and unambiguous treasury disclosures.'''
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping

from article_source_urls import extract_source_urls

from .identities import normalize_source_content

_EDGAR = re.compile(
    r'https?://(?:www\.)?sec\.gov/(?:ix\?doc=/)?Archives/edgar/data/'
    r'([0-9]{1,10})/([0-9]{18})/[\w.-]+\.(?:html?|txt)(?:\?.*)?', re.I,
)
_ASSET = re.compile(r'\b(eth|ether|ethereum|btc|bitcoin|sol|solana|xrp)\b')
_AMOUNT = re.compile(r'(?<![\w$.,])([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{3,})\s+' + _ASSET.pattern)
_ALIASES = {'ether': 'eth', 'ethereum': 'eth', 'bitcoin': 'btc', 'solana': 'sol'}
_CHANGE = re.compile(
    r'\b(?:amend\w*|correct\w*|revis\w*|restat\w*|updat\w*|denies|denied|not|'
    r'acqui\w*|sold|sells?|buys?|bought|purchas\w*|adds?|raises?|plans?|disput\w*|'
    r'earlier|previously|previous|prior|former|historical|unconfirmed|'
    r'but|instead|rumou?rs?|alleg\w*|new|subsequent|later|from)\b|8-k/a'
)


@dataclass(frozen=True)
class Holding:
    '''Evidence needed to equate two holdings disclosures.'''
    issuer: str
    asset: str
    amount: str


def filing_reference(row: Mapping[str, Any]) -> tuple[str, str] | None:
    '''Return the registrant and most recent unambiguous EDGAR accession.'''
    body = row.get('full_text')
    if not row.get('title') or not isinstance(body, str) or 'sec.gov/' not in body.casefold():
        return None
    links = [match.groups() for url in extract_source_urls(body) if (match := _EDGAR.fullmatch(url))]
    # A comparison may also cite last week's filing. Sequence order is meaningful
    # only for a single registrant and submitting filer.
    if len({(cik, accession[:10]) for cik, accession in links}) != 1:
        return None
    return max(links)


def holding_report(row: Mapping[str, Any]) -> Holding | None:
    '''Require a primary holding in the lead, not just a shared citation.'''
    title = normalize_source_content(row.get('title'))
    if not re.search(r'\b(?:holdings?|holds|supply|treasury|reserves?)\b', title):
        return None
    if re.search(r'\b(?:and|after|amid|before|despite|while|as|with)\b|[?:;]', title):
        return None
    subject = re.match(r'([\w.-]+(?: [\w.-]+){0,4}?) (?:reports|files|reaches|discloses|holds)\b', title)
    if not subject:
        return None
    lead = normalize_source_content(row.get('full_text'))[:750]
    issuer = re.match(
        r'([\w.-]+(?: [\w.-]+){0,5}?)(?: \([^)]{1,40}\))? '
        r'(?:said|held|holds|reported|disclosed|announced|filed)\b', lead,
    )
    if not issuer or not (issuer[1] + ' ').startswith(subject[1] + ' '):
        return None
    assets = {_ALIASES.get(token, token) for token in _ASSET.findall(title)}
    quantity = _AMOUNT.search(lead)
    if not quantity or assets != {_ALIASES.get(quantity[2], quantity[2])}:
        return None
    claim = lead[:quantity.end()] + lead[quantity.end():].split('. ', 1)[0]
    if _CHANGE.search(title) or _CHANGE.search(claim) or _AMOUNT.search(claim, quantity.end()):
        return None
    return Holding(issuer[1], assets.pop(), quantity[1].replace(',', ''))
