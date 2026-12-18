# vLLM 告警處理 SOP

先看兩個地方：[Grafana 儀表板](http://127.0.0.1:13000/d/vllm-lab) 看影響多大，[Alertmanager](http://127.0.0.1:19093) 看響了哪幾條。

照這個順序做：**確認影響 → 留下證據 → 恢復服務 → 找原因。** 一重啟就看不到當時的狀況了，所以先存 log。

```bash
docker compose logs --tail 300 vllm > /tmp/vllm-$(date +%H%M).log
```

## GatewayDown

聊天網頁和拿金鑰的程式都走 Gateway，它一掛，大家都不能用，所以最先處理。

1. 看容器狀態和最後的 log：`docker compose ps -a gateway gateway-db`、`docker compose logs --tail 50 gateway`。
2. 先確認 `gateway-db` 是 healthy。金鑰存在資料庫裡，資料庫沒起來，Gateway 也不會啟動。
3. 重啟：`docker compose up -d gateway`，等 `curl -f http://127.0.0.1:14000/health/readiness` 成功。
4. 恢復後跑 `uv run scripts/check_gateway.py`，確認金鑰和用量限制還有效。

使用者回報 429 時，先看錯誤內容：
- 有 `Rate limit exceeded`：這把金鑰用超過上限。
- 有 `No deployments available`：vLLM 和 Ollama 都連不上，照 VLLMDown 處理。

## VLLMDown

Prometheus 連續 1 分鐘抓不到 vLLM。這時排隊和延遲的數字也會一起消失。

1. 看容器還在不在、怎麼結束的：
   `docker inspect -f '{{.State.Status}} exit={{.State.ExitCode}} OOM={{.State.OOMKilled}}' llm-serving-lab-vllm-1`
   - `exited`、OOM 是 `true`：主機記憶體不夠。
   - `exited`、exit 137、OOM 是 `false`：被強制關掉，例如有人執行 kill，或關閉時等太久。
   - `running`：程式還在，但沒有回應，看 log 最後幾行。
2. 看 GPU 有沒有被別的程式佔走：`nvidia-smi`。
3. 重啟：`docker compose up -d vllm`，等 `curl -f http://127.0.0.1:8100/health` 成功。
4. 如果是剛改完設定或換完版本才掛：用 `git diff` 看改了什麼，退回上一版的 `compose.yaml` 再啟動。

走 Gateway 的請求會自動換 Ollama 回答，人多時會變慢。

如果是自己要重啟，先在 Alertmanager 設靜音（silence），免得告警亂響。

## VLLMQueueHigh

排隊的請求超過 10 個，持續 1 分鐘。

1. 看 KV cache 用量：
   - 接近 100%：KV cache 放不下了，通常是請求太多，或輸入、輸出太長。看 log 的 `Preemptions` 有沒有一直增加。
   - 還很低：看「處理中」是不是卡在 `--max-num-seqs` 的上限。
2. 找出請求是誰送的。如果是某一個人或程式突然暴增，先限制它。
3. 先撐過去：調低每個請求的輸出上限（`max_tokens`）。
4. 之後要根治：調高 `VLLM_GPU_UTIL`，多留一點給 KV cache；或換量化模型、加 GPU。
5. 也可以設 `--max-num-queued-reqs`，排隊超過就直接拒絕新請求，先顧好已經在處理的（未演練）。

## VLLMSlowFirstToken

最近 2 分鐘，第一個字的 p95 延遲超過 2 秒，持續 1 分鐘。

1. 排隊告警也在響：延遲是排隊造成的，照 VLLMQueueHigh 處理。
2. 沒有人排隊：看是不是輸入變長了，或 GPU 被別的程式搶走（`nvidia-smi`）。
3. 剛換過模型或參數：先退回上一版。

這條看的是最近 2 分鐘的資料，所以問題解決後還會再響一下。

## Kubernetes 上的 vLLM 起不來

先執行 `export KUBECONFIG=$PWD/k8s/kubeconfig`。

1. 用 `kubectl get pods` 看狀態：
   - `Pending`：排不進去，常見原因是 GPU 名額用完了。用 `kubectl describe pod <名稱>` 看最下面的事件。
   - `CrashLoopBackOff`：一啟動就掛，一直重來。用 `kubectl logs <名稱> --previous` 看上次怎麼掛的。
   - `Running` 但 `0/1`：還在載模型，正常約 1 分鐘。
2. 如果是剛更新完才壞，先退回上一版再查：`kubectl rollout undo deploy/vllm`。Kubernetes 不會自己退回，不管它的話，壞掉的 Pod 會一直重啟。
3. 看到 `No available memory for the cache blocks`，就是 GPU 記憶體不夠，用 `nvidia-smi` 看還有誰在用。

## 演練紀錄

2026-12-18，RTX 3090、`Qwen3-4B-Instruct-2507`、`VLLM_GPU_UTIL=0.5`。

| 演練 | 多久響 | 多久恢復 |
|---|---|---|
| 同時丟 400 個請求，各輸出 512 tokens | 延遲 74 秒、排隊 78 秒 | 98 秒處理完，排隊告警解除；延遲告警 204 秒解除 |
| 直接 `docker kill` vLLM | 72 秒 | 重啟後 44 秒恢復健康，再 11 秒解除告警 |

第一場的請求全部成功，但 KV cache 滿了，vLLM 為了騰位置，中途暫停請求 854 次（preemption），最慢的等了 74 秒才看到第一個字。這種狀況只看錯誤率是看不出來的。
