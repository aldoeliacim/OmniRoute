"""Fake OpenAI-compatible chat upstream that records each request body it receives.
Writes <capture-dir>/<n>.json per POST. No real provider is involved."""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, CAPTURE = int(sys.argv[1]), sys.argv[2]
os.makedirs(CAPTURE, exist_ok=True)
COUNTER = [0]


class H(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - BaseHTTPRequestHandler signature
        return

    def _json(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._json(200, {"object": "list", "data": [{"id": "capture", "object": "model"}]})
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0))
        COUNTER[0] += 1
        with open(os.path.join(CAPTURE, f"{COUNTER[0]}.json"), "wb") as f:
            f.write(raw)
        self._json(
            200,
            {
                "id": "chatcmpl-capture",
                "object": "chat.completion",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            },
        )


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
