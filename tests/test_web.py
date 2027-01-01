import base64
import threading
import time
from unittest.mock import Mock

import pytest
import requests

from vlm_gateway import accounts, usage, web


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setattr(accounts, "ROOT", tmp_path / "profiles")
    with accounts.registry() as data:
        for name in ["A", "B"]:
            data["accounts"][name] = dict(
                email=name + "@example.com",
                session=dict(access="private-test-credential"),
            )
        data["active"] = "A"
    with web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler) as server:
        server.login = web.Login(server.server_port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"

        def post(action, origin=url, **data):
            return requests.post(
                url + "/api/" + action,
                json=data,
                headers={"Origin": origin, "X-VLM": "1"},
                timeout=3,
            )

        try:
            yield url, post
        finally:
            server.shutdown()
            thread.join()


def test_dashboard(site):
    url, post = site
    assert "ChatGPT-Plan-to-API" in requests.get(url, timeout=3).text
    assert 'data-tab="settings"' not in requests.get(url, timeout=3).text
    assert post("cockpit-jobs").status_code == 400
    assert requests.get(url + "/accounts.json", timeout=3).status_code == 404
    assert post("switch", origin="http://other.invalid", name="B").status_code == 403
    assert post("status").json()["active"] == "A"
    assert post("switch", name="B").ok
    assert post("quota", name="B", short=101, week=5).status_code == 400
    assert post("quota", name="B", short=0, week=5).ok
    usage.record(
        "B",
        "vision",
        time.monotonic(),
        True,
        {"input_tokens": 20, "output_tokens": 2, "total_tokens": 22},
    )
    r = post("status", days=1)
    assert "private-test-credential" not in r.text
    result = r.json()
    assert result["active"] == "B"
    assert result["accounts"][1]["quota"]["short"] == 0
    assert result["accounts"][0]["quota"] is None
    assert result["points"][0]["t"] == result["rows"][0]["total"] == 22


def test_opt_in_cockpit(site, monkeypatch):
    url, post = site
    monkeypatch.setattr(web.Login, "cockpit", True, raising=False)
    html = requests.get(url, timeout=3).text
    assert 'data-tab="settings"' in html and 'src="/cockpit.js"' in html
    assert post("cockpit-on", name="A").ok
    assert post("cockpit-jobs", origin="http://example.org").status_code == 403
    job = post("cockpit-jobs").json()["jobs"][0]
    patch = dict(name="A", ticket=job["ticket"], at=int(time.time()))
    assert (
        post("cockpit-push", **patch, short=dict(value=101, reset=None)).status_code
        == 400
    )
    assert post("cockpit-push", **patch, short=dict(value=0, reset=None)).ok
    status = post("status").json()["accounts"][0]["cockpit"]
    assert status["sample"]["short"]["value"] == 0
    assert "ticket" not in status


def test_multi(site, monkeypatch):
    _, post = site
    client = Mock()
    client.generate.return_value = Mock(output_text="OK", usage=None)
    client.models.list.return_value = [{"slug": "vision"}]
    factory = Mock()
    factory.return_value.__enter__ = Mock(return_value=client)
    factory.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(web, "OpenAI", factory)
    assert post("models", name="B").json()["models"] == ["vision"]
    files = [b"first", b"second"]
    parts = [base64.b64encode(x).decode() for x in files]
    params = dict(name="B", model="vision", prompt="compare", images=parts)
    assert post("ask", **params).json()["text"] == "OK"
    client.generate.assert_called_once_with("compare", model="vision", images=files)
    factory.assert_called_with(account="B")
    params["images"] = parts * 5
    assert post("ask", **params).status_code == 400
    assert post("status").json()["active"] == "A"


def test_login(site, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    url, post = site
    first = post("login", name="first").json()
    second = post("login", name="second").json()

    def params(job):
        value = post("poll", **job).json()
        assert value["state"] == "waiting"
        return parse_qs(urlsplit(value["url"]).query)

    stale = params(first)
    valid = params(second)
    assert stale["state"] != valid["state"]
    replacement = post("login", name="first").json()
    assert post("poll", **first).json()["state"] == "replaced"
    assert post("cancel", **replacement).json()["state"] == "cancelled"

    def callback(p):
        return requests.get(
            url + "/auth/callback",
            params={"code": "test", "state": p["state"]},
            timeout=3,
        )

    assert callback(stale).status_code == 410
    assert valid["redirect_uri"] == [url + "/auth/callback"]
    monkeypatch.setattr(
        web.oauth,
        "finish",
        lambda *_: dict(email="demo@example.org", session={"access": "mock"}),
    )
    assert callback(valid).ok
    assert callback(valid).status_code == 410
    assert post("poll", **second).json()["state"] == "done"


def test_card_order_is_shared_and_does_not_switch_accounts(site):
    _, post = site
    initial = post("status").json()
    assert initial["cardOrder"] == {"version": 0, "names": []}
    saved = post("card-order", version=0, names=["B", "A"]).json()
    assert saved == {"version": 1, "names": ["B", "A"]}
    assert post("card-order", version=0, names=[]).json() == dict(saved, conflict=True)
    with accounts.registry() as data:
        assert data["active"] == "A"
        assert list(data["accounts"]) == ["A", "B"]
        data["accounts"]["C"] = dict(email="c@example.org")
    assert post("status").json()["cardOrder"] == saved
    assert post("card-order", version=1, names=["A", "B"]).status_code == 400
    assert post("card-order", version=1, names=[]).json() == {"version": 2, "names": []}


def test_card_order_validation(site):
    _, post = site
    for names in (None, "AB", ["A"], ["A", "A"], ["A", "unknown"], ["A", {}]):
        assert post("card-order", version=0, names=names).status_code == 400
    assert post("card-order", version=False, names=[]).status_code == 400
    assert (
        post("card-order", origin="http://example.org", version=0, names=[]).status_code
        == 403
    )
    assert post("status").json()["cardOrder"]["version"] == 0
