import base64
from collections.abc import Callable, Iterator, Mapping
from html import escape, unescape
import ipaddress
import logging
import os
from datetime import datetime
from html.parser import HTMLParser
import re
import requests
import mysql.connector
import io, tempfile
from time import monotonic
from PIL import Image as PILImage
from openai import OpenAI
import hashlib, random
from datetime import datetime, timedelta, timezone
from typing import Any
import unicodedata
from dataclasses import replace
from urllib.parse import urlsplit
from config import (
    DB_CONFIG,
    DUPLICATE_ENFORCEMENT_MODE,
    GOOGLE_CLOUD_VISION_API_KEY,
    GROK_API_KEY,
    GROK_BASE_URL,
    GROK_IMAGE_ASPECT_RATIO,
    GROK_IMAGE_MODEL,
    GROK_IMAGE_RESOLUTION,
    IMAGE_FALLBACK_PROVIDER,
    IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED,
    IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT,
    IMAGE_STOCK_LIBRARY_REUSE_ENABLED,
    IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED,
    IMAGE_GENERATION_ON_PROVIDER_ERROR,
    IMAGE_MIN_HEIGHT,
    IMAGE_MIN_WIDTH,
    IMAGE_REQUIRE_FEATURED_IMAGE,
    IMAGE_SEARCH_ENGINE,
    IMAGE_SOURCE_PRIORITY,
    IMAGE_SOURCE_MODE,
    OPENAI_IMAGE_MODEL,
    OPENAI_IMAGE_FALLBACK,
    PIPELINE_FRESH_START_AFTER_UTC_SQL,
    PRIMARY_IMAGE_PROVIDER,
    PUBLISH_CLAIM_TIMEOUT_MINUTES,
    PUBLISH_DURABLE_STATE_ENABLED,
    PUBLISH_DAILY_HARD_CAP_ENABLED,
    PUBLISH_DAILY_HARD_CAP,
    PUBLIC_COPY_GATE_MODE,
    STOCK_IMAGE_TIMEOUT_SECONDS,
    STOCK_IMAGE_VISION_MODE,
    STOCK_IMAGE_VISION_SCOPE,
    STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT,
    USE_API_IMAGES,
    USE_SOURCE_IMAGES,
    WRITABLE_STATE_DIR,
    WP_API_URL,
    WP_DB_CONFIG,
)
from stock_images import StockImageCandidate, find_stock_image
from image_search import search_images
from image_search.emergency import VISION_CONTEXT_MISMATCH, rescue_images
from image_search.models import ImageSearchResult, RescueValidationResult
from image_search.photo_description import normalize_photo_description
from image_search.preparation import cover_bytes_to_1536x1024 as _cover_bytes_to_1536x1024
from .attribution import build_public_attribution
from .stock_library import load_stock_history, reuse_published_stock, saved_stock_eligible
from image_search.license_policy import normalize_license_name
from image_search.reuse import record_image_usage
from image_search.subject_policy import article_correlation_id
from image_search.topic_relevance import primary_story_assets, specific_stock_topic
from image_search.vision import VisionCheck, VisionDecision
from image_search.vision_policy import build_stock_vision_rule, build_vision_conflict_rule, classify_vision_topic
from duplicate_detection.enforcement import DUPLICATE_COUNTER_NAMES
from duplicate_detection.publication import (
    PublicationDuplicateGuard, PublicationDuplicateRejected, PublicationDuplicateUnavailable,
)
from publishing.models import (
    PublicationArticle,
    PublicationContext,
    PublicationImage,
    PublicationResult,
    is_fresh_publication_state,
)
from publishing.service import (
    PublishingService, RequiredFeaturedImageUnavailable, build_publication_key, publication_key_prefix,
)
from repositories.publication import PublicationRepository
from repositories.publication_capacity import CapacityRepository, CapacityUnavailable, CapacityAlreadyAttempted
from publishing.capacity import CAPACITY_UNAVAILABLE, QUOTA_EXHAUSTED, STALE_BACKLOG, needs_freshness_review
from publishing.wordpress import client as wordpress_client
from publishing.wordpress import media as wordpress_media
from publishing.wordpress import persistence as wordpress_persistence
from publishing.wordpress import seo as wordpress_seo
from publishing.wordpress import taxonomy as wordpress_taxonomy
from public_copy_gate import observe_public_copy

API_BASE = wordpress_client.API_BASE
RETRY_STATUS = wordpress_client.RETRY_STATUS
session = wordpress_client.session

logger = logging.getLogger(__name__)


client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

POLICY_GUARD = (
    "no readable text, no logos/trademarks, no real people or public figures, "
    "no copyrighted characters"
)

# style families to avoid sameness (deterministic pick per post)
STYLE_FAMILIES = [
    "vibrant pixel art, crisp dithering, game-like UI accents",
    "flat vector illustration, bold gradients, editorial infographic vibe",
    "low-poly 3D render, soft global illumination, subtle depth-of-field",
    "clay render (plasticine look), studio softbox lighting",
    "neon cyberpunk glow, dark background, volumetric fog",
    "watercolor on textured paper, light ink outlines",
]

COMPOSITIONS = [
    "macro close-up subject filling frame",
    "wide establishing scene with layered depth",
    "top-down overhead diagrammatic view",
    "dramatic low-angle hero shot",
    "symmetrical center composition",
    "rule-of-thirds off-center layout",
]

CAMERA_MOVES = [
    "shallow depth-of-field",
    "tilt-shift miniature feel",
    "long-lens compression",
    "wide-angle perspective",
]

LIGHTING = [
    "soft studio lighting",
    "golden-hour rim light",
    "noir high-contrast lighting",
    "ambient skylight",
    "neon edge lights",
]

PALETTES_BULL = [
    "emerald green with charcoal accents",
    "teal and orange",
    "gold with midnight blue",
]
PALETTES_BEAR = [
    "crimson with slate gray",
    "infrared magenta and cyan",
    "amber with deep graphite",
]
PALETTES_NEUTRAL = [
    "pastel mint and lavender",
    "monochrome grayscale with a single accent color",
    "cool blues with soft neutrals",
]


MARKET_LINK_SETTINGS = {
    'Binance': ('https://www.binance.com', 'REFERRAL_URL_BINANCE'),
    'OKX': ('https://www.okx.com', 'REFERRAL_URL_OKX'),
    'Coinbase': ('https://www.coinbase.com', 'REFERRAL_URL_COINBASE'),
    'Kraken': ('https://www.kraken.com', 'REFERRAL_URL_KRAKEN'),
    'Bitfinex': ('https://www.bitfinex.com', 'REFERRAL_URL_BITFINEX'),
    'KuCoin': ('https://www.kucoin.com', 'REFERRAL_URL_KUCOIN'),
    'Huobi': ('https://www.huobi.com', 'REFERRAL_URL_HUOBI'),
    'Bitstamp': ('https://www.bitstamp.net', 'REFERRAL_URL_BITSTAMP'),
    'Gemini': ('https://www.gemini.com', 'REFERRAL_URL_GEMINI'),
    'Bybit': ('https://www.bybit.com', 'REFERRAL_URL_BYBIT'),
    'Crypto.com': ('https://crypto.com/exchange', 'REFERRAL_URL_CRYPTO_COM'),
    'Gate.io': ('https://www.gate.io', 'REFERRAL_URL_GATE_IO'),
    'CoinDesk': ('https://www.coindesk.com/', 'REFERRAL_URL_COINDESK'),
}


def _referral_url_error(value: str) -> str | None:
    '''Validate a destination without normalizing its referral data or logging it.'''
    if any(unicodedata.category(character) in {'Cc', 'Cf', 'Cs'} for character in value):
        return 'control_characters'
    if any(character.isspace() for character in value):
        return 'whitespace'
    if any(character in value for character in '\\<>"`') or re.search(r'%(?![0-9a-fA-F]{2})', value):
        return 'invalid_url'
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() != 'https' or not parts.netloc:
            return 'absolute_https_required'
        if parts.username is not None or parts.password is not None:
            return 'credentials_not_allowed'
        if parts.port is not None and not 1 <= parts.port <= 65535:
            return 'invalid_port'
        host = parts.hostname or ''
    except ValueError:
        return 'invalid_url'
    if not host or '%' in host:
        return 'invalid_host'
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if ':' in host or re.fullmatch(r'[0-9.]+', host):
            return 'invalid_host'
        try:
            ascii_host = host.removesuffix('.').encode('idna').decode('ascii')
        except UnicodeError:
            return 'invalid_host'
        if len(ascii_host) > 253 or not all(
            re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', label)
            for label in ascii_host.split('.')
        ):
            return 'invalid_host'
    return None


def _configured_referral(value: str, key: str, fallback: str) -> str | None:
    '''Use the existing URL policy and log only the setting name and fixed reason.'''
    if not value.strip():
        return None
    reason = _referral_url_error(value)
    if reason:
        logger.warning('[WP-REFERRAL] key=%s reason=%s decision=%s', key, reason, fallback)
        return None
    return value


def _load_market_referral_urls(environment: Mapping[str, str]) -> dict[str, str]:
    '''Read optional URL overrides for brands with public fallbacks.'''
    referrals = {}
    for name, (_fallback, key) in MARKET_LINK_SETTINGS.items():
        if url := _configured_referral(environment.get(key, ''), key, 'public_fallback'):
            referrals[name] = url
    return referrals


def _load_custom_referrals(environment: Mapping[str, str]) -> list[tuple[re.Pattern[str], str]]:
    '''Discover custom names and their validated destinations once at startup.'''
    built_in_keys = {key for _fallback, key in MARKET_LINK_SETTINGS.values()}
    names = {name.casefold() for name in MARKET_LINK_SETTINGS}
    referrals = []
    for key in sorted(environment):
        if not key.startswith('REFERRAL_URL_') or key.upper() in built_in_keys:
            continue
        brand_id = key.removeprefix('REFERRAL_URL_')
        if not re.fullmatch(r'[A-Za-z0-9]+(?:_[A-Za-z0-9]+)*', brand_id):
            continue
        url = _configured_referral(environment[key], key, 'plain_text')
        if url is None:
            continue
        display_name = environment.get(f'REFERRAL_NAME_{brand_id}', '').strip()
        name = display_name or brand_id
        if any(unicodedata.category(character) in {'Cc', 'Cf', 'Cs'} for character in name):
            logger.warning('[WP-REFERRAL] key=%s reason=invalid_name decision=plain_text', key)
            continue
        if name.casefold() in names:
            logger.warning('[WP-REFERRAL] key=%s reason=name_conflict decision=plain_text', key)
            continue
        names.add(name.casefold())
        literal = re.escape(name)
        if not display_name:
            literal = f'(?ai:{literal})'
        # Look ahead so repeated phrases can contribute overlapping candidates.
        referrals.append((re.compile(rf'(?<!\w)(?=({literal})(?!\w))'), url))
    return referrals


MARKET_LINKS = {name: fallback for name, (fallback, _key) in MARKET_LINK_SETTINGS.items()}
MARKET_REFERRAL_URLS = _load_market_referral_urls(os.environ)
_CUSTOM_REFERRALS = _load_custom_referrals(os.environ)

IMG_MODEL   = OPENAI_IMAGE_MODEL
IMG_SIZE    = os.getenv("IMAGE_SIZE", "1024x1024")   # input square
IMG_QUALITY = os.getenv("IMAGE_QUALITY", "high")      # low | medium | high
IMAGE_SOURCE = "generate"


def slugify(text: str) -> str:
    return wordpress_taxonomy.slugify(text)


def ensure_category(name: str) -> int:
    return wordpress_taxonomy.ensure_category(
        name,
        http_session=session,
        api_url=WP_API_URL,
    )


def ensure_term(name: str, taxonomy: str) -> int:
    return wordpress_taxonomy.ensure_term(
        name,
        taxonomy,
        http_session=session,
        api_base=API_BASE,
    )


def upload_media(
    content: bytes,
    filename: str | None,
    *,
    post_with_retries,
) -> int:
    return wordpress_media.upload_media(
        content,
        filename,
        post_with_retries=post_with_retries,
        api_base=API_BASE,
    )


def set_media_details(
    media_id: int,
    alt_text: str,
    *,
    caption: str | None = None,
    description: str | None = None,
    required_attribution: bool = False,
) -> bool:
    return wordpress_media.set_media_details(
        media_id,
        alt_text,
        caption=caption,
        description=description,
        required_attribution=required_attribution,
        http_session=session,
        api_url=WP_API_URL,
    )


def set_media_alt(media_id: int, alt_text: str) -> None:
    wordpress_media.set_media_alt(
        media_id,
        alt_text,
        http_session=session,
        api_url=WP_API_URL,
    )


def get_wp_prefix(conn) -> str:
    return wordpress_seo.get_wp_prefix(conn)


def write_yoast_metadata(http_session: Any, post_id: int, **kwargs: Any) -> None:
    '''Synchronize metadata through the existing authenticated WordPress client.'''
    wordpress_seo.write_yoast_metadata(
        http_session,
        post_id,
        api_base=WP_API_URL,
        timeout=wordpress_client.WP_HTTP_TIMEOUT,
        **kwargs,
    )


