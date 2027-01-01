"""Loopback-only management console for one local OS user."""

import base64
import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import OpenAI, accounts, oauth, usage
from .client import failure_kind

STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html"),
    "/cockpit.js": ("cockpit.js", "text/javascript"),
    "/card-order.js": ("card-order.js", "text/javascript"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
MAX = 28 * 1024 * 1024


def card_order(data):
    pref = data.get("card_order", {})
    return dict(
        version=pref.get("version", 0),
        names=[name for name in pref.get("names", []) if name in data["accounts"]],
    )


def save_card_order(payload):
    version, names = payload.get("version"), payload.get("names")
    if type(version) is not int or version < 0 or not isinstance(names, list):
        raise ValueError
    with accounts.registry() as data:
        current = card_order(data)
        if version != current["version"]:
            return dict(current, conflict=True)
        if names and (
            len(names) != len(data["accounts"])
            or not all(isinstance(n, str) for n in names)
            or set(names) != set(data["accounts"])
        ):
            raise ValueError
        data["card_order"] = dict(version=version + 1, names=names)
        return card_order(data)


def snapshot(days):
    with accounts.registry() as data:
        users = [
            dict(
                name=k,
                email=v["email"],
                signed=bool(v.get("session")),
                health=accounts.health(v),
                quota=data.get("quotas", {}).get(k),
            )
            for k, v in data["accounts"].items()
        ]
        active = data["active"]
        change = data.get("last_change")
        order = card_order(data)
    return dict(
        active=active,
        accounts=users,
        change=change,
        cardOrder=order,
        **usage.overview(days),
    )


def message(exc):
    code = getattr(exc, "status_code", None) or getattr(
        getattr(exc, "response", None), "status_code", None
    )
    kind = failure_kind(exc)
    if kind == "plan_limit":
        return "套餐用量受限或暂不可用，请在 ChatGPT 检查额度和授权。"
    if code == 429:
        return "请求受限，请稍后重试并检查套餐额度。"
    if kind in ("authentication", "permission") or "OAuth HTTP" in str(exc):
        return "授权失效或访问受限，请重新授权并确认模型权限。"
    if code == 400:
        return "请求未被接受，请检查模型是否支持图片及输入格式。"
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return "请检查账号别名、模型、图片格式及输入范围。"
    return "操作未完成，请检查网络、授权和本地服务。"


class Login:
    def __init__(self, port=8765):
        self.redirect = f"http://127.0.0.1:{port}/auth/callback"
        self.lock = threading.RLock()
        self.jobs = {}
        self.pending = {}

    def end(self, key, reason):
        item = self.pending.pop(key)
        self.jobs[key] = (reason, time.monotonic() + 90)
        return item

    def sweep(self):
        with self.lock:
            now = time.monotonic()
            for k, item in list(self.pending.items()):
                if now >= min(item["deadline"], item["lease"]):
                    self.end(k, "expired")
            self.jobs = {k: v for k, v in self.jobs.items() if v[1] > now}

    def start(self, name):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", name):
            raise ValueError
        with self.lock:
            self.sweep()
            for k, item in list(self.pending.items()):
                if item["name"] == name:
                    self.end(k, "replaced")
            if len(self.pending) >= 12:
                raise ValueError
            with accounts.registry() as d:
                state, url, context = oauth.begin(
                    d["host"], d["accounts"].get(name, {}), self.redirect
                )
            now = time.monotonic()
            key = secrets.token_urlsafe(32)
            self.pending[key] = dict(
                name=name,
                csrf=state,
                url=url,
                context=context,
                deadline=now + 300,
                lease=now + 100,
            )
            return {"job": key}

    def poll(self, key, cancel=False):
        with self.lock:
            self.sweep()
            if key in self.pending and cancel:
                self.end(key, "cancelled")
            item = self.pending.get(key)
            if not item:
                return {"state": self.jobs.get(key, ("expired",))[0]}
            item["lease"] = time.monotonic() + 100
            if not item["url"]:
                return {"state": "processing"}
            return {"state": "waiting", "url": item["url"]}

    def receive(self, params):
        with self.lock:
            self.sweep()
            key = next(
                (
                    k
                    for k, v in self.pending.items()
                    if v["csrf"] and v["csrf"] == params.get("state")
                ),
                None,
            )
            if not key:
                return False
            item = self.pending[key]
            item["csrf"] = item["url"] = None
            if "error" in params or not params.get("code"):
                self.end(key, "denied")
                return True
        try:
            result = oauth.finish(item["context"], params)
            with self.lock:
                self.sweep()
                if key not in self.pending:
                    return False
                with accounts.registry() as d:
                    name = item["name"]
                    if accounts.registration_changed(
                        d["accounts"].get(name, {}), item["context"][0]
                    ):
                        raise RuntimeError("Registration changed")
                    accounts.register(d, name, result)
                self.end(key, "done")
        except Exception:  # noqa: BLE001 - never expose OAuth details to the browser
            with self.lock:
                if key in self.pending:
                    self.end(key, "error")
        return True


def dispatch(login, path, p):
    if getattr(login, "cockpit", False):
        from . import cockpit

        if path.startswith("/api/cockpit-"):
            return cockpit.cockpit(path.removeprefix("/api/cockpit-"), p)
    if path == "/api/card-order":
        return save_card_order(p)
    if path == "/api/status":
        result = snapshot(p.get("days", 7))
        if getattr(login, "cockpit", False):
            cockpit.decorate(result["accounts"])
            result["autoSwitch"] = cockpit.auto_switch_status()
        return result
    if path in ("/api/poll", "/api/cancel"):
        return login.poll(p["job"], cancel=path == "/api/cancel")
    name = p["name"]
    if not isinstance(name, str) or not name:
        raise ValueError
    if path == "/api/login":
        return login.start(name)
    if path == "/api/switch":
        accounts.switch(name)
        return {}
    if path == "/api/logout":
        return {"confirmed": accounts.logout(name)}
    if path == "/api/quota":
        values = [p["short"], p["week"]]
        if any(
            v is not None and (type(v) is not int or not 0 <= v <= 100) for v in values
        ):
            raise ValueError
        with accounts.registry() as d:
            if name not in d["accounts"]:
                raise ValueError
            d.setdefault("quotas", {})[name] = (
                dict(short=values[0], week=values[1], at=time.time())
                if values != [None, None]
                else None
            )
        return {}
    if path == "/api/models":
        with OpenAI(account=name) as c:
            return {"models": [m["slug"] for m in c.models.list()]}
    if path == "/api/ask":
        if not p["prompt"].strip() or not p["model"] or len(p["images"]) > 8:
            raise ValueError
        images = [base64.b64decode(img, validate=True) for img in p["images"]]
        if sum(map(len, images)) > 20 * 1024 * 1024:
            raise ValueError
        start = time.monotonic()
        with OpenAI(account=name) as c:
            r = c.generate(p["prompt"], model=p["model"], images=images)
        return dict(
            text=r.output_text,
            usage=r.usage.model_dump() if r.usage else {},
            seconds=round(time.monotonic() - start, 2),
        )
    raise ValueError


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, status, typ, body):
        self.send_response(status)
        self.send_header("Content-Type", typ + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def valid(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        url = urlsplit(self.path)
        if self.valid() and url.path == "/auth/callback":
            params = parse_qs(url.query, keep_blank_values=True)
            ok = all(
                len(v) == 1 for v in params.values()
            ) and self.server.login.receive({k: v[0] for k, v in params.items()})
            msg = (
                "已接收回调，请返回控制台查看授权结果。"
                if ok
                else "链接已失效，请重新授权。"
            )
            return self.send_body(200 if ok else 410, "text/plain", msg.encode())
        if not self.valid() or self.path not in FILES:
            return self.send_error(404)
        file, typ = FILES[self.path]
        body = (STATIC / file).read_bytes()
        if file == "index.html" and getattr(self.server.login, "cockpit", False):
            body = body.replace(
                b"<!--sync-nav-->",
                '<button data-tab="settings">系统设置</button>'.encode(),
            )
            body = body.replace(
                b"<!--sync-panel-->", (STATIC / "settings.html").read_bytes()
            )
            body = body.replace(
                b"<!--sync-js-->", b'<script defer src="/cockpit.js"></script>'
            )
        self.send_body(200, typ, body)

    def do_POST(self):
        if (
            not self.valid()
            or self.headers.get("Origin") != "http://" + self.headers["Host"]
            or self.headers.get("X-VLM") != "1"
            or self.headers.get_content_type() != "application/json"
        ):
            return self.send_error(403)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length <= MAX:
                return self.send_error(413)
            payload = json.loads(self.rfile.read(length))
            result = dispatch(self.server.login, self.path, payload)
            code = 200
        except Exception as exc:
            result = {
                "error": "已有授权正在进行，请完成授权或等待五分钟。"
                if str(exc) == "busy"
                else message(exc)
            }
            code = 400
        self.send_body(code, "application/json", json.dumps(result).encode())


class ConsoleServer(ThreadingHTTPServer):
    def service_actions(self):
        self.login.sweep()


def serve(port, cockpit=False):
    with ConsoleServer(("127.0.0.1", port), Handler) as server:
        server.login = Login(server.server_port)
        server.login.cockpit = cockpit
        print(
            f"ChatGPT-Plan-to-API  http://127.0.0.1:{server.server_port}  (Ctrl+C to stop)",
            flush=True,
        )
        stop = threading.Event()
        if cockpit:
            from . import checks
            from .recovery import worker

            for task, seconds in ((checks.tick, 2), (checks.sessions, 15)):
                threading.Thread(
                    target=checks.worker, args=(stop, task, seconds), daemon=True
                ).start()

            threading.Thread(target=worker, args=(stop,), daemon=True).start()
        try:
            server.serve_forever()
        finally:
            stop.set()
