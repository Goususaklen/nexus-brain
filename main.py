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
    prompt = (
        f"You are NEXUS, a friendly Minecraft NPC. "
        f"Reply directly in 1-2 short sentences to {clean_name}: {req.message}"
    )

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            r = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": MODEL,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 250,
                },
            )
        if r.status_code != 200:
            print(f"OpenRouter {r.status_code}: {r.text}")
            return PlainTextResponse(
                f"OpenRouter error {r.status_code}: {r.text[:250]}",
                status_code=502,
            )

        data = r.json()
        choices = data.get("choices") or []
        if not choices:
            return PlainTextResponse(f"Empty choices: {str(data)[:250]}", status_code=502)

        content = choices[0].get("message", {}).get("content")
        if not content:
            return PlainTextResponse(
                f"Empty model reply: {str(choices[0])[:250]}",
                status_code=502,
            )
        return content.strip()
    except Exception as e:
        print(f"NEXUS crash: {repr(e)}")
        return PlainTextResponse(f"Crash: {type(e).__name__}: {e}", status_code=500)
