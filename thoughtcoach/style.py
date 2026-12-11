"""Thinking style (beta): where your recorded thinking sits on the two axes that held up in the research, and how
one game compared with your usual.

  breadth      decisions where you drew 4+ different legal arrows, your moves and theirs together (Explorer <-> Focused)
  their_first  passes that started with their idea (every pass)            (Their move first <-> Your move first)

Measured from the order of your arrows (gaps.move_order), on moves outside time trouble. Both were very stable
from game to game in the masters' games (split-half reliability above 0.95); two other axes we tried were not, and
aren't used. A style is "established" only when your games put you clearly off the middle (an 80% interval that
excludes the reference centre) on enough moves; until then nothing is shown. This describes recorded behaviour,
not personality, and no end of an axis is better.
"""

from __future__ import annotations

import math
import re

from . import gaps

# reference centres from the masters' games (the average of the players, each counted once), used as a sceptical prior worth PRIOR_N moves
# breadth: six players, each counted once, 4+ arrows rule (3 December 2026). their_first: seven players, each counted
# once, every pass counted (gaps.starts; 11 December 2026: it was 0.52 when only a decision's first arrow counted).
CENTRE = {"breadth": 0.38, "their_first": 0.42}
PRIOR_N = 20
MIN_MOVES, MIN_GAMES = 60, 5  # before a style can be established on an axis
MIN_GAME = 6  # moves in one game before it's compared with your usual
AXES = {
    "breadth": ("How wide you look", "Explorer", "Focused", "decisions with 4+ arrows drawn, your moves and theirs"),
    "their_first": ("Where you start", "Their move first", "Your move first", "of your looks started with their idea, not a move of your own"),
}


# The four corners of the map, split at the masters' centre: (wider than centre?, their idea first more than centre?).
# Each: name, key, tagline, what it looks like, natural strength, what to watch for. Behaviour, not ability: no corner
# is better, and the "watch for" lines are chess sense, not research findings.
STYLES = {
    (True, True): ("Surveyor", "sv", "Wide · starts with their idea",
                   "You check what your opponent wants first, then lay out several moves, theirs and yours, before choosing.",
                   "Few threats slip past, and you rarely settle for the first idea that looks good.",
                   "Time. Covering both sides on most moves costs minutes, and long games can end in time trouble."),
    (True, False): ("Creator", "cr", "Wide · starts with your own moves",
                    "Your first arrows are your own ideas, and you lay out several moves, yours and theirs, before settling.",
                    "Lots of options, so you're likelier to find the unusual or strongest plan.",
                    "Checking their reply late, or only for the move you've already fallen for."),
    (False, True): ("Guardian", "gu", "Narrow · starts with their idea",
                    "You check their threat first, then decide with only a few arrows on the board.",
                    "Safe and efficient: you don't spend time on options you don't need.",
                    "Settling for safe when a stronger move was there: answering the threat can become the whole plan."),
    (False, False): ("Hunter", "hu", "Narrow · starts with your own moves",
                     "You see your move and go: few alternatives, and their idea checked later or not at all.",
                     "Fast and decisive, with a clear sense of direction. Good when time is short.",
                     "The threat you didn't look at, and the second candidate that was better."),
}


def corner(breadth: float, their_first: float) -> tuple:
    return STYLES[(breadth > CENTRE["breadth"], their_first > CENTRE["their_first"])]


def place(prof: dict | None, report: dict) -> dict | None:
    """Everything the style map needs: your usual (with its 80% interval) and this game on both axes, and the corner
    each falls in. None when the game isn't compared (no established style, blitz, too few moves)."""
    if not compare(prof, report):
        return None
    this = counts(report)
    usual = {ax: {k: prof[ax][k] for k in ("mean", "lo", "hi", "label")} for ax in AXES}
    game = {ax: {"k": this[ax][0], "n": this[ax][1], "rate": round(this[ax][0] / this[ax][1], 3)}
            for ax in AXES if this[ax][1] >= MIN_GAME}
    u_corner = corner(usual["breadth"]["mean"], usual["their_first"]["mean"])
    g_corner = corner(game["breadth"]["rate"], game["their_first"]["rate"]) if len(game) == 2 else None
    same = len(game) == 2 and all(abs(game[ax]["rate"] - usual[ax]["mean"]) < 0.15 for ax in AXES)
    return {"usual": usual, "game": game, "usual_style": u_corner[0], "game_style": g_corner[0] if g_corner else None,
            "established": all(usual[ax]["label"] for ax in AXES), "same": same, "centre": CENTRE,
            "games": max(prof[ax]["games"] for ax in AXES)}


