"""The local LLM (LiteLLM's OpenAI-style API): one place that asks it, for Match check, the voice
agent and scene search."""

import json
import logging
import re
from typing import Any

import httpx

log = logging.getLogger(__name__)


async def chat(http: httpx.AsyncClient, url: str, body: dict[str, Any], timeout: float = 60) -> dict[str, Any]:
    """One reply (the assistant message); asked a second time if the first fails, since the proxy
    drops one now and then. Raises when both do."""
    for attempt in (1, 2):
        try:
            r = await http.post(f"{url.rstrip('/')}/chat/completions", timeout=timeout, json=body)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            if attempt == 2:
                raise
            log.info("LLM failed (%s), asking again", e)
    raise AssertionError("unreachable")


async def ask_json(http: httpx.AsyncClient, url: str, model: str, prompt: str, system: str | None = None,
                   max_tokens: int = 200, timeout: float = 60) -> dict[str, Any] | None:
    """A prompt that asks for a JSON object, and that object (None if it gave none)."""
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    msg = await chat(http, url, {"model": model, "temperature": 0, "max_tokens": max_tokens, "messages": messages}, timeout)
    m = re.search(r"\{.*\}", msg.get("content") or "", re.S)
    try:
        got = json.loads(m.group(0)) if m else None
    except ValueError:
        return None
    return got if isinstance(got, dict) else None
