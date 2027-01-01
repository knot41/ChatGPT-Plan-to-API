"""Optional Cockpit quota snapshots, independent of manual entries."""

import re
import time
import uuid

from . import accounts, checks, recovery

last_seen = 0
DEFAULT = dict(
    source="cockpit",
    auto=True,
    minutes=5,
    auto_switch=False,
    auto_probe=False,
    oauth_watch=False,
    oauth_minutes=15,
    early_reset=False,
    window_probe=False,
    probe_model="",
)


def _prefs(data):
    merged = dict(DEFAULT)
    merged.update(data.get("sync_settings", {}))
    return merged


def _measured(data, alias, now):
    """Evaluate freshness and remaining quota windows for one account."""
    prefs = _prefs(data)
    entry = data.get("cockpit", {}).get(alias, {})
    user = data.get("accounts", {}).get(alias, {})
    sample = entry.get("sample", {})
    if user.get("session") and user.get("oauth_invalid"):
        return dict(state="unknown", reason="authentication")
    ttl = max(180, prefs["minutes"] * 120)
    if (
        user.get("session")
        and user.get("api_limit_at")
        and (
            accounts.limited(user, sample, now)
            or entry.get("error")
            or entry.get("email") != user.get("email")
            or not -120 <= now - sample.get("at", 0) <= ttl
        )
    ):
        return dict(state="empty", reason="plan_limit")
    if (
        prefs["source"] != "cockpit"
        or entry.get("error")
        or not user.get("session")
        or not user.get("email")
        or entry.get("email") != user.get("email")
        or not -120 <= now - sample.get("at", 0) <= ttl
    ):
        return {"state": "unknown"}
    values = {}
    resets = {}
    for window in ("short", "week"):
        item = sample.get(window, {})
        value = item.get("value")
        reset = item.get("reset")
        if reset:
            resets[window] = reset
        if (
            type(value) in (int, float)
            and 0 <= value <= 100
            and (not reset or reset > now)
        ):
            values[window] = value
    if user.get("api_limit_at") and len(values) < 2:
        return dict(state="empty", reason="plan_limit")
    exhausted = [k for k, v in values.items() if v == 0]
    state = "empty" if exhausted else ("ready" if "short" in values else "unknown")
    return dict(
        state=state, at=sample["at"], exhausted=exhausted, resets=resets, **values
    )


def evaluate(data, alias, now=None):
    now = time.time() if now is None else now
    info = _measured(data, alias, now)
    user = data["accounts"].get(alias, {})
    entry = data.get("cockpit", {}).get(alias)
    if (
        _prefs(data)["source"] != "cockpit"
        or user.get("oauth_invalid")
        or not user.get("session")
    ):
        return info
    sample = entry.get("sample", {}) if valid(user, entry) else {}
    plan = recovery.forecast(user, sample, now, alias)
    if plan:
        info["forecast"] = plan
    verified = user.get("verified_at", 0)
    if (
        plan
        and plan["at"] > now
        and (
            plan["source"] in ("week", "week_sample", "sample")
            or (
                sample.get("short", {}).get("value") == 0
                and sample.get("at", 0) >= verified
                and plan["source"] == "cockpit"
            )
        )
    ):
        info["state"] = "empty"
    if (
        valid(user, entry)
        and not user.get("api_limit_at")
        and verified
        and now < verified + recovery.WINDOW
        and (not plan or plan["at"] > now)
        and (info["state"] != "empty" or sample.get("at", 0) < verified)
    ):
        if info["state"] != "ready" or not info.get("week"):
            info.update(state="verified", verified_at=verified)
    if (
        user.get("probe", {}).get("status") == "running"
        and now - user["probe"]["started"] < recovery.GRACE
    ):
        info["checking"] = True
    return info


