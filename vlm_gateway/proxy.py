"""Optional local adapter for non-streaming OpenAI Chat Completions clients."""

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import OpenAI
from .client import failure_kind
from .web import MAX


def failure(exc):
    status = getattr(exc, "status_code", None)
    kind = failure_kind(exc)
    if kind in ("plan_limit", "rate_limit"):
        return 429, "quota_or_rate_limit"
    if str(exc).startswith("Reauthorize the selected account"):
        return 401, "upstream_authorization"
    if kind in ("authentication", "permission"):
        return (401 if kind == "authentication" else 403), "upstream_authorization"
    if (
        isinstance(exc, TimeoutError)
        or status == 503
        or str(exc).startswith("No eligible replacement")
    ):
        return 503, "temporarily_unavailable"
    if (
        isinstance(exc, (ValueError, KeyError, TypeError, AttributeError))
        or status == 400
    ):
        return 400, "invalid_request"
    return 502, "upstream_error"


class Adapter(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, status, code):
        self.reply(
            status, {"error": {"message": code, "code": code, "type": "gateway_error"}}
        )

    def handle_api(self):
        if self.headers.get(
            "Host"
        ) != f"127.0.0.1:{self.server.server_port}" or self.headers.get("Origin"):
            return self.error(403, "local_sdk_only")
        if not hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), self.server.auth
        ):
            return self.error(401, "invalid_local_key")
        if (self.command, self.path) not in {
            ("GET", "/v1/models"),
            ("POST", "/v1/chat/completions"),
        }:
            return self.error(404, "unsupported_endpoint")
        if not self.server.slots.acquire(False):
            return self.error(503, "busy")
        try:
            if self.command == "POST":
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX:
                    return self.error(413, "invalid_size")
                self.connection.settimeout(15)
                args = json.loads(self.rfile.read(size))
                if (
                    not isinstance(args, dict)
                    or not args.get("model")
                    or not isinstance(args.get("messages"), list)
                    or args.get("stream")
                ):
                    raise ValueError
                if "reasoning_effort" in args:
                    args["reasoning"] = {"effort": args.pop("reasoning_effort")}
            with OpenAI(account=self.server.alias) as client:
                if self.command == "GET":
                    data = {
                        "object": "list",
                        "data": [
                            {
                                "id": m["slug"],
                                "object": "model",
                                "owned_by": "openai",
                                "created": 0,
                            }
                            for m in client.models.list()
                        ],
                    }
                else:
                    data = client.chat.completions.create(**args).model_dump()
        except Exception as exc:
            return self.error(*failure(exc))
        finally:
            self.server.slots.release()
        self.reply(200, data)

    do_GET = do_POST = handle_api


def make_server(port, account, workers, key):
    if not key or len(key) < 24 or not key.isascii() or not key.isalnum():
        raise ValueError(
            "Set PLAN_PROXY_KEY to a random alphanumeric value (24+ characters)"
        )
    server = ThreadingHTTPServer(("127.0.0.1", port), Adapter)
    server.auth = ("Bearer " + key).encode()
    server.alias = account
    server.slots = threading.BoundedSemaphore(workers)
    return server


def serve_proxy(port, account, workers):
    with make_server(port, account, workers, os.getenv("PLAN_PROXY_KEY")) as server:
        print(
            f"Chat Completions adapter http://127.0.0.1:{server.server_port}/v1",
            flush=True,
        )
        server.serve_forever()
