"""Optional Cockpit quota snapshots, independent of manual entries."""

import time
import uuid

from . import accounts

last_seen = 0
DEFAULT = dict(source="cockpit", auto=True, minutes=5)


def valid(user, entry):
    return bool(
        user.get("session")
        and user.get("email")
        and entry
        and entry["email"] == user["email"]
    )


def decorate(users):
    with accounts.registry() as data:
        prefs = data.get("sync_settings", DEFAULT)
        for user in users:
            entry = data.get("cockpit", {}).get(user["name"])
            if prefs["source"] == "manual":
                user["manualOnly"] = True
            elif (
                user["signed"]
                and valid(data["accounts"].get(user["name"], {}), entry)
                and user["email"] == entry["email"]
            ):
                user["cockpit"] = {
                    k: entry[k] for k in ("sample", "next", "error") if k in entry
                }
                user["cockpit"]["seen"] = last_seen
                user["cockpit"]["ttl"] = max(600, prefs["minutes"] * 120)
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
    now = int(time.time())
    with accounts.registry() as data:
        entries = data.setdefault("cockpit", {})
        prefs = data.get("sync_settings", DEFAULT)
        enabled = [
            e for n, e in entries.items() if valid(data["accounts"].get(n, {}), e)
        ]
        if action == "settings":
            return dict(
                prefs=prefs,
                online=bool(last_seen and now - last_seen < 100),
                seen=last_seen,
                count=len(enabled),
                last=max(
                    (e.get("sample", {}).get("at", 0) for e in enabled), default=0
                ),
                due=min((e.get("next", 0) for e in enabled), default=0),
                errors=sum(bool(e.get("error")) for e in enabled),
            )
        if action == "save":
            if (
                p["source"] not in ("manual", "cockpit")
                or type(p["auto"]) is not bool
                or type(p["minutes"]) is not int
                or p["minutes"] not in (1, 5, 10, 15, 30, 60)
            ):
                raise ValueError
            updated = {k: p[k] for k in DEFAULT}
            if updated != prefs:
                for e in enabled:
                    e.update(
                        next=now if updated["auto"] else now + updated["minutes"] * 60,
                        ticket=uuid.uuid4().hex,
                    )
                data["sync_settings"] = updated
            return {}
        if action == "now":
            if prefs["source"] != "cockpit":
                raise ValueError
            for e in enabled:
                e.update(next=0, ticket=uuid.uuid4().hex)
            return {}
        if action == "jobs":
            last_seen = now
            jobs = []
            for name, entry in sorted(
                entries.items(), key=lambda pair: pair[1].get("next", 0)
            ):
                if not valid(data["accounts"].get(name, {}), entry):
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
            entry.update(next=0, ticket=uuid.uuid4().hex)
        elif action == "push" and p["ticket"] == entry["ticket"]:
            error = p.get("error")
            if error is None:
                latest = snapshot(p, now)
                if latest["at"] < entry.get("sample", {}).get("at", 0):
                    raise ValueError
                entry["sample"] = latest
            elif error not in ("match", "cli", "window"):
                raise ValueError
            entry.update(
                error=error, next=now + prefs["minutes"] * 60, ticket=uuid.uuid4().hex
            )
        else:
            raise ValueError
    return {}
