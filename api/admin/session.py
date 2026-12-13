import os
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse

from google.auth import exceptions as google_auth_exceptions
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token

from lib.admin_auth import (
    ApiError,
    clear_session_cookie,
    create_session_cookie,
    read_json_body,
    require_origin,
    require_session,
    send_json,
)


def _safe_picture(value):
    if not isinstance(value, str):
        return None
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    if parsed.hostname != "googleusercontent.com" and not parsed.hostname.endswith(
        ".googleusercontent.com"
    ):
        return None
    return value


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        user = require_session(self)
        if not user:
            return
        send_json(self, 200, {"user": user})

    def do_POST(self):
        if not require_origin(self):
            return
        try:
            body = read_json_body(self, max_bytes=16_384)
            credential = body.get("credential")
            if (
                not isinstance(credential, str)
                or not credential
                or len(credential) > 12_000
            ):
                raise ApiError(400, "A valid Google credential is required.")

            client_id = os.environ.get("GOOGLE_CLIENT_ID", "")
            allowed_email = os.environ.get("ADMIN_EMAIL", "").strip().casefold()
            if not client_id or not allowed_email:
                raise RuntimeError("Google admin authentication is not configured.")

            try:
                claims = id_token.verify_oauth2_token(
                    credential,
                    GoogleRequest(),
                    audience=client_id,
                )
            except ValueError:
                send_json(self, 401, {"error": "Google sign-in could not be verified."})
                return
            except google_auth_exceptions.GoogleAuthError:
                send_json(
                    self,
                    503,
                    {"error": "Google verification is temporarily unavailable."},
                )
                return

            email = claims.get("email", "")
            if (
                not isinstance(email, str)
                or email.casefold() != allowed_email
                or claims.get("email_verified") is not True
            ):
                send_json(self, 403, {"error": "This Google account is not authorized."})
                return

            user = {
                "email": email,
                "name": claims.get("name") if isinstance(claims.get("name"), str) else email,
                "picture": _safe_picture(claims.get("picture")),
            }
            send_json(
                self,
                200,
                {"user": user},
                {"Set-Cookie": create_session_cookie(user)},
            )
        except ApiError as error:
            send_json(self, error.status, {"error": str(error)})
        except RuntimeError:
            send_json(self, 500, {"error": "Admin authentication is not configured."})

    def do_DELETE(self):
        if not require_origin(self):
            return
        send_json(self, 200, {"ok": True}, {"Set-Cookie": clear_session_cookie()})

    def log_message(self, format, *args):
        return
