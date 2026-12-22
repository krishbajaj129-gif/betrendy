# Supabase Database Migrations

Run these SQL files in order in your **Supabase Dashboard -> SQL Editor** (or via Supabase CLI `supabase db push`):

1. `001_initial_schema.sql` — Creates all 10 tables (`profiles`, `categories`, `subcategories`, `keywords`, `trend_points`, `forecasts`, `favourites`, `custom_items`, `login_attempts`, `fetch_runs`), constraints, indexes, `updated_at` triggers, and the `auth.users` -> `profiles` sync triggers.
2. `002_rls_policies.sql` — Enables Row Level Security (RLS) on every table, defines `public.is_admin()`, applies public-read/owner-scoped/admin-write policies, and locks `login_attempts` down strictly to the server-side `service_role` key.

## Verifying RLS in Supabase SQL Editor

```sql
SELECT tablename, rowsecurity
FROM pg_tables
WHERE schemaname = 'public'
ORDER BY tablename;
```

Every table should show `rowsecurity = true`.

## Promoting Your Own Account to Admin

After signing up through the app:

```sql
UPDATE public.profiles
SET role = 'admin'
WHERE email = 'your-email@example.com';
```

## Notes

- Never expose `SUPABASE_SERVICE_ROLE_KEY` to browsers, templates, or client JS.
- The `003_seed_taxonomy.sql` file (full Men/Women category & sub-type hierarchy) is added in **Phase 3**.
