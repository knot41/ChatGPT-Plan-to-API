import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa

from vlm_gateway import OpenAI, cli, oauth, report
from vlm_gateway import accounts as a


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "ROOT", tmp_path / "config")
    with a.registry() as d:
        for name in ["first", "other"]:
            d["accounts"][name] = dict(
                client_id=name,
                email="mock@example.org",
                sub=name,
                session=dict(
                    access=name,
                    refresh="renew",
                    expires=time.time() + 600,
                    scopes=[a.PLAN],
                ),
            )
        d["active"] = "first"


def test_login(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    params = {}

    def browser(line, **kwargs):
        if line.startswith("https:"):
            params.update(parse_qs(urlsplit(line).query))
            uri = params["redirect_uri"][0]

            def callback():
                requests.get(
                    uri
                    + "?"
                    + urlencode(
                        dict(client_id="issued", code="ok", state=params["state"][0])
                    ),
                    timeout=4,
                )

            threading.Thread(target=callback).start()

    def exchange(**kw):
        assert kw["client_id"] == "issued"
        token = jwt.encode(
            dict(
                sub="user",
                iss=a.AUTH,
                aud="issued",
                nonce=params["nonce"][0],
                exp=time.time() + 120,
            ),
            key,
            algorithm="RS256",
        )
        return dict(
            id_token=token,
            access_token="temp",
            refresh_token="rotated",
            scope=a.PLAN,
            expires_in=3600,
        )

    monkeypatch.setattr("builtins.print", browser)
    monkeypatch.setattr(oauth, "exchange", exchange)
    jwks = Mock()
    jwks.return_value.get_signing_key_from_jwt.return_value.key = key.public_key()
    monkeypatch.setattr(jwt, "PyJWKClient", jwks)
    a.login("new")
    assert params["agent_name_hint"] == ["ChatGPT-Plan-to-API"]
    params.clear()
    a.login("new")
    assert params["client_id"] == ["issued"] and "agent_name_hint" not in params
    assert a.access("new") == "temp"
    assert (a.ROOT / "accounts.json").stat().st_mode & 0o777 == 0o600


def test_rotation(monkeypatch):
    with a.registry() as d:
        d["accounts"]["first"]["session"]["expires"] = 0
    refresh = Mock(
        return_value=dict(
            access_token="fresh", refresh_token="updated", expires_in=3600
        )
    )
    monkeypatch.setattr(a, "exchange", refresh)
    with ThreadPoolExecutor(6) as pool:
        assert list(pool.map(a.access, ["first"] * 6)) == ["fresh"] * 6
    refresh.assert_called_once()
    with a.registry() as d:
        assert d["accounts"]["first"]["session"]["refresh"] == "updated"


def test_logout(monkeypatch):
    monkeypatch.setattr(
        requests.Session, "post", Mock(return_value=Mock(status_code=200))
    )
    assert a.logout("first")
    with pytest.raises(RuntimeError):
        OpenAI()
    assert a.access("other") == "other"
    with pytest.raises(RuntimeError):
        a.credentials(dict(scope="openid"))


def sse(event):
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n",
    )


@pytest.fixture
def wire(monkeypatch):
    requests_seen = []

    def handler(req):
        requests_seen.append(req)
        return sse(
            dict(
                type="response.completed",
                sequence_number=1,
                response=dict(
                    id="resp_1",
                    object="response",
                    created_at=100,
                    model="example",
                    status="completed",
                    output=[
                        dict(
                            type="message",
                            role="assistant",
                            content=[
                                dict(type="output_text", text="LEFT", annotations=[])
                            ],
                        )
                    ],
                    usage=dict(
                        input_tokens=12,
                        output_tokens=3,
                        total_tokens=15,
                        input_tokens_details=dict(cached_tokens=2),
                        output_tokens_details=dict(reasoning_tokens=1),
                    ),
                ),
            )
        )

    monkeypatch.setattr(
        httpx.Client, "_transport_for_url", lambda *_: httpx.MockTransport(handler)
    )
    return requests_seen


def test_sdk(wire, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "never-use")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://invalid.example/")
    one = tmp_path / "one.png"
    two = tmp_path / "two.jpg"
    one.write_bytes(b"\x89PNG\r\n\x1a\n1")
    two.write_bytes(b"\xff\xd8\xff2")
    with OpenAI() as client:
        a.switch("other")
        assert (
            client.generate("turn", model="example", images=[one, two]).output_text
            == "LEFT"
        )
        assert str(wire[0].url) == "https://api.openai.com/v1/responses"
        assert wire[0].headers["authorization"] == "Bearer first"
        body = json.loads(wire[0].content)
        assert body["stream"] and not body["store"]
        images = body["input"][0]["content"][1:]
        assert [x["image_url"].split(";")[0] for x in images] == [
            "data:image/png",
            "data:image/jpeg",
        ]
        events = list(
            client.responses.create(input="hello", model="example", stream=True)
        )
        assert events[-1].type == "response.completed"
    with OpenAI() as client:
        r = client.chat.completions.create(
            model="example",
            messages=[
                dict(role="system", content="go"),
                dict(
                    role="user",
                    content=[
                        dict(
                            type="image_url",
                            image_url=dict(url="https://example.org/photo.png"),
                        )
                    ],
                ),
            ],
        )
        assert r.choices[0].message.content == "LEFT"
        assert wire[-1].headers["authorization"] == "Bearer other"
        assert json.loads(wire[-1].content)["input"][0]["role"] == "developer"
    assert report("first")[0]["total"] == 30
    assert report("other")[0]["cached"] == 2


