"""Polymarket: public Gamma API for the market list, public CLOB API for order books."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from .. import fees
from ..http import request_json
from ..models import Level, Listing

VENUE = "polymarket"
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
PAGE = 500
BOOK_BATCH = 50


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace(" ", "T").replace("Z", "+00:00")
    if text.endswith("+00"):
        text += ":00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _fee_terms(market: dict) -> tuple[float, float]:
    schedule = market.get("feeSchedule") or {}
    if not market.get("feesEnabled") or not schedule:
        return 0.0, 1.0
    return float(schedule.get("rate") or 0.0), float(schedule.get("exponent") or 1.0)


def parse_market(market: dict, sport: str) -> Listing | None:
    """Build a listing from one Gamma market. Top-of-book only, sizes unknown until load_depth."""
    if market.get("sportsMarketType") != "moneyline" or market.get("closed"):
        return None
    if not market.get("acceptingOrders") or not market.get("enableOrderBook"):
        return None
    try:
        outcomes = [str(o).strip() for o in json.loads(market["outcomes"])]
        token_ids = [str(t) for t in json.loads(market["clobTokenIds"])]
    except (KeyError, TypeError, ValueError):
        return None
    if len(outcomes) != 2 or len(token_ids) != 2:
        return None

    rate, exponent = _fee_terms(market)
    events = market.get("events") or [{}]
    start = _parse_time(market.get("gameStartTime")) or _parse_time(events[0].get("startTime"))
    listing = Listing(
        venue=VENUE, sport=sport, event_id=str(market.get("id")),
        title=str(market.get("question") or ""), start=start,
        team_a=outcomes[0], team_b=outcomes[1],
        url=f"https://polymarket.com/event/{events[0].get('slug', '')}",
        has_sizes=False,
        extra={"token_a": token_ids[0], "market_id": str(market.get("id")),
               "fee_rate": rate, "fee_exponent": exponent},
    )
    ref_a, ref_b = f"{VENUE}:{market.get('id')}:0", f"{VENUE}:{market.get('id')}:1"
    # The two outcome tokens share one book: buying B at p is the mirror of selling A at 1 - p.
    ask_a, bid_a = market.get("bestAsk"), market.get("bestBid")
    if fees.valid_price(ask_a):
        listing.asks_a = [Level(fees.polymarket_cost(ask_a, rate, exponent), 0.0, VENUE, ask_a, ref_a)]
    if fees.valid_price(bid_a):
        price_b = 1.0 - bid_a
        listing.asks_b = [Level(fees.polymarket_cost(price_b, rate, exponent), 0.0, VENUE, price_b, ref_b)]
    return listing


def fetch_listings(sport: str, tag_id: int) -> list[Listing]:
    listings: list[Listing] = []
    offset = 0
    while True:
        page = request_json(f"{GAMMA}/markets", params={
            "tag_id": tag_id, "closed": "false", "active": "true",
            "sports_market_types": "moneyline", "limit": PAGE, "offset": offset,
        })
        if not isinstance(page, list):
            break
        for market in page:
            listing = parse_market(market, sport)
            if listing:
                listings.append(listing)
        if len(page) < PAGE:
            break
        offset += PAGE
    return listings


def levels_from_book(book: dict, rate: float, exponent: float,
                     market_id: str = "") -> tuple[list[Level], list[Level]]:
    """Asks on token A are buys of A; bids on token A are buys of B at the complement price."""
    asks_a, asks_b = [], []
    ref_a, ref_b = f"{VENUE}:{market_id}:0", f"{VENUE}:{market_id}:1"
    for row in book.get("asks") or []:
        price, size = float(row["price"]), float(row["size"])
        if fees.valid_price(price):
            asks_a.append(Level(fees.polymarket_cost(price, rate, exponent), size, VENUE, price, ref_a))
    for row in book.get("bids") or []:
        price, size = 1.0 - float(row["price"]), float(row["size"])
        if fees.valid_price(price):
            asks_b.append(Level(fees.polymarket_cost(price, rate, exponent), size, VENUE, price, ref_b))
    return sorted(asks_a, key=lambda lv: lv.cost), sorted(asks_b, key=lambda lv: lv.cost)


def load_depth(listings: list[Listing]) -> None:
    """Replace top-of-book guesses with the live order book, in batches."""
    by_token = {lst.extra["token_a"]: lst for lst in listings}
    tokens = list(by_token)
    for i in range(0, len(tokens), BOOK_BATCH):
        chunk = tokens[i:i + BOOK_BATCH]
        books = request_json(f"{CLOB}/books", body=[{"token_id": t} for t in chunk])
        for book in books if isinstance(books, list) else []:
            listing = by_token.get(str(book.get("asset_id")))
            if listing is None:
                continue
            listing.set_venue_levels(*levels_from_book(
                book, listing.extra["fee_rate"], listing.extra["fee_exponent"],
                listing.extra.get("market_id", "")))
            listing.has_sizes = True
