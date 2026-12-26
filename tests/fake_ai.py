"""A small stand-in for an AI service, so tests need no key and no internet.

It speaks the OpenAI protocol. Run it alone with: python tests/fake_ai.py 9009
"""

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

requests: list[dict] = []
behaviour = {"broken_json": 0, "busy": (), "silent": ()}  # "busy": models that answer 503, as Google does under load


def answer_for(prompt: str) -> str:
    if "multiple-choice" in prompt:
        return json.dumps({"title": "Water cycle", "questions": [
            {"question": f"Question {n}: what is $2^{n}$?", "options": [str(2**n), "0", "7", "9"], "answer": 0,
             "explanation": f"It is ${2**n}$."} for n in range(1, 4)
        ]})  # fmt: skip
    if "flashcards" in prompt:
        return "```json\n" + json.dumps({"title": "Cells", "cards": [
            {"front": "What is a cell?", "back": "The basic unit of life."},
            {"front": "What is DNA?", "back": "The molecule that stores genetic information."},
        ]}) + "\n```"  # fmt: skip
    if "study plan" in prompt:
        return json.dumps({"title": "Exam plan", "tasks": [
            {"day": 1, "title": "Read chapter 1", "details": "Make notes", "minutes": 500},
            {"day": 99, "title": "Revise", "details": "", "minutes": 20},
        ]})  # fmt: skip
    return (
        "## Photosynthesis\n\nPlants turn **light** into energy [1]. Books cost $5 and $10.\n\n"
        "The energy is $E = h\\nu$ and\n\n$$6CO_2 + 6H_2O \\rightarrow C_6H_{12}O_6 + 6O_2$$\n\n"
        "```python\ndef add(a, b):\n    return a + b  # sum\n```\n\n| Part | Job |\n|---|---|\n| Leaf | Light |\n\n"
        '<img src=x onerror="window.hacked=1"><script>window.hacked=1</script>[link](javascript:alert(1))\n\nDoes this make sense?'
    )


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def reply(self, status: int, data: dict):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(200, {"object": "list", "data": [{"id": "models/fake-1", "object": "model"}]})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append(data)
        if self.headers["Authorization"] == "Bearer wrong":
            return self.reply(401, {"error": {"message": "bad key"}})
        if data["model"] in behaviour["busy"]:
            return self.reply(503, [{"error": {"message": "This model is experiencing high demand."}}])
        if data["model"] in behaviour["silent"]:
            time.sleep(1)
        prompt = data["messages"][-1]["content"]
        if isinstance(prompt, list):
            prompt = prompt[1]["text"]
        text = answer_for(prompt)
        if data.get("response_format") and behaviour["broken_json"]:
            behaviour["broken_json"] -= 1
            text = '{"title": '
        if not data.get("stream"):
            return self.reply(200, {"id": "1", "object": "chat.completion", "created": 0, "model": "fake-1", "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]})  # fmt: skip
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        if "slow" in prompt:
            text = "word " * 400
        try:
            for start in range(0, len(text), 12):
                part = {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "fake-1", "choices": [
                    {"index": 0, "delta": {"content": text[start : start + 12]}, "finish_reason": None}]}  # fmt: skip
                self.wfile.write(f"data: {json.dumps(part)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.03 if "slow" in prompt else 0.002)
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            pass  # The app closed the connection because the student pressed Stop.
        self.close_connection = True


def start(port: int = 0) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    start(int(sys.argv[1])).serve_forever()
