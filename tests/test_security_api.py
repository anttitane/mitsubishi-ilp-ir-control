import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

os.environ["MITSUBISHI_ILP_SKIP_AUTO_APP"] = "1"

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

# Provide lightweight stub for pigpio when running unit tests off-Pi
if "pigpio" not in sys.modules:
    pigpio_stub = MagicMock()
    pigpio_stub.OUTPUT = 1
    sys.modules["pigpio"] = pigpio_stub

from fastapi.testclient import TestClient

from main import AirPumpController, create_app
from security import SESSION_COOKIE_NAME, SecurityManager, hash_password, verify_password
from sensors.temperature_sensor import TemperatureSensor


class FakeController(AirPumpController):
    def __init__(self):
        self.gpio_pin = 23
        self.temperature_sensor = TemperatureSensor(device_path="/nonexistent", enabled=False)
        self.controller = MagicMock()
        super().__init__(23, self.temperature_sensor)
        self.controller = MagicMock()

    def get_room_temperature(self):
        return 22.4


class TestSecurityAndApi(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.ui_auth_path = os.path.join(self.tmpdir.name, "ui_auth.json")
        self.initial_password = "InitialStrongPassword!123"
        self.api_token = "A" * 40
        self.session_secret = "S" * 40

        with open(self.ui_auth_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "password_hash": hash_password(self.initial_password),
                    "password_version": 1,
                    "updated_at": "2026-12-22T00:00:00+00:00",
                },
                f,
            )

        self.security = SecurityManager(
            api_token=self.api_token,
            session_secret=self.session_secret,
            ui_auth_file=self.ui_auth_path,
            session_ttl_seconds=3600,
            cookie_secure=False,  # TestClient uses http://testserver
            rate_limit_max_failures=3,
            rate_limit_window_seconds=60,
        )
        self.controller = FakeController()
        self.app = create_app(
            config_override={
                "debug": False,
                "gpio": {"pin": 23},
                "temperature_sensor": {"enabled": False, "display_in_ui": True},
                "ui": {"enabled": False},
                "cors": {"enabled": False},
            },
            security_override=self.security,
            controller_override=self.controller,
        )
        self.client = TestClient(self.app)
        self.csrf_headers = {"X-Requested-With": "fetch"}
        self.bearer_headers = {"Authorization": f"Bearer {self.api_token}"}

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_docs_disabled_by_default(self):
        self.assertEqual(self.client.get("/docs").status_code, 404)
        self.assertEqual(self.client.get("/openapi.json").status_code, 404)
        self.assertEqual(self.client.get("/redoc").status_code, 404)

    def test_health_and_security_headers(self):
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["status"], "healthy")
        self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.headers.get("X-Frame-Options"), "DENY")

    def test_unauthenticated_air_pump_endpoints_rejected(self):
        self.assertEqual(self.client.get("/air_pump/state/").status_code, 401)
        self.assertEqual(self.client.get("/air_pump/room_temperature/").status_code, 401)
        self.assertEqual(self.client.post("/air_pump/off/").status_code, 401)
        self.assertEqual(
            self.client.post("/air_pump/heat/", json={"temperature": 22}).status_code, 401
        )

    def test_bearer_token_access_and_control(self):
        res = self.client.get("/air_pump/state/", headers=self.bearer_headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("Cache-Control"), "no-store")

        res = self.client.post(
            "/air_pump/heat/",
            headers=self.bearer_headers,
            json={
                "temperature": 22,
                "fan_speed": "auto",
                "vertical_mode": "middle",
                "horizontal_mode": "middle",
            },
        )
        self.assertEqual(res.status_code, 200)
        self.controller.controller.send_command.assert_called_once()

        res = self.client.get("/air_pump/room_temperature/", headers=self.bearer_headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["details"]["temperature"], 22.4)

    def test_bearer_token_cannot_change_ui_password(self):
        res = self.client.post(
            "/auth/change_password",
            headers={**self.bearer_headers, **self.csrf_headers},
            json={
                "current_password": self.initial_password,
                "new_password": "AnotherStrongPassword!456",
            },
        )
        self.assertEqual(res.status_code, 403)

    def test_ui_login_csrf_logout_and_password_change_invalidates_other_sessions(self):
        # Initially unauthenticated
        res = self.client.get("/auth/status")
        self.assertFalse(res.json()["details"]["authenticated"])

        # Login requires CSRF header
        res = self.client.post("/auth/login", json={"password": self.initial_password})
        self.assertEqual(res.status_code, 403)

        # Browser A logs in
        browser_a = TestClient(self.app)
        res_a = browser_a.post(
            "/auth/login",
            headers=self.csrf_headers,
            json={"password": self.initial_password},
        )
        self.assertEqual(res_a.status_code, 200)
        self.assertIn(SESSION_COOKIE_NAME, browser_a.cookies)

        # Browser B logs in
        browser_b = TestClient(self.app)
        res_b = browser_b.post(
            "/auth/login",
            headers=self.csrf_headers,
            json={"password": self.initial_password},
        )
        self.assertEqual(res_b.status_code, 200)

        # Cookie-auth POST without X-Requested-With is blocked (CSRF defense)
        self.assertEqual(browser_a.post("/air_pump/off/").status_code, 403)

        # Cookie-auth POST with X-Requested-With succeeds
        self.assertEqual(
            browser_a.post("/air_pump/off/", headers=self.csrf_headers).status_code, 200
        )

        # Reject short new password
        res_short = browser_a.post(
            "/auth/change_password",
            headers=self.csrf_headers,
            json={"current_password": self.initial_password, "new_password": "short"},
        )
        self.assertEqual(res_short.status_code, 400)

        # Change password in Browser A
        new_pw = "UpdatedStrongPassword!789"
        res_chg = browser_a.post(
            "/auth/change_password",
            headers=self.csrf_headers,
            json={"current_password": self.initial_password, "new_password": new_pw},
        )
        self.assertEqual(res_chg.status_code, 200)

        # Browser A remains authenticated with refreshed cookie
        self.assertEqual(browser_a.get("/air_pump/state/").status_code, 200)

        # Browser B is immediately invalidated!
        self.assertEqual(browser_b.get("/air_pump/state/").status_code, 401)

        # Home Assistant Bearer token still works uninterrupted!
        self.assertEqual(
            self.client.get("/air_pump/state/", headers=self.bearer_headers).status_code, 200
        )

        # Old password fails, new password works
        browser_c = TestClient(self.app)
        self.assertEqual(
            browser_c.post(
                "/auth/login",
                headers=self.csrf_headers,
                json={"password": self.initial_password},
            ).status_code,
            401,
        )
        self.assertEqual(
            browser_c.post(
                "/auth/login",
                headers=self.csrf_headers,
                json={"password": new_pw},
            ).status_code,
            200,
        )

        # Logout revokes session
        self.assertEqual(
            browser_c.post("/auth/logout", headers=self.csrf_headers).status_code, 200
        )
        self.assertEqual(browser_c.get("/air_pump/state/").status_code, 401)

    def test_rate_limiting_blocks_brute_force(self):
        for _ in range(3):
            res = self.client.post(
                "/auth/login",
                headers=self.csrf_headers,
                json={"password": "wrong-password"},
            )
            self.assertEqual(res.status_code, 401)

        res_locked = self.client.post(
            "/auth/login",
            headers=self.csrf_headers,
            json={"password": self.initial_password},
        )
        self.assertEqual(res_locked.status_code, 429)
        self.assertIn("Retry-After", res_locked.headers)

    def test_scrypt_hash_roundtrip(self):
        h = hash_password("MySuperSecretPass123!")
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(verify_password("MySuperSecretPass123!", h))
        self.assertFalse(verify_password("wrong", h))

    def test_ir_sender_chunks_pulses_and_chains_repeats(self):
        from ir_sender.mitsubishi import Mitsubishi, ClimateMode
        import pigpio

        fake_pi = MagicMock()
        fake_pi.connected = True
        fake_pi.wave_create.side_effect = [0, 1, 2, 3, 4]
        fake_pi.wave_chain.return_value = 0
        fake_pi.wave_tx_busy.return_value = False
        pigpio.pi.return_value = fake_pi
        pigpio.pulse.side_effect = lambda on, off, delay: (on, off, delay)

        m = Mitsubishi(23)
        m.send_command(climate_mode=ClimateMode.Hot, temperature=22)

        # Mitsubishi 18-byte packet is ~5,300 pulses -> split into 4 chunks <= 1500
        self.assertGreaterEqual(fake_pi.wave_add_generic.call_count, 3)
        for call in fake_pi.wave_add_generic.call_args_list:
            chunk = call.args[0]
            self.assertLessEqual(len(chunk), 1500)

        # Repeated twice via DMA wave_chain loop markers [255, 0, ..., 255, 1, 2, 0]
        chain = fake_pi.wave_chain.call_args.args[0]
        self.assertEqual(chain[:2], [255, 0])
        self.assertEqual(chain[-4:], [255, 1, 2, 0])
        fake_pi.stop.assert_called_once()


if __name__ == "__main__":
    unittest.main()
