"""From a small start to a weekly target: what to do next, and whether the numbers get there.

Two parts. The ladder is the list of welcome offers, done in the order a small balance allows.
After that, growth can only come from gaps, so the projection replays the gaps actually logged,
reinvesting everything, and repeats those weeks until the target is met or growth stops.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from . import config, gaps
from .bonus import ladder
from .bonus.offers import Offer
from .paper import MAX_SHARE, MIN_ORDER_SHARE, MIN_STAKE, POLYMARKET_MIN_SHARES, USDC_MOVE_COST

MAX_WEEKS = 520


@dataclass(frozen=True)
class Projection:
    weekly_target: float  # rand
    best_week: float  # rand a week with unlimited money, at the measured gaps
    first_week: float  # rand made in the first week from the starting balance
    weeks: int | None  # weeks until a week's profit reaches the target; None if it never does
    after_year: float  # balance after 52 weeks
    found: int  # gaps measured
    days: float


def _week(balance: float, found: gaps.Measured, usd_zar: float) -> float:
    """Balance after one average week. Every gap is taken in turn with everything reinvested."""
    start = balance
    for gap in found.gaps:
        room = gap["room"] * usd_zar
        stake = min(balance * MAX_SHARE, room)
        if "polymarket" in gap["sites"]:
            smallest = POLYMARKET_MIN_SHARES * usd_zar / (1 + gap["edge"])
            if stake < smallest:
                stake = smallest if smallest <= min(balance * MIN_ORDER_SHARE, room) else 0.0
        if stake >= MIN_STAKE:
            # Winnings land on one site, so about half the stake has to be moved back.
            balance += stake * (gap["paid_edge"] - USDC_MOVE_COST / 2)
    return start + (balance - start) * 7 / found.days


def project(balance: float, found: gaps.Measured, usd_zar: float,
            target_usd: float = config.WEEKLY_TARGET_USD) -> Projection:
    target = target_usd * usd_zar
    now, first, after_year, weeks = balance, None, balance, None
    for week in range(1, MAX_WEEKS + 1):
        later = _week(now, found, usd_zar)
        made = later - now
        first = made if first is None else first
        now = later
        if week == 52:
            after_year = now
        if weeks is None and made >= target:
            weeks = week
        if week >= 52 and (weeks is not None or made <= 0.005):
            break
    return Projection(target, found.weekly_usd * usd_zar, first or 0.0, weeks, after_year,
                      len(found.gaps), found.days)


def summary(conn: sqlite3.Connection, bankroll: float, listed: list[Offer], usd_zar: float,
            margin: float = ladder.MARGIN, done: set[str] = frozenset()) -> dict:
    """Everything `betarb grow` prints and the dashboard shows."""
    steps, waiting = ladder.build(bankroll, listed, margin, done)
    after = steps[-1].bankroll if steps else bankroll
    return {
        "bankroll": bankroll, "usd_zar": usd_zar, "margin": margin, "after_offers": round(after, 2),
        "steps": [{
            "id": s.offer.id, "bookmaker": s.offer.bookmaker, "kind": s.offer.kind, "check": s.offer.check,
            "amount": s.offer.amount, "times": s.offer.times, "keep": round(s.keep, 2),
            "cash_needed": round(s.cash_needed, 2), "odds": s.odds, "cover_odds": round(s.cover_odds, 2),
            "first_bet": round(s.first_bet, 2), "first_cover": round(s.first_cover, 2),
            "deposit": round(s.deposit, 2), "bankroll": round(s.bankroll, 2)} for s in steps],
        "waiting": [o.bookmaker for o in waiting],
        "projections": {plan: project(after, gaps.measured(conn, plan), usd_zar).__dict__
                        for plan in ("main", "wider")},
    }
