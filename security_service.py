"""
Server-side security services for BeTrendy (Phase 4).

- 3-strike login lockout per (normalized_email, client_ip) for 15 minutes
  persisted in Supabase `login_attempts` (works across Gunicorn workers & restarts).
- DB-backed rate limiting for sign-up, password reset, and email-verification resend
  using namespaced buckets in `login_attempts` (no Redis required).
- Password strength policy & safe redirect validation.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import db_service

MAX_LOGIN_ATTEMPTS = 3
LOCKOUT_SECONDS = 15 * 60
ATTEMPT_WINDOW_SECONDS = 15 * 60

RATE_LIMITS: Dict[str, Tuple[int, int]] = {
    # bucket: (max_requests, window_seconds)
    "signup_ip": (5, 15 * 60),
    "signup_email": (3, 15 * 60),
    "reset_ip": (6, 15 * 60),
    "reset_email": (3, 15 * 60),
    "verify_email": (3, 15 * 60),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def get_client_ip(req) -> str:
    """
    Return the client IP address.
    Uses `remote_addr` (configured safely via Werkzeug ProxyFix in production
    only for trusted proxy hop count — never blindly trusting raw headers).
    """
    return (req.remote_addr or "unknown").strip()[:64]


def is_safe_redirect(target: Optional[str]) -> bool:
    """Allow only relative internal paths (blocks //evil.com, https://, backslashes)."""
    if not target or not isinstance(target, str):
        return False
    if "\\" in target or target.startswith("//"):
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc and target.startswith("/")


def validate_password_strength(password: str) -> Tuple[bool, int, List[str]]:
    """
    Validate password strength server-side.
    Returns (is_valid, score_0_to_4, missing_requirements).
    """
    pw = password or ""
    missing: List[str] = []
    score = 0

    if len(pw) >= 8:
        score += 1
    else:
        missing.append("At least 8 characters")

    if len(pw) > 128:
        missing.append("At most 128 characters")

    has_lower = bool(re.search(r"[a-z]", pw))
    has_upper = bool(re.search(r"[A-Z]", pw))
    has_digit = bool(re.search(r"\d", pw))
    has_symbol = bool(re.search(r"[^A-Za-z0-9]", pw))

    if has_lower and has_upper:
        score += 1
    else:
        missing.append("Both uppercase and lowercase letters")

    if has_digit:
        score += 1
    else:
        missing.append("At least one number")

    if has_symbol or len(pw) >= 12:
        score += 1
    else:
        missing.append("A symbol (or 12+ characters)")

    is_valid = len(missing) == 0
    return is_valid, min(4, score), missing


def _check_bucket(key: str, ip: str) -> Tuple[bool, int, Optional[str]]:
    row = db_service.get_login_attempt(key, ip)
    if not row:
        return False, 0, None
    locked_until = _parse_iso(row.get("locked_until"))
    now = _utcnow()
    if locked_until and locked_until > now:
        remaining = int((locked_until - now).total_seconds()) + 1
        return True, max(1, remaining), locked_until.isoformat()
    return False, 0, None


def _increment_bucket(key: str, ip: str, max_count: int, window_seconds: int, lock_seconds: int) -> Tuple[bool, int, Optional[str], int]:
    now = _utcnow()
    row = db_service.get_login_attempt(key, ip)
    failed_count = 0
    window_start = now

    if row:
        prev_window = _parse_iso(row.get("window_started_at"))
        prev_lock = _parse_iso(row.get("locked_until"))
        # If previous lock has expired or window passed, reset counter cleanly
        if (prev_lock and prev_lock <= now) or not prev_window or (now - prev_window).total_seconds() >= window_seconds:
            failed_count = 0
            window_start = now
        else:
            failed_count = int(row.get("failed_count") or 0)
            window_start = prev_window

    failed_count += 1
    locked_until_dt: Optional[datetime] = None
    remaining = 0
    is_locked = False

    if failed_count >= max_count:
        locked_until_dt = now + timedelta(seconds=lock_seconds)
        remaining = lock_seconds
        is_locked = True

    db_service.upsert_login_attempt({
        "email_normalized": key,
        "ip_address": ip,
        "failed_count": failed_count,
        "window_started_at": window_start.isoformat(),
        "locked_until": locked_until_dt.isoformat() if locked_until_dt else None,
        "last_attempt_at": now.isoformat(),
    })

    return is_locked, remaining, (locked_until_dt.isoformat() if locked_until_dt else None), failed_count


# --- LOGIN LOCKOUT (3 wrong passwords -> 15 min lock per email + IP) ---
def check_login_lockout(email: str, ip: str) -> Tuple[bool, int, Optional[str]]:
    return _check_bucket(email.strip().lower(), ip)


def record_failed_login(email: str, ip: str) -> Tuple[bool, int, Optional[str], int]:
    return _increment_bucket(
        key=email.strip().lower(),
        ip=ip,
        max_count=MAX_LOGIN_ATTEMPTS,
        window_seconds=ATTEMPT_WINDOW_SECONDS,
        lock_seconds=LOCKOUT_SECONDS,
    )


def clear_login_failures(email: str, ip: str) -> None:
    db_service.clear_login_attempt(email.strip().lower(), ip)


# --- GENERIC RATE LIMITING (SIGNUP / RESET / VERIFY RESEND) ---
def check_and_record_rate_limit(bucket: str, ip: str, email: Optional[str] = None) -> Tuple[bool, int]:
    """
    Increment rate-limit counter for `bucket`.
    Returns (is_limited: bool, retry_after_seconds: int).
    """
    max_req, window_s = RATE_LIMITS[bucket]
    key = f"__rl_{bucket}__:{email.strip().lower()}" if email else f"__rl_{bucket}__"
    locked, remaining, _ = _check_bucket(key, ip)
    if locked:
        return True, remaining
    newly_locked, lock_rem, _, count = _increment_bucket(key, ip, max_req + 1, window_s, window_s)
    if newly_locked or count > max_req:
        return True, lock_rem
    return False, 0
