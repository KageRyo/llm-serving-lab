# llm-serving-lab

在自己的 RTX 3090（24 GB）上跑 vLLM 和 Ollama，用同一個模型、同一組問題比較兩者在多人同時使用時的差別，再替 vLLM 接上監控和告警。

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

## 監控和告警

```bash
docker compose up -d vllm prometheus alertmanager grafana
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
| `VLLMDown` | 抓不到 vLLM，持續 1 分鐘 |
| `VLLMQueueHigh` | 排隊超過 10 個請求，持續 1 分鐘 |
| `VLLMSlowFirstToken` | 第一個字的 p95 延遲超過 2 秒，持續 1 分鐘 |

這三個網頁開在 `0.0.0.0`，從別台電腦看時，把 `localhost` 換成這台的 IP。它們不用登入，所以只在信任的網路上開。vLLM 和 Ollama 的 API 沒有金鑰，只開在本機。

每條告警怎麼處理、演練結果，寫在 [docs/SOP.md](docs/SOP.md)。目前沒有接 Email 或 Discord 這類通知，告警只在 Alertmanager 網頁上看得到。

![兩場演練時的儀表板](docs/dashboard.png)

## 怎麼量的

- 每個請求最多輸出 128 tokens，temperature 為 0，時間都從用戶端量。
- 同時 1、4 個請求時，每輪送 8 個；16、32 個時，每輪就送 16、32 個。
- 每一級先跑一輪不計分的暖機，再測三輪，總產出取中位數。Ollama fp16 一次 1 個只測一輪。
- 每個問題開頭都有不同編號，避免前面的快取幫到後面的請求。
- 問題都很短，所以結果不適用於長文件或 RAG 那種很長的輸入。
