"""Soccer: three yes/no questions per match (home win, draw, away win) on Polymarket and SX Bet.

Each question is matched across sites and priced like any two-sided market: "yes" on one site
plus "no" on another pays out exactly once whatever happens. A matched question becomes an
ordinary MatchedEvent, so re-checking, the delayed second read, practice bets and result
lookups all work unchanged.
"""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from .http import request_json
from .matching import MatchedEvent
from .models import Listing
from .names import ROSTER_MARKERS
from .venues import polymarket, sxbet

SPORT = "soccer"
POLYMARKET_TAG = 100350
SX_SPORT_ID = 5
SX_WINNER_TYPE = 1  # SX lists each outcome of a 1X2 match as its own yes/no market
MAX_START_GAP_HOURS = 3.0
NAME_RATIO = 0.85

# Words clubs add or drop ("Galatasaray SK", "Galatasaray"); never enough to match on their own.
FILLER = {"fc", "cf", "sc", "ac", "afc", "sk", "fk", "cd", "ud", "sv", "if", "bk", "kv", "rc", "rcd",
          "ssc", "us", "as", "ss", "club", "de", "the", "1", "calcio", "football", "futbol", "cp", "sd"}
GENERIC = {"united", "city", "real", "sporting", "athletic", "atletico", "inter", "dynamo", "dinamo",
           "olympique", "racing", "union", "deportivo", "town", "county", "rovers", "wanderers"}


def _tokens(name: str) -> list[str]:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", " ", text).split()
    return [w for w in words if w not in FILLER] or words


def club_score(left: str, right: str) -> float:
    """1.0 for the same words; 0.9 when one name is the other plus extra words; else spelling."""
    a, b = _tokens(left), _tokens(right)
    if not a or not b or (set(a) & ROSTER_MARKERS) != (set(b) & ROSTER_MARKERS):
        return 0.0
    if set(a) == set(b):
        return 1.0
    small, big = (set(a), set(b)) if len(set(a)) <= len(set(b)) else (set(b), set(a))
    if small <= big and any(len(w) >= 4 and w not in GENERIC for w in small):
        return 0.9
    return SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()


def same_club(left: str, right: str) -> bool:
    return club_score(left, right) >= NAME_RATIO


@dataclass
class Match:
    venue: str
    home: str
    away: str
    start: datetime | None
    questions: dict[str, Listing] = field(default_factory=dict)  # home | draw | away -> yes/no listing


def _which(label: str, home: str, away: str) -> str | None:
    """Which outcome a question is about. A derby like PSG v Paris FC must not be confused,
    so the label has to fit one team clearly better than the other."""
    if label.lower().startswith(("draw", "tie")):
        return "draw"
    to_home, to_away = club_score(label, home), club_score(label, away)
    best = max(to_home, to_away)
    if best < NAME_RATIO or abs(to_home - to_away) < 0.05:
        return None
    return "home" if to_home > to_away else "away"


LIST_REFRESH_SECONDS = 600  # match lists change slowly; prices are re-read on every check
_cache: dict[str, tuple[float, object]] = {}


def _cached(name: str, load):
    now = time.monotonic()
    hit = _cache.get(name)
    if hit is None or now - hit[0] > LIST_REFRESH_SECONDS:
        _cache[name] = (now, load())
    return _cache[name][1]


