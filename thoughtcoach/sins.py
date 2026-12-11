"""The seven sins: signs, in one game and across games, of the seven ways a chess player goes wrong that Jonathan
Rowson names in his book The Seven Deadly Chess Sins (Thinking, Blinking, Wanting, Materialism, Egoism, Perfectionism,
Looseness). Only the seven names are his. What counts as a sign of each is this module's own reading of what a review
already holds: the engine's verdict on each move, the clock, and the arrows and words recorded on it. No engine work
and no AI call.

Every sign is a counted fact about a move ("86 s, 4 times your usual, and it cost 12%"), never a claim about what was
going on in your head: a sin is named from the record, and a sin that needs your voice isn't looked for without it.

  thinking       a long think that ended in a costly move; or a good first idea, left for a costly one
  blinking       the moment that mattered, played at your usual speed or faster; a chance handed over, not taken
  wanting        sure of the result out loud, then a costly move; or the game given up out loud with real chances left
  materialism    material taken at a cost; or the engine's best gave material up and the move played kept it
  egoism         a costly move with your own ideas recorded and none of theirs
  perfectionism  long thinks where several moves were about as good, and time trouble later
  looseness      a second costly move right after the first; or a drift, small losses in a row
"""

from __future__ import annotations

import re
import statistics

import chess

from .fmt import pct

ORDER = ("thinking", "blinking", "wanting", "materialism", "egoism", "perfectionism", "looseness")
# What the reader sees: plain words, never "sin" (the keys keep the book's names, for the code only).
NAME = {"thinking": "Overthinking", "blinking": "Missing the key moment", "wanting": "Playing the result",
        "materialism": "Material first", "egoism": "Forgetting their ideas", "perfectionism": "Hunting the perfect move",
        "looseness": "Slips in a row"}
MEANS = {"thinking": "thinking that got in the way of the move",
         "blinking": "the moment that mattered went by",
         "wanting": "the result on your mind instead of the position",
         "materialism": "material counted for more than the position",
         "egoism": "your own ideas, without theirs",
         "perfectionism": "the best move sought where a good one would do",
         "looseness": "the thread lost: one slip followed by another"}
TRY = {"thinking": "When a first idea checks out, play it: a longer look is for the moves that don't.",
       "blinking": "When the position changes sharply (a capture, a check, a move you didn't expect), stop and look again before you answer.",
       "wanting": "When you catch yourself naming the result, ask what the position needs on this move.",
       "materialism": "Before taking, or before keeping, ask what the pieces will be doing afterwards.",
       "egoism": "Before each move, draw one arrow for what they want.",
       "perfectionism": "When two or three moves look about as good, pick one and keep the time for later.",
       "looseness": "After a slip, take one breath and look at the board as if the game began here."}

COSTLY = 0.05      # a move that cost this much win chance (the review's own mistake line)
BIG = 0.10         # a move that cost this much was a moment that mattered
LONG = 3.0         # a think this many times your usual in the game...
LONG_SHARE = 12    # ...and at least this share of the starting clock (50 s in a 10-minute game), is a long think
LONG_MIN = 15      # (never under this many seconds)
EASY_SHARE = 6     # perfectionism: long thinks on even choices added up to this share of the starting clock
CLOSE = 0.03       # candidates within this of the best were about as good
CLOSE_N = 3        # that many of them: the choice barely mattered
AHEAD = 0.75       # "sure of the result" is only read at this win chance or better
HANDED = 0.15      # the opponent's move raised your win chance by this much: a chance handed over
AFTER = 3          # your own moves after a costly one, within which a second is "right after"
DRIFT_N, DRIFT_SUM, DRIFT_STEP = 5, 0.12, 0.02  # a drift: this many moves, losing this much, in steps at least this big
DRIFT_NET = 0.08   # ...and the win chance really was that much lower at the end of them
LOST, WON = 0.08, 0.90  # nothing is read once the game is gone, or from a move that left you still winning
MIN_GAMES = 5      # games before a sin is called yours
MIN_WITH = 3       # ...and it has to show in at least this many of them
VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}
# Words about the result itself, not about a move ("a good square", "better for me" and "winning a pawn" are not these)
RESULT_TALK = re.compile(r"\b(winning(?! (a|an|the|all|back|some|two|his|her|their|my|it|this|that|material|pawns?|pieces?)\b)|(i'?m|i am|this is|it'?s|that'?s|just|completely|totally) won|crushing|game over|"
                         r"up (a|an|the|two|three) (clean |whole |full )?(pawns?|piece|pieces|knight|bishop|rook|queen|exchange)|"
                         r"(should|going to|gonna|can|could|might as well) resign|should (win|be winning|be won|be easy)|easy win|"
                         r"matter of technique|can'?t lose|no way to lose)\b", re.I)
