"""Summarise what the log has measured so far."""
from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import datetime
from statistics import median

from . import config, gaps


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def episodes(conn: sqlite3.Connection) -> list[dict]:
    """Runs of consecutive scans in which the same event showed an arbitrage."""
    run_ids = [row["run_id"] for row in conn.execute("SELECT run_id FROM runs ORDER BY run_id")]
    position = {run_id: i for i, run_id in enumerate(run_ids)}
    rows = conn.execute(
        "SELECT * FROM snapshots WHERE is_arb = 1 ORDER BY event_key, run_id").fetchall()
    found: list[dict] = []
    current: dict | None = None
    for row in rows:
        joins = (current is not None and current["event_key"] == row["event_key"]
                 and position[row["run_id"]] == current["last_position"] + 1)
        if not joins:
            current = {"event_key": row["event_key"], "title": row["title"], "first": row["ts"],
                       "scans": 0, "peak_roi": 0.0, "peak_profit": 0.0, "venues": set(),
                       "live": False}
            found.append(current)
        current["last"] = row["ts"]
        current["last_position"] = position[row["run_id"]]
        current["scans"] += 1
        current["peak_roi"] = max(current["peak_roi"], row["roi"])
        current["peak_profit"] = max(current["peak_profit"], row["profit"])
        current["venues"].add("+".join(sorted({row["venue_a"], row["venue_b"]})))
        if row["hours_to_start"] is not None and row["hours_to_start"] < 0:
            current["live"] = True
    for item in found:
        first, last = datetime.fromisoformat(item["first"]), datetime.fromisoformat(item["last"])
        item["seconds"] = (last - first).total_seconds()
    return found


def build(conn: sqlite3.Connection) -> str:
    runs = conn.execute(
        "SELECT COUNT(*) n, MIN(started_at) first, MAX(started_at) last, "
        "AVG(seconds) secs, SUM(requests) requests FROM runs WHERE seconds IS NOT NULL").fetchone()
    if not runs["n"]:
        return "No completed scans yet. Run `betarb scan` first."
    priced = conn.execute(
        "SELECT * FROM snapshots WHERE total_cost IS NOT NULL").fetchall()
    arbs = [row for row in priced if row["is_arb"]]
    events = {row["event_key"] for row in priced}
    lines = [
        f"Scans: {runs['n']} from {runs['first']} to {runs['last']} UTC "
        f"(avg {runs['secs']:.1f}s, {runs['requests']} requests in total)",
        f"Matched events priced on both teams: {len(events)} distinct, {len(priced)} snapshots",
    ]
    if priced:
        costs = sorted(row["total_cost"] for row in priced)
        lines.append(
            f"Cost of covering both teams at the best prices, after fees: "
            f"median {costs[len(costs) // 2]:.4f}, lowest {costs[0]:.4f} (under 1.0000 is an arbitrage)")
        raw = sum(1 for row in priced if row["raw_total"] < 1.0)
        lines.append(f"Under 1.0000 before fees: {raw} of {len(priced)} snapshots")
    lines.append(f"Arbitrage snapshots after fees: {len(arbs)} of {len(priced)}"
                 + (f" ({_pct(len(arbs) / len(priced))})" if priced else ""))
    if not arbs:
        return "\n".join(lines)

    checked = [row for row in arbs if row["confirmed"] is not None]
    if checked:
        held = [row for row in checked if row["confirmed"]]
        lines.append(f"  still there when both books were read again: {len(held)} of {len(checked)}")
    suspect = [row for row in arbs if row["roi"] > config.SUSPECT_ROI]
    plausible = [row for row in arbs if row["roi"] <= config.SUSPECT_ROI]
    lines.append(f"  flagged as likely mismatch or stale quote (return above "
                 f"{_pct(config.SUSPECT_ROI)}): {len(suspect)}")
    if plausible:
        rois = [row["roi"] for row in plausible]
        profits = [row["profit"] for row in plausible]
        live = sum(1 for row in plausible
                   if row["hours_to_start"] is not None and row["hours_to_start"] < 0)
        lines += [
            f"  plausible: {len(plausible)} snapshots across "
            f"{len({row['event_key'] for row in plausible})} events",
            f"  return at best prices: median {_pct(median(rois))}, max {_pct(max(rois))}",
            f"  profit available in the book per snapshot: median ${median(profits):.2f}, "
            f"max ${max(profits):.2f}",
            f"  after the scheduled start: {live}, before: {len(plausible) - live}",
        ]
        pairs = Counter("+".join(sorted({row["venue_a"], row["venue_b"]})) for row in plausible)
        lines.append("  venue pairs: " + ", ".join(f"{k} {v}" for k, v in pairs.most_common()))

    for plan, sites in (("main", config.PAPER_SITES), ("wider", config.WIDER_SITES)):
        found = gaps.measured(conn, plan)
        lines.append(f"Taking each gap once with unlimited money on {', '.join(sorted(sites))}: "
                     f"${found.weekly_usd:.2f} a week from {len(found.gaps)} matches in {found.days:.0f} days")

    spans = [e for e in episodes(conn) if e["peak_roi"] <= config.SUSPECT_ROI]
    if spans:
        single = sum(1 for e in spans if e["scans"] == 1)
        longer = [e["seconds"] for e in spans if e["scans"] > 1]
        lines.append(f"Episodes: {len(spans)} ({single} seen in one scan only"
                     + (f"; the rest lasted a median {median(longer) / 60:.1f} min" if longer else "")
                     + ")")
        lines.append("Largest by profit available:")
        for e in sorted(spans, key=lambda e: e["peak_profit"], reverse=True)[:10]:
            lines.append(
                f"  {e['title'][:44]:<44} {_pct(e['peak_roi']):>7}  ${e['peak_profit']:>8.2f}  "
                f"{e['scans']:>3} scans  {'live' if e['live'] else 'pre '}  {','.join(sorted(e['venues']))}")
    return "\n".join(lines)
