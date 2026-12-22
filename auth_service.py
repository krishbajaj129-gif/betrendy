"""
Supabase Auth helper and Flask session management for BeTrendy (Phase 4).
All password authentication runs server-side through Flask -> Supabase Auth.
No passwords are ever stored or hashed in our own database.
"""
from dataclasses import dataclass
from functools import wraps
from typing import Optional
from flask import session, redirect, url_for, request, jsonify, flash
from supabase_client import get_anon_client, get_service_client, SupabaseNotConfiguredError
import db_service

SESSION_KEYS = (
    "sb_access_token",
    "sb_refresh_token",
    "sb_user_id",
    "sb_email",
    "sb_display_name",
    "sb_role",
    "sb_email_verified",
    "recovery_access_token",
    "recovery_refresh_token",
    "oauth_state",
)


@dataclass
class CurrentUser:
    is_authenticated: bool = False
    id: Optional[str] = None
    email: Optional[str] = None
    display_name: Optional[str] = None
    role: str = "user"
    email_verified: bool = False

    @property
    def username(self) -> str:
        if self.display_name:
            return self.display_name
        if self.email:
            return self.email.split("@", 1)[0]
        return ""

    @property
    def is_admin(self) -> bool:
        return self.is_authenticated and self.role == "admin"


def get_current_user() -> CurrentUser:
    user_id = session.get("sb_user_id")
    access_token = session.get("sb_access_token")
    if not user_id or not access_token:
        return CurrentUser(is_authenticated=False)
    return CurrentUser(
        is_authenticated=True,
        id=user_id,
        email=session.get("sb_email"),
        display_name=session.get("sb_display_name"),
        role=session.get("sb_role", "user"),
        email_verified=bool(session.get("sb_email_verified", False)),
    )


def get_access_token() -> Optional[str]:
    return session.get("sb_access_token")


def clear_auth_session() -> None:
    for key in SESSION_KEYS:
        session.pop(key, None)


def store_auth_session(auth_session, auth_user, profile: Optional[dict] = None) -> None:
    email = getattr(auth_user, "email", "") or ""
    display_name = None
    role = "user"
    email_verified = bool(getattr(auth_user, "email_confirmed_at", None))
    if profile:
        display_name = profile.get("display_name")
        role = profile.get("role", "user")
        if profile.get("email_verified") is not None:
            email_verified = bool(profile["email_verified"])
    if not display_name:
        meta = getattr(auth_user, "user_metadata", None) or {}
        display_name = meta.get("display_name") or meta.get("full_name") or email.split("@", 1)[0]

    session.clear()
    session["sb_access_token"] = auth_session.access_token
    session["sb_refresh_token"] = auth_session.refresh_token
    session["sb_user_id"] = str(auth_user.id)
    session["sb_email"] = email.lower()
    session["sb_display_name"] = display_name
    session["sb_role"] = role
    session["sb_email_verified"] = email_verified


def login_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if not user.is_authenticated:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({
                    "error": "Please log in to continue.",
                    "requires_login": True,
                    "login_url": url_for("login"),
                }), 401
            flash("Please log in to access this page.", "info")
            return redirect(url_for("login", next=request.path))
        return view_func(*args, **kwargs)
    return wrapped


def sign_up_user(email: str, password: str, display_name: str, email_redirect_to: Optional[str] = None):
    client = get_anon_client()
    options = {"data": {"display_name": display_name.strip()[:80]}}
    if email_redirect_to:
        options["email_redirect_to"] = email_redirect_to
    return client.auth.sign_up({
        "email": email.strip().lower(),
        "password": password,
        "options": options,
    })


def sign_in_user(email: str, password: str):
    client = get_anon_client()
    response = client.auth.sign_in_with_password({
        "email": email.strip().lower(),
        "password": password,
    })
    auth_session = getattr(response, "session", None)
    auth_user = getattr(response, "user", None)
    profile = None
    if auth_session and auth_user:
        try:
            profile = db_service.get_profile(str(auth_user.id), auth_session.access_token)
        except Exception:
            profile = None
    return auth_session, auth_user, profile


def sign_out_user(access_token: Optional[str]) -> None:
    if access_token:
        try:
            client = get_anon_client()
            client.auth.sign_out()
        except (SupabaseNotConfiguredError, Exception):
            pass
    clear_auth_session()


def send_password_reset(email: str, redirect_to: str) -> None:
    """Trigger Supabase password recovery email."""
    client = get_anon_client()
    client.auth.reset_password_for_email(
        email.strip().lower(),
        options={"redirect_to": redirect_to},
    )


def resend_verification_email(email: str, redirect_to: str) -> None:
    """Resend Supabase signup verification email."""
    client = get_anon_client()
    client.auth.resend({
        "type": "signup",
        "email": email.strip().lower(),
        "options": {"email_redirect_to": redirect_to},
    })


def get_google_oauth_url(redirect_to: str) -> str:
    """Return Supabase Google OAuth authorization URL."""
    client = get_anon_client()
    resp = client.auth.sign_in_with_oauth({
        "provider": "google",
        "options": {"redirect_to": redirect_to},
    })
    url = getattr(resp, "url", None)
    if not url:
        raise RuntimeError("Could not start Google sign-in.")
    return url


def exchange_code_for_session(auth_code: str):
    """Exchange OAuth / email confirmation / recovery auth code for a Supabase session."""
    client = get_anon_client()
    resp = client.auth.exchange_code_for_session({"auth_code": auth_code})
    auth_session = getattr(resp, "session", None)
    auth_user = getattr(resp, "user", None)
    profile = None
    if auth_session and auth_user:
        try:
            profile = db_service.get_profile(str(auth_user.id), auth_session.access_token)
        except Exception:
            profile = None
    return auth_session, auth_user, profile


def update_user_password(access_token: str, refresh_token: str, new_password: str):
    """Update the password for an authenticated or recovery Supabase session."""
    client = get_anon_client()
    client.auth.set_session(access_token, refresh_token)
    return client.auth.update_user({"password": new_password})


def delete_user_account(user_id: str) -> None:
    """Permanently delete a user via server-only service role key (cascades profile/data)."""
    srv = get_service_client()
    srv.auth.admin.delete_user(user_id)
