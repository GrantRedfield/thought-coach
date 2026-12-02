"""Which way of thinking works for you: the numbers behind the Thinking Profile's deep dive.

Two units are kept apart throughout. A *decision* is one recorded move with arrows, put in the corner it was made in
(wide or not, their idea first or yours): the same definition the style map uses, built from what was recorded and
never from how the move turned out. A *game* has a style of its own, from its decisions together, and a result.

Decisions from one game are not independent, so every interval and every "how sure" here comes from resampling whole
games (a game-level bootstrap), not moves. Small samples say so instead of producing a number: see `evidence`.
"""

from __future__ import annotations

import random

from . import metrics, style

CORNERS = ("gu", "sv", "hu", "cr")
NAME = {v[1]: v[0] for v in style.STYLES.values()}
MIN_DEC, MIN_GAMES = 20, 4  # decisions and games on each side before two groups are compared at all
SOLID_DEC, SOLID_GAMES = 60, 8  # ...and before a difference can be called well supported
PROMISING, SOLID = 0.85, 0.95  # share of resampled sets of games in which the difference keeps its direction
NAMED = 0.90  # stricter when one of many contexts is singled out (many comparisons are being looked at)
SLIP = metrics.HEAVY  # a heavy loss, for "the moves after one"
AFTER = 3
STATES = {"insufficient": "Insufficient evidence", "early": "Early observation", "promising": "Promising pattern",
          "well": "Well-supported pattern"}
BOOT = 800


def _outcome(game: dict) -> str | None:
    res, mine = game.get("result"), game.get("my_color") == "white"
    if res == "1/2-1/2":
        return "draw"
    if res not in ("1-0", "0-1"):
        return None
    return "won" if (res == "1-0") == mine else "lost"


def decisions(games: list[dict]) -> list[dict]:
    """Every recorded decision that can be placed in a corner, with what is known about its situation."""
    out = []
    for g in games:
        rep = g["report"]
        th = rep.get("thresholds") or {}
        tt, margin = th.get("time_trouble", 30), th.get("margin", 0.05)
        engine = {m["ply"]: m for m in (g.get("analysis") or {}).get("moves", [])}
        result, since = _outcome(rep["game"]), 99
        for m in rep.get("moves", []):
            slipped = (m.get("wp_loss") or 0) >= SLIP
            o = m.get("order")
            if o and not m.get("skipped") and o.get("threat_first") is not None:
                cands = [c["wp"] for c in (engine.get(m["ply"], {}).get("candidates") or []) if c.get("wp") is not None]
                clock = m.get("clock_before")
                out.append({
                    "game": g["id"], "ply": m["ply"], "label": f"{m['move_number']}{'.' if m['ply'] % 2 else '...'} {m['move_san']}",
                    "corner": style.CORNER_OF[(o["ideas"] >= 3, bool(o["threat_first"]))],
                    "wide": o["ideas"] >= 3, "their": bool(o["threat_first"]), "costly": bool(m.get("mistake")),
                    "loss": float(m.get("wp_loss") or 0), "wp": m.get("wp_before"), "move": m["move_number"],
                    "pressed": clock is not None and clock < tt,
                    "viable": sum(w >= max(cands) - margin for w in cands) if cands else None,
                    "time": m.get("own_time_s") if m.get("own_time_s") is not None else m.get("time_spent_pgn"),
                    "rejected": m.get("gap") == "wrongly_rejected", "found": bool((m.get("q4") or {}).get("found")),
                    "after_slip": since <= AFTER, "result": result,
                })
            since = 1 if slipped else since + 1
    return out


def calm(decs: list[dict]) -> list[dict]:
    """Outside time trouble: where how you chose to think, not the clock, shaped the decision."""
    return [d for d in decs if not d["pressed"]]


# ---------------------------------------------------------------- uncertainty: resample whole games


def _by_game(decs: list[dict]) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = {}
    for d in decs:
        by.setdefault(d["game"], []).append(d)
    return by


def _rate(rows: list[dict], key: str = "costly") -> float | None:
    return sum(bool(r[key]) for r in rows) / len(rows) if rows else None


