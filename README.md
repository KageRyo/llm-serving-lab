# llm-serving-lab

在一張 RTX 3090（24 GB）上架 LLM 服務的練習。先用同一個模型、同一組問題比較 vLLM 和 Ollama，看很多人同時用的時候差多少。接著把服務補齊：監控、告警、API Gateway、聊天網頁，也試了把 vLLM 放上 Kubernetes。

模型是 `Qwen3-4B-Instruct-2507`。vLLM 跑 bf16，Ollama 跑 fp16 和 q4_K_M（4-bit 量化）。

## 架構

```mermaid
flowchart LR
    browser([瀏覽器]) -->|13080| webui[webui<br>Open WebUI]
    app([程式]) -->|14000，帶金鑰| gateway
    subgraph ui [ui 網路]
        webui
    end
    webui --> gateway[gateway<br>LiteLLM]
    subgraph main [default 網路]
        gateway -->|平常| vllm[vllm<br>GPU，8100]
        gateway -.->|vLLM 掛掉時| ollama[ollama<br>GPU，11435]
        gateway --> db[(gateway-db<br>金鑰和用量)]
        prometheus[prometheus<br>19090] -->|抓指標| vllm
        prometheus -->|抓指標| gateway
        prometheus -->|送告警| alertmanager[alertmanager<br>19093]
        grafana[grafana<br>13000] -->|查指標| prometheus
    end
```

數字是這台電腦上的 port，預設都只綁 `127.0.0.1`。`gateway` 同時接在兩個網路上，`webui` 只碰得到它。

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

vLLM 在 `127.0.0.1:8100`，Ollama 在 `127.0.0.1:11435`，都能用 OpenAI 的 API 格式呼叫。

## 沒有 GPU 也能試

vLLM 和 Ollama 換成假的後端，只會回固定的一句話。Gateway、金鑰、Prometheus 和告警規則都是真的，設定也沒改。要先裝 `uv` 和 Docker Compose 2.24.4 以上。

```bash
uv run scripts/demo.py           # 啟動、驗收、收乾淨，約 3 到 5 分鐘，不含第一次下載映像檔
uv run scripts/demo.py --keep    # 驗收完先不關，會印出可以直接問問題的指令
docker compose -f compose.yaml -f compose.demo.yaml down -v    # 玩完再收掉
```

它會檢查這幾件事，CI 每次也會跑：

- 沒有金鑰或亂填會被擋，一般金鑰只能用 `chat`，超過每分鐘上限就回 429。
- 強制關掉 vLLM 後，每秒送 1 個請求，20 個全部由 Ollama 回答成功。
- vLLM 恢復後，流量會自動切回去，中間沒有失敗。

每個回答開頭都有 `[vllm]` 或 `[ollama]`，看得出是誰答的。容器、資料和 port 都跟正式的分開，Gateway 在 `127.0.0.1:24000`。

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

只有一個人用的時候，兩邊差不多，量化過的 Ollama 還更快。

人一多，差別就出來了。vLLM 的總產出一直往上，32 個人同時問，第一個字也不到 0.3 秒就出來。Ollama 如果一次只處理 1 個，總產出就卡在那裡，其他人都在排隊。把 `OLLAMA_NUM_PARALLEL` 調高會好很多，但會多佔 GPU 記憶體。

## API Gateway

用 LiteLLM 當入口。每個人拿自己的金鑰，呼叫 `chat` 這個模型。平常由 vLLM 回答，vLLM 掛了就自動換 Ollama。

```bash
./scripts/init_gateway_env.sh                       # 第一次用：產生密碼，存在 gateway.env
docker compose up -d vllm ollama gateway
# 先把備援模型載好，不然切過去時要多等它載入
curl -s http://127.0.0.1:11435/api/generate -d '{"model":"qwen3:4b-instruct-2507-q4_K_M","keep_alive":-1}'

uv run scripts/check_gateway.py                     # 驗收：該擋的有沒有擋
export GATEWAY_KEY=$(uv run scripts/gateway_key.py my-app --rpm 60 --tpm 50000)
uv run scripts/ask.py "什麼是 API Gateway？" gateway
```

管理畫面在 http://127.0.0.1:14000/ui ，帳號 `admin`，密碼是 `gateway.env` 裡的 `LITELLM_MASTER_KEY`。

| 項目 | 怎麼做 |
|---|---|
| 金鑰 | 每個人或每個程式一把，只能用 `chat`，可以設到期日 |
| 用量上限 | 限制每把金鑰每分鐘的次數（rpm）和 tokens（tpm），超過就回 429 |
| 紀錄 | 只記誰用了多少，不存問答內容 |
| 備援 | vLLM 和 Ollama 都叫 `chat`，用 `order` 排先後 |

經過 Gateway，一個人用時第一個字慢 0.009 秒；32 個人同時用時，總產出從每秒 2,100 tokens 降到 1,689。

備援演練：把 vLLM 強制關掉、不開回來，然後每秒送 1 個請求，共 40 個。Ollama 的模型已經先載好，40 個全部由它回答成功。

剛關掉的前 7 秒，請求要等 4 到 5 秒，之後降到約 0.2 秒。Gateway 每 30 秒會回頭試一次 vLLM，剛好碰到的請求也會多等約 4 秒。vLLM 恢復後，流量會自動切回去。

vLLM 掛掉的當下，已經在串流回答的請求救不回來：HTTP 狀態還是 200，但答到一半會收到一個 `error`，用戶端要自己重送。

LiteLLM 在 2026 年兩次被人放進惡意版本，所以映像檔用 sha256 固定，升級前先驗證官方簽章：

