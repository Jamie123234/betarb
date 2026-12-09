"""`betarb bonus ...` commands."""
from __future__ import annotations

import argparse

from .. import fees
from . import hedges, maths, offers


def add_parser(sub: argparse._SubParsersAction) -> None:
    bonus = sub.add_parser("bonus", help="bonus planner: lock in bookmaker offers")
    cmds = bonus.add_subparsers(dest="bonus_command", required=True)

    cmds.add_parser("offers", help="list offers from offers.toml and the ledger")

    plan = cmds.add_parser("plan", help="stakes that lock in one offer")
    plan.add_argument("offer_id")
    plan.add_argument("--odds", type=float, required=True, help="bookmaker decimal odds you back")
    how = plan.add_mutually_exclusive_group(required=True)
    how.add_argument("--hedge-odds", type=float, help="decimal odds on the other side at another bookmaker")
    how.add_argument("--hedge-price", type=float, help="Polymarket price (0-1) of the other side")
    plan.add_argument("--fee-rate", type=float, default=0.05, help="Polymarket taker fee rate")

    find = cmds.add_parser("hedges", help="Polymarket markets deep enough to hedge a bet")
    find.add_argument("--need", type=float, default=500, help="rand of hedge payout needed")
    find.add_argument("--days", type=float, default=3)
    find.add_argument("--sports", default=",".join(hedges.HEDGE_TAGS))
    find.add_argument("--limit", type=int, default=40)

    done = cmds.add_parser("done", help="record a completed offer in the ledger")
    done.add_argument("offer_id")
    done.add_argument("--actual", type=float, required=True, help="rand result that landed")
    done.add_argument("--planned", type=float)
    done.add_argument("--notes", default="")

    cmds.add_parser("ledger", help="what the offers have returned so far")


def _offer(offer_id: str) -> offers.Offer:
    for offer in offers.load_offers():
        if offer.id == offer_id:
            return offer
    raise SystemExit(f"no offer {offer_id!r} in {offers.OFFERS_PATH}")


def _plan(args: argparse.Namespace) -> None:
    offer = _offer(args.offer_id)
    if args.hedge_odds:
        hedge_cost, venue = 1.0 / args.hedge_odds, "other bookmaker"
    else:
        hedge_cost = fees.polymarket_cost(args.hedge_price, args.fee_rate, 1.0)
        venue = "Polymarket"
    if args.odds < offer.min_odds:
        print(f"warning: {args.odds:.2f} is below the offer's minimum odds {offer.min_odds:.2f}")

    if offer.kind == "deposit_bonus":
        loss = maths.qualifying_loss_rate(args.odds, hedge_cost)
        value = maths.deposit_bonus_value(offer.amount, offer.wagering, args.odds, hedge_cost)
        print(f"{offer.bookmaker}: each hedged wager loses {loss * 100:.2f}% of turnover; "
              f"R{offer.wagering:,.0f} of wagering costs R{offer.wagering * loss:,.2f}; "
              f"bonus R{offer.amount:,.0f} nets R{value:+,.2f}")
        plan = maths.qualifying(min(offer.wagering, offer.amount), args.odds, hedge_cost)
        print(f"per wager of R{plan.back_stake:,.0f}: {plan.describe()}")
        return
    if offer.kind == "qualifying":
        plan = maths.qualifying(offer.amount, args.odds, hedge_cost)
    elif offer.kind in ("free_bet_snr", "free_bet_sr"):
        plan = maths.free_bet(offer.amount, args.odds, hedge_cost, offer.kind == "free_bet_sr")
    else:
        plan = maths.risk_free(offer.amount, args.odds, hedge_cost, offer.refund, offer.retention)

    print(f"{offer.bookmaker} {offer.kind}: {plan.describe()}")
    if args.hedge_odds:
        print(f"  {venue}: stake R{plan.hedge_outlay:,.2f} on the other side at {args.hedge_odds:.2f}")
    else:
        fx = hedges.usd_zar()
        shares = plan.hedge_units / fx
        print(f"  {venue}: buy {shares:,.1f} shares of the other side at {args.hedge_price:.3f} "
              f"(about ${shares * args.hedge_price:,.2f} plus fees, at R{fx:.2f}/$)")
    if offer.kind == "risk_free":
        print(f"  assumes the refund free bet keeps {offer.retention:.0%} of R{offer.refund:,.0f}")


def _hedges(args: argparse.Namespace) -> None:
    sports = [s for s in args.sports.split(",") if s]
    unknown = [s for s in sports if s not in hedges.HEDGE_TAGS]
    if unknown:
        raise SystemExit(f"unknown sport: {', '.join(unknown)}")
    fx = hedges.usd_zar()
    found, errors = hedges.find(args.need, fx, args.days, sports)
    for error in errors:
        print(f"error: {error}")
    print(f"{len(found)} sides can hedge R{args.need:,.0f} of payout (R{fx:.2f}/$). "
          f"Back the team at the bookmaker at or above 'min odds' to lose under 5% on a qualifying bet; "
          f"for a free bet, higher odds keep more.")
    print(f"{'start (UTC)':<12} {'sport':<10} {'back at bookmaker':<26} {'hedge cost':>10} "
          f"{'PM odds':>8} {'min odds':>9} {'depth R':>9}")
    for h in found[:args.limit]:
        when = h.start.strftime("%d %b %H:%M") if h.start else "?"
        print(f"{when:<12} {h.sport:<10} {h.back_team[:26]:<26} {h.hedge_cost:>10.3f} "
              f"{h.polymarket_odds:>8.2f} {h.min_odds():>9.2f} {h.capacity_zar:>9,.0f}")


def _offers() -> None:
    conn = offers.ledger()
    finished = offers.done_ids(conn)
    listed = offers.load_offers()
    if not listed:
        print(f"No offers yet. Add them to {offers.OFFERS_PATH} (examples are in the file).")
        return
    for offer in listed:
        state = "done" if offer.id in finished else "open"
        expiry = f" expires {offer.expires}" if offer.expires else ""
        print(f"[{state}] {offer.id}: {offer.bookmaker} {offer.kind} R{offer.amount:,.0f}"
              f" min odds {offer.min_odds:.2f}{expiry} {offer.notes}")


def _ledger() -> None:
    rows = offers.ledger().execute("SELECT * FROM done ORDER BY done_at").fetchall()
    if not rows:
        print("Ledger is empty.")
        return
    for row in rows:
        planned = "" if row["planned"] is None else f" (planned R{row['planned']:+,.2f})"
        print(f"{row['done_at'][:10]} {row['bookmaker']:<20} {row['kind']:<14} R{row['actual']:+,.2f}{planned}")
    print(f"Total: R{sum(row['actual'] for row in rows):+,.2f} from {len(rows)} offers")


def run(args: argparse.Namespace) -> None:
    command = args.bonus_command
    if command == "offers":
        _offers()
    elif command == "plan":
        _plan(args)
    elif command == "hedges":
        _hedges(args)
    elif command == "done":
        offer = _offer(args.offer_id)
        offers.record(offers.ledger(), offer, args.planned, args.actual, args.notes)
        print(f"Recorded {offer.id}: R{args.actual:+,.2f}")
    else:
        _ledger()
