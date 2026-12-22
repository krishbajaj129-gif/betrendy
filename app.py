"""
BeTrendy — Fashion Trend Analyzer & Predictor
Main Flask Application Server (Phase 2: Real Data Only via Supabase).

Guarantees:
- Pages and JSON APIs read EXCLUSIVELY from Supabase Postgres.
- Zero live Google/SerpApi calls during user HTTP requests.
- Zero sample data toggle, zero silent fallback to sample JSON, zero invented numbers.
- Reports honest "Last updated" timestamps, stale-data warnings, insufficient-data
  states, and backtest error metrics (hiding unreliable forecasts).
"""
import csv
import io
import logging
import os
import re
import secrets
import time
from functools import wraps
from typing import Any, Dict, List, Optional
from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, jsonify, session, Response, abort,
)
from config import Config
from werkzeug.middleware.proxy_fix import ProxyFix
from supabase_client import SupabaseNotConfiguredError
import auth_service
import db_service
import security_service
from trend_logic import analyze_from_db, analyze_single_keyword
from forecast import DISCLAIMER_NOTE

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("BeTrendy")

# Optional Sentry error tracking (activated only when SENTRY_DSN + sentry-sdk are present)
if Config.SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
        sentry_sdk.init(dsn=Config.SENTRY_DSN, integrations=[FlaskIntegration()], traces_sample_rate=0.1)
        logger.info("Sentry error logging initialized.")
    except ImportError:
        logger.warning("SENTRY_DSN is set but sentry-sdk is not installed.")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
VALID_TIMEFRAMES = {"today 3-m", "today 12-m", "today 5-y"}
VALID_GEOS = {"IN", "US", "GB", "ALL"}
_TAXONOMY_CACHE: Dict[str, Any] = {"ts": 0.0, "tree": {"men": [], "women": []}}
_TAXONOMY_TTL = 60.0

app = Flask(__name__)
app.config.from_object(Config)
if Config.TRUSTED_PROXY_COUNT > 0:
    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=Config.TRUSTED_PROXY_COUNT,
        x_proto=Config.TRUSTED_PROXY_COUNT,
        x_host=Config.TRUSTED_PROXY_COUNT,
    )


def _get_cached_taxonomy() -> Dict[str, List[Dict[str, Any]]]:
    """Load DB-driven taxonomy with a short 60s TTL (never hard-coded)."""
    now = time.time()
    if now - _TAXONOMY_CACHE["ts"] < _TAXONOMY_TTL and (
        _TAXONOMY_CACHE["tree"].get("men") or _TAXONOMY_CACHE["tree"].get("women")
    ):
        return _TAXONOMY_CACHE["tree"]
    if not Config.supabase_configured():
        return {"men": [], "women": []}
    try:
        tree = db_service.get_taxonomy_tree(geo="IN")
        _TAXONOMY_CACHE["ts"] = now
        _TAXONOMY_CACHE["tree"] = tree
        return tree
    except Exception:
        return _TAXONOMY_CACHE["tree"]


def invalidate_taxonomy_cache() -> None:
    _TAXONOMY_CACHE["ts"] = 0.0


# --- CSRF PROTECTION & SECURITY HEADERS ---
def get_csrf_token() -> str:
    """Generate or retrieve per-session CSRF token."""
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_hex(24)
    return session["_csrf_token"]


@app.context_processor
def inject_globals():
    """Inject strictly non-secret globals into all Jinja2 templates."""
    return {
        "csrf_token": get_csrf_token,
        "current_user": auth_service.get_current_user(),
        "nav_taxonomy": _get_cached_taxonomy(),
        "app_base_url": Config.APP_BASE_URL,
        "analytics_script_url": Config.ANALYTICS_SCRIPT_URL,
        "analytics_website_id": Config.ANALYTICS_WEBSITE_ID,
        "app_name": "BeTrendy",
        "year": 2026,
    }


@app.before_request
def csrf_protect():
    """Validate CSRF token on modifying HTTP requests (POST, PUT, DELETE)."""
    if request.method in ("POST", "PUT", "DELETE"):
        token = request.form.get("csrf_token") or request.headers.get("X-CSRFToken")
        session_token = session.get("_csrf_token")

        if not session_token or not token or not secrets.compare_digest(token, session_token):
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Invalid or expired CSRF security token."}), 403
            flash("Security token invalid or expired. Please submit the form again.", "danger")
            return redirect(request.referrer or url_for("index"))


