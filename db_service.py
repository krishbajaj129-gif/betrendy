"""
Supabase Postgres repository layer for BeTrendy.
Encapsulates queries for profiles, categories, subcategories, keywords,
trend_points, forecasts, favourites, custom_items, login_attempts, and fetch_runs.
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from supabase_client import get_anon_client, get_user_client, get_service_client


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ----------------------------------------------------------------------------
# PROFILES
# ----------------------------------------------------------------------------
def get_profile(user_id: str, access_token: Optional[str] = None) -> Optional[Dict[str, Any]]:
    client = get_user_client(access_token) if access_token else get_service_client()
    res = (
        client.table("profiles")
        .select("id, email, display_name, role, weekly_alerts_enabled, email_verified, created_at, updated_at")
        .eq("id", user_id)
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def update_profile(
    user_id: str,
    access_token: str,
    display_name: Optional[str] = None,
    weekly_alerts_enabled: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    payload: Dict[str, Any] = {}
    if display_name is not None:
        payload["display_name"] = display_name.strip()[:80]
    if weekly_alerts_enabled is not None:
        payload["weekly_alerts_enabled"] = bool(weekly_alerts_enabled)
    if not payload:
        return get_profile(user_id, access_token)

    client = get_user_client(access_token)
    res = client.table("profiles").update(payload).eq("id", user_id).execute()
    rows = res.data or []
    return rows[0] if rows else None


# ----------------------------------------------------------------------------
# CATEGORIES / SUBCATEGORIES / KEYWORDS (public read)
# ----------------------------------------------------------------------------
def list_categories(gender: Optional[str] = None) -> List[Dict[str, Any]]:
    client = get_anon_client()
    query = client.table("categories").select("*").eq("is_active", True).order("sort_order")
    if gender in ("men", "women", "unisex"):
        query = query.eq("gender", gender)
    return query.execute().data or []


def list_subcategories(category_id: Optional[str] = None) -> List[Dict[str, Any]]:
    client = get_anon_client()
    query = client.table("subcategories").select("*").eq("is_active", True).order("sort_order")
    if category_id:
        query = query.eq("category_id", category_id)
    return query.execute().data or []


def list_keywords(
    gender: Optional[str] = None,
    geo: str = "IN",
    include_anchors: bool = False,
) -> List[Dict[str, Any]]:
    client = get_anon_client()
    query = (
        client.table("keywords")
        .select("*")
        .eq("is_active", True)
        .eq("geo", geo.upper())
        .order("display_name")
    )
    if not include_anchors:
        query = query.eq("is_anchor", False)
    if gender in ("men", "women"):
        query = query.in_("gender", [gender, "unisex"])
    return query.execute().data or []


def get_keyword_by_term(term: str, geo: str = "IN") -> Optional[Dict[str, Any]]:
    client = get_anon_client()
    res = (
        client.table("keywords")
        .select("*")
        .eq("term", term.strip().lower())
        .eq("geo", geo.upper())
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def get_keyword_by_slug(slug: str) -> Optional[Dict[str, Any]]:
    client = get_anon_client()
    res = (
        client.table("keywords")
        .select("*")
        .eq("slug", slug.strip().lower())
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def get_category_by_slug(gender: str, slug: str) -> Optional[Dict[str, Any]]:
    client = get_anon_client()
    res = (
        client.table("categories")
        .select("*")
        .eq("gender", gender.strip().lower())
        .eq("slug", slug.strip().lower())
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def get_subcategory_by_slug(slug: str) -> Optional[Dict[str, Any]]:
    client = get_anon_client()
    res = (
        client.table("subcategories")
        .select("*, categories(id, gender, name, slug)")
        .eq("slug", slug.strip().lower())
        .eq("is_active", True)
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def list_keywords_for_subcategory(subcategory_id: str, geo: str = "IN") -> List[Dict[str, Any]]:
    client = get_anon_client()
    res = (
        client.table("keywords")
        .select("*")
        .eq("subcategory_id", subcategory_id)
        .eq("geo", geo.upper())
        .eq("is_active", True)
        .eq("is_anchor", False)
        .order("display_name")
        .execute()
    )
    return res.data or []


def list_keywords_for_category(category_id: str, geo: str = "IN") -> List[Dict[str, Any]]:
    subs = list_subcategories(category_id=category_id)
    sub_ids = [s["id"] for s in subs if s.get("id")]
    if not sub_ids:
        return []
    client = get_anon_client()
    res = (
        client.table("keywords")
        .select("*")
        .in_("subcategory_id", sub_ids)
        .eq("geo", geo.upper())
        .eq("is_active", True)
        .eq("is_anchor", False)
        .order("display_name")
        .execute()
    )
    return res.data or []


def list_similar_keywords(keyword_row: Dict[str, Any], limit: int = 6) -> List[Dict[str, Any]]:
    """Return sibling keywords from the same subcategory, falling back to same gender."""
    kw_id = keyword_row.get("id")
    sub_id = keyword_row.get("subcategory_id")
    geo = (keyword_row.get("geo") or "IN").upper()
    gender = keyword_row.get("gender") or "unisex"

    similar: List[Dict[str, Any]] = []
    seen = {kw_id}
    if sub_id:
        for row in list_keywords_for_subcategory(sub_id, geo=geo):
            if row.get("id") not in seen:
                seen.add(row.get("id"))
                similar.append(row)
            if len(similar) >= limit:
                return similar

    for row in list_keywords(gender=gender if gender in ("men", "women") else None, geo=geo, include_anchors=False):
        if row.get("id") not in seen:
            seen.add(row.get("id"))
            similar.append(row)
        if len(similar) >= limit:
            break
    return similar


def search_keywords(query_text: str, geo: str = "IN", limit: int = 20) -> List[Dict[str, Any]]:
    q = (query_text or "").strip().lower()
    if len(q) < 2:
        return []
    client = get_anon_client()
    # Parameterized PostgREST ilike filter (never raw SQL concatenation)
    res = (
        client.table("keywords")
        .select("id, term, display_name, slug, gender, subcategory_id, data_status, last_fetched_at")
        .eq("geo", geo.upper())
        .eq("is_active", True)
        .eq("is_anchor", False)
        .or_(f"term.ilike.%{q}%,display_name.ilike.%{q}%")
        .order("display_name")
        .limit(limit)
        .execute()
    )
    return res.data or []


def get_taxonomy_tree(geo: str = "IN") -> Dict[str, List[Dict[str, Any]]]:
    """
    Build nested DB-driven taxonomy tree:
      { "men": [ { ...category, "subcategories": [ { ...sub, "keyword_count": N } ] } ],
        "women": [ ... ] }
    """
    categories = list_categories()
    subcategories = list_subcategories()
    keywords = list_keywords(geo=geo, include_anchors=False)

    kw_counts: Dict[str, int] = {}
    for kw in keywords:
        sid = kw.get("subcategory_id")
        if sid:
            kw_counts[sid] = kw_counts.get(sid, 0) + 1

    subs_by_cat: Dict[str, List[Dict[str, Any]]] = {}
    for sub in subcategories:
        sub_copy = dict(sub)
        sub_copy["keyword_count"] = kw_counts.get(sub["id"], 0)
        subs_by_cat.setdefault(sub["category_id"], []).append(sub_copy)

    tree: Dict[str, List[Dict[str, Any]]] = {"men": [], "women": []}
    for cat in categories:
        g = cat.get("gender")
        if g not in tree:
            continue
        cat_copy = dict(cat)
        cat_copy["subcategories"] = subs_by_cat.get(cat["id"], [])
        cat_copy["keyword_count"] = sum(s["keyword_count"] for s in cat_copy["subcategories"])
        tree[g].append(cat_copy)
    return tree


# ----------------------------------------------------------------------------
# TREND POINTS & FORECASTS (public read, service-role write)
# ----------------------------------------------------------------------------
def get_trend_points(
    keyword_ids: List[str],
    geo: str = "IN",
    timeframe: str = "today 12-m",
) -> List[Dict[str, Any]]:
    if not keyword_ids:
        return []
    client = get_anon_client()
    res = (
        client.table("trend_points")
        .select("keyword_id, point_date, score, is_resampled, fetched_at")
        .in_("keyword_id", keyword_ids)
        .eq("geo", geo.upper())
        .eq("timeframe", timeframe)
        .order("point_date")
        .execute()
    )
    return res.data or []


def get_forecasts(
    keyword_ids: List[str],
    geo: str = "IN",
    timeframe: str = "today 12-m",
) -> List[Dict[str, Any]]:
    if not keyword_ids:
        return []
    client = get_anon_client()
    res = (
        client.table("forecasts")
        .select("*")
        .in_("keyword_id", keyword_ids)
        .eq("geo", geo.upper())
        .eq("timeframe", timeframe)
        .execute()
    )
    return res.data or []


# ----------------------------------------------------------------------------
# FAVOURITES (owner-scoped via user JWT -> RLS enforced)
# ----------------------------------------------------------------------------
def list_favourites(user_id: str, access_token: str) -> List[Dict[str, Any]]:
    client = get_user_client(access_token)
    res = (
        client.table("favourites")
        .select("id, keyword_id, created_at, keywords(id, term, display_name, slug, gender, geo, data_status, last_fetched_at)")
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .execute()
    )
    return res.data or []


def toggle_favourite(user_id: str, access_token: str, keyword_id: str) -> Dict[str, Any]:
    client = get_user_client(access_token)
    existing = (
        client.table("favourites")
        .select("id")
        .eq("user_id", user_id)
        .eq("keyword_id", keyword_id)
        .limit(1)
        .execute()
    )
    rows = existing.data or []
    if rows:
        client.table("favourites").delete().eq("id", rows[0]["id"]).eq("user_id", user_id).execute()
        return {"saved": False}

    client.table("favourites").insert({"user_id": user_id, "keyword_id": keyword_id}).execute()
    return {"saved": True}


# ----------------------------------------------------------------------------
# CUSTOM ITEMS (owner-scoped via user JWT -> RLS enforced)
# ----------------------------------------------------------------------------
def list_custom_items(user_id: str, access_token: str) -> List[Dict[str, Any]]:
    client = get_user_client(access_token)
    res = (
        client.table("custom_items")
        .select("id, term, geo, status, created_at, updated_at")
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .execute()
    )
    return res.data or []


def add_custom_item(user_id: str, access_token: str, term: str, geo: str = "IN") -> Dict[str, Any]:
    normalized = term.strip().lower()
    client = get_user_client(access_token)
    existing = (
        client.table("custom_items")
        .select("id, term, geo, status")
        .eq("user_id", user_id)
        .eq("term", normalized)
        .eq("geo", geo.upper())
        .limit(1)
        .execute()
    )
    if existing.data:
        return {"created": False, "item": existing.data[0]}

    res = (
        client.table("custom_items")
        .insert({
            "user_id": user_id,
            "term": normalized,
            "geo": geo.upper(),
            "status": "pending",
        })
        .execute()
    )
    return {"created": True, "item": (res.data or [{}])[0]}


# ----------------------------------------------------------------------------
# LOGIN ATTEMPTS (SERVER-ONLY service role)
# ----------------------------------------------------------------------------
def get_login_attempt(email_normalized: str, ip_address: str) -> Optional[Dict[str, Any]]:
    client = get_service_client()
    res = (
        client.table("login_attempts")
        .select("*")
        .eq("email_normalized", email_normalized.strip().lower())
        .eq("ip_address", ip_address.strip())
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def upsert_login_attempt(payload: Dict[str, Any]) -> None:
    client = get_service_client()
    client.table("login_attempts").upsert(
        payload,
        on_conflict="email_normalized,ip_address",
    ).execute()


def clear_login_attempt(email_normalized: str, ip_address: str) -> None:
    client = get_service_client()
    (
        client.table("login_attempts")
        .delete()
        .eq("email_normalized", email_normalized.strip().lower())
        .eq("ip_address", ip_address.strip())
        .execute()
    )


# ----------------------------------------------------------------------------
# FETCH RUNS (SERVER-ONLY writes)
# ----------------------------------------------------------------------------
def record_fetch_run_start(provider: str, geo: str, timeframe: str, keywords_total: int) -> Optional[str]:
    client = get_service_client()
    res = (
        client.table("fetch_runs")
        .insert({
            "provider": provider,
            "geo": geo.upper(),
            "timeframe": timeframe,
            "status": "running",
            "keywords_total": keywords_total,
            "started_at": _utcnow_iso(),
        })
        .execute()
    )
    rows = res.data or []
    return rows[0]["id"] if rows else None


def record_fetch_run_finish(run_id: str, status: str, **fields: Any) -> None:
    client = get_service_client()
    payload = {"status": status, "finished_at": _utcnow_iso(), **fields}
    client.table("fetch_runs").update(payload).eq("id", run_id).execute()


def get_latest_fetch_run(geo: str = "IN", timeframe: str = "today 12-m") -> Optional[Dict[str, Any]]:
    """Server-only lookup of latest background fetch run to report freshness/staleness."""
    client = get_service_client()
    res = (
        client.table("fetch_runs")
        .select("id, provider, geo, timeframe, status, keywords_total, keywords_succeeded, keywords_failed, started_at, finished_at")
        .eq("geo", geo.upper())
        .eq("timeframe", timeframe)
        .order("started_at", desc=True)
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def list_active_keywords_for_job(geo: str = "IN", include_anchors: bool = True) -> List[Dict[str, Any]]:
    """Server-only keyword list for background ingestion job."""
    client = get_service_client()
    query = (
        client.table("keywords")
        .select("id, term, display_name, slug, gender, geo, is_anchor, data_status, last_fetched_at")
        .eq("is_active", True)
        .eq("geo", geo.upper())
    )
    if not include_anchors:
        query = query.eq("is_anchor", False)
    return query.execute().data or []


def upsert_trend_points(rows: List[Dict[str, Any]], chunk_size: int = 500) -> int:
    """Batch-upsert normalized weekly trend points via service role."""
    if not rows:
        return 0
    client = get_service_client()
    written = 0
    for i in range(0, len(rows), chunk_size):
        chunk = rows[i : i + chunk_size]
        client.table("trend_points").upsert(
            chunk,
            on_conflict="keyword_id,geo,timeframe,point_date",
        ).execute()
        written += len(chunk)
    return written


def upsert_forecast(payload: Dict[str, Any]) -> None:
    """Upsert backtested forecast record via service role."""
    client = get_service_client()
    client.table("forecasts").upsert(
        payload,
        on_conflict="keyword_id,geo,timeframe,model_version",
    ).execute()


def update_keyword_fetch_status(
    keyword_id: str,
    data_status: str,
    last_fetched_at: Optional[str] = None,
    last_error: Optional[str] = None,
) -> None:
    """Update fetch freshness metadata for a keyword without touching existing trend_points."""
    client = get_service_client()
    payload: Dict[str, Any] = {"data_status": data_status, "last_error": last_error}
    if last_fetched_at is not None:
        payload["last_fetched_at"] = last_fetched_at
    client.table("keywords").update(payload).eq("id", keyword_id).execute()


# ----------------------------------------------------------------------------
# ADMIN OPERATIONS (SERVER-ONLY service role; routes MUST enforce is_admin)
# ----------------------------------------------------------------------------
def admin_list_categories() -> List[Dict[str, Any]]:
    client = get_service_client()
    return client.table("categories").select("*").order("gender").order("sort_order").execute().data or []


def admin_create_category(gender: str, name: str, slug: str, description: str = "") -> None:
    client = get_service_client()
    client.table("categories").insert({
        "gender": gender,
        "name": name.strip(),
        "slug": slug.strip().lower(),
        "description": description.strip(),
        "is_active": True,
    }).execute()


def admin_toggle_category(category_id: str, is_active: bool) -> None:
    client = get_service_client()
    client.table("categories").update({"is_active": bool(is_active)}).eq("id", category_id).execute()


def admin_list_keywords(geo: str = "IN") -> List[Dict[str, Any]]:
    client = get_service_client()
    return (
        client.table("keywords")
        .select("*")
        .eq("geo", geo.upper())
        .order("is_active", desc=True)
        .order("display_name")
        .execute()
        .data
        or []
    )


def admin_create_keyword(term: str, display_name: str, slug: str, gender: str, geo: str = "IN", subcategory_id: Optional[str] = None, is_active: bool = True) -> None:
    client = get_service_client()
    client.table("keywords").insert({
        "term": term.strip().lower(),
        "display_name": display_name.strip(),
        "slug": slug.strip().lower(),
        "gender": gender,
        "geo": geo.upper(),
        "subcategory_id": subcategory_id or None,
        "is_active": bool(is_active),
        "is_anchor": False,
        "data_status": "pending",
    }).execute()


def admin_toggle_keyword(keyword_id: str, is_active: bool) -> None:
    client = get_service_client()
    client.table("keywords").update({"is_active": bool(is_active)}).eq("id", keyword_id).execute()


def admin_list_custom_items() -> List[Dict[str, Any]]:
    client = get_service_client()
    return client.table("custom_items").select("*").order("created_at", desc=True).limit(100).execute().data or []


def admin_update_custom_item_status(item_id: str, status: str) -> None:
    client = get_service_client()
    client.table("custom_items").update({"status": status}).eq("id", item_id).execute()


def admin_list_fetch_runs(limit: int = 20) -> List[Dict[str, Any]]:
    client = get_service_client()
    return client.table("fetch_runs").select("*").order("started_at", desc=True).limit(limit).execute().data or []


def list_alert_subscribers() -> List[Dict[str, Any]]:
    """Return verified users opted into optional weekly email alerts."""
    client = get_service_client()
    res = (
        client.table("profiles")
        .select("id, email, display_name")
        .eq("weekly_alerts_enabled", True)
        .eq("email_verified", True)
        .execute()
    )
    return res.data or []


def list_favourites_for_user_admin(user_id: str) -> List[Dict[str, Any]]:
    client = get_service_client()
    res = (
        client.table("favourites")
        .select("keyword_id, keywords(id, term, display_name, slug, geo, data_status, last_fetched_at)")
        .eq("user_id", user_id)
        .execute()
    )
    return res.data or []
