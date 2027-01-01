from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vlm_gateway import accounts, checks, cockpit, recovery, usage
from vlm_gateway.client import failure_kind, limit_detail

NOW = 1800000000


@pytest.fixture
def clock(monkeypatch, tmp_path):
    t = [NOW]
    monkeypatch.setattr(accounts, "ROOT", tmp_path / "store")
    monkeypatch.setattr(checks.time, "time", lambda: t[0])
    with accounts.registry() as d:
        for alias in ("a", "b"):
            accounts.register(
                d,
                alias,
                dict(
                    email=alias + "@example.org",
                    session=dict(access="secret", expires=NOW + 500),
                ),
            )
        d["cockpit"] = {
            a: dict(
                email=a + "@example.org",
                sample=dict(
                    at=NOW, short=dict(value=80, reset=NOW + delay), week=dict(value=50)
                ),
            )
            for a, delay in (("a", 300), ("b", 600))
        }
    return t


def book(at=NOW + 30):
    return checks.jobs(dict(action="add", name="a", model="example", at=at))


def test_once(clock, monkeypatch):
    send = Mock(return_value=12)
    monkeypatch.setattr(recovery, "request", send)
    assert "generation" not in book()["jobs"][0]
    assert "problem" in book(NOW + 31)
    checks.tick()
    send.assert_not_called()
    clock[0] += 31
    checks.tick()
    checks.tick()
    send.assert_called_once_with("a", "example")
    assert checks.jobs({})["jobs"][0]["tokens"] == 12
    with accounts.registry() as d:
        assert d["active"] == "b"


@pytest.mark.parametrize(
    "reason", ["cancelled", "expired", "interrupted", "authorization"]
)
def test_skip(clock, monkeypatch, reason):
    send = Mock()
    monkeypatch.setattr(recovery, "request", send)
    job = book()["jobs"][0]
    if reason == "cancelled":
        checks.jobs(dict(action="cancel", id=job["id"]))
    clock[0] += 150 if reason != "expired" else 700
    with accounts.registry() as d:
        if reason == "interrupted":
            d["scheduled"][0].update(status="running", started=NOW + 30)
        if reason == "authorization":
            accounts.register(d, "a", d["accounts"]["a"])
    checks.tick()
    send.assert_not_called()
    assert checks.jobs({})["jobs"][0]["status"] == reason


def test_session(clock, monkeypatch):
    from unittest.mock import MagicMock

    sdk = MagicMock()
    monkeypatch.setattr(checks, "OpenAI", sdk)
    assert checks.check_session("a") == "skip"
    sdk.assert_not_called()
    with accounts.registry() as d:
        d["sync_settings"] = dict(oauth_watch=True)
    call = sdk.return_value.__enter__.return_value.models.list
    call.side_effect = [
        TimeoutError(),
        RuntimeError("OAuth HTTP 400."),
        RuntimeError("OAuth HTTP 400."),
    ]
    assert checks.check_session("a") == "temporary"
    assert checks.check_session("a") == "skip"
    clock[0] += 181
    assert checks.check_session("a") == "refresh_400"
    clock[0] += 45
    assert checks.check_session("a") == "rejected"
    with accounts.registry() as d:
        assert d["accounts"]["a"]["oauth_invalid"]
        assert "api_limit_at" not in d["accounts"]["a"]


def test_early_reset(clock):
    with accounts.registry() as d:
        d["sync_settings"] = dict(auto_switch=True)
    assert cockpit.auto_switch_if_needed()["account"] == "b"
    with accounts.registry() as d:
        d["sync_settings"]["early_reset"] = True
    assert cockpit.auto_switch_if_needed()["account"] == "a"
    with accounts.registry() as d:
        d["cockpit"]["b"]["sample"]["short"]["reset"] = NOW + 300
    assert cockpit.auto_switch_if_needed()["account"] == "a"


def test_limit(clock):
    err = RuntimeError("hidden")
    err.body = {
        "error": {
            "type": "usage_limit_reached",
            "message": "secret",
            "resets_at": (NOW + 300) * 1000,
        }
    }
    assert failure_kind(err) == "plan_limit"
    detail = limit_detail(err, "m")
    assert "secret" not in str(detail)
    assert detail["reset_at"] == NOW + 300
    err.body["error"]["resets_at"] = 1e33
    err.response = SimpleNamespace(headers={"retry-after": "50"})
    assert limit_detail(err, "m")["retry_at"] == NOW + 50


def test_moving_window_and_duplicate(clock):
    with accounts.registry() as d:
        d["sync_settings"] = dict(
            auto_probe=True, window_probe=True, probe_model="example"
        )
        entry = d["cockpit"]["b"]
        for offset in (0, 60):
            t = NOW + offset
            entry["sample"] = dict(
                at=t, short=dict(value=100, reset=t + 18000), week=dict(value=80)
            )
            recovery.observe(entry, entry["sample"], cockpit.DEFAULT)
        assert not recovery.due(d, "b", NOW + 119)
        assert recovery.due(d, "b", NOW + 120)
        with closing(usage.connect()) as db, db:
            for at, ms in ((110, 5000), (115, 40000)):
                db.execute(
                    "INSERT INTO calls(account,ts,ok,latency_ms) VALUES(?,?,1,?)",
                    ("b", NOW + at, ms),
                )
        assert recovery.starts("b", d["accounts"]["b"]) == (NOW + 75, NOW + 105)
        assert not recovery.due(d, "b", NOW + 120)
        entry["sample"]["week"]["value"] = 0
        assert not recovery.due(d, "b", NOW + 121)


def test_window_carries_across_sample(clock):
    entry = {}
    for at, reset in ((NOW - 60, NOW), (NOW + 5, NOW + 18005)):
        recovery.observe(
            entry, dict(at=at, short=dict(value=85, reset=reset)), cockpit.DEFAULT
        )
    assert entry["window_due"] == NOW


def test_first_call_after_reset(clock):
    with closing(usage.connect()) as db, db:
        db.execute(
            "INSERT INTO calls(account,ts,ok,latency_ms) VALUES(?,?,1,?)",
            ("a", NOW + 60, 10000),
        )
    plan = recovery.forecast(
        {"authorized_at": NOW}, {"short": {"reset": NOW + 10}}, NOW + 90, "a"
    )
    assert plan == {"source": "first", "at": NOW + 50 + 18000}


def test_moving_window_no_repeated_check(clock, monkeypatch):
    send = Mock(return_value=9)
    monkeypatch.setattr(recovery, "request", send)
    with accounts.registry() as d:
        d["sync_settings"] = dict(
            auto_probe=True, window_probe=True, probe_model="example"
        )
        entry = d["cockpit"]["b"]
        for offset in (0, 60):
            t = NOW + offset
            entry["sample"] = dict(
                at=t, short=dict(value=100, reset=t + 18000), week=dict(value=80)
            )
            recovery.observe(entry, entry["sample"], cockpit.DEFAULT)
    clock[0] += 125
    assert recovery.check("b")["status"] == "ok"
    clock[0] += 125
    assert recovery.check("b")["status"] == "skip"
    send.assert_called_once()
    with accounts.registry() as d:
        assert d["active"] == "b"
        assert d["accounts"]["b"]["probe_history"][0]["tokens"] == 9
