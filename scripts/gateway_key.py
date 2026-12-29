# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# ///
"""Create a key for one person or app.  uv run scripts/gateway_key.py <name> [--rpm 60] [--tpm 50000] [--days 30]

The key is shown only once.  It can use the model "chat" and nothing else.
"""
import argparse
from pathlib import Path

import httpx
from common import GATEWAY_URL as URL


def admin():
    env = dict(line.split("=", 1) for line in (Path(__file__).parent.parent / "gateway.env").read_text().split())
    return httpx.Client(base_url=URL, headers={"Authorization": f"Bearer {env['LITELLM_MASTER_KEY']}"}, timeout=30)


def create(client, name, rpm=None, tpm=None, days=None, models=("chat",)):
    body = {"key_alias": name, "models": list(models), "rpm_limit": rpm, "tpm_limit": tpm,
            "duration": f"{days}d" if days else None}
    r = client.post("/key/generate", json={k: v for k, v in body.items() if v is not None})
    r.raise_for_status()
    return r.json()["key"]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("name")
    p.add_argument("--rpm", type=int, default=60)
    p.add_argument("--tpm", type=int, default=50000)
    p.add_argument("--days", type=int, default=30)
    a = p.parse_args()
    with admin() as c:
        print(create(c, a.name, a.rpm, a.tpm, a.days))
