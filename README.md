# BeTrendy — Fashion Search Trend Analyzer & Forecaster

BeTrendy tracks which clothing styles are gaining or losing search momentum in India using scheduled Google Trends snapshots stored in **Supabase Postgres**, with **backtested 8-week linear regression forecasts**, a **DB-driven Men & Women category taxonomy**, **server-enforced authentication**, and a **dark-mode streetwear UI**.

---

## Architecture

- **Web App:** Flask 3.x, Jinja2, Vanilla JS, Chart.js, Gunicorn
- **Database & Auth:** Supabase Postgres (with Row Level Security on every table) + Supabase Auth (email/password, email verification, password reset, Google OAuth)
- **Data Ingestion:** Pluggable provider interface (`providers/`) running strictly inside a scheduled background job (`jobs/fetch_trends_job.py`). User requests read **only** from Supabase — never from Google or SerpApi.
- **Current Provider:** SerpApi free plan (`TRENDS_PROVIDER=serpapi`, 250 searches/month, 50/hour). Ready to switch to `dataforseo` or `google_official` via `.env`.
- **Forecasting:** scikit-learn Ordinary Least Squares Linear Regression backtested on the last 8 historical weeks. Forecasts are automatically hidden when history is too short or typical error (MAE) exceeds ±15 points.

---

## Local Setup

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Run Supabase SQL Migrations
In **Supabase Dashboard → SQL Editor**, run in order:
1. `migrations/001_initial_schema.sql` — creates all 10 tables & triggers.
2. `migrations/002_rls_policies.sql` — enables RLS on every table, adds explicit least-privilege `GRANT`s, and locks `login_attempts` to `service_role`.
3. `migrations/003_seed_taxonomy.sql` — seeds Men & Women categories, subcategories, Indian search terms, and the anchor term `t shirt`.

*(If you ran an older `002`, run `migrations/002b_grants_fix.sql` once.)*

### 3. Configure Environment Variables
Copy `.env.example` to `.env` (never commit `.env` to git):
```bash
cp .env.example .env
```
Fill in:
- `SECRET_KEY` — generate with `python -c "import secrets; print(secrets.token_hex(32))"`
- `SUPABASE_URL`, `SUPABASE_ANON_KEY` (publishable key), `SUPABASE_SERVICE_ROLE_KEY` (secret key — **server-only**)
- `TRENDS_PROVIDER=serpapi` and `SERPAPI_API_KEY`
- Optional: `RESEND_API_KEY` + `ALERTS_FROM_EMAIL` (weekly watchlist emails), `ANALYTICS_SCRIPT_URL` + `ANALYTICS_WEBSITE_ID`, `SENTRY_DSN`

### 4. Configure Supabase Auth URLs
In **Supabase Dashboard → Authentication → URL Configuration**:
- Site URL: `http://127.0.0.1:5000` (or your production domain)
- Redirect URLs: `http://127.0.0.1:5000/auth/callback` (plus production URL)
- For Google Sign-In, enable **Google** under **Authentication → Providers**.

### 5. Fetch Real Trend Data (Background Job)
Dry-run first (0 API credits):
```bash
python -m jobs.fetch_trends_job --geo IN --timeframes "today 12-m" --dry-run
```
Run live fetch:
```bash
python -m jobs.fetch_trends_job --geo IN --timeframes "today 3-m,today 12-m"
```
**SerpApi free plan budget:** 4 keywords + 1 anchor (`t shirt`) = 1 request. With ~24 active items, 1 timeframe uses ~6 requests/week (~24/month); 2 timeframes use ~12 requests/week (~48/month).

### 6. Start the Server & Run Tests
```bash
python app.py
# Health check: http://127.0.0.1:5000/api/health

python -m unittest test_app.py -v
```

---

## Promoting an Admin User
After signing up through `/register`, run in Supabase SQL Editor:
```sql
UPDATE public.profiles SET role = 'admin' WHERE email = 'your-email@example.com';
```
Then visit `/admin` to manage categories, active/paused keywords, custom requests, and fetch runs.

---

## Deploying to Render
`render.yaml` defines:
1. **`betrendy`** web service (`gunicorn app:app --workers 2 --threads 2 --timeout 60`) with `TRUSTED_PROXY_COUNT=1`, `FLASK_ENV=production`, and `SESSION_COOKIE_SECURE=true`.
2. **`betrendy-fetch-trends`** weekly cron job (Sundays `03:00 UTC`).
3. **`betrendy-weekly-alerts`** optional weekly email digest cron job (Sundays `06:00 UTC`).

Before launching publicly:
- Rotate any API/secret keys ever pasted into chat or logs.
- Review and replace legacy photos listed in `ASSET_LICENSES.md` with commercially licensed assets.
- Review and customize the draft `/privacy` and `/terms` pages.

---

## Key Routes
- `/` — Main trends dashboard (top 3 rising, biggest movers, backtested forecasts, sortable table, CSV export)
- `/explore`, `/explore/<gender>`, `/explore/<gender>/<category>`, `/explore/<gender>/<category>/<sub_slug>` — DB-driven category explorer
- `/trend/<slug>` — Dedicated shareable page per clothing type with forecast & similar items
- `/compare?items=slug1,slug2` — Side-by-side shareable comparison
- `/favourites` — Personal Supabase watchlist
- `/account` — Profile, weekly alert opt-in, change password, delete account
- `/admin` — Admin console (`profiles.role == 'admin'`)
- `/login`, `/register`, `/forgot-password`, `/reset-password`, `/verify-email`, `/auth/google`
- `/about`, `/privacy`, `/terms`, `/sitemap.xml`, `/robots.txt`, `/api/health`