# Tempo: the share of your decisions made in under QUICK_S seconds. Among seven strong players (6,300 decisions with
# recorded candidates, December 2026) it is a steady habit: one half of a player's games predicts the other at r = 0.90,
# and 0.73 with ten games a side. It goes against breadth across players (r = -0.70 with the old 3+ own candidates count,
# -0.92 with the 4+ arrows count on six players: those who decide fast draw less), so it is a strip beside your style, not a third axis of the map. It measures speed and says nothing more.
QUICK_S = 10
TEMPO_CENTRE = 0.34            # the masters' average, each counted once
TEMPO_RANGE = (0.22, 0.42)     # lowest to highest of the six (recounted 3 December 2026)
TEMPO = ("Quick", "Deliberate")
# The two ends of the depth strip (depth.py): "Calculating" when you take your candidates further than strong players
# typically do (their reply, your next move), "Intuitive" when you mostly judge a candidate by its first move. A strip
# on the fingerprint, never part of the style's name: across players it goes with breadth (r = 0.92 old count; 0.97 with 4+ arrows), so in the name it
# would repeat what the style already says.
DEPTH_WORDS = ("Calculating", "Intuitive")


def tempo_counts(report: dict) -> tuple[int, int]:
    """(decisions made in under QUICK_S seconds, decisions timed) for one game: recorded decisions outside time trouble."""
    tt = (report.get("thresholds") or {}).get("time_trouble", 30)
    k = n = 0
    for m in report.get("moves", []):
        if not m.get("order") or m.get("skipped") or (m.get("clock_before") is not None and m["clock_before"] < tt):
            continue
        t = m.get("own_time_s") if m.get("own_time_s") is not None else m.get("time_spent_pgn")
        if t is None:
            continue
        k, n = k + (t < QUICK_S), n + 1
    return k, n


def modifier(prof: dict | None) -> str | None:
    """Your end of the depth strip, 'Calculating' or 'Intuitive', once it has clearly settled on one side of the
    masters' average, else None (also None for games reviewed before depth was recorded). Not used in the style's name."""
    return ((prof or {}).get("follow") or {}).get("label")


WIDE = 4  # a decision is "wide" with this many different legal arrows or more, your moves and theirs together
_FROM_TO = re.compile(r"^[a-h][1-8]-[a-h][1-8]$")


def arrows(m: dict) -> int:
    """How many different legal arrows one decision has: your candidate moves plus their moves. Reviews made before
    "theirs" was recorded are read from the move's list of their ideas (an arrow, not only said, and a legal move)."""
    o = m.get("order") or {}
    theirs = o.get("theirs")
    if theirs is None:
        theirs = sum(1 for x in m.get("drawn_opponent_ideas") or []
                     if not x.endswith("(said)") and not _FROM_TO.match(x.split(" (")[0]))
    return (o.get("ideas") or 0) + theirs


def wide(m: dict) -> bool:
    return arrows(m) >= WIDE


def counts(report: dict) -> dict[str, tuple[int, int]]:
    """(k, n) per axis for one game."""
    tt = (report.get("thresholds") or {}).get("time_trouble", 30)
    ms = [m for m in report.get("moves", []) if m.get("order") and not m.get("skipped")
          and not (m.get("clock_before") is not None and m["clock_before"] < tt)]
    os_ = [m["order"] for m in ms]
    # Every pass counts (gaps.starts): the share of passes that started with their idea, over the decisions where you
    # drew both, given as "k of n decisions" so that the evidence behind it is still counted in decisions.
    t = [s for s in (gaps.starts(o) for o in os_) if s is not None]
    k, n = sum(s[0] for s in t), sum(s[1] for s in t)
    return {"breadth": (sum(wide(m) for m in ms), len(ms)),
            "their_first": (round(len(t) * k / n) if n else 0, len(t))}


def _posterior(k: int, n: int, centre: float) -> tuple[float, float, float]:
    a, b = centre * PRIOR_N + k, (1 - centre) * PRIOR_N + n - k
    mean = a / (a + b)
    sd = math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1)))
    return mean, mean - 1.2816 * sd, mean + 1.2816 * sd


