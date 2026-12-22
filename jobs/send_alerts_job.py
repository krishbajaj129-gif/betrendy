"""
Optional scheduled background job: send weekly watchlist trend alert emails
to verified users who opted into `weekly_alerts_enabled = TRUE`.

Uses the Resend HTTP API (no heavy email SDK needed).
Usage:
    python -m jobs.send_alerts_job --dry-run
    python -m jobs.send_alerts_job
"""
import argparse
import html
import logging
import sys
from typing import Dict, List
import requests

from config import Config
import db_service
from trend_logic import analyze_single_keyword

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("BeTrendy.AlertsJob")

RESEND_ENDPOINT = "https://api.resend.com/emails"


def build_digest_html(display_name: str, items: List[Dict], base_url: str) -> str:
    rows = []
    for item in items:
        name = html.escape(item["display_name"])
        url = f"{base_url.rstrip('/')}/trend/{html.escape(item['slug'])}"
        score = "—" if item["current_score"] is None else f"{item['current_score']}/100"
        growth = "—" if item["growth_rate"] is None else f"{'+' if item['growth_rate'] > 0 else ''}{item['growth_rate']}%"
        status = html.escape(item["status"])
        rows.append(
            f"<tr>"
            f"<td style='padding:8px;border-bottom:1px solid #222;'><a href='{url}' style='color:#ff2e93;'>{name}</a></td>"
            f"<td style='padding:8px;border-bottom:1px solid #222;'>{score}</td>"
            f"<td style='padding:8px;border-bottom:1px solid #222;'>{growth}</td>"
            f"<td style='padding:8px;border-bottom:1px solid #222;'>{status}</td>"
            f"</tr>"
        )
    account_url = f"{base_url.rstrip('/')}/account"
    safe_name = html.escape(display_name or "there")
    return (
        f"<div style='font-family:Inter,Arial,sans-serif;background:#090a0f;color:#f4f6fb;padding:24px;'>"
        f"<h2 style='margin:0 0 8px;'>Your Weekly BeTrendy Watchlist</h2>"
        f"<p style='color:#b6bfd3;'>Hi {safe_name}, here is the latest weekly search interest snapshot for your saved styles:</p>"
        f"<table style='width:100%;border-collapse:collapse;margin:16px 0;'>"
        f"<thead><tr style='color:#7f89a3;text-align:left;'>"
        f"<th style='padding:8px;'>Style</th><th style='padding:8px;'>Score</th>"
        f"<th style='padding:8px;'>Growth</th><th style='padding:8px;'>Status</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        f"<p style='font-size:12px;color:#7f89a3;'>Scores are relative Google Trends interest (0–100), not search counts. "
        f"Unsubscribe anytime from <a href='{account_url}' style='color:#ff7cc0;'>Account settings</a>.</p></div>"
    )


def send_alerts(dry_run: bool = False) -> Dict[str, int]:
    if not dry_run and (not Config.RESEND_API_KEY or not Config.ALERTS_FROM_EMAIL):
        logger.warning("RESEND_API_KEY or ALERTS_FROM_EMAIL not configured; skipping email send.")
        return {"subscribers": 0, "sent": 0, "skipped": 0}

    subscribers = db_service.list_alert_subscribers()
    sent = 0
    skipped = 0

    for user in subscribers:
        favs = db_service.list_favourites_for_user_admin(user["id"])
        kw_rows = [f["keywords"] for f in favs if f.get("keywords")]
        if not kw_rows:
            skipped += 1
            continue

        kw_ids = [k["id"] for k in kw_rows if k.get("id")]
        pts = db_service.get_trend_points(kw_ids, geo="IN", timeframe="today 12-m")
        pts_by_kw: Dict[str, List[Dict]] = {}
        for p in pts:
            pts_by_kw.setdefault(p["keyword_id"], []).append(p)

        analyzed = [analyze_single_keyword(k, pts_by_kw.get(k["id"], [])) for k in kw_rows]
        html_body = build_digest_html(user.get("display_name"), analyzed, Config.APP_BASE_URL)

        if dry_run:
            logger.info("DRY RUN: would send digest (%d items) to %s", len(analyzed), user["email"])
            sent += 1
            continue

        resp = requests.post(
            RESEND_ENDPOINT,
            headers={
                "Authorization": f"Bearer {Config.RESEND_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "from": Config.ALERTS_FROM_EMAIL,
                "to": [user["email"]],
                "subject": "Your Weekly BeTrendy Watchlist Update",
                "html": html_body,
            },
            timeout=15,
        )
        if 200 <= resp.status_code < 300:
            sent += 1
        else:
            logger.error("Failed sending digest to %s: HTTP %s", user["email"], resp.status_code)
            skipped += 1

    return {"subscribers": len(subscribers), "sent": sent, "skipped": skipped}


def main():
    parser = argparse.ArgumentParser(description="Send optional weekly BeTrendy watchlist alerts.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = send_alerts(dry_run=args.dry_run)
    print(result)
    sys.exit(0)


if __name__ == "__main__":
    main()
