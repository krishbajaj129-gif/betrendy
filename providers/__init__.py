"""Trends data provider registry."""
from typing import Optional
from config import Config
from providers.base import TrendProvider, TrendSeriesResult, ProviderError
from providers.serpapi_provider import SerpApiProvider
from providers.dataforseo_provider import DataForSEOProvider
from providers.google_official_provider import GoogleOfficialProvider

PROVIDERS = {
    "serpapi": SerpApiProvider,
    "dataforseo": DataForSEOProvider,
    "google_official": GoogleOfficialProvider,
}


def get_provider(name: Optional[str] = None) -> TrendProvider:
    provider_name = (name or Config.TRENDS_PROVIDER or "serpapi").strip().lower()
    cls = PROVIDERS.get(provider_name)
    if not cls:
        available = ", ".join(sorted(PROVIDERS))
        raise ProviderError(f"Unknown TRENDS_PROVIDER '{provider_name}'. Expected one of: {available}")
    return cls()


__all__ = [
    "TrendProvider",
    "TrendSeriesResult",
    "ProviderError",
    "SerpApiProvider",
    "DataForSEOProvider",
    "GoogleOfficialProvider",
    "get_provider",
]