def profile(games: list[dict]) -> dict[str, dict]:
    """Your style per axis from earlier games: {axis: {"mean", "lo", "hi", "n", "games", "label" or None}}."""
    out = {}
    for ax, (_, hi_name, lo_name, _) in AXES.items():
        per = [counts(g["report"])[ax] for g in games]
        k, n = sum(x[0] for x in per), sum(x[1] for x in per)
        used = sum(1 for x in per if x[1])
        mean, lo, hi = _posterior(k, n, CENTRE[ax])
        label = None
        if n >= MIN_MOVES and used >= MIN_GAMES:
            label = hi_name if lo > CENTRE[ax] else lo_name if hi < CENTRE[ax] else None
        out[ax] = {"mean": round(mean, 3), "lo": round(lo, 3), "hi": round(hi, 3), "n": n, "games": used, "label": label}
    # tempo: how often you decide quickly (a strip of its own; the word in front of your style comes from depth, below)
    per = [tempo_counts(g["report"]) for g in games]
    k, n = sum(x[0] for x in per), sum(x[1] for x in per)
    used = sum(1 for x in per if x[1])
    if n:
        mean, lo, hi = _posterior(k, n, TEMPO_CENTRE)
        label = None
        if n >= MIN_MOVES and used >= MIN_GAMES:
            label = TEMPO[0] if lo > TEMPO_CENTRE else TEMPO[1] if hi < TEMPO_CENTRE else None
        out["tempo"] = {"mean": round(mean, 3), "lo": round(lo, 3), "hi": round(hi, 3), "n": n, "games": used, "label": label}
    # follow-through: not an axis of the map (it goes with breadth across players), but a tendency of its own (depth.py)
    from . import depth

    per = [depth.counts(g["report"]) for g in games]
    k, n = sum(x[0] for x in per), sum(x[1] for x in per)
    used = sum(1 for x in per if x[1])
    if n:
        mean, lo, hi = _posterior(k, n, depth.CENTRE)
        label = None
        if n >= MIN_MOVES and used >= MIN_GAMES:
            label = DEPTH_WORDS[0] if lo > depth.CENTRE else DEPTH_WORDS[1] if hi < depth.CENTRE else None
        out["follow"] = {"mean": round(mean, 3), "lo": round(lo, 3), "hi": round(hi, 3), "n": n, "games": used, "label": label}
    return out


# ---------------------------------------------------------------- plans or moves
# What you point at: a square, a piece's route or a badly placed piece (strategic), or a specific move, yours or theirs
# (concrete). Tested on seven masters (1 December 2026): split-half 0.95, 0.84 with 10 games a side; r with breadth
# -0.24, with whose-idea-first +0.04, with the talk strip -0.18 (and about the same game to game inside each player).
# Speech names squares far more than arrows do (masters: 52% of spoken ideas, 34% of arrows), so the two are counted
# apart and each is compared with the masters' figure for the same medium; with both, they are averaged half and half.
# A strip only: seven players can't show it is independent enough to name a style by. Retest with more masters.
PLAN_KINDS = ("key_square", "route", "worst_piece")
PLAN_CENTRE = {"both": 0.433, "arrow": 0.338, "voice": 0.522}             # the masters' average, each counted once
PLAN_RANGE = {"both": (0.389, 0.484), "arrow": (0.321, 0.357), "voice": (0.45, 0.563)}   # the middle ones (ends left out)
PLANS = ("Plans", "Moves")
MIN_IDEAS = 60   # recorded ideas in a medium before it counts


def plans_of(thinking: dict | None) -> dict:
    """{"a": [strategic, all] among arrows, "v": the same among spoken ideas} for one game's recorded thinking."""
    out = {"a": [0, 0], "v": [0, 0]}
    for w in (thinking or {}).get("windows", []):
        for s in w.get("shapes", []):
            key = {"arrow": "a", "voice": "v"}.get(s.get("source"))
            if key and s.get("kind"):
                out[key][1] += 1
                out[key][0] += s["kind"] in PLAN_KINDS
    return out


