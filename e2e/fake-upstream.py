"""Fake OpenAI-compatible chat upstream. Behaviour is chosen by the requested model.
Appends one line per request (model) to the count file. No real provider is involved."""
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, COUNT = int(sys.argv[1]), sys.argv[2]
MSG = "This request was blocked by our safety systems. Reason: Potentially unintended activity."
SAFETY = {"message": MSG, "type": "invalid_request_error", "code": "misalignment_policy_violation"}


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
            ids = ["safety-stream", "ok-model", "slow-403"]
            self._json(200, {"object": "list", "data": [{"id": i, "object": "model"} for i in ids]})
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        model = str(body.get("model", ""))
        with open(COUNT, "a") as f:
            f.write(model + "\n")
        if "slow-403" in model:
            time.sleep(2.5)
            self._json(403, {"error": SAFETY})
            return
        if "safety-stream" in model:
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            self.wfile.write(f"data: {json.dumps({'error': SAFETY})}\n\n".encode())
            self.wfile.flush()
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        chunk = {"id": "c1", "object": "chat.completion.chunk", "model": model,
                 "choices": [{"index": 0, "delta": {"role": "assistant", "content": "OK"}, "finish_reason": None}]}
        done = {"id": "c1", "object": "chat.completion.chunk", "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        for c in (chunk, done):
            self.wfile.write(f"data: {json.dumps(c)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
