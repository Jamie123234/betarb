"""Team-name comparison across venues.

A wrong match creates a phantom arbitrage, so this errs towards rejecting:
"B8" and "B8 Academy" are different teams and must not match.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

# Words that venues add or drop freely.
FILLER = {"esports", "esport", "gaming", "team", "club", "gg", "cs"}
# Words that mark a different roster of the same organisation.
ROSTER_MARKERS = {"academy", "fe", "female", "women", "junior", "juniors", "jr", "youth",
                  "prodigy", "rising", "bee", "ii", "2", "b", "pl", "na", "eu"}


def tokens(name: str) -> list[str]:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    kept = [w for w in words if w not in FILLER]
    return kept or words


def normalise(name: str) -> str:
    return " ".join(tokens(name))


def similarity(left: str, right: str) -> float:
    a, b = tokens(left), tokens(right)
    if not a or not b:
        return 0.0
    if (set(a) & ROSTER_MARKERS) != (set(b) & ROSTER_MARKERS):
        return 0.0
    if a == b or set(a) == set(b):
        return 1.0
    return SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()


# Sites name North American teams differently ("Magic", "Orlando", "Orlando Magic").
# Each team maps to one canonical nickname. Cities shared by two teams in a league are left out.
_TEAMS = {
    "nba": """Atlanta Hawks|Boston Celtics|Brooklyn Nets|Charlotte Hornets|Chicago Bulls|Cleveland Cavaliers|
Dallas Mavericks|Denver Nuggets|Detroit Pistons|Golden State Warriors|Houston Rockets|Indiana Pacers|
Los Angeles Clippers:LA Clippers,L.A. Clippers,Los Angeles C|Los Angeles Lakers:LA Lakers,L.A. Lakers,Los Angeles L|Memphis Grizzlies|
Miami Heat|Milwaukee Bucks|Minnesota Timberwolves|New Orleans Pelicans|New York Knicks|
Oklahoma City Thunder|Orlando Magic|Philadelphia 76ers:Sixers|Phoenix Suns|Portland Trail Blazers:Blazers|
Sacramento Kings|San Antonio Spurs|Toronto Raptors|Utah Jazz|Washington Wizards""",
    "nfl": """Arizona Cardinals|Atlanta Falcons|Baltimore Ravens|Buffalo Bills|Carolina Panthers|
Chicago Bears|Cincinnati Bengals|Cleveland Browns|Dallas Cowboys|Denver Broncos|Detroit Lions|
Green Bay Packers|Houston Texans|Indianapolis Colts|Jacksonville Jaguars|Kansas City Chiefs|
Las Vegas Raiders|Los Angeles Chargers:LA Chargers,Los Angeles C|Los Angeles Rams:LA Rams,Los Angeles R|
Miami Dolphins|Minnesota Vikings|New England Patriots|New Orleans Saints|
New York Giants:NY Giants,New York G|New York Jets:NY Jets,New York J|Philadelphia Eagles|
Pittsburgh Steelers|San Francisco 49ers:49ers,Niners|Seattle Seahawks|Tampa Bay Buccaneers:Bucs|
Tennessee Titans|Washington Commanders""",
    "nhl": """Anaheim Ducks|Boston Bruins|Buffalo Sabres|Calgary Flames|Carolina Hurricanes|
Chicago Blackhawks|Colorado Avalanche|Columbus Blue Jackets|Dallas Stars|Detroit Red Wings|
Edmonton Oilers|Florida Panthers|Los Angeles Kings:LA Kings|Minnesota Wild|Montreal Canadiens:Montréal Canadiens|
Nashville Predators|New Jersey Devils|New York Islanders:NY Islanders,New York I|New York Rangers:NY Rangers,New York R|
Ottawa Senators|Philadelphia Flyers|Pittsburgh Penguins|San Jose Sharks|Seattle Kraken|
St. Louis Blues:St Louis Blues|Tampa Bay Lightning|Toronto Maple Leafs|Utah Mammoth:Utah Hockey Club|
Vancouver Canucks|Vegas Golden Knights|Washington Capitals|Winnipeg Jets""",
}
_ALIASES: dict[str, dict[str, str]] = {}
for _sport, _block in _TEAMS.items():
    table: dict[str, str] = {}
    cities: dict[str, list[str]] = {}
    for _entry in _block.replace("\n", "").split("|"):
        full, _, extra = _entry.partition(":")
        words = full.split()
        # Nickname is the last word, or the last two for multi-word ones.
        nick = " ".join(words[-2:]) if words[-1] in ("Blazers", "Jackets", "Wings", "Knights",
                                                     "Leafs", "Wild") and len(words) > 2 else words[-1]
        if full in ("Minnesota Wild", "Utah Jazz", "Miami Heat", "Orlando Magic", "Utah Mammoth"):
            nick = words[-1]
        city = full[: -len(nick)].strip()
        for name in [full, nick, *filter(None, extra.split(","))]:
            table[normalise(name)] = nick
        cities.setdefault(normalise(city), []).append(nick)
    for city, nicks in cities.items():
        if len(nicks) == 1:
            table.setdefault(city, nicks[0])
    _ALIASES[_sport] = table


def canonical_team(sport: str, name: str) -> str:
    """The team's nickname for NBA and NHL names, so every site's naming lines up."""
    table = _ALIASES.get(sport)
    if not table:
        return name
    return table.get(normalise(name), name)
