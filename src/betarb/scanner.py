"""One scan: fetch every venue, match the events, price them, log the result.

Each matched event is priced twice:
  all sites      research numbers (is_arb, roi, profit ...)
  usable sites   only config.PAPER_SITES; a gap here is re-read straight away (confirm) and
                 again FILL_DELAY_SECONDS later (fill). The fill prices are what the practice
                 account pays, as if the second bet went in after the first.
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import config, http, store
from .arb import ArbResult, evaluate
from .http import HttpError
from .matching import MatchedEvent, match_listings
from .names import canonical_team
from .models import Level, Listing
from . import soccer
from .venues import kalshi, polymarket, smarkets, sxbet


@dataclass
class ScanSummary:
    run_id: int
    seconds: float
    listings: dict[str, int]
    matched: int
    priced: int
    rows: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def arbs(self) -> list[dict]:
        return [row for row in self.rows if row["is_arb"]]


_kalshi_multipliers: dict[str, float] = {}


def _fetch_all(sports: list[str], errors: list[str]) -> list[Listing]:
    listings: list[Listing] = []
    fx = smarkets.gbp_usd()

    def attempt(label: str, call) -> None:
        try:
            listings.extend(call())
        except HttpError as exc:
            errors.append(f"{label}: {exc}")

    for sport in sports:
        cfg = config.SPORTS[sport]
        if cfg.get("polymarket_tag"):
            attempt(f"polymarket/{sport}",
                    lambda: polymarket.fetch_listings(sport, cfg["polymarket_tag"]))
        all_series = cfg.get("kalshi_series") or []
        for series in [all_series] if isinstance(all_series, str) else all_series:
            def kalshi_call(series=series, sport=sport):
                if series not in _kalshi_multipliers:
                    _kalshi_multipliers[series] = kalshi.fee_multiplier(series)
                return kalshi.fetch_listings(sport, series, _kalshi_multipliers[series])
            attempt(f"kalshi/{series}", kalshi_call)
        if cfg.get("smarkets_type"):
            attempt(f"smarkets/{sport}",
                    lambda: smarkets.fetch_listings(sport, cfg["smarkets_type"], fx))
    if config.SX_API_KEY:
        attempt("sxbet", lambda: sxbet.fetch_listings(sports, config.SX_API_KEY))
    for listing in listings:  # line up "Magic", "Orlando" and "Orlando Magic"
        listing.team_a = canonical_team(listing.sport, listing.team_a)
        listing.team_b = canonical_team(listing.sport, listing.team_b)
    return listings


def _in_window(listing: Listing, now: datetime) -> bool:
    if listing.start is None:
        return True
    earliest = now - timedelta(hours=config.LOOKBACK_HOURS)
    latest = now + timedelta(days=config.HORIZON_DAYS)
    return earliest <= listing.start <= latest


def _price(event: MatchedEvent, sites: set[str] | None = None) -> ArbResult:
    usable = [lst for lst in event.listings if lst.has_sizes and (sites is None or lst.venue in sites)]
    asks_a = [lv for lst in usable for lv in lst.asks_a]
    asks_b = [lv for lst in usable for lv in lst.asks_b]
    return evaluate(asks_a, asks_b, config.MIN_LEVEL_SIZE)


def _legs(prefix: str, result: ArbResult) -> dict:
    out = {}
    for side, level in (("a", result.best_a), ("b", result.best_b)):
        out[f"{prefix}venue_{side}"] = level.venue if level else None
        out[f"{prefix}cost_{side}"] = level.cost if level else None
        out[f"{prefix}ref_{side}"] = level.ref if level else None
    return out


def _row(run_id: int, now: datetime, event: MatchedEvent, result: ArbResult) -> dict:
    def leg(level: Level | None) -> tuple:
        return (level.venue, level.price, level.cost) if level else (None, None, None)

    start = event.anchor.start
    venue_a, price_a, cost_a = leg(result.best_a)
    venue_b, price_b, cost_b = leg(result.best_b)
    return {
        "run_id": run_id, "ts": now.isoformat(timespec="seconds"), "event_key": event.key,
        "sport": event.sport, "title": f"{event.anchor.team_a} vs {event.anchor.team_b}",
        "start_at": start.astimezone(timezone.utc).isoformat(timespec="minutes") if start else None,
        "hours_to_start": (start - now).total_seconds() / 3600.0 if start else None,
        "venues": ",".join(event.venues), "match_score": event.score,
        "start_gap_hours": event.start_gap_hours,
        "team_a": event.anchor.team_a, "venue_a": venue_a, "price_a": price_a, "cost_a": cost_a,
        "team_b": event.anchor.team_b, "venue_b": venue_b, "price_b": price_b, "cost_b": cost_b,
        "raw_total": price_a + price_b if result.total_cost is not None else None,
        "total_cost": result.total_cost, "roi": result.roi if result.total_cost else None,
        "units": result.units, "outlay": result.outlay, "profit": result.profit,
        "is_arb": int(result.is_arb),
        "usable_arb": 0,
        "confirmed": None, "confirm_cost": None, "confirm_profit": None, "confirm_seconds": None,
        "fill_cost": None, "fill_profit": None,
        **_legs("confirm_", ArbResult()), **_legs("fill_", ArbResult()),
    }


def _reload(event: MatchedEvent, sites: set[str]) -> None:
    """Read every usable site's prices for this event again."""
    poly = [lst for lst in event.listings if lst.venue == polymarket.VENUE and lst.venue in sites]
    if poly:
        polymarket.load_depth(poly)
    for listing in event.listings:
        if listing.venue not in sites:
            continue
        if listing.venue == kalshi.VENUE:
            kalshi.load_depth(listing)
        elif listing.venue == smarkets.VENUE:
            smarkets.load_depth(listing)
        elif listing.venue == sxbet.VENUE:
            sxbet.load_depth(listing, config.SX_API_KEY)


