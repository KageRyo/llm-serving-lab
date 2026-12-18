# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx"]
# ///
"""Create webui.env (not in git) for the chat page.  uv run scripts/init_webui_env.py

Needs a running gateway: the chat page gets its own key, so its usage and limits are separate.
"""
import os
import secrets
from pathlib import Path

from gateway_key import admin, create

path = Path(__file__).parent.parent / "webui.env"
if path.exists():
    raise SystemExit("webui.env 已存在，不覆蓋")
with admin() as c:
    key = create(c, "open-webui", rpm=60, tpm=100000)
with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
    f.write(f"OPENAI_API_KEY={key}\nWEBUI_SECRET_KEY={secrets.token_hex(32)}\n"
            f"WEBUI_ADMIN_EMAIL=admin@lab.local\nWEBUI_ADMIN_PASSWORD={secrets.token_urlsafe(15)}\n")
print("已建立 webui.env，登入帳號和密碼在裡面")
