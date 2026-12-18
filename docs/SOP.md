# vLLM 告警處理 SOP

先看兩個地方：[Grafana 儀表板](http://127.0.0.1:13000/d/vllm-lab) 看影響多大，[Alertmanager](http://127.0.0.1:19093) 看響了哪幾條。

順序固定：**先確認影響 → 留下證據 → 恢復服務 → 再找原因。** 重啟會清掉現場，所以先存 log。

```bash
docker compose logs --tail 300 vllm > /tmp/vllm-$(date +%H%M).log
```

## GatewayDown

所有請求都會經過 Gateway，它掛掉等於全部停擺，所以最優先處理。

1. 看容器狀態和最後的 log：`docker compose ps -a gateway gateway-db`、`docker compose logs --tail 50 gateway`。
2. 先確認 `gateway-db` 是 healthy。金鑰存在資料庫裡，資料庫沒起來，Gateway 也不會啟動。
3. 重啟：`docker compose up -d gateway`，等 `curl -f http://127.0.0.1:14000/health/readiness` 成功。
4. 恢復後跑 `uv run scripts/check_gateway.py`，確認金鑰和用量限制還有效。

使用者回報 429 時，先看錯誤內容：
- 提到 rate limit：這把金鑰超過用量上限，是正常阻擋。
- `No deployments available`：後端全部連不上，照 VLLMDown 處理。

## VLLMDown

Prometheus 連續 1 分鐘抓不到 vLLM。這時排隊和延遲的指標也會一起消失，圖上沒有異常不代表沒事。

1. 看容器還在不在、怎麼結束的：
   `docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}} OOM={{.State.OOMKilled}}' llm-serving-lab-vllm-1`
   - `exited`、OOM 是 `true`：主機記憶體不夠。
   - `exited`、exit 137、OOM 是 `false`：被強制關掉，例如有人執行 kill，或關閉時等太久。
   - `running`：程序還在但沒回應，看 log 最後幾行。
2. 看 GPU 有沒有被別的程式佔走：`nvidia-smi`。
3. 重啟：`docker compose up -d vllm`，等 `curl -f http://127.0.0.1:8100/health` 成功。
4. 剛改過設定或換過版本才掛掉：用 `git diff` 找出改了什麼，退回上一版的 `compose.yaml` 再啟動。

經過 Gateway 的請求會自動改走 Ollama，使用者還能用，但速度和同時能處理的人數都比較差，所以還是要盡快修好。

計畫中的重啟，先在 Alertmanager 設靜音（silence），免得誤報。

## VLLMQueueHigh

排隊的請求超過 10 個，持續 1 分鐘。

1. 看 KV cache 用量：
   - 接近 100%：記憶體放不下，通常是請求太多，或輸入、輸出太長。看 log 的 `Preemptions` 有沒有一直增加。
   - 還很低：看「處理中」是不是卡在 `--max-num-seqs` 的上限。
2. 找出量從哪裡來。只有一個來源暴增，先限制它。
3. 暫時處理：調低每個請求的輸出上限（`max_tokens`）。
4. 長期處理：調高 `VLLM_GPU_UTIL` 多給 KV cache、換量化模型，或加 GPU。
5. 要保護已經在處理的人，可以設 `--max-num-queued-reqs`，超過就直接拒絕新請求。這一項還沒演練過。

## VLLMSlowFirstToken

最近 2 分鐘，第一個字的 p95 延遲超過 2 秒，持續 1 分鐘。

1. 排隊告警也響：照 VLLMQueueHigh 處理，延遲只是結果。
2. 沒有排隊：看是不是輸入變長，或 GPU 被別的程式搶走（`nvidia-smi`）。
3. 剛換過模型或參數：退回上一版。

它看的是 2 分鐘的資料，問題解決後還會再響一下子才解除。

## 演練紀錄

2026-12-18，RTX 3090、`Qwen3-4B-Instruct-2507`、`VLLM_GPU_UTIL=0.5`。

| 演練 | 多久響 | 多久恢復 |
|---|---|---|
| 同時丟 400 個請求，各輸出 512 tokens | 延遲 74 秒、排隊 78 秒 | 98 秒處理完，排隊告警解除；延遲告警 204 秒解除 |
| 直接 `docker kill` vLLM | 72 秒 | 重啟後 44 秒恢復健康，再 11 秒解除告警 |

第一場的請求全部成功，但 KV cache 滿載，發生 854 次 preemption，最慢的等了 74 秒才看到第一個字。只看錯誤率抓不到這種問題。
