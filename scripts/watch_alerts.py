"""Print every alert state change until no alert is active.  python3 scripts/watch_alerts.py [max_seconds]"""
import json
import sys
import time
import urllib.parse
import urllib.request

PROM, AM = "http://127.0.0.1:19090/api/v1", "http://127.0.0.1:19093/api/v2"


def get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.load(r)


def value(expr):
    res = get(f"{PROM}/query?query={urllib.parse.quote(expr)}")["data"]["result"]
    return float(res[0]["value"][1]) if res else float("nan")


limit, t0, seen, was_active = float(sys.argv[1]) if len(sys.argv) > 1 else 600, time.time(), {}, False
while time.time() - t0 < limit:
    now = {a["labels"]["alertname"]: a["state"] for a in get(f"{PROM}/alerts")["data"]["alerts"]}
    for a in get(f"{AM}/alerts"):                       # what Alertmanager would notify about
        if a["status"]["state"] == "suppressed":
            now[a["labels"]["alertname"]] = "firing, but suppressed by Alertmanager"
    for name in sorted(now.keys() | seen.keys()):
        if now.get(name) != seen.get(name):
            print(f"{time.strftime('%H:%M:%S')} +{time.time() - t0:4.0f}s  {name}: {now.get(name, 'resolved')}"
                  f"  | waiting {value('sum(vllm:num_requests_waiting)'):.0f}, running {value('sum(vllm:num_requests_running)'):.0f},"
                  f" KV {value('max(vllm:kv_cache_usage_perc)'):.0%}", flush=True)
    seen, was_active = now, was_active or bool(now)
    if was_active and not now:
        break
    time.sleep(2)
