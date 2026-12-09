"""Find Polymarket markets that can hedge a bookmaker bet, priced in rand."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ..http import HttpError, request_json
from ..models import Level
from ..venues import polymarket

# Two-outcome sports only: on a draw both sides of a three-way market lose.
# Use the bookmaker's two-way market that includes overtime (basketball, ice hockey).
HEDGE_TAGS = {
    "nba": 745, "euroleague": 102669, "ncaab": 100149, "nhl": 899,
    "atp": 101232, "wta": 102123, "ufc": 279,
    "cs2": 100780, "lol": 65, "dota2": 102366, "val": 101672,
}
ZAR_USD_FALLBACK = 18.0
DEPTH_BAND = 0.03  # depth counts levels costing at most this much more than the best


def usd_zar() -> float:
    try:
        data = request_json("https://api.frankfurter.dev/v1/latest",
                            params={"base": "USD", "symbols": "ZAR"}, retries=1)
        return float(data["rates"]["ZAR"])  # type: ignore[index]
    except (HttpError, KeyError, TypeError, ValueError):
        return ZAR_USD_FALLBACK


@dataclass(frozen=True)
class Hedge:
    sport: str
    title: str
    start: datetime | None
    back_team: str  # the side you back at the bookmaker
    hedge_team: str  # the side bought on Polymarket
    hedge_cost: float  # average all-in cost per unit of payout for the size asked
    best_price: float  # top-of-book Polymarket price for the hedge side
    capacity_zar: float  # rand of payout within DEPTH_BAND of the best hedge cost
    url: str
    hedge_ref: str = ""  # Polymarket market and side of the cover, to look up the result
    back_ref: str = ""  # the same market's other side: wins when the bookmaker bet wins

    @property
    def polymarket_odds(self) -> float:
        """What Polymarket implies for the back team, as decimal odds after fees."""
        return 1.0 / (1.0 - self.hedge_cost)

    def min_odds(self, max_loss_rate: float = 0.05) -> float:
        return (1.0 - max_loss_rate) / (1.0 - self.hedge_cost)


def fill_cost(levels: list[Level], units: float) -> float | None:
    """Average cost of buying `units` of payout, or None if the book is too thin."""
    left, spent = units, 0.0
    for level in sorted(levels, key=lambda lv: lv.cost):
        take = min(left, level.size)
        spent += take * level.cost
        left -= take
        if left <= 1e-9:
            return spent / units
    return None


def find(need_zar: float, fx: float, days: float = 3.0, sports: list[str] | None = None,
         min_lead_minutes: float = 15.0) -> tuple[list[Hedge], list[str]]:
    now = datetime.now(timezone.utc)
    earliest, latest = now + timedelta(minutes=min_lead_minutes), now + timedelta(days=days)
    listings, errors = [], []
    for sport in sports or list(HEDGE_TAGS):
        try:
            found = polymarket.fetch_listings(sport, HEDGE_TAGS[sport])
        except HttpError as exc:
            errors.append(f"{sport}: {exc}")
            continue
        listings += [lst for lst in found if lst.start and earliest <= lst.start <= latest]
    if listings:
        try:
            polymarket.load_depth(listings)
        except HttpError as exc:
            errors.append(f"order books: {exc}")

    need_units = need_zar / fx  # Polymarket pays $1 per share
    hedges = []
    for lst in listings:
        if not lst.has_sizes:
            continue
        mid = lst.extra.get("market_id", "")
        side_a, side_b = ("1", "0") if lst.flipped else ("0", "1")
        ref_a, ref_b = f"polymarket:{mid}:{side_a}", f"polymarket:{mid}:{side_b}"
        for back_team, hedge_team, hedge_levels, back_ref, hedge_ref in (
                (lst.team_a, lst.team_b, lst.asks_b, ref_a, ref_b),
                (lst.team_b, lst.team_a, lst.asks_a, ref_b, ref_a)):
            cost = fill_cost(hedge_levels, need_units)
            if cost is None or not hedge_levels:
                continue
            best = min(lv.cost for lv in hedge_levels)
            capacity = sum(lv.size for lv in hedge_levels if lv.cost <= best + DEPTH_BAND) * fx
            hedges.append(Hedge(lst.sport, lst.title, lst.start, back_team, hedge_team, cost,
                                min(lv.price for lv in hedge_levels), capacity, lst.url,
                                hedge_levels[0].ref or hedge_ref, back_ref))
    hedges.sort(key=lambda h: (h.start, h.title, h.back_team))
    return hedges, errors