def select_best_account(data, now=None, exclude=None):
    """Prefer measured weekly and short balances, then recent verified calls."""
    now = time.time() if now is None else now
    candidates = []
    verified = []
    for alias, user in data.get("accounts", {}).items():
        if alias == exclude or not user.get("session"):
            continue
        info = evaluate(data, alias, now)
        if info.get("checking"):
            continue
        if info["state"] == "verified":
            verified.append((-info["verified_at"], alias, info))
        if (
            info["state"] == "ready"
            and info.get("short", 0) > 0
            and info.get("week", 0) > 0
        ):
            candidates.append((info["week"], info["short"], alias, info))
    if not candidates:
        if verified:
            _, alias, info = min(verified)
            return alias, info
        return None, None
    if _prefs(data)["early_reset"]:
        candidates.sort(
            key=lambda item: (
                item[3]["resets"].get("short", float("inf")),
                item[2] != data["active"],
                -item[0],
                -item[1],
                item[2],
            )
        )
    else:
        candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    _, _, best_alias, best_info = candidates[0]
    return best_alias, best_info


def pending_reset(data, now, exclude=None):
    waiting = []
    for alias in data["accounts"]:
        if alias == exclude:
            continue
        info = evaluate(data, alias, now)
        plan = info.get("forecast")
        if info["state"] == "empty" and plan and plan["at"] > now:
            waiting.append((plan["at"], alias, plan["source"]))
    if waiting:
        at, alias, source = min(waiting)
        return dict(at=at, name=alias, source=source)
    return None


def earliest_short_reset(data, now=None):
    pending = pending_reset(data, time.time() if now is None else now)
    return pending["at"] if pending else None


def auto_switch_if_needed(now=None, force=False, recovering=False):
    """If active account's quota snapshot is empty, switch to best available account."""
    now = time.time() if now is None else now
    with accounts.registry() as data:
        prefs = _prefs(data)
        if prefs["source"] != "cockpit" or (
            not force and not prefs.get("auto_switch", False)
        ):
            return dict(status="disabled", account=data.get("active"))
        current = accounts.selected(data)
        info = evaluate(data, current, now)
        if info.get("reason") == "authentication":
            raise RuntimeError("Reauthorize the selected account with plan-api login.")
        if (
            prefs["early_reset"]
            and info.get("short", 0) > 0
            and info.get("week", 0) > 0
        ):
            best, other = select_best_account(data, now)
            if (
                best
                and best != current
                and other["state"] == "ready"
                and other["resets"].get("short", float("inf"))
                < info["resets"].get("short", float("inf"))
            ):
                accounts.activate(data, best, "auto")
                return dict(
                    status="switched",
                    from_account=current,
                    account=best,
                    snapshot=other,
                )
        if info["state"] != "empty" and (
            not recovering
            or info["state"] == "verified"
            or (info.get("week", 0) > 0 and info.get("short", 0) > 0)
        ):
            return dict(status="ok", account=current, snapshot=info)
        best, best_info = select_best_account(data, now=now)
        if best is not None:
            accounts.activate(data, best, "auto")
            return dict(
                status="switched",
                from_account=current,
                account=best,
                snapshot=best_info,
            )
        if prefs["auto"]:
            # Refresh stale data early, without overriding paused sync or in-flight jobs.
            for alias, entry in data.get("cockpit", {}).items():
                user = data["accounts"].get(alias, {})
                if (
                    not valid(user, entry)
                    or user.get("oauth_invalid")
                    or entry.get("started")
                    or entry.get("error")
                    or not entry.get("next")
                    or now - entry.get("recheck_at", 0) < 60
                ):
                    continue
                sample = entry.get("sample", {})
                if _measured(data, alias, now)["state"] == "unknown" or sample.get(
                    "at", 0
                ) <= user.get("api_limit_at", -1):
                    entry.update(next=0, recheck_at=now)
        return dict(
            status="waiting_recovery",
            account=current,
            next_reset=earliest_short_reset(data, now=now),
        )


def auto_switch_status(data=None):
    now = time.time()
    if data is None:
        with accounts.registry() as loaded:
            return auto_switch_status(loaded)
    prefs = _prefs(data)
    enabled = prefs["source"] == "cockpit" and bool(prefs.get("auto_switch", False))
    active = data.get("active")
    best, best_info = select_best_account(data, now=now, exclude=active)
    active_info = evaluate(data, active, now) if active else {"state": "unknown"}
    if not enabled:
        state = "disabled"
    elif active_info.get("reason") == "authentication":
        state = "reauthorize"
    elif active_info["state"] == "empty" and best is None:
        state = "waiting_recovery"
    else:
        state = "ready"
    return dict(
        enabled=enabled,
        state=state,
        active=active,
        pending=None if best else pending_reset(data, now, exclude=active),
        best_candidate=(
            dict(name=best, verified_at=best_info["verified_at"])
            if best and best_info["state"] == "verified"
            else dict(name=best, short=best_info["short"], week=best_info["week"])
            if best
            else None
        ),
        next_reset=earliest_short_reset(data, now=now),
    )


