"""
Supabase client factory for BeTrendy.

Separation of privilege:
- `get_anon_client()`            -> uses SUPABASE_ANON_KEY (RLS enforced as anon)
- `get_user_client(token)`       -> attaches user JWT (RLS enforced as auth.uid())
- `get_service_client()`         -> SERVER-ONLY client using SUPABASE_SERVICE_ROLE_KEY
                                    for background jobs, lockout tracking, and admin tasks.

The service role key is NEVER exported to templates, static assets, or API responses.
"""
from typing import Optional
from config import Config


class SupabaseNotConfiguredError(RuntimeError):
    """Raised when required Supabase environment variables are missing."""


def _import_create_client():
    try:
        from supabase import create_client
        return create_client
    except ImportError as exc:
        raise RuntimeError(
            "The 'supabase' Python package is not installed. "
            "Run: pip install -r requirements.txt"
        ) from exc


def get_anon_client():
    """Return a Supabase client scoped to the public anon key (RLS enforced)."""
    if not Config.supabase_configured():
        raise SupabaseNotConfiguredError(
            "SUPABASE_URL and SUPABASE_ANON_KEY must be set in your .env file."
        )
    create_client = _import_create_client()
    return create_client(Config.SUPABASE_URL, Config.SUPABASE_ANON_KEY)


def get_user_client(access_token: str):
    """Return a Supabase client authenticated with the logged-in user's JWT (RLS enforced)."""
    if not access_token:
        raise ValueError("access_token is required to create a user-scoped Supabase client.")
    client = get_anon_client()
    client.postgrest.auth(access_token)
    return client


def get_service_client():
    """
    Return a privileged Supabase client using the SERVER-ONLY service role key.
    Use strictly for:
      - login_attempts lockout reads/writes
      - fetch_runs and background trend/forecast ingestion jobs
      - server-side account deletion / admin operations
    """
    if not Config.service_role_configured():
        raise SupabaseNotConfiguredError(
            "SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set in your .env file."
        )
    create_client = _import_create_client()
    return create_client(Config.SUPABASE_URL, Config.SUPABASE_SERVICE_ROLE_KEY)


def verify_user_token(access_token: Optional[str]):
    """Validate a Supabase Auth access JWT server-side and return the Auth user object or None."""
    if not access_token:
        return None
    try:
        client = get_anon_client()
        response = client.auth.get_user(access_token)
        return getattr(response, "user", None)
    except Exception:
        return None
