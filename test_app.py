"""
Automated Test Suite for BeTrendy (Phase 1 + Phase 2).

Covers:
- Phase 1: SQL migrations (10 tables), RLS on every table, config/secret safety,
  CSRF blocking, security headers, mocked Supabase Auth, favourites & custom items
- Phase 2: Provider interface & SerpApi parsing/error handling, daily->weekly resampling,
  anchor rescaling (including zero-anchor safety), forecast backtesting MAE/MAPE &
  hiding unreliable forecasts, background fetch job (success & stale-preserving failure),
  DB-only APIs with zero sample data toggle/fallback, "Last updated" metadata
"""
import importlib
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import app as app_module
from config import Config
from forecast import backtest_series, forecast_item, DISCLAIMER_NOTE
from jobs.fetch_trends_job import run_fetch_job
from providers import get_provider, ProviderError, SerpApiProvider, TrendSeriesResult
from trend_logic import (
    analyze_from_db,
    build_batches,
    resample_to_weekly,
    rescale_batches,
)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
REQUIRED_TABLES = [
    "profiles", "categories", "subcategories", "keywords", "trend_points",
    "forecasts", "favourites", "custom_items", "login_attempts", "fetch_runs",
]


class BeTrendyTestSuite(unittest.TestCase):
    def setUp(self):
        self.app = app_module.app
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        # Keep unit tests hermetic & fast even when local .env holds real Supabase keys
        self._tax_patch = patch("app._get_cached_taxonomy", return_value={"men": [], "women": []})
        self._tax_patch.start()
        self.addCleanup(self._tax_patch.stop)

    def _set_csrf(self, token="test-csrf-token"):
        with self.client.session_transaction() as sess:
            sess["_csrf_token"] = token
        return token

    def _login_session(self, user_id="11111111-1111-1111-1111-111111111111", email="user@example.com", role="user"):
        with self.client.session_transaction() as sess:
            sess["sb_access_token"] = "mock-access-jwt"
            sess["sb_refresh_token"] = "mock-refresh-jwt"
            sess["sb_user_id"] = user_id
            sess["sb_email"] = email
            sess["sb_display_name"] = "Test User"
            sess["sb_role"] = role
            sess["_csrf_token"] = "test-csrf-token"

    # --- PHASE 1: MIGRATIONS, RLS & CONFIG ---
    def test_migrations_create_all_required_tables(self):
        with open(os.path.join(BASE_DIR, "migrations", "001_initial_schema.sql"), "r", encoding="utf-8") as f:
            sql = f.read()
        for table in REQUIRED_TABLES:
            self.assertRegex(sql, rf"CREATE TABLE IF NOT EXISTS public\.{table}\b")

    def test_rls_enabled_on_every_table(self):
        with open(os.path.join(BASE_DIR, "migrations", "002_rls_policies.sql"), "r", encoding="utf-8") as f:
            sql = f.read()
        for table in REQUIRED_TABLES:
            self.assertRegex(sql, rf"ALTER TABLE public\.{table}\s+ENABLE ROW LEVEL SECURITY;")
        self.assertIn("REVOKE ALL ON public.login_attempts FROM anon, authenticated;", sql)

    def test_service_role_and_serpapi_keys_never_leak(self):
        with patch.object(Config, "SUPABASE_SERVICE_ROLE_KEY", "SECRET_SR_KEY_999"), \
             patch.object(Config, "SERPAPI_API_KEY", "SECRET_SERP_KEY_888"):
            pub = json.dumps(Config.public_config())
            self.assertNotIn("SECRET_SR_KEY_999", pub)
            self.assertNotIn("SECRET_SERP_KEY_888", pub)
            for route in ("/", "/login", "/register", "/about", "/favourites", "/api/health"):
                resp = self.client.get(route)
                self.assertEqual(resp.status_code, 200)
                self.assertNotIn(b"SECRET_SR_KEY_999", resp.data)
                self.assertNotIn(b"SECRET_SERP_KEY_888", resp.data)

    def test_csrf_and_security_headers(self):
        self._set_csrf("real-token")
        resp = self.client.post(
            "/api/favourites/toggle",
            data=json.dumps({"keyword_id": "abc"}),
            headers={"Content-Type": "application/json", "X-CSRFToken": "bad-token"},
        )
        self.assertEqual(resp.status_code, 403)
        h = self.client.get("/api/health")
        self.assertEqual(h.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(h.headers.get("X-Frame-Options"), "DENY")

    def test_production_requires_secret_key(self):
        with patch.dict(os.environ, {"FLASK_ENV": "production", "SECRET_KEY": ""}, clear=False):
            import config as config_module
            with self.assertRaises(RuntimeError):
                importlib.reload(config_module)
        with patch.dict(os.environ, {"FLASK_ENV": "development"}, clear=False):
            import config as config_module
            importlib.reload(config_module)

    # --- PHASE 1: AUTH & WATCHLIST ---
    def test_login_and_logout_mocked(self):
        token = self._set_csrf()
        fake_session = SimpleNamespace(access_token="jwt-1", refresh_token="ref-1")
        fake_user = SimpleNamespace(id="uuid-1", email="shopper@example.com", user_metadata={"display_name": "Maya"})
        with patch("auth_service.sign_in_user", return_value=(fake_session, fake_user, {"display_name": "Maya", "role": "user"})):
            resp = self.client.post(
                "/login",
                data={"csrf_token": token, "email": "shopper@example.com", "password": "MyPassword123!"},
            )
        self.assertEqual(resp.status_code, 302)
        with patch("auth_service.get_anon_client"):
            self.client.get("/logout")
        with self.client.session_transaction() as sess:
            self.assertNotIn("sb_user_id", sess)

    def test_favourites_and_custom_items_require_auth(self):
        token = self._set_csrf()
        self.assertEqual(
            self.client.post("/api/favourites/toggle", data=json.dumps({"keyword_id": "k1"}),
                             headers={"X-CSRFToken": token, "Content-Type": "application/json"}).status_code,
            401,
        )
        self.assertEqual(
            self.client.post("/api/custom-item", data=json.dumps({"keyword": "cargo pants"}),
                             headers={"X-CSRFToken": token, "Content-Type": "application/json"}).status_code,
            401,
        )

    # --- PHASE 2: SAMPLE TOGGLE REMOVED & NO FALLBACK ---
    def test_no_sample_data_toggle_or_sample_json(self):
        html = self.client.get("/").data.decode("utf-8")
        self.assertNotIn("sampleDataToggle", html)
        self.assertNotIn("Sample data", html)
        self.assertIn("moversLastUpdated", html)
        self.assertIn("forecastLastUpdated", html)
        self.assertFalse(os.path.exists(os.path.join(BASE_DIR, "data", "sample_trends.json")))

        with open(os.path.join(BASE_DIR, "static", "js", "app.js"), "r", encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("data/trends.json", js)
        self.assertNotIn("data/forecast.json", js)
        self.assertNotIn("localStorage", js)

    # --- PHASE 2: PROVIDER INTERFACE & SERPAPI PARSING ---
    def test_provider_registry(self):
        self.assertIsInstance(get_provider("serpapi"), SerpApiProvider)
        self.assertEqual(get_provider("dataforseo").name, "dataforseo")
        self.assertFalse(get_provider("google_official").requires_anchor_rescaling)
        with self.assertRaises(ProviderError):
            get_provider("unknown_provider")

    def test_serpapi_parses_timeline_and_skips_partial(self):
        fake_payload = {
            "interest_over_time": {
                "timeline_data": [
                    {
                        "timestamp": "1767225600",  # 2026-01-01 UTC
                        "partial_data": False,
                        "values": [
                            {"query": "cargo pants", "extracted_value": 60},
                            {"query": "t shirt", "extracted_value": 80},
                        ],
                    },
                    {
                        "timestamp": "1767312000",
                        "partial_data": False,
                        "values": [
                            {"query": "cargo pants", "value": "<1"},
                            {"query": "t shirt", "extracted_value": 75},
                        ],
                    },
                    {
                        "timestamp": "1767398400",
                        "partial_data": True,
                        "values": [
                            {"query": "cargo pants", "extracted_value": 10},
                            {"query": "t shirt", "extracted_value": 12},
                        ],
                    },
                ]
            }
        }
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = fake_payload
        provider = SerpApiProvider(api_key="test-key", max_retries=0)
        with patch("providers.serpapi_provider.requests.get", return_value=mock_resp):
            result = provider.fetch_batch(["cargo pants", "t shirt"], timeframe="today 3-m", geo="IN")

        self.assertEqual(len(result.dates), 2)  # partial row dropped
        self.assertEqual(result.raw_granularity, "daily")
        self.assertEqual(result.series["cargo pants"], [60.0, 0.5])

    def test_serpapi_429_raises_provider_error(self):
        mock_resp = MagicMock(status_code=429, text="quota exceeded")
        provider = SerpApiProvider(api_key="test-key", max_retries=0)
        with patch("providers.serpapi_provider.requests.get", return_value=mock_resp):
            with self.assertRaises(ProviderError) as ctx:
                provider.fetch_batch(["cargo pants"], timeframe="today 12-m", geo="IN")
        self.assertEqual(ctx.exception.status_code, 429)

    # --- PHASE 2: BATCHING, RESAMPLING & ANCHOR RESCALING ---
    def test_build_batches_reserves_anchor_slot(self):
        batches = build_batches(["a", "b", "c", "d", "e", "t shirt"], anchor_term="t shirt", max_per_query=5)
        self.assertEqual(batches, [["a", "b", "c", "d", "t shirt"], ["e", "t shirt"]])

    def test_resample_daily_to_weekly(self):
        start = datetime(2026, 1, 5)  # Monday
        dates = [(start + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(21)]
        vals = [10.0 if i < 7 else (20.0 if i < 14 else 30.0) for i in range(21)]
        w_dates, w_series, is_resampled = resample_to_weekly(dates, {"cargo pants": vals}, granularity="daily")
        self.assertTrue(is_resampled)
        self.assertEqual(len(w_dates), 3)
        self.assertEqual(w_series["cargo pants"], [10.0, 20.0, 30.0])

    def test_anchor_rescaling_aligns_batches_and_skips_zero_anchor(self):
        dates = ["2026-01-04", "2026-01-11", "2026-01-18", "2026-01-25"]
        b1 = TrendSeriesResult(dates=dates, series={"cargo pants": [40, 40, 40, 40], "t shirt": [80, 80, 80, 80]},
                               raw_granularity="weekly", provider_name="mock")
        # In batch 2, anchor is half as tall (40 vs 80), so item value 20 rescales to 40 (matching cargo pants!)
        b2 = TrendSeriesResult(dates=dates, series={"kurta": [20, 20, 20, 20], "t shirt": [40, 40, 40, 40]},
                               raw_granularity="weekly", provider_name="mock")
        b3_bad = TrendSeriesResult(dates=dates, series={"ghost item": [50, 50, 50, 50], "t shirt": [0, 0, 0, 0]},
                                   raw_granularity="weekly", provider_name="mock")

        out_dates, norm, raw, resampled, warnings = rescale_batches([b1, b2, b3_bad], anchor_term="t shirt")
        self.assertEqual(len(out_dates), 4)
        self.assertFalse(resampled)
        self.assertEqual(norm["cargo pants"], norm["kurta"])  # both 50.0 after global norm to t shirt=100.0
        self.assertNotIn("ghost item", norm)  # skipped honestly instead of inventing multiplier
        self.assertTrue(any("zero/missing" in w for w in warnings))

    # --- PHASE 2: BACKTESTING & RELIABILITY GATE ---
    def test_forecast_backtest_reliable_and_unreliable_hiding(self):
        # Clean upward linear series -> low MAE -> reliable
        smooth = [20 + i * 2 for i in range(30)]
        fc_good = forecast_item(smooth, forecast_steps=8)
        self.assertTrue(fc_good["is_reliable"])
        self.assertEqual(len(fc_good["forecast_values"]), 8)
        self.assertEqual(fc_good["label"], "Expected to rise")
        self.assertLess(fc_good["mae"], 1.0)
        self.assertEqual(fc_good["disclaimer"], DISCLAIMER_NOTE)

        # Too few points -> unreliable -> predictions hidden
        short = [30 + i for i in range(12)]
        fc_short = forecast_item(short, forecast_steps=8)
        self.assertFalse(fc_short["is_reliable"])
        self.assertEqual(fc_short["forecast_values"], [])
        self.assertIsNotNone(fc_short["unreliable_reason"])

        # Wildly erratic series -> high MAE -> hidden
        noisy = [10, 95, 5, 90, 12, 92, 8, 88] * 4
        fc_noisy = forecast_item(noisy, forecast_steps=8)
        self.assertFalse(fc_noisy["is_reliable"])
        self.assertEqual(fc_noisy["forecast_values"], [])
        self.assertGreater(fc_noisy["mae"], 15.0)

    # --- PHASE 2: DB-ONLY API & STALE/INSUFFICIENT REPORTING ---
    def test_api_trends_reads_db_only_and_flags_stale_and_low_data(self):
        now_iso = datetime.now(timezone.utc).isoformat()
        kws = [
            {"id": "k1", "term": "cargo pants", "display_name": "Cargo Pants", "slug": "cargo-pants",
             "gender": "men", "is_anchor": False, "data_status": "ok", "last_fetched_at": now_iso},
            {"id": "k2", "term": "rare item", "display_name": "Rare Item", "slug": "rare-item",
             "gender": "women", "is_anchor": False, "data_status": "insufficient_data", "last_fetched_at": now_iso},
        ]
        # 16 weeks: baseline 40, recent 80 -> +100% Rising
        pts = [
            {"keyword_id": "k1", "point_date": (datetime(2026, 1, 4) + timedelta(weeks=i)).strftime("%Y-%m-%d"),
             "score": 40.0 if i < 12 else 80.0, "fetched_at": now_iso}
            for i in range(16)
        ] + [
            {"keyword_id": "k2", "point_date": "2026-04-05", "score": 12.0, "fetched_at": now_iso}
        ]
        latest_run = {"status": "failed"}

        with patch("db_service.list_keywords", return_value=kws), \
             patch("db_service.get_trend_points", return_value=pts), \
             patch("db_service.get_forecasts", return_value=[]), \
             patch("config.Config.service_role_configured", return_value=True), \
             patch("db_service.get_latest_fetch_run", return_value=latest_run), \
             patch("providers.serpapi_provider.requests.get", side_effect=AssertionError("Must never call SerpApi during web request!")):
            resp = self.client.get("/api/trends?category=both&geo=IN&timeframe=today+12-m")

        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["data_available"])
        self.assertTrue(data["is_stale"])
        self.assertIn("last real data", data["stale_notice"].lower())
        self.assertIsNotNone(data["last_updated"])
        by_name = {i["name"]: i for i in data["items"]}
        self.assertEqual(by_name["cargo pants"]["status"], "Rising")
        self.assertEqual(by_name["rare item"]["status"], "Insufficient Data")
        self.assertIsNone(by_name["rare item"]["growth_rate"])

    def test_api_forecast_hides_unreliable_values(self):
        now_iso = datetime.now(timezone.utc).isoformat()
        kws = [{"id": "k1", "term": "cargo pants", "display_name": "Cargo Pants", "slug": "cargo-pants", "is_anchor": False}]
        pts = [{"keyword_id": "k1", "point_date": "2026-04-05", "score": 55.0, "fetched_at": now_iso}]
        fcs = [{
            "keyword_id": "k1", "is_reliable": False,
            "forecast_dates": ["2026-04-12"], "forecast_values": [99.0],
            "slope": 1.2, "mae": 24.5, "mape": 32.0, "backtest_weeks": 8,
            "unreliable_reason": "Past error too high.", "label": "Expected to rise",
        }]
        with patch("db_service.list_keywords", return_value=kws), \
             patch("db_service.get_trend_points", return_value=pts), \
             patch("db_service.get_forecasts", return_value=fcs), \
             patch("db_service.get_latest_fetch_run", return_value=None):
            resp = self.client.get("/api/forecast?items=cargo+pants")
        fc = resp.get_json()["forecasts"]["cargo pants"]
        self.assertFalse(fc["is_reliable"])
        self.assertEqual(fc["forecast_values"], [])  # hidden!
        self.assertEqual(fc["mae"], 24.5)

    # --- PHASE 2: SCHEDULED FETCH JOB ---
    def test_fetch_job_failure_preserves_old_data_and_marks_stale(self):
        mock_provider = MagicMock()
        mock_provider.name = "serpapi"
        mock_provider.max_keywords_per_query = 5
        mock_provider.requires_anchor_rescaling = True
        mock_provider.fetch_batch.side_effect = ProviderError("quota hit", status_code=429)

        kws = [
            {"id": "k1", "term": "cargo pants", "is_anchor": False, "last_fetched_at": "2026-10-01T00:00:00+00:00"},
            {"id": "k2", "term": "t shirt", "is_anchor": True, "last_fetched_at": "2026-10-01T00:00:00+00:00"},
        ]
        with patch("jobs.fetch_trends_job.get_provider", return_value=mock_provider), \
             patch("db_service.list_active_keywords_for_job", return_value=kws), \
             patch("db_service.record_fetch_run_start", return_value="run-1"), \
             patch("db_service.record_fetch_run_finish") as mock_finish, \
             patch("db_service.update_keyword_fetch_status") as mock_status, \
             patch("db_service.upsert_trend_points") as mock_upsert:
            result = run_fetch_job(geo="IN", timeframe="today 12-m")

        self.assertEqual(result["status"], "failed")
        mock_upsert.assert_not_called()  # never wipes or invents data
        mock_status.assert_called_once()
        self.assertEqual(mock_status.call_args.kwargs["data_status"], "stale")
        self.assertEqual(mock_finish.call_args.kwargs["status"], "failed")

    # --- PHASE 3: TAXONOMY, EXPLORE, DETAIL PAGES & ASSETS ---
    def test_seed_taxonomy_sql_completeness(self):
        with open(os.path.join(BASE_DIR, "migrations", "003_seed_taxonomy.sql"), "r", encoding="utf-8") as f:
            sql = f.read().lower()

        for cat in ("topwear", "bottomwear", "ethnic", "winterwear", "activewear", "footwear", "accessories"):
            self.assertIn(f"('men', ", sql)
            self.assertIn(f"'{cat}'", sql)
        for cat in ("western", "ethnic", "bottomwear", "winterwear", "activewear", "footwear", "accessories"):
            self.assertIn(f"('women', ", sql)
            self.assertIn(f"'{cat}'", sql)

        # Pants sub-types requested by user
        for pant_type in ("baggy pants", "straight fit pants", "formal pants", "cargo pants", "slim fit pants", "chinos", "joggers"):
            self.assertIn(f"'{pant_type}'", sql)

        # Indian search terms & universal anchor
        for term in ("chikankari kurti", "organza saree", "nehru jacket", "kolhapuri chappal", "t shirt"):
            self.assertIn(f"'{term}'", sql)

    def test_explore_and_subcategory_routes_render_breadcrumbs(self):
        mock_tree = {
            "men": [{
                "id": "cat-bottom", "gender": "men", "name": "Bottomwear", "slug": "bottomwear",
                "keyword_count": 2,
                "subcategories": [{
                    "id": "sub-pants", "category_id": "cat-bottom", "name": "Pants", "slug": "men-pants",
                    "description": "All men's pants.", "keyword_count": 2,
                }],
            }],
            "women": [],
        }
        cat_row = mock_tree["men"][0]
        sub_row = cat_row["subcategories"][0]
        kws = [
            {"id": "k1", "term": "cargo pants", "display_name": "Cargo Pants", "slug": "cargo-pants",
             "gender": "men", "subcategory_id": "sub-pants", "data_status": "ok"},
            {"id": "k2", "term": "chinos", "display_name": "Chinos", "slug": "chinos",
             "gender": "men", "subcategory_id": "sub-pants", "data_status": "pending"},
        ]

        app_module.invalidate_taxonomy_cache()
        with patch("app._get_cached_taxonomy", return_value=mock_tree), \
             patch("db_service.get_taxonomy_tree", return_value=mock_tree), \
             patch("db_service.get_category_by_slug", return_value=cat_row), \
             patch("db_service.get_subcategory_by_slug", return_value=sub_row), \
             patch("db_service.list_keywords_for_subcategory", return_value=kws), \
             patch("db_service.get_trend_points", return_value=[]), \
             patch("db_service.get_forecasts", return_value=[]):
            resp = self.client.get("/explore/men/bottomwear/men-pants")

        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertIn("Bottomwear", body)
        self.assertIn("Pants", body)
        self.assertIn("Cargo Pants", body)
        self.assertIn("Chinos", body)
        self.assertIn('aria-label="Breadcrumb"', body)

    def test_trend_detail_page_and_similar_items(self):
        mock_tree = {
            "men": [{
                "id": "cat-bottom", "gender": "men", "name": "Bottomwear", "slug": "bottomwear",
                "keyword_count": 2,
                "subcategories": [{
                    "id": "sub-pants", "category_id": "cat-bottom", "name": "Pants", "slug": "men-pants",
                    "keyword_count": 2,
                }],
            }],
            "women": [],
        }
        now_iso = datetime.now(timezone.utc).isoformat()
        kw = {"id": "k1", "term": "cargo pants", "display_name": "Cargo Pants", "slug": "cargo-pants",
              "gender": "men", "geo": "IN", "subcategory_id": "sub-pants", "data_status": "ok", "last_fetched_at": now_iso}
        sim = [{"id": "k2", "term": "joggers", "display_name": "Joggers", "slug": "joggers",
                "gender": "men", "geo": "IN", "subcategory_id": "sub-pants", "data_status": "ok"}]
        pts = [
            {"keyword_id": "k1", "point_date": (datetime(2026, 1, 4) + timedelta(weeks=i)).strftime("%Y-%m-%d"),
             "score": 40.0 + i * 2, "fetched_at": now_iso}
            for i in range(16)
        ]

        app_module.invalidate_taxonomy_cache()
        with patch("app._get_cached_taxonomy", return_value=mock_tree), \
             patch("db_service.get_taxonomy_tree", return_value=mock_tree), \
             patch("db_service.get_keyword_by_slug", return_value=kw), \
             patch("db_service.list_similar_keywords", return_value=sim), \
             patch("db_service.get_trend_points", side_effect=[pts, []]), \
             patch("db_service.get_forecasts", return_value=[]):
            resp = self.client.get("/trend/cargo-pants")

        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertIn("Cargo Pants", body)
        self.assertIn("Similar Styles", body)
        self.assertIn("Joggers", body)
        self.assertIn("Last updated:", body)

    def test_api_taxonomy_and_search(self):
        with patch("db_service.get_taxonomy_tree", return_value={"men": [], "women": []}):
            r_tax = self.client.get("/api/taxonomy")
            self.assertEqual(r_tax.status_code, 200)
            self.assertIn("taxonomy", r_tax.get_json())

        with patch("db_service.search_keywords", return_value=[{"slug": "cargo-pants", "display_name": "Cargo Pants"}]):
            r_s = self.client.get("/api/search?q=cargo")
            self.assertEqual(r_s.status_code, 200)
            self.assertEqual(r_s.get_json()["results"][0]["slug"], "cargo-pants")

        self.assertEqual(self.client.get("/api/search?q=a").get_json()["results"], [])

    def test_images_deduplicated_and_license_doc_exists(self):
        img_dir = os.path.join(BASE_DIR, "static", "images")
        underscored = [f for f in os.listdir(img_dir) if "_" in f]
        self.assertEqual(underscored, [], f"Duplicate underscore images remain: {underscored}")
        self.assertTrue(os.path.exists(os.path.join(img_dir, "default-item.svg")))
        self.assertTrue(os.path.exists(os.path.join(BASE_DIR, "ASSET_LICENSES.md")))

    def test_grants_patch_exists_for_supabase_roles(self):
        with open(os.path.join(BASE_DIR, "migrations", "002_rls_policies.sql"), "r", encoding="utf-8") as f:
            sql = f.read()
        self.assertIn("GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;", sql)
        self.assertIn("GRANT ALL ON ALL TABLES IN SCHEMA public TO service_role;", sql)

    # --- PHASE 4: AUTH, 3-STRIKE LOCKOUT, RATE LIMITS, ACCOUNT & OAUTH ---
    def test_password_strength_policy(self):
        from security_service import validate_password_strength
        ok_weak, score_w, missing_w = validate_password_strength("abc")
        self.assertFalse(ok_weak)
        self.assertLess(score_w, 2)
        self.assertTrue(len(missing_w) >= 2)

        ok_strong, score_s, missing_s = validate_password_strength("StreetWear2026!")
        self.assertTrue(ok_strong)
        self.assertEqual(score_s, 4)
        self.assertEqual(missing_s, [])

    def test_safe_redirect_blocks_open_redirects(self):
        from security_service import is_safe_redirect
        self.assertTrue(is_safe_redirect("/favourites"))
        self.assertTrue(is_safe_redirect("/trend/cargo-pants?geo=IN"))
        self.assertFalse(is_safe_redirect("https://evil.com"))
        self.assertFalse(is_safe_redirect("//evil.com"))
        self.assertFalse(is_safe_redirect("/\\evil.com"))

    def test_login_three_strikes_locks_email_plus_ip_for_15_minutes(self):
        """
        1st & 2nd wrong passwords -> 401 generic error.
        3rd wrong password -> 429 locked for 15 minutes with countdown + reset link.
        4th attempt while locked -> 429 and NEVER calls Supabase Auth.
        Different IP -> NOT locked.
        """
        import security_service

        store = {}
        def fake_get(email_norm, ip):
            return store.get((email_norm, ip))
        def fake_upsert(payload):
            store[(payload["email_normalized"], payload["ip_address"])] = dict(payload)
        def fake_clear(email_norm, ip):
            store.pop((email_norm, ip), None)

        token = self._set_csrf()
        with patch("config.Config.service_role_configured", return_value=True), \
             patch("db_service.get_login_attempt", side_effect=fake_get), \
             patch("db_service.upsert_login_attempt", side_effect=fake_upsert), \
             patch("db_service.clear_login_attempt", side_effect=fake_clear), \
             patch("auth_service.sign_in_user", side_effect=Exception("Invalid credentials")) as mock_signin:
            # Strikes 1 and 2
            r1 = self.client.post("/login", data={"csrf_token": token, "email": "alice@example.com", "password": "wrong"}, environ_base={"REMOTE_ADDR": "1.2.3.4"})
            r2 = self.client.post("/login", data={"csrf_token": token, "email": "alice@example.com", "password": "wrong"}, environ_base={"REMOTE_ADDR": "1.2.3.4"})
            self.assertEqual(r1.status_code, 401)
            self.assertEqual(r2.status_code, 401)
            self.assertIn(b"Invalid email or password.", r1.data)

            # Strike 3 triggers 15-minute lock
            r3 = self.client.post("/login", data={"csrf_token": token, "email": "alice@example.com", "password": "wrong"}, environ_base={"REMOTE_ADDR": "1.2.3.4"})
            self.assertEqual(r3.status_code, 429)
            body3 = r3.data.decode("utf-8")
            self.assertIn("loginLockoutBanner", body3)
            self.assertIn("lockoutCountdown", body3)
            self.assertIn("/forgot-password", body3)
            self.assertEqual(mock_signin.call_count, 3)

            # Strike 4 from same email+IP MUST be blocked before calling Supabase Auth
            r4 = self.client.post("/login", data={"csrf_token": token, "email": "alice@example.com", "password": "wrong"}, environ_base={"REMOTE_ADDR": "1.2.3.4"})
            self.assertEqual(r4.status_code, 429)
            self.assertEqual(mock_signin.call_count, 3)  # NOT incremented!

            # Same email from different IP is NOT locked
            r5 = self.client.post("/login", data={"csrf_token": token, "email": "alice@example.com", "password": "wrong"}, environ_base={"REMOTE_ADDR": "5.6.7.8"})
            self.assertEqual(r5.status_code, 401)
            self.assertEqual(mock_signin.call_count, 4)

            # Verify lockout duration is ~15 minutes (900s)
            locked, rem, _ = security_service.check_login_lockout("alice@example.com", "1.2.3.4")
            self.assertTrue(locked)
            self.assertGreaterEqual(rem, 895)

    def test_forgot_password_generic_message_and_rate_limit(self):
        store = {}
        def fake_get(k, ip): return store.get((k, ip))
        def fake_upsert(p): store[(p["email_normalized"], p["ip_address"])] = dict(p)

        token = self._set_csrf()
        with patch("config.Config.service_role_configured", return_value=True), \
             patch("db_service.get_login_attempt", side_effect=fake_get), \
             patch("db_service.upsert_login_attempt", side_effect=fake_upsert), \
             patch("auth_service.send_password_reset", side_effect=Exception("user not found")):
            for _ in range(3):
                r = self.client.post("/forgot-password", data={"csrf_token": token, "email": "ghost@example.com"}, follow_redirects=True)
                self.assertEqual(r.status_code, 200)
                self.assertIn(b"If an account exists for that email", r.data)
            r_limited = self.client.post("/forgot-password", data={"csrf_token": token, "email": "ghost@example.com"})
            self.assertEqual(r_limited.status_code, 429)

    def test_signup_rate_limit(self):
        store = {}
        def fake_get(k, ip): return store.get((k, ip))
        def fake_upsert(p): store[(p["email_normalized"], p["ip_address"])] = dict(p)

        token = self._set_csrf()
        with patch("config.Config.service_role_configured", return_value=True), \
             patch("db_service.get_login_attempt", side_effect=fake_get), \
             patch("db_service.upsert_login_attempt", side_effect=fake_upsert), \
             patch("auth_service.sign_up_user", return_value=SimpleNamespace(session=None, user=None)):
            for i in range(5):
                self.client.post("/register", data={
                    "csrf_token": token, "email": f"u{i}@example.com", "display_name": "Tester",
                    "password": "StrongPassword1!", "confirm_password": "StrongPassword1!",
                })
            r_lim = self.client.post("/register", data={
                "csrf_token": token, "email": "u9@example.com", "display_name": "Tester",
                "password": "StrongPassword1!", "confirm_password": "StrongPassword1!",
            })
            self.assertEqual(r_lim.status_code, 429)

    def test_google_oauth_redirect_and_auth_ux_elements(self):
        with patch("auth_service.get_google_oauth_url", return_value="https://accounts.google.com/o/oauth2/auth"):
            r = self.client.get("/auth/google")
            self.assertEqual(r.status_code, 302)
            self.assertIn("accounts.google.com", r.location)

        login_html = self.client.get("/login").data.decode("utf-8")
        self.assertIn("pw-toggle-btn", login_html)
        self.assertIn("Continue with Google", login_html)
        self.assertIn("/forgot-password", login_html)

        reg_html = self.client.get("/register").data.decode("utf-8")
        self.assertIn("pw-meter", reg_html)
        self.assertIn("pw-toggle-btn", reg_html)

    def test_account_change_password_and_delete(self):
        # Unauthenticated redirects to login
        self.assertEqual(self.client.get("/account").status_code, 302)

        self._login_session()
        with patch("db_service.get_profile", return_value={"display_name": "Maya", "weekly_alerts_enabled": False}):
            self.assertEqual(self.client.get("/account").status_code, 200)

        # Delete requires exact DELETE confirmation
        r_bad_del = self.client.post("/account/delete", data={"csrf_token": "test-csrf-token", "confirm_delete": "no"}, follow_redirects=True)
        self.assertIn(b"Type DELETE", r_bad_del.data)

        with patch("auth_service.delete_user_account") as mock_del:
            r_ok_del = self.client.post("/account/delete", data={"csrf_token": "test-csrf-token", "confirm_delete": "DELETE"})
            self.assertEqual(r_ok_del.status_code, 302)
            mock_del.assert_called_once_with("11111111-1111-1111-1111-111111111111")
        with self.client.session_transaction() as sess:
            self.assertNotIn("sb_user_id", sess)

    # --- PHASE 5: DARK MODE, MOBILE NAV, ANIMATIONS & REDUCED MOTION ---
    def test_dark_mode_css_and_reduced_motion(self):
        with open(os.path.join(BASE_DIR, "static", "css", "style.css"), "r", encoding="utf-8") as f:
            css = f.read()
        self.assertIn("color-scheme: dark", css)
        self.assertIn("--bg-page: #090a0f", css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("@keyframes shimmer", css)
        self.assertIn("@keyframes heartPop", css)
        self.assertIn("@keyframes pageEnter", css)

    def test_mobile_nav_skeletons_and_ui_js_present(self):
        html = self.client.get("/").data.decode("utf-8")
        self.assertIn('id="navMenuToggle"', html)
        self.assertIn('id="navCollapse"', html)
        self.assertIn("skeleton-card", html)
        self.assertIn("page-transition", html)
        self.assertIn("logo-black.png", html)
        self.assertIn("js/ui.js", html)

    # --- PHASE 6: COMPARE, ADMIN RBAC, ABOUT, LEGAL, SEO, ERRORS, ALERTS & CLEANUP ---
    def test_compare_page_and_shareable_meta(self):
        kws = [
            {"id": "k1", "term": "cargo pants", "display_name": "Cargo Pants", "slug": "cargo-pants",
             "gender": "men", "geo": "IN", "is_anchor": False, "data_status": "ok"},
            {"id": "k2", "term": "joggers", "display_name": "Joggers", "slug": "joggers",
             "gender": "men", "geo": "IN", "is_anchor": False, "data_status": "ok"},
        ]
        with patch("db_service.list_keywords", return_value=kws), \
             patch("db_service.get_trend_points", return_value=[]), \
             patch("db_service.get_forecasts", return_value=[]):
            resp = self.client.get("/compare?items=cargo-pants,joggers")
        self.assertEqual(resp.status_code, 200)
        body = resp.data.decode("utf-8")
        self.assertIn("Cargo Pants", body)
        self.assertIn("Joggers", body)
        self.assertIn("og:title", body)

    def test_admin_rbac_enforcement(self):
        # Logged out -> redirect to login
        self.assertEqual(self.client.get("/admin").status_code, 302)
        # Normal user -> 403 custom error page
        self._login_session(role="user")
        r_forbid = self.client.get("/admin")
        self.assertEqual(r_forbid.status_code, 403)
        self.assertIn(b"Access denied", r_forbid.data)

        # Admin user -> 200
        self._login_session(role="admin")
        with patch("db_service.admin_list_categories", return_value=[]), \
             patch("db_service.admin_list_keywords", return_value=[]), \
             patch("db_service.admin_list_custom_items", return_value=[]), \
             patch("db_service.admin_list_fetch_runs", return_value=[]), \
             patch("db_service.list_subcategories", return_value=[]):
            r_ok = self.client.get("/admin")
        self.assertEqual(r_ok.status_code, 200)
        self.assertIn(b"Admin Console", r_ok.data)

    def test_about_page_has_no_college_references(self):
        html = self.client.get("/about").data.decode("utf-8").lower()
        for banned in ("college", "b.tech", "btech", "aceit", "a.c.e.i.t", "teacher", "evaluator", "krishan kant"):
            self.assertNotIn(banned, html, f"Found banned academic term '{banned}' in /about")
        self.assertIn("shoppers", html)
        self.assertIn("creators", html)

    def test_legal_seo_and_custom_error_pages(self):
        self.assertIn(b"Draft for Review", self.client.get("/privacy").data)
        self.assertIn(b"Draft for Review", self.client.get("/terms").data)
        r404 = self.client.get("/this-page-does-not-exist")
        self.assertEqual(r404.status_code, 404)
        self.assertIn(b"Page not found", r404.data)

        with patch("db_service.list_keywords", return_value=[{"slug": "cargo-pants"}]):
            r_map = self.client.get("/sitemap.xml")
        self.assertEqual(r_map.status_code, 200)
        self.assertIn(b"<urlset", r_map.data)
        self.assertIn(b"/trend/cargo-pants", r_map.data)

        r_rob = self.client.get("/robots.txt")
        self.assertEqual(r_rob.status_code, 200)
        self.assertIn(b"Disallow: /admin", r_rob.data)

    def test_netlify_static_artifacts_removed(self):
        for rel in ("build_static.py", "netlify.toml", "_redirects", "index.html", "about.html", "favourites.html", "login.html", "register.html"):
            self.assertFalse(os.path.exists(os.path.join(BASE_DIR, rel)), f"Static artifact still present: {rel}")

    def test_weekly_alerts_job_dry_run(self):
        from jobs.send_alerts_job import send_alerts
        subs = [{"id": "u1", "email": "optin@example.com", "display_name": "Riya"}]
        favs = [{"keywords": {"id": "k1", "term": "cargo pants", "display_name": "Cargo Pants", "slug": "cargo-pants", "data_status": "ok"}}]
        with patch("db_service.list_alert_subscribers", return_value=subs), \
             patch("db_service.list_favourites_for_user_admin", return_value=favs), \
             patch("db_service.get_trend_points", return_value=[]):
            res = send_alerts(dry_run=True)
        self.assertEqual(res["subscribers"], 1)
        self.assertEqual(res["sent"], 1)


if __name__ == "__main__":
    unittest.main()
