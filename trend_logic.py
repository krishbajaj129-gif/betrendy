"""
BeTrendy Trend Processing & Analysis (Phase 2: Real Data Only).

- Contains ZERO pytrends calls, ZERO sample JSON fallbacks, ZERO synthetic numbers.
- Provides:
  1. `build_batches()`      — splits keywords into groups of 4 + anchor term.
  2. `resample_to_weekly()` — resamples daily points (e.g. 3-month view) into weekly means.
  3. `rescale_batches()`    — rescales multiple batches onto one shared 0-100 scale via anchor.
  4. `analyze_from_db()`    — builds dashboard/API payloads purely from Supabase rows,
                              honestly reporting staleness, last_updated, and insufficient data.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from providers.base import TrendSeriesResult

MIN_POINTS_FOR_VELOCITY = 8
RISING_THRESHOLD = 15.0
DECLINING_THRESHOLD = -15.0
DEFAULT_STALE_AFTER_DAYS = 10


def build_batches(
    keywords: List[str],
    anchor_term: str = "t shirt",
    max_per_query: int = 5,
) -> List[List[str]]:
    """Split non-anchor keywords into batches leaving 1 slot for `anchor_term`."""
    anchor = anchor_term.strip().lower()
    unique_items = []
    seen = set()
    for kw in keywords:
        term = kw.strip().lower()
        if term and term != anchor and term not in seen:
            seen.add(term)
            unique_items.append(term)

    if not unique_items:
        return [[anchor]]

    chunk_size = max(1, max_per_query - 1)
    batches: List[List[str]] = []
    for i in range(0, len(unique_items), chunk_size):
        chunk = unique_items[i : i + chunk_size]
        batches.append(chunk + [anchor])
    return batches


def resample_to_weekly(
    dates: List[str],
    series: Dict[str, List[Optional[float]]],
    granularity: str = "weekly",
) -> Tuple[List[str], Dict[str, List[Optional[float]]], bool]:
    """
    Ensure a series is stored at weekly granularity.
    Daily (or sub-weekly) data such as the 3-month view is averaged into
    Sunday-ending weekly buckets (`W-SUN`) without inventing empty weeks.
    """
    if not dates or not series:
        return [], {}, False

    dt_index = pd.to_datetime(dates, errors="coerce")
    valid_mask = ~dt_index.isna()
    if not valid_mask.any():
        return [], {}, False

    df = pd.DataFrame(series, index=dt_index)[valid_mask].sort_index()
    # Coerce everything to float (None -> NaN)
    for col in df.columns:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    needs_resample = granularity == "daily"
    if not needs_resample and len(df.index) >= 3:
        median_gap_days = df.index.to_series().diff().dt.days.median()
        if pd.notna(median_gap_days) and median_gap_days < 6:
            needs_resample = True

    if not needs_resample:
        out_dates = [d.strftime("%Y-%m-%d") for d in df.index]
        out_series = {
            col: [None if pd.isna(v) else round(float(v), 2) for v in df[col].tolist()]
            for col in df.columns
        }
        return out_dates, out_series, False

    weekly_df = df.resample("W-SUN").mean().dropna(how="all")
    out_dates = [d.strftime("%Y-%m-%d") for d in weekly_df.index]
    out_series = {
        col: [None if pd.isna(v) else round(float(v), 2) for v in weekly_df[col].tolist()]
        for col in weekly_df.columns
    }
    return out_dates, out_series, True


def rescale_batches(
    batch_results: List[TrendSeriesResult],
    anchor_term: str = "t shirt",
    apply_rescaling: bool = True,
) -> Tuple[List[str], Dict[str, List[Optional[float]]], Dict[str, List[Optional[float]]], bool, List[str]]:
    """
    Align and rescale weekly batch results onto one unified 0-100 scale using `anchor_term`.

    Returns:
        (dates, normalized_series, raw_series, is_resampled, warnings)
    Never invents values: if a batch's anchor has zero/missing mean, that batch is
    excluded with a warning rather than fabricating a scale factor.
    """
    warnings: List[str] = []
    if not batch_results:
        return [], {}, {}, False, ["No batch results returned from provider."]

    anchor = anchor_term.strip().lower()
    any_resampled = False
    frames: List[pd.DataFrame] = []

    for idx, batch in enumerate(batch_results):
        w_dates, w_series, resampled = resample_to_weekly(
            batch.dates, batch.series, granularity=batch.raw_granularity
        )
        if resampled:
            any_resampled = True
        if not w_dates:
            warnings.append(f"Batch {idx + 1} returned no valid weekly data points.")
            continue
        df = pd.DataFrame(w_series, index=pd.to_datetime(w_dates))
        frames.append(df)

    if not frames:
        return [], {}, {}, any_resampled, warnings or ["All batches were empty."]

    # Track raw unscaled values aligned on sorted union of dates
    all_dates = sorted({d for df in frames for d in df.index})
    raw_df = pd.DataFrame(index=all_dates)
    scaled_df = pd.DataFrame(index=all_dates)

    if apply_rescaling:
        ref_df = frames[0]
        if anchor not in ref_df.columns:
            return [], {}, {}, any_resampled, [
                f"Reference batch is missing anchor keyword '{anchor}'."
            ]
        ref_anchor_mean = ref_df[anchor].dropna().mean()
        if pd.isna(ref_anchor_mean) or ref_anchor_mean <= 0:
            return [], {}, {}, any_resampled, [
                f"Anchor keyword '{anchor}' has zero/missing mean in reference batch; cannot rescale honestly."
            ]

        for col in ref_df.columns:
            raw_df[col] = ref_df[col].reindex(all_dates)
            scaled_df[col] = ref_df[col].reindex(all_dates)

        for idx, bdf in enumerate(frames[1:], start=2):
            if anchor not in bdf.columns:
                warnings.append(f"Batch {idx} missing anchor '{anchor}'; skipped to avoid distorted scaling.")
                continue
            batch_anchor_mean = bdf[anchor].dropna().mean()
            if pd.isna(batch_anchor_mean) or batch_anchor_mean <= 0:
                warnings.append(f"Batch {idx} anchor '{anchor}' mean is zero/missing; skipped.")
                continue
            ratio = float(ref_anchor_mean) / float(batch_anchor_mean)
            for col in bdf.columns:
                if col == anchor or col in scaled_df.columns:
                    continue
                raw_df[col] = bdf[col].reindex(all_dates)
                scaled_df[col] = bdf[col].reindex(all_dates) * ratio
    else:
        for df in frames:
            for col in df.columns:
                if col not in scaled_df.columns:
                    raw_df[col] = df[col].reindex(all_dates)
                    scaled_df[col] = df[col].reindex(all_dates)

    if scaled_df.empty:
        return [], {}, {}, any_resampled, warnings

    global_max = scaled_df.max().max()
    if pd.notna(global_max) and global_max > 0:
        norm_df = (scaled_df / float(global_max)) * 100.0
    else:
        norm_df = scaled_df.copy()

    out_dates = [d.strftime("%Y-%m-%d") for d in norm_df.index]
    norm_series = {
        col: [None if pd.isna(v) else round(max(0.0, min(100.0, float(v))), 2) for v in norm_df[col].tolist()]
        for col in norm_df.columns
    }
    raw_series = {
        col: [None if pd.isna(v) else round(float(v), 3) for v in raw_df[col].tolist()]
        for col in raw_df.columns
    }
    return out_dates, norm_series, raw_series, any_resampled, warnings


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def analyze_single_keyword(
    keyword_row: Dict[str, Any],
    point_rows: List[Dict[str, Any]],
    forecast_row: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Compute velocity metrics for one keyword strictly from real DB points."""
    sorted_pts = sorted(point_rows, key=lambda r: r["point_date"])
    dates = [r["point_date"] for r in sorted_pts]
    values = [float(r["score"]) for r in sorted_pts if r.get("score") is not None]
    last_fetched = max((r.get("fetched_at") for r in sorted_pts if r.get("fetched_at")), default=None)
    if not last_fetched:
        last_fetched = keyword_row.get("last_fetched_at")

    data_status = keyword_row.get("data_status", "pending")
    n_points = len(values)
    current_score = round(values[-1], 1) if n_points > 0 else None
    peak_score = round(max(values), 1) if n_points > 0 else None
    min_score = round(min(values), 1) if n_points > 0 else None
    sparkline = [round(v, 1) for v in values[-12:]] if n_points > 0 else []

    baseline_score: Optional[float] = None
    recent_score: Optional[float] = None
    growth_rate: Optional[float] = None
    status = "Insufficient Data"

    if n_points >= MIN_POINTS_FOR_VELOCITY:
        arr = np.array(values, dtype=float)
        window = max(4, int(n_points * 0.25))
        recent_vals = arr[n_points - window :]
        baseline_vals = arr[max(0, n_points - 2 * window) : n_points - window]

        if len(baseline_vals) > 0:
            recent_mean = float(np.mean(recent_vals))
            baseline_mean = float(np.mean(baseline_vals))
            recent_score = round(recent_mean, 1)
            baseline_score = round(baseline_mean, 1)

            if baseline_mean > 0:
                growth_rate = round(((recent_mean - baseline_mean) / baseline_mean) * 100.0, 1)
                if growth_rate >= RISING_THRESHOLD:
                    status = "Rising"
                elif growth_rate <= DECLINING_THRESHOLD:
                    status = "Declining"
                else:
                    status = "Stable"
            else:
                status = "Insufficient Data"

    forecast_summary = None
    if forecast_row:
        forecast_summary = {
            "is_reliable": bool(forecast_row.get("is_reliable", False)),
            "label": forecast_row.get("label") if forecast_row.get("is_reliable") else None,
            "slope": float(forecast_row["slope"]) if forecast_row.get("slope") is not None else None,
            "mae": float(forecast_row["mae"]) if forecast_row.get("mae") is not None else None,
            "mape": float(forecast_row["mape"]) if forecast_row.get("mape") is not None else None,
            "backtest_weeks": forecast_row.get("backtest_weeks"),
            "unreliable_reason": forecast_row.get("unreliable_reason"),
            "trained_at": forecast_row.get("trained_at"),
        }

    return {
        "id": keyword_row.get("id"),
        "name": keyword_row.get("term", ""),
        "display_name": keyword_row.get("display_name") or keyword_row.get("term", "").title(),
        "slug": keyword_row.get("slug", ""),
        "category": keyword_row.get("gender", "unisex"),
        "subcategory_id": keyword_row.get("subcategory_id"),
        "current_score": current_score,
        "baseline_score": baseline_score,
        "recent_score": recent_score,
        "growth_rate": growth_rate,
        "status": status,
        "data_status": data_status,
        "is_stale": data_status == "stale",
        "points_count": n_points,
        "peak_score": peak_score,
        "min_score": min_score,
        "sparkline": sparkline,
        "dates": dates,
        "full_series": [round(v, 2) for v in values],
        "last_fetched_at": last_fetched,
        "forecast": forecast_summary,
    }


