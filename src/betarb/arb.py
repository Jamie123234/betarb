"""Arbitrage maths for a two-outcome match.

Every level is the all-in cost of a contract paying $1 if that team wins. Holding one
contract on each team returns exactly $1 whoever wins, so the pair is an arbitrage when
the two costs add up to less than $1.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Level


@dataclass
class ArbResult:
    best_a: Level | None = None
    best_b: Level | None = None
    units: float = 0.0  # $1 payouts that can be bought while each extra pair still profits
    outlay: float = 0.0  # total cost of those pairs
    profit: float = 0.0  # locked-in profit across those pairs

    @property
    def total_cost(self) -> float | None:
        if self.best_a is None or self.best_b is None:
            return None
        return self.best_a.cost + self.best_b.cost

    @property
    def is_arb(self) -> bool:
        return self.total_cost is not None and self.total_cost < 1.0

    @property
    def roi(self) -> float:
        """Return on money staked at the best prices (negative when there is no arbitrage)."""
        total = self.total_cost
        return (1.0 - total) / total if total else 0.0


def evaluate(asks_a: list[Level], asks_b: list[Level], min_size: float = 0.0) -> ArbResult:
    side_a = sorted((lv for lv in asks_a if lv.size >= min_size), key=lambda lv: lv.cost)
    side_b = sorted((lv for lv in asks_b if lv.size >= min_size), key=lambda lv: lv.cost)
    result = ArbResult(side_a[0] if side_a else None, side_b[0] if side_b else None)
    if not result.is_arb:
        return result

    # Walk both books from the best price, pairing contracts while the pair still costs under $1.
    i = j = 0
    left_a, left_b = side_a[0].size, side_b[0].size
    while i < len(side_a) and j < len(side_b):
        pair_cost = side_a[i].cost + side_b[j].cost
        if pair_cost >= 1.0:
            break
        take = min(left_a, left_b)
        result.units += take
        result.outlay += take * pair_cost
        result.profit += take * (1.0 - pair_cost)
        left_a -= take
        left_b -= take
        if left_a <= 1e-9:
            i += 1
            left_a = side_a[i].size if i < len(side_a) else 0.0
        if left_b <= 1e-9:
            j += 1
            left_b = side_b[j].size if j < len(side_b) else 0.0
    return result