def _stable_choice(key: str, options: list[str]) -> str:
    """
    Pick a deterministic option from a list based on a stable hash of a key.

    Uses md5(key) and the first byte modulo len(options) to select an item.
    Intended to add variation per post while staying repeatable.

    Args:
        key: Stable selection key (e.g., title + tags).
        options: Non-empty list of candidate strings.

    Returns:
        str:
            Selected option.

    Raises:
        ZeroDivisionError:
            If options is empty.
    """
    h = hashlib.md5(key.encode("utf-8")).digest()
    return options[h[0] % len(options)]


def _get_lock(conn, name: str, timeout: int = 1) -> bool:
    """
    Acquire a MySQL named lock (GET_LOCK) to prevent overlapping runs.

    Args:
        conn: Open MySQL connection (mysql.connector connection).
        name: Lock name.
        timeout: Seconds to wait for the lock.

    Returns:
        bool:
            True if the lock was acquired, else False.
    """
    cur = conn.cursor()
    try:
        cur.execute("SELECT GET_LOCK(%s,%s)", (name, timeout))
        got = (cur.fetchone() or (0,))[0] == 1
    finally:
        cur.close()
    return got

def _release_lock(conn, name: str) -> bool:
    """
    Release a MySQL named lock (RELEASE_LOCK).

    Args:
        conn: Open MySQL connection (mysql.connector connection).
        name: Lock name.

    Returns:
        bool:
            True if this connection released the lock, False otherwise.
    """
    cur = conn.cursor()
    try:
        cur.execute("SELECT RELEASE_LOCK(%s)", (name,))
        released = (cur.fetchone() or (0,))[0]
        return released == 1
    finally:
        cur.close()


def _fresh_start_filter(alias: str = "c") -> tuple[str, tuple[str, ...]]:
    if not PIPELINE_FRESH_START_AFTER_UTC_SQL:
        return "", ()
    return f" AND {alias}.insertDate >= %s", (PIPELINE_FRESH_START_AFTER_UTC_SQL,)

def _count_due_now() -> int:
    """
    Count unpublished rich articles that are due to publish now (UTC).

    "Due" is defined as:
        - rich_crpytonews.published = 0
        - cryptonewsapi.chosen_for_publish = 1
        - cryptonewsapi.scheduled_for is not null
        - cryptonewsapi.scheduled_for <= UTC_TIMESTAMP()

    Args:
        None

    Returns:
        int:
            Number of due items.
    """
    fresh_start_clause, fresh_start_params = _fresh_start_filter("c")
    with mysql.connector.connect(**DB_CONFIG) as conn, conn.cursor() as cur:
        cur.execute(f"""
            SELECT COUNT(*)
            FROM rich_crpytonews r
            JOIN cryptonewsapi c ON c.news_url = r.news_url
            WHERE r.published = 0
              AND COALESCE(r.publish_status, 'pending') <> 'manual_review'
              AND COALESCE(r.publish_status, 'pending') <> 'duplicate'
              AND c.chosen_for_publish = 1
              AND c.scheduled_for IS NOT NULL
              AND c.scheduled_for <= UTC_TIMESTAMP()
              {fresh_start_clause}
        """, fresh_start_params)
        return int((cur.fetchone() or (0,))[0])

def _mood_from_title(title: str) -> str:
    """
    Classify title mood as bull/bear/neutral using simple keyword heuristics.

    Args:
        title: Article title.

    Returns:
        str:
            'bull', 'bear', or 'neutral'.
    """
    t = title.lower()
    bull = any(w in t for w in ["surge", "rally", "jumps", "soars", "up", "gain", "bull"])
    bear = any(w in t for w in ["drops", "plunge", "falls", "down", "selloff", "bear"])
    if bull and not bear: return "bull"
    if bear and not bull: return "bear"
    return "neutral"

def _subject_from_tags(tags: set[str]) -> str:
    """
    Choose a safe, generic image subject description based on normalized tags.

    Uses deterministic choices to reduce repetition while avoiding brand logos,
    readable text, real people, and copyrighted characters.

    Args:
        tags: Normalized lowercase tag set (e.g., {'bitcoin','markets'}).

    Returns:
        str:
            Subject description to be embedded in the image prompt.
    """
    # several alternates per topic to reduce repetition
    if any(t in tags for t in ("bitcoin", "btc")):
        return _stable_choice("btc:"+",".join(sorted(tags)), [
            "physical gold coin with B-like glyph over candlestick dashboard",
            "blockchain city skyline forming a B-like silhouette",
            "mining rig silhouettes with glowing coin reflections",
        ])
    if any(t in tags for t in ("ethereum", "eth")):
        return _stable_choice("eth:"+",".join(sorted(tags)), [
            "faceted crystal token above connected network nodes",
            "abstract E-like shard hovering over smart contract code",
            "layered rollup highways converging into a crystal core",
        ])
    if "defi" in tags:
        return _stable_choice("defi", [
            "smart-contract scroll linking nodes in a decentralized web",
            "liquidity pools as glowing reservoirs connected by pipes",
            "yield farm fields with circuit-trace irrigation",
        ])
    if "nft" in tags:
        return _stable_choice("nft", [
            "digital gallery of framed pixel artworks and avatars",
            "collectible cards on a pedestal in a virtual room",
            "auction gavel over a holographic art grid",
        ])
    if any(t in tags for t in ("metaverse", "gaming", "metaverse gaming")):
        return _stable_choice("meta", [
            "VR headset over a grid city with floating tokens",
            "avatar portal doorway into voxel world",
            "HUD overlays in a virtual plaza with generic coins",
        ])
    if "regulation" in tags:
        return _stable_choice("reg", [
            "scales of justice beside blockchain nodes",
            "judge’s gavel and compliant checklist over ledger",
            "capitol building columns with chain of blocks",
        ])
    if any(t in tags for t in ("security", "hack", "hacks", "exploit", "scam")):
        return _stable_choice("sec", [
            "shield and padlock protecting a chain of blocks",
            "red-team versus blue-team on a network map",
            "firewall grid deflecting rogue packets",
        ])
    if any(t in tags for t in ("markets", "market", "price")):
        return _stable_choice("mkt", [
            "dashboard widgets with rising and falling candlesticks",
            "ticker board and orderbook panels in a trading desk",
            "macro arrows and heatmap tiles",
        ])
    if any(t in tags for t in ("institutional", "etf", "fund", "bank")):
        return _stable_choice("inst", [
            "bank-style columns with blockchain ledger and ticker",
            "ETF filing folder over market charts",
            "vault door with token stacks",
        ])
    if "altcoins" in tags:
        return _stable_choice("alts", [
            "many colorful generic tokens orbiting a hub",
            "token constellation connected by lines",
            "coin carousel with varied icons (generic)",
        ])
    # default
    return "stylized crypto scene with a generic coin and a blockchain network grid"

def _illustration_subject(title: str, tags: set[str]) -> str:
    '''Prefer the reported event over incidental tags without interpolating untrusted copy.'''
    article = {'title': title}
    event = specific_stock_topic(article)
    motifs = {
        'research': 'neural network diagram with a hidden circuit path under a magnifying glass',
        'wallet': 'hardware wallet beside a protective shield and an encrypted data file',
        'security': 'digital wallet and a padlock guarding a trail of network transactions',
        'tokenized_equity': 'digital tokens linked to share certificates on a financial ledger',
        'technical': 'cryptographic keys and a digital signature over a blockchain network diagram',
        'corporate': 'share certificates and filing folders on an institutional finance desk',
    }
    if event in motifs:
        return motifs[event]
    if re.search(r'\b(?:regulation|regulators?|regulatory|proposed rules?|capital rules?|legislation)\b', title, re.I):
        return 'scales of justice beside a legal document and blockchain nodes'
    if re.search(r'\b(?:custody|transfers?|treasury|holdings?|reserves?|purchases?)\b', title, re.I):
        return 'digital asset vault with token stacks and a secure ledger of transactions'
    assets = primary_story_assets(article)
    if assets == {'bitcoin'}:
        return 'physical gold coin with a subtle B-like glyph over a connected blockchain network'
    if assets == {'ethereum'}:
        return 'faceted crystal token above connected smart contract nodes'
    if assets:
        return 'unmarked digital tokens over a connected blockchain network'
    return _subject_from_tags(tags)


def build_image_prompt(title: str, hashtags: str) -> str:
    """
    Build a varied but policy-safe prompt for image generation.

    Variation is deterministic per post using stable choices across:
        - style family
        - composition
        - camera treatment
        - lighting
        - palette (bull/bear/neutral inferred from title)

    Safety constraints are embedded to avoid:
        - readable text
        - logos/trademarks
        - real people/public figures
        - copyrighted characters

    Args:
        title: Article title (used for mood + stable key; not for brand injection).
        hashtags: Comma-separated tags (may include '#', whitespace, etc.).

    Returns:
        str:
            A prompt string suitable for GPT-Image generation.
    """
    # normalize tags from hashtags only (we avoid injecting brand names from titles)
    tags = {t.strip().lower() for t in re.split(r"[#,]", hashtags or "") if t.strip()}
    key = (title + "|" + ",".join(sorted(tags))).lower()

    style       = _stable_choice(key + ":style", STYLE_FAMILIES)
    composition = _stable_choice(key + ":comp", COMPOSITIONS)
    camera      = _stable_choice(key + ":cam", CAMERA_MOVES)
    lighting    = _stable_choice(key + ":light", LIGHTING)

    mood = _mood_from_title(title)
    if mood == "bull":
        palette = _stable_choice(key + ":pal", PALETTES_BULL)
    elif mood == "bear":
        palette = _stable_choice(key + ":pal", PALETTES_BEAR)
    else:
        palette = _stable_choice(key + ":pal", PALETTES_NEUTRAL)

    subject = _illustration_subject(title, tags)

    # assemble — we hint at topic but forbid rendering text/logos/people
    return (
        f"{style}. {composition}; {camera}. {lighting}. "
        f"color palette: {palette}. "
        f"Subject: {subject}. "
        f"Keep it 16:9 friendly. {POLICY_GUARD}. "
        f"Theme inspired by the article’s topic; do not include any brand logos or text."
    )



def _heroize_to_1536x1024(raw_bytes: bytes) -> str | None:
    """
    Convert image bytes into a WordPress hero JPEG (1536x1024), saved to a temp file.

    Flow:
        - Load bytes into PIL
        - Convert to RGB
        - Resize to 1536x1536
        - Center-crop to 1536x1024
        - Save as JPEG (quality=90) to a temp file

    Args:
        raw_bytes: Input image bytes.

    Returns:
        str | None:
            Path to the saved JPEG file, or None on failure.
    """
    try:
        img = PILImage.open(io.BytesIO(raw_bytes)).convert("RGB")
        # upscale square → 1536x1536 then center-crop to 1536x1024
        img = img.resize((1536, 1536), PILImage.LANCZOS)
        top = (1536 - 1024) // 2
        img = img.crop((0, top, 1536, top + 1024))
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
        img.save(tmp.name, format="JPEG", quality=90, optimize=True)
        return tmp.name
    except Exception as e:
        print(f"⚠️  heroize failed: {e}")
        return None


def _download_external_hero_image(url: str, provider: str) -> tuple[bytes, dict[str, Any]] | None:
    """
    Download an external image and convert it to the WordPress hero format.
    """
    try:
        response = requests.get(
            url,
            timeout=STOCK_IMAGE_TIMEOUT_SECONDS,
            headers={"User-Agent": "CryptoCourierImageSelector/1.0"},
        )
        response.raise_for_status()
        converted = _cover_bytes_to_1536x1024(response.content)
        if not converted:
            logger.info("[IMG] %s image rejected after download url=%s", provider, url)
            return None
        content, dims = converted
        logger.info(
            "[IMG] %s image downloaded dims=%sx%s output=%sx%s",
            provider,
            dims.get("width"),
            dims.get("height"),
            dims.get("output_width"),
            dims.get("output_height"),
        )
        return content, dims
    except Exception:
        logger.exception("[IMG] %s image download failed url=%s", provider, url)
        return None


def build_edit_prompt(title: str, hashtags: str) -> str:
    """
    Build a short, policy-safe prompt for image editing/restyling.

    Intention: restyle a provided base photo into a chosen style family while:
        - removing text/logos
        - avoiding real people/public figures
        - making the result less traceable to the source image

    Args:
        title: Article title (used only for stable style choice).
        hashtags: Article hashtags (currently not strongly used; kept for extensibility).

    Returns:
        str:
            Editing prompt string.
    """
    # short + safe: restyle the *given* photo, no logos/people/text
    style = _stable_choice(title.lower() + ":style", STYLE_FAMILIES)
    return (
        f"Restyle this photograph into: {style}. "
        f"Abstract details so it’s not easily traceable to the source while preserving overall composition. "
        f"Remove any text/logos. {POLICY_GUARD}"
    )


def _source_images_enabled() -> bool:
    return bool(USE_SOURCE_IMAGES)


def _log_source_images_disabled() -> None:
    logger.info("[IMG] source images disabled by USE_SOURCE_IMAGES=false; skipping source image")


