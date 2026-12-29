import base64
import hashlib
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt

from .accounts import API, AUTH, PLAN, credentials, exchange


def begin(host, old, redirect):
    state, nonce, verifier = [secrets.token_urlsafe(48) for _ in range(3)]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    params = dict(
        client_id=old.get("client_id", "dynamic_agent_client"),
        ext_agent_host_id=host,
        response_type="code",
        redirect_uri=redirect,
        resource=API,
        state=state,
        nonce=nonce,
        scope="openid profile email offline_access resource.invoke " + PLAN,
        code_challenge_method="S256",
        code_challenge=challenge.decode().rstrip("="),
    )
    if not old:
        params["agent_name_hint"] = "ChatGPT-Plan-to-API"
    url = AUTH + "/api/accounts/authorize?" + urlencode(params)
    return state, url, (old, nonce, verifier, redirect)


def finish(context, result):
    old, nonce, verifier, redirect = context
    if "error" in result:
        raise RuntimeError("授权未完成 " + result["error"])
    cid = result.get("client_id", old.get("client_id"))
    if not cid or cid == "dynamic_agent_client" or (old and cid != old["client_id"]):
        raise RuntimeError("授权返回的客户端 ID 缺失或不匹配")
    tokens = exchange(
        grant_type="authorization_code",
        client_id=cid,
        code=result["code"],
        code_verifier=verifier,
        redirect_uri=redirect,
    )
    token = tokens["id_token"]
    key = jwt.PyJWKClient(AUTH + "/.well-known/jwks.json").get_signing_key_from_jwt(
        token
    )
    claims = jwt.decode(
        token,
        key.key,
        algorithms=["RS256"],
        audience=cid,
        issuer=AUTH,
        options={"require": ["exp", "sub", "nonce", "aud", "iss"]},
    )
    if claims["nonce"] != nonce or (old and old["sub"] != claims["sub"]):
        raise RuntimeError("登录校验失败或账号与首次授权不一致")
    return dict(
        client_id=cid,
        sub=claims["sub"],
        email=claims.get("email", "-"),
        session=credentials(tokens),
    )


def authorize(host, old, *, on_url=None):
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            params = parse_qs(url.query)
            if url.path != "/auth/callback" or params.get("state") != [state]:
                self.send_error(400)
                return
            result.update({k: v[0] for k, v in params.items() if len(v) == 1})
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(
                b"Callback received. Return to the WSL terminal for results."
            )

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        redirect = f"http://127.0.0.1:{server.server_port}/auth/callback"
        state, url, context = begin(host, old, redirect)
        if on_url:
            on_url(url)
        else:
            print(
                "Continue with ChatGPT · 在本机浏览器打开以下完整链接，5 分钟内完成授权"
            )
            print(url, flush=True)
        server.timeout = 1
        deadline = time.monotonic() + 300
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if not result:
        raise RuntimeError("未收到回调，请检查浏览器是否能连接 WSL 的 127.0.0.1 端口。")
    return finish(context, result)
