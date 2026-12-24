import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

CI_NO_STUBS = os.environ.get("CI_NO_STUBS") == "1"

try:
    import httpx
    from fastapi.testclient import TestClient
    import main as nexus_main
    _DEPS_AVAILABLE = True
    _IMPORT_ERR = None
except ImportError as exc:
    if CI_NO_STUBS:
        raise
    _DEPS_AVAILABLE = False
    _IMPORT_ERR = exc


@unittest.skipUnless(_DEPS_AVAILABLE, f"Real dependencies unavailable locally: {_IMPORT_ERR}")
class TestNexusBrainIntegration(unittest.TestCase):
    def setUp(self):
        nexus_main._rate_buckets.clear()

    def _with_mock_client(self, handler):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def test_health_minimal_and_security_headers(self):
        with TestClient(nexus_main.app) as client:
            resp = client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"status": "ok"})
        self.assertNotIn("api_key_set", resp.json())
        self.assertNotIn("model", resp.json())
        self.assertEqual(resp.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(resp.headers.get("x-frame-options"), "DENY")

    def test_auth_validation_success_sanitized_error_and_rate_limit(self):
        with mock.patch.dict(os.environ, {}, clear=True), TestClient(nexus_main.app) as client:
            r_unset = client.post("/nexus", json={"player": "Steve", "message": "hi"})
        self.assertEqual(r_unset.status_code, 503)

        env = {"NEXUS_API_KEY": "nexus-test-key", "AI_API_KEY": "ai-test-secret"}
        with mock.patch.dict(os.environ, env, clear=True), TestClient(nexus_main.app) as client:
            r_missing = client.post("/nexus", json={"player": "Steve", "message": "hi"})
            r_wrong = client.post(
                "/nexus",
                json={"player": "Steve", "message": "hi"},
                headers={"X-Nexus-Key": "wrong"},
            )
            r_empty_player = client.post(
                "/nexus",
                json={"player": "", "message": "hi"},
                headers={"X-Nexus-Key": "nexus-test-key"},
            )
            r_long_msg = client.post(
                "/nexus",
                json={"player": "Steve", "message": "x" * 501},
                headers={"X-Nexus-Key": "nexus-test-key"},
            )
            self.assertEqual(r_missing.status_code, 401)
            self.assertEqual(r_wrong.status_code, 401)
            self.assertEqual(r_empty_player.status_code, 422)
            self.assertEqual(r_long_msg.status_code, 422)

            orig_client = nexus_main.app.state.http_client
            nexus_main.app.state.http_client = self._with_mock_client(
                lambda _req: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "Hello Steve!"}}]},
                )
            )
            try:
                r_ok = client.post(
                    "/nexus",
                    json={"player": "Steve", "message": "hi"},
                    headers={"X-Nexus-Key": "nexus-test-key"},
                )
                self.assertEqual(r_ok.status_code, 200)
                self.assertEqual(r_ok.text, "Hello Steve!")

                # 19 more requests fill the 20/min bucket; 21st returns 429
                for _ in range(19):
                    r_more = client.post(
                        "/nexus",
                        json={"player": "Steve", "message": "hi"},
                        headers={"X-Nexus-Key": "nexus-test-key"},
                    )
                    self.assertEqual(r_more.status_code, 200)
                r_429 = client.post(
                    "/nexus",
                    json={"player": "Steve", "message": "hi"},
                    headers={"X-Nexus-Key": "nexus-test-key"},
                )
                self.assertEqual(r_429.status_code, 429)
            finally:
                nexus_main.app.state.http_client = orig_client

            nexus_main._rate_buckets.clear()
            orig_client = nexus_main.app.state.http_client
            nexus_main.app.state.http_client = self._with_mock_client(
                lambda _req: httpx.Response(
                    401,
                    json={
                        "error": {
                            "type": "auth_error",
                            "code": "invalid_api_key",
                            "message": "LEAKED_UPSTREAM_SECRET",
                        }
                    },
                )
            )
            try:
                with self.assertLogs("nexus-brain", level="ERROR") as log_ctx:
                    r_502 = client.post(
                        "/nexus",
                        json={"player": "Steve", "message": "hi"},
                        headers={"X-Nexus-Key": "nexus-test-key"},
                    )
                self.assertEqual(r_502.status_code, 502)
                self.assertEqual(r_502.text, "Upstream AI error")
                self.assertNotIn("LEAKED_UPSTREAM_SECRET", r_502.text)
                joined = "\n".join(log_ctx.output)
                self.assertNotIn("LEAKED_UPSTREAM_SECRET", joined)
                self.assertIn("auth_error", joined)
                self.assertIn("invalid_api_key", joined)
            finally:
                nexus_main.app.state.http_client = orig_client


if __name__ == "__main__":
    unittest.main()
