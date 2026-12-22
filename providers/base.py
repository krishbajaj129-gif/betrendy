"""
Abstract interface for Google Trends data providers.
Allows swapping SerpApi, DataForSEO, or the official Google Trends API
via TRENDS_PROVIDER without changing jobs or application logic.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional


class ProviderError(RuntimeError):
    """Raised when a Trends provider cannot fulfill a request."""

    def __init__(self, message: str, status_code: Optional[int] = None, retryable: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


@dataclass
class TrendSeriesResult:
    """Normalized response returned by every provider for a single query batch."""
    dates: List[str]
    series: Dict[str, List[Optional[float]]]
    raw_granularity: str  # "daily" | "weekly" | "monthly"
    provider_name: str
    requests_used: int = 1
    metadata: Dict[str, object] = field(default_factory=dict)


class TrendProvider(ABC):
    """Base contract for all Trends data adapters."""

    name: str = "base"
    max_keywords_per_query: int = 5
    requires_anchor_rescaling: bool = True

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if required credentials are available."""

    @abstractmethod
    def fetch_batch(
        self,
        keywords: List[str],
        timeframe: str = "today 12-m",
        geo: str = "IN",
    ) -> TrendSeriesResult:
        """Fetch search interest time series for up to `max_keywords_per_query` keywords."""
