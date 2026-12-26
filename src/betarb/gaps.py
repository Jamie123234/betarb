"""A small permanent record of every gap an account could have bet on.

The price log is pruned after a few days to stay small, which used to throw away the only
evidence of how much money there is to make. This keeps one row per match and site set: the
price when it first qualified, what the second bet would really have paid, and how long it lasted.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import config
from .paper import MIN_EDGE, pick_gap

SCHEMA = """
CREATE TABLE IF NOT EXISTS gap_log (
    plan TEXT NOT NULL,        -- main | wider: which sites it used
    event_key TEXT NOT NULL,
    day TEXT NOT NULL,         -- date of the match, so a rematch is its own row
    sport TEXT, title TEXT, start_at TEXT, hours_to_start REAL,
    sites TEXT,
    first_ts TEXT, last_ts TEXT, sightings INTEGER,
    edge REAL,                 -- return at the re-checked prices when first seen
    paid_edge REAL,            -- return after the second bet's price a few seconds later
    room REAL,                 -- dollars that could be staked across both teams
    PRIMARY KEY (plan, event_key, day)
);
CREATE TABLE IF NOT EXISTS gap_log_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def prepare(conn: sqlite3.Connection) -> None:
    """Create the tables, filling them once from whatever the price log still holds."""
    conn.executescript(SCHEMA)
    if conn.execute("SELECT 1 FROM gap_log_meta WHERE key = 'since'").fetchone():
        return
    first = conn.execute("SELECT MIN(ts) FROM snapshots").fetchone()[0]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute("INSERT INTO gap_log_meta VALUES ('since', ?)", (first or now,))
    old = conn.execute("SELECT * FROM snapshots WHERE confirmed = 1 AND confirm_venue_a IS NOT NULL "
                       "ORDER BY ts").fetchall()
    for raw in old:
        row = {**dict(raw), "usable_arb": 1}
        if (row["start_gap_hours"] or 0) > config.max_start_gap(row["sport"]):
            continue  # matched under the old, looser rule: probably two different games
        used = {row["confirm_venue_a"], row["confirm_venue_b"]}
        for plan, sites in (("main", config.PAPER_SITES), ("wider", config.WIDER_SITES)):
            if used <= sites:
                _add(conn, plan, row, row["ts"], None)
    conn.commit()


def _add(conn: sqlite3.Connection, plan: str, row: dict, ts: str, source: str | None) -> bool:
    bet = pick_gap(row, source)
    if bet is None:
        return False
    conn.execute(
        "INSERT INTO gap_log VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?) "
        "ON CONFLICT(plan, event_key, day) DO UPDATE SET last_ts = excluded.last_ts, "
        "sightings = sightings + 1",
        (plan, row["event_key"], (row.get("start_at") or ts)[:10], row["sport"], row["title"],
         row.get("start_at"), row.get("hours_to_start"), "+".join(sorted({bet.site_a, bet.site_b})),
         ts, ts, bet.edge, bet.paid_edge, bet.units * (bet.cost_a + bet.cost_b)))
    return True


def log(conn: sqlite3.Connection, rows: list[dict], plans: tuple[str, ...] = ("main", "wider")) -> int:
    prepare(conn)
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    added = sum(_add(conn, plan, row, ts, plan) for row in rows for plan in plans)
    conn.commit()
    return added


@dataclass(frozen=True)
class Measured:
    days: float
    gaps: list[sqlite3.Row]

    @property
    def weekly_usd(self) -> float:
        """Most that could be made in a week with unlimited money, taking each gap once."""
        return sum(g["room"] * g["paid_edge"] for g in self.gaps) * 7 / self.days


def measured(conn: sqlite3.Connection, plan: str, window_days: float = 28) -> Measured:
    prepare(conn)
    now = datetime.now(timezone.utc)
    since = datetime.fromisoformat(conn.execute(
        "SELECT value FROM gap_log_meta WHERE key = 'since'").fetchone()[0])
    start = max(since, now - timedelta(days=window_days))
    rows = conn.execute("SELECT * FROM gap_log WHERE plan = ? AND first_ts >= ? AND edge >= ? "
                        "ORDER BY first_ts", (plan, start.isoformat(timespec="seconds"), MIN_EDGE)).fetchall()
    return Measured(max((now - start).total_seconds() / 86400, 1.0), rows)
