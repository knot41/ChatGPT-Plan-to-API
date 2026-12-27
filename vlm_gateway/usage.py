"""Local, content-free request ledger."""

import sqlite3
import time
from contextlib import closing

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
    since = time.time() - days * 86400 if days else 0
    with closing(connect()) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in db.execute(
                """SELECT account,model,count(*) calls,
          sum(1-ok) failed,count(*)-count(total) unmetered,
          sum(input) input,sum(cached) cached,sum(output) output,
          sum(reasoning) reasoning,sum(total) total,round(avg(latency_ms)) avg_ms
          FROM calls WHERE ts>=? AND (? IS NULL OR account=?)
          GROUP BY account,model ORDER BY account,model""",
                (since, account, account),
            )
        ]
