"""
Configuration module.

Loads environment variables from a local .env file and exposes:
- API tokens/keys
- WordPress REST credentials
- Image generation settings
- MySQL connection dictionaries for the app DB, vector DB, and WordPress DB

All values are sourced from environment variables to avoid hardcoding secrets.
"""


import os
from datetime import datetime, timezone
from dotenv import load_dotenv
from runtime.editorial_modes import duplicate_mode, public_copy_mode, rag_context_mode

load_dotenv()  # Load environment variables from .env file


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value such as true or false")


def _parse_optional_utc(
    name: str,
    *,
    preserve_microseconds: bool = False,
) -> datetime | None:
    value = (os.getenv(name) or "").strip()
    if not value:
        return None

    candidate = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValueError(
            f"{name} must be a UTC timestamp like '2026-06-27 18:00:00' "
            "or '2026-06-27T18:00:00Z'"
        ) from exc

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed if preserve_microseconds else parsed.replace(microsecond=0)


def _db_tls_options(prefix: str, *, default_enabled: bool = True) -> dict[str, object]:
    """Build options supported by mysql-connector-python 9.3."""

    enabled = _env_bool(f"{prefix}_SSL_ENABLED", default_enabled)
    options: dict[str, object] = {"ssl_disabled": not enabled}
    if not enabled:
        return options

    options["ssl_verify_cert"] = _env_bool(f"{prefix}_SSL_VERIFY_CERT", False)
    options["ssl_verify_identity"] = _env_bool(
        f"{prefix}_SSL_VERIFY_IDENTITY",
        False,
    )
    ca_path = (os.getenv(f"{prefix}_SSL_CA") or "").strip()
    if ca_path:
        options["ssl_ca"] = ca_path
    return options


APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
API_DOCS_ENABLED = _env_bool("API_DOCS_ENABLED", APP_ENV != "production")
PUBLISH_API_TOKEN = os.getenv("PUBLISH_API_TOKEN")
READINESS_DB_TIMEOUT_SECONDS = int(os.getenv("READINESS_DB_TIMEOUT_SECONDS", "3"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
FILE_LOGGING_ENABLED = _env_bool("FILE_LOGGING_ENABLED", False)
_DEFAULT_WRITABLE_STATE_DIR = "/data" if APP_ENV == "production" else "/app/cache"
WRITABLE_STATE_DIR = (
    os.getenv("WRITABLE_STATE_DIR", _DEFAULT_WRITABLE_STATE_DIR).strip()
    or _DEFAULT_WRITABLE_STATE_DIR
)
FILE_LOG_PATH = os.getenv(
    "FILE_LOG_PATH",
    os.path.join(WRITABLE_STATE_DIR, "logs", "getnewsapi.log"),
)


ENABLE_APSCHEDULER = _env_bool("ENABLE_APSCHEDULER", False)
JOB_LOCK_TIMEOUT_SECONDS = int(os.getenv("JOB_LOCK_TIMEOUT_SECONDS", "1"))
FLASK_DEBUG = _env_bool("FLASK_DEBUG", False)
PIPELINE_FRESH_START_AFTER_UTC = _parse_optional_utc("PIPELINE_FRESH_START_AFTER_UTC")
PIPELINE_FRESH_START_AFTER_UTC_SQL = (
    PIPELINE_FRESH_START_AFTER_UTC.strftime("%Y-%m-%d %H:%M:%S")
    if PIPELINE_FRESH_START_AFTER_UTC
    else None
)

# Crypto News API token
CRYPTO_NEWS_TOKEN = os.getenv("CRYPTO_NEWS_TOKEN")

# AI provider routing
PRIMARY_LLM_PROVIDER = os.getenv("PRIMARY_LLM_PROVIDER", "grok").strip().lower()
LLM_FALLBACK_PROVIDER = os.getenv("LLM_FALLBACK_PROVIDER", "openai").strip().lower()

GROK_API_KEY = os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY")
GROK_BASE_URL = os.getenv("GROK_BASE_URL", "https://api.x.ai/v1")
GROK_TEXT_MODEL = os.getenv("GROK_TEXT_MODEL", "grok-4.3")
GROK_REASONING_EFFORT = os.getenv("GROK_REASONING_EFFORT", "").strip().lower()
GROK_REASONING_EFFORT_DEFAULT = os.getenv("GROK_REASONING_EFFORT_DEFAULT", "low").strip().lower()
GROK_REASONING_EFFORT_REWRITE = os.getenv("GROK_REASONING_EFFORT_REWRITE", "").strip().lower()
GROK_REASONING_EFFORT_EXPANSION = os.getenv("GROK_REASONING_EFFORT_EXPANSION", "").strip().lower()
GROK_REASONING_EFFORT_REPAIR = os.getenv("GROK_REASONING_EFFORT_REPAIR", "").strip().lower()
GROK_REASONING_EFFORT_SCORING = os.getenv("GROK_REASONING_EFFORT_SCORING", "").strip().lower()
GROK_REASONING_EFFORT_CLASSIFY = os.getenv("GROK_REASONING_EFFORT_CLASSIFY", "").strip().lower()
GROK_REASONING_EFFORT_ANALYSIS = os.getenv("GROK_REASONING_EFFORT_ANALYSIS", "").strip().lower()
GROK_MAX_OUTPUT_TOKENS = int(os.getenv("GROK_MAX_OUTPUT_TOKENS", "4096"))

_GROK_REASONING_BY_PHASE = {
    "rewrite": GROK_REASONING_EFFORT_REWRITE,
    "expansion": GROK_REASONING_EFFORT_EXPANSION,
    "repair": GROK_REASONING_EFFORT_REPAIR,
    "scoring": GROK_REASONING_EFFORT_SCORING,
    "classify": GROK_REASONING_EFFORT_CLASSIFY,
    "analysis": GROK_REASONING_EFFORT_ANALYSIS,
}


def get_grok_reasoning_effort(phase: str | None = None) -> str:
    phase_key = (phase or "").strip().lower()
    candidates = (
        _GROK_REASONING_BY_PHASE.get(phase_key),
        GROK_REASONING_EFFORT_DEFAULT,
        GROK_REASONING_EFFORT,
        "low",
    )
    for value in candidates:
        effort = (value or "").strip().lower()
        if effort in {"low", "medium", "high"}:
            return effort
    return "low"

# OpenAI API Key and fallback settings
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_TEXT_MODEL = os.getenv("OPENAI_TEXT_MODEL", "gpt-5")
OPENAI_REASONING_EFFORT = os.getenv("OPENAI_REASONING_EFFORT", "minimal").strip().lower()
OPENAI_MAX_OUTPUT_TOKENS = int(os.getenv("OPENAI_MAX_OUTPUT_TOKENS", "4096"))
SEO_PLUGIN = os.getenv("SEO_PLUGIN", "yoast").strip().lower()

# Factual enrichment uses Responses with mandatory hosted web search.
ENRICHMENT_MODEL = os.getenv("ENRICHMENT_MODEL", "gpt-5.6-luna").strip()
if not ENRICHMENT_MODEL:
    raise ValueError("ENRICHMENT_MODEL must be non-empty")
ENRICHMENT_REASONING_EFFORT = os.getenv("ENRICHMENT_REASONING_EFFORT", "low").strip().lower()
if ENRICHMENT_REASONING_EFFORT != "low":
    raise ValueError("ENRICHMENT_REASONING_EFFORT must be low")
ENRICHMENT_SEARCH_CONTEXT_SIZE = os.getenv("ENRICHMENT_SEARCH_CONTEXT_SIZE", "low").strip().lower()
if ENRICHMENT_SEARCH_CONTEXT_SIZE not in {"low", "medium", "high"}:
    raise ValueError("ENRICHMENT_SEARCH_CONTEXT_SIZE must be low, medium, or high")
try:
    ENRICHMENT_MAX_OUTPUT_TOKENS = int(os.getenv("ENRICHMENT_MAX_OUTPUT_TOKENS", "1200"))
except ValueError:
    raise ValueError("ENRICHMENT_MAX_OUTPUT_TOKENS must be an integer between 1 and 4096") from None
if not 1 <= ENRICHMENT_MAX_OUTPUT_TOKENS <= 4096:
    raise ValueError("ENRICHMENT_MAX_OUTPUT_TOKENS must be an integer between 1 and 4096")

USE_API_IMAGES = int(os.getenv("USE_API_IMAGES", "1"))
OPENAI_IMAGE_MODEL = os.getenv('OPENAI_IMAGE_MODEL', os.getenv('IMAGE_MODEL', 'gpt-image-2.6-flare'))
IMAGE_MODEL = OPENAI_IMAGE_MODEL
IMAGE_QUALITY = os.getenv('IMAGE_QUALITY', 'medium')
IMAGE_SIZE = os.getenv("IMAGE_SIZE", "1024x1024")
IMAGE_SOURCE_MODE = os.getenv("IMAGE_SOURCE_MODE", "hybrid").strip().lower()
IMAGE_SOURCE_PRIORITY = os.getenv("IMAGE_SOURCE_PRIORITY", "stock_first").strip().lower()
USE_SOURCE_IMAGES = _env_bool("USE_SOURCE_IMAGES", False)
PRIMARY_IMAGE_PROVIDER = os.getenv("PRIMARY_IMAGE_PROVIDER", "grok").strip().lower()
IMAGE_FALLBACK_PROVIDER = os.getenv("IMAGE_FALLBACK_PROVIDER", "openai").strip().lower()

# An installed BFL key opts in only the mandatory V2 generation rescue.
BFL_API_KEY = os.getenv('BFL_API_KEY', '').strip()
BFL_IMAGE_ENABLED = _env_bool('BFL_IMAGE_ENABLED', bool(BFL_API_KEY))

GROK_IMAGE_MODEL = os.getenv("GROK_IMAGE_MODEL", "grok-imagine-image-quality")
GROK_IMAGE_ASPECT_RATIO = os.getenv("GROK_IMAGE_ASPECT_RATIO", "16:9")
GROK_IMAGE_RESOLUTION = os.getenv("GROK_IMAGE_RESOLUTION", "1k")

OPENAI_IMAGE_FALLBACK = _env_bool("OPENAI_IMAGE_FALLBACK", True)

IMAGE_SEARCH_ENGINE = os.getenv("IMAGE_SEARCH_ENGINE", "v1").strip().lower()
if IMAGE_SEARCH_ENGINE not in {"v1", "v2"}:
    raise ValueError("IMAGE_SEARCH_ENGINE must be v1 or v2")

STOCK_IMAGE_SUBJECT_MODE = os.getenv('STOCK_IMAGE_SUBJECT_MODE', 'shadow').strip().lower()
if STOCK_IMAGE_SUBJECT_MODE not in {'off', 'shadow', 'enforce'}:
    raise ValueError('STOCK_IMAGE_SUBJECT_MODE must be off, shadow, or enforce')

STOCK_IMAGE_VISION_MODE = os.getenv('STOCK_IMAGE_VISION_MODE', 'off').strip().lower()
STOCK_IMAGE_VISION_SCOPE = os.getenv('STOCK_IMAGE_VISION_SCOPE', 'rescue').strip().lower()
GOOGLE_CLOUD_VISION_API_KEY = os.getenv('GOOGLE_CLOUD_VISION_API_KEY', '').strip()
try:
    STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT = int(os.getenv('STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT', '2000'))
except ValueError:
    STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT = None

IMAGE_SEARCH_PROVIDERS = tuple(
    provider.strip().lower()
    for provider in os.getenv(
        "IMAGE_SEARCH_PROVIDERS",
        "pexels,pixabay,openverse",
    ).split(",")
    if provider.strip()
)
IMAGE_SEARCH_RESULTS_PER_QUERY = int(os.getenv('IMAGE_SEARCH_RESULTS_PER_QUERY', '20'))
IMAGE_GLOBAL_CANDIDATE_LIMIT = int(os.getenv("IMAGE_GLOBAL_CANDIDATE_LIMIT", "50"))
IMAGE_MIN_WIDTH = int(os.getenv("IMAGE_MIN_WIDTH", "1200"))
IMAGE_MIN_HEIGHT = int(os.getenv("IMAGE_MIN_HEIGHT", "675"))
IMAGE_PROVIDER_TIMEOUT_SECONDS = int(os.getenv("IMAGE_PROVIDER_TIMEOUT_SECONDS", "10"))
IMAGE_PROVIDER_MAX_RETRIES = int(os.getenv("IMAGE_PROVIDER_MAX_RETRIES", "1"))
IMAGE_LICENSE_ALLOWLIST = tuple(
    license_name.strip().lower()
    for license_name in os.getenv("IMAGE_LICENSE_ALLOWLIST", "cc0,pdm,cc-by").split(",")
    if license_name.strip()
)
IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED = _env_bool(
    "IMAGE_GENERATION_ONLY_AFTER_SEARCH_EXHAUSTED",
    True,
)
IMAGE_GENERATION_ON_PROVIDER_ERROR = _env_bool("IMAGE_GENERATION_ON_PROVIDER_ERROR", False)
IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED = _env_bool("IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED", True)
IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE = _env_bool("IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE", False)
IMAGE_STOCK_LIBRARY_REUSE_ENABLED = _env_bool('IMAGE_STOCK_LIBRARY_REUSE_ENABLED', False)
IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT = int(os.getenv("IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT", "10"))
if not 0 <= IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT <= 100:
    raise ValueError("IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT must be between 0 and 100")
IMAGE_REQUIRE_FEATURED_IMAGE = _env_bool("IMAGE_REQUIRE_FEATURED_IMAGE", True)

PEXELS_ENABLED = _env_bool("PEXELS_ENABLED", True)
PEXELS_API_KEY = os.getenv("PEXELS_API_KEY")
PEXELS_ORIENTATION = os.getenv("PEXELS_ORIENTATION", "landscape")
PEXELS_PER_PAGE = int(os.getenv('PEXELS_PER_PAGE', '20'))
PEXELS_MIN_SCORE = float(os.getenv("PEXELS_MIN_SCORE", "0.72"))

PIXABAY_ENABLED = _env_bool("PIXABAY_ENABLED", True)
PIXABAY_API_KEY = os.getenv("PIXABAY_API_KEY")
PIXABAY_ORIENTATION = os.getenv("PIXABAY_ORIENTATION", "horizontal")
PIXABAY_PER_PAGE = int(os.getenv('PIXABAY_PER_PAGE', '20'))
PIXABAY_MIN_SCORE = float(os.getenv("PIXABAY_MIN_SCORE", "0.78"))

OPENVERSE_ENABLED = _env_bool("OPENVERSE_ENABLED", True)
OPENVERSE_CLIENT_ID = os.getenv("OPENVERSE_CLIENT_ID")
OPENVERSE_CLIENT_SECRET = os.getenv("OPENVERSE_CLIENT_SECRET")
OPENVERSE_API_BASE_URL = os.getenv("OPENVERSE_API_BASE_URL", "https://api.openverse.org/v1/")
OPENVERSE_TOKEN_URL = os.getenv("OPENVERSE_TOKEN_URL", "https://api.openverse.org/v1/auth_tokens/token/")
OPENVERSE_HTTPS_PROXY = os.getenv("OPENVERSE_HTTPS_PROXY", "")
OPENVERSE_ACCESS_TOKEN = os.getenv("OPENVERSE_ACCESS_TOKEN", "")
OPENVERSE_MIN_SCORE = float(os.getenv("OPENVERSE_MIN_SCORE", "0.70"))
OPENVERSE_PER_PAGE = int(os.getenv("OPENVERSE_PER_PAGE", "10"))

# Wikimedia is opt-in through IMAGE_SEARCH_PROVIDERS; score is provisional.
WIKIMEDIA_ENABLED = _env_bool("WIKIMEDIA_ENABLED", True)
WIKIMEDIA_PER_PAGE = int(os.getenv("WIKIMEDIA_PER_PAGE", "10"))
WIKIMEDIA_MIN_SCORE = float(os.getenv("WIKIMEDIA_MIN_SCORE", "0.70"))

STOCK_IMAGE_TIMEOUT_SECONDS = int(os.getenv("STOCK_IMAGE_TIMEOUT_SECONDS", "10"))
STOCK_IMAGE_CACHE_HOURS = int(os.getenv("STOCK_IMAGE_CACHE_HOURS", "24"))
STOCK_IMAGE_REUSE_WINDOW_DAYS = int(os.getenv("STOCK_IMAGE_REUSE_WINDOW_DAYS", "20"))
STOCK_IMAGE_CACHE_DIR = os.getenv(
    "STOCK_IMAGE_CACHE_DIR",
    os.path.join(WRITABLE_STATE_DIR, "cache", "stock_images"),
)
STOCK_IMAGE_USAGE_PATH = os.getenv(
    "STOCK_IMAGE_USAGE_PATH",
    os.path.join(WRITABLE_STATE_DIR, "stock_image_usage.json"),
)
STOCK_IMAGE_REUSE_CHECK_WP_HISTORY = _env_bool("STOCK_IMAGE_REUSE_CHECK_WP_HISTORY", True)

# Additive durable-state rollout controls. Apply maintenance/migrations Phase 2
# before enabling these in an environment with an existing database.
PROCESS_DURABLE_CLAIMS_ENABLED = _env_bool("PROCESS_DURABLE_CLAIMS_ENABLED", False)
PROCESS_CLAIM_TIMEOUT_MINUTES = int(os.getenv("PROCESS_CLAIM_TIMEOUT_MINUTES", "30"))
PUBLISH_DURABLE_STATE_ENABLED = _env_bool("PUBLISH_DURABLE_STATE_ENABLED", False)
PUBLISH_CLAIM_TIMEOUT_MINUTES = int(os.getenv("PUBLISH_CLAIM_TIMEOUT_MINUTES", "30"))

# Keep disabled until the additive daily-capacity migration and controlled
# activation procedure have been completed for every publisher instance.
if "PUBLISH_DAILY_HARD_CAP_ENABLED" in os.environ and not os.environ["PUBLISH_DAILY_HARD_CAP_ENABLED"].strip():
    raise ValueError("PUBLISH_DAILY_HARD_CAP_ENABLED must be a boolean value such as true or false")
PUBLISH_DAILY_HARD_CAP_ENABLED = _env_bool("PUBLISH_DAILY_HARD_CAP_ENABLED", False)
try:
    PUBLISH_DAILY_HARD_CAP = int(os.getenv("PUBLISH_DAILY_HARD_CAP", "30"))
except ValueError:
    raise ValueError("PUBLISH_DAILY_HARD_CAP must be a positive integer") from None
if not 1 <= PUBLISH_DAILY_HARD_CAP <= 4294967295:
    raise ValueError("PUBLISH_DAILY_HARD_CAP must be a positive integer no greater than 4294967295")

# Apply the existing Phase 2/5 schema before enabling assessment persistence.
# Shadow remains the rollout/rollback default; enforcement is explicit.
DUPLICATE_SHADOW_ENABLED = _env_bool("DUPLICATE_SHADOW_ENABLED", False)
_duplicate_mode = duplicate_mode(os.environ)
DUPLICATE_ENFORCEMENT_MODE = _duplicate_mode.mode
DUPLICATE_ENFORCEMENT_MODE_SOURCE = _duplicate_mode.source
SEC_FILING_DEDUP_ENABLED = _env_bool('SEC_FILING_DEDUP_ENABLED', False)
_public_copy_mode = public_copy_mode(os.environ)
PUBLIC_COPY_GATE_MODE = _public_copy_mode.mode
PUBLIC_COPY_GATE_MODE_SOURCE = _public_copy_mode.source
DUPLICATE_LOOKBACK_HOURS = int(os.getenv("DUPLICATE_LOOKBACK_HOURS", "72"))
DUPLICATE_POLICY_VERSION = os.getenv("DUPLICATE_POLICY_VERSION", "v1").strip() or "v1"

# Phase 6A vector storage is a separate, optional MariaDB service. No pipeline
# path imports the vector store or opens this connection while disabled.
VECTOR_ENABLED = _env_bool("VECTOR_ENABLED", False)
VECTOR_DB_CONNECT_TIMEOUT_SECONDS = int(
    os.getenv("VECTOR_DB_CONNECT_TIMEOUT_SECONDS", "5")
)
VECTOR_DB_CONFIG = {
    "user": os.getenv("VECTOR_DB_USER"),
    "password": os.getenv("VECTOR_DB_PASSWORD"),
    "host": os.getenv("VECTOR_DB_HOST"),
    "port": int(os.getenv("VECTOR_DB_PORT", "3306")),
    "database": os.getenv("VECTOR_DB_NAME", "coincourier_vectors"),
    "connection_timeout": VECTOR_DB_CONNECT_TIMEOUT_SECONDS,
    **_db_tls_options("VECTOR_DB"),
}

# Phase 6B1 embedding machinery is directly invokable only. Source defaults
# keep paid provider behavior disabled and do not add pipeline task wiring.
EMBEDDING_ENABLED = _env_bool("EMBEDDING_ENABLED", False)
try:
    EMBEDDING_FRESH_START_AFTER_UTC = _parse_optional_utc(
        "EMBEDDING_FRESH_START_AFTER_UTC",
        preserve_microseconds=True,
    )
except OverflowError as exc:
    raise ValueError(
        "EMBEDDING_FRESH_START_AFTER_UTC must be a representable UTC timestamp"
    ) from exc
EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "openai").strip().lower()
EMBEDDING_MODEL = os.getenv(
    "EMBEDDING_MODEL",
    "text-embedding-3-small",
).strip()
EMBEDDING_DIMENSIONS = int(os.getenv("EMBEDDING_DIMENSIONS", "1536"))
EMBEDDING_CHUNKER_VERSION = os.getenv(
    "EMBEDDING_CHUNKER_VERSION",
    "chunk-v1",
).strip()
EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "16"))
EMBEDDING_INGEST_LIMIT = int(os.getenv("EMBEDDING_INGEST_LIMIT", "25"))
EMBEDDING_WORK_LIMIT = int(os.getenv("EMBEDDING_WORK_LIMIT", "5"))
EMBEDDING_CLAIM_TIMEOUT_MINUTES = int(
    os.getenv("EMBEDDING_CLAIM_TIMEOUT_MINUTES", "30")
)
EMBEDDING_BACKFILL_PAGE_SIZE = int(
    os.getenv("EMBEDDING_BACKFILL_PAGE_SIZE", "100")
)
EMBEDDING_MAX_CHUNKS_PER_JOB = int(
    os.getenv("EMBEDDING_MAX_CHUNKS_PER_JOB", "100")
)

