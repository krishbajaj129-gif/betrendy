-- Run this in Supabase Dashboard -> SQL Editor if you already ran 001 & 002.
-- Adds explicit least-privilege GRANTs for newer Supabase projects where default
-- public schema privileges are restricted for anon, authenticated, and service_role.

GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.is_admin() TO anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.current_user_role() TO anon, authenticated, service_role;

-- Server-only service_role needs full access to run background jobs, lockouts & admin ops
GRANT ALL ON ALL TABLES IN SCHEMA public TO service_role;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO service_role;

-- Least-privilege client role grants (exact row access enforced by RLS policies)
GRANT SELECT ON public.categories, public.subcategories, public.keywords TO anon, authenticated;
GRANT INSERT, UPDATE, DELETE ON public.categories, public.subcategories, public.keywords TO authenticated;

GRANT SELECT ON public.trend_points, public.forecasts TO anon, authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.profiles, public.custom_items TO authenticated;
GRANT SELECT, INSERT, DELETE ON public.favourites TO authenticated;

GRANT SELECT ON public.fetch_runs TO authenticated;
REVOKE INSERT, UPDATE, DELETE ON public.fetch_runs FROM anon, authenticated;
REVOKE ALL ON public.login_attempts FROM anon, authenticated;
