import pytest

from betarb.bonus import maths


def both_ways(plan, cash_stake: float, stake_returned: bool = False, refund_value: float = 0.0):
    """Result if the bookmaker bet wins, and if it loses, worked out from first principles."""
    paid_hedge = plan.hedge_units * plan.hedge_cost
    if plan.kind.startswith("free_bet"):
        win = plan.back_stake * (plan.odds if stake_returned else plan.odds - 1) - paid_hedge
    else:
        win = cash_stake * (plan.odds - 1) - paid_hedge
    lose = plan.hedge_units - paid_hedge - cash_stake + refund_value
    return win, lose


def test_qualifying_bet_is_level_and_matches_hand_sum():
    # R100 at 2.10, other side at another bookmaker at 1.95 (cost 1/1.95).
    plan = maths.qualifying(100, 2.10, 1 / 1.95)
    win, lose = both_ways(plan, 100)
    assert win == pytest.approx(lose) == pytest.approx(plan.result)
    assert plan.hedge_units == pytest.approx(210)
    assert plan.result == pytest.approx(100 * (2.10 * (1 - 1 / 1.95) - 1))  # about +7.69


def test_free_bet_snr_keeps_most_at_higher_odds():
    plan = maths.free_bet(100, 4.0, 0.25 + 0.03)  # other side costs 0.28 per rand of payout
    win, lose = both_ways(plan, 0)
    assert win == pytest.approx(lose) == pytest.approx(plan.result)
    assert plan.result == pytest.approx(300 * 0.72)
    assert maths.free_bet_retention(4.0, 0.28) == pytest.approx(2.16)


def test_free_bet_stake_returned():
    plan = maths.free_bet(50, 2.0, 0.5, stake_returned=True)
    win, lose = both_ways(plan, 0, stake_returned=True)
    assert win == pytest.approx(lose) == pytest.approx(50)


def test_risk_free_bet_counts_expected_refund():
    plan = maths.risk_free(200, 3.0, 0.70, refund=200, retention=0.7)
    win, lose = both_ways(plan, 200, refund_value=0.7 * 200)
    assert win == pytest.approx(lose) == pytest.approx(plan.result)


def test_deposit_bonus_and_targets():
    loss = maths.qualifying_loss_rate(2.0, 0.52)
    assert loss == pytest.approx(0.04)
    assert maths.deposit_bonus_value(500, 2500, 2.0, 0.52) == pytest.approx(400)
    assert maths.min_odds_for_loss(0.52, 0.05) == pytest.approx(0.95 / 0.48)


def test_rejects_nonsense():
    with pytest.raises(ValueError):
        maths.qualifying(100, 1.0, 0.5)
    with pytest.raises(ValueError):
        maths.qualifying(100, 2.0, 1.2)


def test_offers_file_parses(tmp_path):
    from betarb.bonus import offers
    path = tmp_path / "offers.toml"
    path.write_text('[[offer]]\nid = "a"\nbookmaker = "X"\nkind = "free_bet_snr"\namount = 100\n'
                    'min_odds = 2.0\nexpires = 2027-01-31\n')
    (offer,) = offers.load_offers(path)
    assert offer.amount == 100 and str(offer.expires) == "2027-01-31"
    path.write_text('[[offer]]\nid = "a"\nbookmaker = "X"\nkind = "free_money"\namount = 1\n')
    with pytest.raises(ValueError):
        offers.load_offers(path)


def test_fill_cost_walks_the_book():
    from betarb.bonus.hedges import fill_cost
    from betarb.models import Level
    levels = [Level(0.50, 10, "polymarket", 0.5), Level(0.60, 100, "polymarket", 0.6)]
    assert fill_cost(levels, 20) == pytest.approx((10 * 0.5 + 10 * 0.6) / 20)
    assert fill_cost(levels, 500) is None
