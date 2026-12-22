"""
DataForSEO Google Trends Provider adapter (optional upgrade path).
Pricing: Pay-as-you-go ($0.0027/task Standard Queue, $0.011/task Live; $50 min top-up).
Switch anytime by setting TRENDS_PROVIDER=dataforseo + DATAFORSEO_LOGIN/PASSWORD.
"""
from typing import List, Optional
from config import Config
from providers.base import TrendProvider, TrendSeriesResult, ProviderError


class DataForSEOProvider(TrendProvider):
    name = "dataforseo"
    max_keywords_per_query = 5
    requires_anchor_rescaling = True

    def __init__(self, login: Optional[str] = None, password: Optional[str] = None):
        self.login = (login if login is not None else Config.DATAFORSEO_LOGIN).strip()
        self.password = (password if password is not None else Config.DATAFORSEO_PASSWORD).strip()

    def is_configured(self) -> bool:
        return bool(self.login and self.password)

    def fetch_batch(
        self,
        keywords: List[str],
        timeframe: str = "today 12-m",
        geo: str = "IN",
    ) -> TrendSeriesResult:
        if not self.is_configured():
            raise ProviderError("DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD are not configured.")
        raise ProviderError(
            "DataForSEO adapter is reserved for when you upgrade past SerpApi's free tier. "
            "Set TRENDS_PROVIDER=serpapi or wire the DataForSEO task POST/GET call here."
        )
