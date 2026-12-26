"""Offers you have found, read from offers.toml, and a ledger of the ones you have done."""
from __future__ import annotations

import os
import sqlite3
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from .maths import KINDS

ROOT = Path(__file__).resolve().parents[3]
OFFERS_PATH = Path(os.environ.get("BETARB_OFFERS", ROOT / "offers.toml"))
LEDGER_PATH = ROOT / "data" / "bonus.sqlite"


@dataclass(frozen=True)
class Offer:
    id: str
    bookmaker: str
    kind: str
    amount: float  # stake for qualifying / risk_free, free-bet value, or bonus size
    min_odds: float = 1.0
    wagering: float = 0.0  # rand of turnover required (deposit_bonus)
    refund: float = 0.0  # free bet paid back on a loss (risk_free)
    retention: float = 0.7  # expected share of a refund free bet you keep
    expires: date | None = None
    notes: str = ""
    skip: str = ""  # reason the system will not use this offer
    check: str = ""  # what to confirm in the bookmaker's own terms first; not practised until then
    times: float = 0.0  # how many times it must be bet through (rollover_bonus, deposit_bonus)
    match: float = 0.0  # deposit_bonus: bonus per rand deposited (1.0 = 100%)
    rolls_deposit: bool = True  # deposit_bonus: is the deposit counted in the bet-through too?


def load_offers(path: Path = OFFERS_PATH) -> list[Offer]:
    if not path.exists():
        return []
    data = tomllib.loads(path.read_text())
    offers = []
    for entry in data.get("offer", []):
        kind = entry.get("kind")
        if kind not in KINDS:
            raise ValueError(f"offer {entry.get('id')!r}: kind must be one of {', '.join(KINDS)}")
        expires = entry.get("expires")
        offers.append(Offer(
            id=str(entry["id"]), bookmaker=str(entry["bookmaker"]), kind=kind,
            amount=float(entry["amount"]), min_odds=float(entry.get("min_odds", 1.0)),
            wagering=float(entry.get("wagering", 0.0)), refund=float(entry.get("refund", 0.0)),
            retention=float(entry.get("retention", 0.7)),
            expires=expires if isinstance(expires, date) else None,
            notes=str(entry.get("notes", "")), skip=str(entry.get("skip", "")),
            check=str(entry.get("check", "")), times=float(entry.get("times", 0.0)),
            match=float(entry.get("match", 0.0)), rolls_deposit=bool(entry.get("rolls_deposit", True)),
        ))
    ids = [offer.id for offer in offers]
    if len(ids) != len(set(ids)):
        raise ValueError("offer ids in offers.toml must be unique")
    return offers


LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS done (
    offer_id TEXT PRIMARY KEY,
    bookmaker TEXT,
    kind TEXT,
    done_at TEXT,
    planned REAL,   -- locked-in result the plan showed, rand
    actual REAL,    -- what actually landed, rand
    notes TEXT
);
"""


def ledger(path: Path = LEDGER_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(LEDGER_SCHEMA)
    return conn


def record(conn: sqlite3.Connection, offer: Offer, planned: float | None, actual: float,
           notes: str = "") -> None:
    conn.execute(
        "INSERT OR REPLACE INTO done VALUES (?, ?, ?, ?, ?, ?, ?)",
        (offer.id, offer.bookmaker, offer.kind,
         datetime.now(timezone.utc).isoformat(timespec="seconds"), planned, actual, notes))
    conn.commit()


def done_ids(conn: sqlite3.Connection) -> set[str]:
    return {row["offer_id"] for row in conn.execute("SELECT offer_id FROM done")}
