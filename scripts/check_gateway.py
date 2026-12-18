# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# ///
"""Check that the gateway really enforces keys, models and limits.  uv run scripts/check_gateway.py

Makes one temporary key (3 requests per minute) and deletes it at the end.
"""
import sys
import time

import httpx
from gateway_key import URL, admin, create

bad = 0


def check(what, got, want):
    global bad
    ok = got in want
    bad += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {what}: {got}", flush=True)


def ask(key, model="chat"):
    return httpx.post(f"{URL}/v1/chat/completions", timeout=120,
                      headers={"Authorization": f"Bearer {key}"} if key else {},
                      json={"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "說你好"}]})


with admin() as c:
    name = f"check-{int(time.time())}"
    key = create(c, name, rpm=3)
    try:
        check("沒有金鑰", ask(None).status_code, {401})
        check("亂填的金鑰", ask("sk-not-a-real-key").status_code, {401})
        check("用沒授權的模型", ask(key, "some-other-model").status_code, {401, 403})
        check("一般金鑰想建立新金鑰", httpx.post(f"{URL}/key/generate", json={}, timeout=30,
              headers={"Authorization": f"Bearer {key}"}).status_code, {401, 403})
        codes = [ask(key).status_code for _ in range(5)]
        check("每分鐘限 3 次，連送 5 次", codes, [[200, 200, 200, 429, 429]])
    finally:
        c.post("/key/delete", json={"key_aliases": [name]}).raise_for_status()
    check("刪掉後再用", ask(key).status_code, {401})
sys.exit(bool(bad))