GAVE_UP_MAX = 0.70  # "given up" is only read below this win chance (above it, "resign" is said of the opponent)
LONG_COST = BIG    # a long think counts when the move after it cost this much (at 5% it showed in a quarter of master games)
SECOND = BIG       # the second slip of two cost at least this much too (two small ones in a row happen by chance)
MIN_BASE = 180     # a starting clock under this many seconds is not read (blitz, or a clock misrecorded)
MOVE_NO = re.compile(r"\d+\.+\s*")


def _label(ply: int, san: str) -> str:
    return f"{(ply + 1) // 2}{'.' if ply % 2 else '...'} {san}"


def _base(tc: str | None) -> float | None:
    """The starting clock in seconds, from '600+0'."""
    m = re.match(r"(\d+)\+(\d+)$", tc or "")
    return float(m.group(1)) if m and float(m.group(1)) >= MIN_BASE else None


def _secs(t: float) -> str:
    return "at once" if t < 1 else f"in {t:.0f} s"


def _balance(b: chess.Board, me: chess.Color) -> int:
    return sum(v * (len(b.pieces(p, me)) - len(b.pieces(p, not me))) for p, v in VALUE.items())


def _balances(fen: str, line: str | None, me: chess.Color) -> list[int] | None:
    """Your material balance against now, after each of the opponent's replies along an engine line (so a trade is
    finished before it is counted); None if the line can't be read."""
    try:
        b = chess.Board(fen)
        now, out = _balance(b, me), []
        for k, san in enumerate(MOVE_NO.sub(" ", line or "").split(), 1):
            b.push_san(san)
            if k % 2 == 0:
                out.append(_balance(b, me) - now)
        return out or None
    except (ValueError, AssertionError):
        return None


def _rows(report: dict, analysis: dict) -> list[dict]:
    """Your reviewed moves in order, the review's record and the engine's joined."""
    recs = {r["ply"]: r for r in analysis.get("moves", [])}
    tone = {r["ply"]: r for r in (report.get("tone") or {}).get("moves", [])}
    out = []
    for m in sorted(report.get("moves", []), key=lambda m: m["ply"]):
        r = recs.get(m["ply"])
        if m.get("skipped") or not r or m.get("wp_before") is None or m.get("wp_loss") is None:
            continue
        t = r.get("time_spent")
        out.append({"m": m, "r": r, "ply": m["ply"], "label": _label(m["ply"], m["move_san"]), "loss": m["wp_loss"],
                    "before": m["wp_before"], "after": m.get("wp_after") if m.get("wp_after") is not None else m["wp_before"] - m["wp_loss"],
                    "t": float(t) if t is not None else None, "clock": m.get("clock_before"), "tone": tone.get(m["ply"])})
    return out


def _hit(sin: str, row: dict, weight: float, text: str) -> dict:
    return {"sin": sin, "ply": row["ply"], "move_number": row["m"]["move_number"], "label": row["label"],
            "weight": round(weight, 3), "text": text}


def _went(row: dict) -> str:
    return f"{pct(row['before'])} → {pct(row['after'])}"


