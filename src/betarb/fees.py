"""Turn a quoted price into the all-in cost of a $1 payout on each venue.

Prices are probabilities in (0, 1): what you pay for a contract that returns $1 if it wins.
"""
from __future__ import annotations

from . import config


def polymarket_cost(price: float, rate: float = 0.0, exponent: float = 1.0) -> float:
    """Taker fee per share = rate * (p * (1 - p)) ** exponent, read from the market's fee schedule."""
    return price + rate * (price * (1.0 - price)) ** exponent


def kalshi_cost(price: float, multiplier: float = 1.0) -> float:
    """Quadratic taker fee. Kalshi rounds the order's total fee up to a cent; that rounding is ignored."""
    return price + config.KALSHI_FEE_RATE * multiplier * price * (1.0 - price)


def smarkets_cost(price: float, commission: float = config.SMARKETS_COMMISSION) -> float:
    """Back bet at decimal odds 1/p, with commission taken from net winnings."""
    net_odds = (1.0 / price - 1.0) * (1.0 - commission)
    return 1.0 / (1.0 + net_odds)


def valid_price(price: object) -> bool:
    return isinstance(price, (int, float)) and 0.0 < price < 1.0


def sxbet_cost(price: float, fee: float = 0.01) -> float:
    """SX Bet takes `fee` of the profit on winning taker bets, so each $1 of payout nets less."""
    return price / (1.0 - fee * (1.0 - price))
