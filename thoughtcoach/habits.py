"""Is your focus working? Each game's story ends with a focus for the next game; this checks it.

A game's focus is the one the game before it gave you. For each focus there is one rate it should
move (threats left unstopped for "what does my opponent want?", good moves dropped for "trust your
candidates"...). The games since you first got that focus are compared with the games before it,
as the chance you've really improved (bayes.py: Beta posteriors with a sceptical prior, so one good
game doesn't count as a habit).

Focuses about the voice and mood (play it out, notice don't judge, look once more) have no simple
rate yet and aren't measured.
"""

from __future__ import annotations

from . import bayes, timing

MIN_GAMES = 2  # games since the focus before saying it works (or doesn't): one game can be luck


def _q(key_found: str, key_total: str):
    return lambda g: (g["report"]["summary"].get(key_found, 0), g["report"]["summary"].get(key_total, 0))


def _calm_threats(g) -> list[dict]:
    """Real threats against you with time to think (not in time trouble, not unstoppable)."""
    tt = g["report"]["thresholds"].get("time_trouble", 30)
    return [m for m in g["report"]["moves"] if not m.get("skipped")
            and (m.get("q3") or {}).get("status") in ("spotted", "handled", "not_drawn")
            and (m.get("clock_before") is None or m["clock_before"] >= tt)]


def _unstopped(g):
    """Real threats your move didn't stop, whether or not you'd named them. Most threats are answered
    without a word (a piece is attacked, you move it), so this, not naming them, is what costs points."""
    real = _calm_threats(g)
    return sum(m["q3"]["status"] == "not_drawn" for m in real), len(real)


def _quiet_named(g):
    """Quiet threats (not a capture: a fork, a mating idea, a trap being set) you drew or said before
    they could happen. Naming an attacked piece is routine; seeing a quiet one coming is foresight."""
    quiet = [m for m in _calm_threats(g) if "x" not in (m["q3"].get("threat_san") or "x")]
    return sum(m["q3"]["status"] == "spotted" for m in quiet), len(quiet)


def _dropped(g):
    """Of the moves where a good move (within the engine's margin of the best) was among your recorded ideas, drawn or
    said, how many you played something clearly worse on (costing more than that margin). One definition on both
    sides of the fraction, time trouble left out of both."""
    rep = g["report"]
    t = rep.get("thresholds") or {}
    margin, tt = t.get("margin", 0.05), t.get("time_trouble", 30)
    k = n = 0
    for m in rep.get("moves", []):
        if m.get("skipped") or not (m.get("q4") or {}).get("found"):
            continue
        if m.get("clock_before") is not None and m["clock_before"] < tt:
            continue
        n += 1
        k += (m.get("wp_loss") or 0) > margin
    return k, n


def _sharp(g):
    t = timing.game(g["analysis"], g["report"])
    return (t["costly_critical"], t["critical"]) if t else (0, 0)


def _clock(g):
    tt = g["report"]["thresholds"].get("time_trouble", 30)
    moves = [m for m in g["report"]["moves"] if not m.get("skipped")]
    return sum(1 for m in moves if m.get("clock_before") is not None and m["clock_before"] < tt), len(moves)


def _ahead(g):
    from .ahead import rows

    rs = [r for r in rows(g["analysis"], g["report"]) if r["zone"] == "ahead"]
    return sum(r["costly"] for r in rs), len(rs)


def _shown(g):
    s = g["report"]["summary"]
    return s.get("moves_with_thoughts", 0), s.get("moves_reviewed", 0)


# focus key: (what is counted, how to count it in one game, True when more is better)
MEASURE = {
    # the four questions in the order strong players work in, then the rest
    "q3": ("real threats left unstopped", _unstopped, False),
    "q3_quiet": ("quiet threats named before they happened", _quiet_named, True),
    "q1": ("weaknesses you pointed at", _q("q1_found", "q1_weaknesses"), True),
    "candidates": ("positions with the best move among yours", _q("q4_best_considered", "q4_positions"), True),
    "q2": ("least active pieces you named or brought into play", _q("q2_found", "q2_positions"), True),
    "trust": ("good moves you recorded and then dropped", _dropped, False),
    "sharp": ("critical positions that went wrong", _sharp, False),
    "time": ("moves played in time trouble", _clock, False),
    "input": ("moves with an arrow or words", _shown, True),
    "ahead": ("moves that went wrong while you were winning", _ahead, False),
}


def _rate(k: int, n: int) -> str:
    return f"{k} of {n} ({k / n:.0%})" if n else "none"


def compute(games: list[dict], stories: dict[str, dict]) -> list[dict]:
    """One entry per focus you've had a game with, the most recent first. `games` oldest first
    (profile.load), `stories` the saved story summaries (with their focus)."""
    active = [None] + [((stories.get(g["id"]) or {}).get("focus") or {}) for g in games[:-1]]
    out = []
    seen = []
    for i, f in enumerate(active):
        if f and f.get("key") in MEASURE and f["key"] not in seen:
            seen.append(f["key"])
    for key in seen:
        label, count, up = MEASURE[key]
        first = next(i for i, f in enumerate(active) if f and f.get("key") == key)
        title = active[first]["title"]
        since = [g for g, f in zip(games, active) if f and f.get("key") == key]
        before = games[:first]
        kb = nb = ka = na = 0
        for g in before:
            k, n = count(g)
            kb, nb = kb + k, nb + n
        for g in since:
            k, n = count(g)
            ka, na = ka + k, na + n
        entry = {"key": key, "title": title, "label": label, "before": (kb, nb), "since": (ka, na),
                 "games": len(since), "last": max(i for i, f in enumerate(active) if f and f.get("key") == key),
                 "p": None}
        if na and nb:
            prior = bayes.sceptic((kb + ka) / (nb + na))
            # the chance the rate really moved the right way
            entry["p"] = (bayes.prob_greater_prior(ka, na, kb, nb, prior) if up
                          else bayes.prob_greater_prior(kb, nb, ka, na, prior))
        entry["text"] = _text(entry)
        out.append(entry)
    return sorted(out, key=lambda e: -e["last"])


def _text(e: dict) -> str:
    (kb, nb), (ka, na) = e["before"], e["since"]
    games = f"{e['games']} game{'s' * (e['games'] != 1)}"
    head = f"{e['label'].capitalize()}: {_rate(kb, nb)} before, {_rate(ka, na)} in the {games} since."
    if not na:
        return f"{e['label'].capitalize()}: no chance to use it yet in the {games} since."
    if e["p"] is None:
        return head
    if e["games"] < MIN_GAMES:
        return f"{head} Too early to tell after one game."
    if e["p"] >= bayes.LIKELY:
        return f"{head} Working: {bayes.verdict(e['p'])}."
    if e["p"] <= 1 - bayes.LIKELY:
        return f"{head} Not working yet: it has gone the wrong way."
    return f"{head} Too early to tell."


def this_game(key: str | None, game: dict, earlier: list[dict]) -> str | None:
    """'This game: real threats left unstopped, 1 of 9; before: 8 of 125 (6%).' for the
    focus the previous game gave you."""
    if key not in MEASURE:
        return None
    label, count, _ = MEASURE[key]
    k, n = count(game)
    if not n:
        return None
    kb = nb = 0
    for g in earlier:
        a, b = count(g)
        kb, nb = kb + a, nb + b
    return f"This game: {label}, {_rate(k, n)}" + (f"; in your games before: {_rate(kb, nb)}." if nb else ".")
