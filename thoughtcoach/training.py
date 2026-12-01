"""Personal training ("My Mistakes"): positions from your own reviewed games, chosen by the thinking that
slipped there, plus what the training pages need to recommend and measure.

    export(games, stories, engine_path, old) -> {"version", "positions", "skills", "weaknesses", ...}

The hosted worker calls this after each review and keeps the result privately with the player's other data
(data/<user>/training/positions.json); only the player's own signed-in requests read it.

Positions are picked for the thinking habit they show, not for the size of the mistake:
  threat       their real threat went unstopped, and you hadn't drawn or said it
  threat_seen  you drew or said their threat, and your move still didn't answer it
  dropped      you drew the best move, then played another
  candidates   the good move wasn't among the moves you drew or said
  piece        the best move brought your least active piece into play, and you hadn't named it
  weak         the best move used a weakness the review found, and you hadn't pointed at it
  rushed       a critical position you decided faster than your usual move, and it cost you
Each needs a real cost (MIN_LOSS) and time to think (not in time trouble). Every legal move is scored once
here (SCORE_NODES), so any answer can be judged afterwards without an engine.

Fair play: positions only come from games the review has finished, and the upload API only accepts games
lichess says are over, so no position from a game in progress can reach the training pages.
"""

from __future__ import annotations

import math
import re
import statistics

import chess

from . import habits, masters, timing

VERSION = 1
MIN_LOSS = 0.05  # the move cost at least this much win chance
PER_GAME = 6  # positions kept per game (story moments first, then by kind)
SCORE_NODES = 300_000
THREAT = 0.15  # a threat this big is worth asking about in any exercise (as the master moments)

# kind -> (the puzzle mode that trains it, the skill it belongs to (habits.MEASURE key), the question asked)
KINDS = {
    "threat": ("threats", "q3", "It's your move. What does {them} want to play?"),
    "threat_seen": ("threats", "q3", "You saw what {them} wanted here. Which move actually deals with it?"),
    "dropped": ("cands", "trust", "Find your best move. Draw your candidates first, and check the one you like least."),
    "candidates": ("cands", "candidates", "Draw two or three candidate moves before you choose one."),
    "piece": ("piece", "q2", "Which of your pieces is doing least, and where does it want to go? Then play your move."),
    "weak": ("weak", "q1", "Where are the weaknesses in this position? Then play the move that uses them."),
    "rushed": ("master", "sharp", "This is a critical moment. Take your time: what are the candidates, and what does {them} want?"),
}
ORDER = ["threat_seen", "threat", "dropped", "candidates", "piece", "weak", "rushed"]

# the skills the training measures in your games: habits.MEASURE key -> (name, practice mode)
SKILLS = {
    "q3": ("Recognizing your opponent's threats", "threats"),
    "candidates": ("Finding the right candidate moves", "cands"),
    "trust": ("Trusting a good candidate", "cands"),
    "q2": ("Improving your least active piece", "piece"),
    "q1": ("Spotting positional weaknesses", "weak"),
    "sharp": ("Slowing down in critical positions", "master"),
}
SOLID = 30  # observations before a pattern is more than an early signal (as profile.SOLID)


def _calm(m: dict, tt: float) -> bool:
    return not m.get("skipped") and (m.get("clock_before") is None or m["clock_before"] >= tt)


def _said(window: dict | None) -> list[str]:
    from .critical import _said as said

    return [s for s in said(window) if len(s.split()) >= 3][:3]


def _san_to_uci(fen: str, san: str | None, theirs: bool = False) -> str | None:
    if not san:
        return None
    b = chess.Board(fen)
    if theirs:
        if b.is_check():
            return None
        b.push(chess.Move.null())
    try:
        return b.parse_san(san.split(" ")[0]).uci()
    except ValueError:
        return None


