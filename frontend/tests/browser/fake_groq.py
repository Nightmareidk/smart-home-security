"""A pretend Groq for the browser checks, so they never contact the real Groq, need a key, or use the free quota.

It answers /openai/v1/chat/completions the way Groq does, with a fixed choice for each question in ANSWERS, and records
every request. GET /questions returns the questions, and GET /requests what was sent (the body, and if the right fake key
came with it), so a check can prove what reached the "cloud". It only listens on 127.0.0.1.
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FAKE_KEY = "fake-browser-groq-key"  # cloud.mjs gives the server this; it is not a real key
ANSWERS = {
    "how toasty is it in there": {"kind": "get_environment_status", "focus": "temperature"},
    # Stage 2.3.6: the rules now understand "toasty", so the checks use "balmy" for a question that reaches the model
    "how balmy is it in there": {"kind": "get_environment_status", "focus": "temperature"},
    "anything burning in there": {"kind": "get_fire_and_gas_status", "focus": "none"},
    "crank up the fan": {"kind": "action"},
    "i'd love the fan going a bit faster": {"kind": "action"},  # Stage 2.3.5: an order the rules do not see
    # Stage 2.3.5: weak rule matches, which now reach the model, and a question back (the same choices as fake_ollama.py)
    "how much moisture is in the air": {"kind": "get_environment_status", "focus": "humidity"},
    "is the lamp for the plants on": {"kind": "get_device_status", "focus": "growlight"},
    "is it nice and comfy in there": {"kind": "ambiguous", "first": "room", "second": "summary"},
    "take your time and tell me about the house": {"kind": "get_house_summary", "focus": "none"},
    "think slowly about the house": {"kind": "get_house_summary", "focus": "none"},  # fast here: the local AI is the slow one
    # Stage 2.3.6 (the same choices as fake_ollama.py)
    "how damp is the bathroom": {"kind": "get_environment_status", "focus": "humidity"},
    "is the lamp near the plants on": {"kind": "get_device_status", "focus": "growlight"},
    "how was it in there back then": {"kind": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    "how was it in there yesterday, roughly": {"kind": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    "how was it in there yesterday, more or less": {"kind": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    "how was it in there long ago": {"kind": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    "how was it in there earlier on": {"kind": "history", "metric": "temperature", "period": "unspecified", "statistic": "average", "plant": "all", "compare": "none"},
}
SLOW = {"take your time and tell me about the house": 3.0}  # seconds, to check that nothing else waits for it
LIMITED = "use up the cloud limit"  # answered with a 429, as Groq does when the free limit is reached
requests: list[dict] = []
lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200, headers=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        with lock:
            if self.path == "/questions":
                self.reply([r["question"] for r in requests])
            elif self.path == "/requests":
                self.reply(list(requests))
            else:
                self.reply({"error": {"message": "not found"}}, 404)

    def do_POST(self):
        if self.path != "/openai/v1/chat/completions":
            self.reply({"error": {"message": "not found"}}, 404)
            return
        raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
        request = json.loads(raw)
        question = request["messages"][-1]["content"]
        with lock:
            requests.append({"question": question, "body": raw, "key_ok": self.headers.get("Authorization") == f"Bearer {FAKE_KEY}"})
        key = question.lower().strip(" ?.!")
        if key == LIMITED:
            self.reply({"error": {"message": "Rate limit reached", "type": "tokens"}}, 429, {"retry-after": "120"})
            return
        time.sleep(SLOW.get(key, 0.05))
        choice = {"choice": ANSWERS.get(key, {"kind": "unsupported"})}
        self.reply(
            {
                "id": "chatcmpl-fake", "object": "chat.completion", "created": int(time.time()), "model": request["model"],
                "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(choice)}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1398, "completion_tokens": 33, "total_tokens": 1431, "queue_time": 0.01, "total_time": 0.1,
                          "completion_tokens_details": {"reasoning_tokens": 8}},
            },
            headers={"x-ratelimit-remaining-tokens": "7000", "x-ratelimit-reset-tokens": "1s", "x-ratelimit-remaining-requests": "990"},
        )


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