def interval(decs: list[dict], test, key: str = "costly", seed: int = 7) -> tuple[float, float] | None:
    """The 80% interval for a rate among the decisions `test` picks, resampling games."""
    by = _by_game(decs)
    ids, rng, got = list(by), random.Random(seed), []
    if len(ids) < 2:
        return None
    # Each game's tally once (how many of its decisions the test picks, and how many of those went wrong): a resampled
    # set is then a sum of tallies, not a pass over every decision again. Same draws, same numbers; with hundreds of
    # games this is what kept a dashboard from taking a minute to build.
    tally = {}
    for g in ids:
        rows = [d for d in by[g] if test(d)]
        tally[g] = (sum(bool(r[key]) for r in rows), len(rows))
    for _ in range(BOOT):
        k = n = 0
        for g in (rng.choice(ids) for _ in ids):
            gk, gn = tally[g]
            k += gk
            n += gn
        if n:
            got.append(k / n)
    if len(got) < BOOT // 2:
        return None
    got.sort()
    return got[int(len(got) * 0.10)], got[int(len(got) * 0.90) - 1]


def lower(decs: list[dict], a, b, key: str = "costly", seed: int = 7) -> float | None:
    """How often, across resampled sets of games, group a's rate is below group b's."""
    by = _by_game(decs)
    ids, rng, wins, seen = list(by), random.Random(seed), 0, 0
    if len(ids) < 2:
        return None
    tally = {}  # per game, once: (wrong in a, in a, wrong in b, in b); see interval()
    for g in ids:
        ra_, rb_ = [d for d in by[g] if a(d)], [d for d in by[g] if b(d)]
        tally[g] = (sum(bool(r[key]) for r in ra_), len(ra_), sum(bool(r[key]) for r in rb_), len(rb_))
    for _ in range(BOOT):
        ka = na = kb = nb = 0
        for g in (rng.choice(ids) for _ in ids):
            t = tally[g]
            ka += t[0]
            na += t[1]
            kb += t[2]
            nb += t[3]
        if not na or not nb:
            continue
        seen += 1
        wins += ka / na < kb / nb
    return wins / seen if seen >= BOOT // 2 else None


def evidence(na: int, ga: int, nb: int, gb: int, p: float | None, named: bool = False) -> str:
    """How much a difference between two groups can carry: 'insufficient', 'early', 'promising' or 'well'."""
    if p is None or min(na, nb) < MIN_DEC or min(ga, gb) < MIN_GAMES:
        return "insufficient"
    sure = max(p, 1 - p)
    if sure >= SOLID and min(na, nb) >= SOLID_DEC and min(ga, gb) >= SOLID_GAMES:
        return "well"
    return "promising" if sure >= (NAMED if named else PROMISING) else "early"


def _cell(rows: list[dict]) -> dict:
    n = len(rows)
    return {"n": n, "games": len({r["game"] for r in rows}), "costly": sum(r["costly"] for r in rows),
            "rate": _rate(rows), "loss": sum(r["loss"] for r in rows) / n if n else None,
            "rejected": sum(r["rejected"] for r in rows), "found": sum(r["found"] for r in rows),
            "time": (sum(t for t in (r["time"] for r in rows) if t is not None)
                     / max(1, sum(r["time"] is not None for r in rows))) if n else None}


# ---------------------------------------------------------------- decision level


def by_decision(decs: list[dict]) -> dict:
    """Each corner's decisions against all the others: how often they went wrong, with an interval and how far the
    difference can be trusted. The corner with the lowest rate is `best` only when the evidence is at least promising."""
    rows = calm(decs)
    out = {"all": _cell(rows), "corners": {}, "best": None, "examined": 0}
    for k in CORNERS:
        mine, rest = [d for d in rows if d["corner"] == k], [d for d in rows if d["corner"] != k]
        c, r = _cell(mine), _cell(rest)
        p = lower(rows, lambda d, k=k: d["corner"] == k, lambda d, k=k: d["corner"] != k) if mine and rest else None
        c.update(ci=interval(rows, lambda d, k=k: d["corner"] == k) if c["n"] >= MIN_DEC else None, p=p,
                 state=evidence(c["n"], c["games"], r["n"], r["games"], p, named=True), rest=r,
                 moves=sorted(mine, key=lambda d: -d["loss"])[:6])
        out["corners"][k] = c
        out["examined"] += p is not None
    ok = [k for k in CORNERS if out["corners"][k]["state"] in ("promising", "well") and out["corners"][k]["p"] > 0.5]
    if ok:
        out["best"] = min(ok, key=lambda k: out["corners"][k]["rate"])
    return out