def _recheck(event: MatchedEvent, errors: list[str], sites: set[str] | None = None,
             fill_delay: float = 0.0) -> dict:
    """Confirm a gap with a fresh read, then read again after `fill_delay` seconds."""
    sites = sites if sites is not None else {lst.venue for lst in event.listings}
    started = time.monotonic()
    try:
        _reload(event, sites)
    except HttpError as exc:
        errors.append(f"recheck {event.key}: {exc}")
        return {"confirmed": None}
    again = _price(event, sites)
    out = {"confirmed": int(again.is_arb), "confirm_cost": again.total_cost,
           "confirm_profit": again.profit, "confirm_seconds": time.monotonic() - started,
           **_legs("confirm_", again)}
    if not again.is_arb or fill_delay <= 0:
        return out
    time.sleep(fill_delay)
    try:
        _reload(event, sites)
    except HttpError as exc:
        errors.append(f"fill {event.key}: {exc}")
        return out
    fill = _price(event, sites)
    out.update({"fill_cost": fill.total_cost, "fill_profit": fill.profit, **_legs("fill_", fill)})
    return out


def run_scan(conn: sqlite3.Connection, sports: list[str], sites: set[str] | None = None,
             extra_sets: dict[str, set[str]] | None = None) -> ScanSummary:
    """`sites` are the main practice account's sites (logged in the row's columns). Each of
    `extra_sets` gets its own confirm-and-fill plan in row["plans"][name] (not logged)."""
    sites = config.PAPER_SITES if sites is None else sites
    now = datetime.now(timezone.utc)
    clock = time.monotonic()
    requests_before = sum(http.request_counts.values())
    run_id = store.start_run(conn, now.isoformat(timespec="seconds"))
    errors: list[str] = []

    listings = [lst for lst in _fetch_all(sports, errors) if _in_window(lst, now)]
    counts = Counter(lst.venue for lst in listings)
    events = [ev for ev in match_listings(listings) if len(ev.listings) >= 2]
    if soccer.SPORT in sports:
        try:
            soccer_events = soccer.match_up([
                [m for m in soccer.polymarket_matches() if m.start is None or _in_window(m, now)],
                soccer.sxbet_matches(config.SX_API_KEY)])
            events += soccer_events
            counts["soccer questions"] = len(soccer_events)
        except HttpError as exc:
            errors.append(f"soccer: {exc}")

    # Polymarket's list carries no sizes, so matched markets get their live order books.
    poly = [lst for ev in events for lst in ev.listings if lst.venue == polymarket.VENUE]
    if poly:
        try:
            polymarket.load_depth(poly)
        except HttpError as exc:
            errors.append(f"polymarket/books: {exc}")

    rows = []
    for event in events:
        result = _price(event)
        # Kalshi's list shows one level per side; near an arbitrage, read the full book.
        if result.total_cost is not None and result.total_cost < config.NEAR_ARB_COST:
            for listing in event.listings:
                if listing.venue == kalshi.VENUE:
                    try:
                        kalshi.load_depth(listing)
                    except HttpError as exc:
                        errors.append(f"kalshi/book {listing.event_id}: {exc}")
            result = _price(event)
        row = _row(run_id, now, event, result)
        row["plans"] = {}
        usable = _price(event, sites)
        if usable.is_arb:
            row["usable_arb"] = 1
            row.update(_recheck(event, errors, sites, config.FILL_DELAY_SECONDS))
            row["plans"]["main"] = {k: row[k] for k in row if k.startswith(("confirm", "fill", "usable"))}
        elif result.is_arb:
            row.update(_recheck(event, errors))  # research only: does the all-sites gap hold?
        for name, other in (extra_sets or {}).items():
            if other == sites:
                if "main" in row["plans"]:
                    row["plans"][name] = row["plans"]["main"]
                continue
            if _price(event, other).is_arb:
                row["plans"][name] = {"usable_arb": 1,
                                      **_recheck(event, errors, other, config.FILL_DELAY_SECONDS)}
        rows.append(row)

    store.add_snapshots(conn, rows)
    summary = ScanSummary(run_id, time.monotonic() - clock, dict(counts), len(events),
                          sum(1 for row in rows if row["total_cost"] is not None), rows, errors)
    store.finish_run(
        conn, run_id, seconds=summary.seconds, listings=json.dumps(summary.listings),
        matched=summary.matched, priced=summary.priced, arbs=len(summary.arbs),
        requests=sum(http.request_counts.values()) - requests_before,
        errors="; ".join(errors) or None)
    return summary
