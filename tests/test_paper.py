from datetime import datetime, timedelta, timezone

import pytest

from betarb import paper
from betarb.bonus.hedges import Hedge
from betarb.bonus.offers import Offer


def gap_row(**over):
    start = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat(timespec="minutes")
    row = {"usable_arb": 1, "is_arb": 1, "confirmed": 1, "confirm_cost": 0.95, "confirm_profit": 2.0,
           "roi": 0.05, "event_key": "cs2|a|b", "start_at": start, "title": "A vs B", "sport": "cs2",
           "team_a": "A", "team_b": "B",
           "confirm_venue_a": "sxbet", "confirm_cost_a": 0.45, "confirm_ref_a": "sxbet:h:1",
           "confirm_venue_b": "smarkets", "confirm_cost_b": 0.50, "confirm_ref_b": "smarkets:7:1",
           "fill_cost": 0.95, "fill_venue_a": "sxbet", "fill_cost_a": 0.45, "fill_ref_a": "sxbet:h:1",
           "fill_venue_b": "smarkets", "fill_cost_b": 0.50, "fill_ref_b": "smarkets:7:1"}
    row.update(over)
    return row


def test_gap_trade_funds_sites_and_pays_on_the_real_result(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    assert paper.take_gaps(conn, [gap_row()], usd_zar=18.0) == 1
    bal = paper.balance(conn)
    units = 100 * paper.MAX_SHARE / (0.95 * 18.0 * 1.02)
    assert bal.on_matches == pytest.approx(units * 0.95 * 18.0, abs=0.01)
    assert bal.costs > 0  # rand was converted to put money on both sites
    # A 5% gap beats 2% in and 2% out: value already counts the guaranteed payout after costs.
    assert bal.value == pytest.approx(bal.bank + units * 18.0 * 0.98, abs=0.01)
    # Kick-off was 4 hours ago, but nothing is paid until the sites report a result.
    assert paper.settle(conn, lookup=lambda ref: None) == 0
    won = {"sxbet:h:1": 0.0, "smarkets:7:1": 1.0}
    assert paper.settle(conn, lookup=won.get) == 1
    bal = paper.balance(conn)
    assert bal.sites["smarkets"] == pytest.approx(units * 18.0, abs=0.01)
    assert bal.value > 100  # the gap's profit is bigger than the conversion costs here


def test_cancelled_match_refunds_stakes(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    paper.take_gaps(conn, [gap_row()], 18.0)
    staked = paper.balance(conn).on_matches
    assert paper.settle(conn, lookup=lambda ref: paper.results.REFUND) == 1
    bal = paper.balance(conn)
    assert sum(bal.sites.values()) == pytest.approx(staked, abs=0.02)
    (trade,) = conn.execute("SELECT outcome FROM trades").fetchall()
    assert "cancelled" in trade["outcome"]


def test_second_bet_pays_the_moved_price(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    # The gap closed between the two bets: the second team now costs 0.58, so it loses.
    paper.take_gaps(conn, [gap_row(fill_cost_b=0.58)], 18.0)
    (trade,) = conn.execute("SELECT stake, payout, detail FROM trades").fetchall()
    assert trade["payout"] < trade["stake"]
    assert paper.json.loads(trade["detail"])["price_moved"] > 0


def test_gap_trade_skips_unusable_unconfirmed_repeats_and_tiny(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    assert paper.take_gaps(conn, [gap_row(usable_arb=0)], 18.0) == 0  # e.g. a Kalshi gap
    assert paper.take_gaps(conn, [gap_row(confirmed=0)], 18.0) == 0
    assert paper.take_gaps(conn, [gap_row(confirm_profit=0.01)], 18.0) == 0  # book too thin
    assert paper.take_gaps(conn, [gap_row(fill_cost_b=None, fill_venue_b=None)], 18.0) == 0
    assert paper.take_gaps(conn, [gap_row()], 18.0) == 1
    assert paper.take_gaps(conn, [gap_row()], 18.0) == 0  # already holding it


def test_offer_plan_needs_a_cover_polymarket_accepts():
    offer = Offer("hb", "Hollywoodbets", "free_bet_snr", 25, min_odds=1.5)
    start = datetime.now(timezone.utc) + timedelta(hours=5)
    found = [
        Hedge("nba", "X vs Y", start, "X", "Y", 0.52, 0.51, 50000, ""),  # X ~49% -> odds ~1.94
        Hedge("nba", "P vs Q", start, "P", "Q", 0.81, 0.80, 50000, ""),  # P ~20% -> odds ~4.75
    ]
    # At ~1.94 the cover is 25 * 0.94 = R23.50 of payout, under 5 shares (R87 at R17.40/$).
    picked = paper.offer_plan(offer, found, cash=100, usd_zar=17.4)
    assert picked["hedge"].back_team == "P"
    plan = picked["plan"]
    assert plan.hedge_units / 17.4 >= paper.POLYMARKET_MIN_SHARES
    assert plan.hedge_outlay <= 100 and plan.result > 15
    assert paper.offer_plan(offer, found, cash=20, usd_zar=17.4) is None  # cannot afford the cover


def test_gap_needs_half_a_percent_after_fees(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    assert paper.take_gaps(conn, [gap_row(confirm_cost=0.997)], 18.0) == 0


def test_several_bets_run_at_once_and_plans_pick_the_account(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    rows = [gap_row(event_key=f"atp|{i}", plans={}) for i in range(3)]
    rows[0]["plans"]["wider"] = {k: v for k, v in gap_row().items() if k.startswith(("confirm", "fill", "usable"))}
    assert paper.take_gaps(conn, rows, 18.0, plan="wider") == 1  # only the row with a plan for it
    assert paper.take_gaps(conn, rows[1:], 18.0) == 2  # a quarter each: three matches at once
    assert paper.balance(conn).on_matches > 50


def test_kalshi_rounding_is_charged(tmp_path, monkeypatch):
    conn = paper.connect(tmp_path / "p.sqlite")
    paper.take_gaps(conn, [gap_row(confirm_venue_a="kalshi")], 18.0)
    (trade,) = conn.execute("SELECT stake FROM trades").fetchall()
    units = 100 * paper.MAX_SHARE / (0.95 * 18.0 * 1.02)
    assert trade["stake"] == pytest.approx(units * 0.95 * 18.0 + 0.01 * 18.0, abs=0.01)


def test_small_account_can_still_place_polymarkets_smallest_order(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    # A quarter of R100 buys under 5 shares. The old rule then never bet on Polymarket at all.
    assert paper.take_gaps(conn, [gap_row(fill_venue_b="polymarket")], usd_zar=17.4) == 1
    (trade,) = conn.execute("SELECT stake, detail FROM trades").fetchall()
    assert paper.json.loads(trade["detail"])["legs"][0]["units"] == paper.POLYMARKET_MIN_SHARES
    assert trade["stake"] <= 100 * paper.MIN_ORDER_SHARE


def test_polymarket_minimum_still_blocks_thin_books_and_tiny_accounts(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    thin = gap_row(fill_venue_b="polymarket", confirm_profit=0.2)  # room for 4 shares
    assert paper.take_gaps(conn, [thin], 17.4) == 0
    conn.execute("UPDATE wallets SET rand = 80")  # 5 shares cost about R84
    assert paper.take_gaps(conn, [gap_row(fill_venue_b="polymarket")], 17.4) == 0


def test_offer_settles_on_the_result(tmp_path, monkeypatch):
    conn = paper.connect(tmp_path / "p.sqlite")
    start = datetime.now(timezone.utc) - timedelta(hours=3)
    hedge = Hedge("nba", "P vs Q", start, "P", "Q", 0.81, 0.80, 50000, "", "polymarket:9:1", "polymarket:9:0")
    offer = Offer("hb", "Hollywoodbets", "free_bet_snr", 25, min_odds=1.5)
    monkeypatch.setattr(paper.offers, "load_offers", lambda: [offer])
    monkeypatch.setattr(paper.hedges, "find", lambda *a, **k: ([hedge], []))
    notes = paper.take_offers(conn, 17.4)
    assert "practised" in notes[0]
    # P won at the bookmaker: the free bet pays R25 x (odds - 1) straight to the bank.
    paper.settle(conn, lookup={"polymarket:9:0": 1.0, "polymarket:9:1": 0.0}.get)
    (trade,) = conn.execute("SELECT paid, outcome FROM trades").fetchall()
    assert trade["paid"] == pytest.approx(25 * (4.75 - 1), abs=0.01) and "P won" in trade["outcome"]


def test_export_writes_page_and_data(tmp_path, monkeypatch):
    from betarb import app, config, store
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "arb.sqlite")
    monkeypatch.setattr(paper, "PAPER_PATH", tmp_path / "paper.sqlite")
    monkeypatch.setattr(paper.connect, "__defaults__", (tmp_path / "paper.sqlite",))
    monkeypatch.setattr(paper, "WIDER_PATH", tmp_path / "paper-wider.sqlite")
    store.connect(config.DB_PATH)
    app.export(tmp_path / "site")
    import json
    state = json.loads((tmp_path / "site" / "state.json").read_text())
    assert state["account"]["value"] == 100.0 and state["scanner"]["state"] == "hosted"
    assert (tmp_path / "site" / "index.html").exists()


def test_prune_drops_old_snapshots(tmp_path):
    from betarb import store
    conn = store.connect(tmp_path / "arb.sqlite")
    run = store.start_run(conn, "2026-01-01T00:00:00+00:00")
    base = {k: None for k in ("title", "start_at", "hours_to_start", "venues", "match_score",
            "start_gap_hours", "team_a", "venue_a", "price_a", "cost_a", "team_b", "venue_b",
            "price_b", "cost_b", "raw_total", "total_cost", "roi", "units", "outlay", "profit")}
    old = {**base, "run_id": run, "ts": "2026-01-01T00:00:00+00:00", "event_key": "k", "sport": "cs2", "is_arb": 0}
    new = {**old, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    store.add_snapshots(conn, [old, new])
    assert store.prune(conn, 7) == 1


def test_bet_size_uses_whole_account_not_just_free_cash(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    paper._fund_and_spend(conn, {"hollywoodbets-cover": 70.0})  # money tied up elsewhere
    conn.execute("INSERT INTO trades (kind, ref, opened_at, title, sport, stake, payout, status, detail) "
                 "VALUES ('offer', 'x', '2026-01-01', 't', 'cs2', 70, 85, 'waiting', '{}')")
    conn.execute("DELETE FROM wallets WHERE site = 'hollywoodbets-cover'")
    assert paper.balance(conn).cash == pytest.approx(30.0)
    assert paper.take_gaps(conn, [gap_row()], 18.0) == 1  # 25% of R115 is R28.75, and R30 is free
    (trade,) = conn.execute("SELECT stake FROM trades WHERE kind = 'gap'").fetchall()
    assert 25 < trade["stake"] < 30


def _set_wallets(conn, **held):
    conn.execute("DELETE FROM wallets")
    conn.executemany("INSERT INTO wallets VALUES (?, ?)", list(held.items()))
    conn.commit()


def test_rebalance_unsticks_an_account_whose_money_is_on_one_site(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    _set_wallets(conn, bank=0.0, polymarket=148.0)
    gap = gap_row(confirm_venue_a="sxbet", fill_venue_b="polymarket")
    assert paper.take_gaps(conn, [gap], 17.4) == 0  # nothing on SX Bet: this is how it got stuck
    assert paper.rebalance(conn, {"polymarket", "sxbet"}) == 1
    held = paper.balance(conn).sites
    assert held["polymarket"] == pytest.approx(74.0)
    assert held["sxbet"] == pytest.approx(74.0 * (1 - paper.USDC_MOVE_COST))
    assert paper.rebalance(conn, {"polymarket", "sxbet"}) == 0  # already even: no more fees
    assert paper.take_gaps(conn, [gap], 17.4) == 1


def test_rebalance_brings_money_home_from_a_dropped_site(tmp_path):
    conn = paper.connect(tmp_path / "p.sqlite")
    _set_wallets(conn, bank=1.0, smarkets=150.0)
    paper.rebalance(conn, {"polymarket", "sxbet"})
    bal = paper.balance(conn)
    assert "smarkets" not in bal.sites and bal.bank == pytest.approx(1 + 150 * 0.98)
    assert bal.value == pytest.approx(1 + 150 * 0.98)


def test_offers_with_unchecked_terms_are_not_practised(tmp_path, monkeypatch):
    conn = paper.connect(tmp_path / "p.sqlite")
    monkeypatch.setattr(paper.offers, "load_offers",
                        lambda: [Offer("x", "X", "free_bet_snr", 25, min_odds=1.5, check="odds?")])
    assert paper.take_offers(conn, 17.4) == []
