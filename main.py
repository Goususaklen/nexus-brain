import os
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import httpx

app = FastAPI()
API_KEY = (os.getenv("AI_API_KEY") or "").strip()
MODEL = (os.getenv("AI_MODEL") or "openrouter/free").strip()

class ChatRequest(BaseModel):
    player: str
    message: str

@app.get("/")
async def health():
    return {
        "status": "ok",
        "api_key_set": bool(API_KEY),
        "model": MODEL,
    }

@app.post("/nexus", response_class=PlainTextResponse)
async def nexus_reply(req: ChatRequest):
    if not API_KEY:
        return PlainTextResponse("ERROR: AI_API_KEY is missing in Render", status_code=500)

    clean_name = req.player.lstrip(".")

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            r = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {API_KEY}",
                    "Content-Type": "application/json",
                    "X-Title": "NEXUS-MC",
                },
                json={
                    "model": MODEL,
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
            return PlainTextResponse(
                f"OpenRouter error {r.status_code}: {r.text[:250]}",
                status_code=502,
            )

        data = r.json()
        choices = data.get("choices") or []
        if not choices:
            return PlainTextResponse(f"Empty choices: {str(data)[:250]}", status_code=502)

        msg = choices[0].get("message") or {}
        content = (msg.get("content") or "").strip()
        if not content:
            model_used = data.get("model", MODEL)
            reason = choices[0].get("finish_reason")
            return PlainTextResponse(
                f"Blank reply from {model_used} (finish_reason={reason})",
                status_code=502,
            )
        return content
    except Exception as e:
        return PlainTextResponse(f"Crash: {type(e).__name__}: {e}", status_code=500)
