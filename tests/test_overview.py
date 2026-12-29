import sqlite3
import time
from contextlib import closing

import pytest

from vlm_gateway import accounts, usage, web


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "ROOT", tmp_path / "test")


def test_history_consistency_and_backup():
    now = time.time()
    with closing(usage.connect()) as db, db:
        for age, model in [
            (0, "one"),
            (0, "two"),
            (76, "one"),
            (195, "one"),
            (-10, "future"),
        ]:
            db.execute(
                "INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?)",
                (now - age * 86400, "A", model, 1, 10, 15, 1, 3, 2, 18),
            )
    for days, n in [(1, 2), (7, 2), (30, 2), (90, 3), (None, 4)]:
        view = web.snapshot(days)
        assert view["backup"]
        assert view["window"]["count"] <= 90
        assert sum(p["n"] for p in view["points"]) == n
        assert sum(r["calls"] for r in view["rows"]) == n
        assert all(0 <= p["bucket"] < view["window"]["count"] for p in view["points"])
        assert {p["model"] for p in view["points"]} == {"one", "two"}
        assert view["recent"]["model"] == "two"
    copies = list((accounts.ROOT / "usage-backups").glob("*.sqlite3"))
    assert len(copies) == 1
    assert copies[0].stat().st_mode & 0o077 == 0
    with closing(sqlite3.connect(copies[0])) as db:
        assert db.execute("select count(*) from calls").fetchone() == (5,)
    with pytest.raises(ValueError):
        web.snapshot(365)


def test_optional_prices_and_backup_failure(monkeypatch):
    def denied(*args):
        raise PermissionError

    monkeypatch.setattr(usage, "_backup", denied)
    usage.record(
        "A",
        "one",
        time.monotonic(),
        True,
        dict(
            input_tokens=12,
            output_tokens=3,
            total_tokens=15,
            input_tokens_details=dict(cached_tokens=2),
        ),
    )
    usage.record("A", "two", time.monotonic(), False, None)
    assert web.snapshot(1)["pricing"] == "off"
    prices = accounts.ROOT / "prices.json"
    prices.write_text('{"one":[1,0.5,5]}')
    view = web.snapshot(1)
    assert not view["backup"]
    assert view["rows"][0]["estimated_usd"] == 26 / 1e6
    assert view["rows"][1]["estimated_usd"] is None
    prices.write_text('{"one":[-1,2,3]}')
    assert web.snapshot(1)["pricing"] == "invalid"
