"""Google OAuth2 authentication and signed session middleware for FORGE Dashboard."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import httpx
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SESSION_COOKIE_NAME = "forge_session"
STATE_COOKIE_NAME = "forge_oauth_state"
SESSION_TTL_SECONDS = 7 * 24 * 3600
STATE_TTL_SECONDS = 10 * 60

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

_CACHED_SECRET: Optional[bytes] = None


def is_google_auth_enabled() -> bool:
    """Return True when both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are configured."""
    return bool(
        os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        and os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    )


def _get_session_secret() -> bytes:
    global _CACHED_SECRET
    env_secret = os.environ.get("SESSION_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    if _CACHED_SECRET is not None:
        return _CACHED_SECRET

    secret_file = DATA_DIR / ".session_secret"
    if secret_file.exists():
        raw = secret_file.read_text(encoding="utf-8").strip()
        if raw:
            _CACHED_SECRET = raw.encode("utf-8")
            return _CACHED_SECRET

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    generated = secrets.token_urlsafe(48)
    secret_file.write_text(generated, encoding="utf-8")
    try:
        os.chmod(secret_file, 0o600)
    except OSError:
        pass
    _CACHED_SECRET = generated.encode("utf-8")
    return _CACHED_SECRET


def _sign_payload(payload: Dict[str, Any], ttl_seconds: int) -> str:
    data = dict(payload)
    data["exp"] = int(time.time()) + ttl_seconds
    raw = json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_get_session_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token or "." not in token:
        return None
    try:
        b64, sig = token.rsplit(".", 1)
        expected = hmac.new(_get_session_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(payload, dict):
            return None
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def get_session_user(request: Request) -> Optional[Dict[str, Any]]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = _verify_token(token)
    if not payload or not payload.get("email"):
        return None
    return {
        "email": payload["email"],
        "name": payload.get("name") or payload["email"],
        "picture": payload.get("picture") or "",
    }


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if proto:
        return proto == "https"
    return request.url.scheme == "https"


def _resolve_base_url(request: Request) -> str:
    configured = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if configured:
        return configured
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or request.url.scheme
    host = (
        request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        or request.headers.get("host", "").strip()
        or request.url.netloc
    )
    return f"{proto}://{host}".rstrip("/")


def _is_email_allowed(email: str) -> bool:
    allowed_raw = os.environ.get("GOOGLE_ALLOWED_EMAILS", "").strip()
    if allowed_raw:
        allowed = {e.strip().lower() for e in allowed_raw.split(",") if e.strip()}
        return email.strip().lower() in allowed
    return os.environ.get("GOOGLE_ALLOW_ANY", "").strip().lower() in {"1", "true", "yes"}


class GoogleAuthMiddleware(BaseHTTPMiddleware):
    """Require a valid Google OAuth session cookie on /api/* when Google Auth is enabled."""

    async def dispatch(self, request: Request, call_next):
        if not is_google_auth_enabled():
            return await call_next(request)

        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)

        if path == "/api/health" or path.startswith("/api/auth/"):
            return await call_next(request)

        if get_session_user(request) is None:
            return JSONResponse({"error": "Authentication required"}, status_code=401)

        return await call_next(request)


def build_auth_routes() -> List[Route]:
    async def auth_status(request: Request) -> Response:
        enabled = is_google_auth_enabled()
        if not enabled:
            return JSONResponse({"enabled": False, "authenticated": True, "user": None})
        user = get_session_user(request)
        return JSONResponse({"enabled": True, "authenticated": user is not None, "user": user})

    async def google_login(request: Request) -> Response:
        if not is_google_auth_enabled():
            return JSONResponse({"error": "Google OAuth is not configured"}, status_code=400)

        state = secrets.token_urlsafe(24)
        redirect_uri = f"{_resolve_base_url(request)}/api/auth/google/callback"
        params = urlencode(
            {
                "client_id": os.environ["GOOGLE_CLIENT_ID"].strip(),
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "prompt": "select_account",
            }
        )
        resp = RedirectResponse(f"{GOOGLE_AUTH_URL}?{params}", status_code=302)
        resp.set_cookie(
            STATE_COOKIE_NAME,
            _sign_payload({"state": state}, STATE_TTL_SECONDS),
            max_age=STATE_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/",
        )
        return resp

    async def google_callback(request: Request) -> Response:
        if not is_google_auth_enabled():
            return RedirectResponse("/?auth_error=not_configured", status_code=302)

        error = request.query_params.get("error")
        if error:
            return RedirectResponse(f"/?{urlencode({'auth_error': error})}", status_code=302)

        code = request.query_params.get("code", "")
        state = request.query_params.get("state", "")
        state_payload = _verify_token(request.cookies.get(STATE_COOKIE_NAME))
        if not code or not state or not state_payload or not hmac.compare_digest(
            str(state_payload.get("state", "")), state
        ):
            return RedirectResponse("/?auth_error=invalid_state", status_code=302)

        redirect_uri = f"{_resolve_base_url(request)}/api/auth/google/callback"
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                token_res = await client.post(
                    GOOGLE_TOKEN_URL,
                    data={
                        "code": code,
                        "client_id": os.environ["GOOGLE_CLIENT_ID"].strip(),
                        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"].strip(),
                        "redirect_uri": redirect_uri,
                        "grant_type": "authorization_code",
                    },
                )
                token_res.raise_for_status()
                access_token = token_res.json().get("access_token")
                if not access_token:
                    return RedirectResponse("/?auth_error=missing_token", status_code=302)

                info_res = await client.get(
                    GOOGLE_USERINFO_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                info_res.raise_for_status()
                userinfo = info_res.json()
        except Exception:
            return RedirectResponse("/?auth_error=oauth_exchange_failed", status_code=302)

        email = str(userinfo.get("email") or "").strip()
        if not email or not userinfo.get("email_verified"):
            return RedirectResponse("/?auth_error=email_not_verified", status_code=302)

        if not _is_email_allowed(email):
            return RedirectResponse("/?auth_error=unauthorized_email", status_code=302)

        session_token = _sign_payload(
            {
                "email": email,
                "name": str(userinfo.get("name") or email),
                "picture": str(userinfo.get("picture") or ""),
            },
            SESSION_TTL_SECONDS,
        )
        resp = RedirectResponse("/", status_code=302)
        resp.delete_cookie(STATE_COOKIE_NAME, path="/")
        resp.set_cookie(
            SESSION_COOKIE_NAME,
            session_token,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/",
        )
        return resp

    async def auth_logout(request: Request) -> Response:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    return [
        Route("/api/auth/status", auth_status, methods=["GET"]),
        Route("/api/auth/google/login", google_login, methods=["GET"]),
        Route("/api/auth/google/callback", google_callback, methods=["GET"]),
        Route("/api/auth/logout", auth_logout, methods=["POST"]),
    ]