@app.after_request
def add_security_headers(response):
    """Apply baseline HTTP security headers to every response."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


def _sanitize_filters():
    category = (request.args.get("category") or "both").strip().lower()
    if category not in ("both", "men", "women"):
        category = "both"
    geo = (request.args.get("geo") or "IN").strip().upper()
    if geo not in VALID_GEOS:
        geo = "IN"
    timeframe = (request.args.get("timeframe") or "today 12-m").strip()
    if timeframe not in VALID_TIMEFRAMES:
        timeframe = "today 12-m"
    return category, geo, timeframe


def _load_trends_from_db(category: str, geo: str, timeframe: str) -> Dict[str, Any]:
    """Load real trends & forecasts strictly from Supabase."""
    gender_filter = category if category in ("men", "women") else None
    keyword_rows = db_service.list_keywords(gender=gender_filter, geo=geo, include_anchors=False)
    keyword_ids = [kw["id"] for kw in keyword_rows if kw.get("id")]

    point_rows = db_service.get_trend_points(keyword_ids, geo=geo, timeframe=timeframe) if keyword_ids else []
    forecast_rows = db_service.get_forecasts(keyword_ids, geo=geo, timeframe=timeframe) if keyword_ids else []

    latest_run: Optional[Dict[str, Any]] = None
    if Config.service_role_configured():
        try:
            latest_run = db_service.get_latest_fetch_run(geo=geo, timeframe=timeframe)
        except Exception:
            latest_run = None

    return analyze_from_db(
        keyword_rows=keyword_rows,
        trend_point_rows=point_rows,
        forecast_rows=forecast_rows,
        latest_run=latest_run,
        stale_after_days=Config.STALE_AFTER_DAYS,
    )


# --- PAGE ROUTES ---
@app.route("/")
def index():
    """Main Trend Analyzer Dashboard (data loaded from /api/trends -> Supabase)."""
    category, geo, timeframe = _sanitize_filters()
    return render_template(
        "index.html",
        current_category=category,
        current_geo=geo,
        current_timeframe=timeframe,
    )


@app.route("/favourites")
def favourites_page():
    """Saved Favourites view backed strictly by Supabase Postgres (RLS enforced)."""
    user = auth_service.get_current_user()
    if not user.is_authenticated:
        return render_template("favourites.html", favourites=[])

    token = auth_service.get_access_token()
    try:
        rows = db_service.list_favourites(user.id, token)
    except SupabaseNotConfiguredError:
        flash("Database is not configured yet. Set Supabase keys in .env to load saved items.", "warning")
        return render_template("favourites.html", favourites=[])
    except Exception:
        flash("Could not load your saved favourites right now. Please try again.", "danger")
        return render_template("favourites.html", favourites=[])

    fav_items = []
    for row in rows:
        kw = row.get("keywords") or {}
        term = kw.get("term") or ""
        if not term:
            continue
        fav_items.append({
            "id": row["id"],
            "keyword_id": row["keyword_id"],
            "item_name": kw.get("display_name") or term,
            "term": term,
            "category": kw.get("gender") or "unisex",
            "created_at": row.get("created_at"),
            "data_status": kw.get("data_status", "pending"),
            "last_fetched_at": kw.get("last_fetched_at"),
        })

    return render_template("favourites.html", favourites=fav_items)


@app.route("/about")
def about():
    """About page."""
    return render_template("about.html")


@app.route("/how-it-works")
def how_it_works():
    """Permanent 301 redirect to /about so legacy links do not break."""
    return redirect(url_for("about"), code=301)


@app.route("/privacy")
def privacy():
    """Draft Privacy Policy page for user review before public launch."""
    return render_template("privacy.html")


@app.route("/terms")
def terms():
    """Draft Terms of Service page for user review before public launch."""
    return render_template("terms.html")


@app.route("/compare")
def compare_page():
    """Side-by-side shareable comparison of up to 5 tracked clothing types."""
    _, geo, timeframe = _sanitize_filters()
    raw = (request.args.get("items") or "").strip()
    requested = [s.strip().lower() for s in raw.split(",") if s.strip()][:5]

    all_keywords: List[Dict[str, Any]] = []
    selected: List[Dict[str, Any]] = []
    hist_dates: List[str] = []
    series_map: Dict[str, List[Optional[float]]] = {}
    last_updated = None

    try:
        all_keywords = db_service.list_keywords(geo=geo, include_anchors=False)
        if not requested and all_keywords:
            requested = [k["slug"] for k in all_keywords[:2]]
        selected_rows = [
            k for k in all_keywords
            if k.get("slug", "").lower() in requested or k.get("term", "").lower() in requested
        ]
        sel_ids = [k["id"] for k in selected_rows]
        pts = db_service.get_trend_points(sel_ids, geo=geo, timeframe=timeframe) if sel_ids else []
        fcs = db_service.get_forecasts(sel_ids, geo=geo, timeframe=timeframe) if sel_ids else []
        analysis = analyze_from_db(selected_rows, pts, fcs, stale_after_days=Config.STALE_AFTER_DAYS)
        selected = analysis["items"]
        hist_dates = analysis["dates"]
        last_updated = analysis["last_updated"]

        pts_by_kw: Dict[str, Dict[str, float]] = {}
        for r in pts:
            if r.get("score") is not None:
                pts_by_kw.setdefault(r["keyword_id"], {})[r["point_date"]] = float(r["score"])
        for item in selected:
            m = pts_by_kw.get(item["id"], {})
            series_map[item["display_name"]] = [m.get(d) for d in hist_dates]
    except SupabaseNotConfiguredError:
        flash("Database is not configured yet.", "warning")
    except Exception:
        logger.exception("Error loading comparison view")
        flash("Could not load comparison data right now.", "danger")

    return render_template(
        "compare.html",
        all_keywords=all_keywords,
        selected=selected,
        selected_slugs=[s["slug"] for s in selected],
        hist_dates=hist_dates,
        series_map=series_map,
        last_updated=last_updated,
        current_geo=geo,
        current_timeframe=timeframe,
    )


# --- ADMIN PANEL (STRICT RBAC: profiles.role == 'admin') ---
def admin_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        user = auth_service.get_current_user()
        if not user.is_authenticated:
            flash("Please log in with an admin account to continue.", "info")
            return redirect(url_for("login", next=request.path))
        if not user.is_admin:
            abort(403)
        return view_func(*args, **kwargs)
    return wrapped


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower().strip()).strip("-")


@app.route("/admin", methods=["GET"])
@admin_required
def admin_dashboard():
    try:
        categories = db_service.admin_list_categories()
        keywords = db_service.admin_list_keywords(geo="IN")
        custom_items = db_service.admin_list_custom_items()
        fetch_runs = db_service.admin_list_fetch_runs(limit=15)
        subcategories = db_service.list_subcategories()
    except Exception:
        logger.exception("Admin dashboard load failed")
        flash("Could not load admin data from Supabase.", "danger")
        categories, keywords, custom_items, fetch_runs, subcategories = [], [], [], [], []
    return render_template(
        "admin.html",
        categories=categories,
        subcategories=subcategories,
        keywords=keywords,
        custom_items=custom_items,
        fetch_runs=fetch_runs,
    )


@app.route("/admin/categories", methods=["POST"])
@admin_required
def admin_add_category():
    gender = (request.form.get("gender") or "").strip().lower()
    name = (request.form.get("name") or "").strip()
    slug = _slugify(request.form.get("slug") or name)
    desc = (request.form.get("description") or "").strip()
    if gender not in ("men", "women", "unisex") or not name or not slug:
        flash("Provide valid gender and category name.", "warning")
        return redirect(url_for("admin_dashboard"))
    try:
        db_service.admin_create_category(gender, name, slug, desc)
        invalidate_taxonomy_cache()
        flash(f"Added category '{name}'.", "success")
    except Exception:
        logger.exception("Failed adding category")
        flash("Could not add category (it may already exist).", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/categories/<category_id>/toggle", methods=["POST"])
@admin_required
def admin_toggle_category(category_id: str):
    is_active = request.form.get("is_active") == "1"
    try:
        db_service.admin_toggle_category(category_id, is_active)
        invalidate_taxonomy_cache()
        flash("Category updated.", "success")
    except Exception:
        flash("Could not update category.", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/keywords", methods=["POST"])
@admin_required
def admin_add_keyword():
    term = (request.form.get("term") or "").strip().lower()
    display_name = (request.form.get("display_name") or term.title()).strip()
    slug = _slugify(request.form.get("slug") or display_name)
    gender = (request.form.get("gender") or "unisex").strip().lower()
    subcategory_id = (request.form.get("subcategory_id") or "").strip() or None
    is_active = request.form.get("is_active") == "on"
    if len(term) < 2 or gender not in ("men", "women", "unisex") or not slug:
        flash("Provide a valid search term and gender.", "warning")
        return redirect(url_for("admin_dashboard"))
    try:
        db_service.admin_create_keyword(term, display_name, slug, gender, "IN", subcategory_id, is_active)
        invalidate_taxonomy_cache()
        flash(f"Added keyword '{display_name}'.", "success")
    except Exception:
        logger.exception("Failed adding keyword")
        flash("Could not add keyword (it may already exist).", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/keywords/<keyword_id>/toggle", methods=["POST"])
@admin_required
def admin_toggle_keyword(keyword_id: str):
    is_active = request.form.get("is_active") == "1"
    try:
        db_service.admin_toggle_keyword(keyword_id, is_active)
        invalidate_taxonomy_cache()
        flash("Keyword tracking status updated.", "success")
    except Exception:
        flash("Could not update keyword.", "danger")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/custom-items/<item_id>/<action>", methods=["POST"])
@admin_required
def admin_review_custom_item(item_id: str, action: str):
    if action not in ("approved", "rejected"):
        abort(400)
    try:
        db_service.admin_update_custom_item_status(item_id, action)
        if action == "approved":
            term = (request.form.get("term") or "").strip().lower()
            geo = (request.form.get("geo") or "IN").strip().upper()
            if term:
                try:
                    db_service.admin_create_keyword(term, term.title(), _slugify(term), "unisex", geo, None, True)
                    invalidate_taxonomy_cache()
                except Exception:
                    pass
        flash(f"Custom item marked {action}.", "success")
    except Exception:
        flash("Could not update custom request.", "danger")
    return redirect(url_for("admin_dashboard"))


# --- SEO: SITEMAP, ROBOTS & CUSTOM ERROR PAGES ---
@app.route("/sitemap.xml")
def sitemap_xml():
    base = Config.APP_BASE_URL.rstrip("/")
    urls = [
        f"{base}/",
        f"{base}/explore",
        f"{base}/explore/men",
        f"{base}/explore/women",
        f"{base}/compare",
        f"{base}/about",
        f"{base}/privacy",
        f"{base}/terms",
    ]
    if Config.supabase_configured():
        try:
            tree = _get_cached_taxonomy()
            for g, cats in tree.items():
                for c in cats:
                    urls.append(f"{base}/explore/{g}/{c['slug']}")
                    for s in c.get("subcategories", []):
                        urls.append(f"{base}/explore/{g}/{c['slug']}/{s['slug']}")
            for kw in db_service.list_keywords(geo="IN", include_anchors=False):
                if kw.get("slug"):
                    urls.append(f"{base}/trend/{kw['slug']}")
        except Exception:
            pass
    xml_items = "".join(f"<url><loc>{u}</loc></url>" for u in dict.fromkeys(urls))
    xml = f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{xml_items}</urlset>'
    return Response(xml, mimetype="application/xml")


@app.route("/robots.txt")
def robots_txt():
    base = Config.APP_BASE_URL.rstrip("/")
    body = f"User-agent: *\nAllow: /\nDisallow: /admin\nDisallow: /account\nDisallow: /api/\nSitemap: {base}/sitemap.xml\n"
    return Response(body, mimetype="text/plain")


@app.errorhandler(403)
def forbidden_error(_err):
    return render_template("error.html", code=403, title="Access denied", message="You don't have permission to view this page."), 403


@app.errorhandler(404)
def not_found_error(_err):
    return render_template("error.html", code=404, title="Page not found", message="That style or page doesn't exist — explore our live fashion catalog instead."), 404


@app.errorhandler(500)
def internal_error(err):
    logger.exception("Unhandled server error: %s", err)
    return render_template("error.html", code=500, title="Something went wrong", message="We ran into an unexpected error. Please try again in a moment."), 500


# --- CATEGORY EXPLORER & DEDICATED TYPE PAGES (DB-DRIVEN) ---
def _build_breadcrumbs(*crumbs):
    return [{"label": label, "url": url} for label, url in crumbs]


def _render_explore(
    gender: Optional[str] = None,
    category_slug: Optional[str] = None,
    sub_slug: Optional[str] = None,
):
    _, geo, timeframe = _sanitize_filters()
    search_q = (request.args.get("q") or "").strip()
    status_filter = (request.args.get("status") or "").strip()
    sort_by = (request.args.get("sort") or "growth").strip().lower()

    tree = _get_cached_taxonomy()
    active_category = None
    active_sub = None
    breadcrumbs = _build_breadcrumbs(("Home", url_for("index")), ("Explore", url_for("explore")))
    page_title = "Explore Fashion Categories"
    page_subtitle = "Browse Indian fashion search trends by gender, category, and style type."

    try:
        if sub_slug and gender and category_slug:
            active_category = db_service.get_category_by_slug(gender, category_slug)
            active_sub = db_service.get_subcategory_by_slug(sub_slug)
            if not active_category or not active_sub:
                abort(404)
            breadcrumbs += [
                (gender.title(), url_for("explore_gender", gender=gender)),
                (active_category["name"], url_for("explore_category", gender=gender, category_slug=category_slug)),
                (active_sub["name"], None),
            ]
            page_title = f"{gender.title()}'s {active_sub['name']}"
            page_subtitle = active_sub.get("description") or ""
            keyword_rows = db_service.list_keywords_for_subcategory(active_sub["id"], geo=geo)
        elif category_slug and gender:
            active_category = db_service.get_category_by_slug(gender, category_slug)
            if not active_category:
                abort(404)
            breadcrumbs += [
                (gender.title(), url_for("explore_gender", gender=gender)),
                (active_category["name"], None),
            ]
            page_title = f"{gender.title()}'s {active_category['name']}"
            page_subtitle = active_category.get("description") or ""
            keyword_rows = db_service.list_keywords_for_category(active_category["id"], geo=geo)
        elif gender:
            if gender not in ("men", "women"):
                abort(404)
            breadcrumbs += [(gender.title(), None)]
            page_title = f"{gender.title()}'s Fashion Trends"
            page_subtitle = f"All tracked categories and silhouettes for {gender}."
            keyword_rows = db_service.list_keywords(gender=gender, geo=geo, include_anchors=False)
        else:
            keyword_rows = db_service.list_keywords(geo=geo, include_anchors=False)

        kw_ids = [k["id"] for k in keyword_rows if k.get("id")]
        pt_rows = db_service.get_trend_points(kw_ids, geo=geo, timeframe=timeframe) if kw_ids else []
        fc_rows = db_service.get_forecasts(kw_ids, geo=geo, timeframe=timeframe) if kw_ids else []
        analysis = analyze_from_db(keyword_rows, pt_rows, fc_rows, stale_after_days=Config.STALE_AFTER_DAYS)
        items = analysis["items"]
    except SupabaseNotConfiguredError:
        analysis = {"items": [], "last_updated": None, "is_stale": False, "stale_notice": ""}
        items = []
        flash("Database is not configured yet. Set Supabase keys in .env to browse categories.", "warning")

    if search_q:
        ql = search_q.lower()
        items = [i for i in items if ql in i["name"].lower() or ql in i["display_name"].lower()]
    if status_filter in ("Rising", "Stable", "Declining", "Insufficient Data"):
        items = [i for i in items if i["status"] == status_filter]

    if sort_by == "score":
        items.sort(key=lambda x: x["current_score"] if x["current_score"] is not None else -1, reverse=True)
    elif sort_by == "name":
        items.sort(key=lambda x: x["display_name"].lower())
    else:
        items.sort(key=lambda x: (x["growth_rate"] is not None, x["growth_rate"] or -9999), reverse=True)

    categories_list = tree.get(gender, []) if gender in ("men", "women") else (tree.get("men", []) + tree.get("women", []))
    sub_groups = []
    if active_category:
        for cat in tree.get(gender, []):
            if cat.get("id") == active_category.get("id"):
                sub_groups = cat.get("subcategories", [])
                break

    return render_template(
        "explore.html",
        page_title=page_title,
        page_subtitle=page_subtitle,
        breadcrumbs=breadcrumbs,
        taxonomy=tree,
        categories_list=categories_list,
        sub_groups=sub_groups,
        active_gender=gender,
        active_category=active_category,
        active_sub=active_sub,
        items=items,
        analysis=analysis,
        current_geo=geo,
        current_timeframe=timeframe,
        search_q=search_q,
        status_filter=status_filter,
        sort_by=sort_by,
    )


@app.route("/explore")
def explore():
    return _render_explore()


@app.route("/explore/<gender>")
def explore_gender(gender: str):
    return _render_explore(gender=gender.lower())


@app.route("/explore/<gender>/<category_slug>")
def explore_category(gender: str, category_slug: str):
    return _render_explore(gender=gender.lower(), category_slug=category_slug.lower())


@app.route("/explore/<gender>/<category_slug>/<sub_slug>")
def explore_subcategory(gender: str, category_slug: str, sub_slug: str):
    return _render_explore(gender=gender.lower(), category_slug=category_slug.lower(), sub_slug=sub_slug.lower())


def _load_keyword_detail(slug: str, geo: str, timeframe: str) -> Optional[Dict[str, Any]]:
    kw = db_service.get_keyword_by_slug(slug)
    if not kw:
        return None
    pts = db_service.get_trend_points([kw["id"]], geo=geo, timeframe=timeframe)
    fcs = db_service.get_forecasts([kw["id"]], geo=geo, timeframe=timeframe)
    fc_row = fcs[0] if fcs else None
    detail = analyze_single_keyword(kw, pts, fc_row)

    # Reliable forecast payload only
    forecast_payload = None
    if fc_row:
        is_rel = bool(fc_row.get("is_reliable", False))
        forecast_payload = {
            "is_reliable": is_rel,
            "forecast_dates": (fc_row.get("forecast_dates") or []) if is_rel else [],
            "forecast_values": (fc_row.get("forecast_values") or []) if is_rel else [],
            "label": fc_row.get("label") if is_rel else None,
            "slope": float(fc_row["slope"]) if fc_row.get("slope") is not None else None,
            "mae": float(fc_row["mae"]) if fc_row.get("mae") is not None else None,
            "mape": float(fc_row["mape"]) if fc_row.get("mape") is not None else None,
            "backtest_weeks": fc_row.get("backtest_weeks") or 0,
            "unreliable_reason": fc_row.get("unreliable_reason"),
            "disclaimer": DISCLAIMER_NOTE,
        }

    # Build breadcrumbs via subcategory -> category -> gender
    sub_info = None
    cat_info = None
    if kw.get("subcategory_id"):
        tree = _get_cached_taxonomy()
        for g_key, cats in tree.items():
            for c in cats:
                for s in c.get("subcategories", []):
                    if s["id"] == kw["subcategory_id"]:
                        sub_info = s
                        cat_info = c
                        break

    similar_rows = db_service.list_similar_keywords(kw, limit=6)
    sim_ids = [r["id"] for r in similar_rows]
    sim_pts = db_service.get_trend_points(sim_ids, geo=geo, timeframe=timeframe) if sim_ids else []
    sim_analysis = analyze_from_db(similar_rows, sim_pts, stale_after_days=Config.STALE_AFTER_DAYS)

    user = auth_service.get_current_user()
    is_fav = False
    if user.is_authenticated and Config.supabase_configured():
        try:
            fav_rows = db_service.list_favourites(user.id, auth_service.get_access_token())
            is_fav = any(r.get("keyword_id") == kw["id"] for r in fav_rows)
        except Exception:
            is_fav = False

    return {
        "keyword": detail,
        "forecast": forecast_payload,
        "category": cat_info,
        "subcategory": sub_info,
        "similar_items": sim_analysis["items"],
        "is_favourite": is_fav,
        "geo": geo,
        "timeframe": timeframe,
    }


@app.route("/trend/<slug>")
def trend_detail(slug: str):
    """Dedicated page for a single clothing style type with trend, forecast, and similar items."""
    _, geo, timeframe = _sanitize_filters()
    try:
        data = _load_keyword_detail(slug, geo, timeframe)
    except SupabaseNotConfiguredError:
        flash("Database is not configured yet.", "warning")
        return redirect(url_for("index"))

    if not data:
        abort(404)

    crumbs = [("Home", url_for("index")), ("Explore", url_for("explore"))]
    if data["category"]:
        g = data["category"]["gender"]
        crumbs.append((g.title(), url_for("explore_gender", gender=g)))
        crumbs.append((data["category"]["name"], url_for("explore_category", gender=g, category_slug=data["category"]["slug"])))
        if data["subcategory"]:
            crumbs.append((
                data["subcategory"]["name"],
                url_for("explore_subcategory", gender=g, category_slug=data["category"]["slug"], sub_slug=data["subcategory"]["slug"]),
            ))
    crumbs.append((data["keyword"]["display_name"], None))

    return render_template(
        "trend_detail.html",
        breadcrumbs=_build_breadcrumbs(*crumbs),
        **data,
    )


@app.route("/api/taxonomy", methods=["GET"])
def api_taxonomy():
    """Return full DB-driven Gender -> Category -> Subcategory hierarchy."""
    geo = (request.args.get("geo") or "IN").strip().upper()
    if geo not in VALID_GEOS:
        geo = "IN"
    try:
        return jsonify({"taxonomy": db_service.get_taxonomy_tree(geo=geo), "geo": geo})
    except SupabaseNotConfiguredError:
        return jsonify({"error": "Database is not configured.", "taxonomy": {"men": [], "women": []}}), 503


@app.route("/api/keywords/<slug>", methods=["GET"])
def api_keyword_detail(slug: str):
    """JSON detail for one clothing type including series, forecast, and similar items."""
    _, geo, timeframe = _sanitize_filters()
    try:
        data = _load_keyword_detail(slug, geo, timeframe)
    except SupabaseNotConfiguredError:
        return jsonify({"error": "Database is not configured."}), 503
    if not data:
        return jsonify({"error": "Trend item not found."}), 404
    return jsonify(data)


@app.route("/api/search", methods=["GET"])
def api_search():
    """DB-backed keyword search endpoint."""
    q = (request.args.get("q") or "").strip()
    geo = (request.args.get("geo") or "IN").strip().upper()
    if geo not in VALID_GEOS:
        geo = "IN"
    if len(q) < 2:
        return jsonify({"results": []})
    try:
        return jsonify({"results": db_service.search_keywords(q, geo=geo)})
    except SupabaseNotConfiguredError:
        return jsonify({"error": "Database is not configured.", "results": []}), 503


# --- AUTHENTICATION & SECURITY ROUTES (Supabase Auth via Flask) ---
@app.route("/register", methods=["GET", "POST"])
def register():
    """User registration with rate limiting, strength check, and anti-enumeration."""
    if auth_service.get_current_user().is_authenticated:
        return redirect(url_for("index"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        display_name = request.form.get("display_name", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        client_ip = security_service.get_client_ip(request)

        # Rate limit sign-up attempts per IP (and per email+IP when valid)
        if Config.service_role_configured():
            try:
                ip_limited, retry_s = security_service.check_and_record_rate_limit("signup_ip", client_ip)
                email_limited, retry_s2 = (False, 0)
                if EMAIL_RE.match(email):
                    email_limited, retry_s2 = security_service.check_and_record_rate_limit("signup_email", client_ip, email=email)
                if ip_limited or email_limited:
                    mins = max(1, (max(retry_s, retry_s2) + 59) // 60)
                    flash(f"Too many sign-up attempts. Please try again in about {mins} minute(s).", "danger")
                    return render_template("register.html", email=email, display_name=display_name), 429
            except Exception:
                pass

        if not EMAIL_RE.match(email):
            flash("Please enter a valid email address.", "warning")
            return render_template("register.html", email=email, display_name=display_name), 400

        if display_name and (len(display_name) < 2 or len(display_name) > 50):
            flash("Display name must be between 2 and 50 characters.", "warning")
            return render_template("register.html", email=email, display_name=display_name), 400

        pw_ok, _, pw_missing = security_service.validate_password_strength(password)
        if not pw_ok:
            flash("Password needs: " + ", ".join(pw_missing) + ".", "warning")
            return render_template("register.html", email=email, display_name=display_name), 400

        if password != confirm:
            flash("Passwords do not match.", "danger")
            return render_template("register.html", email=email, display_name=display_name), 400

        try:
            response = auth_service.sign_up_user(
                email=email,
                password=password,
                display_name=display_name or email.split("@", 1)[0],
                email_redirect_to=f"{Config.APP_BASE_URL}/auth/callback?type=signup",
            )
            auth_session = getattr(response, "session", None)
            auth_user = getattr(response, "user", None)
            if auth_session and auth_user:
                auth_service.store_auth_session(auth_session, auth_user)
                flash("Your account has been created and you're logged in.", "success")
                return redirect(url_for("index"))

            flash(
                "If this email can be registered, we've sent a verification link. "
                "Please check your inbox before logging in.",
                "info",
            )
            return redirect(url_for("verify_email"))
        except SupabaseNotConfiguredError:
            flash("Authentication is not configured yet. Please set Supabase keys in .env.", "danger")
            return render_template("register.html", email=email, display_name=display_name), 503
        except Exception:
            flash(
                "If this email can be registered, we've sent a verification link. "
                "If you already have an account, try logging in or resetting your password.",
                "info",
            )
            return redirect(url_for("verify_email"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    """
    Server-enforced password login via Flask -> Supabase Auth.
    After 3 wrong passwords, locks that (email + IP) pair for 15 minutes,
    returns HTTP 429, displays a live countdown timer, and offers password reset.
    """
    if auth_service.get_current_user().is_authenticated:
        return redirect(url_for("index"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        client_ip = security_service.get_client_ip(request)
        next_page = request.args.get("next") or request.form.get("next")

        if not EMAIL_RE.match(email) or not password:
            flash("Invalid email or password.", "danger")
            return render_template("login.html", email=email, next_page=next_page), 400

        # 1. Check server-side lockout BEFORE calling Supabase Auth
        if Config.service_role_configured():
            try:
                is_locked, remaining_s, locked_until = security_service.check_login_lockout(email, client_ip)
                if is_locked:
                    return render_template(
                        "login.html",
                        email=email,
                        next_page=next_page,
                        locked_seconds=remaining_s,
                        locked_until=locked_until,
                    ), 429
            except Exception:
                pass

        # 2. Authenticate strictly through Flask -> Supabase Auth
        try:
            auth_session, auth_user, profile = auth_service.sign_in_user(email, password)
            if auth_session and auth_user:
                if Config.service_role_configured():
                    try:
                        security_service.clear_login_failures(email, client_ip)
                    except Exception:
                        pass
                auth_service.store_auth_session(auth_session, auth_user, profile)
                flash("Welcome back to BeTrendy!", "success")
                if security_service.is_safe_redirect(next_page):
                    return redirect(next_page)
                return redirect(url_for("index"))
            auth_failed = True
        except SupabaseNotConfiguredError:
            flash("Authentication is not configured yet. Please set Supabase keys in .env.", "danger")
            return render_template("login.html", email=email, next_page=next_page), 503
        except Exception:
            auth_failed = True

        # 3. Record failed password attempt & enforce 3-strike 15-min lock
        if auth_failed:
            if Config.service_role_configured():
                try:
                    is_locked, remaining_s, locked_until, failed_count = security_service.record_failed_login(email, client_ip)
                    if is_locked:
                        return render_template(
                            "login.html",
                            email=email,
                            next_page=next_page,
                            locked_seconds=remaining_s,
                            locked_until=locked_until,
                        ), 429
                    remaining_tries = max(0, security_service.MAX_LOGIN_ATTEMPTS - failed_count)
                    flash(
                        f"Invalid email or password. ({remaining_tries} attempt(s) remaining before a 15-minute lock.)",
                        "danger",
                    )
                    return render_template("login.html", email=email, next_page=next_page), 401
                except Exception:
                    pass
            flash("Invalid email or password.", "danger")
            return render_template("login.html", email=email, next_page=next_page), 401

    return render_template("login.html", next_page=request.args.get("next"))


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """Rate-limited password reset request with anti-enumeration generic response."""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        client_ip = security_service.get_client_ip(request)

        if Config.service_role_configured():
            try:
                ip_lim, r1 = security_service.check_and_record_rate_limit("reset_ip", client_ip)
                em_lim, r2 = (False, 0)
                if EMAIL_RE.match(email):
                    em_lim, r2 = security_service.check_and_record_rate_limit("reset_email", client_ip, email=email)
                if ip_lim or em_lim:
                    mins = max(1, (max(r1, r2) + 59) // 60)
                    flash(f"Too many password reset requests. Please wait about {mins} minute(s).", "danger")
                    return render_template("forgot_password.html", email=email), 429
            except Exception:
                pass

        if EMAIL_RE.match(email):
            try:
                auth_service.send_password_reset(
                    email=email,
                    redirect_to=f"{Config.APP_BASE_URL}/auth/callback?type=recovery",
                )
            except Exception:
                pass  # Never leak whether the email exists

        flash(
            "If an account exists for that email, we've sent a password reset link. Please check your inbox.",
            "info",
        )
        return redirect(url_for("login"))

    return render_template("forgot_password.html")


@app.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    """Complete password reset using a server-stored recovery token from callback."""
    rec_access = session.get("recovery_access_token")
    rec_refresh = session.get("recovery_refresh_token")

    if request.method == "POST":
        if not rec_access or not rec_refresh:
            flash("Your password reset session has expired. Please request a new reset link.", "warning")
            return redirect(url_for("forgot_password"))

        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        pw_ok, _, pw_missing = security_service.validate_password_strength(password)
        if not pw_ok:
            flash("Password needs: " + ", ".join(pw_missing) + ".", "warning")
            return render_template("reset_password.html", has_recovery_session=True), 400
        if password != confirm:
            flash("Passwords do not match.", "danger")
            return render_template("reset_password.html", has_recovery_session=True), 400

        try:
            auth_service.update_user_password(rec_access, rec_refresh, password)
            session.pop("recovery_access_token", None)
            session.pop("recovery_refresh_token", None)
            flash("Your password has been updated. Please log in with your new password.", "success")
            return redirect(url_for("login"))
        except Exception:
            flash("Could not reset password. Your link may have expired — please request a new one.", "danger")
            return redirect(url_for("forgot_password"))

    return render_template("reset_password.html", has_recovery_session=bool(rec_access and rec_refresh))


@app.route("/verify-email", methods=["GET", "POST"])
def verify_email():
    """Email verification status and rate-limited resend form."""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        client_ip = security_service.get_client_ip(request)
        if Config.service_role_configured() and EMAIL_RE.match(email):
            try:
                limited, retry_s = security_service.check_and_record_rate_limit("verify_email", client_ip, email=email)
                if limited:
                    mins = max(1, (retry_s + 59) // 60)
                    flash(f"Too many verification requests. Please wait about {mins} minute(s).", "danger")
                    return render_template("verify_email.html", email=email), 429
            except Exception:
                pass
        if EMAIL_RE.match(email):
            try:
                auth_service.resend_verification_email(
                    email=email,
                    redirect_to=f"{Config.APP_BASE_URL}/auth/callback?type=signup",
                )
            except Exception:
                pass
        flash("If that email needs verification, we've sent a fresh confirmation link.", "info")
        return redirect(url_for("verify_email"))

    return render_template("verify_email.html")


@app.route("/auth/google")
def auth_google():
    """Initiate Google Sign-In via Supabase OAuth."""
    try:
        state = secrets.token_urlsafe(16)
        session["oauth_state"] = state
        oauth_url = auth_service.get_google_oauth_url(
            redirect_to=f"{Config.APP_BASE_URL}/auth/callback"
        )
        return redirect(oauth_url)
    except SupabaseNotConfiguredError:
        flash("Google sign-in is not configured yet.", "danger")
        return redirect(url_for("login"))
    except Exception:
        flash("Could not start Google sign-in right now. Please try again.", "danger")
        return redirect(url_for("login"))


@app.route("/auth/callback", methods=["GET", "POST"])
def auth_callback():
    """
    Handle OAuth / email verification / password recovery redirects from Supabase.
    Supports both PKCE (`?code=...`) and implicit hash-fragment bridge (POST JSON).
    """
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        access_token = (data.get("access_token") or "").strip()
        refresh_token = (data.get("refresh_token") or "").strip()
        flow_type = (data.get("type") or "").strip().lower()
        if not access_token or not refresh_token:
            return jsonify({"error": "Missing auth tokens."}), 400
        if flow_type == "recovery":
            session["recovery_access_token"] = access_token
            session["recovery_refresh_token"] = refresh_token
            return jsonify({"redirect": url_for("reset_password")})
        from supabase_client import verify_user_token
        user_obj = verify_user_token(access_token)
        if not user_obj:
            return jsonify({"error": "Invalid verification token."}), 401
        profile = None
        try:
            profile = db_service.get_profile(str(user_obj.id), access_token)
        except Exception:
            profile = None
        class _Sess:
            pass
        s = _Sess()
        s.access_token = access_token
        s.refresh_token = refresh_token
        auth_service.store_auth_session(s, user_obj, profile)
        return jsonify({"redirect": url_for("index")})

    code = request.args.get("code", "").strip()
    flow_type = request.args.get("type", "").strip().lower()
    if not code:
        # Render tiny client bridge that forwards URL hash (#access_token=...) via CSRF-protected POST
        return render_template("auth_bridge.html")

    try:
        auth_session, auth_user, profile = auth_service.exchange_code_for_session(code)
        if not auth_session or not auth_user:
            flash("Authentication link is invalid or expired.", "danger")
            return redirect(url_for("login"))

        if flow_type == "recovery":
            session["recovery_access_token"] = auth_session.access_token
            session["recovery_refresh_token"] = auth_session.refresh_token
            return redirect(url_for("reset_password"))

        auth_service.store_auth_session(auth_session, auth_user, profile)
        flash("You're signed in to BeTrendy!", "success")
        return redirect(url_for("index"))
    except Exception:
        flash("Authentication link is invalid or expired. Please try again.", "danger")
        return redirect(url_for("login"))


@app.route("/logout")
def logout():
    """Log out current user and clear signed session cookie."""
    auth_service.sign_out_user(auth_service.get_access_token())
    flash("You have been logged out successfully.", "info")
    return redirect(url_for("index"))


# --- ACCOUNT MANAGEMENT (AUTHENTICATED) ---
@app.route("/account", methods=["GET"])
@auth_service.login_required
def account():
    user = auth_service.get_current_user()
    profile = None
    try:
        profile = db_service.get_profile(user.id, auth_service.get_access_token())
    except Exception:
        profile = None
    return render_template("account.html", profile=profile)


@app.route("/account/profile", methods=["POST"])
@auth_service.login_required
def account_update_profile():
    user = auth_service.get_current_user()
    display_name = request.form.get("display_name", "").strip()
    weekly_alerts = request.form.get("weekly_alerts_enabled") == "on"

    if display_name and (len(display_name) < 2 or len(display_name) > 50):
        flash("Display name must be between 2 and 50 characters.", "warning")
        return redirect(url_for("account"))

    try:
        db_service.update_profile(
            user.id,
            auth_service.get_access_token(),
            display_name=display_name or None,
            weekly_alerts_enabled=weekly_alerts,
        )
        if display_name:
            session["sb_display_name"] = display_name
        flash("Account settings updated.", "success")
    except Exception:
        flash("Could not update your profile right now.", "danger")
    return redirect(url_for("account"))


@app.route("/account/password", methods=["POST"])
@auth_service.login_required
def account_change_password():
    user = auth_service.get_current_user()
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not current_password:
        flash("Please enter your current password.", "warning")
        return redirect(url_for("account"))

    pw_ok, _, pw_missing = security_service.validate_password_strength(new_password)
    if not pw_ok:
        flash("New password needs: " + ", ".join(pw_missing) + ".", "warning")
        return redirect(url_for("account"))

    if new_password != confirm_password:
        flash("New passwords do not match.", "danger")
        return redirect(url_for("account"))

    try:
        # Re-verify current password through Supabase Auth
        auth_session, _, _ = auth_service.sign_in_user(user.email, current_password)
        if not auth_session:
            flash("Current password is incorrect.", "danger")
            return redirect(url_for("account"))
        auth_service.update_user_password(auth_session.access_token, auth_session.refresh_token, new_password)
        flash("Password changed successfully.", "success")
    except Exception:
        flash("Could not change password. Verify your current password and try again.", "danger")
    return redirect(url_for("account"))


@app.route("/account/delete", methods=["POST"])
@auth_service.login_required
def account_delete():
    user = auth_service.get_current_user()
    confirm_text = request.form.get("confirm_delete", "").strip()
    if confirm_text != "DELETE":
        flash("Type DELETE in capital letters to permanently delete your account.", "warning")
        return redirect(url_for("account"))

    try:
        auth_service.delete_user_account(user.id)
        auth_service.clear_auth_session()
        flash("Your account and saved data have been permanently deleted.", "info")
        return redirect(url_for("index"))
    except Exception:
        flash("Could not delete your account right now. Please try again later.", "danger")
        return redirect(url_for("account"))


# --- JSON API ROUTES (DB-ONLY) ---
@app.route("/api/health", methods=["GET"])
def api_health():
    """Non-secret health check endpoint."""
    return jsonify({
        "status": "ok",
        "supabase_configured": Config.supabase_configured(),
        "service_role_configured": Config.service_role_configured(),
        "trends_provider": Config.TRENDS_PROVIDER,
        "provider_configured": Config.provider_configured(),
    })


@app.route("/api/trends", methods=["GET"])
def api_trends():
    """Return real fashion search trends exclusively from Supabase Postgres."""
    category, geo, timeframe = _sanitize_filters()
    try:
        analysis = _load_trends_from_db(category, geo, timeframe)
    except SupabaseNotConfiguredError:
        return jsonify({
            "error": "Database is not configured yet. Set Supabase environment variables.",
            "items": [],
            "data_available": False,
            "is_stale": False,
            "last_updated": None,
        }), 503
    except Exception:
        return jsonify({
            "error": "Could not load trend data from the database right now.",
            "items": [],
            "data_available": False,
            "is_stale": False,
            "last_updated": None,
        }), 500

    user = auth_service.get_current_user()
    user_fav_ids = set()
    if user.is_authenticated and Config.supabase_configured():
        try:
            fav_rows = db_service.list_favourites(user.id, auth_service.get_access_token())
            user_fav_ids = {r.get("keyword_id") for r in fav_rows}
        except Exception:
            user_fav_ids = set()

    for item in analysis["items"]:
        item["is_favourite"] = item.get("id") in user_fav_ids

    return jsonify(analysis)


@app.route("/api/forecast", methods=["GET"])
def api_forecast():
    """
    Return stored backtested forecasts exclusively from Supabase.
    Unreliable forecasts have `forecast_values = []` and an explicit `unreliable_reason`.
    """
    _, geo, timeframe = _sanitize_filters()
    items_raw = request.args.get("items", "")
    requested_terms = [i.strip().lower() for i in items_raw.split(",") if i.strip()][:5]

    try:
        keyword_rows = db_service.list_keywords(geo=geo, include_anchors=False)
        if requested_terms:
            selected_kws = [
                kw for kw in keyword_rows
                if kw.get("term", "").lower() in requested_terms or kw.get("slug", "").lower() in requested_terms
            ]
        else:
            selected_kws = keyword_rows[:3]

        selected_ids = [kw["id"] for kw in selected_kws if kw.get("id")]
        point_rows = db_service.get_trend_points(selected_ids, geo=geo, timeframe=timeframe) if selected_ids else []
        forecast_rows = db_service.get_forecasts(selected_ids, geo=geo, timeframe=timeframe) if selected_ids else []
        latest_run = db_service.get_latest_fetch_run(geo=geo, timeframe=timeframe) if Config.service_role_configured() else None
    except SupabaseNotConfiguredError:
        return jsonify({"error": "Database is not configured yet.", "forecasts": {}}), 503
    except Exception:
        return jsonify({"error": "Could not load forecasts from the database.", "forecasts": {}}), 500

    points_by_kw: Dict[str, List[Dict[str, Any]]] = {}
    for row in point_rows:
        points_by_kw.setdefault(row["keyword_id"], []).append(row)

    forecasts_by_kw = {row["keyword_id"]: row for row in forecast_rows}

    all_hist_dates = sorted({r["point_date"] for r in point_rows})
    all_future_dates = set()
    forecasts_out: Dict[str, Dict[str, Any]] = {}
    historical_series: Dict[str, List[Optional[float]]] = {}
    last_updated_candidates = []

    for kw in selected_kws:
        term = kw["term"]
        pts_map = {r["point_date"]: float(r["score"]) for r in points_by_kw.get(kw["id"], []) if r.get("score") is not None}
        historical_series[term] = [pts_map.get(d) for d in all_hist_dates]
        for r in points_by_kw.get(kw["id"], []):
            if r.get("fetched_at"):
                last_updated_candidates.append(r["fetched_at"])

        fc = forecasts_by_kw.get(kw["id"])
        if not fc:
            forecasts_out[term] = {
                "display_name": kw.get("display_name") or term.title(),
                "is_reliable": False,
                "forecast_values": [],
                "forecast_dates": [],
                "label": None,
                "slope": None,
                "mae": None,
                "mape": None,
                "backtest_weeks": 0,
                "unreliable_reason": "Not enough real search data yet to compute a forecast.",
                "disclaimer": DISCLAIMER_NOTE,
            }
            continue

        is_reliable = bool(fc.get("is_reliable", False))
        fc_dates = fc.get("forecast_dates") or []
        fc_values = fc.get("forecast_values") or []
        if is_reliable:
            all_future_dates.update(fc_dates)
        else:
            # Never emit hidden/unreliable prediction points to the chart
            fc_dates = []
            fc_values = []

        forecasts_out[term] = {
            "display_name": kw.get("display_name") or term.title(),
            "is_reliable": is_reliable,
            "forecast_dates": fc_dates,
            "forecast_values": fc_values,
            "label": fc.get("label") if is_reliable else None,
            "slope": float(fc["slope"]) if fc.get("slope") is not None else None,
            "mae": float(fc["mae"]) if fc.get("mae") is not None else None,
            "mape": float(fc["mape"]) if fc.get("mape") is not None else None,
            "backtest_weeks": fc.get("backtest_weeks") or 0,
            "unreliable_reason": fc.get("unreliable_reason"),
            "trained_at": fc.get("trained_at"),
            "disclaimer": DISCLAIMER_NOTE,
        }

    future_dates_sorted = sorted(all_future_dates)
    last_updated = max(last_updated_candidates) if last_updated_candidates else None
    is_stale = bool(latest_run and latest_run.get("status") in ("failed", "partial"))

    return jsonify({
        "historical_dates": all_hist_dates,
        "future_dates": future_dates_sorted,
        "all_dates": all_hist_dates + future_dates_sorted,
        "historical_series": historical_series,
        "forecasts": forecasts_out,
        "last_updated": last_updated,
        "is_stale": is_stale,
        "disclaimer": DISCLAIMER_NOTE,
    })


@app.route("/api/favourites", methods=["GET"])
def api_favourites():
    """List saved items for authenticated user from Supabase."""
    user = auth_service.get_current_user()
    if not user.is_authenticated:
        return jsonify({"error": "Authentication required", "favourites": []}), 401

    try:
        favs = db_service.list_favourites(user.id, auth_service.get_access_token())
        return jsonify({"favourites": favs, "count": len(favs)})
    except SupabaseNotConfiguredError:
        return jsonify({"error": "Database is not configured."}), 503
    except Exception:
        return jsonify({"error": "Failed to fetch favourites."}), 500


@app.route("/api/favourites/toggle", methods=["POST"])
def api_toggle_favourite():
    """Toggle saving/removing a keyword from the user's Supabase watchlist."""
    user = auth_service.get_current_user()
    if not user.is_authenticated:
        return jsonify({
            "error": "Please log in to save items to your favourites.",
            "requires_login": True,
            "login_url": url_for("login"),
        }), 401

    data = request.get_json(silent=True) or {}
    keyword_id = (data.get("keyword_id") or "").strip()
    item_name = (data.get("item_name") or "").strip()
    geo = (data.get("geo") or "IN").strip().upper()

    try:
        if not keyword_id:
            if not item_name:
                return jsonify({"error": "keyword_id or item_name is required."}), 400
            kw = db_service.get_keyword_by_term(item_name, geo)
            if not kw:
                return jsonify({"error": f"Keyword '{item_name}' is not in the catalog yet."}), 404
            keyword_id = kw["id"]

        result = db_service.toggle_favourite(user.id, auth_service.get_access_token(), keyword_id)
        return jsonify({
            "saved": result["saved"],
            "keyword_id": keyword_id,
            "item_name": item_name,
            "message": "Saved to favourites!" if result["saved"] else "Removed from favourites.",
        })
    except SupabaseNotConfiguredError:
        return jsonify({"error": "Database is not configured."}), 503
    except Exception:
        return jsonify({"error": "Could not update favourites right now."}), 500


