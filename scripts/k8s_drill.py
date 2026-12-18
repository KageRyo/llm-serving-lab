# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# ///
"""Break or update vLLM on Kubernetes while requests keep coming.

uv run scripts/k8s_drill.py crash        kill the model process, see how long until it answers again
uv run scripts/k8s_drill.py update       roll out a new version, expect no failed request
uv run scripts/k8s_drill.py bad-update   roll out a version that cannot start, then go back
"""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

URL = "http://127.0.0.1:18100/v1/chat/completions"
ENV = os.environ | {"KUBECONFIG": str(Path(__file__).parent.parent / "k8s" / "kubeconfig")}
t0 = time.perf_counter()


def log(text):
    print(f"{time.perf_counter() - t0:5.0f}s  {text}", flush=True)


async def kubectl(*args, check=True):
    p = await asyncio.create_subprocess_exec("kubectl", *args, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = (await p.communicate())[0].decode().strip()
    if check and p.returncode:
        raise SystemExit(f"kubectl {' '.join(args)}\n{out}")
    return out


async def ask(client, rows):
    start = time.perf_counter()
    try:
        r = await client.post(URL, json={"model": "qwen3-4b", "max_tokens": 256, "ignore_eos": True,
                                         "messages": [{"role": "user", "content": f"[{start}] 介紹台灣"}]})
        result = "ok" if r.status_code == 200 and r.json()["usage"]["completion_tokens"] == 256 else f"HTTP {r.status_code}"
    except httpx.HTTPError as e:
        result = type(e).__name__
    rows.append((start - t0, time.perf_counter() - t0, result))


async def send(rows, stop):
    """Two requests per second, about 3 seconds each, so some are always being answered."""
    async with httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_keepalive_connections=0)) as client:
        tasks = []
        while not stop.is_set():
            tasks.append(asyncio.create_task(ask(client, rows)))
            await asyncio.sleep(0.5)
        await asyncio.gather(*tasks)


async def pods():
    out = await kubectl("get", "pods", "-l", "app=vllm", "--no-headers")
    return " | ".join(" ".join(line.split()[:4]) for line in out.splitlines())


async def crash(rows):
    await kubectl("exec", "deploy/vllm", "--", "pkill", "-9", "-f", "EngineCore")
    log("killed the model process")
    killed = time.perf_counter() - t0
    while not any(r[0] > killed + 3 and r[2] == "ok" for r in rows):
        await asyncio.sleep(0.5)
    log(f"answering again, {min(r[1] for r in rows if r[0] > killed + 3 and r[2] == 'ok') - killed:.0f}s after the crash")


async def update(rows):
    await kubectl("set", "env", "deploy/vllm", f"LAB_RELEASE={int(time.time())}")
    log("new version requested")
    status = await kubectl("rollout", "status", "deploy/vllm", "--timeout=150s", check=False)
    log(status.splitlines()[-1])
    if "successfully" not in status:
        return
    while (await pods()).count("vllm-") > 1:
        await asyncio.sleep(1)
    log("old pod is gone")


async def bad_update(rows):
    await kubectl("set", "env", "deploy/vllm", "HF_HUB_CACHE=/wrong-folder")
    log("bad version requested")
    for _ in range(4):
        await asyncio.sleep(15)
        log(await pods())
    await kubectl("rollout", "undo", "deploy/vllm")
    log("went back to the previous version")
    log((await kubectl("rollout", "status", "deploy/vllm", "--timeout=120s")).splitlines()[-1])


async def main(action):
    if not (await pods()).count("1/1 Running") == 1 or "|" in await pods():
        raise SystemExit(f"start from one healthy pod, now: {await pods()}")
    rows, stop = [], asyncio.Event()
    sender = asyncio.create_task(send(rows, stop))
    try:
        await asyncio.sleep(5)
        await action(rows)
        await asyncio.sleep(4)
    finally:
        stop.set()
        await sender
    log(await pods())
    failed = [r for r in rows if r[2] != "ok"]
    print(f"requests {len(rows)}, failed {len(failed)}")
    if failed:
        kinds = {}
        for r in failed:
            kinds[r[2]] = kinds.get(r[2], 0) + 1
        print(f"failed requests were sent between {min(r[0] for r in failed):.0f}s and {max(r[0] for r in failed):.0f}s: {kinds}")


actions = {"crash": crash, "update": update, "bad-update": bad_update}
if len(sys.argv) != 2 or sys.argv[1] not in actions:
    raise SystemExit(__doc__)
asyncio.run(main(actions[sys.argv[1]]))
