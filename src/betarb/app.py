"""One process: checks prices on a timer, runs the practice account, serves the dashboard."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, growth, paper, store
from .bonus import hedges, offers
from .runner import tick

WEB = Path(__file__).resolve().parent / "web"

status = {"state": "starting", "last_check": None, "next_check": None, "interval": 60,
          "last_error": None, "notes": []}


def worker(interval: float, sports: list[str]) -> None:
    status["interval"] = interval
    while True:
        started = time.monotonic()
        status["state"] = "checking prices"
        try:
            result = tick(sports)
            status["last_error"] = "; ".join(result.errors) or None
            status["notes"] = result.notes
        except Exception as exc:  # keep the loop alive; show the problem on the page
            status["last_error"] = f"{type(exc).__name__}: {exc}"
            traceback.print_exc()
        status["last_check"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        pause = max(interval - (time.monotonic() - started), 5)
        status["next_check"] = (datetime.now(timezone.utc) + timedelta(seconds=pause)).isoformat(
            timespec="seconds")
        status["state"] = "waiting"
        time.sleep(pause)


def _rows(conn: sqlite3.Connection, sql: str, *args) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, args).fetchall()]


def _account_state(path: Path) -> dict:
    """The second (wider-sites) practice account, in brief."""
    conn = paper.connect(path)
    bal = paper.balance(conn)
    trades = _rows(conn, "SELECT * FROM trades ORDER BY id DESC LIMIT 40")
    for trade in trades:
        trade["detail"] = json.loads(trade["detail"] or "{}")
    history = _rows(conn, "SELECT ts, value FROM history ORDER BY ts")
    conn.close()
    return {"value": round(bal.value, 2), "start": bal.start, "cash": round(bal.cash, 2),
            "on_matches": round(bal.on_matches, 2), "costs": round(bal.costs, 2),
            "trades": trades, "history": history,
            "sites": sorted(config.WIDER_SITES)}


def build_state(live: dict | None = None) -> dict:
    """Everything the dashboard shows. `live` is the running app's status; the hosted
    export has none, so its status comes from the last logged check."""
    wider = _account_state(paper.WIDER_PATH)
    pconn = paper.connect()
    bal = paper.balance(pconn)
    account = pconn.execute("SELECT * FROM account").fetchone()
    trades = _rows(pconn, "SELECT * FROM trades ORDER BY id DESC LIMIT 60")
    for trade in trades:
        trade["detail"] = json.loads(trade["detail"] or "{}")
    history = _rows(pconn, "SELECT ts, value, cash, on_matches FROM history ORDER BY ts")
    fx = float(paper.get_meta(pconn, "usd_zar") or hedges.ZAR_USD_FALLBACK)  # saved by each check
    pconn.close()

    aconn = store.connect(config.DB_PATH)
    last_run = aconn.execute("SELECT * FROM runs WHERE seconds IS NOT NULL ORDER BY run_id DESC LIMIT 1").fetchone()
    closest = None
    watching = 0
    if last_run:
        watching = last_run["priced"] or 0
        rows = aconn.execute(
            "SELECT title, sport, venue_a, venue_b, team_a, team_b, total_cost, hours_to_start, venues "
            "FROM snapshots WHERE run_id = ? AND total_cost IS NOT NULL ORDER BY total_cost",
            (last_run["run_id"],)).fetchall()
        # The closest gap using only the sites the practice account bets on, if there is one.
        usable = [r for r in rows if r["venue_a"] in config.PAPER_SITES and r["venue_b"] in config.PAPER_SITES]
        closest = dict((usable or rows)[0]) if rows else None
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    checks = aconn.execute("SELECT COUNT(*) FROM runs WHERE started_at >= ?", (since,)).fetchone()[0]
    day = aconn.execute(
        "SELECT COUNT(DISTINCT run_id) checks, COUNT(*) looked, "
        "COALESCE(SUM(is_arb), 0) found, COALESCE(SUM(usable_arb), 0) usable, "
        "COALESCE(SUM(CASE WHEN usable_arb = 1 THEN confirmed END), 0) confirmed "
        "FROM snapshots WHERE ts >= ?", (since,)).fetchone()
    plan = growth.summary(aconn, config.BANKROLL, offers.load_offers(), fx)
    aconn.close()

    offer_list = []
    practised = {t["ref"]: t for t in trades if t["kind"] == "offer"}
    for offer in offers.load_offers():
        offer_list.append({
            "id": offer.id, "bookmaker": offer.bookmaker, "amount": offer.amount, "kind": offer.kind,
            "min_odds": offer.min_odds, "skip": offer.skip, "check": offer.check, "notes": offer.notes,
            "practice": practised.get(offer.id),
        })

    return {
        "now": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "account": {"started_at": account["started_at"], "start": bal.start, "cash": round(bal.cash, 2),
                    "bank": round(bal.bank, 2), "sites": {k: round(v, 2) for k, v in bal.sites.items()},
                    "costs": round(bal.costs, 2),
                    "on_matches": round(bal.on_matches, 2), "coming_back": round(bal.coming_back, 2),
                    "value": round(bal.value, 2)},
        "history": history,
        "trades": trades,
        "wider": wider,
        "grow": plan,
        "offers": offer_list,
        "scanner": {**(live or {"state": "hosted", "interval": 120, "next_check": None,
                               "last_error": last_run["errors"] if last_run else None, "notes": [],
                               "last_check": last_run["started_at"] if last_run else None}),
                    "watching": watching, "closest": closest,
                    "sites": json.loads(last_run["listings"]) if last_run and last_run["listings"] else {}},
        "last24h": {**dict(day), "checks": checks},
        "sites": {name: {"access": a, "note": n} for name, (a, n) in config.VENUE_ACCESS.items()},
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, kind: str, code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/state"):
            try:
                self._send(json.dumps(build_state(status)).encode(), "application/json")
            except Exception as exc:
                self._send(json.dumps({"error": str(exc)}).encode(), "application/json", 500)
        elif self.path.startswith("/api/check"):
            from urllib.parse import parse_qs, urlsplit
            from .checker import as_dicts, check
            q = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
            try:
                covers, errors = check(q.get("team", ""), float(q.get("odds", 0)),
                                       float(q.get("stake", 0)), q.get("kind", "cash"),
                                       against=q.get("against", ""))
                self._send(json.dumps({"covers": as_dicts(covers[:6]), "errors": errors}).encode(),
                           "application/json")
            except (ValueError, KeyError) as exc:
                self._send(json.dumps({"error": str(exc)}).encode(), "application/json", 400)
        elif self.path in ("/", "/index.html"):
            self._send((WEB / "index.html").read_bytes(), "text/html; charset=utf-8")
        else:
            self._send(b"not found", "text/plain", 404)

    def log_message(self, *_args) -> None:
        pass


def serve(port: int, interval: float, sports: list[str]) -> None:
    threading.Thread(target=worker, args=(interval, sports), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Dashboard: http://localhost:{port}  (Ctrl+C to stop)", flush=True)
    server.serve_forever()


def export(folder: Path) -> None:
    """Write a static copy of the dashboard (page + data) for hosting."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(json.dumps(build_state()))
    (folder / "index.html").write_bytes((WEB / "index.html").read_bytes())
