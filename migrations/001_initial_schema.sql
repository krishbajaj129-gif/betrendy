-- ============================================================================
-- BeTrendy — Migration 001: Initial Supabase Postgres Schema
-- Tables:
--   1. profiles        (1:1 with auth.users; role, display name, alert prefs)
--   2. categories      (Gender > Category)
--   3. subcategories   (Supports nested Group > Type, e.g. Pants > Cargo)
--   4. keywords        (Tracked Indian fashion search terms & anchor terms)
--   5. trend_points    (Weekly time-series points, normalized 0-100)
--   6. forecasts       (Backtested ML forecasts + MAE/MAPE reliability flags)
--   7. favourites      (User-saved trend items / watchlist)
--   8. custom_items    (User-submitted custom keyword requests)
--   9. login_attempts  (Server-side email + IP lockout tracking)
--  10. fetch_runs      (Background job execution log for staleness tracking)
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ----------------------------------------------------------------------------
-- Utility trigger function to maintain updated_at timestamps
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$;

-- ----------------------------------------------------------------------------
-- 1. profiles (linked 1:1 to Supabase auth.users)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.profiles (
  id                    UUID PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  email                 TEXT NOT NULL UNIQUE,
  display_name          TEXT,
  role                  TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
  weekly_alerts_enabled BOOLEAN NOT NULL DEFAULT FALSE,
  email_verified        BOOLEAN NOT NULL DEFAULT FALSE,
  created_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at            TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TRIGGER trg_profiles_updated_at
  BEFORE UPDATE ON public.profiles
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

-- Automatically create a profile row whenever a new auth.users record is created
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  INSERT INTO public.profiles (id, email, display_name, email_verified)
  VALUES (
    NEW.id,
    LOWER(NEW.email),
    COALESCE(
      NEW.raw_user_meta_data ->> 'full_name',
      NEW.raw_user_meta_data ->> 'display_name',
      SPLIT_PART(NEW.email, '@', 1)
    ),
    (NEW.email_confirmed_at IS NOT NULL)
  )
  ON CONFLICT (id) DO UPDATE SET
    email = EXCLUDED.email,
    email_verified = (NEW.email_confirmed_at IS NOT NULL),
    updated_at = NOW();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();

-- Keep email_verified in sync when user confirms their email in Supabase Auth
CREATE OR REPLACE FUNCTION public.handle_user_updated()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  UPDATE public.profiles
  SET
    email = LOWER(NEW.email),
    email_verified = (NEW.email_confirmed_at IS NOT NULL),
    updated_at = NOW()
  WHERE id = NEW.id;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_auth_user_updated ON auth.users;
CREATE TRIGGER on_auth_user_updated
  AFTER UPDATE OF email, email_confirmed_at ON auth.users
  FOR EACH ROW EXECUTE FUNCTION public.handle_user_updated();

-- ----------------------------------------------------------------------------
-- 2. categories (Gender > Category)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.categories (
  id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  gender      TEXT NOT NULL CHECK (gender IN ('men', 'women', 'unisex')),
  name        TEXT NOT NULL,
  slug        TEXT NOT NULL,
  description TEXT,
  sort_order  INTEGER NOT NULL DEFAULT 0,
  is_active   BOOLEAN NOT NULL DEFAULT TRUE,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (gender, slug)
);

CREATE INDEX IF NOT EXISTS idx_categories_gender_active
  ON public.categories (gender, is_active, sort_order);

CREATE TRIGGER trg_categories_updated_at
  BEFORE UPDATE ON public.categories
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

-- ----------------------------------------------------------------------------
-- 3. subcategories (nested: e.g. Bottomwear -> Pants -> Cargo)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.subcategories (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  category_id   UUID NOT NULL REFERENCES public.categories(id) ON DELETE CASCADE,
  parent_id     UUID REFERENCES public.subcategories(id) ON DELETE SET NULL,
  name          TEXT NOT NULL,
  slug          TEXT NOT NULL UNIQUE,
  description   TEXT,
  image_url     TEXT,
  image_license TEXT,
  image_credit  TEXT,
  sort_order    INTEGER NOT NULL DEFAULT 0,
  is_active     BOOLEAN NOT NULL DEFAULT TRUE,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_subcategories_category
  ON public.subcategories (category_id, is_active, sort_order);
CREATE INDEX IF NOT EXISTS idx_subcategories_parent
  ON public.subcategories (parent_id);

CREATE TRIGGER trg_subcategories_updated_at
  BEFORE UPDATE ON public.subcategories
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

-- ----------------------------------------------------------------------------
-- 4. keywords (tracked search terms & universal anchor terms)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.keywords (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  subcategory_id  UUID REFERENCES public.subcategories(id) ON DELETE SET NULL,
  term            TEXT NOT NULL,
  display_name    TEXT NOT NULL,
  slug            TEXT NOT NULL UNIQUE,
  gender          TEXT NOT NULL DEFAULT 'unisex' CHECK (gender IN ('men', 'women', 'unisex')),
  geo             TEXT NOT NULL DEFAULT 'IN',
  is_anchor       BOOLEAN NOT NULL DEFAULT FALSE,
  is_active       BOOLEAN NOT NULL DEFAULT TRUE,
  data_status     TEXT NOT NULL DEFAULT 'pending'
                    CHECK (data_status IN ('pending', 'ok', 'stale', 'insufficient_data', 'error')),
  last_fetched_at TIMESTAMPTZ,
  last_error      TEXT,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (term, geo)
);

CREATE INDEX IF NOT EXISTS idx_keywords_subcategory
  ON public.keywords (subcategory_id);
CREATE INDEX IF NOT EXISTS idx_keywords_active_geo
  ON public.keywords (is_active, geo, gender);
CREATE INDEX IF NOT EXISTS idx_keywords_term_lower
  ON public.keywords (LOWER(term));

CREATE TRIGGER trg_keywords_updated_at
  BEFORE UPDATE ON public.keywords
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

-- ----------------------------------------------------------------------------
-- 5. trend_points (weekly normalized 0-100 search interest points)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.trend_points (
  id           BIGSERIAL PRIMARY KEY,
  keyword_id   UUID NOT NULL REFERENCES public.keywords(id) ON DELETE CASCADE,
  geo          TEXT NOT NULL DEFAULT 'IN',
  timeframe    TEXT NOT NULL CHECK (timeframe IN ('today 3-m', 'today 12-m', 'today 5-y')),
  point_date   DATE NOT NULL,
  score        NUMERIC(5,2) NOT NULL CHECK (score >= 0 AND score <= 100),
  raw_score    NUMERIC(8,3),
  anchor_term  TEXT,
  is_resampled BOOLEAN NOT NULL DEFAULT FALSE,
  batch_id     UUID,
  provider     TEXT NOT NULL,
  fetched_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (keyword_id, geo, timeframe, point_date)
);

CREATE INDEX IF NOT EXISTS idx_trend_points_lookup
  ON public.trend_points (keyword_id, geo, timeframe, point_date DESC);

-- ----------------------------------------------------------------------------
-- 6. forecasts (backtested forecasts with reliability gating)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.forecasts (
  id                BIGSERIAL PRIMARY KEY,
  keyword_id        UUID NOT NULL REFERENCES public.keywords(id) ON DELETE CASCADE,
  geo               TEXT NOT NULL DEFAULT 'IN',
  timeframe         TEXT NOT NULL DEFAULT 'today 12-m'
                      CHECK (timeframe IN ('today 3-m', 'today 12-m', 'today 5-y')),
  model_version     TEXT NOT NULL DEFAULT 'ols_v1',
  forecast_dates    JSONB NOT NULL DEFAULT '[]'::jsonb,
  forecast_values   JSONB NOT NULL DEFAULT '[]'::jsonb,
  slope             NUMERIC(8,4),
  intercept         NUMERIC(8,4),
  r2_score          NUMERIC(5,4),
  mae               NUMERIC(6,3),
  mape              NUMERIC(7,3),
  backtest_weeks    INTEGER,
  is_reliable       BOOLEAN NOT NULL DEFAULT FALSE,
  unreliable_reason TEXT,
  label             TEXT CHECK (label IN ('Expected to rise', 'Expected to hold', 'Expected to fall')),
  trained_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (keyword_id, geo, timeframe, model_version)
);

CREATE INDEX IF NOT EXISTS idx_forecasts_lookup
  ON public.forecasts (keyword_id, geo, timeframe);

-- ----------------------------------------------------------------------------
-- 7. favourites (user-saved watchlist)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.favourites (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
  keyword_id UUID NOT NULL REFERENCES public.keywords(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (user_id, keyword_id)
);

CREATE INDEX IF NOT EXISTS idx_favourites_user
  ON public.favourites (user_id, created_at DESC);

-- ----------------------------------------------------------------------------
-- 8. custom_items (user-submitted custom keyword requests)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.custom_items (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    UUID NOT NULL REFERENCES public.profiles(id) ON DELETE CASCADE,
  term       TEXT NOT NULL CHECK (char_length(term) BETWEEN 2 AND 60),
  geo        TEXT NOT NULL DEFAULT 'IN',
  status     TEXT NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending', 'approved', 'rejected', 'tracked')),
  notes      TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (user_id, term, geo)
);

CREATE INDEX IF NOT EXISTS idx_custom_items_user
  ON public.custom_items (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_custom_items_status
  ON public.custom_items (status);

CREATE TRIGGER trg_custom_items_updated_at
  BEFORE UPDATE ON public.custom_items
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

-- ----------------------------------------------------------------------------
-- 9. login_attempts (server-only lockout tracking: 3 wrong -> 15 min lock)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.login_attempts (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email_normalized  TEXT NOT NULL,
  ip_address        TEXT NOT NULL,
  failed_count      INTEGER NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
  window_started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  locked_until      TIMESTAMPTZ,
  last_attempt_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (email_normalized, ip_address)
);

CREATE INDEX IF NOT EXISTS idx_login_attempts_locked
  ON public.login_attempts (locked_until)
  WHERE locked_until IS NOT NULL;

-- ----------------------------------------------------------------------------
-- 10. fetch_runs (server-only background ingestion audit log)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.fetch_runs (
  id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  provider           TEXT NOT NULL,
  geo                TEXT NOT NULL DEFAULT 'IN',
  timeframe          TEXT NOT NULL,
  status             TEXT NOT NULL CHECK (status IN ('running', 'success', 'partial', 'failed')),
  keywords_total     INTEGER NOT NULL DEFAULT 0,
  keywords_succeeded INTEGER NOT NULL DEFAULT 0,
  keywords_failed    INTEGER NOT NULL DEFAULT 0,
  points_written     INTEGER NOT NULL DEFAULT 0,
  error_summary      TEXT,
  started_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  finished_at        TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_fetch_runs_latest
  ON public.fetch_runs (geo, timeframe, started_at DESC);
