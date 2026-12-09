"""Practice account: acts on what the scanner finds with pretend rand, never real money.

Money lives where it would in real life:
  bank          your rand bank account (starts with START_BALANCE)
  <site>        money already sitting on a betting site, counted in rand
Moving rand onto a dollar or pound site (Polymarket, SX Bet, Kalshi, Smarkets) costs
CONVERT_COST, and so does bringing it back, so the account value counts what you'd have after
withdrawing everything.

Two kinds of practice bet:
  gap    both teams bought on different sites for less than the payout. The first bet uses the
         re-checked prices; the second uses prices read again a few seconds later, as it would
         be in real life, so a gap that closes in between can lose money.
  offer  a bookmaker welcome offer, with the other team covered on Polymarket.
A bet is paid only once each site reports the real result (cancelled matches are refunded).
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, results
from .bonus import hedges, maths, offers

PAPER_PATH = config.DB_PATH.parent / "paper.sqlite"
WIDER_PATH = config.DB_PATH.parent / "paper-wider.sqlite"  # may also use Smarkets and Kalshi
START_BALANCE = 100.0
MAX_SHARE = 0.25  # at most a quarter of all your money on one match, so several run at once
MIN_STAKE = 10.0  # smaller trades are below what the sites accept
POLYMARKET_MIN_SHARES = 5  # Polymarket's smallest order; each share pays $1
CHECK_AFTER_HOURS = 2.0  # start looking for a result this long after kick-off
LATE_AFTER_DAYS = 3.0  # no result this long after kick-off: flag it on the dashboard
BOOKMAKER_MARGIN = 0.05  # used to estimate bookmaker odds from Polymarket's
MIN_EDGE = 0.005  # a gap must clear 0.5% after fees; the second bet pays the re-read price anyway
KALSHI_ROUNDING_USD = 0.01  # Kalshi rounds each order's fee up to the next cent
CONVERT_COST = 0.02  # rand to dollars (or pounds) and back: exchange spread and fees, each way
FOREIGN_SITES = {"polymarket", "sxbet", "kalshi", "smarkets"}
# Sports every South African bookmaker lists; esports and small leagues are used only if none fit.
MAINSTREAM = {"nba", "euroleague", "nhl", "atp", "wta", "ufc"}
OFFER_WINDOW_DAYS = 1.0  # Hollywoodbets' bonus must be used within 24 hours

SCHEMA = """
CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY CHECK (id = 1), started_at TEXT, start_balance REAL);
CREATE TABLE IF NOT EXISTS wallets (site TEXT PRIMARY KEY, rand REAL NOT NULL);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,          -- gap | offer
    ref TEXT NOT NULL,           -- event key or offer id, so nothing is bought twice
    opened_at TEXT NOT NULL,
    starts_at TEXT,              -- kick-off
    title TEXT,
    sport TEXT,
    stake REAL NOT NULL,         -- rand put on the match, both sides together
    payout REAL NOT NULL,        -- rand guaranteed back whoever wins, after withdrawal costs
    status TEXT NOT NULL,        -- waiting | paid
    paid REAL,                   -- rand that actually came back (before withdrawal costs)
    outcome TEXT,                -- plain-language result
    detail TEXT                  -- json: legs and notes
);
CREATE TABLE IF NOT EXISTS costs (ts TEXT, site TEXT, rand REAL, why TEXT);
CREATE TABLE IF NOT EXISTS history (ts TEXT PRIMARY KEY, cash REAL, on_matches REAL, value REAL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))
    conn.commit()