```bash
docker run --rm ghcr.io/sigstore/cosign/cosign:v3.1.7 verify \
  --certificate-identity https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  ghcr.io/berriai/litellm@sha256:82cf850efed986f1ccef9a0b1d4c05b142636a33c13fca14e740fe7d0e1ce735
```

## 聊天網頁

用 Open WebUI，網址是 http://127.0.0.1:13080 。它走 Gateway，有自己的金鑰，所以用量會分開記，vLLM 掛了也照樣能聊。

```bash
uv run scripts/init_webui_env.py        # 第一次用，Gateway 要先開著
docker compose up -d webui
grep ADMIN webui.env                    # 登入帳號和密碼
```

- 它在獨立的網路裡，只連得到 Gateway，碰不到模型、資料庫和監控。
- 內建工具不能開。一開，每次都會多送約 8,000 tokens 的工具說明，超過 4,096 的上限，連一句話都問不了。
- 從其他電腦用：`WEBUI_BIND=<這台的 IP> docker compose up -d webui`。

## Kubernetes

用 k3d 把 Kubernetes（k3s）整個跑在一個 Docker 容器裡，不用動系統設定。要先裝 `k3d` 和 `kubectl`。

```bash
docker compose stop vllm                # 一張卡放不下兩邊的 vLLM
k8s/cluster.sh up                       # 第一次要放 vLLM 映像檔進去，約 5 分鐘；之後約 30 秒
export KUBECONFIG=$PWD/k8s/kubeconfig
kubectl apply -f k8s/vllm.yaml
kubectl rollout status deploy/vllm      # 好了之後在 http://127.0.0.1:18100/v1

uv run scripts/k8s_drill.py update      # 演練：update、crash、bad-update

k8s/cluster.sh down                     # 關掉叢集，保留映像檔（約 35 GB，用 purge 才會刪掉）
docker compose start vllm
```

演練時每秒送 2 個請求，每個約 3 秒才答完，所以不管什麼時候動手，都有請求做到一半：

| 演練 | 發生什麼事 | 失敗／總數 |
|---|---|---|
| `update` | 新 Pod 花約 1 分鐘準備好，接手後才關舊的 | 0／170 |
| `bad-update` | 新版本起不來，舊的繼續服務，再用 `kubectl rollout undo` 退回 | 0／139 |
| `crash` | 模型程式被強制砍掉。只有一個 Pod，等 Kubernetes 重啟，59 秒後恢復 | 67／137 |

更新時不斷線，靠的是這幾個設定：

- `maxUnavailable: 0`、`maxSurge: 1`：新的準備好，才關舊的。
- `startupProbe`、`readinessProbe`：模型載好之前，不送請求給新的 Pod。
- `--shutdown-timeout=60`：vLLM 關閉前，先把手上的請求做完。預設是 0，會直接砍掉。
- GPU 分成 2 個名額：只有一張卡，不分的話新 Pod 排不進去。
- `--kv-cache-memory-bytes`：直接指定 KV cache 要多大。

最後一項是踩過坑才加的。GPU 分成兩個名額，記憶體並沒有跟著隔開。原本用 `--gpu-memory-utilization`，新 Pod 把舊 Pod 佔的記憶體也算成自己用掉的，以為沒空間了，就一直起不來。

監控和 Gateway 接的是 Docker Compose 的 vLLM。

## 監控和告警

```bash
docker compose up -d vllm ollama gateway prometheus alertmanager grafana
python3 scripts/watch_alerts.py      # 另開一個視窗看，告警狀態一變就會印出來

# 演練一：塞爆請求
uv run scripts/loadtest.py vllm --label drill-overload --levels 400 --max-tokens 512 --rounds 1
# 演練二：直接砍掉
docker kill llm-serving-lab-vllm-1
```

| 服務 | 用途 | 網址 |
|---|---|---|
| Grafana | 儀表板 | http://localhost:13000 |
| Prometheus | 收指標、判斷告警 | http://localhost:19090 |
| Alertmanager | 看目前的告警、設靜音 | http://localhost:19093 |

- 這三個服務都不用登入，連得到 Alertmanager 的人就能設靜音，所以預設只有這台電腦能開。
- 從其他電腦看：`MONITORING_BIND=<這台的 IP> docker compose up -d prometheus alertmanager grafana`。只在信任的網路裡這樣開。
- 這樣開之後，這台的 `localhost` 和 `127.0.0.1` 會連不上，`watch_alerts.py` 也不能用。看完拿掉 `MONITORING_BIND`，再跑一次同樣的指令就會改回來。

| 告警 | 什麼時候響 |
|---|---|
| `GatewayDown` | 抓不到 Gateway，持續 1 分鐘 |
| `VLLMDown` | 抓不到 vLLM，持續 1 分鐘 |
| `VLLMQueueHigh` | 排隊超過 10 個請求，持續 1 分鐘 |
| `VLLMSlowFirstToken` | 第一個字的 p95 延遲超過 2 秒，持續 1 分鐘 |

告警響了怎麼處理、演練的結果，都寫在 [docs/SOP.md](docs/SOP.md)。

![兩場演練時的儀表板](docs/dashboard.png)

## 怎麼量的

- 每個請求最多輸出 128 tokens，temperature 為 0，時間都從用戶端量。
- 同時 1、4 個請求時，每輪送 8 個；16、32 個時，每輪就送 16、32 個。
- 每種人數先暖機一輪，不計分，再測三輪，總產出取中位數。只有「Ollama fp16，一次 1 個」是測一輪。
- 每個問題開頭的編號都不同，免得後面的請求用到前面的快取，測出來變快。
- 每個問題都只有一句話。
