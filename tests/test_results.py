"""The published numbers depend on this logic.  uv run --with httpx python -m unittest discover tests"""
import contextlib
import io
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import common
import loadtest
import table


def delta(**d):
    return {"choices": [{"index": 0, "delta": d}]}


def usage(n):
    return {"choices": [], "usage": {"completion_tokens": n}}


class Stream(httpx.AsyncByteStream):
    """Server-sent events that arrive at the given times on a fake clock."""
    def __init__(self, clock, events):
        self.clock, self.events = clock, events

    async def __aiter__(self):
        for at, event in self.events:
            self.clock[0] = at
            yield f"data: {event if isinstance(event, str) else json.dumps(event)}\n\n".encode()


class ChatTest(unittest.IsolatedAsyncioTestCase):
    async def chat(self, events, status=200):
        clock = [100.0]
        events = [(100.0 + at, e) for at, e in events]
        transport = httpx.MockTransport(lambda _: httpx.Response(status, stream=Stream(clock, events)))
        async with httpx.AsyncClient(transport=transport) as c:
            with patch.object(common, "time", types.SimpleNamespace(perf_counter=lambda: clock[0])):
                return await common.chat(c, "vllm", "hi", 128)

    async def test_times_and_tokens(self):
        r = await self.chat([(0.25, delta(role="assistant", content="")), (0.5, delta(content="你")),
                             (1.0, delta(content="好")), (2.5, usage(5)), (2.5, "[DONE]")])
        self.assertEqual((r["ttft"], r["total"], r["tokens"], r["text"]), (0.5, 2.5, 5, "你好"))   # 空的第一段不算第一個字
        self.assertEqual(r["decode_tps"], 2)                 # 第一個字之後的 4 個 tokens，花 2 秒

    async def test_failed_request_is_an_error(self):
        half = [(0.5, delta(content="你"))]
        for name, events, status, message in (
                ("HTTP 錯誤", [(0.1, "busy")], 503, "HTTP 503"),
                ("答到一半斷掉", half, 200, "without text or usage"),
                ("答到一半回錯誤", [*half, (1.0, {"error": {"message": "engine died"}})], 200, "engine died")):
            with self.subTest(name), self.assertRaisesRegex(RuntimeError, message):
                await self.chat(events, status)


def answer(ttft=0.1, tokens=128, decode_tps=80.0):
    return {"ttft": ttft, "total": 2.0, "tokens": tokens, "decode_tps": decode_tps, "text": "x"}


class LevelTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_requests_add_no_tokens(self):
        clock = [0.0]

        async def chat(client, target, prompt, max_tokens):
            clock[0] = 4.0
            if "-1]" in prompt:
                raise RuntimeError("HTTP 500")
            return answer(tokens=100)

        with patch.object(loadtest, "chat", chat), \
                patch.object(loadtest, "time", types.SimpleNamespace(perf_counter=lambda: clock[0])):
            ok, bad, tps = await loadtest.wave(None, "vllm", 3, 3, 128, "t")
        self.assertEqual((len(ok), bad, tps), (2, ["RuntimeError('HTTP 500')"], 50))

    async def level(self, *waves):
        waves = iter([([answer(ttft=99)], ["warm-up error"], 9999), *waves])      # 第一輪是暖機，不能算進去

        async def wave(*args):
            return next(waves)

        with patch.object(loadtest, "wave", wave), patch.object(loadtest, "gpu_mem", lambda: 0):
            return await loadtest.level(None, "vllm", 2, 3, 128, 0)

    async def test_median_round_and_slowest_first_token(self):
        row = await self.level(([answer(0.1), answer(0.2)], [], 100), ([answer(0.9), answer(0.2)], [], 10),
                               ([answer(0.3)], ["HTTP 500"], 60))
        self.assertEqual((row["total_tps"], row["total_tps_rounds"]), (60, [100, 10, 60]))
        self.assertEqual((row["ttft_median_s"], row["ttft_max_s"]), (0.2, 0.9))
        self.assertEqual((row["requests"], row["errors"], row["first_error"]), (24, 1, "HTTP 500"))

    async def test_answers_of_one_token(self):
        row = await self.level(*[([answer(0.1, 1, None)], [], 5)] * 3)
        self.assertEqual((row["ttft_max_s"], row["decode_tps_median"]), (0.1, None))


class TableTest(unittest.TestCase):
    def test_readme_tables_match_results(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            table.main()
        rows = [line for line in out.getvalue().splitlines() if re.match(r"\| (vLLM|Ollama)", line)]
        readme = (ROOT / "README.md").read_text().splitlines()
        self.assertEqual(len(rows), 10)
        self.assertEqual([r for r in rows if r not in readme], [])

    def test_cell(self):
        rows = [{"concurrency": 1, "errors": 0, "requests": 8, "total_tps": 80.0},
                {"concurrency": 32, "errors": 3, "requests": 96, "total_tps": 900.0}]
        for n, want in ((1, "80"), (4, "—"), (32, "900（失敗 3／96）")):      # 少測一種人數時，數字不能往左移
            self.assertEqual(table.cell(rows, n, "total_tps", "{:,.0f}"), want)


if __name__ == "__main__":
    unittest.main()