@pytest.mark.parametrize("error", ["failed", "incomplete", "eof"])
def test_failure(monkeypatch, error):
    def handler(req):
        if error == "eof":
            return httpx.Response(200, content="data: [DONE]\n\n")
        return sse(
            dict(type="response." + error, response=dict(error=dict(code="test")))
        )

    monkeypatch.setattr(
        httpx.Client, "_transport_for_url", lambda *_: httpx.MockTransport(handler)
    )
    with OpenAI() as client, pytest.raises(RuntimeError):
        client.responses.create(input="x", model="example")
    assert report()[0]["failed"] == report()[0]["unmetered"] == 1


def test_401(monkeypatch):
    def handler(req):
        if req.headers["authorization"] == "Bearer first":
            return httpx.Response(401)
        assert req.headers["authorization"] == "Bearer fresh"
        return httpx.Response(
            200, json={"models": [{"slug": "test", "visibility": "list"}]}
        )

    monkeypatch.setattr(
        httpx.Client, "_transport_for_url", lambda *_: httpx.MockTransport(handler)
    )
    monkeypatch.setattr(
        a, "exchange", Mock(return_value=dict(access_token="fresh", expires_in=3600))
    )
    with OpenAI() as c:
        assert c.models.list()[0]["slug"] == "test"


def test_cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["vlm", "accounts", "--json"])
    cli.run()
    out = capsys.readouterr().out
    assert "renew" not in out and json.loads(out)[0]["active"] == "*"


def test_terminal_stream_error_and_late_authorization(monkeypatch):
    from vlm_gateway import cockpit

    def handler(req):
        return sse(
            dict(
                type="error",
                sequence_number=1,
                code="usage_limit_reached",
                message="limit",
                param=None,
            )
        )

    monkeypatch.setattr(
        httpx.Client, "_transport_for_url", lambda *_: httpx.MockTransport(handler)
    )
    started = time.time()
    with (
        OpenAI(account="first") as client,
        pytest.raises(RuntimeError, match="usage_limit_reached"),
    ):
        client.responses.create(model="example", input="hi")
    with a.registry() as d:
        assert a.health(d["accounts"]["first"]) == "limit"
        assert cockpit.evaluate(d, "first")["state"] == "empty"
        a.register(d, "first", dict(session={"access": "new"}, email="new@example.org"))
    a.record_outcome("first", started, "authentication")
    with a.registry() as d:
        assert a.health(d["accounts"]["first"]) == "saved"


def test_generic_rate_limit_does_not_block(monkeypatch):
    import openai

    def handler(req):
        return httpx.Response(
            429, json={"error": {"message": "busy", "code": "rate_limit_exceeded"}}
        )

    monkeypatch.setattr(
        httpx.Client, "_transport_for_url", lambda *_: httpx.MockTransport(handler)
    )
    with OpenAI() as client, pytest.raises(openai.RateLimitError):
        client.responses.create(model="example", input="hi")
    with a.registry() as d:
        assert a.health(d["accounts"]["first"]) == "saved"


def test_switch_tracking_and_guard():
    from vlm_gateway import cockpit

    now = time.time()
    a.switch("other")
    a.record_outcome("first", now, "plan_limit")
    with a.registry() as d:
        assert d["last_change"]["kind"] == "manual"
        assert d["active"] == "other"
        d["sync_settings"] = {"auto_switch": True}
        d["cockpit"] = {
            k: dict(
                email="mock@example.org",
                sample=dict(at=now - 1, short=dict(value=90), week=dict(value=50)),
            )
            for k in d["accounts"]
        }
        assert cockpit.auto_switch_status(d)["best_candidate"] is None
        sample = d["cockpit"]["first"]["sample"]
        sample["at"] = now + 1
        assert cockpit.evaluate(d, "first", now + 60)["state"] == "empty"
        assert cockpit.evaluate(d, "first", now + 301)["state"] == "ready"
        d["cockpit"]["other"]["sample"]["short"]["value"] = 0
    assert cockpit.auto_switch_if_needed(now + 301)["account"] == "first"
    with a.registry() as d:
        assert d["last_change"]["kind"] == "auto"
    a.record_outcome("first", now + 302, "authentication")
    with pytest.raises(RuntimeError, match="Reauthorize"):
        cockpit.auto_switch_if_needed(now + 303)


@pytest.mark.parametrize("enabled", [False, True])
def test_recheck_respects_sync_preference(enabled):
    from vlm_gateway import cockpit

    now = time.time()
    with a.registry() as d:
        d["sync_settings"] = {"auto": enabled, "auto_switch": True}
        d["cockpit"] = {
            k: dict(
                email="mock@example.org",
                sample=dict(at=now - 5, short=dict(value=0), week=dict(value=80)),
                next=now + 120,
            )
            for k in d["accounts"]
        }
        d["cockpit"]["other"]["sample"]["at"] = now - 1000
    assert cockpit.auto_switch_if_needed(now)["status"] == "waiting_recovery"
    with a.registry() as d:
        assert (d["cockpit"]["other"]["next"] == 0) is enabled
        assert d["cockpit"]["first"]["next"] == now + 120


def test_standby_check_uses_pinned_sdk_and_ledger(wire):
    from vlm_gateway import cockpit, recovery, usage

    with a.registry() as d:
        d["cockpit"] = {"other": dict(email="mock@example.org")}
        d["sync_settings"] = {"probe_model": "example", "auto_switch": True}
    result = cockpit.cockpit("probe", {"name": "other"})
    assert result["status"] == "ok" and result["tokens"] == 15
    assert len(wire) == 1 and wire[0].headers["Authorization"] == "Bearer other"
    assert usage.report("other")[0]["total"] == 15
    with a.registry() as d:
        assert d["active"] == "first"
        assert not recovery.due(d, "other", time.time(), manual=True)
