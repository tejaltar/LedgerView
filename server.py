"""Serve the browser application and its server-side Groq endpoint."""

import argparse
import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from utils.llm_agent import GroqClient

STATIC = Path(__file__).resolve().parent / "static"
MAX_CHAT_BYTES = 512 * 1024


class AppHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def list_directory(self, path):
        self.send_error(404)
        return None

    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/api/chat":
            self.reply(404, {"error": "Page not found."})
            return
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and origin not in {f"http://{host}", f"https://{host}"}:
            self.reply(403, {"error": "Open chat from the tracker website."})
            return
        if self.headers.get_content_type() != "application/json":
            self.reply(415, {"error": "Chat requires a JSON request."})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_CHAT_BYTES:
            self.reply(413, {"error": "Chat request is too large. Select fewer accounts or start a new chat."})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeError):
            self.reply(400, {"error": "Chat request could not be read."})
            return
        if not isinstance(payload, dict):
            self.reply(400, {"error": "Chat request could not be read."})
            return
        question, metrics = payload.get("question"), payload.get("metrics")
        history = payload.get("history", [])
        if (
            not isinstance(question, str) or not question.strip() or len(question) > 2000
            or not isinstance(metrics, dict) or not metrics
            or not isinstance(history, list) or len(history) > 8
            or any(not isinstance(message, dict) or message.get("role") not in ("user", "assistant")
                   or not isinstance(message.get("content"), str) or len(message["content"]) > 8000
                   for message in history)
        ):
            self.reply(400, {"error": "Enter a question and load statement data before using chat."})
            return
        messages = [{"role": message["role"], "content": message["content"]} for message in history]
        result = GroqClient().answer(question.strip(), metrics, messages)
        if result.error:
            self.reply(503, {"error": result.error})
            return
        self.reply(200, {"answer": result.answer})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), AppHandler) as server:
        print(f"Open http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