# Phase 6C2A can persist retrieval evidence during processing only when both the
# vector and semantic flags are true. It has no threshold or decision authority.
SEMANTIC_SHADOW_ENABLED = _env_bool("SEMANTIC_SHADOW_ENABLED", False)
SEMANTIC_LOOKBACK_HOURS = int(
    os.getenv("SEMANTIC_LOOKBACK_HOURS", str(DUPLICATE_LOOKBACK_HOURS))
)
SEMANTIC_TOP_K = int(os.getenv("SEMANTIC_TOP_K", "10"))
SEMANTIC_EVIDENCE_VERSION = (
    os.getenv("SEMANTIC_EVIDENCE_VERSION", "semantic-shadow-v1").strip()
    or "semantic-shadow-v1"
)

RAG_CONTEXT_MODE = rag_context_mode(os.environ).mode

# WordPress REST API credentials
WP_API_URL = os.getenv("WP_API_URL")
WP_USERNAME = os.getenv("WP_USERNAME")
WP_APP_PASSWORD = os.getenv("WP_APP_PASSWORD")
WP_HTTP_CONNECT_TIMEOUT_SECONDS = int(
    os.getenv("WP_HTTP_CONNECT_TIMEOUT_SECONDS", "10")
)
WP_HTTP_READ_TIMEOUT_SECONDS = int(
    os.getenv("WP_HTTP_READ_TIMEOUT_SECONDS", "60")
)

