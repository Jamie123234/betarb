"""Command line: scan once, watch on an interval, or report what has been logged."""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from . import config, report, store
from .bonus import cli as bonus_cli
from .scanner import ScanSummary, run_scan


def _print_scan(summary: ScanSummary, verbose: bool) -> None:
    listed = ", ".join(f"{venue} {count}" for venue, count in sorted(summary.listings.items()))
    print(f"run {summary.run_id}: {listed} | matched {summary.matched}, priced {summary.priced}, "
          f"arbs {len(summary.arbs)} | {summary.seconds:.1f}s")
    for error in summary.errors:
        print(f"  error: {error}")
    rows = sorted((r for r in summary.rows if r["total_cost"] is not None),
                  key=lambda r: r["total_cost"])
    for row in rows if verbose else [r for r in rows if r["is_arb"]]:
        flag = "ARB " if row["is_arb"] else "    "
        if row["is_arb"] and row["roi"] > config.SUSPECT_ROI:
            flag = "ARB? "
        hours = row["hours_to_start"]
        when = "  n/a" if hours is None else ("live" if hours < 0 else f"{hours:4.0f}h")
        print(f"  {flag}{row['title'][:40]:<40} {row['sport']:<5} {when}  "
              f"{row['team_a'][:14]}@{row['venue_a']} {row['price_a']:.3f} + "
              f"{row['team_b'][:14]}@{row['venue_b']} {row['price_b']:.3f} "
              f"= {row['total_cost']:.4f} after fees"
              + (f"  return {row['roi'] * 100:.2f}%  ${row['profit']:.2f} on ${row['outlay']:.0f}"
                 if row["is_arb"] else "")
              + ("" if row.get("confirmed") is None else
                 ("  re-check: still there" if row["confirmed"] else "  re-check: gone")))


