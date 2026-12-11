"""Swindled: you were clearly winning and didn't win. Where the win went, and whether your swindled games share a shape.

For one game (gametype.py calls it "swindled"): the last time you were clearly winning, and the move after it that
gave most of it back: which move, how long you took over it, what the clocks said.

Across games: how many were swindled, how long the giving-back move took against your usual think in the same game,
how often you had less time than your opponent then, and which stretch of the game they fell in. No engine work: read
from the reviews.
"""

from __future__ import annotations

import statistics

from .fmt import pct
from .gametype import SWINDLE, classify

MIN_GAMES = 3  # swindled games before anything is said about them together


def giveback(analysis: dict, game: dict) -> dict | None:
    """The move that gave a won game back, or None when the game wasn't one you were swindled in."""
    kind = classify(analysis, game)
    if not kind or kind["kind"] != "swindled":
        return None
    ms = [m for m in sorted(analysis.get("moves", []), key=lambda m: m["ply"])
          if not m.get("skipped") and m.get("wp_before") is not None and m.get("wp_loss") is not None]
    won = [i for i, m in enumerate(ms) if m["wp_before"] >= 1 - SWINDLE]
    if not won:
        return None
    peak = max(won, key=lambda i: (ms[i]["wp_before"], i))  # the best you stood (the later one, if it was reached twice)
    m = max(ms[won[0]:], key=lambda m: m["wp_loss"])        # the costliest move once you were clearly winning
    times = [float(x["time_spent"]) for x in ms if x.get("time_spent") is not None]
    return {"ply": m["ply"], "move_number": m["move_number"], "move_san": m["move_san"], "wp_before": m["wp_before"],
            "wp_after": m.get("wp_after"), "wp_loss": m["wp_loss"],
            "time": float(m["time_spent"]) if m.get("time_spent") is not None else None,
            "usual": statistics.median(times) if len(times) >= 6 else None,
            "clock": m.get("clock_before"), "opp_clock": m.get("opp_clock"),
            "peak": ms[peak]["wp_before"], "peak_move": ms[peak]["move_number"]}


def across(loaded: list[dict]) -> dict | None:
    """Your swindled games together, from profile.load's games; None when there are fewer than MIN_GAMES of them."""
    rows = [r for r in (giveback(g["analysis"], g["report"]["game"]) for g in loaded) if r]
    if len(rows) < MIN_GAMES:
        return None
    timed = [r for r in rows if r["time"] is not None and r["usual"] is not None]
    clocked = [r for r in rows if r["clock"] is not None and r["opp_clock"] is not None]
    nums = sorted(r["move_number"] for r in rows)
    return {"games": len(loaded), "n": len(rows),
            "time": statistics.median(r["time"] for r in timed) if timed else None,
            "usual": statistics.median(r["usual"] for r in timed) if timed else None,
            "timed": len(timed), "fast": sum(r["time"] < r["usual"] for r in timed),
            "clocked": len(clocked), "behind": sum(r["clock"] < r["opp_clock"] for r in clocked),
            "from": nums[0], "to": nums[-1], "middle": statistics.median(nums)}


def sentence(s: dict) -> str:
    """'In 6 of your 30 games you were clearly winning and didn't win. ...' Counts only, nothing inferred from them."""
    out = f"In {s['n']} of your {s['games']} games you were clearly winning ({pct(1 - SWINDLE)} or better) and didn't win."
    if s["timed"] >= MIN_GAMES:
        out += (f" The move that gave it back took {s['time']:.0f} s in the typical one, against a usual think of "
                f"{s['usual']:.0f} s in those games; it was quicker than your usual in {s['fast']} of {s['timed']}.")
    if s["clocked"] >= MIN_GAMES:
        out += f" You had less time than your opponent in {s['behind']} of {s['clocked']}."
    out += (f" They fell between moves {s['from']} and {s['to']}." if s["from"] != s["to"] else f" Each fell on move {s['from']}.")
    return out