def valid(user, entry):
    return bool(
        user.get("session")
        and user.get("email")
        and entry
        and entry["email"] == user["email"]
    )


def decorate(users):
    with accounts.registry() as data:
        prefs = _prefs(data)
        for user in users:
            profile = data["accounts"].get(user["name"], {})
            user["auth"] = dict(
                history=profile.get("oauth_history", []),
                expires=(profile.get("session") or {}).get("expires"),
                next=checks.next_check(profile, prefs, time.time()),
            )
            user["limit"] = profile.get("limit_detail")
            user["history"] = profile.get("probe_history", [])
            entry = data.get("cockpit", {}).get(user["name"])
            info = evaluate(data, user["name"])
            if user["health"] == "limit" and info["state"] == "ready":
                user["health"] = "ready"
            if prefs["source"] == "manual":
                user["manualOnly"] = True
            elif (
                user["signed"]
                and valid(data["accounts"].get(user["name"], {}), entry)
                and user["email"] == entry["email"]
            ):
                now = time.time()
                profile = data["accounts"][user["name"]]
                probe = profile.get("probe", {})
                if probe:
                    user["probe"] = {
                        k: probe[k]
                        for k in ("model", "status", "at", "tokens")
                        if k in probe
                    }
                    if probe["status"] == "running" and not info.get("checking"):
                        user["probe"]["status"] = "temporary"
                if info.get("forecast"):
                    user["forecast"] = info["forecast"]
                user["canProbe"] = recovery.due(data, user["name"], now, manual=True)
                if info.get("checking"):
                    user["health"] = "checking"
                elif info["state"] == "verified":
                    user["health"] = "verified"
                if user["health"] == "saved":
                    if entry.get("error"):
                        user["health"] = "sync_error"
                    elif info["state"] == "unknown" or time.time() - last_seen > 100:
                        user["health"] = "stale"
                    elif info["state"] == "empty":
                        user["health"] = "empty"
                user["cockpit"] = {
                    k: entry[k]
                    for k in ("sample", "next", "error", "started")
                    if k in entry
                }
                user["cockpit"]["seen"] = last_seen
                user["cockpit"]["ttl"] = max(180, prefs["minutes"] * 120)
                user["cockpit"]["auto"] = prefs["auto"]


def snapshot(p, now):
    at = p["at"]
    if type(at) is not int or not 0 < at <= now + 120:
        raise ValueError
    result = {"at": at}
    for key in ("short", "week"):
        if key not in p:
            continue
        v, reset = p[key]["value"], p[key]["reset"]
        if type(v) not in (float, int) or not 0 <= v <= 100:
            raise ValueError
        if reset is not None and (type(reset) is not int or not 0 < reset < 4102444800):
            raise ValueError
        result[key] = dict(value=v, reset=reset)
    if len(result) == 1:
        raise ValueError
    return result