def edit_image_from_url(url: str, title: str, hashtags: str) -> str | None:
    """
    Download an image, restyle it via OpenAI image edits, and output a WP hero JPEG path.

    Flow:
        1) Download base image from url.
        2) Save to a temp file for the SDK.
        3) Call OpenAI images.edit with build_edit_prompt().
        4) Decode returned image (b64_json preferred, else URL download).
        5) Convert to 1536x1024 hero via _heroize_to_1536x1024().
        6) Clean up temp inputs.

    Args:
        url: Source image URL to download.
        title: Article title (prompt keying).
        hashtags: Hashtags for prompt context.

    Returns:
        str | None:
            Local JPEG path (1536x1024) on success, else None.

    Raises:
        requests.HTTPError:
            If the base image download fails with a non-2xx status and not caught upstream.
        Any exception may be caught internally and converted to None by this function.
    """

    if not _source_images_enabled():
        _log_source_images_disabled()
        return None

    try:
        # 1) download base
        r = session.get(url, timeout=20)
        r.raise_for_status()
        base_bytes = r.content

        # 2) write to a temp file because the SDK likes file-like objects
        with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp_in:
            tmp_in.write(base_bytes)
            tmp_in.flush()
            tmp_in_path = tmp_in.name

        # 3) call edits
        prompt = build_edit_prompt(title, hashtags)
        with open(tmp_in_path, "rb") as f:
            resp = client.images.edit(
                model=IMG_MODEL,
                image=f,
                prompt=prompt,
                size=IMG_SIZE,
                quality=IMG_QUALITY,
                n=1,
            )


        # 4) decode image
        data0 = resp.data[0]
        if getattr(data0, "b64_json", None):
            raw = base64.b64decode(data0.b64_json)
        elif getattr(data0, "url", None):
            rr = session.get(data0.url, timeout=20); rr.raise_for_status()
            raw = rr.content
        else:
            print("⚠️  edits: empty response")
            return None

        # 5) resize+crop to WP hero (1536x1024) and save
        out = _heroize_to_1536x1024(raw)
        try:
            os.unlink(tmp_in_path)
        except OSError:
            pass
        return out
    except Exception as e:
        print(f"⚠️  edit_image_from_url failed: {e}")
        return None



# ---------- DB helpers -------------------------------------------------------
def mark_news_as_published(news_url: str) -> None:
    """
    Mark a rich article as published in `rich_crpytonews` by news_url.

    Args:
        news_url: Primary key linking rich_crpytonews to cryptonewsapi.

    Returns:
        None
    """
    with mysql.connector.connect(**DB_CONFIG) as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE rich_crpytonews SET published = 1 WHERE news_url = %s",
            (news_url,),
        )
        conn.commit()


def _today_bounds_utc():
    """
    Compute today's bounds in UTC based on an assumed Europe/Belgrade local midnight.

    Note:
        This implementation uses a fixed +02:00 offset approximation.
        If DST correctness matters, replace with zoneinfo('Europe/Belgrade').

    Args:
        None

    Returns:
        tuple[datetime, datetime]:
            (start_utc, end_utc) for the local day converted to UTC.
    """
    # Europe/Belgrade local midnight → UTC
    # If you already track LOCAL_TZ elsewhere, reuse that
    now = datetime.now(timezone.utc)
    # derive Belgrade midnight using fixed +02 offset for simplicity here
    # (use pytz/zoneinfo if DST accuracy is critical)
    today_local = (now + timedelta(hours=2)).date()
    start_local = datetime.combine(today_local, datetime.min.time()).replace(tzinfo=timezone.utc) - timedelta(hours=2)
    end_local   = start_local + timedelta(days=1)
    return start_local, end_local

def fetch_unpublished(
    limit: int = 10, *, capacity_guard: bool = False, existing_posts_only: bool = False,
    reserved_posts_allowed: bool = False,
) -> list[dict]:
    """
    Fetch unpublished rich items that are due now.

    Primary query:
        - rich_crpytonews.published = 0
        - cryptonewsapi.chosen_for_publish = 1
        - cryptonewsapi.scheduled_for <= now (UTC)
        - ordered by scheduled_for ASC

    Args:
        limit: Max rows to return.

    Returns:
        list[dict]:
            List of rows (dicts) ready for publishing.
    """

    fresh_start_clause, fresh_start_params = _fresh_start_filter("c")
    source_columns = ', c.publish_date AS source_publish_date, c.selected_at' if capacity_guard else ''
    identity_clause = ' AND r.wp_post_id IS NOT NULL' if existing_posts_only else ''
    if existing_posts_only and reserved_posts_allowed:
        identity_clause = ''' AND (r.wp_post_id IS NOT NULL OR EXISTS (
            SELECT 1 FROM publication_capacity_reservations pcr
            WHERE pcr.rich_article_id = r.id AND pcr.utc_date = UTC_DATE()
              AND pcr.create_started_at IS NULL))'''
    ordering = (
        '(r.wp_post_id IS NOT NULL) DESC, COALESCE(c.is_breaking, 0) DESC, c.scheduled_for ASC'
        if capacity_guard else 'c.scheduled_for ASC'
    )
    with mysql.connector.connect(**DB_CONFIG) as conn, conn.cursor(dictionary=True) as cur:
        cur.execute(
            f"""
            SELECT r.*, c.id AS durable_raw_article_id, c.scheduled_for, c.is_breaking {source_columns}
            FROM rich_crpytonews r
            JOIN cryptonewsapi c ON c.news_url = r.news_url
            WHERE r.published = 0
              AND COALESCE(r.publish_status, 'pending') <> 'manual_review'
              AND COALESCE(r.publish_status, 'pending') <> 'duplicate'
              AND c.chosen_for_publish = 1
              AND c.scheduled_for IS NOT NULL
              AND c.scheduled_for <= UTC_TIMESTAMP()
              {fresh_start_clause}
              {identity_clause}
            ORDER BY {ordering}
            LIMIT %s
            """,
            (*fresh_start_params, limit),
        )
        rows = cur.fetchall()
        if rows:
            return rows

        return []
def generate_image(title: str, hashtags: str) -> str | None:
    """
    Generate a new hero image using OpenAI Images and return a local JPEG path.

    Flow:
        - build_image_prompt(title, hashtags)
        - client.images.generate(IMG_MODEL, prompt, IMG_SIZE, IMG_QUALITY)
        - decode b64_json (preferred) or download from returned URL
        - resize to 1536x1536 then center-crop to 1536x1024
        - save to temp JPEG and return its path

    Args:
        title: Article title (prompt keying + mood inference).
        hashtags: Hashtags string (topic extraction for prompt).

    Returns:
        str | None:
            Local JPEG path (1536x1024) on success, else None.
    """
    prompt = build_image_prompt(title, hashtags)

    # 1) call OpenAI Images API
    try:
        resp = client.images.generate(
            model=IMG_MODEL,        # "gpt-image-1"
            prompt=prompt,
            size=IMG_SIZE,          # "1024x1024"
            quality=IMG_QUALITY,    # "low"
            n=1,
        )
    except Exception as e:
        print(f"⚠️  GPT-Image-1 request failed: {e}")
        return None

    # 2) extract bytes (b64 preferred; URL fallback)
    raw_bytes = None
    try:
        d = resp.data[0]
        if getattr(d, "b64_json", None):
            raw_bytes = base64.b64decode(d.b64_json)
        elif getattr(d, "url", None):
            r = requests.get(
                d.url,
                timeout=20,
                headers={"User-Agent": "CryptoCourierImageSelector/1.0"},
            )
            r.raise_for_status()
            raw_bytes = r.content
        else:
            print("⚠️  GPT-Image-1 response had neither b64_json nor url.")
            return None
    except Exception as e:
        print(f"⚠️  GPT-Image-1 decode/download failed: {e}")
        return None

    # 3) post-process to 1536x1024 hero
    try:
        img = PILImage.open(io.BytesIO(raw_bytes)).convert("RGB")

        # upscale square to 1536x1536 (high-quality)
        target_w = target_h = 1536
        img = img.resize((target_w, target_h), PILImage.LANCZOS)

        # center-crop to 1536x1024 (landscape)
        crop_h = 1024
        top = (target_h - crop_h) // 2
        img = img.crop((0, top, target_w, top + crop_h))

        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
        img.save(tmp.name, format="JPEG", quality=90, optimize=True)
        return tmp.name
    except Exception as e:
        print(f"⚠️  GPT-Image-1 post-process failed: {e}")
        return None


IMAGE_PROVIDERS = {"grok", "openai"}


def _safe_img_reason(exc: Exception) -> str:
    text = str(exc)
    for secret in (GROK_API_KEY, os.getenv("OPENAI_API_KEY")):
        if secret:
            text = text.replace(secret, "[redacted]")
    text = re.sub(r"sk-[A-Za-z0-9_-]+", "[redacted]", text)
    text = re.sub(r"xai-[A-Za-z0-9_-]+", "[redacted]", text)
    return f"{exc.__class__.__name__}: {' '.join(text.split())[:220]}"


def _normalize_image_provider(name: str | None, *, default: str = "openai") -> str:
    provider = (name or "").strip().lower()
    if provider not in IMAGE_PROVIDERS:
        logger.warning("[IMG] unknown image provider=%r; using provider=%s", provider, default)
        return default
    return provider


def _image_result_bytes(resp: Any, provider: str) -> bytes | None:
    try:
        data0 = resp.data[0]
        if getattr(data0, "b64_json", None):
            return base64.b64decode(data0.b64_json)
        if getattr(data0, "url", None):
            r = requests.get(
                data0.url,
                timeout=STOCK_IMAGE_TIMEOUT_SECONDS,
                headers={"User-Agent": "CryptoCourierImageSelector/1.0"},
            )
            r.raise_for_status()
            return r.content
    except Exception as exc:
        logger.warning("[IMG] provider=%s image decode/download failed reason=%s", provider, _safe_img_reason(exc))
        return None
    logger.warning("[IMG] provider=%s image response had no url or b64_json", provider)
    return None


def _grok_image_request(prompt: str):
    client_grok = OpenAI(
        api_key=GROK_API_KEY,
        base_url=GROK_BASE_URL,
        timeout=120,
    )
    extra_body = {}
    if GROK_IMAGE_ASPECT_RATIO:
        extra_body["aspect_ratio"] = GROK_IMAGE_ASPECT_RATIO
    if GROK_IMAGE_RESOLUTION:
        extra_body["resolution"] = GROK_IMAGE_RESOLUTION

    request_payload: dict[str, Any] = {
        "model": GROK_IMAGE_MODEL,
        "prompt": prompt,
        "n": 1,
    }
    if extra_body:
        request_payload["extra_body"] = extra_body

    try:
        return client_grok.images.generate(**request_payload)
    except TypeError as exc:
        if extra_body:
            logger.warning(
                "[IMG] provider=grok-image aspect/resolution not applied reason=%s",
                _safe_img_reason(exc),
            )
            request_payload.pop("extra_body", None)
            return client_grok.images.generate(**request_payload)
        raise
    except Exception as exc:
        if extra_body and any(key in str(exc).lower() for key in ("aspect_ratio", "resolution", "extra_body")):
            logger.warning(
                "[IMG] provider=grok-image aspect/resolution not applied reason=%s",
                _safe_img_reason(exc),
            )
            request_payload.pop("extra_body", None)
            return client_grok.images.generate(**request_payload)
        raise


def _grok_image_content(title: str, hashtags: str) -> tuple[bytes, str, dict[str, Any]] | None:
    if not GROK_API_KEY:
        logger.warning("[IMG] provider=grok-image unavailable reason=missing GROK_API_KEY")
        return None

    prompt = build_image_prompt(title, hashtags)
    try:
        resp = _grok_image_request(prompt)
    except Exception as exc:
        logger.warning("[IMG] provider=grok-image failed reason=%s", _safe_img_reason(exc))
        return None

    raw_bytes = _image_result_bytes(resp, "grok-image")
    if not raw_bytes:
        return None

    local = _heroize_to_1536x1024(raw_bytes)
    if not local:
        logger.warning("[IMG] provider=grok-image failed reason=post_process_failed")
        return None

    content, filename = _read_temp_image(local)
    logger.info(
        "[IMG] provider=grok-image selected model=%s fallback=False aspect_ratio=%s resolution=%s",
        GROK_IMAGE_MODEL,
        GROK_IMAGE_ASPECT_RATIO,
        GROK_IMAGE_RESOLUTION,
    )
    return content, filename, {
        "provider": "grok-image",
        "query": "",
        "score": None,
        "credit_text": "",
        "openai_fallback_used": False,
        "image_model": GROK_IMAGE_MODEL,
    }


def _openai_fallback_enabled() -> bool:
    return (
        OPENAI_IMAGE_FALLBACK
        and _normalize_image_provider(IMAGE_FALLBACK_PROVIDER, default="openai") == "openai"
    )


def _generated_image_content(
    provider: str,
    title: str,
    hashtags: str,
    *,
    fallback_used: bool,
) -> tuple[bytes, str, dict[str, Any]] | None:
    provider = _normalize_image_provider(provider, default="openai")
    if provider == "grok":
        selected = _grok_image_content(title, hashtags)
        if selected:
            content, filename, meta = selected
            meta["openai_fallback_used"] = False
            return content, filename, meta
        return None

    selected = _openai_image_content(
        None,
        title,
        hashtags,
        force_generate=True,
        fallback_used=fallback_used,
    )
    return selected