def plans_file(path) -> dict:
    try:
        return plans_of(_json.loads(_Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {"a": [0, 0], "v": [0, 0]}


def plans_profile(games: list[dict]) -> dict | None:
    """Your usual on Moves <-> Plans. Arrows and words are each compared with the masters' figure for that medium;
    with enough of both they are averaged half and half, so talking a lot doesn't by itself read as strategic."""
    got = {}
    for key, name in (("a", "arrow"), ("v", "voice")):
        per = [(g.get("plans") or {}).get(key) or (0, 0) for g in games]
        k, n = sum(x[0] for x in per), sum(x[1] for x in per)
        used = sum(1 for x in per if x[1])
        if n >= MIN_IDEAS and used >= MIN_GAMES:
            got[name] = (*_posterior(k, n, PLAN_CENTRE[name]), n, used)
    if not got:
        return None
    basis = "both" if len(got) == 2 else next(iter(got))
    if basis == "both":
        (ma, la, ha, na, ga), (mv, lv, hv, nv, gv) = got["arrow"], got["voice"]
        mean = (ma + mv) / 2
        half = 0.5 * (((ha - la) / 2) ** 2 + ((hv - lv) / 2) ** 2) ** 0.5
        lo, hi, n, used = mean - half, mean + half, na + nv, max(ga, gv)
    else:
        mean, lo, hi, n, used = got[basis]
    c = PLAN_CENTRE[basis]
    # a word only when you sit outside where most masters do: ideas in one game aren't independent, so the range
    # above is narrower than it should be, and a small step off their average is not a habit worth naming
    band = PLAN_RANGE[basis]
    label = PLANS[0] if lo > c and mean > band[1] else PLANS[1] if hi < c and mean < band[0] else None
    return {"mean": round(mean, 3), "lo": round(max(0.0, lo), 3), "hi": round(min(1.0, hi), 3), "n": n, "games": used, "label": label,
            "basis": basis, "centre": c, "band": PLAN_RANGE[basis], "parts": {k: round(v[0], 3) for k, v in got.items()}}


def compare(prof: dict | None, report: dict) -> list[dict]:
    """This game against your usual, on each axis where your style is established and the game has enough moves."""
    if not prof:
        return []
    try:  # rapid and slower only: in blitz there's too little drawing to compare with a style measured on rapid games
        b, i = ((report.get("game") or {}).get("time_control") or "0+0").split("+")
        if int(b) + 40 * int(i) < 480:
            return []
    except ValueError:
        return []
    this = counts(report)
    out = []
    for ax, (title, hi_name, lo_name, what) in AXES.items():
        p = prof.get(ax) or {}
        k, n = this[ax]
        if not p.get("label") or n < MIN_GAME:
            continue
        rate, usual = k / n, p["mean"]
        if rate - usual >= 0.15:
            how = f"More {hi_name.lower() if ax == 'breadth' else 'their-move-first'} than usual"
        elif usual - rate >= 0.15:
            how = f"More {lo_name.lower() if ax == 'breadth' else 'your-move-first'} than usual"
        else:
            how = "About your usual"
        out.append({"axis": ax, "title": title, "style": p["label"], "how": how, "k": k, "n": n, "rate": round(rate, 3),
                    "usual": usual, "centre": CENTRE[ax], "what": what, "ends": (lo_name, hi_name), "games": p["games"]})
    return out


# ---------------------------------------------------------------- round 2: how you talk, your games, what works
# From the second round of research (11 masters' video reviews and the extension's players, split-half stability
# across players): "how you talk" held up (0.83) and barely overlaps the two map axes. Starting with a forcing move
# and coming back to an earlier idea were just as stable but move with breadth (r -0.91, +0.84): they describe the
# Explorer/Focused axis, not new ones. Instinct (0.19), time on critical moves (no spread) and mood (0.72) didn't.

import json as _json
import re as _re
from pathlib import Path as _Path

TALK_CENTRE = 0.66  # masters' share of lines among lines + verdicts (pooled, 21,869 sentences; split-half 0.90).
#                     Extension players run higher (~78%): masters were commenting for viewers. Provisional until
#                     there are enough players for a centre of their own.
TALK_PLAYERS = 0.78
MIN_SENTENCES = 60
MIN_GAME_TALK = 10  # lines + verdicts in one game before it's put on the strip
# Where masters sit: the spread of the masters with 40+ decisions on each axis (pooled, never shown one by one).
MASTER_RANGE = {"breadth": (0.25, 0.48), "their_first": (0.39, 0.45)}  # lowest to highest (breadth: the six, 3 December 2026; their_first: the seven, every pass counted, 11 December 2026)

_PIECE = r"(?:king|queen|rook|bishop|knight|pawn|[kqrbn])"
_MOVE = _re.compile(rf"\b(?:{_PIECE}\s*(?:takes\s*|x\s*)?)?[a-h]\s?[1-8]\b|\bcastle[sd]?\b|\b(?:takes|captures)\b", _re.I)
_IFTHEN = _re.compile(r"\b(if|after)\b.*\b(then|takes|take|check|goes|plays|recapture|and i|i can|i play|he plays)\b", _re.I)
_VERDICT = _re.compile(r"\b(better|worse|good|bad|winning|losing|equal|equality|dangerous|solid|pleasant|comfortable|"
                       r"advantage|lost|won|fine|great|greatest|terrible|unclear|nice|ugly|strong|weak|annoying|happy|"
                       r"worried|silly|risky|awful|horrible|terrific|excellent|playable|promising|passive|active|safe|"
                       r"unpleasant|uncomfortable|busted|crushing|clean|messy|tricky|difficult)\b", _re.I)
# A verdict has to be about the board: a piece, square or chess word, or "it's / that's / this is ...". Leaves out
# streamers' small talk ("the coffee is good").
_BOARD = _re.compile(rf"\b{_PIECE}\b|\b[a-h][1-8]\b|\b(position|move|moves|line|attack|defen[cs]e|material|tempo|"
                     r"ending|endgame|square|file|diagonal|structure|center|centre|piece|pieces|threat|mate|check|trade|"
                     r"exchange|white|black|side|game)\b", _re.I)
_POINTING = _re.compile(r"^\W*(now\s+|so\s+|okay,?\s+|yeah,?\s+|and\s+|but\s+)?(it'?s|it is|that'?s|that is|this is|this'?s|"
                        r"i'?m|i am|we'?re|we are|he'?s|he is|she'?s|they'?re|i think|it looks|that looks|this looks)\b", _re.I)
# Narrating moves already played ("our opponent plays d4, we take on d4", "it is the move c7-c5") isn't calculating.
_NARRATE = _re.compile(r"\b(opponent|white played|black played|he played|she played|they played|the move|blitzes|"
                       r"responds|replied|went for)\b", _re.I)


def talk_class(s: str) -> str | None:
    """'line', 'verdict' or None for one sentence. Questions are neither ("do I put it on e7 or d6?"), nor are
    sentences that are both, or chat that isn't about the game. Hand-checked: about 1 in 8 lines and 1 in 10
    verdicts misread, most of them borderline (a candidate listed, a plan with squares)."""
    s = s.strip()
    if len(s.split()) < 3 or s.endswith("?"):
        return None
    moves = {m.lower().replace(" ", "") for m in _MOVE.findall(s)}
    line = (len(moves) >= 2 or bool(_IFTHEN.search(s))) and not _NARRATE.search(s)
    verdict = bool(_VERDICT.search(s)) and bool(_BOARD.search(s) or _POINTING.search(s))
    if line == verdict:
        return None
    return "line" if line else "verdict"


def talk_of(transcript: dict | None) -> tuple[int, int]:
    """(lines, lines + verdicts) in what you said: a line names two or more different moves or runs "if ... then";
    a verdict judges the position ("this is better for me"). See talk_class."""
    k = n = 0
    for seg in (transcript or {}).get("segments") or []:
        for s in _re.split(r"(?<=[.!?])\s+", seg.get("text") or ""):
            c = talk_class(s)
            if c:
                n += 1
                k += c == "line"
    return k, n


def talk_file(path) -> tuple[int, int]:
    try:
        return talk_of(_json.loads(_Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return 0, 0


TALK = ("How you talk", "Calculator", "Judge")
TALK_TEXT = {
    "Calculator": "You think out loud in lines: \"if he takes, I go there, then...\". Concrete, and easy to check later.",
    "Judge": "You think out loud in verdicts: \"this looks better for me\". Quick reads of the position, fewer spelled-out lines.",
}
# Like the map's corners: what it looks like, natural strength, what to watch for (chess sense, not findings).
TALK_ENDS = {
    "Calculator": ("Thinks out loud in concrete lines: \"if he takes, I go knight d5, then rook d8\".",
                   "Your ideas are specific, so they're easy to check, and a review can show exactly where a line broke.",
                   "Spending the clock on long lines and skipping the quick \"is this actually good for me?\" check."),
    "Judge": ("Thinks out loud in verdicts: \"this looks better for me\", \"that's dangerous\".",
              "Fast, sure reads of the position: good when time is short or the position is quiet.",
              "A verdict that never got checked with a concrete line, above all when tactics are in the air."),
}


def talk_profile(games: list[dict]) -> dict | None:
    """Your usual on Judge <-> Calculator, from the games with voice: like profile(), or None without voice."""
    per = [g.get("talk") or (0, 0) for g in games]
    k, n = sum(x[0] for x in per), sum(x[1] for x in per)
    used = sum(1 for x in per if x[1])
    if not n:
        return None
    mean, lo, hi = _posterior(k, n, TALK_CENTRE)
    label = None
    if n >= MIN_SENTENCES and used >= MIN_GAMES:
        label = TALK[1] if lo > TALK_CENTRE else TALK[2] if hi < TALK_CENTRE else None
    return {"mean": round(mean, 3), "lo": round(lo, 3), "hi": round(hi, 3), "n": n, "games": used, "label": label}


def trail(games: list[dict], last: int = 10) -> list[dict]:
    """Your recent games on the map (oldest first), one dot each where a game has enough decisions on both axes.
    Games with too few are put together with the ones after them until there are enough, so a player who records a
    little in each game still gets a path: such a dot carries every game in it ("ids", "games"), and is named after
    the newest. Thin games left over at the end join the last dot, so the latest dot is never games out of date."""
    out, held = [], []

    def dot(group: list[tuple]) -> dict:
        (bk, bn), (tk, tn) = ([sum(c[ax][i] for _, c in group) for i in (0, 1)] for ax in ("breadth", "their_first"))
        return {"id": group[-1][0], "ids": [gid for gid, _ in group], "games": len(group), "n": bn,
                "counts": {"breadth": (bk, bn), "their_first": (tk, tn)},
                "breadth": round(bk / bn, 3), "their_first": round(tk / tn, 3)}

    for g in games:
        c = counts(g["report"])
        if not (c["breadth"][1] or c["their_first"][1]):
            continue  # nothing recorded that the map can read: not part of any dot
        held.append((g.get("id") or (g["report"].get("game") or {}).get("id"), c))
        if all(sum(x[ax][1] for _, x in held) >= MIN_GAME for ax in ("breadth", "their_first")):
            out.append(held)
            held = []
    if held and out:
        out[-1] = out[-1] + held
    return [dot(group) for group in out[-last:]]


CORNER_OF = {(True, True): "sv", (True, False): "cr", (False, True): "gu", (False, False): "hu"}


def what_works(games: list[dict]) -> dict | None:
    """Which way of thinking has gone best for you: every decision (outside time trouble, with arrows) put in the
    corner it was played in: wide (4+ arrows, your moves and theirs) or not, their idea first or yours. Then how often each kind went
    wrong (a costly move). A corner is named as working best only when it's clearly (80%+) better than the rest
    together; otherwise this says there's no clear winner yet."""
    from . import bayes

    tally = {k: [0, 0] for k in CORNER_OF.values()}
    for g in games:
        rep = g["report"]
        tt = (rep.get("thresholds") or {}).get("time_trouble", 30)
        for m in rep.get("moves", []):
            o = m.get("order")
            if not o or m.get("skipped") or gaps.their_led(o) is None:
                continue
            if m.get("clock_before") is not None and m["clock_before"] < tt:
                continue
            key = CORNER_OF[(wide(m), gaps.their_led(o))]
            tally[key][0] += bool(m.get("mistake"))
            tally[key][1] += 1
    total_k, total_n = sum(v[0] for v in tally.values()), sum(v[1] for v in tally.values())
    if total_n < 40:
        return None
    rate = total_k / total_n
    best, sure = None, 0.0
    for key, (k, n) in tally.items():
        if n < 20 or total_n - n < 20:  # a corner needs 20+ decisions before it can be named
            continue
        # P(the rest go wrong more often than this corner)
        p = bayes.prob_greater_prior(total_k - k, total_n - n, k, n, bayes.sceptic(rate))
        if p > sure:
            best, sure = key, p
    return {"tally": {k: tuple(v) for k, v in tally.items()}, "rate": round(rate, 3), "best": best if sure >= bayes.LIKELY else None,
            "lean": best, "sure": round(sure, 3), "n": total_n}
