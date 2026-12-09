"""SQLite log of every scan and every matched event's best prices."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    seconds REAL,
    listings TEXT,        -- json: venue -> listings fetched
    matched INTEGER,      -- events listed on two or more venues
    priced INTEGER,       -- matched events with a price on both teams
    arbs INTEGER,
    requests INTEGER,
    errors TEXT
);
CREATE TABLE IF NOT EXISTS snapshots (
    run_id INTEGER NOT NULL REFERENCES runs(run_id),
    ts TEXT NOT NULL,
    event_key TEXT NOT NULL,
    sport TEXT NOT NULL,
    title TEXT,
    start_at TEXT,
    hours_to_start REAL,
    venues TEXT,
    match_score REAL,
    start_gap_hours REAL,
    team_a TEXT, venue_a TEXT, price_a REAL, cost_a REAL,
    team_b TEXT, venue_b TEXT, price_b REAL, cost_b REAL,
    raw_total REAL,       -- the same two legs before fees
    total_cost REAL,
    roi REAL,
    units REAL,
    outlay REAL,
    profit REAL,
    is_arb INTEGER,
    confirmed INTEGER,    -- still an arbitrage when both books were read again
    confirm_cost REAL,
    confirm_profit REAL,
    confirm_seconds REAL,
    usable_arb INTEGER,   -- a gap using only the sites the practice account may bet on
    fill_cost REAL,       -- prices read again a few seconds later, for the second bet
    fill_profit REAL,
    confirm_venue_a TEXT, confirm_cost_a REAL, confirm_ref_a TEXT,
    confirm_venue_b TEXT, confirm_cost_b REAL, confirm_ref_b TEXT,
    fill_venue_a TEXT, fill_cost_a REAL, fill_ref_a TEXT,
    fill_venue_b TEXT, fill_cost_b REAL, fill_ref_b TEXT
);
CREATE INDEX IF NOT EXISTS snapshots_event ON snapshots(event_key, run_id);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    have = {row["name"] for row in conn.execute("PRAGMA table_info(snapshots)")}
    wanted = [("raw_total", "REAL"), ("confirmed", "INTEGER"), ("confirm_cost", "REAL"),
              ("confirm_profit", "REAL"), ("confirm_seconds", "REAL"), ("usable_arb", "INTEGER"),
              ("fill_cost", "REAL"), ("fill_profit", "REAL")]
    for prefix in ("confirm_", "fill_"):
        for side in ("a", "b"):
            wanted += [(f"{prefix}venue_{side}", "TEXT"), (f"{prefix}cost_{side}", "REAL"),
                       (f"{prefix}ref_{side}", "TEXT")]
    for column, kind in wanted:
        if column not in have:
            conn.execute(f"ALTER TABLE snapshots ADD COLUMN {column} {kind}")
    conn.commit()
    return conn


def start_run(conn: sqlite3.Connection, started_at: str) -> int:
    cur = conn.execute("INSERT INTO runs (started_at) VALUES (?)", (started_at,))
    conn.commit()
    return int(cur.lastrowid)


def finish_run(conn: sqlite3.Connection, run_id: int, **fields: object) -> None:
    columns = ", ".join(f"{name} = ?" for name in fields)
    conn.execute(f"UPDATE runs SET {columns} WHERE run_id = ?", (*fields.values(), run_id))
    conn.commit()


def add_snapshots(conn: sqlite3.Connection, rows: list[dict]) -> None:
    if not rows:
        return
    names = [name for name in rows[0] if name != "plans"]  # plans stay in memory
    sql = f"INSERT INTO snapshots ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})"
    conn.executemany(sql, [tuple(row[name] for name in names) for row in rows])
    conn.commit()


def prune(conn: sqlite3.Connection, days: float, quiet_hours: float | None = None) -> int:
    """Drop price snapshots older than `days` to keep the log small (runs are kept). With
    `quiet_hours`, rows without a gap are dropped once they are that old."""
    cur = conn.execute("DELETE FROM snapshots WHERE ts < strftime('%Y-%m-%dT%H:%M:%S', 'now', ?)", (f"-{days} days",))
    if quiet_hours is not None:
        more = conn.execute("DELETE FROM snapshots WHERE COALESCE(is_arb, 0) = 0 AND "
                            "ts < strftime('%Y-%m-%dT%H:%M:%S', 'now', ?)", (f"-{quiet_hours} hours",))
        conn.commit()
        conn.execute("VACUUM")
        return cur.rowcount + more.rowcount
    conn.commit()
    conn.execute("VACUUM")
    return cur.rowcount
