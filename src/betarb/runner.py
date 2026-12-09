"""One full step: check prices, settle finished matches, place practice bets, log the balance.

The local app calls this on a timer; the hosted version calls it from a scheduled job.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import config, paper, store
from .bonus import hedges
from .scanner import run_scan

OFFER_RETRY = timedelta(hours=1)


@dataclass
class TickResult:
    settled: int = 0
    taken: int = 0
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def tick(sports: list[str] | None = None, usd_zar: float | None = None) -> TickResult:
    result = TickResult()
    fx = usd_zar or hedges.usd_zar()
    arb_conn = store.connect(config.DB_PATH)
    pconn = paper.connect()
    try:
        summary = run_scan(arb_conn, sports or list(config.SPORTS))
        result.errors += summary.errors
        result.settled = paper.settle(pconn)
        result.taken = paper.take_gaps(pconn, summary.rows, fx)
        last = paper.get_meta(pconn, "last_offer_try")
        now = datetime.now(timezone.utc)
        if last is None or now - datetime.fromisoformat(last) > OFFER_RETRY:
            paper.set_meta(pconn, "last_offer_try", now.isoformat(timespec="seconds"))
            result.notes += paper.take_offers(pconn, fx)
        if result.taken:
            result.notes.append(f"{result.taken} new practice bet(s)")
        paper.record_history(pconn)
    finally:
        arb_conn.close()
        pconn.close()
    return result