def game(report: dict, analysis: dict) -> dict:
    """The signs of each sin in one game: {"found": {sin: [hits]}, "top": sin or None, "voice": bool, "n": hits}."""
    rows = _rows(report, analysis)
    me = chess.WHITE if report["game"]["my_color"] == "white" else chess.BLACK
    tt = report.get("thresholds", {}).get("time_trouble", 30)
    times = [x["t"] for x in rows if x["t"] is not None]
    usual = statistics.median(times) if len(times) >= 6 else None
    voice = report.get("voice") != "off" and any((x["tone"] or {}).get("quote") for x in rows)
    live = lambda x: x["before"] > LOST and x["after"] < WON  # noqa: E731
    in_tt = lambda x: x["clock"] is not None and x["clock"] < tt  # noqa: E731
    base = _base(report["game"].get("time_control"))
    long_s = max(LONG_MIN, base / LONG_SHARE) if base else 2 * LONG_MIN
    long_ = lambda x: usual and x["t"] is not None and x["t"] >= max(LONG * usual, long_s)  # noqa: E731
    hits: list[dict] = []
    runs: set[int] = set()  # the slips a looseness sign already starts from

    for i, x in enumerate(rows):
        m, r, loss = x["m"], x["r"], x["loss"]
        costly = loss >= COSTLY and live(x)
        # Thinking
        first = (m.get("order") or {}).get("first")
        first_c = next((c for c in m.get("drawn_candidates", []) if c.get("move_san") == first and c.get("legal")), None)
        if costly and loss >= LONG_COST and not in_tt(x) and long_(x):
            hits.append(_hit("thinking", x, loss, f"{x['label']}: a {x['t']:.0f} s think (your usual in this game: "
                                                  f"{usual:.0f} s), and the move cost win chance ({_went(x)})."))
        elif (costly and not in_tt(x) and first_c and not first_c.get("played") and first_c.get("loss") is not None
              and first_c["loss"] <= CLOSE and ((m.get("order") or {}).get("ideas") or 0) >= 2):
            hits.append(_hit("thinking", x, loss, f"{x['label']}: your first arrow was {first}, a good move; the move you "
                                                  f"played after looking at others cost win chance ({_went(x)})."))
        # Blinking
        cands = r.get("candidates") or []
        only = len(cands) == 1 and not r.get("candidates_may_be_truncated") and cands[0].get("move_san") != m["move_san"]
        handed = i > 0 and x["before"] - rows[i - 1]["after"] >= HANDED
        if loss >= BIG and live(x) and not in_tt(x) and usual and x["t"] is not None and x["t"] <= usual and (only or handed):
            hits.append(_hit("blinking", x, loss, (f"{x['label']}: their move had just handed you a chance (your win chance "
                                                   f"rose to {pct(x['before'])}), and the answer came {_secs(x['t'])} ({_went(x)})."
                                                   if handed else
                                                   f"{x['label']}: only one move held the position here ({m.get('best_move_san')}), and "
                                                   f"yours came {_secs(x['t'])}, no slower than your usual {usual:.0f} s ({_went(x)}).")))
        # Wanting: only from your voice
        if costly and x["before"] >= AHEAD:
            # the words shown are the ones that named the result (not another line said on the same move)
            said = next((t for y in reversed(rows[max(0, i - 2):i + 1]) if y["tone"] and y["tone"].get("mood") == "upbeat"
                         for t in [y["tone"].get("quote") or ""] + list(y["tone"].get("phrases") or []) if RESULT_TALK.search(t)), None)
            if said:
                hits.append(_hit("wanting", x, loss, f"{x['label']}: at {pct(x['before'])} you sounded sure of the result "
                                                      f"(“{said}”), and this move gave some of it back ({_went(x)})."))
        # Materialism
        if costly and not in_tt(x):
            mine = _balances(m["fen"], r.get("played_line_san"), me)
            cands = r.get("candidates") or []
            best_san = cands[0].get("move_san") if cands else None
            best = _balances(m["fen"], cands[0].get("line_san"), me) if best_san and best_san != m["move_san"] else None
            n = min(len(mine), len(best)) if mine and best else 0  # compared at the same depth
            if n and "x" in m["move_san"] and "x" not in best_san and mine[n - 1] >= 1 and best[n - 1] <= 0:
                hits.append(_hit("materialism", x, loss, f"{x['label']} took material and cost win chance ({_went(x)}); the "
                                                          f"engine's best, {best_san}, took nothing."))
            elif n and len(best) >= 3 and all(v <= -1 for v in best) and all(v >= 0 for v in mine[:n]):
                hits.append(_hit("materialism", x, loss, f"{x['label']} kept the material and cost win chance ({_went(x)}); the "
                                                          f"engine's best, {best_san}, gave material up and stayed down in its line."))
        # Egoism
        order = m.get("order") or {}
        own = [c for c in m.get("drawn_candidates", []) if c.get("legal")]
        if (costly and not in_tt(x) and own and not order.get("theirs") and not m.get("drawn_opponent_ideas")
                and not (m.get("reply") or {}).get("recorded") and m.get("gap") == "opponent_idea"):
            reply = (m.get("reply") or {}).get("san")
            hits.append(_hit("egoism", x, loss, f"{x['label']}: {len(own)} {'idea' if len(own) == 1 else 'ideas'} of your own "
                                                 f"in your recorded thinking and none of theirs"
                                                 + (f"; the reply was {reply}" if reply else "") + f" ({_went(x)})."))
        # Looseness: a second costly move right after a bigger one
        if costly and loss >= SECOND:
            prev = next((y for y in reversed(rows[max(0, i - AFTER):i]) if y["loss"] >= BIG and live(y)), None)
            # one sign per run of slips: not a third move after the same slip, nor a slip that was itself the second
            chained = prev and (prev["ply"] in runs or any(h["sin"] == "looseness" and h["ply"] == prev["ply"] for h in hits))
            if prev and not chained:
                runs.add(prev["ply"])
                gap = (x["ply"] - prev["ply"]) // 2
                hits.append(_hit("looseness", x, loss, f"{x['label']} cost win chance ({_went(x)}) {gap} "
                                                        f"{'move' if gap == 1 else 'moves'} after {prev['label']} did."))

    # Looseness: a drift (no one big move, a run of small ones)
    i = 0
    while i + DRIFT_N <= len(rows):
        win = rows[i:i + DRIFT_N]
        steps = [y for y in win if y["loss"] >= DRIFT_STEP]
        if (win[0]["loss"] >= DRIFT_STEP and win[0]["before"] >= 0.35 and all(y["loss"] < BIG for y in win) and len(steps) >= 3
                and sum(y["loss"] for y in win) >= DRIFT_SUM and win[0]["before"] - win[-1]["after"] >= DRIFT_NET
                and not any(h["sin"] == "looseness" and win[0]["ply"] <= h["ply"] <= win[-1]["ply"] for h in hits)):
            hits.append(_hit("looseness", steps[0], sum(y["loss"] for y in win),
                             f"From {win[0]['label']} to {win[-1]['label']}: no single big mistake, {len(steps)} small ones "
                             f"in {DRIFT_N} moves ({pct(win[0]['before'])} → {pct(win[-1]['after'])})."))
            i += DRIFT_N
        else:
            i += 1

    # Perfectionism: long thinks where the choice barely mattered, and time trouble later
    easy = []
    for x in rows:
        cands = x["r"].get("candidates") or []
        if long_(x) and not in_tt(x) and cands and sum(c["wp"] >= cands[0]["wp"] - CLOSE for c in cands if c.get("wp") is not None) >= CLOSE_N:
            easy.append(x)
    if easy:
        late = [y for y in rows if in_tt(y) and y["ply"] > easy[0]["ply"]]
        bad = [y for y in late if y["loss"] >= COSTLY and live(y)]
        spent = sum(x["t"] for x in easy)
        if bad and base and spent >= base / EASY_SHARE:  # the time was missed: a costly move with the clock nearly gone
            top = max(easy, key=lambda x: x["t"])
            hits.append(_hit("perfectionism", top, max([y["loss"] for y in bad] + [COSTLY]),
                             f"{spent:.0f} s went on {len(easy)} {'move' if len(easy) == 1 else 'moves'} where three or more "
                             f"moves were about as good (the longest, {top['label']}, {top['t']:.0f} s); later {len(late)} "
                             f"of your moves {'was' if len(late) == 1 else 'were'} played with under {tt:.0f} s left"
                             f", {len(bad)} of them costing win chance."))

    # Wanting: the game given up out loud with real chances left (psych.py's reading, already in the review)
    by_ply = {x["ply"]: x for x in rows}
    for ins in report.get("insights") or []:
        if ins.get("kind") == "gave_up":
            x = by_ply.get(ins.get("ply")) or by_ply.get((ins.get("ply") or 0) + 1) or (rows[-1] if rows else None)
            if x:
                nxt = rows[rows.index(x):rows.index(x) + AFTER]  # what the next moves gave away, as every other sign is weighed
                drop = x["before"] - nxt[-1]["after"]
                if x["before"] <= GAVE_UP_MAX and drop >= COSTLY:  # (said while winning, or with nothing lost after: not a sign)
                    hits.append(_hit("wanting", x, drop, ins.get("body") or ""))

    found = {k: sorted([h for h in hits if h["sin"] == k], key=lambda h: -h["weight"]) for k in ORDER}
    total = {k: sum(h["weight"] for h in v) for k, v in found.items()}
    top = max(ORDER, key=lambda k: total[k]) if hits else None
    return {"found": found, "top": top, "voice": voice, "n": len(hits)}


