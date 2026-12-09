from datetime import datetime, timedelta, timezone

import pytest

from betarb import fees
from betarb.arb import evaluate
from betarb.matching import match_listings
from betarb.models import Level, Listing
from betarb.names import similarity
from betarb.venues import kalshi, polymarket, smarkets


def lv(cost, size, venue="x"):
    return Level(cost, size, venue, cost)


# --- fees ---------------------------------------------------------------

def test_polymarket_fee_follows_schedule():
    assert fees.polymarket_cost(0.5, rate=0.05, exponent=1) == pytest.approx(0.5125)
    assert fees.polymarket_cost(0.5) == 0.5


def test_kalshi_fee_is_quadratic():
    assert fees.kalshi_cost(0.5) == pytest.approx(0.5175)
    assert fees.kalshi_cost(0.9) == pytest.approx(0.9063)


def test_smarkets_commission_comes_out_of_winnings():
    # Evens (2.0) with 2% commission: stake 1 wins 0.98, so $1 back costs 1 / 1.98.
    assert fees.smarkets_cost(0.5) == pytest.approx(1 / 1.98)


# --- arbitrage maths ----------------------------------------------------

def test_no_arb_when_costs_reach_one():
    result = evaluate([lv(0.52, 100)], [lv(0.48, 100)])
    assert not result.is_arb and result.profit == 0


def test_arb_return_and_size():
    result = evaluate([lv(0.476, 200)], [lv(0.488, 50)])
    assert result.is_arb
    assert result.roi == pytest.approx(0.036 / 0.964)
    assert result.units == 50
    assert result.profit == pytest.approx(50 * 0.036)


def test_walk_stops_when_next_level_loses():
    side_a = [lv(0.40, 10), lv(0.45, 10), lv(0.60, 100)]
    side_b = [lv(0.50, 15), lv(0.54, 100)]
    result = evaluate(side_a, side_b)
    # 10 @ 0.40+0.50, 5 @ 0.45+0.50, 5 @ 0.45+0.54, then 0.60+0.54 loses.
    assert result.units == 20
    assert result.profit == pytest.approx(10 * 0.10 + 5 * 0.05 + 5 * 0.01)
    assert result.outlay == pytest.approx(10 * 0.90 + 5 * 0.95 + 5 * 0.99)


def test_dust_levels_are_ignored():
    result = evaluate([lv(0.10, 0.01), lv(0.55, 100)], [lv(0.50, 100)], min_size=1.0)
    assert result.best_a.cost == 0.55 and not result.is_arb


# --- names and matching -------------------------------------------------

def test_names_ignore_filler_but_not_rosters():
    assert similarity("ALKA GAMING", "ALKA") == 1.0
    assert similarity("Team Nemesis", "Nemesis") == 1.0
    assert similarity("QUINTESSÊNCIA", "Quintessencia") == 1.0
    assert similarity("B8", "B8 Academy") == 0.0
    assert similarity("OldBoys", "OLDBOYS PL") == 0.0
    assert similarity("Vitality", "Spirit") < 0.88


def listing(venue, team_a, team_b, start, cost_a, cost_b):
    return Listing(venue, "cs2", f"{venue}-1", "", start, team_a, team_b,
                   [Level(cost_a, 100, venue, cost_a)], [Level(cost_b, 100, venue, cost_b)])


def test_matching_flips_teams_and_keeps_prices_attached():
    start = datetime(2026, 12, 8, 19, tzinfo=timezone.utc)
    events = match_listings([
        listing("polymarket", "TROPA DO MICHA", "ALKA", start, 0.28, 0.74),
        listing("smarkets", "ALKA GAMING", "TROPA DO MICHA", start + timedelta(hours=2), 0.70, 0.31),
    ])
    assert len(events) == 1
    flipped = events[0].listings[1]
    assert flipped.team_a == "TROPA DO MICHA" and flipped.asks_a[0].cost == 0.31 and flipped.flipped


def test_matching_rejects_far_apart_starts_and_other_rosters():
    start = datetime(2026, 12, 8, 19, tzinfo=timezone.utc)
    events = match_listings([
        listing("polymarket", "G2", "NIP", start, 0.5, 0.5),
        listing("smarkets", "G2", "NIP", start + timedelta(days=5), 0.5, 0.5),
        listing("kalshi", "G2 Academy", "NIP", start, 0.5, 0.5),
    ])
    assert len(events) == 3


