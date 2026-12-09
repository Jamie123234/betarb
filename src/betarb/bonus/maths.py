"""Locking in bookmaker offers with a hedge on the opposite outcome.

The bookmaker bet is a back bet at decimal odds `odds`. The hedge is anything that pays
1 per unit when that bet loses, bought at an all-in `hedge_cost` per unit of payout:
  - a back bet on the other side at another bookmaker: hedge_cost = 1 / their odds
  - Polymarket, buying the other team: hedge_cost = price + taker fee (see betarb.fees)
Only two-outcome markets are safe here: on a draw both sides of a three-way market lose.

Every plan sizes the hedge so the result is the same whichever side wins.
Amounts are in rand; the hedge `units` are rand of payout.
"""
from __future__ import annotations

from dataclasses import dataclass

KINDS = ("qualifying", "free_bet_snr", "free_bet_sr", "risk_free", "deposit_bonus")


@dataclass(frozen=True)
class Plan:
    kind: str
    back_stake: float  # rand placed at the bookmaker (cash, or free-bet value)
    odds: float
    hedge_units: float  # rand of payout to buy on the other side
    hedge_cost: float  # all-in cost per rand of payout
    result: float  # locked-in result in rand, the same either way

    @property
    def hedge_outlay(self) -> float:
        return self.hedge_units * self.hedge_cost

    @property
    def if_back_wins(self) -> float:
        return self.result

    def describe(self) -> str:
        return (f"back R{self.back_stake:,.2f} at {self.odds:.2f}, hedge R{self.hedge_units:,.2f} payout "
                f"for R{self.hedge_outlay:,.2f} -> R{self.result:+,.2f} either way")


def _check(odds: float, hedge_cost: float) -> None:
    if odds <= 1.0:
        raise ValueError("bookmaker odds must be above 1.0")
    if not 0.0 < hedge_cost < 1.0:
        raise ValueError("hedge cost must be between 0 and 1 per unit of payout")


def qualifying(stake: float, odds: float, hedge_cost: float) -> Plan:
    """Cash bet. Win: stake*(odds-1) - H*c. Lose: H*(1-c) - stake. Equal when H = stake*odds."""
    _check(odds, hedge_cost)
    units = stake * odds
    return Plan("qualifying", stake, odds, units, hedge_cost, stake * (odds * (1 - hedge_cost) - 1))


def free_bet(amount: float, odds: float, hedge_cost: float, stake_returned: bool = False) -> Plan:
    """Free bet: the stake is not yours to lose. Usually the stake is not returned (SNR)."""
    _check(odds, hedge_cost)
    winnings = amount * odds if stake_returned else amount * (odds - 1)
    return Plan("free_bet_sr" if stake_returned else "free_bet_snr", amount, odds, winnings,
                hedge_cost, winnings * (1 - hedge_cost))


def risk_free(stake: float, odds: float, hedge_cost: float, refund: float,
              retention: float = 0.7) -> Plan:
    """Losing bet refunded as a free bet worth `refund`, of which `retention` is expected to be
    kept once that free bet is itself locked in. H = stake*odds - retention*refund."""
    _check(odds, hedge_cost)
    units = max(stake * odds - retention * refund, 0.0)
    result = stake * (odds - 1) - units * hedge_cost
    return Plan("risk_free", stake, odds, units, hedge_cost, result)


def qualifying_loss_rate(odds: float, hedge_cost: float) -> float:
    """Rand lost per rand of turnover when every wager is hedged (negative = a gain)."""
    _check(odds, hedge_cost)
    return 1 - odds * (1 - hedge_cost)


def deposit_bonus_value(bonus: float, wagering: float, odds: float, hedge_cost: float) -> float:
    """Bonus minus the expected cost of the turnover needed to release it."""
    return bonus - wagering * qualifying_loss_rate(odds, hedge_cost)


def min_odds_for_loss(hedge_cost: float, max_loss_rate: float = 0.05) -> float:
    """Lowest bookmaker odds that keep a hedged qualifying bet within `max_loss_rate` of stake."""
    return (1 - max_loss_rate) / (1 - hedge_cost)


def free_bet_retention(odds: float, hedge_cost: float) -> float:
    """Share of a stake-not-returned free bet kept after hedging."""
    return free_bet(1.0, odds, hedge_cost).result
