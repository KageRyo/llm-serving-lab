# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# ///
"""Ask every given target the same question.  uv run scripts/ask.py "問題" [vllm ollama-q4 ...]"""
import asyncio
import sys

import httpx
from common import TARGETS, chat


async def main():
    prompt, names = sys.argv[1], sys.argv[2:] or ["vllm", "ollama-q4"]
    async with httpx.AsyncClient(timeout=300) as c:
        for n in names:
            print(f"\n=== {n} ({TARGETS[n][1]}) ===")
            r = await chat(c, n, prompt, 400, lambda s: print(s, end="", flush=True))
            print(f"\n--- 第一個字 {r['ttft']:.2f} 秒，每秒 {r['decode_tps']:.0f} tokens，共 {r['tokens']} tokens")


asyncio.run(main())