def analyze_from_db(
    keyword_rows: List[Dict[str, Any]],
    trend_point_rows: List[Dict[str, Any]],
    forecast_rows: Optional[List[Dict[str, Any]]] = None,
    latest_run: Optional[Dict[str, Any]] = None,
    stale_after_days: int = DEFAULT_STALE_AFTER_DAYS,
) -> Dict[str, Any]:
    """Assemble full trends API response solely from Supabase rows."""
    points_by_kw: Dict[str, List[Dict[str, Any]]] = {}
    for row in trend_point_rows:
        points_by_kw.setdefault(row["keyword_id"], []).append(row)

    forecasts_by_kw: Dict[str, Dict[str, Any]] = {}
    for row in forecast_rows or []:
        forecasts_by_kw[row["keyword_id"]] = row

    items: List[Dict[str, Any]] = []
    all_dates_set = set()
    latest_fetched_dt: Optional[datetime] = None

    for kw in keyword_rows:
        if kw.get("is_anchor"):
            continue
        kw_points = points_by_kw.get(kw["id"], [])
        item = analyze_single_keyword(kw, kw_points, forecasts_by_kw.get(kw["id"]))
        items.append(item)
        all_dates_set.update(item["dates"])
        dt = _parse_iso(item["last_fetched_at"])
        if dt and (latest_fetched_dt is None or dt > latest_fetched_dt):
            latest_fetched_dt = dt

    # Sort items with computable growth rate first (descending), then insufficient data last
    items.sort(
        key=lambda x: (
            x["growth_rate"] is not None,
            x["growth_rate"] if x["growth_rate"] is not None else -9999.0,
        ),
        reverse=True,
    )

    data_available = any(item["points_count"] > 0 for item in items)
    last_updated = latest_fetched_dt.isoformat() if latest_fetched_dt else None

    is_stale = False
    stale_notice = ""
    if latest_run and latest_run.get("status") in ("failed", "partial"):
        is_stale = True
        if data_available and last_updated:
            stale_notice = (
                "Showing last real data while the latest refresh encountered an issue. "
                "Data may be outdated."
            )
        else:
            stale_notice = "The latest data refresh failed and no real search data is stored yet."
    elif latest_fetched_dt is not None:
        age_days = (datetime.now(timezone.utc) - latest_fetched_dt).total_seconds() / 86400.0
        if age_days > stale_after_days:
            is_stale = True
            stale_notice = f"Data is {int(age_days)} days old (older than {stale_after_days}-day refresh target)."
    elif any(i["data_status"] == "stale" for i in items):
        is_stale = True
        stale_notice = "Showing previously fetched real data marked as stale."

    rising_items = [i for i in items if i["status"] == "Rising" and i["growth_rate"] is not None]
    top_rising = rising_items[:3]

    if top_rising:
        leader = top_rising[0]
        hero_headline = f"{leader['display_name']} searches are up {int(round(leader['growth_rate']))}%!"
    elif data_available:
        hero_headline = "Real Search Interest, Tracked Weekly"
    else:
        hero_headline = "Waiting for First Real Trend Refresh"

    return {
        "items": items,
        "dates": sorted(all_dates_set),
        "top_rising": top_rising,
        "hero_headline": hero_headline,
        "data_available": data_available,
        "last_updated": last_updated,
        "is_stale": is_stale,
        "stale_notice": stale_notice,
        "total_items": len(items),
        "rising_count": len(rising_items),
        "declining_count": sum(1 for i in items if i["status"] == "Declining"),
        "stable_count": sum(1 for i in items if i["status"] == "Stable"),
        "insufficient_count": sum(1 for i in items if i["status"] == "Insufficient Data"),
    }