# ---------------------------------------------------------------- game level


def expected(elo, opp) -> float | None:
    """The score a rating difference predicts (the Elo curve)."""
    try:
        return 1 / (1 + 10 ** ((float(opp) - float(elo)) / 400))
    except (TypeError, ValueError):
        return None


def game_style(report: dict) -> str | None:
    """The corner a whole game sits in, when it has enough recorded decisions on both axes."""
    c = style.counts(report)
    if any(c[ax][1] < style.MIN_GAME for ax in style.AXES):
        return None
    rate = {ax: c[ax][0] / c[ax][1] for ax in style.AXES}
    return style.corner(rate["breadth"], rate["their_first"])[1]


def by_game(games: list[dict], rows: list[dict]) -> dict:
    """Results by the style each game was played in. A raw win rate says little without who the opponents were, so
    each style also gets the score the ratings predicted and the gap to it."""
    row = {r["id"]: r for r in rows}
    out = {k: [] for k in CORNERS}
    for g in games:
        k, r = game_style(g["report"]), row.get(g["id"])
        if k and r and r.get("outcome"):
            out[k].append(r)
    table = {}
    for k, rs in out.items():
        n = len(rs)
        w, d = sum(r["outcome"] == "won" for r in rs), sum(r["outcome"] == "draw" for r in rs)
        exp = [e for e in (expected(r.get("elo"), r.get("opp_elo")) for r in rs) if e is not None]
        acc = [r["acc"] for r in rs if r.get("acc") is not None]
        opp = [int(r["opp_elo"]) for r in rs if str(r.get("opp_elo") or "").isdigit()]
        score = (w + d / 2) / n if n else None
        table[k] = {"games": n, "won": w, "drawn": d, "lost": n - w - d, "score": score,
                    "expected": sum(exp) / len(exp) if len(exp) == n and n else None,
                    "acc": sum(acc) / len(acc) if acc else None, "opp": round(sum(opp) / len(opp)) if opp else None,
                    "costly": sum(r.get("costly", 0) for r in rs) / n if n else None, "ids": [r["id"] for r in rs],
                    "state": "insufficient" if n < 5 else "early"}  # results by style need far more games than this
    placed = sum(t["games"] for t in table.values())
    return {"styles": table, "placed": placed, "games": len(games)}


# ---------------------------------------------------------------- wins, draws and losses


def by_result(decs: list[dict]) -> dict:
    """How you thought in the games you won, drew and lost: only decisions made while the position was still in the
    balance (30% to 70%), so the comparison isn't just "I think differently once I'm winning"."""
    rows = [d for d in calm(decs) if d["wp"] is not None and 0.30 <= d["wp"] <= 0.70]
    out = {}
    for res in ("won", "draw", "lost"):
        mine = [d for d in rows if d["result"] == res]
        n = len(mine)
        out[res] = {"n": n, "games": len({d["game"] for d in mine}),
                    "wide": _rate(mine, "wide"), "their": _rate(mine, "their"), "rejected": _rate(mine, "rejected"),
                    "costly": _rate(mine, "costly")}
    a, b = out["won"], out["lost"]
    out["p"] = {key: lower(rows, lambda d: d["result"] == "lost", lambda d: d["result"] == "won", key)
                for key in ("wide", "their")} if a["n"] and b["n"] else {}
    out["state"] = {key: evidence(a["n"], a["games"], b["n"], b["games"], p) for key, p in out["p"].items()}
    return out


# ---------------------------------------------------------------- situations


