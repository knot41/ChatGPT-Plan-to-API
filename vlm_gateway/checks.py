"""Explicit one-shot test jobs and optional non-generating session checks."""

import logging
import re
import time
import uuid

from . import accounts, recovery
from .client import OpenAI, failure_kind


def valid(user):
    return user.get("session") and not user.get("oauth_invalid")


def jobs(payload):
    with accounts.registry() as data:
        now = time.time()
        records = data.setdefault("scheduled", [])
        action = payload.get("action", "list")
        if action == "add":
            name, model, at = payload["name"], payload["model"], payload["at"]
            user = data["accounts"][name]
            if (
                not valid(user)
                or not isinstance(model, str)
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", model)
                or type(at) is not int
                or not now < at <= now + 366 * 86400
            ):
                raise ValueError
            if any(
                j["name"] == name and "finished" not in j and abs(j["at"] - at) < 120
                for j in records
            ):
                return {"problem": "同一账号的预约需间隔至少 2 分钟。"}
            records.append(
                dict(
                    id=uuid.uuid4().hex,
                    name=name,
                    model=model,
                    at=at,
                    generation=user.get("authorized_at"),
                    status="pending",
                )
            )
        elif action == "cancel":
            record = next((j for j in records if j["id"] == payload["id"]), None)
            if not record or record["status"] != "pending":
                return {"problem": "任务已开始或已结束。"}
            record.update(status="cancelled", finished=now)
        elif action != "list":
            raise ValueError
        records.sort(
            key=lambda j: (
                "finished" in j,
                -j.get("finished", 0) if "finished" in j else j["at"],
            )
        )
        del records[sum("finished" not in j for j in records) + 20 :]
        return {
            "jobs": [{k: v for k, v in j.items() if k != "generation"} for j in records]
        }


def tick():
    with recovery._lock:
        with accounts.registry() as data:
            now = time.time()
            for job in data.get("scheduled", []):
                if job["status"] == "running" and now - job["started"] >= 120:
                    job.update(status="interrupted", finished=now)
                if job["status"] != "pending" or job["at"] > now:
                    continue
                name = job["name"]
                user = data["accounts"].get(name, {})
                if now - job["at"] > 600:
                    job.update(status="expired", finished=now)
                elif not valid(user) or job["generation"] != user.get("authorized_at"):
                    job.update(status="authorization", finished=now)
                else:
                    job.update(status="running", started=now)
                    break
            else:
                return
        tokens = None
        try:
            tokens = recovery.request(name, job["model"])
            status = "ok"
        except Exception as exc:
            status = failure_kind(exc)
        with accounts.registry() as data:
            record = next((j for j in data["scheduled"] if j["id"] == job["id"]), None)
            if not record or record["status"] != "running":
                return
            end = time.time()
            record.update(status=status, tokens=tokens, finished=end)
            user = data["accounts"].get(name, {})
            if (
                valid(user)
                and user.get("authorized_at") == job["generation"]
                and user.get("outcome_at", 0) <= now
                and status in ("ok", "authentication", "plan_limit")
            ):
                accounts.apply_outcome(user, now, status, end)
                if status == "ok":
                    user["verified_at"] = end


def next_check(user, prefs, now):
    if not prefs.get("oauth_watch") or not valid(user):
        return None
    history = user.get("oauth_history", [])
    if not history:
        return now
    last = history[0]
    if last["status"] == "refresh_400":
        return last["at"] + 45
    if last["status"] == "temporary":
        return last["at"] + 180
    regular = last["at"] + prefs.get("oauth_minutes", 15) * 60
    expires = user["session"].get("expires")
    return min(regular, max(last["at"] + 30, expires - 75)) if expires else regular


def check_session(name, manual=False):
    with accounts.registry() as data:
        user = data["accounts"][name]
        start = time.time()
        due = next_check(user, data.get("sync_settings", {}), start)
        if (
            not valid(user)
            or (not manual and (due is None or due > start))
            or user.get("checking_until", 0) > start
        ):
            return "skip"
        user["checking_until"] = start + 120
        expires = user["session"].get("expires", 0)
    try:
        with OpenAI(account=name, timeout=15) as client:
            client.models.list()
        status = "ok"
    except Exception as exc:
        if str(exc).startswith("OAuth HTTP 400."):
            status = "refresh_400"
        elif failure_kind(exc) == "authentication" or str(exc).startswith(
            "OAuth HTTP 401."
        ):
            status = "rejected"
        else:
            status = "temporary"
    with accounts.registry() as data:
        user = data["accounts"].get(name, {})
        if user.get("checking_until") != start + 120:
            return "skip"
        user.pop("checking_until")
        if not valid(user) or user.get("outcome_at", 0) > start:
            return "skip"
        history = user.setdefault("oauth_history", [])
        now = time.time()
        if (
            status == "refresh_400"
            and history
            and history[0]["status"] == "refresh_400"
            and now - history[0]["at"] <= 600
        ):
            status = "rejected"
        if status == "rejected":
            user["oauth_invalid"] = True
            user["outcome_at"] = start
        history.insert(
            0,
            dict(
                at=now,
                status=status,
                renewed=user["session"].get("expires", 0) > expires,
            ),
        )
        del history[12:]
    return status


def sessions():
    with accounts.registry() as data:
        names = (
            list(data["accounts"])
            if data.get("sync_settings", {}).get("oauth_watch")
            else []
        )
    for name in names:
        check_session(name)


def worker(stop, task, seconds):
    while not stop.wait(seconds):
        try:
            task()
        except Exception as exc:
            logging.warning("Background check failed: %s", type(exc).__name__)
