"""Estimate standby availability and optionally verify it with a pinned request."""

import logging
import sqlite3
import threading
import time
from contextlib import closing
from functools import lru_cache

from . import accounts
from .client import OpenAI, failure_kind

WINDOW = 5 * 3600
GRACE = 120
RECHECK = 600
_lock = threading.Lock()


@lru_cache(maxsize=128)
def _starts(path, alias, floor, version):
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.15)
    ) as db:
        start = last = 0
        for (ts,) in db.execute(
            """SELECT ts-latency_ms/1000.0 AS started FROM calls
              WHERE account=? AND ok=1 AND ts>=? AND latency_ms>=0 ORDER BY started""",
            (alias, floor),
        ):
            if ts >= floor:
                last = ts
                if not start or ts >= start + WINDOW:
                    start = ts
        return start, last


def starts(alias, user):
    path = accounts.ROOT / "usage.sqlite3"
    try:
        stat = path.stat()
        return _starts(
            path,
            alias,
            user.get("authorized_at", 0),
            (stat.st_ino, stat.st_size, stat.st_mtime_ns),
        )
    except (OSError, sqlite3.Error):
        return 0, 0


def observe(entry, sample, prefs):
    """Preserve an elapsed deadline when the next sample already moved on."""
    t = sample["at"]
    short = sample.get("short", {})
    reset = short.get("reset") or 0
    old = entry.get("window_due", 0)
    if reset and not (t - WINDOW < old <= t and old > entry.get("window_done", 0)):
        entry["window_due"] = reset
    if short.get("value") != 100 or abs(reset - t - WINDOW) > 10:
        entry.pop("full_watch", None)
        return
    watch = entry.get("full_watch")
    if not watch or t - watch["last"] > max(300, prefs["minutes"] * 180):
        entry["full_watch"] = dict(first=t, last=t, reset=reset)
    elif t > watch["last"]:
        watch["last"] = t
        if t - watch["first"] >= 15 and reset - watch["reset"] >= 10:
            watch["moving"] = True


def forecast(user, sample, now, alias=None):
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
    detail = user.get("limit_detail", {})
    hint = detail.get("reset_at") or detail.get("retry_at")
    if limit and hint and hint > limit:
        return dict(at=hint, source="api")
    reset = short.get("reset", 0) or 0
    if alias and reset <= now and not limit and not verified:
        first, _ = starts(alias, user)
        if first and first >= reset and (captured < first or short.get("value") != 0):
            return dict(at=first + WINDOW, source="first")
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
    if alias and (limit or verified):
        first, _ = starts(alias, user)
        if first and first + WINDOW > max(limit, verified) and first >= reset:
            return dict(at=first + WINDOW, source="first")
    anchor = (
        user.get("limit_window_start", 0) if limit else user.get("switched_in_at", 0)
    )
    if anchor and (not limit or anchor <= limit < anchor + WINDOW):
        return dict(at=anchor + WINDOW, source="switch")
    if limit:
        return dict(at=limit + WINDOW, source="limit")
    return None


def eligible(data, alias, include_active=False):
    user = data["accounts"].get(alias, {})
    entry = data.get("cockpit", {}).get(alias, {})
    return bool(
        (include_active or alias != data.get("active"))
        and user.get("session")
        and not user.get("oauth_invalid")
        and user.get("email")
        and entry.get("email") == user["email"]
        and data.get("sync_settings", {}).get("source", "cockpit") == "cockpit"
    )


def due(data, alias, now, manual=False):
    prefs = data.get("sync_settings", {})
    window = not manual and prefs.get("window_probe") and prefs.get("auto_probe")
    if not eligible(data, alias, window) or not prefs.get("probe_model"):
        return False
    user = data["accounts"][alias]
    sample = data["cockpit"][alias].get("sample", {})
    previous = user.get("probe", {}).get("started", 0)
    if now - previous < GRACE:
        return False
    plan = forecast(user, sample, now, alias)
    if not manual and any(
        j["name"] == alias
        and j["status"] in ("running", "pending")
        and abs(j["at"] - now) < 120
        for j in data.get("scheduled", [])
    ):
        return False
    if window and not user.get("api_limit_at"):
        entry = data["cockpit"][alias]
        watch = entry.get("full_watch", {})
        moving = watch.get("moving")
        deadline = watch["first"] if moving else entry.get("window_due", 0)
        if deadline and now >= deadline and not entry.get("error"):
            if sample.get("week", {}).get("value", 0) <= 0 or (
                sample.get("short", {}).get("value") == 0
                and (sample["short"].get("reset") or now + 1) > now
            ):
                return False
            if moving:
                deadline = max(deadline, entry.get("window_done", 0) + WINDOW)
            elif deadline <= entry.get("window_done", 0):
                return False
            if (
                deadline >= user.get("authorized_at", 0)
                and deadline + GRACE <= now < deadline + WINDOW
                and previous < deadline
                and now - sample["at"] <= max(180, prefs.get("minutes", 5) * 120)
            ):
                first, last = starts(alias, user)
                if last >= deadline:
                    entry["window_done"] = first if moving else last
                    entry.pop("window_due", None)
                    return False
                return True
    if alias == data.get("active"):
        return False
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
    deadline = plan["at"] + (GRACE if plan["source"] in ("verified", "first") else 0)
    if starts(alias, user)[1] >= deadline:
        return False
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
            active = data["active"] == alias
            entry = data["cockpit"][alias]
            if not manual:
                entry["window_done"] = start
                entry.pop("window_due", None)
        try:
            tokens = request(alias, model)
            event.update(status="ok", tokens=tokens)
        except Exception as exc:
            kind = failure_kind(exc)
            event.update(status="temporary" if kind == "other" else kind)
        with accounts.registry() as data:
            user = data["accounts"].get(alias, {})
            if (
                not eligible(data, alias, active)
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
            history = user.setdefault("probe_history", [])
            history.insert(
                0,
                {
                    k: event[k]
                    for k in ("model", "at", "status", "manual", "tokens")
                    if k in event
                },
            )
            del history[12:]
            if event["status"] == "ok" and data.get("sync_settings", {}).get(
                "auto", True
            ):
                data["cockpit"][alias]["next"] = 0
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
