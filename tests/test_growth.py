from datetime import datetime, timedelta, timezone

import pytest

from betarb import config, gaps, growth, store
from betarb.bonus import ladder, maths
from betarb.bonus.offers import Offer, load_offers
from betarb.matching import match_listings
from betarb.models import Listing


def listing(venue, start, sport="nba"):
    return Listing(venue, sport, f"{venue}{start:%d}", "", start, "Bulls", "Heat")


def test_a_rematch_two_days_later_is_a_different_game():
    first = datetime(2026, 12, 22, 0, 30, tzinfo=timezone.utc)
    rematch = first + timedelta(hours=47.5)
    # The first game has ended on Kalshi, so only the rematch is listed there. Pairing the two
    # logged a "$30,000 gap" that would have lost real money.
    events = match_listings([listing("polymarket", first), listing("kalshi", rematch)])
    assert [ev.venues for ev in events] == [["polymarket"], ["kalshi"]]
    # With both games on both sites, each one pairs with its own date.
    both = [listing("polymarket", first), listing("polymarket", first + timedelta(hours=10)),
            listing("kalshi", first + timedelta(hours=9))]
    paired = [ev for ev in match_listings(both) if len(ev.listings) == 2]
    assert len(paired) == 1 and paired[0].start_gap_hours == pytest.approx(1)
    # Tennis is allowed to drift further, because rain moves matches.
    assert config.max_start_gap("atp") > config.max_start_gap("nba")


def test_two_esports_games_on_one_day_are_not_crossed():
    # Spirit Academy v Yellow Submarine, 22 Dec 2026: crossing these made an $800 phantom gap.
    day = datetime(2026, 12, 22, tzinfo=timezone.utc)
    poly_am, poly_pm = day + timedelta(hours=10.25), day + timedelta(hours=13)
    kalshi_am, kalshi_pm = day + timedelta(hours=10), day + timedelta(hours=14)
    make = lambda venue, start: Listing(venue, "dota2", str(start), "", start, "Spirit Academy", "Yellow Submarine")
    every = [make("polymarket", poly_pm), make("polymarket", poly_am),
             make("kalshi", kalshi_am), make("kalshi", kalshi_pm)]
    pairs = {tuple(lst.start for lst in ev.listings) for ev in match_listings(every)}
    assert pairs == {(poly_am, kalshi_am), (poly_pm, kalshi_pm)}
    # Once the morning game has left Kalshi, its Polymarket listing must stay unpaired.
    assert all(len(ev.listings) == 1 for ev in match_listings([make("polymarket", poly_am), make("kalshi", kalshi_pm)]))


def _outcomes(balance, turnover, odds, cost, cash):
    """Play out every possible run of results, following the plan's covers."""
    if balance <= 0.005 or turnover <= 0.005:
        return [balance + cash]
    plan = maths.rollover(balance, turnover, odds, cost)
    units = plan.cover / cost
    left = turnover - plan.stake
    return (_outcomes(balance + plan.stake * (odds - 1), left, odds, cost, cash - plan.cover)
            + _outcomes(balance - plan.stake, left, odds, cost, cash - plan.cover + units))


@pytest.mark.parametrize("times, odds", [(1, 2.0), (3, 3.0), (5, 1.5)])
def test_rollover_ends_the_same_however_the_bets_fall(times, odds):
    cost = 1.06 - 1 / odds
    plan = maths.rollover(50, 50 * times, odds, cost)
    ends = _outcomes(50, 50 * times, odds, cost, 0.0)
    assert ends == pytest.approx([plan.value] * len(ends))
    assert 0 < plan.value < 50


def test_ladder_grows_the_bankroll_and_never_needs_more_than_it_has():
    steps, waiting = ladder.build(100, load_offers())
    bankroll = 100
    for step in steps:
        assert step.cash_needed <= bankroll + 0.01
        assert step.odds >= step.offer.min_odds and not step.offer.skip
        bankroll += step.keep
        assert step.bankroll == pytest.approx(bankroll)
    assert steps and bankroll > 130
    checked = [bool(s.offer.check) for s in steps]
    assert checked == sorted(checked)  # offers with confirmed terms come first
    assert not {s.offer.id for s in steps} & {o.id for o in waiting}


