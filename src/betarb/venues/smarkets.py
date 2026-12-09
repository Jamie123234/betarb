"""Smarkets: public read API. Prices are in hundredths of a percent, sizes in GBP."""
from __future__ import annotations

from datetime import datetime, timezone

from .. import config, fees
from ..http import HttpError, request_json
from ..models import Level, Listing

VENUE = "smarkets"
API = "https://api.smarkets.com/v3"
BATCH = 40


def gbp_usd() -> float:
    """Daily reference rate from a free public source; falls back to the configured value."""
    try:
        data = request_json("https://api.frankfurter.dev/v1/latest",
                            params={"base": "GBP", "symbols": "USD"}, retries=1)
        return float(data["rates"]["USD"])  # type: ignore[index]
    except (HttpError, KeyError, TypeError, ValueError):
        return config.GBP_USD_FALLBACK


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _chunks(items: list[str]) -> list[list[str]]:
    return [items[i:i + BATCH] for i in range(0, len(items), BATCH)]


def levels_from_offers(offers: list[dict], fx: float, ref: str = "") -> list[Level]:
    """Offers are what a backer can take. quantity / 10000 is the payout in GBP."""
    levels = []
    for offer in offers or []:
        price = float(offer["price"]) / 10000.0
        size = float(offer["quantity"]) / 10000.0 * fx
        if fees.valid_price(price) and size > 0:
            levels.append(Level(fees.smarkets_cost(price), size, VENUE, price, ref))
    return sorted(levels, key=lambda lv: lv.cost)


def fetch_listings(sport: str, event_type: str, fx: float) -> list[Listing]:
    # One page of 200 is more than any esport lists at once.
    data = request_json(f"{API}/events/", params={
        "state": ["upcoming", "live"], "type": event_type,
        "limit": 200, "sort": "start_datetime,id"})
    found = (data.get("events") or []) if isinstance(data, dict) else []
    events = {str(event["id"]): event for event in found if event.get("bettable")}
    if not events:
        return []

    markets: dict[str, str] = {}  # market id -> event id
    for chunk in _chunks(list(events)):
        data = request_json(f"{API}/events/{','.join(chunk)}/markets/")
        for market in (data.get("markets") or []) if isinstance(data, dict) else []:
            kind = (market.get("market_type") or {}).get("name")
            if kind == "WINNER_2_WAY" and market.get("state") in ("open", "live"):
                markets[str(market["id"])] = str(market["event_id"])
    if not markets:
        return []

    contracts: dict[str, list[dict]] = {}
    quotes: dict[str, dict] = {}
    for chunk in _chunks(list(markets)):
        ids = ",".join(chunk)
        data = request_json(f"{API}/markets/{ids}/contracts/")
        for contract in (data.get("contracts") or []) if isinstance(data, dict) else []:
            contracts.setdefault(str(contract["market_id"]), []).append(contract)
        data = request_json(f"{API}/markets/{ids}/quotes/")
        if isinstance(data, dict):
            quotes.update(data)

    listings = []
    for market_id, event_id in markets.items():
        pair = sorted(contracts.get(market_id, []), key=lambda c: c.get("display_order", 0))
        if len(pair) != 2:
            continue
        event = events[event_id]
        first, second = pair
        listings.append(Listing(
            venue=VENUE, sport=sport, event_id=event_id, title=str(event.get("name") or ""),
            start=_parse_time(event.get("start_datetime")),
            team_a=str(first.get("name") or ""), team_b=str(second.get("name") or ""),
            asks_a=levels_from_offers((quotes.get(str(first["id"])) or {}).get("offers"), fx,
                                      f"{VENUE}:{market_id}:{first['id']}"),
            asks_b=levels_from_offers((quotes.get(str(second["id"])) or {}).get("offers"), fx,
                                      f"{VENUE}:{market_id}:{second['id']}"),
            url=f"https://smarkets.com/event/{event_id}{event.get('full_slug', '')}",
            extra={"market_id": market_id, "contract_a": str(first["id"]),
                   "contract_b": str(second["id"]), "fx": fx},
        ))
    return listings


def load_depth(listing: Listing) -> None:
    """Read this market's quotes again."""
    extra = listing.extra
    data = request_json(f"{API}/markets/{extra['market_id']}/quotes/")
    quotes = data if isinstance(data, dict) else {}
    first = levels_from_offers((quotes.get(extra["contract_a"]) or {}).get("offers"), extra["fx"],
                               f"{VENUE}:{extra['market_id']}:{extra['contract_a']}")
    second = levels_from_offers((quotes.get(extra["contract_b"]) or {}).get("offers"), extra["fx"],
                                f"{VENUE}:{extra['market_id']}:{extra['contract_b']}")
    listing.set_venue_levels(first, second)