def _kind(m: dict, rushed: set[int]) -> str | None:
    q3, q2, best = m.get("q3") or {}, (m.get("q2") or {}).get("worst") or {}, m.get("best_move_san")
    if q3.get("status") == "not_drawn" and q3.get("threat_san"):
        return "threat"
    if q3.get("status") == "spotted" and q3.get("threat_san"):
        return "threat_seen"
    if m.get("gap") == "wrongly_rejected" and best:
        return "dropped"
    if q2 and not q2.get("you") and q2.get("engine_move") and best and q2["engine_move"].rstrip("+#") == best.rstrip("+#"):
        return "piece"
    q1 = m.get("q1") or {}
    if best and q1.get("weaknesses") and not q1.get("found"):
        to = re.findall(r"[a-h][1-8]", best)
        if to and any(w.get("square") == to[-1] for w in q1["weaknesses"]):
            return "weak"
    if m["ply"] in rushed:
        return "rushed"
    if m.get("gap") in ("missed_candidate", "no_thoughts") and best:
        return "candidates"
    return None


def select(game: dict, thinking: dict | None = None, story: dict | None = None) -> list[dict]:
    """The positions worth practicing from one game (a profile.load entry), without engine scores yet."""
    r = game["report"]
    tt = r.get("thresholds", {}).get("time_trouble", 30)
    white = r["game"].get("my_color") == "white"
    them = "Black" if white else "White"
    t = timing.game(game["analysis"], r) or {"rushed": []}
    rushed = {p["ply"] for p in t.get("rushed", [])}
    windows = {w["ply"]: w for w in (thinking or {}).get("windows", [])}
    by_ply = {a["ply"]: a for a in game["analysis"].get("moves", [])}
    story_plies = [b["ply"] for b in (story or {}).get("beats", []) if b.get("ply")]
    found = []
    for m in r["moves"]:
        if not _calm(m, tt) or (m.get("wp_loss") or 0) < MIN_LOSS or not m.get("fen"):
            continue
        kind = _kind(m, rushed)
        if not kind and m["ply"] not in story_plies:
            continue
        kind = kind or "candidates"
        mode, skill, q = KINDS[kind]
        a = by_ply.get(m["ply"]) or {}
        threat = None
        if (m.get("q3") or {}).get("threat_san") and (kind in ("threat", "threat_seen") or (m["q3"].get("swing") or 0) >= THREAT):
            u = _san_to_uci(m["fen"], m["q3"]["threat_san"], theirs=True)
            if u:
                threat = {"uci": u, "san": m["q3"]["threat_san"], "gain": round(m["q3"].get("swing") or 0, 3)}
        cands = [{"uci": c["move_uci"], "san": c["move_san"], "how": c.get("how") or "drawn", "when": c.get("phase")}
                 for c in m.get("drawn_candidates") or [] if c.get("legal") and c.get("move_uci")]
        ideas = [re.sub(r"\s*\(.*\)$", "", x) for x in m.get("drawn_opponent_ideas") or []]
        found.append({
            "id": f"{game['id']}-{m['ply']}", "game": game["id"], "ply": m["ply"], "number": m.get("move_number"),
            "fen": m["fen"], "white": white, "kind": kind, "mode": mode, "skill": skill, "q": q.format(them=them),
            "move": m.get("move_san"), "move_uci": a.get("move_uci") or _san_to_uci(m["fen"], m.get("move_san")),
            "best": m.get("best_move_san"), "loss": round(m["wp_loss"], 3), "wp_before": m.get("wp_before"),
            "wp_after": m.get("wp_after"), "clock": m.get("clock_before"), "spent": m.get("own_time_s") or m.get("time_spent_pgn"),
            "candidates": cands, "ideas": ideas, "said": _said(windows.get(m["ply"])), "threat": threat,
            "weaknesses": [w for w in (m.get("q1") or {}).get("weaknesses", []) if w.get("square")][:4],
            "worst": {k: v for k, v in ((m.get("q2") or {}).get("worst") or {}).items() if k in ("square", "piece")} or None,
            "story": m["ply"] in story_plies, "date": r["game"].get("date"), "tc": r["game"].get("time_control"),
            "opponent": r["game"]["black" if white else "white"],
            "recorded": bool(cands or ideas or windows.get(m["ply"], {}).get("shapes")),
        })
    # story moments first (the story links to them), then a spread of kinds, costliest first within a kind
    found.sort(key=lambda p: (not p["story"], ORDER.index(p["kind"]), -p["loss"]))
    keep, seen = [], {}
    for p in found:
        if p["story"] or seen.get(p["kind"], 0) < 2:
            keep.append(p)
            seen[p["kind"]] = seen.get(p["kind"], 0) + 1
    return keep[:PER_GAME]


