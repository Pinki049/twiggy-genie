"""Streaming client for any OpenAI-compatible chat API (Gemini, Groq, OpenRouter, OpenAI)."""
import asyncio
import json
import os

import httpx2

PRESETS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "gemini-3.8-flash"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY", "openai/gpt-oss-120b"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", None),
}


class LLMError(Exception):
    pass


class LLM:
    def __init__(self):
        provider = os.getenv("LLM_PROVIDER", "gemini")
        base, key_env, model = PRESETS.get(provider, (None, "LLM_API_KEY", None))
        self.base_url = (os.getenv("LLM_BASE_URL") or base or "").rstrip("/")
        self.api_key = os.getenv("LLM_API_KEY") or os.getenv(key_env, "")
        self.model = os.getenv("LLM_MODEL") or model
        self.prompt_tokens = self.completion_tokens = self.calls = 0

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    async def stream(self, messages: list, tools: list):
        try:
            async for event in self._request(messages, tools):
                yield event
        except httpx2.TimeoutException:
            raise LLMError(f"{self.model} did not answer in time. Run: python check_llm.py") from None
        except httpx2.HTTPError as e:
            raise LLMError(f"Could not reach the LLM ({type(e).__name__}). Check your internet connection.") from None

    async def _request(self, messages: list, tools: list):
        if not self.configured:
            raise LLMError("No LLM configured. Set LLM_PROVIDER and its API key (see .env.example).")
        body = {"model": self.model, "messages": messages, "tools": tools, "stream": True,
                "temperature": 0.1, "stream_options": {"include_usage": True}}
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with httpx2.AsyncClient(timeout=float(os.getenv("LLM_TIMEOUT", "120"))) as client:
            for attempt in range(5):
                async with client.stream("POST", f"{self.base_url}/chat/completions",
                                         json=body, headers=headers) as response:
                    if response.status_code in (429, 500, 502, 503) and attempt < 4:
                        wait = float(response.headers.get("retry-after") or 2 ** attempt)
                        if wait > 65:  # a daily limit: retrying will not help, so say so now
                            raise LLMError(f"The AI service's usage limit is reached for {self.model}. "
                                           f"Try again in about {int(wait // 60) + 1} minutes.")
                        if wait >= 3:
                            yield "wait", int(wait)
                        await asyncio.sleep(wait)
                        continue
                    if response.status_code != 200:
                        detail = (await response.aread()).decode(errors="replace")[:300]
                        raise LLMError(f"LLM request failed ({response.status_code}): {detail}")
                    async for event in self._read(response):
                        yield event
                    return

    async def _read(self, response):
        text, calls = "", {}
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            chunk = json.loads(payload)
            usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage")
            if usage and chunk.get("choices") in (None, []):
                self.prompt_tokens += usage.get("prompt_tokens", 0)
                self.completion_tokens += usage.get("completion_tokens", 0)
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    text += delta["content"]
                    yield "token", delta["content"]
                for position, piece in enumerate(delta.get("tool_calls") or []):
                    index = piece.get("index", len(calls) if piece.get("id") else position)
                    call = calls.setdefault(index, {"id": "", "type": "function",
                                                    "function": {"name": "", "arguments": ""}})
                    call["id"] = piece.get("id") or call["id"] or f"call_{index}"
                    function = piece.get("function") or {}
                    call["function"]["name"] = function.get("name") or call["function"]["name"]
                    call["function"]["arguments"] += function.get("arguments") or ""
                    # Gemini needs its thought signature echoed back with the tool call.
                    if "extra_content" in piece:
                        call["extra_content"] = piece["extra_content"]
        self.calls += 1
        message = {"role": "assistant", "content": text or None}
        if calls:
            message["tool_calls"] = [calls[i] for i in sorted(calls)]
        yield "message", message