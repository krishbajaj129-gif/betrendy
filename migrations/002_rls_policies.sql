-- ============================================================================
-- BeTrendy — Migration 002: Row Level Security (RLS) Policies
-- Run immediately after 001_initial_schema.sql in Supabase SQL Editor.
-- Every table has RLS enabled. Service role key (server-only) bypasses RLS.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Helper: check if current authenticated user is an admin (avoids RLS recursion)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.is_admin()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
  SELECT EXISTS (
    SELECT 1
    FROM public.profiles
    WHERE id = auth.uid()
      AND role = 'admin'
  );
$$;

CREATE OR REPLACE FUNCTION public.current_user_role()
RETURNS TEXT
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = public
AS $$
  SELECT role
  FROM public.profiles
  WHERE id = auth.uid();
$$;

-- ----------------------------------------------------------------------------
-- Explicit least-privilege table GRANTs (required on newer Supabase projects
-- where default public schema privileges are restricted for anon/authenticated).
-- Row Level Security policies below enforce exact row-level access.
-- ----------------------------------------------------------------------------
GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.is_admin() TO anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.current_user_role() TO anon, authenticated, service_role;

GRANT ALL ON ALL TABLES IN SCHEMA public TO service_role;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO service_role;

GRANT SELECT ON public.categories, public.subcategories, public.keywords TO anon, authenticated;
GRANT INSERT, UPDATE, DELETE ON public.categories, public.subcategories, public.keywords TO authenticated;

GRANT SELECT ON public.trend_points, public.forecasts TO anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.profiles, public.custom_items TO authenticated;
GRANT SELECT, INSERT, DELETE ON public.favourites TO authenticated;

GRANT SELECT ON public.fetch_runs TO authenticated;

-- ----------------------------------------------------------------------------
-- Enable RLS on EVERY table
-- ----------------------------------------------------------------------------
ALTER TABLE public.profiles       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.categories     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.subcategories  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.keywords       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.trend_points   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.forecasts      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.favourites     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.custom_items   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.login_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.fetch_runs     ENABLE ROW LEVEL SECURITY;

-- ----------------------------------------------------------------------------
-- 1. profiles
--    - Users can read & update ONLY their own profile (and cannot self-promote role).
--    - Admins can read all profiles.
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS profiles_select_own_or_admin ON public.profiles;
CREATE POLICY profiles_select_own_or_admin
  ON public.profiles FOR SELECT
  TO authenticated
  USING (id = auth.uid() OR public.is_admin());

DROP POLICY IF EXISTS profiles_insert_own ON public.profiles;
CREATE POLICY profiles_insert_own
  ON public.profiles FOR INSERT
  TO authenticated
  WITH CHECK (id = auth.uid() AND role = 'user');

DROP POLICY IF EXISTS profiles_update_own ON public.profiles;
CREATE POLICY profiles_update_own
  ON public.profiles FOR UPDATE
  TO authenticated
  USING (id = auth.uid())
  WITH CHECK (
    id = auth.uid()
    AND role = public.current_user_role()
  );

DROP POLICY IF EXISTS profiles_delete_own ON public.profiles;
CREATE POLICY profiles_delete_own
  ON public.profiles FOR DELETE
  TO authenticated
  USING (id = auth.uid());

-- ----------------------------------------------------------------------------
-- 2. categories — public read of active rows, admin write
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS categories_public_select ON public.categories;
CREATE POLICY categories_public_select
  ON public.categories FOR SELECT
  TO anon, authenticated
  USING (is_active = TRUE OR public.is_admin());

DROP POLICY IF EXISTS categories_admin_insert ON public.categories;
CREATE POLICY categories_admin_insert
  ON public.categories FOR INSERT
  TO authenticated
  WITH CHECK (public.is_admin());

DROP POLICY IF EXISTS categories_admin_update ON public.categories;
CREATE POLICY categories_admin_update
  ON public.categories FOR UPDATE
  TO authenticated
  USING (public.is_admin())
  WITH CHECK (public.is_admin());

DROP POLICY IF EXISTS categories_admin_delete ON public.categories;
CREATE POLICY categories_admin_delete
  ON public.categories FOR DELETE
  TO authenticated
  USING (public.is_admin());

-- ----------------------------------------------------------------------------
-- 3. subcategories — public read of active rows, admin write
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS subcategories_public_select ON public.subcategories;
CREATE POLICY subcategories_public_select
  ON public.subcategories FOR SELECT
  TO anon, authenticated
  USING (is_active = TRUE OR public.is_admin());

DROP POLICY IF EXISTS subcategories_admin_insert ON public.subcategories;
CREATE POLICY subcategories_admin_insert
  ON public.subcategories FOR INSERT
  TO authenticated
  WITH CHECK (public.is_admin());

DROP POLICY IF EXISTS subcategories_admin_update ON public.subcategories;
CREATE POLICY subcategories_admin_update
  ON public.subcategories FOR UPDATE
  TO authenticated
  USING (public.is_admin())
  WITH CHECK (public.is_admin());