def _wp(score: chess.engine.PovScore, color: chess.Color) -> float:
    from .engine import LICHESS_CP_CAP, LICHESS_K

    s = score.pov(color)
    if s.is_mate() and s.mate() == 0:
        return 1.0 if s == chess.engine.MateGiven else 0.0
    cp = max(-LICHESS_CP_CAP, min(LICHESS_CP_CAP, s.score(mate_score=100_000)))
    return 1 / (1 + math.exp(-LICHESS_K * cp))


def _shown(score: chess.engine.PovScore, color: chess.Color) -> str:
    s = score.pov(color)
    return f"#{s.mate()}" if s.is_mate() else f"{s.score() / 100:+.1f}"


def score(positions: list[dict], engine_path: str, nodes: int = SCORE_NODES) -> list[dict]:
    """Every legal move scored, best first, with its line (as the master moments), and the opponent's moves
    (for reading the solver's arrows), so any answer can be judged without an engine."""
    import chess.engine

    eng = chess.engine.SimpleEngine.popen_uci(engine_path)
    try:
        eng.configure({"Threads": 1, "Hash": 128})
        name = eng.id.get("name", "engine")
        for p in positions:
            b = chess.Board(p["fen"])
            infos = eng.analyse(b, chess.engine.Limit(nodes=nodes), multipv=b.legal_moves.count(), game=object())
            moves = []
            for i in infos:
                if not i.get("pv"):
                    continue
                mv, bb, line = i["pv"][0], b.copy(), []
                for x in i["pv"][:8]:
                    line.append(bb.san(x))
                    bb.push(x)
                moves.append({"uci": mv.uci(), "san": b.san(mv), "wp": round(_wp(i["score"], b.turn), 3),
                              "eval": _shown(i["score"], b.turn), "line": line})
            moves.sort(key=lambda x: -x["wp"])
            p["moves"] = moves
            nb = b.copy()
            if not b.is_check():
                nb.push(chess.Move.null())
                p["their_moves"] = {m.uci(): nb.san(m) for m in nb.legal_moves}
            else:
                p["their_moves"] = {}
            p["engine"] = {"name": name, "nodes": nodes, "version": VERSION}
    finally:
        eng.quit()
    return positions


# ---------------------------------------------------------------- skills across games

def skills(games: list[dict]) -> list[dict]:
    """Per game, oldest first: for each skill, (times it went wrong or right, chances). The training page
    compares the games before you practiced a skill with the games since."""
    out = []
    for g in games:
        row = {"id": g["id"], "date": g.get("played") or g["report"]["game"].get("date"), "rates": {}}
        for key in SKILLS:
            try:
                k, n = habits.MEASURE[key][1](g)
            except Exception:  # noqa: BLE001 - one odd game shouldn't stop the export
                continue
            if n:
                row["rates"][key] = [k, n]
        out.append(row)
    return out


def _strength(n: int, games: int) -> str:
    if n >= SOLID and games >= 5:
        return "solid"
    if n >= 10 and games >= 3:
        return "moderate"
    return "early"


def weaknesses(games: list[dict], positions: list[dict]) -> list[dict]:
    """The habits that keep costing you, most worth training first, each with its evidence: how often, from
    how many chances in how many games, how it went lately, and the positions from your games that show it.

    The order weighs how often it happens against a strong-player reference where there is one, what it costs,
    whether it is still happening in your recent games, and how much evidence there is, so one bad game can't
    put a habit on top: a habit seen in only one game is at most an early signal and ranks below the others."""
    rows = skills(games)
    by_skill: dict[str, list[dict]] = {}
    for p in positions:
        by_skill.setdefault(p["skill"], []).append(p)
    out = []
    for key, (name, mode) in SKILLS.items():
        label, _, up = habits.MEASURE[key]
        per = [(r["rates"][key][0], r["rates"][key][1]) for r in rows if key in r["rates"]]
        k, n = sum(a for a, _ in per), sum(b for _, b in per)
        if not n:
            continue
        bad = (n - k) if up else k
        rate = bad / n
        games_with = sum(1 for a, b in per if ((b - a) if up else a) > 0)
        recent = per[-5:]
        rk, rn = sum(((b - a) if up else a) for a, b in recent), sum(b for _, b in recent)
        early = per[:-5]
        ek, en = sum(((b - a) if up else a) for a, b in early), sum(b for _, b in early)
        ex = sorted(by_skill.get(key, []), key=lambda p: (p.get("date") or "", p["ply"]), reverse=True)
        ref = masters.rate(key)
        ref_bad = (1 - ref) if (ref is not None and up) else ref
        cost = statistics.mean(p["loss"] for p in ex) if ex else 0.0
        strength = _strength(n, len(per))
        weight = {"solid": 1.0, "moderate": 0.7, "early": 0.4}[strength] * (1.0 if games_with >= 2 else 0.3)
        rel = rate / ref_bad if ref_bad else rate * 5
        score = round(rel * weight * (0.5 + min(cost, 0.3) * 5) * (1.2 if rn and rk / rn >= rate else 1.0), 3)
        out.append({
            "key": key, "name": name, "mode": mode, "label": label, "more_is_better": up,
            "bad": bad, "n": n, "games": len(per), "games_with": games_with, "rate": round(rate, 3),
            "reference": round(ref_bad, 3) if ref_bad is not None else None,
            "recent": [rk, rn], "earlier": [ek, en], "strength": strength, "cost": round(cost, 3),
            "examples": [p["id"] for p in ex[:6]], "positions": len(ex), "score": score,
        })
    out.sort(key=lambda w: -w["score"])
    return out