def _post_with_retries(url: str, *, max_tries: int = 3, pause_s: int = 10, **kwargs) -> requests.Response:
    return wordpress_client.post_with_retries(
        session,
        url,
        max_tries=max_tries,
        pause_s=pause_s,
        retry_status=RETRY_STATUS,
        **kwargs,
    )


def _legacy_upload_image(url: str | None, title: str, hashtags: str, *, force_generate: bool | None = None) -> int | None:
    """
    Produce and upload a featured image to WordPress, returning the media id.

    Selection:
        - If force_generate is None, defaults based on USE_API_IMAGES (env/config).
        - If using feed URL and allowed: try edit_image_from_url() first.
        - Otherwise fall back to generate_image().

    Upload:
        - Detect MIME type from filename
        - POST to /wp/v2/media with content bytes
        - Return created media id

    Args:
        url: Optional source image URL from the feed.
        title: Article title (for prompt context and deterministic styling).
        hashtags: Hashtags (for topic context).
        force_generate: If True, skip edits and always generate a new image.

    Returns:
        int | None:
            WordPress media id on success, else None.
    """
    if force_generate is None:
        force_generate = (USE_API_IMAGES == 0)

    content, filename = None, None
    source_edit_skipped = bool(not force_generate and url and not _source_images_enabled())

    # A) If we’re allowed to use the feed URL, try EDITS first
    if not force_generate and url and _source_images_enabled():
        local = edit_image_from_url(url, title, hashtags)
        if local:
            with open(local, "rb") as fh:
                content = fh.read()
            filename = os.path.basename(local)
            try: os.unlink(local)
            except OSError: pass
            print("[IMG] Edited feed photo via gpt-image-1 (1024→1536x1024).")

    if source_edit_skipped:
        _log_source_images_disabled()

    # B) If no content yet, fall back to GENERATION
    if content is None:
        local = generate_image(title, hashtags)  # your existing gpt-image-1 or DALL·E-2 path
        if local:
            with open(local, "rb") as fh:
                content = fh.read()
            filename = os.path.basename(local)
            try: os.unlink(local)
            except OSError: pass
            print("[IMG] Generated image (fallback).")
        else:
            print("⚠️  No image available — posting without featured image.")
            return None

    # C) Upload to WP (unchanged)
    try:
        return upload_media(content, filename, post_with_retries=_post_with_retries)
    except Exception as exc:
        print(f"⚠️  Upload failed for {filename}: {exc}")
        return None


def _read_temp_image(local_path: str) -> tuple[bytes, str]:
    with open(local_path, "rb") as fh:
        content = fh.read()
    filename = os.path.basename(local_path)
    try:
        os.unlink(local_path)
    except OSError:
        pass
    return content, filename


def _openai_image_content(
    url: str | None,
    title: str,
    hashtags: str,
    *,
    force_generate: bool,
    fallback_used: bool,
    allow_source_edit: bool = False,
) -> tuple[bytes, str, dict[str, Any]] | None:
    source_edit_allowed = allow_source_edit and _source_images_enabled()
    if source_edit_allowed and not force_generate and url:
        local = edit_image_from_url(url, title, hashtags)
        if local:
            content, filename = _read_temp_image(local)
            logger.info("[IMG] provider=openai selected fallback=%s source_edit=True", fallback_used)
            return content, filename, {
                "provider": "openai",
                "query": "",
                "score": None,
                "credit_text": "",
                "openai_fallback_used": fallback_used,
                "source_edit": True,
            }
    elif allow_source_edit and not force_generate and url:
        _log_source_images_disabled()

    local = generate_image(title, hashtags)
    if local:
        content, filename = _read_temp_image(local)
        logger.info("[IMG] provider=openai selected fallback=%s source_edit=False", fallback_used)
        return content, filename, {
            "provider": "openai",
            "query": "",
            "score": None,
            "credit_text": "",
            "openai_fallback_used": fallback_used,
            "source_edit": False,
        }
    return None


def _source_image_content(url: str | None) -> tuple[bytes, str, dict[str, Any]] | None:
    if not _source_images_enabled():
        _log_source_images_disabled()
        return None
    if not url:
        return None
    downloaded = _download_external_hero_image(url, "source")
    if not downloaded:
        logger.info("[IMG] source image rejected or unavailable")
        return None
    content, dims = downloaded
    logger.info(
        "[IMG] provider selected=source query=%r score=%.2f dims=%sx%s",
        "",
        1.0,
        dims.get("width"),
        dims.get("height"),
    )
    return content, "source-image.jpg", {
        "provider": "source",
        "query": "",
        "score": 1.0,
        "credit_text": "",
        "openai_fallback_used": False,
        "width": dims.get("width"),
        "height": dims.get("height"),
    }


def _maybe_source_image_content(url: str | None) -> tuple[bytes, str, dict[str, Any]] | None:
    if not _source_images_enabled():
        _log_source_images_disabled()
        return None
    return _source_image_content(url)


def _stock_image_content_v1(article: dict[str, Any]) -> tuple[bytes, str, dict[str, Any]] | None:
    providers: tuple[str, ...] = ("pexels", "pixabay")
    candidate: StockImageCandidate | None = None

    while providers:
        candidate = find_stock_image(article, providers=providers)
        if not candidate:
            logger.info("[IMG] no stock image passed configured thresholds")
            return None

        downloaded = _download_external_hero_image(candidate.image_url, candidate.provider)
        if downloaded:
            break

        logger.info(
            "[IMG] accepted %s stock image could not be downloaded; trying next provider",
            candidate.provider,
        )
        current_index = providers.index(candidate.provider)
        providers = providers[current_index + 1 :]
    else:
        return None

    content, dims = downloaded
    logger.info(
        "[IMG] provider selected=%s query=%r score=%.2f credit=%r dims=%sx%s",
        candidate.provider,
        candidate.query,
        candidate.score,
        candidate.credit_name,
        dims.get("width"),
        dims.get("height"),
    )
    return content, f"{candidate.provider}-stock-image.jpg", {
        "provider": candidate.provider,
        "query": candidate.query,
        "score": candidate.score,
        "threshold": candidate.threshold,
        "credit_text": candidate.credit_text,
        "credit_name": candidate.credit_name,
        "credit_url": candidate.credit_url,
        "provider_asset_id": candidate.provider_asset_id,
        "asset_key": candidate.asset_key,
        'photo_description': candidate.photo_description,
        "image_url_hash": hashlib.sha256(candidate.image_url.encode("utf-8")).hexdigest(),
        "openai_fallback_used": False,
        "width": dims.get("width"),
        "height": dims.get("height"),
    }


def _stock_image_content_v2(
    article: dict[str, Any],
    *,
    context: dict[str, Any] | None = None,
    candidate_validator: Any = None,
) -> tuple[tuple[bytes, str, dict[str, Any]] | None, bool]:
    prepared_images: dict[int, tuple[bytes, dict[str, Any]]] = {}
    history = context.get('history') if context else None

    def prepare_hero(candidate: Any, downloaded: Any) -> bool | RescueValidationResult:
        '''Check the final crop before any Vision request or WordPress upload.'''
        converted = _cover_bytes_to_1536x1024(
            downloaded.content,
            min_width=IMAGE_MIN_WIDTH,
            min_height=IMAGE_MIN_HEIGHT,
        )
        if not converted:
            return False
        if history is not None and hashlib.sha256(converted[0]).hexdigest() in history.known.sha:
            return RescueValidationResult(False, 'duplicate_content')
        prepared_images[id(candidate)] = converted
        if candidate_validator is not None:
            return candidate_validator(candidate, downloaded, converted)
        return True

    if history is not None:
        result = search_images(article, post_download_validator=prepare_hero, published=history.known)
    else:
        result = search_images(article, post_download_validator=prepare_hero)
    if context is not None:
        context.update(result=result, prepare_hero=prepare_hero)
    candidate = result.candidate
    downloaded = result.downloaded
    if not candidate or not downloaded:
        return None, result.all_available_providers_exhausted

    converted = prepared_images.get(id(candidate))
    if not converted:
        logger.error("[IMG-V2] selected image missing prepared hero asset_key=%s", candidate.asset_key)
        return None, False
    return _candidate_stock_content(candidate, downloaded, converted), False


def _candidate_stock_content(candidate: Any, downloaded: Any, converted: Any) -> tuple[bytes, str, dict[str, Any]]:
    content, dims = converted
    metadata = {
        'prepared_sha256': hashlib.sha256(content).hexdigest(),
        'subject_text': getattr(candidate, 'subject_text', ''),
        "provider": candidate.provider,
        "asset_id": candidate.asset_id,
        "asset_key": candidate.asset_key,
        'photo_description': candidate.photo_description,
        "image_url": candidate.usable_url,
        "image_url_hash": candidate.url_hash,
        "canonical_source": candidate.canonical_source,
        "identity_aliases": list(candidate.identity_aliases),
        "source_page_url": candidate.source_page_url,
        "creator_name": candidate.creator_name,
        "creator_url": candidate.creator_url,
        "license_name": candidate.license_name,
        "license_version": candidate.license_version,
        "license_url": candidate.license_url,
        "attribution_text": candidate.attribution_text,
        "credit_text": candidate.attribution_text,
        "credit_name": candidate.creator_name,
        "credit_url": candidate.source_page_url,
        "provider_asset_id": candidate.asset_id,
        "content_sha256": downloaded.content_sha256,
        "perceptual_hash": downloaded.perceptual_hash,
        "query": candidate.query,
        "score": candidate.final_score,
        "threshold": candidate.provider_threshold,
        "openai_fallback_used": False,
        "width": dims.get("width"),
        "height": dims.get("height"),
    }
    if candidate.provider in {"openverse", "wikimedia"}:
        metadata["work_title"] = candidate.metadata.get("work_title") or candidate.metadata.get("title") or ""
        for field in (
            'creator_display_name', 'credit', 'attribution_notice', 'attribution_authoritative',
            'attribution_complete', 'flickr_source_url',
        ):
            if field in candidate.metadata:
                metadata[field] = candidate.metadata[field]
    if candidate.metadata.get("emergency_stock_rescue"):
        metadata.update(
            emergency_stock_rescue=True,
            emergency_original_rejection_reason=candidate.metadata.get("emergency_original_rejection_reason", ""),
            original_rejection=candidate.metadata.get("original_rejection", ""),
            emergency_rescue_tier=candidate.metadata.get("emergency_rescue_tier"),
            original_score=candidate.final_score,
            original_threshold=candidate.provider_threshold,
        )
    if candidate.metadata.get('stock_relevance'):
        metadata['stock_relevance'] = candidate.metadata['stock_relevance']
    return content, f"{candidate.provider}-search-image.jpg", metadata


def _search_stock_image_content(
    article: dict[str, Any],
    *,
    context: dict[str, Any] | None = None,
    candidate_validator: Any = None,
) -> tuple[tuple[bytes, str, dict[str, Any]] | None, bool]:
    if IMAGE_SEARCH_ENGINE == "v2":
        if context is not None or candidate_validator is not None:
            return _stock_image_content_v2(article, context=context, candidate_validator=candidate_validator)
        return _stock_image_content_v2(article)
    return _stock_image_content_v1(article), True


def _stock_image_content(article: dict[str, Any]) -> tuple[bytes, str, dict[str, Any]] | None:
    selected, _exhausted = _search_stock_image_content(article)
    return selected


def _generation_allowed_after_search(search_exhausted: bool) -> bool:
    '''V2 cannot buy an image when a stock search failed or stopped early.'''
    return IMAGE_SEARCH_ENGINE != 'v2' or search_exhausted


def _stock_generation_blocker(search: ImageSearchResult, summary: dict[str, Any]) -> str:
    '''Require affirmative exhaustion of every stock stage, even for mandatory media.'''
    if search.provider_failures:
        return 'stock_provider_error'
    if search.search_budget_exhausted:
        return 'stock_search_limit'
    if not search.providers_attempted or not _generation_allowed_after_search(search.all_available_providers_exhausted):
        return 'stock_search_incomplete'
    if not IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED or IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT <= 0:
        return 'stock_rescue_disabled'
    if not summary['emergency_completed'] or not summary['emergency_exhausted']:
        return 'stock_rescue_incomplete'
    if summary['stock_library_status'] != 'exhausted':
        return 'stock_library_' + summary['stock_library_status']
    return ''


