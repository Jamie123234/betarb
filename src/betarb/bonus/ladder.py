"""Which welcome offers to do, and in what order, when you start with very little money.

Every bet is covered at a second South African bookmaker, so it all stays in rand and there is
no large minimum order. Real odds are only known on the day, so the plan assumes the two
bookmakers' odds add up to `margin` over 100%. Offers that a small balance would spoil are left
until earlier ones have grown it.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import maths
from .offers import Offer

MARGIN = 0.06  # assumed: both sides of a match at two bookmakers cost about 6% over fair
ODDS = [1.3 + 0.1 * i for i in range(48)]  # 1.3 to 6.0
AMPLE = 1_000_000.0


@dataclass(frozen=True)
class Step:
    offer: Offer
    keep: float  # rand kept whoever wins
    cash_needed: float  # your own rand tied up at the most stretched point
    odds: float  # bookmaker odds to look for
    cover_odds: float  # odds on the other team at the second bookmaker, at the assumed margin
    first_bet: float  # rand of bonus (or deposit plus bonus) on the first bet
    first_cover: float
    deposit: float = 0.0
    bankroll: float = 0.0  # your money after this step


def _at(offer: Offer, odds: float, cash: float, margin: float) -> Step | None:
    cost = 1 + margin - 1 / odds
    if not 0 < cost < 1:
        return None
    if offer.kind in ("free_bet_snr", "free_bet_sr"):
        plan = maths.free_bet(offer.amount, odds, cost, offer.kind == "free_bet_sr")
        return Step(offer, plan.result, plan.hedge_outlay, odds, 1 / cost, offer.amount, plan.hedge_outlay)
    if offer.kind == "rollover_bonus":
        roll = maths.rollover(offer.amount, offer.amount * offer.times, odds, cost)
        return Step(offer, roll.value, roll.cash_needed, odds, 1 / cost, roll.stake, roll.cover)
    if offer.kind == "deposit_bonus" and offer.times and offer.match:
        # Everything scales with the deposit, so work out R1 and deposit as much as fits.
        bonus = offer.match
        roll = maths.rollover(1 + bonus, offer.times * (bonus + (1 if offer.rolls_deposit else 0)), odds, cost)
        deposit = min(cash / (1 + roll.cash_needed), offer.amount / bonus)
        return Step(offer, (roll.value - 1) * deposit, (1 + roll.cash_needed) * deposit, odds, 1 / cost,
                    roll.stake * deposit, roll.cover * deposit, deposit)
    return None


def best(offer: Offer, cash: float, margin: float = MARGIN) -> Step | None:
    """The odds that keep the most, among those this much cash can fully cover."""
    steps = [s for odds in ODDS if odds >= max(offer.min_odds, 1.01) - 1e-9
             and (s := _at(offer, round(odds, 2), cash, margin)) and s.cash_needed <= cash + 1e-9 and s.keep > 0.5]
    return max(steps, key=lambda s: s.keep, default=None)


def build(bankroll: float, listed: list[Offer], margin: float = MARGIN,
          done: set[str] = frozenset()) -> tuple[list[Step], list[Offer]]:
    """Order the offers. Next is always the one that loses least by being done with today's
    money, so stretched offers wait. Returns the steps, and offers that never became possible."""
    left = [o for o in listed if not o.skip and o.id not in done]
    steps: list[Step] = []
    while left:
        ready = []
        for offer in left:
            now = best(offer, bankroll, margin)
            if now:
                full = best(offer, AMPLE, margin)
                ready.append((bool(offer.check), -now.keep / full.keep, -now.keep, offer.id, now))
        if not ready:
            break
        step = min(ready, key=lambda r: r[:4])[4]
        bankroll += step.keep
        steps.append(Step(**{**step.__dict__, "bankroll": bankroll}))
        left.remove(step.offer)
    return steps, left
