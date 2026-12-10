"""Critical-workflow tests for Sentinel-X (Bug 11 remediation).

Runs against an isolated temporary database. Uses only stdlib ``unittest``
plus FastAPI's ``TestClient`` (httpx is already a project dependency) so no
new packages are required; pytest can collect these classes too.

Run:  venv/Scripts/python.exe -m unittest discover -s tests -v
"""

import io
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

_TEST_DB = os.path.join(tempfile.mkdtemp(prefix="sentinelx_test_"), "test.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB}"
os.environ["JWT_SECRET_KEY"] = "t" * 64  # strong test-only secret
os.environ["DEBUG"] = "false"

from fastapi.testclient import TestClient  # noqa: E402

from backend.app import app  # noqa: E402
from backend.auth.security import create_access_token  # noqa: E402
from backend.database.database import SessionLocal, init_db  # noqa: E402

init_db()  # TestClient(app) does not run startup events without a context mgr
from backend.database import crud  # noqa: E402
from backend.events.event import SecurityEvent  # noqa: E402
from backend.events.debouncer import Debouncer  # noqa: E402
from backend.database.models import NotificationModel  # noqa: E402
import backend.telegram_bot.alert_sender as tg  # noqa: E402


def _png_bytes() -> bytes:
    """Smallest valid PNG (1x1 transparent)."""
    import base64

    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )


def _auth(username: str, password: str = "TestPass123!", role: str | None = None) -> dict:
    """Register (idempotent) + login; return an Authorization header dict."""
    client = TestClient(app)
    client.post(
        "/auth/register",
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": password,
        },
    )
    if role:
        db = SessionLocal()
        try:
            from backend.auth.models import UserModel, UserRole

            db.query(UserModel).filter(UserModel.username == username).update(
                {"role": UserRole.ADMIN if role == "admin" else UserRole.VIEWER}
            )
            db.commit()
        finally:
            db.close()
    r = client.post("/auth/login", data={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class AuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.user_h = _auth("auth_test")

    def test_missing_token_rejected(self):
        self.assertEqual(self.client.get("/api/events/").status_code, 401)

    def test_forged_placeholder_token_rejected(self):
        forged = create_access_token.__wrapped__ if False else None
        import jose.jwt as jwt

        token = jwt.encode(
            {"sub": "auth_test", "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
             "iat": datetime.now(timezone.utc), "iss": "sentinel-x"},
            "CHANGE_ME_IN_PRODUCTION",
            algorithm="HS256",
        )
        r = self.client.get("/api/events/", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 401)

    def test_expired_token_rejected(self):
        import jose.jwt as jwt
        from backend.config import settings

        token = jwt.encode(
            {"sub": "auth_test", "exp": datetime.now(timezone.utc) - timedelta(minutes=5),
             "iat": datetime.now(timezone.utc) - timedelta(minutes=10), "iss": "sentinel-x"},
            settings.JWT_SECRET_KEY,
            algorithm="HS256",
        )
        r = self.client.get("/api/events/", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 401)

    def test_valid_token_accepted(self):
        r = self.client.get("/auth/me", headers=self.user_h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["email"], "auth_test@example.com")

    def test_docs_gated_when_debug_off(self):
        self.assertEqual(self.client.get("/docs").status_code, 404)
        self.assertEqual(self.client.get("/openapi.json").status_code, 404)

    def test_health_is_public(self):
        self.assertEqual(self.client.get("/health").status_code, 200)


class MediaSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.user_h = _auth("media_test")

    def test_anonymous_uploads_listing_blocked(self):
        self.assertEqual(self.client.get("/uploads").status_code, 401)

    def test_anonymous_upload_blocked(self):
        r = self.client.post(
            "/upload", files={"file": ("x.png", _png_bytes(), "image/png")}
        )
        self.assertEqual(r.status_code, 401)

    def test_anonymous_media_and_webcam_blocked(self):
        self.assertEqual(self.client.get("/api/media/uploads/none.png").status_code, 401)
        self.assertEqual(self.client.get("/video_feed").status_code, 401)
        self.assertEqual(self.client.post("/stop_webcam").status_code, 401)

    def test_missing_media_returns_404(self):
        r = self.client.get("/api/media/uploads/does-not-exist.png", headers=self.user_h)
        self.assertEqual(r.status_code, 404)

    def test_media_path_traversal_blocked(self):
        r = self.client.get("/api/media/uploads/..%2F..%2F.env", headers=self.user_h)
        self.assertIn(r.status_code, (400, 404))


class UploadValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.user_h = _auth("upload_test")

    def test_valid_png_accepted(self):
        r = self.client.post(
            "/upload",
            files={"file": ("frame.png", _png_bytes(), "image/png")},
            headers=self.user_h,
        )
        self.assertEqual(r.status_code, 200)

    def test_fake_extension_rejected(self):
        r = self.client.post(
            "/upload",
            files={"file": ("malware.jpg", b"MZ\x90\x00exe-bytes-here", "image/jpeg")},
            headers=self.user_h,
        )
        self.assertEqual(r.status_code, 400)

    def test_corrupt_image_rejected(self):
        r = self.client.post(
            "/upload",
            files={"file": ("broken.png", b"\x89PNG broken-truncated", "image/png")},
            headers=self.user_h,
        )
        self.assertEqual(r.status_code, 400)

    def test_unsupported_extension_rejected(self):
        r = self.client.post(
            "/upload",
            files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
            headers=self.user_h,
        )
        self.assertEqual(r.status_code, 400)

    def test_empty_file_rejected(self):
        r = self.client.post(
            "/upload",
            files={"file": ("empty.jpg", b"", "image/jpeg")},
            headers=self.user_h,
        )
        self.assertEqual(r.status_code, 400)


class IncidentLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.user_h = _auth("lc_test")

    def setUp(self):
        """Fresh incident per test so alphabetical ordering cannot interfere."""
        db = SessionLocal()
        try:
            row = crud.create_event(
                db,
                SecurityEvent("weapon", 0.95, datetime.now(timezone.utc), "test-suite"),
            )
            self.event_id = row.id
        finally:
            db.close()

    def test_event_defaults(self):
        r = self.client.get("/api/events/?limit=200", headers=self.user_h)
        events = [e for e in r.json()["events"] if e["id"] == self.event_id]
        self.assertEqual(events[0]["status"], "new")
        self.assertEqual(events[0]["severity"], "critical")  # weapon -> critical

    def test_acknowledge_then_resolve(self):
        r = self.client.patch(
            f"/api/events/{self.event_id}/acknowledge", headers=self.user_h
        )
        self.assertEqual(r.json()["status"], "acknowledged")
        self.assertIsNotNone(r.json()["acknowledged_at"])
        r = self.client.patch(
            f"/api/events/{self.event_id}/resolve", headers=self.user_h
        )
        self.assertEqual(r.json()["status"], "resolved")
        self.assertIsNotNone(r.json()["resolved_at"])

    def test_transitions_idempotent(self):
        r = self.client.patch(
            f"/api/events/{self.event_id}/acknowledge", headers=self.user_h
        )
        self.assertIn(r.json()["status"], ("acknowledged", "resolved"))

    def test_missing_event_404(self):
        r = self.client.patch("/api/events/999999/acknowledge", headers=self.user_h)
        self.assertEqual(r.status_code, 404)

    def test_status_filter(self):
        r = self.client.get("/api/events/?status=resolved", headers=self.user_h)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(all(e["status"] == "resolved" for e in r.json()["events"]))


class NotificationLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.user_h = _auth("notif_test")
        db = SessionLocal()
        try:
            row = crud.create_event(
                db, SecurityEvent("fire", 0.9, datetime.now(timezone.utc), "notif-test")
            )
            cls.event_id = row.id
        finally:
            db.close()

    def _last_row(self):
        db = SessionLocal()
        try:
            return (
                db.query(NotificationModel)
                .filter(NotificationModel.event_id == self.event_id)
                .order_by(NotificationModel.id.desc())
                .first()
            )
        finally:
            db.close()

    def test_unconfigured_records_skipped(self):
        ev = SecurityEvent("fire", 0.9, datetime.now(timezone.utc), "s", event_id=self.event_id)
        tg.send_telegram_alert(ev)
        row = self._last_row()
        self.assertEqual(row.status, "skipped")

    def test_mocked_delivery_marks_sent(self):
        db = SessionLocal()
        db.query(NotificationModel).filter(
            NotificationModel.event_id == self.event_id
        ).delete()
        db.commit()
        db.close()
        ev = SecurityEvent("fire", 0.9, datetime.now(timezone.utc), "s", event_id=self.event_id)
        with patch.object(tg, "_is_configured", lambda: True), patch.object(
            tg, "_is_notification_enabled_for", lambda e: True
        ), patch.object(tg, "_send_text", lambda c: True), patch.object(
            tg, "_send_photo", lambda p, c: True
        ):
            tg.send_telegram_alert(ev)
            tg._send_queue.join()
        row = self._last_row()
        self.assertEqual(row.status, "sent")
        self.assertIsNotNone(row.sent_at)

    def test_failed_delivery_marks_failed(self):
        db = SessionLocal()
        db.query(NotificationModel).filter(
            NotificationModel.event_id == self.event_id
        ).delete()
        db.commit()
        db.close()
        ev = SecurityEvent("fire", 0.9, datetime.now(timezone.utc), "s", event_id=self.event_id)
        with patch.object(tg, "_is_configured", lambda: True), patch.object(
            tg, "_is_notification_enabled_for", lambda e: True
        ), patch.object(tg, "_send_text", lambda c: False), patch.object(
            tg, "_send_photo", lambda p, c: False
        ), patch.object(tg, "RETRY_DELAY_SECONDS", 0):
            tg.send_telegram_alert(ev)
            tg._send_queue.join()
        row = self._last_row()
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.attempts, 3)

    def test_notification_history_endpoint(self):
        r = self.client.get(
            f"/api/events/{self.event_id}/notifications", headers=self.user_h
        )
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(r.json()["total"], 1)


class DebouncerTests(unittest.TestCase):
    def test_cooldown_blocks_repeat(self):
        d = Debouncer(60)
        self.assertTrue(d.should_fire("cam1", "fire"))
        self.assertFalse(d.should_fire("cam1", "fire"))
        self.assertTrue(d.should_fire("cam2", "fire"))

    def test_map_bounded(self):
        d = Debouncer(1)
        for i in range(600):
            d.should_fire(f"src-{i}", "fire")
        time.sleep(1.1)
        d.should_fire("new-src", "fire")
        self.assertLessEqual(len(d._last_fired), 2)


class DetectorStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.admin_h = _auth("det_admin", role="admin")
        cls.user_h = _auth("det_user")

    def test_detectors_endpoint_admin_only(self):
        self.assertEqual(
            self.client.get("/api/detectors", headers=self.user_h).status_code, 403
        )
        r = self.client.get("/api/detectors", headers=self.admin_h)
        self.assertEqual(r.status_code, 200)
        self.assertIn("detectors", r.json())


if __name__ == "__main__":
    unittest.main()
