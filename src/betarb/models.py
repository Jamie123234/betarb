from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime


@dataclass(frozen=True)
class Level:
    """One price level you could buy: `size` units that each pay $1 if the team wins."""

    cost: float  # all-in cost per $1 payout, fees included
    size: float  # number of $1 payouts available, in USD
    venue: str
    price: float  # quoted price before fees
    ref: str = ""  # "venue:market:side", enough to look up the result later


@dataclass
class Listing:
    """One venue's match-winner market for one match."""

    venue: str
    sport: str
    event_id: str
    title: str
    start: datetime | None
    team_a: str
    team_b: str
    asks_a: list[Level] = field(default_factory=list)
    asks_b: list[Level] = field(default_factory=list)
    url: str = ""
    has_sizes: bool = True  # False until real order-book sizes are loaded
    flipped: bool = False  # True when teams are in the opposite order to the venue's own
    extra: dict = field(default_factory=dict)

    def swapped(self) -> "Listing":
        """Same market with the two teams exchanged, to line it up with another venue."""
        return replace(self, team_a=self.team_b, team_b=self.team_a,
                       asks_a=self.asks_b, asks_b=self.asks_a, flipped=not self.flipped)

    def set_venue_levels(self, first: list[Level], second: list[Level]) -> None:
        """Store levels given in the venue's own team order, respecting any flip."""
        if self.flipped:
            self.asks_a, self.asks_b = second, first
        else:
            self.asks_a, self.asks_b = first, second