def connect(path: Path = PAPER_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():  # an account from before wallets existed is set aside, not mixed in
        old = sqlite3.connect(path)
        tables = {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        old.close()
        if "trades" in tables and "wallets" not in tables:
            path.rename(path.with_suffix(".old.sqlite"))
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    if conn.execute("SELECT 1 FROM account").fetchone() is None:
        now = _now()
        conn.execute("INSERT INTO account VALUES (1, ?, ?)", (now, START_BALANCE))
        conn.execute("INSERT INTO wallets VALUES ('bank', ?)", (START_BALANCE,))
        conn.execute("INSERT INTO history VALUES (?, ?, 0, ?)", (now, START_BALANCE, START_BALANCE))
        conn.commit()
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _out_cost(site: str) -> float:
    return CONVERT_COST if site in FOREIGN_SITES else 0.0


@dataclass
class Balance:
    start: float
    bank: float
    sites: dict[str, float] = field(default_factory=dict)  # money sitting on each betting site
    on_matches: float = 0.0  # stakes waiting for matches to finish
    coming_back: float = 0.0  # guaranteed back from those, after withdrawal costs
    costs: float = 0.0  # currency conversion paid so far

    @property
    def cash(self) -> float:
        """Free to use: bank plus money sitting on the sites."""
        return self.bank + sum(self.sites.values())

    @property
    def value(self) -> float:
        """What you'd have in the bank if every match ended and you withdrew everything."""
        sites = sum(r * (1 - _out_cost(s)) for s, r in self.sites.items())
        return self.bank + sites + self.coming_back


def balance(conn: sqlite3.Connection) -> Balance:
    start = conn.execute("SELECT start_balance FROM account").fetchone()[0]
    wallets = {row["site"]: row["rand"] for row in conn.execute("SELECT site, rand FROM wallets")}
    bank = wallets.pop("bank", 0.0)
    waiting = conn.execute("SELECT COALESCE(SUM(stake), 0), COALESCE(SUM(payout), 0) "
                           "FROM trades WHERE status = 'waiting'").fetchone()
    costs = conn.execute("SELECT COALESCE(SUM(rand), 0) FROM costs").fetchone()[0]
    return Balance(start, bank, {s: r for s, r in wallets.items() if abs(r) > 0.005},
                   waiting[0], waiting[1], costs)


def _wallet(conn: sqlite3.Connection, site: str) -> float:
    row = conn.execute("SELECT rand FROM wallets WHERE site = ?", (site,)).fetchone()
    return row[0] if row else 0.0


def _add(conn: sqlite3.Connection, site: str, rand: float) -> None:
    conn.execute("INSERT INTO wallets VALUES (?, ?) ON CONFLICT(site) DO UPDATE SET rand = rand + ?",
                 (site, rand, rand))


def funding_cost(conn: sqlite3.Connection, needs: dict[str, float]) -> float | None:
    """Rand that must leave the bank so each site holds what it needs; None if it can't."""
    total = 0.0
    for site, need in needs.items():
        short = need - _wallet(conn, site)
        if short > 0:
            total += short / (1 - _out_cost(site))
    return total if total <= _wallet(conn, "bank") + 1e-9 else None


def _fund_and_spend(conn: sqlite3.Connection, needs: dict[str, float]) -> None:
    for site, need in needs.items():
        short = need - _wallet(conn, site)
        if short > 0:
            moved = short / (1 - _out_cost(site))
            _add(conn, "bank", -moved)
            _add(conn, site, short)
            if moved - short > 0.005:
                conn.execute("INSERT INTO costs VALUES (?, ?, ?, ?)",
                             (_now(), site, round(moved - short, 2), "rand converted to put money on the site"))
        _add(conn, site, -need)


def _already(conn: sqlite3.Connection, ref: str) -> bool:
    return conn.execute("SELECT 1 FROM trades WHERE ref = ? AND status = 'waiting'",
                        (ref,)).fetchone() is not None


def _open(conn: sqlite3.Connection, kind: str, ref: str, start: datetime | None, title: str,
          sport: str, stake: float, payout: float, detail: dict) -> None:
    conn.execute(
        "INSERT INTO trades (kind, ref, opened_at, starts_at, title, sport, stake, payout, status, detail) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?)",
        (kind, ref, _now(), start.isoformat(timespec="seconds") if start else None, title, sport,
         round(stake, 2), round(payout, 2), json.dumps(detail)))


def take_gaps(conn: sqlite3.Connection, rows: list[dict], usd_zar: float,
              plan: str | None = None) -> int:
    """Buy both teams for each usable gap that was still there when its prices were read again.
    With `plan`, the confirm and fill prices come from that site set's plan in row["plans"]."""
    taken = 0
    for row in rows:
        if plan is not None:
            found = (row.get("plans") or {}).get(plan)
            if not found:
                continue
            row = {**row, **found}
        if not (row.get("usable_arb") and row.get("confirmed") and row.get("confirm_cost")):
            continue
        cost = row["confirm_cost"]  # all-in cost per 1 paid out, both teams, at the re-check
        edge = (1 - cost) / cost
        if edge < MIN_EDGE or edge > config.SUSPECT_ROI or _already(conn, row["event_key"]):
            continue
        site_a, cost_a, ref_a = row.get("confirm_venue_a"), row.get("confirm_cost_a"), row.get("confirm_ref_a")
        # The second bet goes in a few seconds later, at whatever the price is by then.
        if row.get("fill_cost_b") is not None:
            site_b, cost_b, ref_b = row["fill_venue_b"], row["fill_cost_b"], row["fill_ref_b"]
        elif row.get("fill_cost") is None and row.get("fill_venue_a") is None:
            site_b, cost_b, ref_b = row.get("confirm_venue_b"), row.get("confirm_cost_b"), row.get("confirm_ref_b")
        else:
            continue  # the other team vanished from every usable site
        if not (site_a and site_b and cost_a and cost_b):
            continue
        units = row["confirm_profit"] / (1 - cost)  # $1 payouts the books had room for
        per_unit = (cost_a + cost_b) * usd_zar * (1 + CONVERT_COST)
        # A quarter of the whole account (including money waiting on matches), limited below by
        # what is actually free: money tied up in one bet doesn't shrink the next one to nothing.
        bal = balance(conn)
        units = min(units, bal.value * MAX_SHARE / per_unit, bal.cash / per_unit)
        if "polymarket" in (site_a, site_b) and units < POLYMARKET_MIN_SHARES:
            continue
        rand_a = units * cost_a * usd_zar + (KALSHI_ROUNDING_USD * usd_zar if site_a == "kalshi" else 0)
        rand_b = units * cost_b * usd_zar + (KALSHI_ROUNDING_USD * usd_zar if site_b == "kalshi" else 0)
        stake = rand_a + rand_b
        if stake < MIN_STAKE:
            continue
        needs: dict[str, float] = {}
        needs[site_a] = needs.get(site_a, 0) + rand_a
        needs[site_b] = needs.get(site_b, 0) + rand_b
        if funding_cost(conn, needs) is None:
            continue
        _fund_and_spend(conn, needs)
        back = units * usd_zar
        guaranteed = min(back * (1 - _out_cost(site_a)), back * (1 - _out_cost(site_b)))
        start = datetime.fromisoformat(row["start_at"]) if row.get("start_at") else None
        _open(conn, "gap", row["event_key"], start, row["title"], row["sport"], stake, guaranteed, {
            "legs": [
                {"team": row["team_a"], "site": site_a, "ref": ref_a, "rand": round(rand_a, 2),
                 "units": units, "rand_per_unit": usd_zar},
                {"team": row["team_b"], "site": site_b, "ref": ref_b, "rand": round(rand_b, 2),
                 "units": units, "rand_per_unit": usd_zar},
            ],
            "pays": round(back, 2),
            "price_moved": round((cost_b - (row.get("confirm_cost_b") or cost_b)) * units * usd_zar, 2),
        })
        taken += 1
    conn.commit()
    return taken


def offer_plan(offer: offers.Offer, found: list[hedges.Hedge], cash: float,
               usd_zar: float) -> dict | None:
    """Pick a match for a welcome offer and work out both sides, using estimated bookmaker odds."""
    best = None
    for hedge in found:
        back_chance = 1.0 - hedge.best_price
        if not 0.05 < back_chance < 0.95:
            continue
        odds = round((1.0 - BOOKMAKER_MARGIN) / back_chance, 2)
        if odds < max(offer.min_odds, 1.01):
            continue
        plan = maths.free_bet(offer.amount, odds, hedge.hedge_cost, offer.kind == "free_bet_sr")
        if plan.hedge_outlay / (1 - CONVERT_COST) > cash or plan.hedge_units > hedge.capacity_zar:
            continue
        if plan.hedge_units / usd_zar < POLYMARKET_MIN_SHARES:
            continue  # the cover would be smaller than Polymarket's smallest order
        score = -plan.result + (0 if hedge.sport in MAINSTREAM else 1000)  # mainstream first, then keep the most
        if best is None or score < best[0]:
            best = (score, hedge, plan)
    if best is None:
        return None
    _, hedge, plan = best
    return {"hedge": hedge, "plan": plan}


def take_offers(conn: sqlite3.Connection, usd_zar: float) -> list[str]:
    """Practise each usable welcome offer once. Returns notes on what happened."""
    notes = []
    done = {row["ref"] for row in conn.execute("SELECT ref FROM trades WHERE kind = 'offer'")}
    todo = [o for o in offers.load_offers()
            if not o.skip and o.id not in done and o.kind in ("free_bet_snr", "free_bet_sr")]
    if not todo:
        return notes
    smallest_cover = POLYMARKET_MIN_SHARES * usd_zar
    found, errors = hedges.find(smallest_cover, usd_zar, days=OFFER_WINDOW_DAYS, min_lead_minutes=60)
    notes += errors
    for offer in todo:
        bal = balance(conn)
        picked = offer_plan(offer, found, bal.bank + bal.sites.get("polymarket", 0), usd_zar)
        if picked is None:
            notes.append(f"{offer.id}: no suitable match right now")
            continue
        hedge, plan = picked["hedge"], picked["plan"]
        if funding_cost(conn, {"polymarket": plan.hedge_outlay}) is None:
            notes.append(f"{offer.id}: not enough money for the cover")
            continue
        _fund_and_spend(conn, {"polymarket": plan.hedge_outlay})
        win_rand = offer.amount * (plan.odds if offer.kind == "free_bet_sr" else plan.odds - 1)
        cover_back = plan.hedge_units * (1 - CONVERT_COST)
        _open(conn, "offer", offer.id, hedge.start, f"{offer.bookmaker} welcome offer: {hedge.title}",
              hedge.sport, plan.hedge_outlay, min(cover_back, win_rand), {
                  "bookmaker": offer.bookmaker,
                  "free_bet": offer.amount,
                  "back": {"team": hedge.back_team, "odds_estimated": plan.odds},
                  "cover": {"team": hedge.hedge_team, "site": "polymarket",
                            "rand": round(plan.hedge_outlay, 2)},
                  "keeps": round(plan.result, 2),
                  "legs": [
                      {"team": hedge.back_team, "site": offer.bookmaker, "ref": hedge.back_ref,
                       "rand": 0.0, "bookmaker_win": round(win_rand, 2)},
                      {"team": hedge.hedge_team, "site": "polymarket", "ref": hedge.hedge_ref,
                       "rand": round(plan.hedge_outlay, 2), "units": plan.hedge_units / usd_zar,
                       "rand_per_unit": usd_zar},
                  ],
              })
        notes.append(f"{offer.id}: practised, keeps about R{plan.result:.2f}")
    conn.commit()
    return notes


def settle(conn: sqlite3.Connection, lookup=results.outcome, now: datetime | None = None) -> int:
    """Pay out every bet whose result each site has reported."""
    now = now or datetime.now(timezone.utc)
    done = 0
    for trade in conn.execute("SELECT * FROM trades WHERE status = 'waiting'").fetchall():
        start = datetime.fromisoformat(trade["starts_at"]) if trade["starts_at"] else None
        if start and now < start + timedelta(hours=CHECK_AFTER_HOURS):
            continue
        legs = json.loads(trade["detail"]).get("legs") or []
        found = [lookup(leg["ref"]) if leg.get("ref") else None for leg in legs]
        if not legs or any(f is None for f in found):
            if start and now > start + timedelta(days=LATE_AFTER_DAYS):
                conn.execute("UPDATE trades SET outcome = ? WHERE id = ?",
                             ("No result yet: check the sites", trade["id"]))
            continue
        paid, words = 0.0, []
        for leg, result in zip(legs, found):
            if "bookmaker_win" in leg:  # the free bet: wins only if its team won outright
                amount = leg["bookmaker_win"] if result == 1.0 else 0.0
            elif result == results.REFUND:
                amount = leg["rand"]
                words.append(f"{leg['site']} refunded")
            else:
                amount = leg["units"] * float(result) * leg["rand_per_unit"]
            if amount > 0:  # bookmaker winnings are rand and withdraw to the bank for free
                _add(conn, "bank" if "bookmaker_win" in leg else leg["site"], amount)
            if result == 1.0:
                words.insert(0, f"{leg['team']} won")
            paid += amount
        if all(r == results.REFUND for r in found):
            words = ["Match cancelled, stakes refunded"]
        conn.execute("UPDATE trades SET status = 'paid', paid = ?, outcome = ? WHERE id = ?",
                     (round(paid, 2), "; ".join(words) or "Settled", trade["id"]))
        done += 1
    conn.commit()
    return done


def record_history(conn: sqlite3.Connection) -> Balance:
    now = balance(conn)
    conn.execute("INSERT OR REPLACE INTO history VALUES (?, ?, ?, ?)",
                 (_now(), round(now.cash, 2), round(now.on_matches, 2), round(now.value, 2)))
    conn.commit()
    return now
