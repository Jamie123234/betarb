"""Look up how a bet actually ended, from the site it was placed on.

A leg's ref is "venue:market:side". `outcome(ref)` returns:
  a number from 0 to 1   what each $1 of payout is worth (1 won, 0 lost, 0.5 a 50-50 split)
  REFUND                 the bet was cancelled and the stake comes back
  None                   not finished yet, or the site could not be read
"""
from __future__ import annotations

import json

from . import config
from .http import HttpError, request_json
from .venues import sxbet

REFUND = "refund"


def _polymarket(market_id: str, side: str):
    market = request_json(f"https://gamma-api.polymarket.com/markets/{market_id}")
    if not isinstance(market, dict) or not market.get("closed"):
        return None
    if market.get("umaResolutionStatus") in ("proposed", "disputed", "challenged"):
        return None
    prices = market.get("outcomePrices")
    prices = json.loads(prices) if isinstance(prices, str) else prices
    try:
        value = float(prices[int(side)])
    except (TypeError, ValueError, IndexError):
        return None
    # A closed market still trading near a price has not been decided yet.
    return value if min(abs(value - x) for x in (0.0, 0.5, 1.0)) < 0.01 else None


def _kalshi(ticker: str, side: str):
    data = request_json(f"https://api.elections.kalshi.com/trade-api/v2/markets/{ticker}")
    market = (data or {}).get("market") if isinstance(data, dict) else None
    if not market or market.get("status") not in ("finalized", "settled"):
        return None
    try:
        value = float(market.get("settlement_value_dollars"))
    except (TypeError, ValueError):
        return None
    return value if side == "yes" else 1.0 - value


def _smarkets(market_id: str, contract_id: str):
    data = request_json(f"https://api.smarkets.com/v3/markets/{market_id}/contracts/")
    for contract in (data or {}).get("contracts", []) if isinstance(data, dict) else []:
        if str(contract.get("id")) != contract_id:
            continue
        state = contract.get("state_or_outcome")
        return {"winner": 1.0, "loser": 0.0, "voided": REFUND}.get(state)
    return None


def _sxbet(market_hash: str, side: str):
    found = sxbet.result(market_hash, config.SX_API_KEY)
    if found is None:
        return None
    if found["outcome"] == 0:
        return REFUND
    return 1.0 if str(found["outcome"]) == side else 0.0


LOOKUP = {"polymarket": _polymarket, "kalshi": _kalshi, "smarkets": _smarkets, "sxbet": _sxbet}


def outcome(ref: str):
    venue, _, rest = ref.partition(":")
    market, _, side = rest.rpartition(":")
    lookup = LOOKUP.get(venue)
    if lookup is None or not market:
        return None
    try:
        return lookup(market, side)
    except HttpError:
        return None
