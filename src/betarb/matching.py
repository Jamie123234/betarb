"""Group listings from different venues that are the same match."""
from __future__ import annotations

from dataclasses import dataclass, field

from . import config
from .models import Listing
from .names import normalise, similarity

# Venues whose start times are most trustworthy come first and anchor each group.
VENUE_ORDER = {"polymarket": 0, "smarkets": 1, "kalshi": 2, "sxbet": 3}


@dataclass
class MatchedEvent:
    sport: str
    listings: list[Listing] = field(default_factory=list)  # all in the first listing's team order
    score: float = 1.0  # weakest name similarity that joined a listing to this group

    @property
    def anchor(self) -> Listing:
        return self.listings[0]

    @property
    def venues(self) -> list[str]:
        return [lst.venue for lst in self.listings]

    @property
    def key(self) -> str:
        teams = sorted([normalise(self.anchor.team_a), normalise(self.anchor.team_b)])
        return f"{self.sport}|{teams[0]}|{teams[1]}"

    @property
    def start_gap_hours(self) -> float:
        starts = [lst.start for lst in self.listings if lst.start]
        if len(starts) < 2:
            return 0.0
        return (max(starts) - min(starts)).total_seconds() / 3600.0


def pair_score(left: Listing, right: Listing) -> tuple[float, bool]:
    """Return (similarity, flipped). Both team names must match, in either order."""
    if left.sport != right.sport:
        return 0.0, False
    if left.start and right.start:
        gap = abs((left.start - right.start).total_seconds()) / 3600.0
        if gap > config.max_start_gap(left.sport):
            return 0.0, False
    straight = min(similarity(left.team_a, right.team_a), similarity(left.team_b, right.team_b))
    crossed = min(similarity(left.team_a, right.team_b), similarity(left.team_b, right.team_a))
    return (crossed, True) if crossed > straight else (straight, False)


def _start_gap(left: Listing, right: Listing) -> float:
    if left.start is None or right.start is None:
        return float("inf")
    return abs((left.start - right.start).total_seconds())


def match_listings(listings: list[Listing]) -> list[MatchedEvent]:
    groups: list[MatchedEvent] = []
    for listing in sorted(listings, key=lambda lst: VENUE_ORDER.get(lst.venue, 99)):
        best: tuple[float, bool, MatchedEvent] | None = None
        best_gap = float("inf")
        for group in groups:
            if group.sport != listing.sport or listing.venue in group.venues:
                continue
            score, flipped = pair_score(group.anchor, listing)
            gap = _start_gap(group.anchor, listing)
            # Equal names (the same teams playing twice): take the game that starts closest.
            if score >= config.NAME_MATCH_THRESHOLD and (
                    best is None or score > best[0] or (score == best[0] and gap < best_gap)):
                best, best_gap = (score, flipped, group), gap
        if best is None:
            groups.append(MatchedEvent(listing.sport, [listing]))
            continue
        score, flipped, group = best
        group.listings.append(listing.swapped() if flipped else listing)
        group.score = min(group.score, score)
    return groups