def _polymarket_events(days: float) -> list[dict]:
    """Main match events (not the side markets such as corners) ending within `days`."""
    now = datetime.now(timezone.utc)
    params = {"tag_id": POLYMARKET_TAG, "closed": "false", "limit": 100,
              "end_date_min": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
              "end_date_max": (now + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")}
    events, cursor = [], None
    for _ in range(100):
        page = request_json(f"{polymarket.GAMMA}/events/keyset",
                            params={**params, **({"after_cursor": cursor} if cursor else {})})
        batch = (page or {}).get("events") or [] if isinstance(page, dict) else []
        events += [e for e in batch if " vs" in str(e.get("title")) and " - " not in str(e.get("title"))]
        cursor = page.get("next_cursor") if isinstance(page, dict) else None
        if not cursor or not batch:
            break
    return events


def polymarket_matches(days: float = 7.0) -> list[Match]:
    """Every soccer match on Polymarket ending within `days`, across all its leagues."""
    found: list[Match] = []
    for event in _cached("polymarket", lambda: _polymarket_events(days)):
        teams = re.split(r"\s+vs\.?\s+", str(event.get("title") or ""))
        if len(teams) != 2:
            continue
        match = None
        for market in event.get("markets") or []:
            listing = polymarket.parse_market({**market, "events": [event]}, SPORT)
            if listing is None:
                continue
            if match is None:
                match = Match(polymarket.VENUE, teams[0].strip(), teams[1].strip(), listing.start)
            which = _which(str(market.get("groupItemTitle") or ""), match.home, match.away)
            if which:
                match.questions[which] = listing
        if match and match.questions:
            found.append(match)
    return found


def sxbet_matches(key: str) -> list[Match]:
    if not key:
        return []
    markets = [m for m in _cached("sxbet", lambda: sxbet._active_markets({SX_SPORT_ID}, str(SX_WINNER_TYPE)))
               if m.get("status") == "ACTIVE"]
    odds = sxbet.best_odds([m["marketHash"] for m in markets], key)
    found: dict[str, Match] = {}
    for market in markets:
        mhash = market["marketHash"]
        start = market.get("gameTime")
        match = found.setdefault(str(market.get("sportXeventId")), Match(
            sxbet.VENUE, str(market.get("teamOneName") or ""), str(market.get("teamTwoName") or ""),
            datetime.fromtimestamp(int(start), tz=timezone.utc) if start else None))
        which = _which(str(market.get("outcomeOneName") or ""), match.home, match.away)
        if not which:
            continue
        row = odds.get(mhash) or {}
        yes = sxbet._level(row.get("outcomeOne"), f"{sxbet.VENUE}:{mhash}:1")
        no = sxbet._level(row.get("outcomeTwo"), f"{sxbet.VENUE}:{mhash}:2")
        match.questions[which] = Listing(
            venue=sxbet.VENUE, sport=SPORT, event_id=mhash, title="", start=match.start,
            team_a="Yes", team_b="No", asks_a=[yes] if yes else [], asks_b=[no] if no else [],
            url=f"https://sx.bet/{market.get('sportXeventId', '')}", extra={"market_hash": mhash})
    return list(found.values())


def _gap_hours(a: Match, b: Match) -> float:
    if a.start is None or b.start is None:
        return 0.0
    return abs((a.start - b.start).total_seconds()) / 3600.0


def match_up(groups: list[list[Match]]) -> list[MatchedEvent]:
    """Pair each site's matches with the first site's, then one event per shared question."""
    anchors, others = groups[0], [m for group in groups[1:] for m in group]
    events = []
    for anchor in anchors:
        partners = [anchor]
        for other in others:
            if other.venue in {p.venue for p in partners} or _gap_hours(anchor, other) > MAX_START_GAP_HOURS:
                continue
            straight = min(club_score(anchor.home, other.home), club_score(anchor.away, other.away))
            crossed = min(club_score(anchor.home, other.away), club_score(anchor.away, other.home))
            if straight >= NAME_RATIO and straight > crossed:
                partners.append(other)
        if len(partners) < 2:
            continue
        for which in ("home", "draw", "away"):
            listings = [p.questions[which] for p in partners if which in p.questions]
            if len(listings) < 2:
                continue
            label = {"home": f"{anchor.home} to win", "draw": "Draw",
                     "away": f"{anchor.away} to win"}[which]
            for listing in listings:  # the same wording everywhere, so the event key is stable
                listing.team_a = f"{label} ({anchor.home} v {anchor.away})"
                listing.team_b = f"Not: {label.lower()}"
            events.append(MatchedEvent(SPORT, listings))
    return events


