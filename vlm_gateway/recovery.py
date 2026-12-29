"""Estimate standby availability and optionally verify it with a pinned request."""

import logging
import threading
import time

from . import accounts
from .client import OpenAI, failure_kind

WINDOW = 5 * 3600
GRACE = 120
RECHECK = 600
_lock = threading.Lock()


def forecast(user, sample, now):
    """A forecast schedules a check. It never establishes a remaining balance."""
    limit = user.get("api_limit_at", 0)
    verified = user.get("verified_at", 0)
    short = sample.get("short", {})
    week = sample.get("week", {})
    captured = sample.get("at", 0)
    if week.get("value") == 0 and captured >= verified:
        end = week.get("reset") or captured + 7 * 86400
        if end > now or (
            end > max(limit, verified) and end >= (short.get("reset") or 0)
        ):
            return dict(at=end, source="week" if week.get("reset") else "week_sample")
    reset = short.get("reset", 0) or 0
    if (
        reset > max(limit, verified)
        and (not limit or reset <= limit + WINDOW)
        and (reset > now or limit or reset > user.get("switched_in_at", 0))
    ):
        return dict(at=reset, source="cockpit")
    if short.get("value") == 0 and captured >= max(limit, verified):
        return dict(at=captured + WINDOW, source="sample")
    if verified:
        end = verified + WINDOW
        previous = user.get("probe", {})
        if (
            previous.get("status") in ("plan_limit", "temporary")
            and end <= previous["started"] < end + RECHECK
            and previous.get("limit", 0) == limit
        ):
            return dict(at=end + RECHECK, source="recheck")
        if limit < end:
            return dict(at=end, source="verified")
    anchor = (
        user.get("limit_window_start", 0) if limit else user.get("switched_in_at", 0)
    )
    if anchor and (not limit or anchor <= limit < anchor + WINDOW):
        return dict(at=anchor + WINDOW, source="switch")
    if limit:
        return dict(at=limit + WINDOW, source="limit")
    return None


def eligible(data, alias):
    user = data["accounts"].get(alias, {})
    entry = data.get("cockpit", {}).get(alias, {})
    return bool(
        alias != data.get("active")
        and user.get("session")
        and not user.get("oauth_invalid")
        and user.get("email")
        and entry.get("email") == user["email"]
        and data.get("sync_settings", {}).get("source", "cockpit") == "cockpit"
    )


def due(data, alias, now, manual=False):
    prefs = data.get("sync_settings", {})
    if not eligible(data, alias) or not prefs.get("probe_model"):
        return False
    user = data["accounts"][alias]
    sample = data["cockpit"][alias].get("sample", {})
    previous = user.get("probe", {}).get("started", 0)
    if now - previous < GRACE:
        return False
    plan = forecast(user, sample, now)
    if (
        plan
        and plan["at"] > now
        and (
            user.get("api_limit_at")
            or plan["source"] in ("week", "week_sample", "sample", "recheck")
            or sample.get("short", {}).get("value") == 0
        )
    ):
        return False
    if manual:
        return True
    # A fresh positive measurement needs no paid verification.
    if (
        not accounts.limited(user, sample, now)
        and not data["cockpit"][alias].get("error")
        and -120 <= now - sample.get("at", 0) <= max(180, prefs.get("minutes", 5) * 120)
        and all(
            sample.get(key, {}).get("value", 0) > 0
            and (sample[key].get("reset") or now + 1) > now
            for key in ("short", "week")
        )
    ):
        return False
    if not (prefs.get("auto_probe") and plan):
        return False
    deadline = plan["at"] + (GRACE if plan["source"] == "verified" else 0)
    return (
        max(previous, user.get("verified_at", 0)) < deadline <= now < deadline + WINDOW
    )


def request(alias, model):
    with OpenAI(account=alias, timeout=25) as client:
        # Defer the health update until the original authorization is checked.
        # Usage is still recorded by the regular Responses client.
        client._track_outcome = False
        result = client.responses.create(model=model, input="Reply only OK")
        return result.usage.total_tokens if result.usage else None


def check(alias, manual=False):
    if not _lock.acquire(blocking=False):
        return {"status": "busy"}
    try:
        with accounts.registry() as data:
            start = time.time()
            if not due(data, alias, start, manual):
                return {"status": "skip"}
            user = data["accounts"][alias]
            model = data["sync_settings"]["probe_model"]
            event = dict(
                started=start, at=start, status="running", model=model, manual=manual
            )
            user["probe"] = event
            switched = user.get("switched_in_at")
        try:
            tokens = request(alias, model)
            event.update(status="ok", tokens=tokens)
        except Exception as exc:
            kind = failure_kind(exc)
            event.update(status="temporary" if kind == "other" else kind)
        with accounts.registry() as data:
            user = data["accounts"].get(alias, {})
            if (
                not eligible(data, alias)
                or user.get("probe", {}).get("started") != start
                or user.get("switched_in_at") != switched
                or user.get("outcome_at", 0) > start
            ):
                if user.get("probe", {}).get("started") == start:
                    user["probe"]["status"] = "superseded"
                return {"status": "superseded"}
            event["at"] = time.time()
            if event["status"] in ("ok", "plan_limit", "authentication"):
                accounts.apply_outcome(user, start, event["status"], event["at"])
            if event["status"] == "ok":
                user["verified_at"] = event["at"]
            event["limit"] = user.get("api_limit_at", 0)
            user["probe"] = event
            return event
    finally:
        _lock.release()


def worker(stop):
    while not stop.wait(15):
        try:
            with accounts.registry() as data:
                pending = [a for a in data["accounts"] if due(data, a, time.time())]
            for alias in pending:
                if stop.is_set():
                    return
                check(alias)
        except Exception as exc:
            logging.warning("Standby verification unavailable: %s", type(exc).__name__)
