"""A stand-in for vLLM or Ollama on machines without a GPU.  python3 fake_llm.py <name> <port> <model>

Same OpenAI-compatible API, same model name, same vLLM metric names as the real one.  No model runs:
every answer is a fixed sentence that starts with [name], so the client can see which backend answered.
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

NAME, PORT, MODEL = sys.argv[1], int(sys.argv[2]), sys.argv[3]
PIECES = [f"[{NAME}]", " ", *"這是假的後端，沒有用到模型，回答都一樣。"]      # one piece counts as one token
BUCKETS = [0.01, 0.1, 0.5, 1, 2.5, 5, 10]
lock, running, prompt_tokens, output_tokens, first_token = threading.Lock(), 0, 0, 0, []


def metrics():
    label = f'{{model_name="{MODEL}"}}'
    with lock:
        lines = ["# TYPE vllm:num_requests_running gauge", f"vllm:num_requests_running{label} {running}",
                 "# TYPE vllm:num_requests_waiting gauge", f"vllm:num_requests_waiting{label} 0",
                 "# TYPE vllm:kv_cache_usage_perc gauge", f"vllm:kv_cache_usage_perc{label} 0",
                 "# TYPE vllm:prompt_tokens_total counter", f"vllm:prompt_tokens_total{label} {prompt_tokens}",
                 "# TYPE vllm:generation_tokens_total counter", f"vllm:generation_tokens_total{label} {output_tokens}",
                 "# TYPE vllm:time_to_first_token_seconds histogram"]
        name = "vllm:time_to_first_token_seconds"
        lines += [f'{name}_bucket{{model_name="{MODEL}",le="{b}"}} {sum(t <= b for t in first_token)}' for b in BUCKETS]
        lines += [f'{name}_bucket{{model_name="{MODEL}",le="+Inf"}} {len(first_token)}',
                  f"{name}_count{label} {len(first_token)}", f"{name}_sum{label} {sum(first_token)}"]
    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, status, body, kind="application/json"):
        data = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def event(self, body):
        """One server-sent event as one HTTP chunk, so a killed server shows up as a broken stream."""
        data = f"data: {body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)}\n\n".encode()
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, "", "text/plain")
        elif self.path == "/metrics":
            self.reply(200, metrics(), "text/plain; version=0.0.4")
        elif self.path == "/v1/models":
            self.reply(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": NAME}]})
        else:
            self.reply(404, {"error": {"message": "not found", "code": 404}})

    def do_POST(self):
        global running, prompt_tokens, output_tokens
        start = time.perf_counter()
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/v1/chat/completions" or req.get("model") != MODEL:
            return self.reply(404, {"error": {"message": f"no model {req.get('model')} at {self.path}", "code": 404}})
        limit = req.get("max_tokens") or req.get("max_completion_tokens") or len(PIECES)
        pieces, asked = PIECES[:limit], sum(len(str(m.get("content"))) for m in req["messages"])
        finish = "stop" if len(pieces) == len(PIECES) else "length"
        usage = {"prompt_tokens": asked, "completion_tokens": len(pieces), "total_tokens": asked + len(pieces)}
        base = {"id": f"chatcmpl-{time.time_ns()}", "created": int(time.time()), "model": MODEL}
        with lock:
            running += 1
        try:
            if req.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                base["object"] = "chat.completion.chunk"
                self.event(base | {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]})
            for i, piece in enumerate(pieces):
                time.sleep(0.02)
                if i == 0:
                    with lock:
                        first_token.append(time.perf_counter() - start)
                if req.get("stream"):
                    self.event(base | {"choices": [{"index": 0, "delta": {"content": piece}}]})
            if req.get("stream"):
                self.event(base | {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
                if (req.get("stream_options") or {}).get("include_usage"):
                    self.event(base | {"choices": [], "usage": usage})
                self.event("[DONE]")
                self.wfile.write(b"0\r\n\r\n")
            else:
                self.reply(200, base | {"object": "chat.completion", "usage": usage, "choices": [
                    {"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": "".join(pieces)}}]})
        finally:
            with lock:
                running, prompt_tokens, output_tokens = running - 1, prompt_tokens + asked, output_tokens + len(pieces)


ThreadingHTTPServer(("", PORT), Handler).serve_forever()
