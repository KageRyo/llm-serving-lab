"""Shared by ask.py and loadtest.py: one streaming request to an OpenAI-compatible API."""
import json
import os
import time

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://127.0.0.1:14000")   # demo.py runs the gateway on another port
TARGETS = {
    "gateway": (f"{GATEWAY_URL}/v1", "chat"),               # needs GATEWAY_KEY
    "vllm": ("http://127.0.0.1:8100/v1", "qwen3-4b"),
    "ollama-fp16": ("http://127.0.0.1:11435/v1", "qwen3:4b-instruct-2507-fp16"),
    "ollama-q4": ("http://127.0.0.1:11435/v1", "qwen3:4b-instruct-2507-q4_K_M"),
}


async def chat(client, target, prompt, max_tokens, on_text=None):
    """Return time to first token, total time and output tokens, all measured by the client."""
    base, model = TARGETS[target]
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    headers = {"Authorization": f"Bearer {os.environ['GATEWAY_KEY']}"} if target == "gateway" else {}
    start, first, tokens, text = time.perf_counter(), None, None, []
    async with client.stream("POST", f"{base}/chat/completions", json=body, headers=headers) as r:
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}: {(await r.aread())[:300]!r}")
        async for line in r.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            d = json.loads(line[6:])
            if d.get("error"):                    # the status was already 200 when the backend failed
                raise RuntimeError(f"stream error: {str(d['error'])[:300]}")
            if d.get("usage"):
                tokens = d["usage"]["completion_tokens"]
            piece = d["choices"][0]["delta"].get("content") if d.get("choices") else None
            if piece:
                first = first or time.perf_counter()
                text.append(piece)
                if on_text:
                    on_text(piece)
    end = time.perf_counter()
    if first is None or tokens is None:
        raise RuntimeError("stream ended without text or usage")
    return {"ttft": first - start, "total": end - start, "tokens": tokens,
            "decode_tps": (tokens - 1) / (end - first) if tokens > 1 else None,
            "text": "".join(text)}
