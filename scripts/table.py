"""Print the README result table from results/*.json.  python3 scripts/table.py"""
import json
from pathlib import Path

NAMES = {"vllm-bf16": "vLLM bf16", "ollama-fp16-parallel16": "Ollama fp16，一次 16 個",
         "ollama-q4-parallel16": "Ollama q4，一次 16 個", "ollama-fp16-parallel1": "Ollama fp16，一次 1 個",
         "ollama-q4-parallel1": "Ollama q4，一次 1 個"}
data = {k: json.loads((Path(__file__).parent.parent / "results" / f"{k}.json").read_text())["rows"] for k in NAMES}
levels = [r["concurrency"] for r in data["vllm-bf16"]]
for title, key, fmt in (("總產出（tokens/秒）", "total_tps", "{:,.0f}"), ("第一個字最久等多久（秒）", "ttft_max_s", "{:.2f}")):
    print(f"\n**{title}**\n\n| 同時幾個請求 | " + " | ".join(map(str, levels)) + " |\n|---" + "|---:" * len(levels) + "|")
    for k, name in NAMES.items():
        print(f"| {name} | " + " | ".join(fmt.format(r[key]) for r in data[k]) + " |")
