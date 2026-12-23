"""Test-only protection from local dotenv credentials and external endpoints."""

from __future__ import annotations

import os
from typing import Mapping

import dotenv


SAFE_TEST_ENVIRONMENT = {
    "APP_ENV": "test",
    "DB_USER": "unit_test",
    "DB_PASSWORD": "unit_test_only",
    "DB_HOST": "127.0.0.1",
    "DB_PORT": "1",
    "DB_NAME": "coincourier_unit_test",
    "DB_SSL_ENABLED": "false",
    "WP_API_URL": "https://wordpress.example.invalid",
    "WP_USERNAME": "unit_test",
    "WP_APP_PASSWORD": "unit_test_only",
    "WP_HTTP_CONNECT_TIMEOUT_SECONDS": "10",
    "WP_HTTP_READ_TIMEOUT_SECONDS": "60",
    "WP_DB_USER": "unit_test",
    "WP_DB_PASSWORD": "unit_test_only",
    "WP_DB_HOST": "127.0.0.1",
    "WP_DB_PORT": "1",
    "WP_DB_NAME": "wordpress_unit_test",
    "WP_DB_SSL_ENABLED": "false",
    "VECTOR_DB_USER": "unit_test",
    "VECTOR_DB_PASSWORD": "unit_test_only",
    "VECTOR_DB_HOST": "127.0.0.1",
    "VECTOR_DB_PORT": "1",
    "VECTOR_DB_NAME": "coincourier_vectors_unit_test",
    "VECTOR_DB_SSL_ENABLED": "false",
    "CRYPTO_NEWS_TOKEN": "unit-test-only",
    "GROK_API_KEY": "unit-test-only",
    'BFL_API_KEY': '',
    'BFL_IMAGE_ENABLED': '',
    "OPENAI_API_KEY": "unit-test-only",
    "ENRICHMENT_MODEL": "gpt-5.6-luna",
    "ENRICHMENT_REASONING_EFFORT": "low",
    "ENRICHMENT_SEARCH_CONTEXT_SIZE": "low",
    "ENRICHMENT_MAX_OUTPUT_TOKENS": "1200",
    "GROK_BASE_URL": "https://api.example.invalid/v1",
    "OPENAI_BASE_URL": "https://api.example.invalid/v1",
    "ENABLE_APSCHEDULER": "false",
    "PROCESS_DURABLE_CLAIMS_ENABLED": "false",
    "PUBLISH_DURABLE_STATE_ENABLED": "false",
    "PUBLISH_DAILY_HARD_CAP_ENABLED": "false",
    "PUBLISH_DAILY_HARD_CAP": "30",
    "DUPLICATE_SHADOW_ENABLED": "false",
    "DUPLICATE_ENFORCEMENT_MODE": "shadow",
    "PUBLIC_COPY_GATE_MODE": "shadow",
    "VECTOR_ENABLED": "false",
    "EMBEDDING_ENABLED": "false",
    "EMBEDDING_FRESH_START_AFTER_UTC": "",
    "SEMANTIC_SHADOW_ENABLED": "false",
    'RAG_CONTEXT_MODE': 'off',
    "IMAGE_SEARCH_ENGINE": "v1",
    "IMAGE_EMERGENCY_STOCK_RESCUE_REQUIRE_RELEVANCE": "false",
    'IMAGE_STOCK_LIBRARY_REUSE_ENABLED': 'false',
    'STOCK_IMAGE_SUBJECT_MODE': 'shadow',
    'STOCK_IMAGE_VISION_MODE': 'off',
    'STOCK_IMAGE_VISION_SCOPE': 'rescue',
    'STOCK_IMAGE_VISION_MONTHLY_UNIT_LIMIT': '2000',
    'GOOGLE_CLOUD_VISION_API_KEY': '',
    "IMAGE_EMERGENCY_STOCK_RESCUE_ENABLED": "true",
    "IMAGE_EMERGENCY_STOCK_RESCUE_LIMIT": "10",
    "IMAGE_REQUIRE_FEATURED_IMAGE": "true",
    "OPENVERSE_CLIENT_ID": "",
    "OPENVERSE_CLIENT_SECRET": "",
    "OPENVERSE_API_BASE_URL": "https://api.openverse.org/v1/",
    "OPENVERSE_TOKEN_URL": "https://api.openverse.org/v1/auth_tokens/token/",
    "OPENVERSE_HTTPS_PROXY": "",
    "OPENVERSE_ACCESS_TOKEN": "",
    "FILE_LOGGING_ENABLED": "false",
    "RUN_GROK_TEXT_SMOKE": "false",
    "RUN_GROK_IMAGE_SMOKE": "false",
    "GETNEWSAPI_RUNTIME_ENV_FILE": ".env.example",
}

SUBPROCESS_PASSTHROUGH_VARIABLES = {
    "COMSPEC",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "LANG",
    "LC_ALL",
    "PATH",
    "PATHEXT",
    "PYTHONPATH",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "TMPDIR",
    "USERPROFILE",
    "WINDIR",
}


def _disabled_test_dotenv(*_args, **_kwargs) -> bool:
    return False


def install_test_environment() -> None:
    """Override connectivity settings and prevent dotenv reads in this test process."""

    os.environ.update(SAFE_TEST_ENVIRONMENT)
    for name in tuple(os.environ):
        if name.startswith(('REFERRAL_URL_', 'REFERRAL_NAME_')):
            os.environ.pop(name, None)
    os.environ.pop("DUPLICATE_ENFORCE_MODE", None)
    dotenv.load_dotenv = _disabled_test_dotenv


def isolated_subprocess_environment(
    overrides: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return an explicit safe child environment, with deliberate overrides last."""

    environment = {
        name: value
        for name, value in os.environ.items()
        if name.upper() in SUBPROCESS_PASSTHROUGH_VARIABLES
    }
    environment.update(SAFE_TEST_ENVIRONMENT)
    if overrides:
        environment.update(overrides)
    return environment
