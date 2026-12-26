# BetArb

Read-only scanner that logs how often esports match-winner markets on different venues
can be covered on both teams for less than the guaranteed payout. It never places bets
and needs no accounts or API keys.

## Run

```bash
uv run betarb scan -v                         # one scan, list every priced match
uv run betarb watch --interval 120 --minutes 60
uv run betarb report                          # summarise everything logged so far
uv run pytest
```

Results go to `data/arb.sqlite` (`runs` and `snapshots` tables).

## The plan from R100

```bash
uv run betarb grow                            # what to do next with R100, and how far it goes
uv run betarb grow --bankroll 180 --margin 0.08
uv run betarb sure 2.60 3.80 3.60 --total 100 # split R100 over win, draw and win at three bookmakers
```

`grow` first lists the welcome offers in `offers.toml` in the order a small balance can cover them,
each covered at a second South African bookmaker. Offers marked `check` were only seen on comparison
sites: confirm the terms with the bookmaker, correct the entry and delete the `check` line. Record a
finished one with `betarb bonus done` and it drops out of the plan.

It then replays the gaps really logged in the last 28 days, reinvesting everything, and says whether
that ever reaches the weekly target (`WEEKLY_TARGET_USD` in `config.py`). Set your own starting
amount for the dashboard with `BETARB_BANKROLL`. The projection counts 0.5% for moving money between
dollar sites but not the first conversion from rand, so it is slightly generous.

## Dashboard and practice account

```bash
nohup uv run betarb app --port 8780 > data/app.log 2>&1 &   # start, keeps running in the background
open http://localhost:8780
pkill -f "betarb app"                                        # stop
```

The app checks prices every two minutes and runs a practice account that starts with R100 of
pretend money in a "bank" (`data/paper.sqlite`; delete that file to start over).

- It only bets on sites in `BETARB_SITES` (default `polymarket,sxbet`, the ones usable from
  South Africa); gaps involving other sites are logged as research only.
- A gap is re-read before the first bet and again 3 seconds later for the second; the second
  bet pays the later price, so a gap that closes in between loses money, as it would for real.
- Money is held per site. Moving rand onto a dollar or pound site costs 2%, and the account
  value takes off another 2% for bringing it back.
- Every gap pays out on one site only, so before each check money is spread evenly again once a
  site holds under half its share (assumed cost 0.5% between sites that use USDC).
- Bets are paid only when each site reports the real result (`src/betarb/results.py`);
  cancelled matches are refunded and a 50/50 settlement pays half.
- At most a quarter of all money goes on one match. Polymarket's smallest order is 5 shares (about
  R90), so a small account may put up to 90% on one match to reach it.
- A second account may also use Kalshi. Neither uses Smarkets: its terms appear to bar South Africans.
- Welcome offers from `offers.toml` are practised once each, using bookmaker odds estimated
  from Polymarket's price minus a 5% margin, because the bookmakers' own odds need a login.

Auto-start on login (adds a LaunchAgent; remove with `uninstall`):

```bash
sh scripts/autostart.sh install
```

## Odds checker

```bash
uv run betarb --sports nba check Orlando --against Chicago --odds 1.40 --stake 100
uv run betarb check "Team Vitality" --odds 2.6 --stake 25 --kind free_snr
```

Finds the match on Polymarket, SX Bet and Smarkets and says what covering the other team
locks in, after fees and conversion. The dashboard has the same form, plus a calculator for
covering at a second South African bookmaker (all in rand, no minimum order).

## Hosting online

`.github/workflows/scan.yml` runs `betarb tick` every 10 minutes on GitHub, keeps the data on
a `data` branch and publishes the dashboard to GitHub Pages. The free GitHub plan only serves
Pages from a public repository, so the dashboard and code would be visible to anyone with the
link (it holds practice numbers only, nothing personal). GitHub pauses scheduled jobs after 60
days without commits to the repository, and may run them later than scheduled when busy.
For SX Bet prices, add the key as a repository secret named `SX_API_KEY`.

## Sources (all free)

| Venue | What is read | Fee applied |
|---|---|---|
| Polymarket | match-winner markets, live order books | taker fee `rate × p × (1 − p)` per share, rate from each market (0.05 for sports) |
| Kalshi | one yes/no market per team, order books near an arbitrage | taker fee `0.07 × p × (1 − p)` per contract |
| Smarkets | two-way winner market quotes, GBP sizes converted at the daily rate | 2% of net winnings |
| SX Bet | two-way winner markets, best prices and order books (needs a free key in `.env` as `SX_API_KEY`) | 1% of profit on winning bets |

Sports: CS2, League of Legends, Dota 2, Valorant, Call of Duty, Rocket League, Overwatch, NBA,
EuroLeague, US college basketball, NHL, ATP and WTA tennis (edit `src/betarb/config.py`).
NBA and NHL team names are lined up across sites ("Magic", "Orlando", "Orlando Magic").

## How a gap is measured

Each price is turned into the all-in cost of a contract paying $1 if that team wins.
The cheapest contract on each team, from any venue, is added up. Under 1.0000 is an
arbitrage; the scanner then walks both order books to see how much could be bought
before the next pair stops profiting.

Listings are only paired when they start within 12 hours of each other (72 for tennis, 2 for
esports), because the same teams often meet again a day or two later, or twice in one day in esports. Price rows are pruned after a few days, but the
`gap_log` table keeps one row for every match an account could have bet on.

## Bonus planner

Locks in bookmaker offers (free bets, risk-free bets, deposit bonuses) by hedging the other
side, either at a second bookmaker or on Polymarket. Amounts are in rand.

```bash
uv run betarb bonus offers                                  # offers in offers.toml, open or done
uv run betarb bonus hedges --need 500 --days 3              # Polymarket sides deep enough to hedge
uv run betarb bonus plan <offer-id> --odds 4.5 --hedge-odds 1.28    # hedge at another bookmaker
uv run betarb bonus plan <offer-id> --odds 4.5 --hedge-price 0.76   # hedge on Polymarket
uv run betarb bonus done <offer-id> --actual 78.40 --planned 80.81
uv run betarb bonus ledger
```

Add offers to `offers.toml` from each bookmaker's promotion terms. `hedges` lists, for each
team, the lowest bookmaker odds ("min odds") at which a hedged qualifying bet loses under 5%.
Only two-outcome markets are used. At the bookmaker, pick the two-way market that includes
overtime, because a draw makes both sides lose.

Betfair SA (betfairsa.co.za) is a fixed-odds bookmaker licensed by the North West Gambling
Board, not the Betfair Exchange. It has no laying and no public API, so it appears here as
one of the bookmakers whose offers you enter.

## What the numbers do not cover

- Quotes from different venues are read seconds apart, so a logged gap may already be gone
  (the practice account models this with the 3-second second read).
- Conversion is a flat 2% each way; real costs depend on how you buy USDC.
- Venues settle differently on forfeits, cancelled or rescheduled matches and draws
  (Polymarket can settle 50/50, Smarkets voids). The practice account pays what each site
  reports, so a pair that looks covered can lose then, as in real life.
- Team matching is by name. Returns above 10% are flagged as a likely mismatch or stale quote.
- Each venue restricts who can hold an account by country.