# MySQL configuration for the application API and pipeline.
DB_CONNECT_TIMEOUT_SECONDS = int(os.getenv("DB_CONNECT_TIMEOUT_SECONDS", "5"))
DB_CONFIG = {
    'user': os.getenv('DB_USER'),
    'password': os.getenv('DB_PASSWORD'),
    'host': os.getenv('DB_HOST'),
    'port': int(os.getenv("DB_PORT", 3306)),
    'database': os.getenv('DB_NAME'),
    "connection_timeout": DB_CONNECT_TIMEOUT_SECONDS,
    **_db_tls_options("DB"),
}

# MySQL configuration for WordPress DB
WP_DB_CONNECT_TIMEOUT_SECONDS = int(
    os.getenv("WP_DB_CONNECT_TIMEOUT_SECONDS", "5")
)
WP_DB_CONFIG = {
    'user': os.getenv('WP_DB_USER'),
    'password': os.getenv('WP_DB_PASSWORD'),
    'host': os.getenv('WP_DB_HOST'),
    'port': int(os.getenv("WP_DB_PORT", 3306)),
    'database': os.getenv('WP_DB_NAME'),
    "connection_timeout": WP_DB_CONNECT_TIMEOUT_SECONDS,
    **_db_tls_options("WP_DB"),
}
