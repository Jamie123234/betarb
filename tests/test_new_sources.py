import pytest

from betarb import fees, results
from betarb.names import canonical_team
from betarb.venues import sxbet


def test_sxbet_taker_level_and_fee():
    side = {"percentageOdds": str(int(0.16 * 1e20)), "size": "8208160"}  # R8.21 stake at 0.16
    level = sxbet._level(side, "sxbet:h:1")
    assert level.price == pytest.approx(0.16)
    assert level.size == pytest.approx(8.20816 / 0.16)  # $1 payouts on offer
    assert level.cost == pytest.approx(fees.sxbet_cost(0.16)) and level.cost > 0.16


def test_sxbet_leagues_map_to_sports():
    assert sxbet.sport_for(1, "NBA") == "nba"
    assert sxbet.sport_for(1, "WNBA") is None
    assert sxbet.sport_for(1, "NCAA") == "ncaab" and sxbet.sport_for(1, "WNCAA") is None
    assert sxbet.sport_for(9, "Counter-Strike PGL Major") == "cs2"
    assert sxbet.sport_for(6, "Trnava Challenger ATP") == "atp"


def test_team_names_line_up_across_sites():
    for name in ("Orlando", "Magic", "Orlando Magic"):
        assert canonical_team("nba", name) == "Magic"
    assert canonical_team("nba", "Los Angeles L") == canonical_team("nba", "L.A. Lakers") == "Lakers"
    assert canonical_team("nhl", "New York R") == "Rangers"
    assert canonical_team("cs2", "Orlando") == "Orlando"  # only NBA and NHL are mapped


def test_result_lookup_reads_each_site(monkeypatch):
    replies = {
        "https://gamma-api.polymarket.com/markets/7": {"closed": True, "outcomePrices": '["0", "1"]'},
        "https://api.elections.kalshi.com/trade-api/v2/markets/T": {
            "market": {"status": "finalized", "settlement_value_dollars": "1.0000"}},
        "https://api.smarkets.com/v3/markets/5/contracts/": {
            "contracts": [{"id": 9, "state_or_outcome": "voided"}]},
    }
    monkeypatch.setattr(results, "request_json", lambda url, **_: replies[url])
    assert results.outcome("polymarket:7:1") == 1.0 and results.outcome("polymarket:7:0") == 0.0
    assert results.outcome("kalshi:T:yes") == 1.0 and results.outcome("kalshi:T:no") == 0.0
    assert results.outcome("smarkets:5:9") == results.REFUND
    replies["https://gamma-api.polymarket.com/markets/7"] = {"closed": False}
    assert results.outcome("polymarket:7:1") is None


def test_soccer_names_and_derbies():
    from betarb import soccer
    assert soccer.same_club("Galatasaray SK", "Galatasaray")
    assert soccer.same_club("FC Barcelona", "Barcelona")
    assert not soccer.same_club("Manchester United", "Manchester City")
    assert not soccer.same_club("Real Madrid", "Real Sociedad")
    # In a derby, the question "Paris FC to win" belongs to Paris FC, not PSG.
    assert soccer._which("Paris FC", "Paris Saint-Germain FC", "Paris FC") == "away"
    assert soccer._which("FC Zurich", "FC Zurich", "Grasshopper Club Zurich") == "home"
    assert soccer._which("Draw (A vs. B)", "A", "B") == "draw"
