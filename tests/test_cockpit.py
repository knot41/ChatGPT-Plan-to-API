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


def test_auto_switch_and_wait_recovery(call, monkeypatch):
    import threading

    from vlm_gateway import OpenAI

    now = int(time.time())
    with accounts.registry() as data:
        data["active"] = "A"
        data["accounts"] = {
            n: dict(
                email=f"{n}@example.org",
                session={
                    "access": f"tok-{n}",
                    "refresh": "r",
                    "scopes": [accounts.PLAN],
                    "expires": now + 3600,
                },
            )
            for n in "ABCD"
        }
        data["cockpit"] = {
            "A": dict(
                email="A@example.org",
                sample=dict(
                    at=now - 2,
                    short=dict(value=0, reset=now + 1800),
                    week=dict(value=90),
                ),
            ),
            "B": dict(
                email="B@example.org",
                sample=dict(at=now - 2, short=dict(value=95), week=dict(value=50)),
            ),
            "C": dict(
                email="C@example.org",
                sample=dict(at=now - 2, short=dict(value=40), week=dict(value=85)),
            ),
            "D": dict(
                email="D@example.org",
                sample=dict(at=now - 2, short=dict(value=100), week=dict(value=0)),
            ),
        }

    # Default off -> disabled
    assert cockpit.auto_switch_if_needed(now=now)["status"] == "disabled"
    call("save", source="cockpit", auto=True, auto_switch=True, minutes=5)
    assert call("settings")["prefs"]["auto_switch"] is True
    assert call("settings")["auto_switch"]["best_candidate"]["name"] == "C"

    # Switch picks C (short>0 and highest week=85, skipping D with week=0)
    res = cockpit.auto_switch_if_needed(now=now)
    assert res["status"] == "switched" and res["account"] == "C"

    # All accounts 5h exhausted -> client with wait_for_quota waits until B recovers
    with accounts.registry() as data:
        for n in "ABC":
            data["cockpit"][n]["sample"]["short"]["value"] = 0
        data["cockpit"]["B"]["sample"]["short"]["reset"] = now + 900
    res_wait = cockpit.auto_switch_if_needed(now=now)
    assert (
        res_wait["status"] == "waiting_recovery" and res_wait["next_reset"] == now + 900
    )

    with OpenAI(wait_for_quota=True, poll_interval=0.05) as c:

        def recover():
            time.sleep(0.12)
            with accounts.registry() as data:
                data["cockpit"]["B"]["sample"]["at"] = int(time.time())
                data["cockpit"]["B"]["sample"]["short"]["value"] = 100

        t = threading.Thread(target=recover)
        t.start()
        seen = []
        c.authorized(lambda tok: seen.append(tok))
        t.join(2)
        assert c.account == "B" and seen == ["tok-B"]


def test_claim_coalesces_refresh(call, monkeypatch):
    now = int(time.time())
    monkeypatch.setattr(cockpit.time, "time", lambda: now)
    call("on", name="demo")
    job = call("jobs")["jobs"][0]
    claim = call("start", **job)
    call("now")
    call("refresh", name="demo")
    assert not call("jobs")["jobs"]
    with pytest.raises(ValueError):
        call("start", **job)
    now += 12
    call("push", name="demo", **claim, at=now, short=dict(value=85, reset=None))
    assert call("settings")["due"] == now + 288
    call("now")
    call("start", **call("jobs")["jobs"][0])
    now += 96
    assert call("jobs")["jobs"]


def test_clients_follow_active_only_if_enabled(call):
    from vlm_gateway import OpenAI

    with accounts.registry() as d:
        d["active"] = "demo"
        d["accounts"]["next"] = dict(email="n@example.org", session={"access": "stub"})
    with OpenAI() as follower, OpenAI(account="demo") as pinned:
        accounts.switch("next")
        assert follower._request_account() == "demo"
        call("save", source="cockpit", auto=True, minutes=1, auto_switch=True)
        assert follower._request_account() == "next"
        assert pinned._request_account() == "demo"


def test_wait_requires_fresh_recovery(call):
    from vlm_gateway import OpenAI

    now = int(time.time())
    with accounts.registry() as d:
        d["active"] = "demo"
        d["cockpit"] = {
            "demo": dict(
                email="a@example.org",
                sample=dict(at=now, short=dict(value=0), week=dict(value=50)),
            )
        }
    with OpenAI(
        auto_switch=True, wait_for_quota=True, quota_wait_timeout=0.05
    ) as client:
        with pytest.raises(TimeoutError):
            client._request_account()
    assert (
        cockpit.auto_switch_if_needed(force=True, recovering=True, now=now + 900)[
            "status"
        ]
        == "waiting_recovery"
    )
