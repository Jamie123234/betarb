"""One full step: check prices, settle finished matches, place practice bets, log the balance.

The local app calls this on a timer; the hosted version calls it from a scheduled job.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import config, gaps, paper, store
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
    accounts = {"main": paper.connect(),
                "wider": paper.connect(paper.WIDER_PATH)}
    try:
        summary = run_scan(arb_conn, sports or list(config.SPORTS),
                           extra_sets={"wider": config.WIDER_SITES})
        result.errors += summary.errors
        gaps.log(arb_conn, summary.rows)
        now = datetime.now(timezone.utc)
        for name, pconn in accounts.items():
            settled = paper.settle(pconn)
            paper.rebalance(pconn, config.PAPER_SITES if name == "main" else config.WIDER_SITES)
            taken = paper.take_gaps(pconn, summary.rows, fx, plan=name)
            last = paper.get_meta(pconn, "last_offer_try")
            if last is None or now - datetime.fromisoformat(last) > OFFER_RETRY:
                paper.set_meta(pconn, "last_offer_try", now.isoformat(timespec="seconds"))
                notes = paper.take_offers(pconn, fx)
                result.notes += [f"{name}: {n}" for n in notes]
            paper.set_meta(pconn, "usd_zar", str(fx))
            if taken:
                result.notes.append(f"{name}: {taken} new practice bet(s)")
            if name == "main":
                result.settled, result.taken = settled, taken
            paper.record_history(pconn)
    finally:
        arb_conn.close()
        for pconn in accounts.values():
            pconn.close()
    return result
