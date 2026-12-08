"""A pretend Ollama for the browser checks, so they never depend on a real model or a GPU.

It answers /api/chat the way Ollama does, with a fixed choice for each question in ANSWERS, and records every question.
GET /questions returns them, so a check can prove that a question never reached the model. It only listens on 127.0.0.1.
The real model is measured separately (backend/tools/llm_eval.py).
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWERS = {
    "how toasty is it in there": {"intent": "read_only", "tool": "get_environment_status", "focus": "temperature"},
    # Stage 2.3.6: the rules now understand "toasty", so the checks use "balmy" for a question that reaches the model
    "how balmy is it in there": {"intent": "read_only", "tool": "get_environment_status", "focus": "temperature"},
    "anything burning in there": {"intent": "read_only", "tool": "get_fire_and_gas_status", "focus": "none"},
    "is the lamp lit up": {"intent": "read_only", "tool": "get_device_status", "focus": "light"},
    "crank up the fan": {"intent": "action"},
    "i'd love the fan going a bit faster": {"intent": "action"},  # Stage 2.3.5: an order the rules do not see
    # Stage 2.3.5: weak rule matches, which now reach the model, and a question back
    "how much moisture is in the air": {"intent": "read_only", "tool": "get_environment_status", "focus": "humidity"},
    "is the lamp for the plants on": {"intent": "read_only", "tool": "get_device_status", "focus": "growlight"},
    "is it nice and comfy in there": {"intent": "ambiguous", "first": "room", "second": "summary"},
    "ponder the moisture in the air": {"intent": "read_only", "tool": "get_environment_status", "focus": "humidity"},
    "take your time and tell me about the house": {"intent": "read_only", "tool": "get_house_summary", "focus": "none"},
    "think slowly about the house": {"intent": "read_only", "tool": "get_house_summary", "focus": "none"},
    # Stage 2.3.6: "moisture in the air" and "the lamp for the plants" are clear to the rules now; these are still weak
    "how damp is the bathroom": {"intent": "read_only", "tool": "get_environment_status", "focus": "humidity"},
    "is the lamp near the plants on": {"intent": "read_only", "tool": "get_device_status", "focus": "growlight"},
    "ponder how damp the bathroom is": {"intent": "read_only", "tool": "get_environment_status", "focus": "humidity"},
    # Stage 2.3.6: unclear questions about the past: a history request, or one without a period (JARVIS asks which)
    "how was it in there back then": {"intent": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    # these two name the period, so the server uses the model's "yesterday"; the two above do not, so it asks which period
    "how was it in there yesterday, roughly": {"intent": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    "how was it in there yesterday, more or less": {"intent": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    "how was it in there long ago": {"intent": "history", "metric": "temperature", "period": "yesterday", "statistic": "average", "plant": "all", "compare": "none"},
    "how was it in there earlier on": {"intent": "history", "metric": "temperature", "period": "unspecified", "statistic": "average", "plant": "all", "compare": "none"},
}
# Seconds, to check that nothing else waits for it. "think slowly" is longer than automatic mode gives the local AI.
SLOW = {"take your time and tell me about the house": 3.0, "think slowly about the house": 4.0,
        "ponder the moisture in the air": 2.0,  # a weak question that takes a while (Stage 2.3.5)
        "ponder how damp the bathroom is": 2.0, "how was it in there yesterday, more or less": 2.0}  # Stage 2.3.6
questions: list[str] = []
lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/questions":
            with lock:
                self.reply(list(questions))
        else:
            self.reply({"error": "not found"}, 404)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not request["messages"]:
            self.reply({"model": request["model"], "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "load"})
            return
        question = request["messages"][-1]["content"]
        with lock:
            questions.append(question)
        key = question.lower().strip(" ?.!")
        time.sleep(SLOW.get(key, 0.05))
        choice = ANSWERS.get(key, {"intent": "unsupported"})
        self.reply({"model": request["model"], "message": {"role": "assistant", "content": json.dumps(choice)}, "done": True,
                    "done_reason": "stop", "total_duration": 50_000_000, "load_duration": 1_000_000, "prompt_eval_count": 818,
                    "prompt_eval_duration": 10_000_000, "eval_count": 22, "eval_duration": 30_000_000})


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
