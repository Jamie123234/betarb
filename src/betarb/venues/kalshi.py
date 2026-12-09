"""Kalshi: public market-data API. Each match is an event with one yes/no market per team."""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import fees
from ..http import request_json
from ..models import Level, Listing

VENUE = "kalshi"
API = "https://api.elections.kalshi.com/trade-api/v2"
EASTERN = ZoneInfo("America/New_York")
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_TICKER_TIME = re.compile(r"-(\d{2})([A-Z]{3})(\d{2})(\d{4})?")


def start_from_ticker(event_ticker: str) -> datetime | None:
    """KXCS2GAME-26DEC081400TDMALKAA -> 8 Dec 2026 14:00 US Eastern.
    Tickers with a date only (KXNBAGAME-26DEC10CHIORL) are taken as 19:00 US Eastern."""
    found = _TICKER_TIME.search(event_ticker)
    if not found or found.group(2) not in MONTHS:
        return None
    year, month, day, hhmm = found.groups()
    hhmm = hhmm or "1900"
    try:
        return datetime(2000 + int(year), MONTHS[month], int(day),
                        int(hhmm[:2]), int(hhmm[2:]), tzinfo=EASTERN)
    except ValueError:
        return None


def _num(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _level(price: float | None, size: float | None, multiplier: float, ref: str = "") -> Level | None:
    if price is None or size is None or not fees.valid_price(price) or size <= 0:
        return None
    return Level(fees.kalshi_cost(price, multiplier), size, VENUE, price, ref)


def _buy_levels(own: dict, other: dict, multiplier: float) -> list[Level]:
    """Two ways to back a team: buy YES on its market, or buy NO on the opponent's market."""
    yes = _level(_num(own.get("yes_ask_dollars")), _num(own.get("yes_ask_size_fp")), multiplier,
                 f"{VENUE}:{own.get('ticker')}:yes")
    no = _level(_num(other.get("no_ask_dollars")), _num(other.get("yes_bid_size_fp")), multiplier,
                f"{VENUE}:{other.get('ticker')}:no")
    return sorted([lv for lv in (yes, no) if lv], key=lambda lv: lv.cost)


def parse_event(event: dict, sport: str, multiplier: float) -> Listing | None:
    markets = [m for m in event.get("markets") or [] if m.get("status") == "active"]
    if len(markets) != 2 or not event.get("mutually_exclusive", True):
        return None
    first, second = markets
    team_a, team_b = first.get("yes_sub_title"), second.get("yes_sub_title")
    if not team_a or not team_b:
        return None
    ticker = str(event.get("event_ticker") or "")
    return Listing(
        venue=VENUE, sport=sport, event_id=ticker, title=str(event.get("title") or ""),
        start=start_from_ticker(ticker), team_a=str(team_a), team_b=str(team_b),
        asks_a=_buy_levels(first, second, multiplier),
        asks_b=_buy_levels(second, first, multiplier),
        url=f"https://kalshi.com/markets/{str(event.get('series_ticker') or '').lower()}",
        extra={"ticker_a": first.get("ticker"), "ticker_b": second.get("ticker"),
               "multiplier": multiplier},
    )


def fee_multiplier(series: str) -> float:
    data = request_json(f"{API}/series/{series}")
    info = data.get("series", {}) if isinstance(data, dict) else {}
    return float(info.get("fee_multiplier") or 1.0)


def fetch_listings(sport: str, series: str, multiplier: float = 1.0) -> list[Listing]:
    listings: list[Listing] = []
    cursor = ""
    while True:
        params = {"series_ticker": series, "status": "open",
                  "with_nested_markets": "true", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = request_json(f"{API}/events", params=params)
        if not isinstance(data, dict):
            break
        for event in data.get("events") or []:
            listing = parse_event(event, sport, multiplier)
            if listing:
                listings.append(listing)
        cursor = data.get("cursor") or ""
        if not cursor or not data.get("events"):
            break
    return listings


def levels_from_books(own_book: dict, other_book: dict, multiplier: float,
                      own_ticker: str = "", other_ticker: str = "") -> list[Level]:
    """Kalshi books hold bids only. A NO bid at p on a team's market is a YES offer at 1 - p;
    a YES bid at p on the opponent's market is a NO offer there at 1 - p."""
    levels = []
    for price, size in own_book.get("no_dollars") or []:
        level = _level(1.0 - float(price), float(size), multiplier, f"{VENUE}:{own_ticker}:yes")
        if level:
            levels.append(level)
    for price, size in other_book.get("yes_dollars") or []:
        level = _level(1.0 - float(price), float(size), multiplier, f"{VENUE}:{other_ticker}:no")
        if level:
            levels.append(level)
    return sorted(levels, key=lambda lv: lv.cost)


def load_depth(listing: Listing) -> None:
    books = []
    for ticker in (listing.extra["ticker_a"], listing.extra["ticker_b"]):
        data = request_json(f"{API}/markets/{ticker}/orderbook")
        books.append((data.get("orderbook_fp") or {}) if isinstance(data, dict) else {})
    multiplier = listing.extra["multiplier"]
    first_book, second_book = books
    first, second = listing.extra["ticker_a"], listing.extra["ticker_b"]
    listing.set_venue_levels(levels_from_books(first_book, second_book, multiplier, first, second),
                             levels_from_books(second_book, first_book, multiplier, second, first))
