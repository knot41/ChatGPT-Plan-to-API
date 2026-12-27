"""Loopback controls stay available without a working tunnel."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import desktop

state = dict(phase="connecting", due=0, last=0, attempts=0)
retry = threading.Event()
paused = threading.Event()


class Panel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, typ="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", typ + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def valid(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.valid():
            return self.send_error(403)
        if self.path == "/state":
            return self.reply(
                json.dumps(
                    dict(**state, **desktop.settings(), now=int(time.time()))
                ).encode()
            )
        files = {
            "/": ("panel.html", "text/html"),
            "/panel.js": ("panel.js", "text/javascript"),
        }
        if self.path not in files:
            return self.send_error(404)
        file, typ = files[self.path]
        self.reply(Path(__file__).with_name(file).read_bytes(), typ)

    def do_POST(self):
        if (
            not self.valid()
            or self.headers.get("Origin") != "http://" + self.headers["Host"]
            or self.headers.get("X-Plan-Panel") != "1"
        ):
            return self.send_error(403)
        if self.path == "/retry":
            paused.clear()
            retry.set()
        elif self.path == "/pause":
            paused.set()
            retry.clear()
        elif self.path == "/settings":
            try:
                n = int(self.headers["Content-Length"])
                if not 0 < n < 512 or not desktop.configure(
                    json.loads(self.rfile.read(n))
                ):
                    raise ValueError
            except (ValueError, TypeError):
                return self.send_error(400)
        else:
            return self.send_error(404)
        self.reply(b"{}")


def start(port, web_port):
    state["port"] = web_port
    server = ThreadingHTTPServer(("127.0.0.1", port), Panel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
