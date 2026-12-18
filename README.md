# llm-serving-lab

在自己的 RTX 3090（24 GB）上跑 vLLM 和 Ollama，用同一個模型、同一組問題比較兩者在多人同時使用時的差別，再接上監控、告警、API Gateway 和聊天網頁。

模型是 `Qwen3-4B-Instruct-2507`。vLLM 用 bf16；Ollama 用 fp16 和 q4_K_M（4-bit 量化）兩種。

## 怎麼跑

```bash
# 模型只要下載一次
uvx --from huggingface_hub hf download Qwen/Qwen3-4B-Instruct-2507 --revision cdbee75f17c01a7cc42f958dc650907174af0554
docker compose up -d vllm ollama
docker compose exec ollama ollama pull qwen3:4b-instruct-2507-q4_K_M
docker compose exec ollama ollama pull qwen3:4b-instruct-2507-fp16

# 問兩邊同一題
uv run scripts/ask.py "什麼是 KV cache？" vllm ollama-q4

# 壓測：一次只留一個服務，免得互搶 GPU
docker compose stop ollama
uv run scripts/loadtest.py vllm --label vllm-bf16

docker compose stop vllm
OLLAMA_NUM_PARALLEL=16 docker compose up -d ollama
uv run scripts/loadtest.py ollama-fp16 --label ollama-fp16-parallel16

docker compose stop        # 用完關掉，釋放 GPU
```

API 只開在本機：vLLM 在 `127.0.0.1:8100`，Ollama 在 `127.0.0.1:11435`，兩邊都是 OpenAI 相容格式。

## 結果

**總產出（tokens/秒）**

| 同時幾個請求 | 1 | 4 | 16 | 32 |
|---|---:|---:|---:|---:|
| vLLM bf16 | 83 | 323 | 1,106 | 2,076 |
| Ollama fp16，一次 16 個 | 89 | 295 | 592 | 704 |
| Ollama q4，一次 16 個 | 187 | 531 | 991 | 972 |
| Ollama fp16，一次 1 個 | 88 | 88 | 86 | 88 |
| Ollama q4，一次 1 個 | 183 | 182 | 181 | 182 |

**第一個字最久等多久（秒）**

| 同時幾個請求 | 1 | 4 | 16 | 32 |
|---|---:|---:|---:|---:|
| vLLM bf16 | 0.02 | 0.05 | 0.14 | 0.24 |
| Ollama fp16，一次 16 個 | 0.04 | 0.11 | 1.06 | 3.37 |
| Ollama q4，一次 16 個 | 0.04 | 0.10 | 0.36 | 2.53 |
| Ollama fp16，一次 1 個 | 0.03 | 4.39 | 22.33 | 45.11 |
| Ollama q4，一次 1 個 | 0.11 | 2.19 | 10.70 | 21.86 |

- **一個人用**：兩邊差不多，量化過的 Ollama 還比較快。
- **很多人同時用**：vLLM 的總產出一直往上，32 個人同時問，第一個字也不到 0.3 秒就出來。
- **Ollama 一次只處理 1 個時**：總產出固定，多出來的人都在排隊。調高 `OLLAMA_NUM_PARALLEL` 會改善很多，但要先多佔 GPU 記憶體。

## API Gateway

用 LiteLLM 當入口。使用者拿自己的金鑰呼叫模型 `chat`，背後先走 vLLM，vLLM 失敗就自動改用 Ollama。

```bash
./scripts/init_gateway_env.sh                       # 第一次用：產生密碼，存在 gateway.env
docker compose up -d vllm ollama gateway
# 先把備援模型載好，不然切換時要多等它載入
curl -s http://127.0.0.1:11435/api/generate -d '{"model":"qwen3:4b-instruct-2507-q4_K_M","keep_alive":-1}'

uv run scripts/check_gateway.py                     # 驗收：該擋的有沒有擋
export GATEWAY_KEY=$(uv run scripts/gateway_key.py my-app --rpm 60 --tpm 50000)
uv run scripts/ask.py "什麼是 API Gateway？" gateway
```

管理畫面在 http://127.0.0.1:14000/ui ，帳號 `admin`，密碼是 `gateway.env` 裡的 `LITELLM_MASTER_KEY`。

