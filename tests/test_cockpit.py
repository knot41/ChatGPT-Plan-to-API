import time
from types import SimpleNamespace

import pytest

from tools.windows import cockpit_quota
from vlm_gateway import accounts, cockpit, web


@pytest.fixture
def call(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "ROOT", tmp_path / "data")
    monkeypatch.setattr(cockpit, "last_seen", 0)
    with accounts.registry() as data:
        data["accounts"]["demo"] = dict(email="a@example.org", session={"secret": 1})
    login = SimpleNamespace(cockpit=True)
    return lambda action, **p: web.dispatch(login, "/api/cockpit-" + action, p)


def test_optional_manual_and_stale(call):
    with pytest.raises(ValueError):
        web.dispatch(SimpleNamespace(), "/api/cockpit-jobs", {"name": "demo"})
    assert call("jobs")["jobs"] == []
    call("on", name="demo")
    job = call("jobs")["jobs"][0]
    assert set(job) == {"ticket", "name", "email"}
    sample = dict(
        name="demo",
        ticket=job["ticket"],
        at=int(time.time()),
        short=dict(value=0, reset=None),
    )
    call("push", **sample)
    assert not call("jobs")["jobs"]
    with pytest.raises(ValueError):
        call("push", **sample)
    call("save", source="manual", auto=True, minutes=5)
    assert not call("jobs")["jobs"]
    call("save", source="cockpit", auto=False, minutes=15)
    assert not call("jobs")["jobs"]
    call("now")
    assert len(call("jobs")["jobs"]) == 1
    call("off", name="demo")
    assert call("settings")["count"] == 0


def test_binding_and_interval(call):
    with pytest.raises(ValueError):
        call("save", source="cockpit", auto=True, minutes=0)
    call("on", name="demo")
    with accounts.registry() as data:
        data["accounts"]["demo"]["email"] = "other@example.org"
    assert not call("jobs")["jobs"]


def test_matching(monkeypatch):
    row = {"email": "A@example.org", "id": "abc"}
    monkeypatch.setattr(cockpit_quota, "query", lambda *args: [row, row])
    assert cockpit_quota.fetch("cli", "a@example.org") == {"error": "match"}

    def query(cli, *args):
        if args[0] == "list":
            return [row]
        return dict(
            accountId="abc",
            quota=dict(
                status="available",
                updatedAt=123,
                data=dict(hourly=dict(windowMinutes=300, remainingPercent=0)),
            ),
        )

    monkeypatch.setattr(cockpit_quota, "query", query)
    assert cockpit_quota.fetch("cli", "a@example.org")["short"]["value"] == 0
