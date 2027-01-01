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
        if registration_changed(data["accounts"].get(alias, {}), old):
            raise RuntimeError("Account changed during sign-in. Retry.")
        register(data, alias, account)


def activate(data, alias, kind):
    previous = data.get("active")
    if previous != alias:
        data["accounts"][alias]["switched_in_at"] = time.time()
    if previous and previous != alias:
        data["last_change"] = dict(
            previous=previous, current=alias, kind=kind, at=time.time()
        )
    data["active"] = alias


def registration_changed(current, old):
    # Usage metadata can change while a browser login is pending.
    return any(
        current.get(k) != old.get(k)
        for k in ("session", "sub", "email", "client_id", "authorized_at")
    )


def register(data, alias, account):
    data["accounts"][alias] = dict(account, authorized_at=time.time())
    activate(data, alias, "login")


def limited(user, sample, now):
    at = user.get("api_limit_at")
    return bool(at and (now < at + 300 or sample.get("at", 0) <= at))


def health(user):
    if not user.get("session"):
        return "signed_out"
    if user.get("oauth_invalid"):
        return "oauth"
    if user.get("api_limit_at"):
        return "limit"
    if user["session"].get("expires", float("inf")) <= time.time() + 90:
        return "renew"
    return "saved"


def record_outcome(alias, started, outcome, detail=None):
    """Ignore late results from older calls or a previous authorization."""
    with registry() as data:
        user = data["accounts"].get(alias)
        if (
            not user
            or not user.get("session")
            or started < max(user.get("authorized_at", 0), user.get("outcome_at", 0))
        ):
            return
        apply_outcome(user, started, outcome, time.time())
        if detail:
            user["limit_detail"] = detail


def apply_outcome(user, started, outcome, now):
    user["outcome_at"] = started
    if outcome == "authentication":
        user["oauth_invalid"] = True
    elif outcome == "plan_limit":
        user.pop("limit_detail", None)
        user["api_limit_at"] = now
        user["limit_window_start"] = user.get("switched_in_at", 0)
    elif outcome == "ok":
        user.pop("oauth_invalid", None)
        if user.pop("api_limit_at", None):
            user["verified_at"] = now
        user.pop("limit_window_start", None)
        user.pop("limit_detail", None)


def switch(alias):
    with registry() as data:
        activate(data, selected(data, alias), "manual")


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
