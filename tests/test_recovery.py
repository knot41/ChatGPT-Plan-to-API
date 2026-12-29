"""All standby verification uses temporary accounts and a simulated upstream."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vlm_gateway import accounts, cockpit, recovery, web

NOW = 1800000000


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "ROOT", tmp_path / "profiles")
    monkeypatch.setattr(recovery.time, "time", lambda: NOW)
    send = Mock(return_value=7)
    monkeypatch.setattr(recovery, "request", send)
    with accounts.registry() as d:
        d["accounts"] = {
            a: dict(email=a + "@example.org", session={"access": "hidden"})
            for a in ("active", "standby", "other")
        }
        d["active"] = "active"
        d["cockpit"] = {
            "standby": dict(
                email="standby@example.org",
                error="cli",
                sample=dict(
                    at=NOW - 3000,
                    short=dict(value=65, reset=NOW - 1),
                    week=dict(value=50),
                ),
            )
        }
        d["accounts"]["standby"]["api_limit_at"] = NOW - 60
    return send


def save(**kw):
    cockpit.cockpit("save", dict(source="cockpit", auto=True, minutes=5, **kw))


def test_opt_in_and_manual(setup):
    assert not cockpit.cockpit("settings", {})["prefs"]["auto_probe"]
    with pytest.raises(ValueError):
        save(auto_probe=True)
    save(probe_model="example")
    assert recovery.check("standby")["status"] == "skip"
    for name in ("active", "other", "unknown"):
        assert recovery.check(name, True)["status"] == "skip"
    setup.assert_not_called()
    login = SimpleNamespace(cockpit=True)
    result = web.dispatch(login, "/api/cockpit-probe", {"name": "standby"})
    assert result["tokens"] == 7
    assert recovery.check("standby", True)["status"] == "skip"
    setup.assert_called_once_with("standby", "example")
    page = web.dispatch(login, "/api/status", {})
    assert page["active"] == "active"
    assert page["accounts"][1]["health"] == "verified"
    assert "hidden" not in str(page)
    assert page["autoSwitch"]["best_candidate"] == {
        "name": "standby",
        "verified_at": NOW,
    }
    with accounts.registry() as d:
        assert not recovery.due(d, "standby", NOW + 300)
        assert "api_limit_at" not in d["accounts"]["standby"]
        assert (
            cockpit.evaluate(d, "standby", NOW + recovery.WINDOW)["state"] != "verified"
        )


def test_single_retry_and_weekly_precedence(setup, monkeypatch):
    save(auto_probe=True, probe_model="example")
    assert recovery.check("standby")["status"] == "ok"
    end = NOW + recovery.WINDOW
    with accounts.registry() as d:
        assert not recovery.due(d, "standby", end + 119)
        assert recovery.due(d, "standby", end + 120)
    setup.side_effect = RuntimeError("response.failed: usage_limit_reached")
    monkeypatch.setattr(recovery.time, "time", lambda: end + 135)
    assert recovery.check("standby")["status"] == "plan_limit"
    with accounts.registry() as d:
        assert not recovery.due(d, "standby", end + 599)
        assert recovery.due(d, "standby", end + 600)
        week = d["cockpit"]["standby"]["sample"]["week"]
        d["cockpit"]["standby"]["sample"]["at"] = end + 140
        week.update(value=0, reset=end + 8000)
        assert not recovery.due(d, "standby", end + 605)
        assert not recovery.due(d, "standby", end + 605, manual=True)
        assert cockpit.pending_reset(d, end + 605)["at"] == end + 8000
        week.update(value=80)
    monkeypatch.setattr(recovery.time, "time", lambda: end + 610)
    assert recovery.check("standby")["status"] == "plan_limit"
    with accounts.registry() as d:
        assert not recovery.due(d, "standby", end + 1100)
    assert setup.call_count == 3


@pytest.mark.parametrize("action", ["switch", "login", "newer"])
def test_late_results_ignored(setup, action):
    save(auto_probe=True, probe_model="example")

    def change(alias, model):
        assert recovery.check(alias)["status"] == "busy"
        with accounts.registry() as d:
            if action == "switch":
                accounts.activate(d, alias, "manual")
            elif action == "login":
                accounts.register(
                    d,
                    alias,
                    dict(email="standby@example.org", session={"access": "new"}),
                )
            else:
                d["accounts"][alias]["outcome_at"] = NOW + 1
        return 8

    setup.side_effect = change
    assert recovery.check("standby")["status"] == "superseded"
    with accounts.registry() as d:
        user = d["accounts"]["standby"]
        assert "verified_at" not in user
        if action != "login":
            assert user["api_limit_at"] == NOW - 60


def test_enrollment_and_preference_guards(setup):
    save(auto_probe=True, probe_model="example")
    with accounts.registry() as d:
        entry = d["cockpit"]["standby"]
        user = d["accounts"]["standby"]
        assert recovery.due(d, "standby", NOW)
        user["oauth_invalid"] = True
        assert not recovery.due(d, "standby", NOW)
        user.pop("oauth_invalid")
        entry["email"] = "other@example.org"
        assert not recovery.due(d, "standby", NOW)
        entry["email"] = user["email"]
        d["sync_settings"]["source"] = "manual"
        assert not recovery.due(d, "standby", NOW)
    setup.assert_not_called()


def test_positive_snapshot_preferred_over_verified(setup):
    save(auto_probe=True, probe_model="example", auto_switch=True)
    assert recovery.check("standby")["status"] == "ok"
    with accounts.registry() as d:
        d["cockpit"]["other"] = dict(
            email="other@example.org",
            sample=dict(at=NOW, short=dict(value=3), week=dict(value=2)),
        )
        assert cockpit.select_best_account(d, NOW)[0] == "other"
        d["accounts"]["active"]["api_limit_at"] = NOW
        d["cockpit"]["other"]["sample"]["week"]["value"] = 0
    assert cockpit.auto_switch_if_needed(NOW)["account"] == "standby"


def test_forecast_persists_window_on_manual_switch(setup):
    user = {"switched_in_at": NOW - 1000}
    accounts.apply_outcome(user, NOW - 2, "plan_limit", NOW)
    user["switched_in_at"] = NOW + 30
    assert recovery.forecast(user, {}, NOW + 30) == dict(
        at=NOW - 1000 + recovery.WINDOW, source="switch"
    )
    assert recovery.forecast({"api_limit_at": NOW}, {}, NOW)["source"] == "limit"


def test_no_automatic_request_for_fresh_positive_or_old_window(setup):
    save(auto_probe=True, probe_model="example")
    with accounts.registry() as d:
        entry = d["cockpit"]["standby"]
        entry.pop("error")
        user = d["accounts"]["standby"]
        user.pop("api_limit_at")
        user["switched_in_at"] = NOW - recovery.WINDOW - 10
        entry["sample"] = dict(at=NOW - 1, short=dict(value=90), week=dict(value=50))
        assert not recovery.due(d, "standby", NOW)
        entry["error"] = "cli"
        assert recovery.due(d, "standby", NOW)
        assert not recovery.due(d, "standby", NOW + recovery.WINDOW)
    setup.assert_not_called()
