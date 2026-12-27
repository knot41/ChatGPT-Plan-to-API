"""Read a single matching Codex account via the optional Cockpit CLI."""

import json
import subprocess


def query(cli, *args):
    proc = subprocess.run(
        [str(cli), "--json", *args],
        capture_output=True,
        timeout=40,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode:
        raise RuntimeError("Cockpit CLI failed. Check the desktop app and CLI access.")
    return json.loads(proc.stdout)


def fetch(cli, email):
    matches = [
        a
        for a in query(cli, "list", "codex")
        if email.strip() and a["email"].strip().casefold() == email.strip().casefold()
    ]
    if len(matches) != 1:
        return {"error": "match"}
    key = matches[0]["id"]
    item = query(cli, "account", "quota", "codex", key, "--refresh")
    if item.get("accountId") != key:
        return {"error": "match"}
    quota = item["quota"]
    if quota.get("status") != "available":
        return {"error": "cli"}
    result = {"at": int(quota["updatedAt"])}
    for src, dest, minutes in (("hourly", "short", 300), ("weekly", "week", 10080)):
        raw = quota["data"].get(src)
        if not raw:
            continue
        if raw.get("windowMinutes") != minutes:
            return {"error": "window"}
        percent = raw.get("remainingPercent")
        reset = raw.get("resetAt")
        if type(percent) not in (int, float) or not 0 <= percent <= 100:
            return {"error": "cli"}
        if reset is not None and type(reset) is not int:
            return {"error": "cli"}
        result[dest] = {"value": percent, "reset": reset}
    return result if len(result) > 1 else {"error": "cli"}
