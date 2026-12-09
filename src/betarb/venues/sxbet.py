"""SX Bet: a crypto betting exchange (USDC). Market lists are public; prices need a free API key.

Prices are read in the taker view (showTakerPerspective=true): for each outcome, percentageOdds
is the chance implied by the price you'd pay to back it, and size is the most you could stake
(USDC, 6 decimals). A $1 payout costs `price`, so size / price payouts are on offer.
SX Bet takes 1% of the profit on winning taker bets.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .. import fees
from ..http import HttpError, request_json
from ..models import Level, Listing

VENUE = "sxbet"
API = "https://api.sx.bet"
TWO_WAY_TYPES = "52,226"  # 52 = winner (no draw), 226 = winner including overtime
BATCH = 100
SCALE_ODDS = 1e20
SCALE_USDC = 1e6

# SX sport id and the league names that belong to each of our sports.
SPORT_MAP: dict[str, tuple[int, tuple[str, ...]]] = {
    "nba": (1, ("NBA",)),
    "euroleague": (1, ("Euroleague",)),
    "ncaab": (1, ("NCAA",)),
    "nhl": (2, ("NHL",)),
    "nfl": (8, ("NFL",)),
    "ncaaf": (8, ("NCAAF",)),
    "atp": (6, ("ATP",)),
    "wta": (6, ("WTA",)),
    "cs2": (9, ("Counter-Strike", "CS2", "CS:GO")),
    "lol": (9, ("League of Legends", "LoL", "LCK", "LPL", "LEC")),
    "dota2": (9, ("Dota",)),
    "val": (9, ("Valorant", "VCT")),
    "cod": (9, ("Call of Duty",)),
}


def sport_for(sport_id: int, league: str) -> str | None:
    for sport, (sid, labels) in SPORT_MAP.items():
        if sid != sport_id:
            continue
        for label in labels:
            # "NCAA" must not swallow "WNCAA"; "NBA" must not swallow "WNBA" or "NBA G League".
            if league == label or league.startswith(label + " ") or (
                    label not in ("NBA", "NCAA") and label in league):
                return sport
    return None


def _headers(key: str) -> dict[str, str]:
    return {"x-sx-api-key": key}


def _level(side: dict | None, ref: str) -> Level | None:
    if not side:
        return None
    price = int(side["percentageOdds"]) / SCALE_ODDS
    stake = int(side["size"]) / SCALE_USDC
    if not fees.valid_price(price) or stake <= 0:
        return None
    return Level(fees.sxbet_cost(price), stake / price, VENUE, price, ref)


def _active_markets(sport_ids: set[int], types: str = TWO_WAY_TYPES) -> list[dict]:
    markets, key = [], None
    for _ in range(30):  # pages of 100; stop on the last page
        params: dict = {"sportIds": ",".join(str(s) for s in sorted(sport_ids)),
                        "type": types, "pageSize": BATCH}
        if key:
            params["paginationKey"] = key
        data = request_json(f"{API}/markets/active", params=params)
        body = (data or {}).get("data") or {}  # type: ignore[union-attr]
        markets += body.get("markets") or []
        key = body.get("nextKey")
        if not key:
            break
    return markets


def best_odds(hashes: list[str], key: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(hashes), BATCH):
        data = request_json(f"{API}/orders-v3/odds/best", headers=_headers(key), params={
            "marketHashes": ",".join(hashes[i:i + BATCH]), "showTakerPerspective": "true"})
        for row in ((data or {}).get("data") or {}).get("bestOdds") or []:  # type: ignore[union-attr]
            out[row["marketHash"]] = row
    return out


def fetch_listings(sports: list[str], key: str) -> list[Listing]:
    wanted = {SPORT_MAP[s][0] for s in sports if s in SPORT_MAP}
    if not wanted or not key:
        return []
    markets = []
    for market in _active_markets(wanted):
        sport = sport_for(int(market.get("sportId") or 0), str(market.get("leagueLabel") or ""))
        if sport in sports and market.get("status") == "ACTIVE":
            markets.append((sport, market))
    odds = best_odds([m["marketHash"] for _, m in markets], key)
    listings = []
    for sport, market in markets:
        mhash = market["marketHash"]
        row = odds.get(mhash) or {}
        first = _level(row.get("outcomeOne"), f"{VENUE}:{mhash}:1")
        second = _level(row.get("outcomeTwo"), f"{VENUE}:{mhash}:2")
        start = market.get("gameTime")
        listings.append(Listing(
            venue=VENUE, sport=sport, event_id=mhash,
            title=f"{market.get('teamOneName')} vs {market.get('teamTwoName')}",
            start=datetime.fromtimestamp(int(start), timezone.utc) if start else None,
            team_a=str(market.get("outcomeOneName") or market.get("teamOneName") or ""),
            team_b=str(market.get("outcomeTwoName") or market.get("teamTwoName") or ""),
            asks_a=[first] if first else [], asks_b=[second] if second else [],
            url=f"https://sx.bet/{market.get('sportXeventId', '')}",
            extra={"market_hash": mhash},
        ))
    return listings


def load_depth(listing: Listing, key: str) -> None:
    """Read the full order book for this market."""
    mhash = listing.extra["market_hash"]
    data = request_json(f"{API}/orderbook-v3/snapshot/market", headers=_headers(key),
                        params={"marketHash": mhash, "showTakerPerspective": "true"})
    body = ((data or {}).get("data") or {})  # type: ignore[union-attr]
    first = [lv for lv in (_level(s, f"{VENUE}:{mhash}:1") for s in body.get("outcomeOne") or []) if lv]
    second = [lv for lv in (_level(s, f"{VENUE}:{mhash}:2") for s in body.get("outcomeTwo") or []) if lv]
    listing.set_venue_levels(sorted(first, key=lambda lv: lv.cost), sorted(second, key=lambda lv: lv.cost))


def result(market_hash: str, key: str = "") -> dict | None:
    """Settled result: {'outcome': 0 (void) | 1 | 2} or None while the match is open."""
    data = request_json(f"{API}/markets/find", params={"marketHashes": market_hash},
                        headers=_headers(key) if key else None)
    for market in ((data or {}).get("data") or []):  # type: ignore[union-attr]
        if market.get("reportedDate") and market.get("outcome") is not None:
            return {"outcome": int(market["outcome"])}
    return None


__all__ = ["VENUE", "fetch_listings", "load_depth", "result", "best_odds", "sport_for", "HttpError"]
