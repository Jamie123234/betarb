"""Scanner settings. Everything a run depends on lives here."""
from __future__ import annotations

import os
from pathlib import Path


def _load_env_file() -> None:
    """Read KEY=value lines from .env in the project folder (kept out of git)."""
    path = Path(__file__).resolve().parents[2] / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


_load_env_file()

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "arb.sqlite"

# Per sport: Polymarket tag id, Kalshi series ticker, Smarkets event type.
# None means the venue does not list that sport.
SPORTS: dict[str, dict[str, object]] = {
    "cs2": {"polymarket_tag": 100780, "kalshi_series": "KXCS2GAME", "smarkets_type": "csgo_match"},
    "lol": {"polymarket_tag": 65, "kalshi_series": "KXLOLGAME", "smarkets_type": "league_of_legends_match"},
    "dota2": {"polymarket_tag": 102366, "kalshi_series": "KXDOTA2GAME", "smarkets_type": "dota_2_match"},
    "val": {"polymarket_tag": 101672, "kalshi_series": "KXVALORANTGAME", "smarkets_type": None},
    "cod": {"polymarket_tag": 100230, "kalshi_series": "KXCODGAME", "smarkets_type": "call_of_duty_match"},
    "rl": {"polymarket_tag": 102756, "kalshi_series": "KXRLGAME", "smarkets_type": None},
    "ow": {"polymarket_tag": 102753, "kalshi_series": "KXOWGAME", "smarkets_type": None},
    # Mainstream two-outcome sports. Basketball and ice hockey markets include overtime.
    # UFC is left out: a draw makes both sides lose on some sites and pays half on others.
    "nba": {"polymarket_tag": 745, "kalshi_series": "KXNBAGAME", "smarkets_type": "basketball_match"},
    "euroleague": {"polymarket_tag": 102669, "kalshi_series": "KXEUROLEAGUEGAME", "smarkets_type": None},
    "ncaab": {"polymarket_tag": 100149, "kalshi_series": "KXNCAAMBGAME", "smarkets_type": None},
    "nhl": {"polymarket_tag": 899, "kalshi_series": "KXNHLGAME", "smarkets_type": "ice_hockey_match"},
    "atp": {"polymarket_tag": 101232, "kalshi_series": ["KXATPMATCH", "KXATPCHALLENGERMATCH"],
            "smarkets_type": "tennis_match"},
    "wta": {"polymarket_tag": 102123, "kalshi_series": ["KXWTAMATCH", "KXWTACHALLENGERMATCH"],
            "smarkets_type": "tennis_match"},
    # American football: a tie is rare; each site settles it its own way (the practice account
    # pays whatever each site reports).
    "nfl": {"polymarket_tag": 450, "kalshi_series": "KXNFLGAME", "smarkets_type": "american_football_match"},
    "ncaaf": {"polymarket_tag": 100351, "kalshi_series": "KXNCAAFGAME", "smarkets_type": "american_football_match"},
    # Soccer has a draw, so each match is three yes/no questions; see soccer.py.
    "soccer": {"polymarket_tag": None, "kalshi_series": None, "smarkets_type": None},
}

# Only matches starting inside this window are scanned.
LOOKBACK_HOURS = 12
HORIZON_DAYS = 7

# Fees.
KALSHI_FEE_RATE = 0.07  # taker fee = rate * multiplier * p * (1 - p) per contract
SMARKETS_COMMISSION = 0.02  # charged on net winnings
GBP_USD_FALLBACK = 1.30  # used only if the live rate cannot be fetched

# Matching.
NAME_MATCH_THRESHOLD = 0.88
# The same two teams often meet again a day or two later (NBA and NHL back-to-backs, esports
# brackets). Start times further apart than this are different games, not one gap. Kalshi's
# date-only tickers are read as 19:00 US Eastern, so an afternoon game can be about 9 hours out.
MAX_START_GAP_HOURS = 12
# Tennis players don't meet twice in a few days, and rain moves matches, so allow more. Esports
# teams can meet twice in one day (10:00 and 14:00 in one real case), so allow much less.
START_GAP_HOURS = {"atp": 72, "wta": 72,
                   **dict.fromkeys(("cs2", "lol", "dota2", "val", "cod", "rl", "ow"), 2)}


def max_start_gap(sport: str) -> float:
    return START_GAP_HOURS.get(sport, MAX_START_GAP_HOURS)


# Arb evaluation.
MIN_LEVEL_SIZE = 1.0  # ignore price levels smaller than this many $1 payouts
NEAR_ARB_COST = 1.01  # fetch deeper Kalshi books when the two best legs cost less than this
SUSPECT_ROI = 0.10  # gaps above this are flagged as a likely mismatch or stale quote

# Whether a South African resident can use each site, as far as checked. Shown on the dashboard.
VENUE_ACCESS = {
    "polymarket": ("yes", "Not blocked from your connection (Polymarket's own check, 9 Dec 2026). Paid in USDC."),
    "kalshi": ("unconfirmed", "Not on the restricted lists other sites publish (Dec 2026), but check its member agreement. Needs ID checks."),
    "smarkets": ("no", "Its terms appear to bar South African residents (checked Dec 2026), so no account bets there. Prices are still read for comparison."),
    "sxbet": ("likely", "South Africa is not on its blocked list. Paid in USDC. Prices read with your API key."),
}

# Sites the practice account may bet on. Only sites confirmed usable from South Africa are on
# by default; add more with e.g. BETARB_SITES=polymarket,kalshi once confirmed.
PAPER_SITES = set(filter(None, os.environ.get("BETARB_SITES", "polymarket,sxbet").split(",")))
# A second practice account that may also use sites not yet confirmed for South Africa,
# to show what opening accounts there would add.
WIDER_SITES = set(filter(None, os.environ.get(
    "BETARB_WIDER_SITES", "polymarket,sxbet,kalshi").split(",")))

# What you start with, and what you want to make each week. Used by `betarb grow`.
BANKROLL = float(os.environ.get("BETARB_BANKROLL", "100"))  # rand
WEEKLY_TARGET_USD = 1000.0

# Seconds between confirming a gap and reading prices again for the second bet.
FILL_DELAY_SECONDS = 3.0

# SX Bet needs a free API key for prices: set SX_API_KEY in the environment or .env.
SX_API_KEY = os.environ.get("SX_API_KEY", "")
