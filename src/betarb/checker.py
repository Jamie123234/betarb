"""Odds checker: you saw a price at a South African bookmaker; is it a sure profit?

Give the team you'd back, the bookmaker's decimal odds and the stake (or free-bet value).
It finds that match on the exchanges, prices covering the other team, and returns the result
you'd lock in whoever wins, after fees and currency conversion. A positive result on a cash bet
is a guaranteed profit (an arbitrage).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from . import config
from .bonus import maths
from .bonus.hedges import fill_cost, usd_zar
from .http import HttpError
from .names import canonical_team, similarity
from .paper import CONVERT_COST, FOREIGN_SITES, POLYMARKET_MIN_SHARES
from .venues import polymarket, smarkets, sxbet

MIN_NAME_MATCH = 0.75


@dataclass
class Cover:
    site: str
    match: str
    sport: str
    start: str | None
    back_team: str
    cover_team: str
    cover_price: float  # the exchange's price for the other team, before fees
    cover_rand: float  # rand to put on the other team
    cover_payout: float  # rand it pays if that team wins
    result: float  # rand you end up with whoever wins (negative = a cost)
    enough_depth: bool
    below_minimum: bool  # under the site's smallest order
    url: str


def _listings(sports: list[str], errors: list[str]) -> list:
    out = []
    fx_gbp = smarkets.gbp_usd()
    for sport in sports:
        cfg = config.SPORTS[sport]
        for label, call in (
                ("polymarket", lambda: polymarket.fetch_listings(sport, cfg["polymarket_tag"])
                 if cfg.get("polymarket_tag") else []),
                ("smarkets", lambda: smarkets.fetch_listings(sport, cfg["smarkets_type"], fx_gbp)
                 if cfg.get("smarkets_type") else [])):
            try:
                out += call()
            except HttpError as exc:
                errors.append(f"{label}/{sport}: {exc}")
    if config.SX_API_KEY:
        try:
            out += sxbet.fetch_listings(sports, config.SX_API_KEY)
        except HttpError as exc:
            errors.append(f"sxbet: {exc}")
    return out


def check(team: str, odds: float, amount: float, kind: str = "cash",
          sports: list[str] | None = None, fx: float | None = None,
          against: str = "") -> tuple[list[Cover], list[str]]:
    """kind: cash (a normal bet), free_snr (free bet, stake not returned), free_sr (stake returned)."""
    if odds <= 1.0 or amount <= 0:
        raise ValueError("odds must be above 1.0 and the amount above 0")
    fx = fx or usd_zar()
    errors: list[str] = []
    found = []
    for lst in _listings(sports or list(config.SPORTS), errors):
        lst.team_a = canonical_team(lst.sport, lst.team_a)
        lst.team_b = canonical_team(lst.sport, lst.team_b)
        wanted = canonical_team(lst.sport, team)
        score_a, score_b = similarity(wanted, lst.team_a), similarity(wanted, lst.team_b)
        if max(score_a, score_b) < MIN_NAME_MATCH:
            continue
        if against:
            other = lst.team_b if score_a >= score_b else lst.team_a
            if similarity(canonical_team(lst.sport, against), other) < MIN_NAME_MATCH:
                continue
        found.append((lst, score_a >= score_b))
    poly = [lst for lst, _ in found if lst.venue == polymarket.VENUE]
    if poly:
        try:
            polymarket.load_depth(poly)
        except HttpError as exc:
            errors.append(f"polymarket/books: {exc}")
    covers = []
    for lst, team_is_a in found:
        if lst.venue == sxbet.VENUE:
            try:
                sxbet.load_depth(lst, config.SX_API_KEY)
            except HttpError as exc:
                errors.append(f"sxbet/book: {exc}")
        levels = lst.asks_b if team_is_a else lst.asks_a
        if not levels:
            continue
        convert = 1 / (1 - CONVERT_COST) if lst.venue in FOREIGN_SITES else 1.0
        best = min(lv.cost for lv in levels)
        # Size the cover at the top price, then re-price it for the depth it needs.
        plan = _plan(kind, amount, odds, best * convert)
        cost = fill_cost(levels, plan.hedge_units / fx)
        enough = cost is not None
        if enough:
            plan = _plan(kind, amount, odds, cost * convert)
        minimum = lst.venue == polymarket.VENUE and plan.hedge_units / fx < POLYMARKET_MIN_SHARES
        covers.append(Cover(
            site=lst.venue, match=f"{lst.team_a} vs {lst.team_b}", sport=lst.sport,
            start=lst.start.isoformat(timespec="minutes") if lst.start else None,
            back_team=lst.team_a if team_is_a else lst.team_b,
            cover_team=lst.team_b if team_is_a else lst.team_a,
            cover_price=min(lv.price for lv in levels), cover_rand=round(plan.hedge_outlay, 2),
            cover_payout=round(plan.hedge_units, 2), result=round(plan.result, 2),
            enough_depth=enough, below_minimum=minimum, url=lst.url))
    covers.sort(key=lambda c: -c.result)
    return covers, errors


def _plan(kind: str, amount: float, odds: float, hedge_cost: float) -> maths.Plan:
    if kind == "cash":
        return maths.qualifying(amount, odds, hedge_cost)
    return maths.free_bet(amount, odds, hedge_cost, stake_returned=(kind == "free_sr"))


def as_dicts(covers: list[Cover]) -> list[dict]:
    return [asdict(c) for c in covers]
