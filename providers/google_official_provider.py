"""
Official Google Trends API adapter stub (invite-only alpha, requires Google approval).
Unlike third-party endpoints, the official alpha returns consistently scaled series,
so `requires_anchor_rescaling` is False.
"""
from typing import List
from providers.base import TrendProvider, TrendSeriesResult, ProviderError


class GoogleOfficialProvider(TrendProvider):
    name = "google_official"
    max_keywords_per_query = 5
    requires_anchor_rescaling = False

    def is_configured(self) -> bool:
        return False

    def fetch_batch(
        self,
        keywords: List[str],
        timeframe: str = "today 12-m",
        geo: str = "IN",
    ) -> TrendSeriesResult:
        raise ProviderError(
            "Official Google Trends API is currently an invite-only alpha requiring approval from Google. "
            "Use TRENDS_PROVIDER=serpapi until access is granted."
        )
