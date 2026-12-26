"""Run: python check_llm.py   Shows whether your LLM key and model answer, and how fast."""
import asyncio
import time

import main  # noqa: F401  (loads .env)
from genie.llm import LLM

TOOL = [{"type": "function", "function": {"name": "search", "description": "Search food",
         "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}}]


async def check(llm, label, text, tools):
    start = time.time()
    try:
        async for kind, value in llm.stream([{"role": "user", "content": text}], tools):
            if kind == "message":
                print(f"{label}: OK in {time.time() - start:.1f}s")
    except Exception as error:
        print(f"{label}: FAILED after {time.time() - start:.1f}s: {error}")


async def run():
    llm = LLM()
    print(f"URL: {llm.base_url}\nModel: {llm.model}\nKey present: {bool(llm.api_key)}")
    await check(llm, "Plain reply", "Say hi", [])
    await check(llm, "Tool call", "Find biryani", TOOL)


asyncio.run(run())
