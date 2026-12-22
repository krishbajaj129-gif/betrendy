"""
Scheduled background job: fetch real Google Trends data via the configured
provider (default: SerpApi), resample daily -> weekly, rescale across batches
with the anchor term, compute backtested forecasts, and persist to Supabase.

Usage:
    python -m jobs.fetch_trends_job --geo IN --timeframes "today 3-m,today 12-m"
    python -m jobs.fetch_trends_job --geo IN --timeframes "today 12-m" --dry-run

SerpApi free plan budget note (250 searches/month, 50/hour):
    Each batch carries 4 keywords + 1 anchor term ("t shirt") = 1 API search.
    For 24 keywords across 1 timeframe = 6 searches/run (~24 searches/month weekly).
    Never run this script from web request handlers.
"""
import argparse
import logging
import sys
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from config import Config
import db_service
from forecast import forecast_item, generate_future_dates, MODEL_VERSION
from providers import get_provider, ProviderError
from trend_logic import build_batches, rescale_batches, MIN_POINTS_FOR_VELOCITY

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("BeTrendy.FetchJob")


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_fetch_job(
    geo: str = "IN",
    timeframe: str = "today 12-m",
    provider_name: Optional[str] = None,
    anchor_term: Optional[str] = None,
    max_batches: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, object]:
    """
    Execute one scheduled fetch & forecast refresh for `(geo, timeframe)`.

    Safety guarantees:
    - Never deletes or overwrites previous real `trend_points` if a fetch fails.
    - Marks previously fetched keywords as `stale` on failure (or `error` if never fetched).
    - Never invents numbers for missing or low-volume keywords.
    """
    geo = geo.upper()
    anchor = (anchor_term or Config.ANCHOR_KEYWORD).strip().lower()
    provider = get_provider(provider_name)

    keywords = db_service.list_active_keywords_for_job(geo=geo, include_anchors=True)
    if not keywords:
        logger.warning("No active keywords found in Supabase for geo=%s.", geo)
        return {"status": "skipped", "reason": "no_keywords"}

    kw_by_term: Dict[str, Dict] = {k["term"].strip().lower(): k for k in keywords}
    non_anchor_terms = [t for t, k in kw_by_term.items() if not k.get("is_anchor") and t != anchor]

    batches = build_batches(non_anchor_terms, anchor_term=anchor, max_per_query=provider.max_keywords_per_query)
    if max_batches is not None:
        batches = batches[: max(1, max_batches)]

    logger.info(
        "Starting fetch job: provider=%s geo=%s timeframe=%s keywords=%d batches=%d dry_run=%s",
        provider.name, geo, timeframe, len(non_anchor_terms), len(batches), dry_run,
    )

    if dry_run:
        return {
            "status": "dry_run",
            "provider": provider.name,
            "geo": geo,
            "timeframe": timeframe,
            "batches": batches,
            "estimated_requests": len(batches),
        }

    run_id = db_service.record_fetch_run_start(
        provider=provider.name,
        geo=geo,
        timeframe=timeframe,
        keywords_total=len(non_anchor_terms),
    )

    batch_results = []
    batch_errors: List[str] = []
    batch_uuid = str(uuid.uuid4())
    fetched_at = _utcnow_iso()

    for idx, batch in enumerate(batches, start=1):
        try:
            logger.info("Fetching batch %d/%d: %s", idx, len(batches), batch)
            result = provider.fetch_batch(batch, timeframe=timeframe, geo=geo)
            batch_results.append(result)
        except ProviderError as exc:
            msg = f"Batch {idx} ({batch}) failed: {exc}"
            logger.error(msg)
            batch_errors.append(msg)
            # Stop immediately on auth or quota exhaustion so we don't burn retries
            if exc.status_code in (401, 403, 429):
                break

    if not batch_results:
        _mark_keywords_failed(keywords, batch_errors)
        db_service.record_fetch_run_finish(
            run_id,
            status="failed",
            keywords_succeeded=0,
            keywords_failed=len(non_anchor_terms),
            points_written=0,
            error_summary="; ".join(batch_errors)[:1000],
        )
        return {"status": "failed", "errors": batch_errors, "points_written": 0}

    dates, norm_series, raw_series, is_resampled, scale_warnings = rescale_batches(
        batch_results,
        anchor_term=anchor,
        apply_rescaling=provider.requires_anchor_rescaling,
    )
    all_warnings = batch_errors + scale_warnings

    point_rows: List[Dict] = []
    succeeded_terms = set()

    for term, values in norm_series.items():
        kw = kw_by_term.get(term)
        if not kw:
            continue
        raw_vals = raw_series.get(term, [None] * len(values))
        non_null_points = []
        for date_str, score, raw_score in zip(dates, values, raw_vals):
            if score is None:
                continue
            point_rows.append({
                "keyword_id": kw["id"],
                "geo": geo,
                "timeframe": timeframe,
                "point_date": date_str,
                "score": score,
                "raw_score": raw_score,
                "anchor_term": anchor if provider.requires_anchor_rescaling else None,
                "is_resampled": is_resampled,
                "batch_id": batch_uuid,
                "provider": provider.name,
                "fetched_at": fetched_at,
            })
            non_null_points.append((date_str, score))

        if non_null_points:
            succeeded_terms.add(term)
            status = "ok" if len(non_null_points) >= MIN_POINTS_FOR_VELOCITY else "insufficient_data"
            db_service.update_keyword_fetch_status(
                kw["id"], data_status=status, last_fetched_at=fetched_at, last_error=None
            )

            # Compute & store backtested forecast on non-anchor items
            if not kw.get("is_anchor") and term != anchor:
                fc_dates = [d for d, _ in non_null_points]
                fc_vals = [v for _, v in non_null_points]
                fc = forecast_item(fc_vals, forecast_steps=8)
                future_dates = generate_future_dates(fc_dates[-1], 8) if fc["is_reliable"] else []
                db_service.upsert_forecast({
                    "keyword_id": kw["id"],
                    "geo": geo,
                    "timeframe": timeframe,
                    "model_version": MODEL_VERSION,
                    "forecast_dates": future_dates,
                    "forecast_values": fc["forecast_values"],
                    "slope": fc["slope"],
                    "intercept": fc["intercept"],
                    "r2_score": fc["r2_score"],
                    "mae": fc["mae"],
                    "mape": fc["mape"],
                    "backtest_weeks": fc["backtest_weeks"],
                    "is_reliable": fc["is_reliable"],
                    "unreliable_reason": fc["unreliable_reason"],
                    "label": fc["label"],
                    "trained_at": fetched_at,
                })
        else:
            db_service.update_keyword_fetch_status(
                kw["id"],
                data_status="insufficient_data",
                last_fetched_at=fetched_at,
                last_error="Provider returned no numeric values.",
            )

    points_written = db_service.upsert_trend_points(point_rows)

    # Mark any active non-anchor keywords that weren't updated as stale (preserving old data) or error
    failed_count = 0
    for term in non_anchor_terms:
        if term not in succeeded_terms:
            failed_count += 1
            kw = kw_by_term[term]
            new_status = "stale" if kw.get("last_fetched_at") else "error"
            db_service.update_keyword_fetch_status(
                kw["id"],
                data_status=new_status,
                last_error="Missing from latest fetch run.",
            )

    succeeded_count = len([t for t in succeeded_terms if t in non_anchor_terms])
    final_status = "success" if failed_count == 0 and not all_warnings else ("partial" if succeeded_count > 0 else "failed")

    db_service.record_fetch_run_finish(
        run_id,
        status=final_status,
        keywords_succeeded=succeeded_count,
        keywords_failed=failed_count,
        points_written=points_written,
        error_summary="; ".join(all_warnings)[:1000] if all_warnings else None,
    )

    logger.info(
        "Fetch job finished: status=%s succeeded=%d failed=%d points_written=%d",
        final_status, succeeded_count, failed_count, points_written,
    )
    return {
        "status": final_status,
        "keywords_succeeded": succeeded_count,
        "keywords_failed": failed_count,
        "points_written": points_written,
        "warnings": all_warnings,
    }