CONTEXTS = [
    ("opening", f"The opening (to move {metrics.OPENING_END})", lambda d: d["move"] <= metrics.OPENING_END),
    ("middle", f"The middlegame (moves {metrics.OPENING_END + 1} to {metrics.MIDDLE_END})",
     lambda d: metrics.OPENING_END < d["move"] <= metrics.MIDDLE_END),
    ("late", f"The late game (after move {metrics.MIDDLE_END})", lambda d: d["move"] > metrics.MIDDLE_END),
    ("ahead", "When you're ahead (65%+)", lambda d: d["wp"] is not None and d["wp"] > 0.65),
    ("level", "When it's level", lambda d: d["wp"] is not None and 0.35 <= d["wp"] <= 0.65),
    ("behind", "When you're behind (under 35%)", lambda d: d["wp"] is not None and d["wp"] < 0.35),
    ("one", "When only one move holds", lambda d: d["viable"] == 1),
    ("several", "When several moves are fine", lambda d: d["viable"] is not None and d["viable"] >= 2),
    ("slip", "Right after a costly decision", lambda d: d["after_slip"]),
]


def by_context(decs: list[dict]) -> list[dict]:
    """In each situation: how your decisions went, how you thought there, and, only where the evidence supports it,
    the corner that went wrong least. Most rows will say there isn't enough yet, and that is the honest answer."""
    rows, out = calm(decs), []
    for key, label, test in CONTEXTS:
        here = [d for d in rows if test(d)]
        cell = _cell(here)
        cell.update(key=key, label=label, wide=_rate(here, "wide"), their=_rate(here, "their"), best=None, state="insufficient")
        fit = {k: _cell([d for d in here if d["corner"] == k]) for k in CORNERS}
        fit = {k: c for k, c in fit.items() if c["n"] >= 15 and c["games"] >= 3}
        if len(fit) >= 2:
            k = min(fit, key=lambda c: fit[c]["rate"])
            rest = [d for d in here if d["corner"] != k]
            p = lower(here, lambda d, k=k: d["corner"] == k, lambda d, k=k: d["corner"] != k)
            cell["state"] = evidence(fit[k]["n"], fit[k]["games"], len(rest), len({d["game"] for d in rest}), p, named=True)
            if cell["state"] in ("promising", "well") and p and p > 0.5:
                cell["best"], cell["best_rate"], cell["best_n"] = k, fit[k]["rate"], fit[k]["n"]
        out.append(cell)
    return out


def under_clock(decs: list[dict]) -> dict:
    """How you think with the clock low, against the rest: the one place time trouble is the subject."""
    a, b = [d for d in decs if d["pressed"]], [d for d in decs if not d["pressed"]]
    return {"pressed": dict(_cell(a), wide=_rate(a, "wide"), their=_rate(a, "their")),
            "calm": dict(_cell(b), wide=_rate(b, "wide"), their=_rate(b, "their"))}


# ---------------------------------------------------------------- one or two things to try


def synthesis(prof: dict, dec: dict) -> dict | None:
    """The deep dive's conclusion: your usual corner, and (only if the evidence carries it) the corner whose decisions
    went wrong less often, as something to try rather than something proven."""
    if not all(prof.get(ax, {}).get("n") for ax in style.AXES):
        return None
    usual = style.corner(prof["breadth"]["mean"], prof["their_first"]["mean"])
    best = dec.get("best")
    if not best or best == usual[1]:
        return {"usual": usual[1], "best": None,
                "text": f"Your usual approach is {usual[0]}. So far no other way of thinking has clearly gone better for you: "
                        "there aren't enough comparable decisions to say."}
    c, al = dec["corners"][best], dec["all"]
    tries = {"gu": "In critical positions, name your opponent's most important idea first, then settle on one or two moves.",
             "sv": "In critical positions, name your opponent's idea first, then lay out three candidates before choosing.",
             "hu": "When the position is clear, back your first idea and check it once instead of widening the search.",
             "cr": "When nothing is forced, give yourself a third candidate before you commit."}
    return {"usual": usual[1], "best": best, "state": c["state"],
            "text": (f"Your usual approach is {usual[0]}, but your {NAME[best]}-like decisions have gone wrong less often: "
                     f"{c['costly']} of {c['n']} ({c['rate']:.0%}), against {c['rest']['costly']} of {c['rest']['n']} "
                     f"({c['rest']['rate']:.0%}) for your other decisions."),
            "try": tries[best]}
