import asyncio
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _install_stubs():
    if "fastapi" not in sys.modules:
        fastapi = types.ModuleType("fastapi")

        class HTTPException(Exception):
            def __init__(self, status_code: int, detail: str = ""):
                super().__init__(detail)
                self.status_code = status_code
                self.detail = detail

        class FastAPI:
            def __init__(self, *args, **kwargs):
                self.lifespan = kwargs.get("lifespan")
                self.state = types.SimpleNamespace()
                self.middlewares = []
                self.routes = []

            def middleware(self, kind):
                def dec(fn):
                    self.middlewares.append((kind, fn))
                    return fn
                return dec

            def get(self, path, **kwargs):
                def dec(fn):
                    self.routes.append(("GET", path, fn))
                    return fn
                return dec

            def post(self, path, **kwargs):
                def dec(fn):
                    self.routes.append(("POST", path, fn))
                    return fn
                return dec

        class Request:
            pass

        fastapi.FastAPI = FastAPI
        fastapi.HTTPException = HTTPException
        fastapi.Request = Request
        sys.modules["fastapi"] = fastapi

        responses = types.ModuleType("fastapi.responses")

        class PlainTextResponse:
            def __init__(self, content="", status_code=200):
                self.body = content.encode("utf-8") if isinstance(content, str) else content
                self.status_code = status_code

        responses.PlainTextResponse = PlainTextResponse
        sys.modules["fastapi.responses"] = responses

    if "httpx" not in sys.modules:
        httpx = types.ModuleType("httpx")

        class AsyncClient:
            def __init__(self, *args, **kwargs):
                self.closed = False

            async def aclose(self):
                self.closed = True

        httpx.AsyncClient = AsyncClient
        sys.modules["httpx"] = httpx


if os.environ.get("CI_NO_STUBS") != "1":
    _install_stubs()
from fastapi import HTTPException
from pydantic import ValidationError
import main as nexus_main


class FakeRequest:
    def __init__(self, headers=None, client_host="127.0.0.1", http_client=None):
        self.headers = headers or {}
        self.client = types.SimpleNamespace(host=client_host)
        self.app = types.SimpleNamespace(state=types.SimpleNamespace(http_client=http_client))


class TestNexusBrainSecurity(unittest.TestCase):
    def setUp(self):
        nexus_main._rate_buckets.clear()

    def test_verify_nexus_key_fails_closed_and_validates(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(HTTPException) as ctx:
                nexus_main._verify_nexus_key("anything")
            self.assertEqual(ctx.exception.status_code, 503)

        with mock.patch.dict(os.environ, {"NEXUS_API_KEY": "nexus-secret-123"}, clear=True):
            with self.assertRaises(HTTPException) as ctx:
                nexus_main._verify_nexus_key("")
            self.assertEqual(ctx.exception.status_code, 401)
            with self.assertRaises(HTTPException) as ctx:
                nexus_main._verify_nexus_key("wrong")
            self.assertEqual(ctx.exception.status_code, 401)
            nexus_main._verify_nexus_key("nexus-secret-123")

    def test_chat_request_bounds(self):
        req = nexus_main.ChatRequest(player="Steve", message="Hello NEXUS")
        self.assertEqual(req.player, "Steve")

        with self.assertRaises(ValidationError):
            nexus_main.ChatRequest(player="", message="hi")
        with self.assertRaises(ValidationError):
            nexus_main.ChatRequest(player="a" * 33, message="hi")
        with self.assertRaises(ValidationError):
            nexus_main.ChatRequest(player="Steve", message="")
        with self.assertRaises(ValidationError):
            nexus_main.ChatRequest(player="Steve", message="m" * 501)

    def test_health_is_minimal(self):
        res = asyncio.run(nexus_main.health())
        self.assertEqual(res, {"status": "ok"})
        self.assertNotIn("api_key_set", res)
        self.assertNotIn("model", res)

    def test_rate_limit_returns_429(self):
        class FakeResp:
            status_code = 200
            text = "ok"

            def json(self):
                return {"choices": [{"message": {"content": "hi"}}]}

        class FakeClient:
            async def post(self, *args, **kwargs):
                return FakeResp()

        env = {"NEXUS_API_KEY": "k1", "AI_API_KEY": "ai-k1"}
        with mock.patch.dict(os.environ, env, clear=True):
            req_body = nexus_main.ChatRequest(player="Alex", message="hey")
            for _ in range(20):
                resp = asyncio.run(
                    nexus_main.nexus_reply(
                        req_body,
                        FakeRequest(headers={"X-Nexus-Key": "k1"}, client_host="9.9.9.9", http_client=FakeClient()),
                    )
                )
                self.assertEqual(resp, "hi")

            blocked = asyncio.run(
                nexus_main.nexus_reply(
                    req_body,
                    FakeRequest(headers={"X-Nexus-Key": "k1"}, client_host="9.9.9.9", http_client=FakeClient()),
                )
            )
            self.assertEqual(blocked.status_code, 429)

    def test_sanitized_errors_do_not_leak_upstream_or_exceptions(self):
        class BadResp:
            status_code = 401
            text = "SECRET_UPSTREAM_DETAILS"

            def json(self):
                return {
                    "error": {
                        "type": "auth_error",
                        "code": "invalid_api_key",
                        "message": "SECRET_UPSTREAM_DETAILS",
                    }
                }

        class BadClient:
            async def post(self, *args, **kwargs):
                return BadResp()

        class CrashClient:
            async def post(self, *args, **kwargs):
                raise RuntimeError("INTERNAL_SECRET_TRACE")

        env = {"NEXUS_API_KEY": "k1", "AI_API_KEY": "ai-k1"}
        req_body = nexus_main.ChatRequest(player="Alex", message="hey")
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertLogs("nexus-brain", level="ERROR") as log_ctx:
                r1 = asyncio.run(
                    nexus_main.nexus_reply(
                        req_body,
                        FakeRequest(headers={"X-Nexus-Key": "k1"}, client_host="1.1.1.1", http_client=BadClient()),
                    )
                )
            r1_body = r1.body.decode("utf-8")
            self.assertEqual(r1.status_code, 502)
            self.assertEqual(r1_body, "Upstream AI error")
            self.assertNotIn("SECRET_UPSTREAM_DETAILS", r1_body)
            joined_logs = "\n".join(log_ctx.output)
            self.assertIn("status=401", joined_logs)
            self.assertIn("auth_error", joined_logs)
            self.assertIn("invalid_api_key", joined_logs)
            self.assertNotIn("SECRET_UPSTREAM_DETAILS", joined_logs)

            with self.assertLogs("nexus-brain", level="ERROR"):
                r2 = asyncio.run(
                    nexus_main.nexus_reply(
                        req_body,
                        FakeRequest(headers={"X-Nexus-Key": "k1"}, client_host="2.2.2.2", http_client=CrashClient()),
                    )
                )
            r2_body = r2.body.decode("utf-8")
            self.assertEqual(r2.status_code, 500)
            self.assertNotIn("INTERNAL_SECRET_TRACE", r2_body)
            self.assertNotIn("RuntimeError", r2_body)


if __name__ == "__main__":
    unittest.main()