def test_ladder_holds_back_offers_it_cannot_cover():
    big = Offer("big", "Big", "rollover_bonus", 50, min_odds=3.0, times=3)
    steps, waiting = ladder.build(100, [big])
    assert steps == [] and waiting == [big]
    assert ladder.build(400, [big])[0][0].keep > 30


def test_sure_bet_splits_whole_rand_and_admits_when_there_is_none():
    bet = maths.sure_bet([2.60, 3.80, 3.60], 100)
    assert sum(bet.stakes) <= 100 and bet.worst > 0
    assert bet.worst == pytest.approx(min(s * o for s, o in zip(bet.stakes, [2.60, 3.80, 3.60])) - sum(bet.stakes), abs=0.01)
    assert maths.sure_bet([1.90, 1.90], 100).worst < 0
    with pytest.raises(ValueError):
        maths.sure_bet([2.0], 100)


def gap_row(key, edge=0.03, room_units=100.0, **over):
    cost = 1 / (1 + edge)
    row = {"event_key": key, "sport": "nba", "title": key, "start_at": "2026-12-26T10:00+00:00",
           "hours_to_start": 1.0, "usable_arb": 1, "confirmed": 1, "confirm_cost": cost,
           "confirm_profit": room_units * (1 - cost),
           "confirm_venue_a": "polymarket", "confirm_cost_a": cost / 2, "confirm_ref_a": "polymarket:1:0",
           "confirm_venue_b": "sxbet", "confirm_cost_b": cost / 2, "confirm_ref_b": "sxbet:h:1",
           "fill_cost": cost, "fill_venue_a": "polymarket", "fill_cost_a": cost / 2, "fill_ref_a": "polymarket:1:0",
           "fill_venue_b": "sxbet", "fill_cost_b": cost / 2, "fill_ref_b": "sxbet:h:1"}
    row.update(over)
    plan = {k: v for k, v in row.items() if k.startswith(("confirm", "fill", "usable"))}
    return {**row, "plans": {"main": plan}}


def test_gap_log_keeps_one_row_per_match_and_survives_pruning(tmp_path):
    conn = store.connect(tmp_path / "arb.sqlite")
    gaps.log(conn, [gap_row("nba|a|b"), gap_row("nba|c|d", edge=0.001), gap_row("nba|e|f", edge=0.4)])
    gaps.log(conn, [gap_row("nba|a|b")])
    store.prune(conn, 0, 0)
    (row,) = conn.execute("SELECT * FROM gap_log").fetchall()  # too thin and too good are left out
    assert row["sightings"] == 2 and row["edge"] == pytest.approx(0.03)
    assert row["room"] == pytest.approx(100 / 1.03)
    found = gaps.measured(conn, "main")
    assert found.weekly_usd == pytest.approx(100 / 1.03 * 0.03 * 7)


def test_gap_log_records_the_loss_when_the_second_price_moved(tmp_path):
    conn = store.connect(tmp_path / "arb.sqlite")
    gaps.log(conn, [gap_row("nba|a|b", fill_cost_b=0.60)])
    (row,) = conn.execute("SELECT * FROM gap_log").fetchall()
    assert row["edge"] > 0 > row["paid_edge"]


def _found(n, room, edge=0.02):
    return gaps.Measured(7.0, [{"room": room, "edge": edge, "paid_edge": edge, "sites": "kalshi+sxbet"}] * n)


def test_projection_compounds_until_the_gaps_run_out():
    # Plenty of room: growth is exponential and the target is reached.
    big = growth.project(200, _found(20, 1e9), usd_zar=18)
    assert big.weeks and big.after_year > 200 * 1.05 ** 52
    # The same gaps with $10 of room each can never pay more than 20 x $10 x 2% a week.
    small = growth.project(200, _found(20, 10), usd_zar=18)
    assert small.weeks is None
    assert small.best_week == pytest.approx(20 * 10 * 0.02 * 18)
    assert growth.project(200, _found(0, 0), usd_zar=18).after_year == 200