def _upload_v2_stock_route(
    url: str | None,
    title: str,
    hashtags: str,
    article: dict[str, Any],
    image_meta: dict[str, Any],
    primary_generated_provider: str,
) -> tuple[int | None, dict[str, Any]]:
    '''Try strict stock, verified shared attachments and live rescue before generation.'''
    context: dict[str, Any] = {}
    ready: tuple[int | None, dict[str, Any]] | None = None
    vision_check: VisionCheck | None = None
    vision_rule = None
    generation_attempts: list[str] = []
    summary: dict[str, Any] = {
        "strict_stock_selected": False,
        "emergency_stock_rescue_attempted": False,
        "emergency_candidates_available": 0,
        "emergency_download_attempts": 0,
        "emergency_attempts": 0,
        'emergency_cached_finishes': 0,
        'emergency_exhausted': False,
        'stock_search_exhausted': False,
        'stock_library_status': 'not_attempted',
        'generation_blocked_reason': '',
        'generation_attempts': generation_attempts,
        'generation_succeeded': '',
        "emergency_completed": False,
        "emergency_selected": False,
        "emergency_selected_provider": "",
        "emergency_original_rejection_reason": "",
        "final_generation_rescue_allowed": False,
    }

    def generate(provider: str, *, fallback_used: bool) -> tuple[bytes, str, dict[str, Any]] | None:
        '''Record provider attempts and returned image bytes separately from WordPress upload.'''
        generation_attempts.append(provider)
        try:
            generated = _generated_image_content(provider, title, hashtags, fallback_used=fallback_used)
        except Exception as exc:
            logger.warning(
                '[IMG-V2] image generation failed provider=%s error_type=%s', provider, type(exc).__name__,
            )
            return None
        if not generated or not generated[0]:
            return None
        summary['generation_succeeded'] = provider
        return generated

    def finish(value: tuple[int | None, dict[str, Any]]) -> tuple[int | None, dict[str, Any]]:
        '''Record the single terminal result including separate stock, generation and upload outcomes.'''
        media_id, metadata = value
        metadata = {**image_meta, **metadata, **summary}
        if media_id:
            metadata.pop("featured_image_rejected_reason", None)
        metadata.update(final_image_source=metadata.get("provider") if media_id else "", final_image_failure=not bool(media_id))
        result = context.get("result")
        correlation = getattr(result, "article_correlation_id", "") or hashlib.sha256(
            str(article.get("id") or article.get("news_url") or title).encode("utf-8")
        ).hexdigest()[:12]
        reason = 'featured_image_selected' if media_id else 'final_image_failure'
        if media_id and metadata.get('stock_library_reused'):
            reason = 'stock_library_selected'
        elif media_id and metadata.get('emergency_stock_rescue'):
            reason = 'emergency_stock_selected'
        logger.log(
            logging.INFO if media_id else logging.ERROR,
            "[IMG-V2] image_terminal article=%s reason=%s strict_stock_selected=%s "
            "emergency_stock_rescue_attempted=%s emergency_candidates_available=%s emergency_download_attempts=%s "
            "emergency_attempts=%s emergency_completed=%s "
            "emergency_selected=%s emergency_selected_provider=%s emergency_original_rejection_reason=%s "
            'final_generation_rescue_allowed=%s final_image_source=%s final_image_failure=%s '
            'stock_relevance=%s emergency_cached_finishes=%s generation_attempts=%s generation_succeeded=%s '
            'stock_library_reused=%s '
            'stock_search_exhausted=%s emergency_exhausted=%s stock_library_status=%s generation_blocked_reason=%s',
            correlation, reason, metadata["strict_stock_selected"], metadata["emergency_stock_rescue_attempted"],
            metadata["emergency_candidates_available"], metadata["emergency_download_attempts"],
            metadata["emergency_attempts"], metadata["emergency_completed"],
            metadata["emergency_selected"], metadata["emergency_selected_provider"], metadata["emergency_original_rejection_reason"],
            metadata["final_generation_rescue_allowed"], metadata["final_image_source"], metadata["final_image_failure"],
            metadata.get('stock_relevance', ''), metadata['emergency_cached_finishes'],
            ','.join(generation_attempts) or 'none', metadata['generation_succeeded'] or 'none',
            bool(metadata.get('stock_library_reused')),
            metadata['stock_search_exhausted'], metadata['emergency_exhausted'], metadata['stock_library_status'],
            metadata['generation_blocked_reason'] or 'none',
        )
        return media_id, metadata

    def reject_stock_crop(content: bytes, metadata: dict[str, Any]) -> bool:
        '''Share one article budget and rejection history across all stock stages.'''
        nonlocal vision_check
        correlation = getattr(context.get("result"), "article_correlation_id", "") or article_correlation_id(article)
        provider, asset_id = metadata["provider"], metadata["asset_id"] or metadata["asset_key"]
        started_at = monotonic()
        try:
            if vision_check is None:
                vision_check = VisionCheck(
                    mode=STOCK_IMAGE_VISION_MODE,
                    api_key=GOOGLE_CLOUD_VISION_API_KEY,
                    monthly_limit=STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT,
                    state_dir=WRITABLE_STATE_DIR,
                    conflict_rule=vision_rule,
                    article_id=correlation,
                )
            decision = vision_check.check(content, provider=provider, asset_id=asset_id)
        except Exception:
            # An optional assessment failure must preserve this eligible candidate.
            decision = VisionDecision(
                mode=vision_check.mode if vision_check else "invalid",
                decision="abstain", reason="unexpected_error", status="unknown", units_reserved=None,
                latency_ms=round((monotonic() - started_at) * 1000),
                checked_at_utc=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            )
        route = 'rescue' if metadata.get('emergency_stock_rescue') else 'strict'
        if metadata.get('stock_library_reused'):
            route = 'library'
        decision.log(correlation, provider, asset_id, route=route)
        return decision.rejected

    def persist_candidate(candidate: Any, downloaded: Any, converted: Any) -> RescueValidationResult:
        nonlocal ready
        selected_image = _candidate_stock_content(candidate, downloaded, converted)
        if vision_rule:
            value = _upload_prepared_image(selected_image, article, image_meta, reject_stock_crop=reject_stock_crop)
        else:
            value = _upload_prepared_image(selected_image, article, image_meta)
        if value[0]:
            ready = value
            return RescueValidationResult(True)
        reason = value[1].get("featured_image_rejected_reason") or "media_upload_failed"
        image_meta["featured_image_rejected_reason"] = reason
        return RescueValidationResult(False, reason)

    if image_meta["priority"] == "source_first":
        source = _maybe_source_image_content(url)
        if source:
            value = _upload_prepared_image(source, article, image_meta)
            if value[0]:
                return finish(value)
            image_meta["featured_image_rejected_reason"] = value[1].get("featured_image_rejected_reason") or "media_upload_failed"

    if STOCK_IMAGE_VISION_MODE in {'shadow', 'enforce'} and STOCK_IMAGE_VISION_SCOPE == 'stock':
        vision_rule = build_stock_vision_rule(article)

    if (IMAGE_STOCK_LIBRARY_REUSE_ENABLED and IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED
            and IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT > 0):
        history = load_stock_history(WordPressPublisher._same_wordpress_origin, article_correlation_id(article))
        if history is None:
            # An unreadable history cannot establish freshness or library exhaustion.
            summary.update(stock_library_status='unavailable', generation_blocked_reason='stock_library_unavailable')
            return finish((None, image_meta))
        context['history'] = history

    selected, exhausted = _search_stock_image_content(
        article, context=context, candidate_validator=persist_candidate,
    )
    if ready:
        summary["strict_stock_selected"] = True
        return finish(ready)
    if selected:
        # Compatibility for callers replacing the selector seam: real V2
        # candidates have already passed persistence inside the validator.
        value = _upload_prepared_image(selected, article, image_meta)
        if value[0]:
            summary["strict_stock_selected"] = True
            return finish(value)
        image_meta["featured_image_rejected_reason"] = value[1].get("featured_image_rejected_reason") or "media_upload_failed"

    strict_result = context.get("result") or ImageSearchResult(all_available_providers_exhausted=exhausted)
    summary['stock_search_exhausted'] = strict_result.all_available_providers_exhausted
    if (STOCK_IMAGE_VISION_SCOPE == 'rescue' and STOCK_IMAGE_VISION_MODE != 'off'
            and IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED):
        topic = classify_vision_topic(article)
        if topic in {"hardware_wallet", "financial_record"}:
            vision_rule = build_vision_conflict_rule(topic)
    # Live rescue uploads during validation. Check eligible shared media first,
    # while retaining the fresh search evidence for conflicts and cooldowns.
    if not IMAGE_STOCK_LIBRARY_REUSE_ENABLED:
        summary['stock_library_status'] = 'disabled'
    elif IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED and IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT > 0:
        library = reuse_published_stock(
            article, strict_result, history=context['history'],
            reject_crop=reject_stock_crop if vision_rule else None,
        )
        summary['stock_library_status'] = library.status
        if library.selected:
            return finish(library.selected)

    rescue_result = rescue_images(
        strict_result,
        post_download_validator=context.get('prepare_hero'),
        enabled=IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED,
        limit=IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT,
    )
    summary.update(rescue_result.emergency_summary)
    if ready:
        return finish(ready)

    summary['generation_blocked_reason'] = _stock_generation_blocker(strict_result, summary)
    generation_allowed = not summary['generation_blocked_reason']
    if not generation_allowed and (IMAGE_GENERATION_ON_PROVIDER_ERROR or not IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED):
        logger.warning(
            '[IMG-V2] ignoring generation override article=%s reason=%s',
            strict_result.article_correlation_id, summary['generation_blocked_reason'],
        )
    final_rescue_allowed = IMAGE_REQUIRE_FEATURED_IMAGE and generation_allowed
    summary['final_generation_rescue_allowed'] = final_rescue_allowed
    if final_rescue_allowed:
        logger.info('[IMG-V2] final_generation_rescue_allowed=true stock_stages_exhausted=true')
        for provider in ("grok", "openai"):
            selected = generate(provider, fallback_used=provider == 'openai')
            if selected:
                return finish(_upload_prepared_image(selected, article, image_meta))
        return finish((None, image_meta))

    selected = None
    if image_meta["mode"] == "stock":
        if generation_allowed and _openai_fallback_enabled():
            selected = generate('openai', fallback_used=True)
    else:
        if generation_allowed:
            selected = generate(primary_generated_provider, fallback_used=False)
        if not selected and USE_SOURCE_IMAGES and image_meta["priority"] == "stock_first":
            selected = _maybe_source_image_content(url)
        if not selected and generation_allowed and _openai_fallback_enabled() and primary_generated_provider != "openai":
            selected = generate('openai', fallback_used=True)
    if not selected:
        return finish((None, image_meta))
    return finish(_upload_prepared_image(selected, article, image_meta))


def upload_image(
    url: str | None,
    title: str,
    hashtags: str,
    *,
    article: dict[str, Any] | None = None,
    force_generate: bool | None = None,
) -> tuple[int | None, dict[str, Any]]:
    """
    Select, prepare, and upload a featured image to WordPress.

    Modes:
        openai: OpenAI image generation only.
        hybrid: priority-driven stock/source/generated selection with fallback.
        stock: Pexels/Pixabay with optional OpenAI fallback.
        source: source/feed image, with optional OpenAI fallback.
    """
    if force_generate is None:
        force_generate = (USE_API_IMAGES == 0)

    mode = (IMAGE_SOURCE_MODE or "hybrid").strip().lower()
    if mode not in {"openai", "hybrid", "stock", "source"}:
        logger.warning("[IMG] unknown IMAGE_SOURCE_MODE=%r; using hybrid", mode)
        mode = "hybrid"

    priority = (IMAGE_SOURCE_PRIORITY or "stock_first").strip().lower()
    if priority not in {"stock_first", "source_first", "openai_only", "grok_only"}:
        logger.warning("[IMG] unknown IMAGE_SOURCE_PRIORITY=%r; using stock_first", priority)
        priority = "stock_first"

    image_meta: dict[str, Any] = {
        "mode": mode,
        "priority": priority,
        "provider": None,
        "query": "",
        "score": None,
        "credit_text": "",
        "openai_fallback_used": False,
    }
    article_context = dict(article or {})
    article_context.setdefault("title", title)
    article_context.setdefault("hashtags", hashtags)

    primary_generated_provider = _normalize_image_provider(PRIMARY_IMAGE_PROVIDER, default="grok")
    fallback_generated_provider = _normalize_image_provider(IMAGE_FALLBACK_PROVIDER, default="openai")
    selected: tuple[bytes, str, dict[str, Any]] | None = None
    search_exhausted = True
    generation_allowed = True
    stock_search_attempted = False
    logger.info(
        "[IMG] mode=%s priority=%s use_source_images=%s primary=%s fallback=%s",
        mode,
        priority,
        _source_images_enabled(),
        primary_generated_provider,
        fallback_generated_provider,
    )

    if IMAGE_SEARCH_ENGINE == "v2" and mode in {"hybrid", "stock"} and priority not in {"openai_only", "grok_only"}:
        return _upload_v2_stock_route(url, title, hashtags, article_context, image_meta, primary_generated_provider)

    if mode == "openai" or priority == "openai_only":
        selected = _generated_image_content("openai", title, hashtags, fallback_used=False)
    elif priority == "grok_only":
        selected = _generated_image_content("grok", title, hashtags, fallback_used=False)
        if not selected and _openai_fallback_enabled():
            logger.info("[IMG] provider=grok-image failed; trying provider=openai")
            selected = _generated_image_content("openai", title, hashtags, fallback_used=True)
    elif mode == "source":
        selected = _maybe_source_image_content(url)
        if not selected and _openai_fallback_enabled():
            logger.info("[IMG] provider=source failed; trying provider=openai")
            selected = _generated_image_content("openai", title, hashtags, fallback_used=True)
    elif mode == "stock":
        if priority == "source_first":
            selected = _maybe_source_image_content(url)
        if not selected:
            stock_search_attempted = True
            selected, search_exhausted = _search_stock_image_content(article_context)
        if not selected:
            generation_allowed = _generation_allowed_after_search(search_exhausted)
        if not selected and generation_allowed and _openai_fallback_enabled():
            logger.info("[IMG] provider=stock failed; trying provider=openai")
            selected = _generated_image_content("openai", title, hashtags, fallback_used=True)
    else:
        if priority == "source_first":
            selected = _maybe_source_image_content(url)

        if not selected:
            stock_search_attempted = True
            selected, search_exhausted = _search_stock_image_content(article_context)

        if not selected:
            generation_allowed = _generation_allowed_after_search(search_exhausted)

        if not selected and generation_allowed:
            logger.info(
                "[IMG] stock image unavailable; trying provider=%s",
                "grok-image" if primary_generated_provider == "grok" else primary_generated_provider,
            )
            logger.info(
                "[IMG] no fresh stock image passed thresholds; continuing to generated image provider=%s",
                "grok-image" if primary_generated_provider == "grok" else primary_generated_provider,
            )
            selected = _generated_image_content(
                primary_generated_provider,
                title,
                hashtags,
                fallback_used=False,
            )

        if not selected and USE_SOURCE_IMAGES and priority == "stock_first":
            selected = _maybe_source_image_content(url)

        if (
            not selected
            and generation_allowed
            and _openai_fallback_enabled()
            and primary_generated_provider != "openai"
        ):
            if primary_generated_provider == "grok":
                logger.info("[IMG] provider=grok-image failed; trying provider=openai")
            else:
                logger.info(
                    "[IMG] provider=%s failed; trying provider=openai",
                    primary_generated_provider,
                )
            selected = _generated_image_content("openai", title, hashtags, fallback_used=True)

        if not selected and not _openai_fallback_enabled():
            logger.info("[IMG] OpenAI image fallback disabled mode=%s priority=%s", mode, priority)

    if not selected:
        print("No image available - posting without featured image.")
        media_id, final_meta = None, image_meta
    else:
        media_id, final_meta = _upload_prepared_image(selected, article_context, image_meta)

    if stock_search_attempted:
        logger.info(
            '[IMG] stock_terminal article=%s final_image_source=%s selected_asset_key=%s final_image_failure=%s',
            article_correlation_id(article_context), (final_meta.get('provider') or '') if media_id else '',
            final_meta.get('asset_key') or '', not bool(media_id),
        )
    return media_id, final_meta


