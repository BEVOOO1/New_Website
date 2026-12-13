import base64
import hashlib
import hmac
import json
import os
import time
from http.cookies import CookieError, SimpleCookie


COOKIE_NAME = "__Host-bavly_admin"
SESSION_TTL_SECONDS = 8 * 60 * 60
MAX_JSON_BYTES = 4_000_000


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def send_json(handler, status, payload, extra_headers=None):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Vary", "Cookie")
    for name, value in (extra_headers or {}).items():
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(body)


def read_json_body(handler, max_bytes=MAX_JSON_BYTES):
    content_type = handler.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise ApiError(415, "Content-Type must be application/json.")

    raw_length = handler.headers.get("Content-Length")
    try:
        length = int(raw_length)
    except (TypeError, ValueError):
        raise ApiError(400, "A valid Content-Length is required.")
    if length <= 0:
        raise ApiError(400, "Request body is required.")
    if length > max_bytes:
        raise ApiError(413, "Request body is too large.")

    try:
        body = json.loads(handler.rfile.read(length))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "Request body must be valid JSON.")
    if not isinstance(body, dict):
        raise ApiError(400, "Request body must be a JSON object.")
    return body


def origin_is_allowed(handler):
    origin = handler.headers.get("Origin")
    allowed = {
        value.strip().rstrip("/")
        for value in os.environ.get("ADMIN_ALLOWED_ORIGINS", "").split(",")
        if value.strip()
    }
    return bool(origin and allowed and origin.rstrip("/") in allowed)


def _session_secret():
    secret = os.environ.get("ADMIN_SESSION_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("ADMIN_SESSION_SECRET must contain at least 32 characters.")
    return secret.encode("utf-8")


def create_session_cookie(user):
    expires_at = int(time.time()) + SESSION_TTL_SECONDS
    session = {
        "email": user["email"],
        "name": user.get("name") or user["email"],
        "picture": user.get("picture"),
        "exp": expires_at,
    }
    payload = base64.urlsafe_b64encode(
        json.dumps(session, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=")
    signature = hmac.new(_session_secret(), payload, hashlib.sha256).digest()
    encoded_signature = base64.urlsafe_b64encode(signature).rstrip(b"=")
    value = payload.decode("ascii") + "." + encoded_signature.decode("ascii")
    return (
        f"{COOKIE_NAME}={value}; Path=/; Max-Age={SESSION_TTL_SECONDS}; "
        "HttpOnly; Secure; SameSite=Strict"
    )


def clear_session_cookie():
    return (
        f"{COOKIE_NAME}=; Path=/; Max-Age=0; "
        "HttpOnly; Secure; SameSite=Strict"
    )


def read_session(handler):
    cookie_header = handler.headers.get("Cookie", "")
    cookies = SimpleCookie()
    try:
        cookies.load(cookie_header)
    except CookieError:
        return None
    morsel = cookies.get(COOKIE_NAME)
    if not morsel:
        return None

    try:
        payload_part, signature_part = morsel.value.split(".", 1)
        payload = payload_part.encode("ascii")
        signature = base64.urlsafe_b64decode(
            signature_part + "=" * (-len(signature_part) % 4)
        )
        expected = hmac.new(_session_secret(), payload, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return None
        decoded = base64.urlsafe_b64decode(payload_part + "=" * (-len(payload_part) % 4))
        session = json.loads(decoded)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError, RuntimeError):
        return None

    if not isinstance(session, dict) or session.get("exp", 0) <= int(time.time()):
        return None
    if not isinstance(session.get("email"), str):
        return None
    return {
        "email": session["email"],
        "name": session.get("name") or session["email"],
        "picture": session.get("picture"),
    }


def require_origin(handler):
    if not origin_is_allowed(handler):
        send_json(handler, 403, {"error": "Request origin is not allowed."})
        return False
    return True


def require_session(handler):
    user = read_session(handler)
    allowed_email = os.environ.get("ADMIN_EMAIL", "").strip().casefold()
    if not user or not allowed_email or user["email"].casefold() != allowed_email:
        send_json(handler, 401, {"error": "Admin sign-in is required."})
        return None
    return user