| 項目 | 怎麼做 |
|---|---|
| 金鑰 | 一人或一個程式一把，只能用 `chat`，可以設到期日 |
| 用量上限 | 每把金鑰設每分鐘次數（rpm）和每分鐘 tokens（tpm），超過回 429 |
| 紀錄 | 只記誰用了多少，不存問題和回答 |
| 備援 | 兩個後端都叫 `chat`，用 `order` 排先後 |

經過 Gateway 的代價：一個人用時，第一個字慢 0.009 秒；32 個人同時用時，總產出從每秒 2,100 降到 1,689 tokens。

備援演練：強制關掉 vLLM 並且不開回來，每秒送 1 個請求，共 40 個（Ollama 的模型先載好）。40 個全部由 Ollama 回答成功，剛關掉的前 7 秒要等 4 到 5 秒，之後約 0.2 秒。Gateway 每 30 秒會再試一次 vLLM，那幾個請求也要多等約 4 秒；vLLM 恢復後會自動切回去。

Gateway 和兩個模型 API 都只開在本機。LiteLLM 在 2026 年有兩次發布流程被入侵，所以映像檔鎖定摘要碼，升級前先驗證官方簽章：

```bash
docker run --rm ghcr.io/sigstore/cosign/cosign:v3.1.7 verify \
  --certificate-identity https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/berriai/litellm@sha256:82cf850efed986f1ccef9a0b1d4c05b142636a33c13fca14e740fe7d0e1ce735
```

## 聊天網頁

用 Open WebUI，網址是 http://127.0.0.1:13080 。它有自己的 Gateway 金鑰，所以用量會分開記，vLLM 掛掉時也會自動換 Ollama。

```bash
uv run scripts/init_webui_env.py        # 第一次用，Gateway 要先開著
docker compose up -d webui
grep ADMIN webui.env                    # 登入帳號和密碼
```

- 不開放註冊，也關掉執行程式碼、外掛和自動化。
- 放在獨立網路，只連得到 Gateway，碰不到模型、資料庫和監控。
- 內建工具要關著：工具說明每次要多送約 8,000 tokens，超過 vLLM 設定的 4,096 上限，一句話都問不了。
- 同一個對話太長也會超過 4,096 tokens，這時要開新對話。
- 預設只開在本機。要從 Tailscale 上的其他電腦用，執行 `WEBUI_BIND=<這台的 Tailscale IP> docker compose up -d webui`。

## 監控和告警

```bash
docker compose up -d vllm ollama gateway prometheus alertmanager grafana
python3 scripts/watch_alerts.py      # 另開一個視窗，告警狀態一變就印出來

# 演練一：塞爆請求
uv run scripts/loadtest.py vllm --label drill-overload --levels 400 --max-tokens 512 --rounds 1
# 演練二：直接砍掉
docker kill llm-serving-lab-vllm-1
```

| 服務 | 用途 | 網址 |
|---|---|---|
| Grafana | 儀表板 | http://localhost:13000 |
| Prometheus | 收指標、判斷告警 | http://localhost:19090 |
| Alertmanager | 把告警分組、靜音 | http://localhost:19093 |

| 告警 | 什麼時候響 |
|---|---|
| `GatewayDown` | 抓不到 Gateway，持續 1 分鐘 |
| `VLLMDown` | 抓不到 vLLM，持續 1 分鐘 |
| `VLLMQueueHigh` | 排隊超過 10 個請求，持續 1 分鐘 |
| `VLLMSlowFirstToken` | 第一個字的 p95 延遲超過 2 秒，持續 1 分鐘 |

這三個網頁開在 `0.0.0.0`，從別台電腦看時，把 `localhost` 換成這台的 IP。它們不用登入，所以只在信任的網路上開。

每條告警怎麼處理、演練結果，寫在 [docs/SOP.md](docs/SOP.md)。目前沒有接 Email 或 Discord 這類通知，告警只在 Alertmanager 網頁上看得到。

![兩場演練時的儀表板](docs/dashboard.png)

## 怎麼量的

- 每個請求最多輸出 128 tokens，temperature 為 0，時間都從用戶端量。
- 同時 1、4 個請求時，每輪送 8 個；16、32 個時，每輪就送 16、32 個。
- 每一級先跑一輪不計分的暖機，再測三輪，總產出取中位數。Ollama fp16 一次 1 個只測一輪。
- 每個問題開頭都有不同編號，避免前面的快取幫到後面的請求。
- 問題都很短，所以結果不適用於長文件或 RAG 那種很長的輸入。