def _upload_prepared_image(
    selected: tuple[bytes, str, dict[str, Any]],
    article_context: dict[str, Any],
    image_meta: dict[str, Any],
    *,
    reject_stock_crop: Callable[[bytes, dict[str, Any]], bool] | None = None,
) -> tuple[int | None, dict[str, Any]]:
    content, filename, selected_meta = selected
    image_meta = dict(image_meta)
    image_meta.update(selected_meta)

    required_attribution = image_meta.get("provider") in {"pexels", "pixabay", "openverse", "wikimedia"}
    credit_text = image_meta.get("credit_text") or image_meta.get("attribution_text") or ""
    public_caption = credit_text
    attachment_description = credit_text
    if required_attribution:
        try:
            wordpress_media.validate_required_attribution(credit_text)
            image_meta["provider_attribution_text"] = credit_text
            if normalize_license_name(image_meta.get("license_name")) == "cc-by":
                credit_text += "\nChanges: cropped and resized for publication."
            wordpress_media.validate_required_attribution(credit_text)
            public_caption = attachment_description = credit_text
            if image_meta.get("provider") in {"openverse", "wikimedia"}:
                public_caption, attachment_description = build_public_attribution(image_meta, credit_text, modified=True)
                image_meta["public_attribution_caption"] = public_caption
        except wordpress_media.MediaMetadataError as exc:
            image_meta["featured_image_rejected_reason"] = exc.reason
            logger.warning("[IMG] stock attribution rejected reason=%s", exc.reason)
            return None, image_meta
        image_meta["credit_text"] = credit_text
        image_meta["attribution_text"] = credit_text

    if reject_stock_crop is not None and reject_stock_crop(content, image_meta):
        image_meta["featured_image_rejected_reason"] = VISION_CONTEXT_MISMATCH
        return None, image_meta

    media_id: int | None = None
    try:
        media_id = upload_media(
            content,
            filename,
            post_with_retries=_post_with_retries,
        )
        logger.info(
            "[IMG] uploaded media_id=%s provider=%s mode=%s query=%r score=%s fallback=%s",
            media_id,
            image_meta.get("provider"),
            image_meta.get("mode"),
            image_meta.get("query"),
            image_meta.get("score"),
            image_meta.get("openai_fallback_used"),
        )
        alt_text = article_context.get('seo_focus') or article_context.get('title') or ''
        if required_attribution:
            alt_text = normalize_photo_description(selected_meta.get('photo_description'))
        metadata_saved = set_media_details(
            media_id,
            alt_text,
            caption=public_caption or None,
            description=attachment_description or None,
            required_attribution=required_attribution,
        )
        if required_attribution and not metadata_saved:
            raise wordpress_media.MediaMetadataError("metadata_update_failed")
        return media_id, image_meta
    except wordpress_media.MediaMetadataError as exc:
        image_meta["featured_image_rejected_reason"] = exc.reason
        logger.warning(
            "[IMG] stock featured image rejected media_id=%s reason=%s",
            media_id,
            exc.reason,
        )
        return None, image_meta
    except Exception as exc:
        image_meta["featured_image_rejected_reason"] = "media_upload_failed"
        logger.warning("[IMG] image upload failed media_id=%s error_type=%s", media_id, type(exc).__name__)
        return None, image_meta