def _print_growth(args: argparse.Namespace) -> None:
    from . import growth
    from .bonus import hedges, ladder, offers
    done = offers.done_ids(offers.ledger())
    plan = growth.summary(store.connect(args.db), args.bankroll, offers.load_offers(), hedges.usd_zar(),
                          ladder.MARGIN if args.margin is None else args.margin, done)
    print(f"Starting with R{plan['bankroll']:.2f}. Welcome offers, in the order your money allows:")
    for i, s in enumerate(plan["steps"], 1):
        first = f"deposit R{s['deposit']:.0f}, then " if s["deposit"] else ""
        print(f"{i:>2}. {s['bookmaker']} ({s['id']}): {first}bet R{s['first_bet']:.0f} of the bonus at odds near "
              f"{s['odds']:.2f} and cover the other team with about R{s['first_cover']:.0f} at {s['cover_odds']:.2f} "
              f"elsewhere. Keeps about R{s['keep']:.0f}, ties up R{s['cash_needed']:.0f}. "
              f"You'd have R{s['bankroll']:.0f}.")
        if s["check"]:
            print(f"      Check first: {s['check']}")
    if plan["waiting"]:
        print(f"    Need more money first: {', '.join(plan['waiting'])}")
    for name, label in (("main", config.PAPER_SITES), ("wider", config.WIDER_SITES)):
        p = plan["projections"][name]
        print(f"\nThen gaps on {', '.join(sorted(label))} ({p['found']} found in {p['days']:.0f} days), "
              f"reinvesting everything from R{plan['after_offers']:.0f}:")
        print(f"  first week about R{p['first_week']:.2f}, balance after a year about R{p['after_year']:.0f}")
        print(f"  the most these gaps could make with unlimited money: R{p['best_week']:.0f} a week")
        print(f"  target R{p['weekly_target']:.0f} a week: "
              + (f"reached in week {p['weeks']}" if p["weeks"] else "not reachable from these gaps, however much you have"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="betarb", description=__doc__)
    parser.add_argument("--db", type=Path, default=config.DB_PATH)
    parser.add_argument("--sports", default=",".join(config.SPORTS),
                        help="comma-separated: " + ", ".join(config.SPORTS))
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="run one scan")
    scan.add_argument("-v", "--verbose", action="store_true", help="list every priced event")
    watch = sub.add_parser("watch", help="scan repeatedly")
    watch.add_argument("--interval", type=float, default=120, help="seconds between scans")
    watch.add_argument("--minutes", type=float, default=60, help="how long to keep scanning")
    sub.add_parser("report", help="summarise the log")
    app = sub.add_parser("app", help="run checks, the practice account and the dashboard together")
    app.add_argument("--port", type=int, default=8780)
    app.add_argument("--interval", type=float, default=60, help="seconds between price checks")
    sub.add_parser("tick", help="one full step: check prices and update the practice account")
    export = sub.add_parser("export", help="write a static copy of the dashboard")
    export.add_argument("folder", type=Path)
    prune = sub.add_parser("prune", help="drop old price snapshots")
    prune.add_argument("--days", type=float, default=7)
    prune.add_argument("--quiet-hours", type=float, default=None,
                       help="also drop rows without a gap once this old")
    check = sub.add_parser("check", help="is a bookmaker's price a sure profit against the exchanges?")
    check.add_argument("team", help="the team you'd back at the bookmaker")
    check.add_argument("--against", default="", help="the other team, to pick one match")
    check.add_argument("--odds", type=float, required=True, help="the bookmaker's decimal odds")
    check.add_argument("--stake", type=float, default=100, help="rand stake, or the free-bet value")
    check.add_argument("--kind", choices=["cash", "free_snr", "free_sr"], default="cash",
                       help="cash bet, free bet (stake not returned), free bet (stake returned)")
    sure = sub.add_parser("sure", help="split a stake over every outcome at the best bookmaker odds")
    sure.add_argument("odds", type=float, nargs="+", help="best odds for each outcome, e.g. 2.60 3.80 3.40")
    sure.add_argument("--total", type=float, default=config.BANKROLL, help="rand to split")
    grow = sub.add_parser("grow", help="the plan from a small start, and how far the numbers go")
    grow.add_argument("--bankroll", type=float, default=config.BANKROLL, help="rand you have now")
    grow.add_argument("--margin", type=float, default=None,
                      help="how much both sides cost over fair at two bookmakers (0.06 = 6%%)")
    bonus_cli.add_parser(sub)
    args = parser.parse_args(argv)
    if args.command == "check":
        from .checker import check as run_check
        sports = [s for s in args.sports.split(",") if s]
        covers, errors = run_check(args.team, args.odds, args.stake, args.kind, sports,
                                   against=args.against)
        if not covers:
            print("No matching match with a price on the exchanges.")
        for c in covers[:8]:
            verdict = (f"sure profit R{c.result:.2f}" if c.result > 0 else f"costs R{-c.result:.2f}")
            warn = "" if c.enough_depth else "  (not enough on offer)"
            warn += "  (under the site's minimum)" if c.below_minimum else ""
            print(f"{c.match} [{c.sport}, {c.start}] on {c.site}: put R{c.cover_rand:.2f} on "
                  f"{c.cover_team} -> {verdict} whoever wins{warn}")
        for e in errors:
            print(f"  error: {e}")
        return
    if args.command == "sure":
        from .bonus.maths import sure_bet
        try:
            bet = sure_bet(args.odds, args.total)
        except ValueError as exc:
            parser.error(str(exc))
        split = " + ".join(f"R{s} at {o:.2f}" for s, o in zip(bet.stakes, args.odds))
        print(f"{split} = R{sum(bet.stakes)}. "
              + (f"You make at least R{bet.worst:.2f} whatever happens." if bet.worst > 0 else
                 f"No sure profit: you could lose R{-bet.worst:.2f}."))
        return
    if args.command == "grow":
        _print_growth(args)
        return
    if args.command == "bonus":
        bonus_cli.run(args)
        return
    if args.command == "tick":
        from .runner import tick
        result = tick([s for s in args.sports.split(",") if s])
        print(f"settled {result.settled}, new practice bets {result.taken}")
        for line in result.notes + [f"error: {e}" for e in result.errors]:
            print(f"  {line}")
        return
    if args.command == "export":
        from .app import export
        export(args.folder)
        print(f"wrote {args.folder}")
        return
    if args.command == "prune":
        print(f"removed {store.prune(store.connect(args.db), args.days, args.quiet_hours)} old snapshots")
        return
    if args.command == "app":
        from .app import serve
        serve(args.port, args.interval, [s for s in args.sports.split(",") if s])
        return

    sports = [s for s in args.sports.split(",") if s]
    unknown = [s for s in sports if s not in config.SPORTS]
    if unknown:
        parser.error(f"unknown sport: {', '.join(unknown)}")
    conn = store.connect(args.db)

    if args.command == "scan":
        _print_scan(run_scan(conn, sports), args.verbose)
    elif args.command == "watch":
        deadline = time.monotonic() + args.minutes * 60
        while True:
            started = time.monotonic()
            _print_scan(run_scan(conn, sports), verbose=False)
            pause = args.interval - (time.monotonic() - started)
            if time.monotonic() + max(pause, 0) >= deadline:
                break
            time.sleep(max(pause, 0))
    else:
        print(report.build(conn))


if __name__ == "__main__":
    main()
