# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# ///
"""Run the gateway without a GPU and check what the README says about it.  uv run scripts/demo.py [--keep]

compose.demo.yaml replaces vLLM and Ollama with scripts/fake_llm.py.  The gateway, its config, the key scripts,
Prometheus and the alert rules are the real ones.  It is a separate Compose project, removed at the end (--keep leaves it).
"""
import asyncio
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import httpx

ROOT = Path(__file__).parent.parent
COMPOSE = ["docker", "compose", "-p", os.environ.get("DEMO_PROJECT", "llm-serving-lab-demo"),
           "-f", str(ROOT / "compose.yaml"), "-f", str(ROOT / "compose.demo.yaml")]
t0, bad = time.perf_counter(), 0


def log(text):
    print(f"{time.perf_counter() - t0:5.0f}s  {text}", flush=True)


def check(what, ok, got):
    global bad
    bad += not ok
    log(f"{'OK  ' if ok else 'FAIL'} {what}: {got}")


def compose(*args, show=False):
    return subprocess.run([*COMPOSE, *args], check=True, capture_output=not show, text=True).stdout


async def drill(prometheus):
    from common import chat

    async def ask():
        """Who answered and how long it took.  Every answer of a fake backend starts with its [name]."""
        start = time.perf_counter()
        try:
            who = (await chat(client, "gateway", "你好", 64))["text"].split("]")[0].strip("[")
        except (httpx.HTTPError, RuntimeError) as e:
            who = f"失敗 {e!r}"
        return who, time.perf_counter() - start

    async with httpx.AsyncClient(timeout=60) as client:
        got = Counter([(await ask())[0] for _ in range(5)])
        check("平常由 vLLM 回答，送 5 個", got == {"vllm": 5}, dict(got))

        compose("kill", "vllm")
        log("已強制關掉 vLLM，接著每秒送 1 個請求")
        tasks = []
        for _ in range(20):
            tasks.append(asyncio.create_task(ask()))
            await asyncio.sleep(1)
        rows = await asyncio.gather(*tasks)
        got = Counter(who for who, _ in rows)
        check("vLLM 掛掉後全部由 Ollama 回答，送 20 個", got == {"ollama": 20},
              f"{dict(got)}，最久等 {max(s for _, s in rows):.1f} 秒")
        alerts = (await client.get(f"{prometheus}/api/v1/alerts")).json()["data"]["alerts"]
        states = {a["labels"]["alertname"]: a["state"] for a in alerts}
        check("Prometheus 發現 vLLM 掛了", "VLLMDown" in states, states)

        compose("up", "-d", "--wait", "vllm")
        log("vLLM 已恢復，等 Gateway 切回去")
        back, seen = time.perf_counter(), []
        while seen[-5:] != ["vllm"] * 5 and time.perf_counter() - back < 90:
            seen.append((await ask())[0])
            await asyncio.sleep(1)
        check("恢復後切回 vLLM，中間沒有失敗", seen[-5:] == ["vllm"] * 5 and set(seen) <= {"vllm", "ollama"},
              f"{dict(Counter(seen))}，花 {time.perf_counter() - back:.0f} 秒")


def main():
    subprocess.run(["bash", str(ROOT / "scripts" / "init_gateway_env.sh")], check=True)
    log("啟動中，第一次要先下載映像檔")
    compose("up", "-d", "--quiet-pull", "--wait", "--wait-timeout", "300",
            "vllm", "ollama", "gateway", "prometheus", show=True)
    # common.py reads this when it is imported, so everything that uses it is imported later
    os.environ["GATEWAY_URL"] = f"http://{compose('port', 'gateway', '4000').strip()}"
    prometheus = f"http://{compose('port', 'prometheus', '9090').strip()}"
    log(f"Gateway 在 {os.environ['GATEWAY_URL']}")

    limits = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_gateway.py")], check=False)
    check("金鑰和用量限制", limits.returncode == 0, "結果如上")

    query = 'up == 1 or vllm:num_requests_waiting or vllm:time_to_first_token_seconds_bucket{le="+Inf"}'
    names, deadline = [], time.perf_counter() + 30           # 每 5 秒才抓一次，剛啟動時可能還沒輪到
    while len(names) < 4 and time.perf_counter() < deadline:
        time.sleep(1)
        found = httpx.get(f"{prometheus}/api/v1/query", params={"query": query}).json()["data"]["result"]
        names = sorted(r["metric"]["__name__"] + (f"({r['metric']['job']})" if r["metric"]["__name__"] == "up" else "")
                       for r in found)
    check("Prometheus 收得到告警要用的指標", len(names) == 4, names)

    from gateway_key import admin, create
    with admin() as c:
        os.environ["GATEWAY_KEY"] = create(c, f"demo-{int(time.time())}", rpm=600)
    asyncio.run(drill(prometheus))


keep = sys.argv[1:] == ["--keep"]
if sys.argv[1:] and not keep:
    raise SystemExit(__doc__)
try:
    main()
except subprocess.CalledProcessError as e:
    check("指令失敗", False, f"{' '.join(e.cmd)}\n{e.stderr or ''}")
finally:
    if bad:
        subprocess.run([*COMPOSE, "logs", "--tail", "50", "gateway"], check=False)
    if keep:
        print("\n沒有關掉。再問一題：\n"
              f"GATEWAY_URL={os.environ.get('GATEWAY_URL')} GATEWAY_KEY={os.environ.get('GATEWAY_KEY')} "
              "uv run scripts/ask.py 你好 gateway")
    else:
        compose("down", "-v")
log("全部通過" if not bad else f"有 {bad} 項沒過")
sys.exit(bool(bad))
