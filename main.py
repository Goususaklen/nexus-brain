import hmac
import logging
import os
import re
import time
from collections import defaultdict
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

logger = logging.getLogger("nexus-brain")

RATE_LIMIT_MAX = 20
RATE_LIMIT_WINDOW_SEC = 60
_rate_buckets = defaultdict(list)


def _get_nexus_api_key() -> str:
    return (os.getenv("NEXUS_API_KEY") or "").strip()


def _verify_nexus_key(provided: str | None) -> None:
    expected = _get_nexus_api_key()
    if not expected:
        raise HTTPException(status_code=503, detail="Service unavailable")
    token = (provided or "").strip()
    if not token or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _sanitize_error_field(value: object) -> str:
    if value is None:
        return "none"
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "", str(value).strip())[:48]
    return cleaned or "unknown"


def _extract_safe_upstream_error(resp: httpx.Response) -> tuple[str, str]:
    try:
        payload = resp.json()
    except Exception:
        return "unknown", "unknown"
    if not isinstance(payload, dict):
        return "unknown", "unknown"
    err = payload.get("error")
    if not isinstance(err, dict):
        return "unknown", "unknown"
    return _sanitize_error_field(err.get("type")), _sanitize_error_field(err.get("code"))


def _check_rate_limit(client_ip: str) -> bool:
    now = time.time()
    recent = [t for t in _rate_buckets[client_ip] if now - t < RATE_LIMIT_WINDOW_SEC]
    if len(recent) >= RATE_LIMIT_MAX:
        _rate_buckets[client_ip] = recent
        return False
    recent.append(now)
    _rate_buckets[client_ip] = recent
    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http_client = httpx.AsyncClient(timeout=25.0)
    try:
        yield
    finally:
        await app.state.http_client.aclose()


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


class ChatRequest(BaseModel):
    player: str = Field(min_length=1, max_length=32)
    message: str = Field(min_length=1, max_length=500)


@app.get("/")
async def health():
    return {"status": "ok"}


@app.post("/nexus", response_class=PlainTextResponse)
async def nexus_reply(req: ChatRequest, request: Request):
    _verify_nexus_key(request.headers.get("X-Nexus-Key"))
    client_ip = request.client.host if request.client else "unknown"
    if not _check_rate_limit(client_ip):
        return PlainTextResponse("Too many requests", status_code=429)

    api_key = (os.getenv("AI_API_KEY") or "").strip()
    model = (os.getenv("AI_MODEL") or "openrouter/free").strip()
    if not api_key:
        logger.error("AI_API_KEY is missing")
        return PlainTextResponse("Service unavailable", status_code=503)

    clean_name = req.player.lstrip(".")
    http_client: httpx.AsyncClient = request.app.state.http_client

    try:
        r = await http_client.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "X-Title": "NEXUS-MC",
            },
            json={
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": "You are NEXUS, a friendly Minecraft NPC. Reply directly in 1-2 short plain-text sentences. No markdown.",
                    },
                    {
                        "role": "user",
                        "content": f"{clean_name} says: {req.message}",
                    },
                ],
                "max_tokens": 1000,
            },
        )
        if r.status_code != 200:
            err_type, err_code = _extract_safe_upstream_error(r)
            logger.error(
                "OpenRouter error status=%s error_type=%s error_code=%s",
                r.status_code,
                err_type,
                err_code,
            )
            return PlainTextResponse("Upstream AI error", status_code=502)

        data = r.json()
        choices = data.get("choices") or []
        if not choices:
            logger.error("OpenRouter returned empty choices")
            return PlainTextResponse("Upstream AI error", status_code=502)

        msg = choices[0].get("message") or {}
        content = (msg.get("content") or "").strip()
        if not content:
            model_used = data.get("model", model)
            reason = choices[0].get("finish_reason")
            logger.error("OpenRouter blank reply model=%s finish_reason=%s", model_used, reason)
            return PlainTextResponse("Upstream AI error", status_code=502)
        return content
    except Exception:
        logger.exception("Unhandled error in /nexus")
        return PlainTextResponse("Internal server error", status_code=500)
