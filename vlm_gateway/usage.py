"""Local, content-free request ledger."""

import fcntl
import json
import math
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import date

from .accounts import directory


def connect():
    db = sqlite3.connect(directory() / "usage.sqlite3", timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS calls(
        ts REAL, account TEXT, model TEXT, ok INTEGER, latency_ms INTEGER,
        input INTEGER, cached INTEGER, output INTEGER, reasoning INTEGER, total INTEGER)""")
    return db


def record(alias, model, start, ok, usage):
    u = usage or {}
    with closing(connect()) as db, db:
        db.execute(
            "INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                time.time(),
                alias,
                model,
                int(ok),
                round((time.monotonic() - start) * 1000),
                u.get("input_tokens"),
                (u.get("input_tokens_details") or {}).get("cached_tokens"),
                u.get("output_tokens"),
                (u.get("output_tokens_details") or {}).get("reasoning_tokens"),
                u.get("total_tokens"),
            ),
        )


def report(account=None, days=None):
    if days is not None and days <= 0:
        raise ValueError("days must be positive")
    now = time.time()
    with closing(connect()) as db:
        return _rows(db, account, now - days * 86400 if days else 0, now)


def _rows(db, account, start, end):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    return [
        dict(row)
        for row in cursor.execute(
            """
        SELECT account, model, count(*) calls, sum(1-ok) failed,
        count(*)-count(total) unmetered, sum(input) input, sum(cached) cached,
        sum(output) output, sum(reasoning) reasoning, sum(total) total,
        round(avg(latency_ms)) avg_ms FROM calls
        WHERE ts BETWEEN ? AND ? AND (? IS NULL OR account=?)
        GROUP BY account, model ORDER BY account, model
        """,
            (start, end, account, account),
        )
    ]


def _backup(db, today):
    folder = directory() / "usage-backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"usage-{today.weekday()}.sqlite3"
    with (folder / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if target.exists() and date.fromtimestamp(target.stat().st_mtime) == today:
            return
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            path = tmp.name
        try:
            with closing(sqlite3.connect(path)) as copy:
                db.backup(copy)
                if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("Invalid usage backup")
            os.replace(path, target)
        finally:
            if os.path.exists(path):
                os.unlink(path)


def _estimate(rows):
    """Optional local USD rates per million tokens. No built-in pricing."""
    path = directory() / "prices.json"
    try:
        prices = json.loads(path.read_text())
        if not isinstance(prices, dict):
            return "invalid"
        for rates in prices.values():
            if (
                not isinstance(rates, list)
                or len(rates) != 3
                or any(type(r) not in (int, float) or not 0 <= r <= 1e9 for r in rates)
            ):
                return "invalid"
    except FileNotFoundError:
        return "off"
    except (OSError, ValueError):
        return "invalid"
    for row in rows:
        rates = prices.get(row["model"])
        row["estimated_usd"] = None
        if (
            rates
            and not row["unmetered"]
            and row["input"] is not None
            and row["output"] is not None
        ):
            cached = row["cached"] or 0
            row["estimated_usd"] = round(
                (
                    (row["input"] - cached) * rates[0]
                    + cached * rates[1]
                    + row["output"] * rates[2]
                )
                / 1e6,
                10,
            )
    return "on"


def overview(days):
    if days not in (1, 7, 30, 90, None):
        raise ValueError("Invalid time range")
    with closing(connect()) as db:
        saved = True
        try:
            _backup(db, date.today())
        except (OSError, sqlite3.Error):
            saved = False
        db.execute("BEGIN")
        now = time.time()
        first = db.execute("SELECT min(ts) FROM calls WHERE ts<=?", (now,)).fetchone()[
            0
        ]
        span = days or max(
            1, math.ceil((now - (first if first is not None else now)) / 86400)
        )
        step = 3600 if days == 1 else math.ceil(span / 90) * 86400
        count = math.ceil(span * 86400 / step)
        start = now - span * 86400
        rows = _rows(db, None, start, now)
        points = [
            dict(account=a, model=m, bucket=b, i=i, o=o, t=t, n=n)
            for a, m, b, i, o, t, n in db.execute(
                """
                SELECT account,model,min(?,cast((?-ts)/? AS integer)) bucket,
                sum(input),sum(output),sum(total),count(*)
                FROM calls WHERE ts BETWEEN ? AND ?
                GROUP BY account,model,bucket ORDER BY account,model,bucket
            """,
                (count - 1, now, step, start, now),
            )
        ]
        last = db.execute(
            "SELECT account,model,ts,ok FROM calls WHERE ts<=? ORDER BY ts DESC,rowid DESC LIMIT 1",
            (now,),
        ).fetchone()
    return dict(
        rows=rows,
        points=points,
        window=dict(start=start, end=now, step=step, count=count),
        recent=dict(zip(("account", "model", "at", "ok"), last)) if last else None,
        backup=saved,
        pricing=_estimate(rows),
    )
