"""
BeTrendy application configuration.
Loads environment variables from `.env` (never committed to git) and enforces
safe defaults for cookies, secrets, Supabase keys, and Trends data providers.
"""
import os
import secrets
from typing import Dict, Any

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _as_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _as_int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


_PLACEHOLDER_MARKERS = (
    "replace-with-",
    "YOUR_PROJECT_REF",
    "your-supabase-",
    "your-serpapi-",
)


def _is_real_value(value: str) -> bool:
    if not value:
        return False
    return not any(marker in value for marker in _PLACEHOLDER_MARKERS)


class Config:
    FLASK_ENV: str = os.environ.get("FLASK_ENV", "development").strip().lower()
    IS_PRODUCTION: bool = FLASK_ENV == "production"
    DEBUG: bool = _as_bool(os.environ.get("FLASK_DEBUG"), default=False)

    # In production, SECRET_KEY MUST come from environment.
    _env_secret = os.environ.get("SECRET_KEY", "").strip()
    if IS_PRODUCTION and not _is_real_value(_env_secret):
        raise RuntimeError(
            "SECRET_KEY environment variable is required when FLASK_ENV=production."
        )
    SECRET_KEY: str = _env_secret if _is_real_value(_env_secret) else secrets.token_hex(32)

    # Secure session cookie defaults
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"
    SESSION_COOKIE_SECURE: bool = _as_bool(
        os.environ.get("SESSION_COOKIE_SECURE"),
        default=IS_PRODUCTION,
    )

    APP_BASE_URL: str = os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
    # Number of trusted reverse proxies (e.g., 1 on Render) for accurate client IP via ProxyFix
    TRUSTED_PROXY_COUNT: int = _as_int(os.environ.get("TRUSTED_PROXY_COUNT"), 0)

    # Optional analytics (Plausible / Umami style — renders nothing when empty)
    ANALYTICS_SCRIPT_URL: str = os.environ.get("ANALYTICS_SCRIPT_URL", "").strip()
    ANALYTICS_WEBSITE_ID: str = os.environ.get("ANALYTICS_WEBSITE_ID", "").strip()

    # Optional Sentry error tracking & Resend email alerts
    SENTRY_DSN: str = os.environ.get("SENTRY_DSN", "").strip()
    RESEND_API_KEY: str = os.environ.get("RESEND_API_KEY", "").strip()
    ALERTS_FROM_EMAIL: str = os.environ.get("ALERTS_FROM_EMAIL", "").strip()

    # Supabase settings
    SUPABASE_URL: str = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_ANON_KEY: str = os.environ.get("SUPABASE_ANON_KEY", "").strip()
    # SERVER-ONLY! Must NEVER be passed into Jinja templates, static JS, or JSON APIs.
    SUPABASE_SERVICE_ROLE_KEY: str = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()

    # Trends provider settings (background job only — never called during user requests)
    TRENDS_PROVIDER: str = os.environ.get("TRENDS_PROVIDER", "serpapi").strip().lower()
    SERPAPI_API_KEY: str = os.environ.get("SERPAPI_API_KEY", "").strip()
    DATAFORSEO_LOGIN: str = os.environ.get("DATAFORSEO_LOGIN", "").strip()
    DATAFORSEO_PASSWORD: str = os.environ.get("DATAFORSEO_PASSWORD", "").strip()
    ANCHOR_KEYWORD: str = os.environ.get("ANCHOR_KEYWORD", "t shirt").strip().lower()
    STALE_AFTER_DAYS: int = _as_int(os.environ.get("STALE_AFTER_DAYS"), 10)

    @classmethod
    def supabase_configured(cls) -> bool:
        return _is_real_value(cls.SUPABASE_URL) and _is_real_value(cls.SUPABASE_ANON_KEY)

    @classmethod
    def service_role_configured(cls) -> bool:
        return _is_real_value(cls.SUPABASE_URL) and _is_real_value(cls.SUPABASE_SERVICE_ROLE_KEY)

    @classmethod
    def provider_configured(cls) -> bool:
        if cls.TRENDS_PROVIDER == "serpapi":
            return _is_real_value(cls.SERPAPI_API_KEY)
        if cls.TRENDS_PROVIDER == "dataforseo":
            return _is_real_value(cls.DATAFORSEO_LOGIN) and _is_real_value(cls.DATAFORSEO_PASSWORD)
        return False

    @classmethod
    def public_config(cls) -> Dict[str, Any]:
        """Return strictly non-secret configuration safe for templates/clients."""
        return {
            "app_name": "BeTrendy",
            "app_base_url": cls.APP_BASE_URL,
            "supabase_configured": cls.supabase_configured(),
            "trends_provider": cls.TRENDS_PROVIDER,
            "analytics_script_url": cls.ANALYTICS_SCRIPT_URL,
            "analytics_website_id": cls.ANALYTICS_WEBSITE_ID,
        }