@app.route("/api/custom-item", methods=["POST"])
def api_add_custom_item():
    """Submit a custom clothing keyword request to Supabase `custom_items`."""
    user = auth_service.get_current_user()
    if not user.is_authenticated:
        return jsonify({
            "error": "Please log in to request custom keywords.",
            "requires_login": True,
            "login_url": url_for("login"),
        }), 401

    data = request.get_json(silent=True) or {}
    keyword = (data.get("keyword") or "").strip().lower()
    geo = (data.get("geo") or "IN").strip().upper()

    if len(keyword) < 2 or len(keyword) > 60:
        return jsonify({"error": "Keyword must be between 2 and 60 characters."}), 400
    if geo not in VALID_GEOS:
        return jsonify({"error": "Unsupported region."}), 400

    try:
        result = db_service.add_custom_item(user.id, auth_service.get_access_token(), keyword, geo)
        if result["created"]:
            return jsonify({
                "success": True,
                "keyword": keyword,
                "status": "pending",
                "message": f"Submitted '{keyword}' for tracking. It will appear after admin approval and the next refresh.",
            }), 201
        return jsonify({
            "success": True,
            "keyword": keyword,
            "status": result["item"].get("status", "pending"),
            "message": f"You already submitted '{keyword}'.",
        })
    except SupabaseNotConfiguredError:
        return jsonify({"error": "Database is not configured."}), 503
    except Exception:
        return jsonify({"error": "Could not save custom item request."}), 500