def cockpit(action, p):
    global last_seen
    if action == "scheduled":
        return checks.jobs(p)
    if action == "session":
        return {"status": checks.check_session(p["name"], manual=True)}
    if action == "probe":
        return recovery.check(p["name"], manual=True)
    now = int(time.time())
    with accounts.registry() as data:
        entries = data.setdefault("cockpit", {})
        prefs = _prefs(data)
        enabled = [
            e for n, e in entries.items() if valid(data["accounts"].get(n, {}), e)
        ]
        if action == "settings":
            return dict(
                prefs=prefs,
                online=bool(last_seen and now - last_seen < 100),
                seen=last_seen,
                count=len(enabled),
                started=max((e.get("started", 0) for e in enabled), default=0),
                last=max(
                    (e.get("sample", {}).get("at", 0) for e in enabled), default=0
                ),
                due=min((e.get("next", 0) for e in enabled), default=0),
                errors=sum(bool(e.get("error")) for e in enabled),
                auto_switch=auto_switch_status(data),
            )
        if action == "save":
            extras = {
                k: p.get(k, prefs[k])
                for k in ("oauth_watch", "early_reset", "window_probe")
            }
            interval = p.get("oauth_minutes", prefs["oauth_minutes"])
            if (
                any(type(v) is not bool for v in extras.values())
                or type(interval) is not int
                or interval not in (5, 10, 15, 30, 60)
            ):
                raise ValueError
            auto_sw = p.get("auto_switch", prefs["auto_switch"])
            auto_probe = p.get("auto_probe", prefs["auto_probe"])
            model = p.get("probe_model", prefs["probe_model"])
            if (
                type(auto_probe) is not bool
                or not isinstance(model, str)
                or (model and not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}", model))
                or (auto_probe and not model)
            ):
                raise ValueError
            if (
                p["source"] not in ("manual", "cockpit")
                or type(p["auto"]) is not bool
                or type(auto_sw) is not bool
                or type(p["minutes"]) is not int
                or p["minutes"] not in (1, 5, 10, 15, 30, 60)
            ):
                raise ValueError
            updated = dict(
                source=p["source"],
                auto=p["auto"],
                minutes=p["minutes"],
                auto_switch=auto_sw,
                oauth_minutes=interval,
                **extras,
                auto_probe=auto_probe,
                probe_model=model,
            )
            if updated != prefs:
                for e in enabled:
                    if prefs["source"] != updated["source"]:
                        e.pop("started", None)
                        e["ticket"] = uuid.uuid4().hex
                    if not e.get("started") and any(
                        updated[k] != prefs[k] for k in ("source", "minutes", "auto")
                    ):
                        e["next"] = (
                            0 if updated["auto"] else now + updated["minutes"] * 60
                        )
                data["sync_settings"] = updated
            return {}
        if action == "now":
            if prefs["source"] != "cockpit":
                raise ValueError
            for e in enabled:
                e["next"] = 0
            return {}
        if action == "jobs":
            last_seen = now
            jobs = []
            for name, entry in sorted(
                entries.items(), key=lambda pair: pair[1].get("next", 0)
            ):
                if not valid(data["accounts"].get(name, {}), entry):
                    continue
                if now - entry.get("started", 0) < 95:
                    continue
                if prefs["source"] == "cockpit" and (
                    entry.get("next") == 0
                    or (prefs["auto"] and now >= entry.get("next", 0))
                ):
                    jobs.append(
                        dict(name=name, email=entry["email"], ticket=entry["ticket"])
                    )
            return {"jobs": jobs}
        name = p["name"]
        user = data["accounts"][name]
        entry = entries.get(name)
        if action == "off":
            entries.pop(name, None)
        elif prefs["source"] != "cockpit":
            raise ValueError
        elif action == "on" and user.get("session") and user.get("email"):
            entries[name] = dict(email=user["email"], ticket=uuid.uuid4().hex, next=0)
        elif not valid(user, entry):
            raise ValueError
        elif action == "refresh":
            entry["next"] = 0
        elif action == "start" and p["ticket"] == entry["ticket"]:
            if now - entry.get("started", 0) < 95 or (
                entry.get("next") and (not prefs["auto"] or now < entry["next"])
            ):
                raise ValueError
            entry.update(started=now, next=0, ticket=uuid.uuid4().hex)
            return {"ticket": entry["ticket"]}
        elif action == "push" and p["ticket"] == entry["ticket"]:
            error = p.get("error")
            if error is None:
                latest = snapshot(p, now)
                if latest["at"] < entry.get("sample", {}).get("at", 0):
                    raise ValueError
                recovery.observe(entry, latest, prefs)
                entry["sample"] = latest
            elif error not in ("match", "cli", "window"):
                raise ValueError
            started = entry.pop("started", now)
            entry.update(
                error=error,
                next=max(now + 10, (now if error else started) + prefs["minutes"] * 60),
                ticket=uuid.uuid4().hex,
            )
        else:
            raise ValueError
    return {}
