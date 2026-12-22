"""
SerpApi Google Trends Provider (Primary — Free plan: 250 searches/month, 50/hour).

Docs: https://serpapi.com/google-trends-api
Never called during user HTTP requests — invoked strictly by jobs/fetch_trends_job.py.
"""
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional
import requests

from config import Config
from providers.base import TrendProvider, TrendSeriesResult, ProviderError

SERPAPI_ENDPOINT = "https://serpapi.com/search.json"

SUPPORTED_TIMEFRAMES = {
    "today 3-m": "today 3-m",
    "today 12-m": "today 12-m",
    "today 5-y": "today 5-y",
}


class SerpApiProvider(TrendProvider):
    name = "serpapi"
    max_keywords_per_query = 5
    requires_anchor_rescaling = True

    def __init__(self, api_key: Optional[str] = None, timeout: int = 30, max_retries: int = 2):
        self.api_key = (api_key if api_key is not None else Config.SERPAPI_API_KEY).strip()
        self.timeout = timeout
        self.max_retries = max_retries

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def fetch_batch(
        self,
        keywords: List[str],
        timeframe: str = "today 12-m",
        geo: str = "IN",
    ) -> TrendSeriesResult:
        if not self.is_configured():
            raise ProviderError("SERPAPI_API_KEY is not set in your environment.")

        clean_keywords = [k.strip().lower() for k in keywords if k and k.strip()]
        if not clean_keywords:
            raise ProviderError("At least one keyword is required.")
        if len(clean_keywords) > self.max_keywords_per_query:
            raise ProviderError(
                f"SerpApi supports at most {self.max_keywords_per_query} keywords per batch "
                f"(got {len(clean_keywords)})."
            )

        date_param = SUPPORTED_TIMEFRAMES.get(timeframe)
        if not date_param:
            raise ProviderError(f"Unsupported timeframe: {timeframe}")

        params: Dict[str, str] = {
            "engine": "google_trends",
            "data_type": "TIMESERIES",
            "q": ",".join(clean_keywords),
            "date": date_param,
            "api_key": self.api_key,
        }
        geo_code = (geo or "").strip().upper()
        if geo_code and geo_code not in ("ALL", "WORLDWIDE"):
            params["geo"] = geo_code

        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = requests.get(SERPAPI_ENDPOINT, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise ProviderError(f"SerpApi network error: {exc}", retryable=True) from exc

            if resp.status_code == 200:
                payload = resp.json()
                if payload.get("error"):
                    raise ProviderError(f"SerpApi returned error: {payload['error']}", status_code=200)
                return self._parse_response(payload, clean_keywords, timeframe)

            if resp.status_code in (401, 403):
                raise ProviderError(
                    "SerpApi authentication failed. Check SERPAPI_API_KEY.",
                    status_code=resp.status_code,
                )
            if resp.status_code == 429:
                raise ProviderError(
                    "SerpApi rate limit or monthly free quota reached (250/month, 50/hour).",
                    status_code=429,
                )
            if resp.status_code >= 500 and attempt < self.max_retries:
                time.sleep(2.0 * (attempt + 1))
                continue

            raise ProviderError(
                f"SerpApi HTTP {resp.status_code}: {resp.text[:200]}",
                status_code=resp.status_code,
                retryable=resp.status_code >= 500,
            )

        raise ProviderError(f"SerpApi request failed: {last_exc}", retryable=True)

    def _parse_response(
        self,
        payload: Dict,
        requested_keywords: List[str],
        timeframe: str,
    ) -> TrendSeriesResult:
        timeline = (payload.get("interest_over_time") or {}).get("timeline_data") or []
        if not timeline:
            raise ProviderError("SerpApi returned no timeline_data for this batch.")

        dates: List[str] = []
        series: Dict[str, List[Optional[float]]] = {kw: [] for kw in requested_keywords}

        for row in timeline:
            # Skip trailing incomplete period so growth/forecast math is not distorted.
            if row.get("partial_data") is True:
                continue

            date_str = self._parse_row_date(row)
            if not date_str:
                continue

            values_by_query: Dict[str, Optional[float]] = {}
            for entry in row.get("values") or []:
                q = (entry.get("query") or "").strip().lower()
                raw_val = entry.get("extracted_value")
                if raw_val is None:
                    raw_val = entry.get("value")
                values_by_query[q] = self._to_float(raw_val)

            dates.append(date_str)
            for kw in requested_keywords:
                series[kw].append(values_by_query.get(kw))

        if not dates:
            raise ProviderError("SerpApi timeline_data contained no complete data points.")

        granularity = "daily" if timeframe == "today 3-m" else "weekly"
        return TrendSeriesResult(
            dates=dates,
            series=series,
            raw_granularity=granularity,
            provider_name=self.name,
            requests_used=1,
            metadata={"timeframe": timeframe},
        )

    @staticmethod
    def _parse_row_date(row: Dict) -> Optional[str]:
        ts = row.get("timestamp")
        if ts is not None:
            try:
                dt = datetime.fromtimestamp(int(ts), tz=timezone.utc)
                return dt.strftime("%Y-%m-%d")
            except (TypeError, ValueError, OSError):
                pass
        raw_date = (row.get("date") or "").strip()
        if not raw_date:
            return None
        # Handle single date like "Oct 12, 2026" or range "Oct 12 – 18, 2026" (take start date)
        for fmt in ("%b %d, %Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(raw_date, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return None

    @staticmethod
    def _to_float(value) -> Optional[float]:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip()
        if text in ("", "-"):
            return None
        if text.startswith("<"):
            # Google Trends reports "<1" for very low non-zero volume.
            return 0.5
        try:
            return float(text)
        except ValueError:
            return None