@app.route("/api/export-csv")
def export_csv():
    """Export current real trends from Supabase as downloadable CSV."""
    category, geo, timeframe = _sanitize_filters()
    try:
        analysis = _load_trends_from_db(category, geo, timeframe)
    except Exception:
        return jsonify({"error": "Could not export trend data right now."}), 500

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Item Name", "Category", "Current Search Interest (0-100)",
        "Baseline Score", "Recent Score", "Growth Rate (%)",
        "Status", "Data Status", "Last Updated (UTC)",
    ])

    for item in analysis["items"]:
        writer.writerow([
            item["display_name"],
            item["category"].title(),
            "" if item["current_score"] is None else item["current_score"],
            "" if item["baseline_score"] is None else item["baseline_score"],
            "" if item["recent_score"] is None else item["recent_score"],
            "" if item["growth_rate"] is None else f"{item['growth_rate']}%",
            item["status"],
            item["data_status"],
            item["last_fetched_at"] or "",
        ])

    filename = f"betrendy_trends_{category}_{geo}_{timeframe.replace(' ', '_')}.csv"
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename={filename}"},
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f">> Starting BeTrendy server on port {port} (env={Config.FLASK_ENV}, debug={Config.DEBUG})")
    app.run(debug=Config.DEBUG, host="0.0.0.0", port=port)
