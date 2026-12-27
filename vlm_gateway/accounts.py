"""Single-user POSIX credential store. Keep all rotating credentials together."""

import fcntl
import json
import os
import re
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import requests

AUTH = "https://auth.openai.com"
API = "https://api.openai.com/v1"
PLAN = "chatgpt.tokens.use.direct"
ROOT = Path.home() / ".config" / "vlm-gateway"


def directory():
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_uid != os.getuid():
        raise RuntimeError("Unsafe configuration directory")
    ROOT.chmod(0o700)
    return ROOT


@contextmanager
def registry():
    path = directory() / "accounts.json"
    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        new = not path.exists()
        data = (
            {"host": uuid.uuid4().urn, "active": None, "accounts": {}}
            if new
            else json.loads(path.read_text())
        )
        before = json.dumps(data)
        yield data
        if new or before != json.dumps(data):
            with tempfile.NamedTemporaryFile(mode="w", dir=ROOT, delete=False) as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, path)


def http():
    session = requests.Session()
    session.auth = lambda req: req
    return session


def exchange(**fields):
    with http() as session:
        r = session.post(
            AUTH + "/api/accounts/oauth/token",
            data=dict(resource=API, **fields),
            timeout=25,
            allow_redirects=False,
        )
    if r.status_code != 200:
        raise RuntimeError(
            f"OAuth HTTP {r.status_code}. Retry plan-api login with the same alias if expired."
        )
    return r.json()


def credentials(tokens, previous=None):
    old = previous or {}
    scopes = tokens.get("scope", tokens.get("scopes", old.get("scopes", [])))
    if isinstance(scopes, str):
        scopes = scopes.split()
    if PLAN not in scopes:
        raise RuntimeError("Missing ChatGPT plan permission. Run plan-api login again.")
    refresh = tokens.get("refresh_token") or old.get("refresh")
    if not refresh or not tokens.get("access_token"):
        raise RuntimeError("Missing renewable session. Run plan-api login again.")
    return dict(
        access=tokens["access_token"],
        refresh=refresh,
        scopes=scopes,
        expires=time.time() + int(tokens["expires_in"]),
    )


def selected(data, alias=None):
    alias = alias or data["active"]
    if not data["accounts"].get(alias, {}).get("session"):
        raise RuntimeError(
            "No signed-in account selected. Run plan-api accounts or plan-api login NAME."
        )
    return alias


def login(alias, *, on_url=None):
    from .oauth import authorize

    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", alias):
        raise ValueError("Use 1-48 letters, digits, _ or - for the alias.")
    with registry() as data:
        old = data["accounts"].get(alias, {})
        host = data["host"]
    account = authorize(host, old, on_url=on_url)
    with registry() as data:
        if data["accounts"].get(alias, {}) != old:
            raise RuntimeError("Account changed during sign-in. Retry.")
        data["accounts"][alias] = account
        data["active"] = alias


def switch(alias):
    with registry() as data:
        data["active"] = selected(data, alias)


def access(alias, rejected=None):
    with registry() as data:
        account = data["accounts"][selected(data, alias)]
        s = account["session"]
        if time.time() + 90 >= s["expires"] or rejected == s["access"]:
            tokens = exchange(
                grant_type="refresh_token",
                client_id=account["client_id"],
                refresh_token=s["refresh"],
            )
            s = account["session"] = credentials(tokens, s)
        return s["access"]


def logout(alias):
    confirmed = False
    with registry() as data:
        account = data["accounts"][selected(data, alias)]
        data.get("cockpit", {}).pop(selected(data, alias), None)
        session = account.pop("session")
        if data["active"] == alias:
            data["active"] = None
        with http() as client:
            for wait in (0, 1, 2):
                time.sleep(wait)
                try:
                    r = client.post(
                        AUTH + "/api/accounts/oauth/revoke",
                        data=dict(
                            token=session["refresh"],
                            token_type_hint="refresh_token",
                            client_id=account["client_id"],
                        ),
                        timeout=8,
                        allow_redirects=False,
                    )
                    confirmed = r.status_code == 200
                    if r.status_code < 500:
                        break
                except requests.RequestException:
                    continue
    return confirmed