# --- venue parsing ------------------------------------------------------

def test_kalshi_start_time_from_ticker():
    start = kalshi.start_from_ticker("KXCS2GAME-26DEC081400TDMALKAA")
    assert start.astimezone(timezone.utc) == datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc)
    assert kalshi.start_from_ticker("KXELONMARS-99") is None


def test_kalshi_backs_a_team_through_either_market():
    event = {"event_ticker": "KXCS2GAME-26DEC081400TDMALKAA", "series_ticker": "KXCS2GAME",
             "title": "TDM vs. ALKA", "markets": [
                 {"status": "active", "ticker": "T-TDM", "yes_sub_title": "TDM",
                  "yes_ask_dollars": "0.2800", "yes_ask_size_fp": "50", "yes_bid_dollars": "0.2600",
                  "yes_bid_size_fp": "40", "no_ask_dollars": "0.7400"},
                 {"status": "active", "ticker": "T-ALKA", "yes_sub_title": "ALKA",
                  "yes_ask_dollars": "0.7400", "yes_ask_size_fp": "30", "yes_bid_dollars": "0.7300",
                  "yes_bid_size_fp": "20", "no_ask_dollars": "0.2700"}]}
    parsed = kalshi.parse_event(event, "cs2", 1.0)
    # Cheapest way to back TDM is NO on ALKA at 0.27, sized by ALKA's YES bid.
    assert [(lvl.price, lvl.size) for lvl in parsed.asks_a] == [(0.27, 20.0), (0.28, 50.0)]
    assert parsed.asks_a[0].cost == pytest.approx(0.27 + 0.07 * 0.27 * 0.73)


def test_kalshi_book_bids_become_offers():
    own = {"no_dollars": [["0.6000", "10"], ["0.7000", "5"]], "yes_dollars": [["0.2500", "8"]]}
    other = {"yes_dollars": [["0.7200", "4"]], "no_dollars": []}
    levels = kalshi.levels_from_books(own, other, 1.0)
    assert [(round(lvl.price, 2), lvl.size) for lvl in levels] == [(0.28, 4.0), (0.30, 5.0), (0.40, 10.0)]


def test_polymarket_book_mirrors_bids_into_other_team():
    book = {"asks": [{"price": "0.60", "size": "100"}, {"price": "0.58", "size": "10"}],
            "bids": [{"price": "0.33", "size": "35"}, {"price": "0.55", "size": "20"}]}
    asks_a, asks_b = polymarket.levels_from_book(book, 0.0, 1.0)
    assert [(lvl.price, lvl.size) for lvl in asks_a] == [(0.58, 10.0), (0.60, 100.0)]
    assert [(round(lvl.price, 2), lvl.size) for lvl in asks_b] == [(0.45, 20.0), (0.67, 35.0)]


def test_smarkets_offers_convert_to_usd_payouts():
    levels = smarkets.levels_from_offers([{"price": 5000, "quantity": 200000}], fx=1.25)
    assert levels[0].price == 0.5 and levels[0].size == pytest.approx(25.0)


# --- re-check of a gap --------------------------------------------------

def test_recheck_reports_a_gap_that_closed(monkeypatch):
    from betarb import scanner
    from betarb.matching import MatchedEvent

    start = datetime(2026, 12, 8, 19, tzinfo=timezone.utc)
    poly = listing("polymarket", "A", "B", start, 0.45, 0.70)
    kal = listing("kalshi", "A", "B", start, 0.70, 0.50)
    event = MatchedEvent("cs2", [poly, kal])
    assert scanner._price(event).is_arb  # 0.45 + 0.50

    def closed(listings):
        for lst in listings:
            lst.set_venue_levels([Level(0.52, 100, "polymarket", 0.52)], lst.asks_b)
    monkeypatch.setattr(scanner.polymarket, "load_depth", closed)
    monkeypatch.setattr(scanner.kalshi, "load_depth", lambda lst: None)
    result = scanner._recheck(event, [])
    assert result["confirmed"] == 0 and result["confirm_cost"] == pytest.approx(1.02)
