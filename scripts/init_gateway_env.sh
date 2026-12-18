#!/usr/bin/env bash
# 產生 Gateway 的密碼和管理金鑰，存在 gateway.env（不進 git）。已經有檔案就不動。
set -euo pipefail
cd "$(dirname "$0")/.."
[ -e gateway.env ] && { echo "gateway.env 已存在，不覆蓋"; exit 0; }
rand() { head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40; }
db=$(rand)
umask 077
cat > gateway.env <<EOF
POSTGRES_USER=litellm
POSTGRES_DB=litellm
POSTGRES_PASSWORD=$db
DATABASE_URL=postgresql://litellm:$db@gateway-db:5432/litellm
LITELLM_MASTER_KEY=sk-$(rand)
LITELLM_SALT_KEY=sk-$(rand)
EOF
echo "已建立 gateway.env"
