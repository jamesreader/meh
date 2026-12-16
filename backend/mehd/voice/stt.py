"""Speech to text: an OpenAI-style /audio/transcriptions endpoint (Granite Speech on the home LLM
box). Plain prompt, no keyword list: measured 2026-12-16, a list of the library's titles makes
Granite worse (past ~250 keywords it loops and invents words; even three leaked into "pause"), and
a misheard title is fixed afterwards against the library instead."""

from typing import Any

import httpx

PROMPT = "transcribe the speech to text."


async def transcribe(http: httpx.AsyncClient, url: str, wav: bytes, prompt: str = PROMPT) -> str:
    r = await http.post(f"{url.rstrip('/')}/audio/transcriptions", timeout=20,
                        files={"file": ("said.wav", wav, "audio/wav")}, data={"prompt": prompt})
    r.raise_for_status()
    body: Any = r.json()
    return str(body.get("text") or "").strip()
