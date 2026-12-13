import io
import os
import unittest
from unittest.mock import patch

from api.admin import content, session, upload
from lib.admin_auth import (
    create_session_cookie,
    origin_is_allowed,
    read_session,
    require_session,
)


class FakeHandler:
    def __init__(self, body=b"", headers=None):
        self.headers = headers or {}
        self.rfile = io.BytesIO(body)
        self.response = None


def json_request(body):
    encoded = body.encode("utf-8")
    return FakeHandler(
        encoded,
        {
            "Content-Type": "application/json",
            "Content-Length": str(len(encoded)),
        },
    )


def capture_response(handler, status, payload, extra_headers=None):
    handler.response = (status, payload, extra_headers or {})


class AdminSecurityTests(unittest.TestCase):
    def test_signed_cookie_round_trip_and_tamper_rejection(self):
        user = {"email": "admin@example.test", "name": "Admin"}
        with patch.dict(os.environ, {"ADMIN_SESSION_SECRET": "test-secret-longer-than-thirty-two-characters"}):
            cookie = create_session_cookie(user)
            value = cookie.split(";", 1)[0]
            handler = FakeHandler(headers={"Cookie": value})
            self.assertEqual(read_session(handler)["email"], user["email"])

            tampered = FakeHandler(headers={"Cookie": value + "x"})
            self.assertIsNone(read_session(tampered))

    def test_origin_allowlist_requires_exact_origin(self):
        with patch.dict(os.environ, {"ADMIN_ALLOWED_ORIGINS": "https://portfolio.example"}):
            self.assertTrue(origin_is_allowed(FakeHandler(headers={
                "Origin": "https://portfolio.example",
            })))
            self.assertFalse(origin_is_allowed(FakeHandler(headers={
                "Origin": "https://portfolio.example.attacker.test",
            })))

    def test_existing_cookie_is_revoked_when_admin_allowlist_changes(self):
        secret = "test-secret-longer-than-thirty-two-characters"
        with patch.dict(os.environ, {
            "ADMIN_SESSION_SECRET": secret,
            "ADMIN_EMAIL": "new-admin@example.test",
        }):
            cookie = create_session_cookie({"email": "old-admin@example.test"})
            handler = FakeHandler(headers={
                "Cookie": cookie.split(";", 1)[0],
            })
            with patch("lib.admin_auth.send_json", side_effect=capture_response):
                self.assertIsNone(require_session(handler))

        self.assertEqual(handler.response[0], 401)

    def test_google_sign_in_issues_secure_cookie_only_for_allowlisted_user(self):
        claims = {
            "email": "admin@example.test",
            "email_verified": True,
            "name": "Admin",
        }
        environment = {
            "GOOGLE_CLIENT_ID": "client.apps.googleusercontent.com",
            "ADMIN_EMAIL": "admin@example.test",
            "ADMIN_SESSION_SECRET": "test-secret-longer-than-thirty-two-characters",
        }
        handler = json_request('{"credential":"google-id-token"}')
        with (
            patch.dict(os.environ, environment),
            patch.object(session, "require_origin", return_value=True),
            patch.object(session, "send_json", side_effect=capture_response),
            patch.object(session, "GoogleRequest"),
            patch.object(session.id_token, "verify_oauth2_token", return_value=claims),
        ):
            session.handler.do_POST(handler)

        status, payload, headers = handler.response
        self.assertEqual(status, 200)
        self.assertEqual(payload["user"]["email"], claims["email"])
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("Secure", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])

    def test_google_sign_in_rejects_non_allowlisted_account(self):
        environment = {
            "GOOGLE_CLIENT_ID": "client.apps.googleusercontent.com",
            "ADMIN_EMAIL": "admin@example.test",
            "ADMIN_SESSION_SECRET": "test-secret-longer-than-thirty-two-characters",
        }
        handler = json_request('{"credential":"google-id-token"}')
        with (
            patch.dict(os.environ, environment),
            patch.object(session, "require_origin", return_value=True),
            patch.object(session, "send_json", side_effect=capture_response),
            patch.object(session, "GoogleRequest"),
            patch.object(session.id_token, "verify_oauth2_token", return_value={
                "email": "other@example.test",
                "email_verified": True,
            }),
        ):
            session.handler.do_POST(handler)

        self.assertEqual(handler.response[0], 403)
        self.assertNotIn("Set-Cookie", handler.response[2])

    def test_content_endpoint_rejects_unlisted_collection_types(self):
        handler = json_request('{"action":"insert","collection":[],"row":{}}')
        with (
            patch.object(content, "require_origin", return_value=True),
            patch.object(content, "require_session", return_value={"email": "admin@example.test"}),
            patch.object(content, "send_json", side_effect=capture_response),
            patch.object(content, "_database_request") as database_request,
        ):
            content.handler.do_POST(handler)

        self.assertEqual(handler.response[0], 400)
        database_request.assert_not_called()

    def test_upload_endpoint_rejects_image_mime_extension_mismatch(self):
        handler = json_request(
            '{"bucket":"images","path":"images/photo.jpg","contentType":"image/png"}'
        )
        with (
            patch.object(upload, "require_origin", return_value=True),
            patch.object(upload, "require_session", return_value={"email": "admin@example.test"}),
            patch.object(upload, "send_json", side_effect=capture_response),
            patch.object(upload, "_signed_upload") as signed_upload,
        ):
            upload.handler.do_POST(handler)

        self.assertEqual(handler.response[0], 400)
        signed_upload.assert_not_called()


if __name__ == "__main__":
    unittest.main()
