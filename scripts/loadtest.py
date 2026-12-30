# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# ///
"""Send 1, 4, 16, 32 requests at the same time and measure what each client sees.

uv run scripts/loadtest.py vllm --label vllm-util0.85
Every prompt starts with its own number, so the prefix cache cannot help from one to the next.
Each level first gets one short wave that is not measured: the first batch of a new size is slow.
"""
import argparse
import asyncio
import json
import statistics as st
import subprocess
import time
from pathlib import Path

import httpx
from common import TARGETS, chat

TOPICS = ["Kubernetes 的 liveness 和 readiness probe", "GPU 記憶體裡的 KV cache", "Prometheus 怎麼收集指標",
          "為什麼推論服務要做批次處理", "模型量化的優缺點", "API Gateway 的用途", "RAG 的運作流程", "服務告警怎麼避免誤報"]


def gpu_mem():
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=True).stdout
    return int(out.split()[0])


async def wave(client, target, n, total, max_tokens, tag):
    gate = asyncio.Semaphore(n)

    async def one(i):
        async with gate:
            return await chat(client, target, f"[{tag}-{i}] 請詳細說明{TOPICS[i % len(TOPICS)]}，並舉例。", max_tokens)

    t0 = time.perf_counter()
    res = await asyncio.gather(*(one(i) for i in range(total)), return_exceptions=True)
    wall = time.perf_counter() - t0
    ok = [r for r in res if isinstance(r, dict)]
    bad = [repr(r) for r in res if not isinstance(r, dict)]
    return ok, bad, sum(r["tokens"] for r in ok) / wall


async def level(client, target, n, rounds, max_tokens, seed):
    await wave(client, target, n, n, 16, f"{seed}-{n}-warm")
    total, ok, bad, tps = max(8, n), [], [], []
    for k in range(rounds):
        o, b, t = await wave(client, target, n, total, max_tokens, f"{seed}-{n}-{k}")
        ok, bad, tps = ok + o, bad + b, tps + [round(t, 1)]
    row = {"concurrency": n, "requests": total * rounds, "errors": len(bad), "first_error": bad[0] if bad else None,
           "gpu_mem_mib": gpu_mem(), "total_tps": st.median(tps), "total_tps_rounds": tps}
    if ok:
        speeds = [r["decode_tps"] for r in ok if r["decode_tps"]]      # an answer of one token has no decode speed
        row |= {"ttft_median_s": round(st.median(r["ttft"] for r in ok), 3),
                "ttft_max_s": round(max(r["ttft"] for r in ok), 3),
                "decode_tps_median": round(st.median(speeds), 1) if speeds else None,
                "tokens_median": st.median(r["tokens"] for r in ok)}
    return row


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("target", choices=TARGETS)
    p.add_argument("--label", required=True)
    p.add_argument("--levels", type=int, nargs="+", default=[1, 4, 16, 32])
    p.add_argument("--max-tokens", type=int, default=128)
    p.add_argument("--rounds", type=int, default=3)
    a = p.parse_args()
    seed, rows = int(time.time()), []
    async with httpx.AsyncClient(timeout=600, limits=httpx.Limits(max_connections=None)) as c:
        await chat(c, a.target, f"[{seed}] 暖機，請說你好。", 16)      # load the model first, not measured
        for n in a.levels:
            row = await level(c, a.target, n, a.rounds, a.max_tokens, seed)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
    out = Path(__file__).parent.parent / "results" / f"{a.label}.json"
    out.write_text(json.dumps({"target": a.target, "model": TARGETS[a.target][1], "max_tokens": a.max_tokens,
                               "time": time.strftime("%Y-%m-%d %H:%M"), "rows": rows}, ensure_ascii=False, indent=1) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