def _mark_keywords_failed(keywords: List[Dict], errors: List[str]) -> None:
    err_msg = "; ".join(errors)[:500] if errors else "Fetch failed."
    for kw in keywords:
        if kw.get("is_anchor"):
            continue
        new_status = "stale" if kw.get("last_fetched_at") else "error"
        db_service.update_keyword_fetch_status(kw["id"], data_status=new_status, last_error=err_msg)


def main():
    parser = argparse.ArgumentParser(description="Fetch real Google Trends data and persist to Supabase.")
    parser.add_argument("--geo", default="IN", help="Region code (e.g. IN, US, GB, ALL)")
    parser.add_argument("--timeframes", default="today 12-m", help="Comma-separated timeframes")
    parser.add_argument("--provider", default=None, help="Override TRENDS_PROVIDER")
    parser.add_argument("--max-batches", type=int, default=None, help="Cap API batches (saves quota)")
    parser.add_argument("--dry-run", action="store_true", help="Print batches & request count without calling API")
    args = parser.parse_args()

    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]
    any_failed = False
    for tf in timeframes:
        res = run_fetch_job(
            geo=args.geo,
            timeframe=tf,
            provider_name=args.provider,
            max_batches=args.max_batches,
            dry_run=args.dry_run,
        )
        print(res)
        if res.get("status") == "failed":
            any_failed = True

    sys.exit(1 if any_failed else 0)


if __name__ == "__main__":
    main()