DROP POLICY IF EXISTS subcategories_admin_delete ON public.subcategories;
CREATE POLICY subcategories_admin_delete
  ON public.subcategories FOR DELETE
  TO authenticated
  USING (public.is_admin());

-- ----------------------------------------------------------------------------
-- 4. keywords — public read of active rows, admin write
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS keywords_public_select ON public.keywords;
CREATE POLICY keywords_public_select
  ON public.keywords FOR SELECT
  TO anon, authenticated
  USING (is_active = TRUE OR public.is_admin());

DROP POLICY IF EXISTS keywords_admin_insert ON public.keywords;
CREATE POLICY keywords_admin_insert
  ON public.keywords FOR INSERT
  TO authenticated
  WITH CHECK (public.is_admin());

DROP POLICY IF EXISTS keywords_admin_update ON public.keywords;
CREATE POLICY keywords_admin_update
  ON public.keywords FOR UPDATE
  TO authenticated
  USING (public.is_admin())
  WITH CHECK (public.is_admin());

DROP POLICY IF EXISTS keywords_admin_delete ON public.keywords;
CREATE POLICY keywords_admin_delete
  ON public.keywords FOR DELETE
  TO authenticated
  USING (public.is_admin());

-- ----------------------------------------------------------------------------
-- 5. trend_points — public read only (writes via service role background job)
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS trend_points_public_select ON public.trend_points;
CREATE POLICY trend_points_public_select
  ON public.trend_points FOR SELECT
  TO anon, authenticated
  USING (TRUE);

-- ----------------------------------------------------------------------------
-- 6. forecasts — public read only (writes via service role background job)
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS forecasts_public_select ON public.forecasts;
CREATE POLICY forecasts_public_select
  ON public.forecasts FOR SELECT
  TO anon, authenticated
  USING (TRUE);

-- ----------------------------------------------------------------------------
-- 7. favourites — strict owner-only CRUD
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS favourites_select_own ON public.favourites;
CREATE POLICY favourites_select_own
  ON public.favourites FOR SELECT
  TO authenticated
  USING (user_id = auth.uid());

DROP POLICY IF EXISTS favourites_insert_own ON public.favourites;
CREATE POLICY favourites_insert_own
  ON public.favourites FOR INSERT
  TO authenticated
  WITH CHECK (user_id = auth.uid());

DROP POLICY IF EXISTS favourites_delete_own ON public.favourites;
CREATE POLICY favourites_delete_own
  ON public.favourites FOR DELETE
  TO authenticated
  USING (user_id = auth.uid());

-- ----------------------------------------------------------------------------
-- 8. custom_items — owner read/insert/delete, admin read/update/delete
-- ----------------------------------------------------------------------------
DROP POLICY IF EXISTS custom_items_select_own_or_admin ON public.custom_items;
CREATE POLICY custom_items_select_own_or_admin
  ON public.custom_items FOR SELECT
  TO authenticated
  USING (user_id = auth.uid() OR public.is_admin());

DROP POLICY IF EXISTS custom_items_insert_own ON public.custom_items;
CREATE POLICY custom_items_insert_own
  ON public.custom_items FOR INSERT
  TO authenticated
  WITH CHECK (user_id = auth.uid() AND status = 'pending');

DROP POLICY IF EXISTS custom_items_update_admin ON public.custom_items;
CREATE POLICY custom_items_update_admin
  ON public.custom_items FOR UPDATE
  TO authenticated
  USING (public.is_admin())
  WITH CHECK (public.is_admin());

DROP POLICY IF EXISTS custom_items_delete_own_or_admin ON public.custom_items;
CREATE POLICY custom_items_delete_own_or_admin
  ON public.custom_items FOR DELETE
  TO authenticated
  USING (user_id = auth.uid() OR public.is_admin());

-- ----------------------------------------------------------------------------
-- 9. login_attempts — strictly SERVER-ONLY (service role bypasses RLS)
--    Explicitly revoke client-role privileges as defense in depth.
-- ----------------------------------------------------------------------------
REVOKE ALL ON public.login_attempts FROM anon, authenticated;

DROP POLICY IF EXISTS login_attempts_deny_all ON public.login_attempts;
CREATE POLICY login_attempts_deny_all
  ON public.login_attempts FOR ALL
  TO anon, authenticated
  USING (FALSE)
  WITH CHECK (FALSE);

-- ----------------------------------------------------------------------------
-- 10. fetch_runs — server-only writes, admin read-only
--     Public UI reads freshness timestamps from server endpoint / keyword rows.
-- ----------------------------------------------------------------------------
REVOKE INSERT, UPDATE, DELETE ON public.fetch_runs FROM anon, authenticated;

DROP POLICY IF EXISTS fetch_runs_admin_select ON public.fetch_runs;
CREATE POLICY fetch_runs_admin_select
  ON public.fetch_runs FOR SELECT
  TO authenticated
  USING (public.is_admin());
