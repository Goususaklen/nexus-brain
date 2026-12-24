# NEXUS Brain

Lightweight FastAPI backend that proxies Minecraft NPC chat requests to OpenRouter with API key authentication, input bounds, rate limiting, and sanitized error handling.

> Note: No Minecraft plugin repository exists in GOUSU-LAB; this service only implements the HTTP backend contract below.

## Setup

```bash
pip install -r requirements.txt
export NEXUS_API_KEY="replace-with-strong-random-key"
export AI_API_KEY="replace-with-openrouter-api-key"
# Optional (defaults to openrouter/free)
export AI_MODEL="openrouter/free"
uvicorn main:app --host 0.0.0.0 --port 8000
```

## Render Environment Variables

| Variable | Required | Description |
| --- | --- | --- |
| `NEXUS_API_KEY` | Yes | Shared secret checked in constant time against `X-Nexus-Key`. Returns `503` if unset. |
| `AI_API_KEY` | Yes | OpenRouter bearer API key. Returns `503` if unset. |
| `AI_MODEL` | No | OpenRouter model ID (defaults to `openrouter/free`). |

## Minecraft Plugin HTTP Contract

- **Health check**: `GET /` -> `200 {"status": "ok"}`
- **Reply endpoint**: `POST /nexus`
  - **Headers**:
    - `Content-Type: application/json`
    - `X-Nexus-Key: <NEXUS_API_KEY>`
  - **JSON body**:
    ```json
    {
      "player": "Steve",
      "message": "Hello NEXUS!"
    }
    ```
    - `player`: string, 1-32 characters (leading `.` stripped before sending to prompt).
    - `message`: string, 1-500 characters.
  - **Response**: `text/plain` (`200` with 1-2 short plain-text sentences).
  - **Error statuses**:
    - `401`: missing or invalid `X-Nexus-Key`
    - `422`: payload validation failure
    - `429`: rate limit exceeded (20 requests / 60s per client IP)
    - `500`: internal server error (sanitized)
    - `502`: `Upstream AI error` (sanitized; upstream bodies are never returned or logged)
    - `503`: `NEXUS_API_KEY` or `AI_API_KEY` not configured

## Tests

```bash
python3 -m unittest discover -s tests -p "test_*.py" -v
# CI mode (fails if real dependencies are missing):
CI_NO_STUBS=1 python3 -m unittest discover -s tests -p "test_*.py" -v
```