def across(loaded: list[dict]) -> dict | None:
    """Your games together (profile.load's): in how many each sin showed. None with fewer than MIN_GAMES games."""
    if len(loaded) < MIN_GAMES:
        return None
    tally = {k: {"games": 0, "hits": 0} for k in ORDER}
    voiced = 0
    for g in loaded:
        s = game(g["report"], g["analysis"])
        voiced += s["voice"]
        for k in ORDER:
            tally[k]["games"] += bool(s["found"][k])
            tally[k]["hits"] += len(s["found"][k])
    top = max(ORDER, key=lambda k: (tally[k]["games"], tally[k]["hits"]))
    second = sorted((tally[k]["games"] for k in ORDER), reverse=True)[1]
    clear = tally[top]["games"] >= MIN_WITH and tally[top]["games"] > second
    return {"games": len(loaded), "voiced": voiced, "tally": tally, "top": top if clear else None}


def sentence(a: dict) -> str:
    """'Across your 25 games, "Missing the key moment" (...) showed in 14, more than any other.' Counts only."""
    if not a.get("top"):
        return f"Across your {a['games']} games none of these shows clearly more often than the others."
    t = a["tally"][a["top"]]
    return (f"Across your {a['games']} games, “{NAME[a['top']]}” ({MEANS[a['top']]}) showed in {t['games']}, "
            f"more than any other.")