UNSTABLE = 0.10  # the review's evaluation and the training's own differ by more than this: left out


def validate(p: dict) -> tuple[bool, str]:
    """Is this a fair exercise? The training scores the position again (every legal move), so it checks that this
    agrees with the review the player read: the same evaluation give or take UNSTABLE, the move played still costs
    at least MIN_LOSS, and the review's best move is still a good one (else the two pages would disagree)."""
    moves = p.get("moves") or []
    if len(moves) < 2:
        return False, "too few legal moves to be a question"
    best = moves[0]
    if p.get("wp_before") is not None and abs(best["wp"] - p["wp_before"]) > UNSTABLE:
        return False, "the evaluation is unstable between searches"
    played = next((m for m in moves if m["uci"] == p.get("move_uci")), None)
    if not played or best["wp"] - played["wp"] < MIN_LOSS:
        return False, "the move played isn't a mistake on a second look"
    rb = next((m for m in moves if p.get("best") and m["san"].rstrip("+#") == p["best"].rstrip("+#")), None)
    if p.get("best") and (not rb or best["wp"] - rb["wp"] > MIN_LOSS):
        return False, "the review's best move doesn't hold up on a second look"
    if p["kind"] in ("threat", "threat_seen") and not p.get("threat"):
        return False, "no threat to ask about"
    return True, "ok"


def export(games: list[dict], stories: dict[str, dict], thinking: dict[str, dict], engine_path: str | None,
           old: dict | None = None, only: set[str] | None = None) -> dict:
    """The player's training data. Positions already scored in `old` are kept as they are (games in `only` are
    picked again); new ones are scored with the engine."""
    have = {p["id"]: p for p in (old or {}).get("positions", []) if p.get("version", VERSION) == VERSION}
    positions = []
    for g in games:
        if only is not None and g["id"] not in only and any(p["game"] == g["id"] for p in have.values()):
            positions += [p for p in have.values() if p["game"] == g["id"]]
            continue
        picked = select(g, thinking.get(g["id"]), stories.get(g["id"]))
        fresh = [p for p in picked if p["id"] not in have or "moves" not in have[p["id"]]]
        if fresh and engine_path:
            score(fresh, engine_path)
        # picked again (so a change to the picking applies at once), with the engine's scores reused where there are some
        positions += [{**p, **{k: have[p["id"]][k] for k in ("moves", "their_moves", "engine") if k in have[p["id"]]}}
                      if p["id"] in have and "moves" in have[p["id"]] else p for p in picked]
    kept, dropped = [], []
    for p in positions:
        if not p.get("moves"):
            continue
        ok, why = validate(p)
        p["validation"] = why
        (kept if ok else dropped).append(p)
    positions = kept
    return {"version": VERSION, "positions": positions, "dropped": [{"id": p["id"], "why": p["validation"]} for p in dropped], "skills": skills(games),
            "weaknesses": weaknesses(games, positions),
            "latest": games[-1]["id"] if games else None,
            "focus": (stories.get(games[-1]["id"]) or {}).get("focus") if games else None}