class _LinkableText(HTMLParser):
    '''Locate prose without reserializing source markup or existing citations.'''

    _IGNORED = frozenset({
        'a', 'script', 'style', 'noscript', 'template', 'iframe', 'object',
        'svg', 'math', 'textarea', 'title', 'head',
    })
    _VOID = frozenset({
        'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
        'meta', 'param', 'source', 'track', 'wbr',
    })

    def __init__(self, text: str, category_url: str | None) -> None:
        super().__init__(convert_charrefs=False)
        self._line_offsets = [0] + [match.end() for match in re.finditer('\n', text)]
        self._ignored: list[str] = []
        self.category_url = category_url
        self.category_linked = False
        self.spans: list[tuple[int, int]] = []
        self._text = text
        self._visible_parts: list[tuple[int, int, str]] = []
        self._anchor_start: tuple[int, int] | None = None
        self._anchor_edges: dict[int, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == 'a' and not self._ignored and _CUSTOM_REFERRALS:
            line, column = self.getpos()
            start = self._line_offsets[line - 1] + column
            self._anchor_start = (start, start + len(self.get_starttag_text()))
        if not self._ignored and tag == 'a' and self.category_url is not None:
            href = attributes.get('href')
            if href == self.category_url or (
                isinstance(href, str)
                and WordPressPublisher._same_wordpress_origin(href)
                and urlsplit(href).path == self.category_url
            ):
                self.category_linked = True
        if tag not in self._VOID and (self._ignored or tag in self._IGNORED or 'hidden' in attributes):
            self._ignored.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == 'a' and self._anchor_start is not None and self._ignored == ['a']:
            line, column = self.getpos()
            close = self._line_offsets[line - 1] + column
            start, label_start = self._anchor_start
            label = self._text[label_start:close]
            if label and '<' not in label:
                visible = unescape(label)
                if visible:
                    self._anchor_edges[start] = visible[0]
                    self._anchor_edges[self._text.index('>', close) + 1] = visible[-1]
            self._anchor_start = None
        for index in range(len(self._ignored) - 1, -1, -1):
            if self._ignored[index] == tag:
                del self._ignored[index:]
                break

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            line, column = self.getpos()
            start = self._line_offsets[line - 1] + column
            self.spans.append((start, start + len(data)))
            if _CUSTOM_REFERRALS:
                self._visible_parts.append((start, start + len(data), data))

    def _handle_reference(self, reference: str) -> None:
        if self._ignored or not _CUSTOM_REFERRALS:
            return
        line, column = self.getpos()
        start = self._line_offsets[line - 1] + column
        end = start + len(reference)
        if self._text[end:end + 1] == ';':
            end += 1
        self._visible_parts.append((start, end, unescape(self._text[start:end])))

    def handle_entityref(self, name: str) -> None:
        self._handle_reference(f'&{name}')

    def handle_charref(self, name: str) -> None:
        self._handle_reference(f'&#{name}')

    def visible_runs(self) -> Iterator[tuple[str, list[int | None]]]:
        '''Map decoded custom-name candidates back to their original HTML offsets.'''
        parts: list[str] = []
        offsets: list[int | None] = []
        for start, end, visible in self._visible_parts:
            if not offsets or offsets[-1] != start:
                if parts:
                    yield self._with_link_context(''.join(parts), offsets)
                parts, offsets = [], [start]
            parts.append(visible)
            if len(visible) == end - start:
                offsets.extend(range(start + 1, end + 1))
            elif visible:
                offsets.extend([None] * (len(visible) - 1))
                offsets.append(end)
            else:
                offsets[-1] = end
        if parts:
            yield self._with_link_context(''.join(parts), offsets)

    def _with_link_context(self, visible: str, offsets: list[int | None]) -> tuple[str, list[int | None]]:
        '''Keep word boundaries next to links created on an earlier pass.'''
        before, after = self._anchor_edges.get(offsets[0]), self._anchor_edges.get(offsets[-1])
        if before:
            visible = before + visible
            offsets.insert(0, None)
        if after:
            visible += after
            offsets.append(None)
        return visible, offsets


def _brand_anchor(label: str, destination: str, *, sponsored: bool) -> str:
    '''Wrap original label HTML with the validated, escaped destination.'''
    rel = 'noopener sponsored' if sponsored else 'noopener'
    return f'<a href="{escape(destination, quote=True)}" target="_blank" rel="{rel}">{label}</a>'


def link_markets(text: str, *, primary_category: str | None = None) -> str:
    '''Link configured brands and at most one category mention in unlinked prose.

    Apply offset edits to text nodes only, keeping all other HTML byte-for-byte.
    Inspect existing category destinations before inserting so a repeated pass
    leaves later category mentions alone, even when the existing link is last.
    '''
    category_url = f'/category/{slugify(primary_category)}/' if primary_category else None
    parser = _LinkableText(text, category_url)
    parser.feed(text)
    parser.close()
    category_linked = parser.category_linked
    market_pattern = re.compile(r'\b(?:' + '|'.join(map(re.escape, MARKET_LINKS)) + r')\b')
    replacements: list[tuple[int, int, str]] = []
    brand_matches: list[tuple[int, int, int, str]] = []
    for start, end in parser.spans:
        prose = text[start:end]
        category_start = prose.find(primary_category) if primary_category and not category_linked else -1
        category_end = category_start + len(primary_category or '')
        if category_start >= 0:
            replacements.append((
                start + category_start, start + category_end,
                f'<a href="{category_url}">{primary_category}</a>',
            ))
            category_linked = True
        for match in market_pattern.finditer(prose):
            name = match.group()
            destination = MARKET_REFERRAL_URLS.get(name, MARKET_LINKS[name])
            brand_matches.append((
                len(name), start + match.start(), start + match.end(),
                _brand_anchor(name, destination, sponsored=name in MARKET_REFERRAL_URLS),
            ))
    for prose, offsets in parser.visible_runs():
        for pattern, destination in _CUSTOM_REFERRALS:
            for match in pattern.finditer(prose):
                start, end = offsets[match.start(1)], offsets[match.end(1)]
                if start is not None and end is not None:
                    brand_matches.append((
                        len(match[1]), start, end,
                        _brand_anchor(text[start:end], destination, sponsored=True),
                    ))
    # Reserve the category first, then choose the longest disjoint brand matches.
    occupied = bytearray(len(text))
    for start, end, _anchor in replacements:
        occupied[start:end] = b'\x01' * (end - start)
    for _length, start, end, anchor in sorted(brand_matches, key=lambda item: (-item[0], item[1])):
        if not any(occupied[start:end]):
            replacements.append((start, end, anchor))
            occupied[start:end] = b'\x01' * (end - start)
    for start, end, replacement in sorted(replacements, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


class WordPressPublisher:
    """Publish one prepared article through the current WordPress behavior."""

    def reconcile(
        self,
        article: PublicationArticle,
        context: PublicationContext,
    ) -> PublicationResult | None:
        '''Recover a saved application post ID through its owning REST API.'''
        post_id = context.existing_external_id
        if post_id is None:
            if context.creation_is_fresh is True:
                return None
            code = 'post_identity_manual_reconciliation_required'
            logger.error(
                '[WP-IDEMPOTENCY] rich_article_id=%s decision=manual-reconciliation code=%s',
                context.rich_article_id, code,
            )
            return PublicationResult(
                success=False, external_url=context.existing_external_url, error=code,
            )
        post_url = context.existing_external_url
        if type(post_id) is not int or post_id <= 0:
            return self._metadata_failure(
                post_id, post_url,
                wordpress_seo.MetadataSyncError('post_reconcile_invalid_id'),
                reconciled=True,
            )
        if post_url and not self._same_wordpress_origin(post_url):
            return self._metadata_failure(
                post_id, post_url,
                wordpress_seo.MetadataSyncError('post_reconcile_site_mismatch'),
                reconciled=True,
            )
        try:
            response = session.get(
                f'{WP_API_URL}/wp-json/wp/v2/posts/{post_id}',
                params={'context': 'edit', '_fields': 'id,link,type,status'},
                timeout=wordpress_client.WP_HTTP_TIMEOUT,
            )
            if response.status_code != 200:
                raise wordpress_seo.MetadataSyncError(
                    f'post_reconcile_http_status:{response.status_code}',
                )
            try:
                payload = response.json()
            except ValueError as exc:
                raise wordpress_seo.MetadataSyncError('post_reconcile_invalid_json') from exc
            if not isinstance(payload, dict) or type(payload.get('id')) is not int or payload['id'] != post_id:
                raise wordpress_seo.MetadataSyncError('post_reconcile_id_mismatch')
            if payload.get('type') != 'post' or not isinstance(payload.get('status'), str) or not payload['status'] or payload['status'] == 'trash':
                raise wordpress_seo.MetadataSyncError('post_reconcile_invalid_post')
            returned_url = payload.get('link')
            if not isinstance(returned_url, str) or not self._same_wordpress_origin(returned_url):
                raise wordpress_seo.MetadataSyncError('post_reconcile_site_mismatch')
            post_url = returned_url
            if context.persist_external_state is not None:
                try:
                    context.persist_external_state(post_id, post_url)
                except Exception as exc:
                    logger.error(
                        '[WP-RECONCILE] wp_post_id=%s decision=identity-incomplete error_type=%s',
                        post_id, type(exc).__name__,
                    )
                    return PublicationResult(
                        success=False, external_id=post_id, external_url=post_url,
                        reconciled=True, error=f'post_identity_persist:{type(exc).__name__}',
                    )
            self._write_yoast(post_id, article)
        except requests.RequestException as exc:
            return self._metadata_failure(
                post_id, post_url,
                wordpress_seo.MetadataSyncError(f'post_reconcile_transport:{type(exc).__name__}'),
                reconciled=True,
            )
        except wordpress_seo.MetadataSyncError as exc:
            return self._metadata_failure(post_id, post_url, exc, reconciled=True)

        logger.info(
            '[WP-RECONCILE] rich_article_id=%s wp_post_id=%s source=rest decision=complete',
            context.rich_article_id,
            post_id,
        )
        return PublicationResult(
            success=True,
            external_id=post_id,
            external_url=post_url,
            reconciled=True,
        )

    @staticmethod
    def _same_wordpress_origin(post_url: str) -> bool:
        '''Reject saved IDs whose captured URL belongs to another site.'''
        try:
            post = urlsplit(post_url)
            target = urlsplit(WP_API_URL)
            return (
                post.scheme.lower() in ('http', 'https')
                and post.scheme.lower() == target.scheme.lower()
                and post.hostname is not None
                and post.hostname == target.hostname
                and (post.port or (443 if post.scheme.lower() == 'https' else 80))
                    == (target.port or (443 if target.scheme.lower() == 'https' else 80))
                and post.username is None
                and post.password is None
            )
        except ValueError:
            return False

    def external_media_exists(self, external_id: int) -> bool:
        with mysql.connector.connect(**WP_DB_CONFIG) as wp_conn:
            return wordpress_persistence.media_exists(wp_conn, external_id)

    def validate_shared_stock(
        self, external_id: int, metadata: dict[str, Any], article: dict[str, Any],
    ) -> bool:
        '''Recheck relevance, cooldown, attachment, credit and crop before a pending post.'''
        from .stock_attachment import load_stock_attachment

        digest = metadata.get('prepared_sha256')
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            return False
        history = load_stock_history(self._same_wordpress_origin, article_correlation_id(article))
        if history is None:
            return False
        if not saved_stock_eligible(history, external_id, metadata, article):
            logger.info('[IMG-LIBRARY] retry_ineligible media_id=%s', external_id)
            return False
        return load_stock_attachment(external_id, metadata) is not None

    def find_external_media(self, publication_key: str) -> int | None:
        with mysql.connector.connect(**WP_DB_CONFIG) as wp_conn:
            found = wordpress_persistence.find_media_by_publication_key(
                wp_conn,
                publication_key,
            )
        return int(found["ID"]) if found else None

    def persist_external_media_identity(self, external_id: int, publication_key: str) -> None:
        with mysql.connector.connect(**WP_DB_CONFIG) as wp_conn:
            wordpress_persistence.write_media_publication_key(
                wp_conn,
                external_id,
                publication_key,
            )

    @staticmethod
    def _write_publication_identity(
        wp_conn: Any,
        post_id: int,
        context: PublicationContext,
    ) -> None:
        if not context.publication_key:
            return
        wordpress_persistence.write_publication_metadata(
            wp_conn,
            post_id,
            {
                wordpress_persistence.PUBLICATION_KEY_META: context.publication_key,
                wordpress_persistence.RAW_ARTICLE_ID_META: context.raw_article_id,
                wordpress_persistence.RICH_ARTICLE_ID_META: context.rich_article_id,
                wordpress_persistence.SOURCE_URL_META: context.source_url,
            },
        )

    @staticmethod
    def _validate_yoast(article: PublicationArticle) -> None:
        '''Reject incomplete SEO fields before creating a new post.'''
        wordpress_seo.validate_yoast_metadata(
            focus_keyword=article.seo_focus,
            description=article.seo_description,
            title=article.seo_title if article.seo_title is not None else article.title,
            canonical_url=article.canonical_url,
        )

    @staticmethod
    def _write_yoast(post_id: int, article: PublicationArticle) -> None:
        '''Keep native fields separate from the three registered Yoast fields.'''
        write_yoast_metadata(
            session,
            post_id,
            focus_keyword=article.seo_focus,
            description=article.seo_description,
            title=article.seo_title if article.seo_title is not None else article.title,
            canonical_url=article.canonical_url,
        )

    @staticmethod
    def _metadata_failure(
        post_id: int | None,
        post_url: str | None,
        error: wordpress_seo.MetadataSyncError,
        *,
        created: bool = False,
        reconciled: bool = False,
        media_id: int | None = None,
    ) -> PublicationResult:
        '''Expose partial success while retaining the known publication identity.'''
        logger.error(
            '[WP-SEO] wp_post_id=%s created=%s reconciled=%s decision=incomplete code=%s',
            post_id,
            created,
            reconciled,
            error.code,
        )
        return PublicationResult(
            success=False,
            external_id=post_id,
            external_url=post_url,
            media_external_id=media_id,
            created=created,
            reconciled=reconciled,
            error=error.code,
        )

    def publish(
        self,
        article: PublicationArticle,
        image: PublicationImage | None,
        context: PublicationContext,
    ) -> PublicationResult:
        try:
            self._validate_yoast(article)
        except wordpress_seo.MetadataSyncError as exc:
            return self._metadata_failure(
                context.existing_external_id, context.existing_external_url, exc,
            )
        reconciled = self.reconcile(article, context)
        if reconciled is not None:
            return reconciled

        try:
            observe_public_copy(
                article.html_content, mode=PUBLIC_COPY_GATE_MODE, stage='pre_create',
                raw_article_id=context.raw_article_id, rich_article_id=context.rich_article_id,
            )
        except Exception:
            # Existing identity, CREATE and metadata behavior cannot depend on shadow telemetry.
            pass

        cat_names = [
            category.strip()
            for category in article.categories.split(",")
            if category.strip()
        ]
        category_ids = [ensure_category(name) for name in cat_names]

        slug_source = article.slug_candidate or article.title
        with_links_content = link_markets(article.html_content, primary_category=cat_names[0])

        schedule_at_utc = context.published_at_utc

        if article.schema_jsonld:
            with_links_content += (
                f'\n<script type="application/ld+json">'
                f"{article.schema_jsonld}</script>\n"
            )

        post_data = {
            "title": article.title,
            "content": with_links_content,
            "status": "publish",
            "slug": slugify(slug_source)[:80],
            "date_gmt": schedule_at_utc.strftime("%Y-%m-%dT%H:%M:%S"),
            "categories": category_ids,
            "tags": [
                ensure_term(tag.strip(), "tags")
                for tag in article.tags.split(",")
                if tag.strip()
            ],
        }
        if article.excerpt is not None:
            post_data['excerpt'] = article.excerpt
        if image:
            post_data["featured_media"] = image.external_id

        if context.pre_create_duplicate_guard is not None:
            context.pre_create_duplicate_guard()

        capacity_repository = None
        if PUBLISH_DAILY_HARD_CAP_ENABLED or context.authorize_capacity_create is not None:
            try:
                if context.authorize_capacity_create is not None:
                    publication_at = context.authorize_capacity_create()
                else:
                    capacity_repository = CapacityRepository(PUBLISH_DAILY_HARD_CAP)
                    publication_at = capacity_repository.begin_create(
                        context.rich_article_id, context.publication_key,
                    )
            except CapacityAlreadyAttempted:
                return PublicationResult(
                    success=False, error='post_identity_manual_reconciliation_required',
                )
            except (CapacityUnavailable, ValueError, TypeError):
                logger.error('[PUBLICATION-CAPACITY] phase=create decision=deferred reason=%s', CAPACITY_UNAVAILABLE)
                return PublicationResult(success=False, deferred=True, error=CAPACITY_UNAVAILABLE)
            if publication_at is None:
                logger.info('[PUBLICATION-CAPACITY] phase=create decision=deferred reason=%s', QUOTA_EXHAUSTED)
                return PublicationResult(success=False, deferred=True, error=QUOTA_EXHAUSTED)
            schedule_at_utc = publication_at
            post_data['date_gmt'] = publication_at.strftime('%Y-%m-%dT%H:%M:%S')

        if context.persist_creation_intent is not None:
            try:
                context.persist_creation_intent()
            except Exception as exc:
                code = f'post_creation_intent_persist:{type(exc).__name__}'
                logger.error('[WP-IDEMPOTENCY] decision=creation-blocked code=%s', code)
                return PublicationResult(success=False, error=code)

        local_when = schedule_at_utc.astimezone(timezone(timedelta(hours=2)))
        print(
            f"Publishing: {article.title!r} — UTC {schedule_at_utc:%Y-%m-%d %H:%M:%S} "
            f"(Local {local_when:%Y-%m-%d %H:%M:%S})"
        )
        response = session.post(
            f"{WP_API_URL}/wp-json/wp/v2/posts",
            json=post_data,
            timeout=wordpress_client.WP_HTTP_TIMEOUT,
        )
        if response.status_code != 201:
            error_code = f'post_create_http_status:{response.status_code}'
            logger.error('[WP-PUBLISH] decision=failed code=%s', error_code)
            return PublicationResult(success=False, error=error_code)

        response_payload = response.json()
        post_id = response_payload["id"]
        post_url = response_payload.get("link")
        logger.info('[WP-PUBLISH] wp_post_id=%s decision=post-created', post_id)

        if context.persist_external_state is not None:
            try:
                context.persist_external_state(post_id, post_url)
            except Exception as exc:
                logger.error(
                    '[WP-PUBLISH] wp_post_id=%s decision=identity-incomplete error_type=%s',
                    post_id,
                    type(exc).__name__,
                )
                return PublicationResult(
                    success=False,
                    external_id=post_id,
                    external_url=post_url,
                    media_external_id=image.external_id if image else None,
                    created=True,
                    error=f'post_identity_persist:{type(exc).__name__}',
                )

        if capacity_repository is not None:
            try:
                capacity_repository.record_created(context.rich_article_id, context.publication_key, post_id)
            except CapacityUnavailable:
                logger.error('[PUBLICATION-CAPACITY] wp_post_id=%s decision=identity-record-pending', post_id)

        if image:
            record_image_usage(image.metadata, post_id, article.title)

        try:
            self._write_yoast(post_id, article)
        except wordpress_seo.MetadataSyncError as exc:
            return self._metadata_failure(
                post_id, post_url, exc, created=True,
                media_id=image.external_id if image else None,
            )

        logger.info('[WP-SEO] wp_post_id=%s decision=metadata-sync-complete', post_id)
        return PublicationResult(
            success=True,
            external_id=post_id,
            external_url=post_url,
            media_external_id=(image.external_id if image else None),
            created=True,
        )


# ---------- Main publisher ---------------------------------------------------
def _prepare_publication_image(item: Mapping[str, Any]) -> tuple[int | None, dict[str, Any]]:
    '''Stop automatic V2 publication when its required image route fails.'''
    media_id, metadata = upload_image(
        item.get('image_url'),
        title=item['title'],
        hashtags=item.get('hashtags', ''),
        article=dict(item),
    )
    if (
        IMAGE_REQUIRE_FEATURED_IMAGE and IMAGE_SEARCH_ENGINE == 'v2'
        and metadata.get('mode', IMAGE_SOURCE_MODE) in {'hybrid', 'stock'}
        and metadata.get('priority', IMAGE_SOURCE_PRIORITY) not in {'grok_only', 'openai_only'}
        and (type(media_id) is not int or media_id <= 0 or metadata.get('final_image_failure') is True)
    ):
        raise RequiredFeaturedImageUnavailable(RequiredFeaturedImageUnavailable.code)
    return media_id, metadata


def publish_news_to_wp() -> dict[str, int | str]:
    """
    Publish due enriched news items to WordPress (featured image + Yoast SEO meta).

    Concurrency:
        - Uses MySQL named lock 'wp_publisher_lock' to prevent overlap.

    Flow:
        1) Acquire lock or exit.
        2) Count due items (_count_due_now); exit if none.
        3) Fetch due items (fetch_unpublished) capped by PUBLISH_BATCH_MAX.
        4) For each item:
            - Upload/edit/generate featured image (upload_image)
            - Set media alt text (set_media_alt)
            - Ensure categories exist (ensure_category)
            - Link exchange names in HTML (link_markets)
            - Optionally embed schema_jsonld as a <script type="application/ld+json"> block
            - POST to /wp/v2/posts with:
                title, content, status=publish, slug, date_gmt, categories, tags
            - Persist publication identity, update registered Yoast REST metadata,
              and verify authenticated readback before completing publication.
            - Mark item published in rich_crpytonews (mark_news_as_published)
        5) Release lock in finally.

    Args:
        None

    Returns:
        A bounded operational status and attempted/succeeded/failed counters.
    """
    # single-run guard (prevents overlapping scheduler/API runs)
    lock_conn = None
    lock_acquired = False
    try:
        lock_conn = mysql.connector.connect(**DB_CONFIG)
        if not _get_lock(lock_conn, "wp_publisher_lock", 1):
            lock_holder = None
            try:
                cur_lock = lock_conn.cursor()
                cur_lock.execute("SELECT IS_USED_LOCK(%s)", ("wp_publisher_lock",))
                lock_holder = (cur_lock.fetchone() or (None,))[0]
                cur_lock.close()
            except Exception as exc:
                print(f"[WP] Could not inspect advisory lock 'wp_publisher_lock': {exc}")
            holder_suffix = f" (connection id={lock_holder})" if lock_holder else ""
            print(f"[WP] MySQL advisory lock 'wp_publisher_lock' is held by another DB session{holder_suffix}; skipping.")
            return {
                "status": "skipped_already_running",
                "attempted": 0,
                "succeeded": 0,
                "failed": 0,
            }
        lock_acquired = True
        print("[WP] Acquired MySQL advisory lock 'wp_publisher_lock'.")

        if PIPELINE_FRESH_START_AFTER_UTC_SQL:
            print(f"[WP] Pipeline fresh-start cutoff active: cryptonewsapi.insertDate >= {PIPELINE_FRESH_START_AFTER_UTC_SQL}")

        due = _count_due_now()
        if due == 0:
            print("No new news items to publish.")
            return {
                "status": "no_work",
                "attempted": 0,
                "succeeded": 0,
                "failed": 0,
            }

        # cap per-run (env with sensible default)
        batch_cap = int(os.getenv("PUBLISH_BATCH_MAX", "10"))
        if PUBLISH_DURABLE_STATE_ENABLED:
            repository = PublicationRepository()

            service = PublishingService(
                repository,
                WordPressPublisher(),
                _prepare_publication_image,
                claim_timeout_minutes=PUBLISH_CLAIM_TIMEOUT_MINUTES,
                fresh_start_after=PIPELINE_FRESH_START_AFTER_UTC_SQL,
                duplicate_mode=DUPLICATE_ENFORCEMENT_MODE,
                capacity_enabled=PUBLISH_DAILY_HARD_CAP_ENABLED,
            )
            durable_result = service.publish_due(min(due, batch_cap))
            if durable_result["attempted"] == 0:
                print("No new news items to publish.")
            return {
                "status": (
                    "capacity_unavailable" if durable_result.get('capacity_unavailable')
                    else "failed"
                    if durable_result["failed"]
                    else "quota_deferred" if durable_result.get('quota_exhausted') or durable_result.get('quota_deferred')
                    else "no_work" if durable_result["attempted"] == 0
                    else "success"
                ),
                **durable_result,
            }

        capacity_repository = CapacityRepository(PUBLISH_DAILY_HARD_CAP) if PUBLISH_DAILY_HARD_CAP_ENABLED else None
        quota_exhausted = False
        capacity_unavailable = False
        fetch_options = {}
        if capacity_repository is not None:
            try:
                quota_exhausted = capacity_repository.snapshot().remaining <= 0
            except CapacityUnavailable:
                capacity_unavailable = True
            fetch_options.update(
                capacity_guard=True, existing_posts_only=quota_exhausted or capacity_unavailable,
                reserved_posts_allowed=quota_exhausted and not capacity_unavailable,
            )
            if quota_exhausted or capacity_unavailable:
                logger.info(
                    '[PUBLICATION-CAPACITY] phase=publish decision=deferred reason=%s existing_posts_only=true',
                    CAPACITY_UNAVAILABLE if capacity_unavailable else QUOTA_EXHAUSTED,
                )
        news_items = fetch_unpublished(limit=min(due, batch_cap), **fetch_options)
        if not news_items:
            print("No new news items to publish.")
            return {
                "status": 'capacity_unavailable' if capacity_unavailable else 'quota_deferred' if quota_exhausted else "no_work",
                "attempted": 0,
                "succeeded": 0,
                "failed": 0,
            }

        now_utc = datetime.utcnow().replace(tzinfo=timezone.utc)
        wordpress_publisher = WordPressPublisher()
        publication_repository = PublicationRepository()
        succeeded = 0
        failed = 0
        duplicate_counts = {}
        if DUPLICATE_ENFORCEMENT_MODE != "off":
            duplicate_counts = {
                "duplicates_rejected": 0, "duplicate_guard_deferred": 0,
                **dict.fromkeys(DUPLICATE_COUNTER_NAMES, 0),
            }
        quota_deferred = 0
        freshness_deferred = 0

        for item in news_items:
            rich_id = int(item['id'])
            raw_id_value = item.get('raw_article_id') or item.get('durable_raw_article_id')
            raw_id = int(raw_id_value) if raw_id_value is not None else None
            try:
                saved_state = publication_repository.get_external_post_state(rich_id)
            except Exception as exc:
                logger.error(
                    '[WP-PUBLISH] rich_article_id=%s decision=identity-state-unavailable error_type=%s',
                    rich_id,
                    type(exc).__name__,
                )
                failed += 1
                continue

            def persist_external(
                post_id: int,
                post_url: str | None,
                article_id: int = rich_id,
                publication_key: str = item.get('publication_key') or build_publication_key(rich_id, raw_id, item.get('news_url')),
            ) -> None:
                '''Save legacy post identity before exposing metadata failures.'''
                if not publication_repository.save_legacy_external_post(article_id, post_id, post_url):
                    raise RuntimeError('publication identity could not be saved')
                if capacity_repository is not None:
                    try:
                        capacity_repository.record_created(article_id, publication_key, post_id)
                    except CapacityUnavailable:
                        # Existing pre-activation posts legitimately have no reservation.
                        logger.info('[PUBLICATION-CAPACITY] rich_article_id=%s decision=identity-record-pending', article_id)

            def persist_creation_intent(article_id: int = rich_id) -> None:
                '''Consume explicit fresh provenance before the first remote CREATE.'''
                intent_options = {'allow_quota_deferred': True} if capacity_repository is not None else {}
                if not publication_repository.begin_legacy_creation(article_id, **intent_options):
                    raise RuntimeError('fresh publication permission is unavailable')

            key = item.get('publication_key') or build_publication_key(
                rich_id, raw_id, item.get('news_url'),
            )

            def authorize_capacity_create(article_id=rich_id, publication_key=key):
                return capacity_repository.begin_create(article_id, publication_key)

            context = PublicationContext(
                published_at_utc=now_utc,
                publication_key=key,
                raw_article_id=raw_id,
                rich_article_id=rich_id,
                source_url=item.get('news_url'),
                existing_external_id=saved_state.get('wp_post_id'),
                existing_external_url=saved_state.get('wp_post_url'),
                persist_external_state=persist_external,
                creation_is_fresh=is_fresh_publication_state(saved_state),
                persist_creation_intent=persist_creation_intent,
                authorize_capacity_create=authorize_capacity_create if capacity_repository is not None else None,
            )
            article = PublicationArticle.from_mapping(item)
            result = wordpress_publisher.reconcile(article, context)
            if result is None and capacity_repository is not None and needs_freshness_review(item):
                result = PublicationResult(success=False, deferred=True, error=STALE_BACKLOG)
            if result is None:
                try:
                    wordpress_publisher._validate_yoast(article)
                except wordpress_seo.MetadataSyncError as exc:
                    result = wordpress_publisher._metadata_failure(None, None, exc)
                else:
                    guard = PublicationDuplicateGuard(raw_id, mode=DUPLICATE_ENFORCEMENT_MODE)
                    try:
                        with guard.hold():
                            guard.check()
                            if guard.mode != "off":
                                context = replace(context, pre_create_duplicate_guard=guard.check)
                            if capacity_repository is not None:
                                try:
                                    reservation = capacity_repository.reserve(rich_id, key)
                                    if reservation is None:
                                        result = PublicationResult(success=False, deferred=True, error=QUOTA_EXHAUSTED)
                                except CapacityAlreadyAttempted:
                                    result = PublicationResult(success=False, error='post_identity_manual_reconciliation_required')
                                except CapacityUnavailable:
                                    result = PublicationResult(success=False, deferred=True, error=CAPACITY_UNAVAILABLE)
                            if result is None:
                                try:
                                    featured_id, image_meta = _prepare_publication_image(item)
                                except RequiredFeaturedImageUnavailable as exc:
                                    logger.error(
                                        '[WP-PUBLISH] rich_article_id=%s state=failed code=%s',
                                        rich_id, exc.code,
                                    )
                                    failed += 1
                                    continue
                                image = None
                                if featured_id:
                                    image = PublicationImage(external_id=featured_id, metadata=image_meta)
                                result = wordpress_publisher.publish(article, image, context)
                    except PublicationDuplicateRejected as exc:
                        try:
                            if raw_id is None or not publication_repository.reject_duplicate(rich_id, raw_id, exc.decision):
                                raise RuntimeError('duplicate disposition ownership was lost')
                            duplicate_counts['duplicates_rejected'] += 1
                        except Exception as error:
                            logger.error('[DUPLICATE-PUBLISH] rich_article_id=%s stage=pre_publish decision=disposition_failed error_type=%s', rich_id, type(error).__name__)
                            failed += 1
                        continue
                    except PublicationDuplicateUnavailable as exc:
                        try:
                            if exc.code == 'prior_publication_unresolved':
                                if not publication_repository.defer_legacy_manual_reconciliation(rich_id):
                                    raise RuntimeError('duplicate guard manual review could not be saved')
                            duplicate_counts['duplicate_guard_deferred'] += 1
                            logger.warning('[DUPLICATE-PUBLISH] rich_article_id=%s stage=pre_publish decision=defer code=%s', rich_id, exc.code)
                        except Exception as error:
                            logger.error('[DUPLICATE-PUBLISH] rich_article_id=%s decision=deferral_failed error_type=%s', rich_id, type(error).__name__)
                            failed += 1
                        continue
                    finally:
                        if guard.mode != "off" and guard.decision is not None:
                            for name, count in guard.decision.counters.items():
                                if name in DUPLICATE_COUNTER_NAMES:
                                    duplicate_counts[name] += count
            if result.success:
                mark_news_as_published(item['news_url'])
                succeeded += 1
            elif result.deferred:
                if result.error == STALE_BACKLOG:
                    publication_repository.defer_legacy_freshness(rich_id)
                    freshness_deferred += 1
                else:
                    publication_repository.defer_legacy_capacity(rich_id, result.error)
                    quota_deferred += 1
                    capacity_unavailable = capacity_unavailable or result.error == CAPACITY_UNAVAILABLE
                logger.info(
                    '[PUBLICATION-CAPACITY] rich_article_id=%s decision=deferred reason=%s', rich_id, result.error,
                )
            else:
                if result.error == 'post_identity_manual_reconciliation_required':
                    try:
                        if not publication_repository.defer_legacy_manual_reconciliation(rich_id):
                            raise RuntimeError('manual reconciliation state could not be saved')
                    except Exception as exc:
                        logger.error(
                            '[WP-IDEMPOTENCY] rich_article_id=%s decision=manual-state-incomplete error_type=%s',
                            rich_id, type(exc).__name__,
                        )
                failed += 1

        return {
            "status": 'capacity_unavailable' if capacity_unavailable else "failed" if failed else 'quota_deferred' if quota_deferred or quota_exhausted else "success",
            "attempted": len(news_items),
            "succeeded": succeeded,
            "failed": failed,
            **duplicate_counts,
            **({'quota_deferred': quota_deferred, 'freshness_deferred': freshness_deferred} if capacity_repository is not None else {}),
        }

    finally:
        try:
            if lock_acquired:
                if lock_conn and getattr(lock_conn, "is_connected", lambda: False)():
                    if _release_lock(lock_conn, "wp_publisher_lock"):
                        print("[WP] Released MySQL advisory lock 'wp_publisher_lock'.")
                    else:
                        print("[WP] RELEASE_LOCK('wp_publisher_lock') returned false; the lock may have already been released or lost with the DB connection.")
                else:
                    print("[WP] Could not release MySQL advisory lock 'wp_publisher_lock' because the owning DB connection is already closed.")
            if lock_conn and getattr(lock_conn, "is_connected", lambda: False)():
                lock_conn.close()
        except Exception as exc:
            print(f"[WP] Failed to release or close MySQL advisory lock connection for 'wp_publisher_lock': {exc}")




if __name__ == '__main__':
    publish_news_to_wp()
