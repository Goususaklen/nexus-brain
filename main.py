import os
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
import httpx

app = FastAPI()
API_KEY = os.getenv("AI_API_KEY")
MODEL = os.getenv("AI_MODEL", "meta-llama/llama-3.1-8b-instruct:free")

class ChatRequest(BaseModel):
    player: str
    message: str

@app.post("/nexus", response_class=PlainTextResponse)
async def nexus_reply(req: ChatRequest):
    clean_name = req.player.lstrip(".")
    prompt = f"You are NEXUS, a friendly Minecraft NPC. Reply in 1-2 short sentences to {clean_name}: {req.message}"

    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {API_KEY}"},
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 80,
            },
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()
