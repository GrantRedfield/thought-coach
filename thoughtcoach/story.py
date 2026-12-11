"""Your game as a story: a short run of full-screen cards, like a year-in-review, that you step
through. Only the moments that stand out in this game make it in, in the order they happened,
and it ends with one thing to focus on next game.

Every possible moment is a "beat" with a score (roughly: how much win chance it involved, or how
telling it is about your thinking). The best beats are kept, at most one per move and one per
kind, MAX_BEATS in all. Beats come from:

  the turning point       your costliest move: what you considered, what the engine wanted
  trust your candidates   a costly move where you had the good move and played another
  their idea (Q3)         a real threat you didn't see (or a big one you did)
  weaknesses (Q1)         one your own move created, one of theirs you found, or one you missed
  worst piece (Q2)        your piece that was stuck, or the one you named
  your thoughts           the insights (called it, read their plan, reactions...) with quotes
  first strike            who broke the game open, or the blunder that decided it
  the clock               when time trouble took over

The focus for next game is the cause that cost the most win chance in this game, nudged
towards causes that keep coming back across your games (`history`, from profile.py).
Everything is read from the saved review: no engine work.
"""

from __future__ import annotations

import html
import json
import re
import urllib.parse

import chess
import chess.pgn
import chess.svg

from .critical import _said
from .coach import human_tc
from .gametype import classify
from . import swindled, sins
from .strike import EXPLAIN as STRIKE_EXPLAIN
from . import badges, style, ui, ahead, bayes, masters, studies, timing, tone, benchmarks
from .fmt import PRACTICE_GUARD, move_went, went, game_url, home_url, pct

MAX_BEATS = 5  # three to five moments by default (a decisive game: fewer)
MIN_SCORE = 0.3  # a quiet game gets a shorter story rather than filler
RELATIVE = 0.33  # a card needs at least this share of the top moment's weight
DECISIVE_LOSS, DECISIVE_SHARE = 0.25, 0.6  # one move this costly, and this share of all you lost: it decided the game
DECISIVE_BEATS = 2  # then the story is that moment and at most one other
VOICE_KINDS = {"rosy", "worry_held", "gloomy", "gave_up", "inner", "tide"}  # moments your voice tells
BLUE, DARK_BLUE, GREEN, RED, ORANGE, PURPLE = "#3c78d8", "#1f4fa8", "#15781b", "#c0392b", "#eb6834", "#7b2cbf"
# A strong move the player drew or said is the same green as the engine's best (one shade apart, so the key can name it);
# beside one, the engine's own first choice steps back to slate: it was no better, and the player never drew it.
GREEN_DRAWN, SLATE = "#15781c", "#5b6f8f"

ACCENT = {  # card background accents, by kind
    "try": "#15781b",
    "intro": "#c7600f", "masters": "#5f3dc4", "turning": "#d9480f", "trust": "#e8590c", "threat": "#c92a2a", "threat_seen": "#2b8a3e", "threat_late": "#c92a2a",
    "weak_made": "#e67700", "weak_found": "#2b8a3e", "weak_missed": "#e67700", "worst": "#7048e8",
    "worst_named": "#2b8a3e", "worst_freed": "#2b8a3e", "insight": "#0c8599", "strike": "#f08c00", "decided": "#c92a2a", "clock": "#495057",
    "result": "#343a40", "focus": "#2f9e44", "tide": "#1098ad", "gave_up": "#862e9c", "instinct": "#1c7ed6",
    "inner": "#5f3dc4", "voice": "#0b7285", "truths": "#5c7cfa", "style": "#1098ad", "caught": "#e8590c", "rosy": "#d9480f", "worry_held": "#e67700", "gloomy": "#1971c2", "pattern": "#9c36b5", "sins": "#a61e4d",
}
MOOD_COLOR = {"upbeat": "#51cf66", "worried": "#ff922b", "neutral": "#ffffffaa"}
MOOD_WORD = {"upbeat": "upbeat", "worried": "worried", "neutral": "calculating", "quiet": "quiet"}


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _label(ply: int, san: str) -> str:
    n = (ply + 1) // 2
    return f"{n}. {san}" if ply % 2 else f"{n}... {san}"


def _short(text: str, n: int = 150) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


class Ctx:
    def __init__(self, report: dict, analysis: dict, thinking: dict | None, game: chess.pgn.Game | None):
        self.report, self.analysis, self.game = report, analysis, game
        g = report["game"]
        self.me = chess.WHITE if g["my_color"] == "white" else chess.BLACK
        self.moves = [m for m in report["moves"] if not m.get("skipped")]
        self.by_ply = {m["ply"]: m for m in self.moves}
        self.windows = {w["ply"]: w for w in (thinking or {}).get("windows", [])}
        self.timing = timing.game(analysis, report) or {"rushed": [], "lingered": [], "usual": 0}
        self.tone = {r["ply"]: r for r in (report.get("tone") or {}).get("moves", [])}
        self.caught = ahead.caught(analysis, report)  # costly moves while you were winning
        self.ahead_note = None  # the cross-game pattern, set by build() from history
        self.history = None  # set by build()
        self.white = report["game"]["my_color"] == "white"
        tt = report["thresholds"].get("time_trouble", 30)
        self.tt = tt
        self.in_tt = lambda m: m.get("clock_before") is not None and m["clock_before"] < tt  # noqa: E731
        self.boards, self.played = [], []
        if game is not None:
            self.played = list(game.mainline_moves())
            b = game.board()
            self.boards.append(b.copy())
            for mv in game.mainline_moves():
                b.push(mv)
                self.boards.append(b.copy())

    def quote(self, ply: int) -> str | None:
        """What was said on this move, as the card's quote: only lines about the board. Talk that names no piece, square
        or move (the time control, a word to viewers) is never quoted, and a line a move was picked out of comes first."""
        moves, rest = [], []
        for sh in (self.windows.get(ply) or {}).get("shapes", []):
            u = (sh.get("utterance") or "").strip()
            if len(u.split()) < 4 or u in moves or u in rest or not CHESS_TALK.search(u):
                continue
            (moves if sh.get("move_san") and sh.get("legal") else rest).append(u)
        said = moves + rest
        return _short(" … ".join(said[:2]), 140) if said else None

    def board_before(self, ply: int) -> chess.Board | None:
        if 0 < ply <= len(self.boards):
            return self.boards[ply - 1]
        m = self.by_ply.get(ply)
        return chess.Board(m["fen"]) if m else None


def _arrow(board: chess.Board, san: str | None, color: str, theirs: bool = False):
    if not san:
        return None
    b = board.copy(stack=False)
    if theirs:  # their move in a position where it's your turn: as if you passed
        b.push(chess.Move.null())
    try:
        mv = b.parse_san(san)
    except ValueError:
        return None
    return (mv.from_square, mv.to_square, color)


def _beat(kind, ply, score, eyebrow, title, body, quote=None, board=None, arrows=(), fill=None, stat=None, frames=None):
    return {"kind": kind, "ply": ply, "score": score, "eyebrow": eyebrow, "title": title, "body": body,
            "quote": quote, "fen": board.fen() if board is not None else None,
            "arrows": [a for a in arrows if a], "fill": fill or {}, "stat": stat, "frames": frames or []}


MAX_TRIES = 2  # moments offered as an exercise before their card
# a line about the board: it names a piece, a square, or what a move does
CHESS_TALK = re.compile(r"\b(king|queen|rook|bishop|knight|pawn|pawns|castle|castles|castling|takes?|capture|check|checkmate|mate|"
                        r"fork|pin|pinned|skewer|sacrifice|sac|trade|exchange|diagonal|file|rank|square|centre|center|kingside|"
                        r"queenside|attack|defend|threat|threatens?|[a-h][1-8]|[kqrbn]?x?[a-h][1-8])\b", re.I)
MOVE_LABEL = re.compile(r"\b(\d+)\.(\.\.)?\s?([KQRBNO][^\s,;:()]*|[a-h][^\s,;:()]*)")
MAX_ANIMATED = 4


def mentioned_moves(c: Ctx, text: str) -> list[int]:
    """Plies of the game's moves named in `text` ('8. Bxc4', '15... f5'), checked against the moves played."""
    plies = []
    for n, dots, san in MOVE_LABEL.findall(text):
        ply = 2 * int(n) - (0 if dots else 1)
        if 0 < ply <= len(c.played) and ply not in plies:
            if c.boards[ply - 1].san(c.played[ply - 1]).rstrip("+#") == san.rstrip("+#.!?"):
                plies.append(ply)
    return sorted(plies[:MAX_ANIMATED])  # in game order


def move_frames(c: Ctx, plies: list[int], predicted: bool) -> list[dict]:
    """Two frames per move: the arrow (what you predicted, or the move), then the move made."""
    frames = []
    for ply in plies:
        mv, before, after = c.played[ply - 1], c.boards[ply - 1], c.boards[ply]
        label = _label(ply, before.san(mv))
        frames.append({"fen": before.fen(), "arrow": (mv.from_square, mv.to_square, BLUE if predicted else ORANGE),
                       "last": None, "cap": f"{label}: you saw it coming" if predicted else label})
        frames.append({"fen": after.fen(), "arrow": None, "last": (mv.from_square, mv.to_square),
                       "cap": f"{label}: and it was played" if predicted else f"{label} on the board"})
    return frames


# ---------------------------------------------------------------- beats


def _rushed_note(c: Ctx, ply: int, named: bool = False) -> str:
    """' Only Nb6 held, and you took 12 s (your usual think: 21 s). Earlier you spent 64 s on 20... Ne6,
    where three moves were about equal.' for a critical position you rushed, else ''."""
    p = next((p for p in c.timing["rushed"] if p["ply"] == ply), None)
    if not p:
        return ""
    # named: the card has already said which move held and how long the move took (the rushed card's own text)
    note = (f" Your usual think is {c.timing['usual']:.0f} s." if named else
            f" Only {p['best']} held, and you took {p['time']:.0f} s (your usual think: {c.timing['usual']:.0f} s).")
    long = next((q for q in c.timing["lingered"] if q["ply"] < ply), None)
    if long:
        note += (f" Earlier you spent {long['time']:.0f} s on {timing.label(long, c.white)}, where {long['good']} moves "
                 f"were about equally good.")
    return note


def _swindle_bits(c: Ctx, gb: dict) -> tuple[str, str]:
    """For the move that gave a won game back (swindled.py): how fast it was played, to follow the win-chance figures;
    and the sentences after: where you had stood, the clocks, and what your swindled games have in common."""
    mins = lambda t: f"{int(t) // 60}:{int(t) % 60:02d}"  # noqa: E731
    how = f", played in {gb['time']:.0f} s" if gb["time"] is not None else ""
    if gb["time"] is not None and gb["usual"]:
        how += f" against your usual {gb['usual']:.0f} s"
    rest = f" You had been at {pct(gb['peak'])} on move {gb['peak_move']}." if gb["peak_move"] != gb["move_number"] else ""
    if gb["clock"] is not None and gb["opp_clock"] is not None:
        rest += f" You had {mins(gb['clock'])} left and your opponent {mins(gb['opp_clock'])}."
    all_ = (c.history or {}).get("swindled")
    return how, rest + (" " + swindled.sentence(all_) if all_ else "")


def turning_point(c: Ctx) -> list[dict]:
    costly = [m for m in c.moves if m["mistake"] and not c.in_tt(m)]
    if not costly:
        return []
    m = max(costly, key=lambda m: m["wp_loss"])
    board = chess.Board(m["fen"])
    cands = [d["move_san"] for d in m.get("drawn_candidates", []) if d.get("legal") and d.get("move_san")]
    best = m.get("best_move_san")
    if best and best in cands and best != m["move_san"]:
        why = f"{best} was on your list. You played {m['move_san']} instead."
    elif cands:
        others = [x for x in cands if x != m["move_san"]]
        why = (f"You drew or said {', '.join(others[:3])}. " if others else "It was the only move you drew or said. ") + \
              (f"{best} isn't in your recorded thinking." if best else "")
    else:
        why = f"No candidates shown. {best} was the move." if best else "No candidates shown."
    seen = reply_seen(c, m)
    if seen:
        why += f" You'd drawn their {seen} yourself, and it came next."
    made = [w for w in (m.get("q1") or {}).get("weaknesses", []) if w.get("created_by")]
    if made:  # the same move also created a weakness (Aagaard's question 1)
        w = made[0]
        kind = w["kind"].replace("loose ", "") + " loose" if w["kind"].startswith("loose") else w["kind"]
        kind = "weak square" if kind == "hole" else kind  # the chess term reads oddly in a headline
        why += f" It also left your {kind} on {w['square']}."
    pace_note = _rushed_note(c, m["ply"])
    strong = [x for x in (m.get("q4") or {}).get("wrongly_rejected", []) if x in cands and x != m["move_san"]][:2]
    arrows = [_arrow(board, x, BLUE) for x in cands if x not in (m["move_san"], best, *strong)][:3]
    arrows += [_arrow(board, m["move_san"], DARK_BLUE)] + [_arrow(board, x, GREEN_DRAWN) for x in strong]
    if best not in strong:
        arrows.append(_arrow(board, best, SLATE if strong else GREEN))
    # In a game you were swindled in, the turning point is usually the move that gave the win back: the card then says
    # so, with how fast it was played, the clocks, and what your swindled games have in common (swindled.py).
    gb = swindled.giveback(c.analysis, c.report["game"])
    how, rest = _swindle_bits(c, gb) if gb and gb["ply"] == m["ply"] else ("", "")
    why += "" if how else pace_note  # the swindle wording already says how fast the move was
    eyebrow = f"Swindled · where the win went · move {m['move_number']}" if rest or how else f"The turning point · move {m['move_number']}"
    return [_beat("turning", m["ply"], m["wp_loss"] * 3 + 0.3, eyebrow,
                  f"{_label(m['ply'], m['move_san'])}", f"Your win chance went from {pct(m['wp_before'])} to "
                  f"{pct(m['wp_after'])}{how}. {why}{rest}", c.quote(m["ply"]), board, arrows,
                  stat=move_went(m))]


def rushed(c: Ctx) -> list[dict]:
    """Critical positions you played fast and lost in (timing.py), other than the turning point,
    which already says so."""
    costly = [m for m in c.moves if m["mistake"] and not c.in_tt(m)]
    turning = max(costly, key=lambda m: m["wp_loss"])["ply"] if costly else None
    out = []
    for p in c.timing["rushed"]:
        if p["ply"] == turning or p["ply"] not in c.by_ply:
            continue
        m = c.by_ply[p["ply"]]
        board = chess.Board(m["fen"])
        out.append(_beat("rushed", p["ply"], p["wp_loss"] * 2.6, f"Time where it mattered · move {p['move_number']}",
                         f"One move held, and you took {p['time']:.0f} s",
                         f"{_label(m['ply'], m['move_san'])} took your win chance from {pct(m['wp_before'])} to "
                         f"{pct(m['wp_after'])}; only {p['best']} held.{_rushed_note(c, p['ply'], named=True)}", c.quote(m["ply"]), board,
                         [_arrow(board, m["move_san"], DARK_BLUE), _arrow(board, p["best"], GREEN)],
                         stat=f"{p['time']:.0f} s"))
    return out


def moods(c: Ctx) -> list[dict]:
    """What your tone said against what the board said (tone.py): sounding good just before it went
    wrong, worry when the engine wanted you to attack, and worry while you were doing well."""
    out = []
    rows = [r for r in c.tone.values() if not r["tt"]]
    asked = re.compile(r"^(is|are|am|can|could|should|would|will|do|does|did|was|were|what|why|how|where|which)\b", re.I)
    for r in rows:  # (a question isn't a mood either way: keep its count, never quote it as one)
        if r.get("quote") and (asked.match(r["quote"].strip()) or r["quote"].strip().endswith("?")):
            r = r.update(quote=None) or r
    for r in rows:
        nxt = [x for x in rows if r["ply"] <= x["ply"] <= r["ply"] + 4 and x["wp_loss"] >= 0.10]
        if r["mood"] == "upbeat" and r["quote"] and nxt:
            m = nxt[0]
            later = "Then" if m["ply"] == r["ply"] else f"{(m['ply'] - r['ply']) // 2} move{'s' * (m['ply'] - r['ply'] > 2)} later"
            out.append(_beat("rosy", r["ply"], m["wp_loss"] * 2.4, f"Your voice · move {r['move_number']}",
                             "You sounded good about it",
                             f"Around move {r['move_number']} you said “{r['quote']}”, with your win chance at "
                             f"{pct(r['wp_before'])}. {later}, {_label(m['ply'], m['move_san'])} took it from "
                             f"{pct(m['wp_before'])} to {pct(m['wp_after'])}. Feeling good is fine; it is a good "
                             f"moment to look once more." + (f" Across your games, {c.ahead_note[0].lower()}{c.ahead_note[1:]}" if c.ahead_note else ""),
                             None, c.board_before(m["ply"])))
            break
    for r in rows:
        if r["mood"] == "worried" and r["best_forcing"] and not r["played_forcing"] and r["wp_loss"] >= 0.05 and r["quote"]:
            m = c.by_ply.get(r["ply"])
            board = chess.Board(m["fen"]) if m else None
            arrows = [_arrow(board, r["move_san"], DARK_BLUE), _arrow(board, r["best"], GREEN)] if board else []
            out.append(_beat("worry_held", r["ply"], r["wp_loss"] * 2.4, f"Your voice · move {r['move_number']}",
                             "Worry held you back", f"You said “{r['quote']}” and played {_label(r['ply'], r['move_san'])} "
                             f"({pct(r['wp_before'])} → {pct(r['wp_after'])}). The engine's move was the forcing "
                             f"{r['best']}.", None, board, arrows))
            break
    gloomy = [r for r in rows if r["mood"] == "worried" and r["quote"] and r["wp_before"] > tone.GLOOMY_ABOVE
              and r["wp_loss"] < 0.05]
    if gloomy:
        r = max(gloomy, key=lambda x: x["wp_before"])
        out.append(_beat("gloomy", r["ply"], 0.35, f"Your voice · move {r['move_number']}", "Better than it sounded",
                         f"You said “{r['quote']}” while the engine had you at {pct(r['wp_before'])}, and you kept it "
                         f"there ({pct(r['wp_before'])} → {pct(r['wp_after'])}).", None, c.board_before(r["ply"])))
    return out


def comfortable(c: Ctx) -> list[dict]:
    """A costly move while you were winning: how fast it was, and what came back (ahead.py). In a game you were
    swindled in, the card is the move that gave the win back, with how your other swindled games went (swindled.py)."""
    gb = swindled.giveback(c.analysis, c.report["game"])
    if gb and gb["ply"] in c.by_ply:
        m = c.by_ply[gb["ply"]]
        board = chess.Board(m["fen"])
        how, rest = _swindle_bits(c, gb)
        return [_beat("caught", gb["ply"], gb["wp_loss"] * 2.6, f"Swindled · move {gb['move_number']}", "Where the win went",
                      f"{_label(gb['ply'], gb['move_san'])} took your win chance from {pct(gb['wp_before'])} to {pct(gb['wp_after'])}{how}.{rest}",
                      c.quote(gb["ply"]), board, [_arrow(board, gb["move_san"], DARK_BLUE), _arrow(board, m.get("best_move_san"), GREEN)])]
    if not c.caught:
        return []
    m = c.caught[0]
    if m["ply"] not in c.by_ply:
        return []
    board = chess.Board(c.by_ply[m["ply"]]["fen"])
    usual = c.timing.get("usual") or 0
    pace = f", against your usual {usual:.0f} s" if usual else ""
    return [_beat("caught", m["ply"], m["wp_loss"] * 2.2, f"When you're ahead · move {m['move_number']}",
                  "Comfortable, then caught",
                  f"You were at {pct(m['wp_before'])} and played {_label(m['ply'], m['move_san'])} in {m['time']:.0f} s"
                  f"{pace}. {m['reply'] or 'Their reply'} took you to {pct(m['wp_after'])}.",
                  c.quote(m["ply"]), board, [_arrow(board, m["move_san"], DARK_BLUE),
                                             _arrow(board, c.by_ply[m['ply']].get('best_move_san'), GREEN)])]


def voice_card(c: Ctx) -> dict | None:
    """The voice, shown off: your mood move by move on the win-chance curve, what you sounded like
    before your costly moves, and a finding when this game has enough behind it."""
    rows = sorted(c.tone.values(), key=lambda r: r["ply"])
    talked = [r for r in rows if r["mood"] != "quiet"]
    if len(talked) < 3:
        return None
    counts = {k: sum(r["mood"] == k for r in rows) for k in ("upbeat", "worried", "neutral", "quiet")}
    costly = [r for r in rows if r["costly"] and not r["tt"]]
    before = {}
    for r in costly:
        before[r["mood"]] = before.get(r["mood"], 0) + 1
    line = None
    st = tone.stats(rows)
    how = {"upbeat": "sounding upbeat", "worried": "sounding worried", "neutral": "calculating", "quiet": "quiet"}
    if st["findings"]:
        line = st["findings"][0]
    elif len(costly) == 1:
        line = f"Before your costly move you were {how[costly[0]['mood']]}."
    elif costly:
        parts = [f"{n} {how[k]}" for k, n in sorted(before.items(), key=lambda kv: -kv[1])]
        line = f"Before your {len(costly)} costly moves: {', '.join(parts)}."
    # The quote: something said with a clear mood, soonest before the costliest move.
    worst = max(costly, key=lambda r: r["wp_loss"], default=None)
    toned = [r for r in rows if r["quote"] and r["mood"] in ("upbeat", "worried")]
    if worst and any(r["ply"] <= worst["ply"] for r in toned):
        key = max((r for r in toned if r["ply"] <= worst["ply"]), key=lambda r: r["ply"])
    else:
        key = max(toned or [r for r in rows if r["quote"]], key=lambda r: r["wp_loss"], default=None)
    whole = c.report.get("tone") or {}
    of_all = whole.get("all_moves")  # every move of yours, the opening too (older reviews: the reviewed ones)
    return {"talked": whole.get("all_talked", len(talked)) if of_all else len(talked), "of": of_all or len(rows),
            "whole": bool(of_all), "counts": counts, "line": line,
            "marks": [(r["ply"], r["mood"], r["wp_after"]) for r in rows if r["mood"] != "quiet"],
            "quote": {"text": key["quote"], "move": _label(key["ply"], key["move_san"]), "mood": key["mood"]} if key else None}


def trust(c: Ctx) -> list[dict]:
    out = []
    for m in c.moves:
        rejected = (m.get("q4") or {}).get("wrongly_rejected") or []
        if not m["mistake"] or c.in_tt(m) or not rejected:
            continue
        board = chess.Board(m["fen"])
        o = m.get("order") or {}
        # the order you drew in says how you lost it: it came first, you went back to something else, or it came late
        if o.get("best_rank") == 1:
            how = f"{rejected[0]} was your first arrow. You moved on and played {m['move_san']} ({move_went(m)})."
        elif o.get("returned") and o.get("first_played"):
            how = (f"You drew {rejected[0]}, then went back to your first idea, {m['move_san']} ({move_went(m)}). "
                   f"The move you left was the good one.")
        elif o.get("best_rank"):
            how = (f"{rejected[0]} was arrow {o['best_rank']} of {o['ideas']}, and you played {m['move_san']} "
                   f"({move_went(m)}). The good move was already on the board.")
        else:
            how = f"You drew {rejected[0]}, then played {m['move_san']} ({move_went(m)}). The first idea was the right one."
        out.append(_beat("trust", m["ply"], m["wp_loss"] * 2.5, f"Trust your candidates · move {m['move_number']}",
                         f"You had {rejected[0]}", how, c.quote(m["ply"]), board,
                         [_arrow(board, rejected[0], GREEN), _arrow(board, m["move_san"], DARK_BLUE)]))
    return out


def threat_late(c: Ctx) -> list[dict]:
    """A costly move where you drew their reply, but only after your own moves: the order matters, because a move
    chosen before you've looked at their idea is chosen without it."""
    out = []
    for m in c.moves:
        o, rep = m.get("order") or {}, m.get("reply") or {}
        if not m["mistake"] or c.in_tt(m) or o.get("threat_first") is not False or not rep.get("recorded"):
            continue
        board = chess.Board(m["fen"])
        out.append(_beat("threat_late", m["ply"], m["wp_loss"] * 2.2, f"Their idea came last · move {m['move_number']}",
                         "You saw it, after your own moves",
                         f"You drew your own moves first, and {rep['san']} only later. {m['move_san']} let it happen "
                         f"({move_went(m)}). Look at what they want before choosing yours.", c.quote(m["ply"]), board,
                         [_arrow(board, m["move_san"], DARK_BLUE)]))
    return out


def threats(c: Ctx) -> list[dict]:
    out = []
    for m in c.moves:
        q3 = m.get("q3") or {}
        if c.in_tt(m) or not q3.get("threat_san"):
            continue
        board = chess.Board(m["fen"])
        arrow = _arrow(board, q3["threat_san"], RED, theirs=True)
        if q3.get("status") == "not_drawn" and q3["swing"] >= 0.1 and not threat_gone(m):
            out.append(_beat("threat", m["ply"], q3["swing"] * 2 + m["wp_loss"],
                             f"Question 1, their idea · move {m['move_number']}", "What did they want?",
                             f"{q3['threat_san']}, worth {pct(q3['swing'])} to them. You didn't draw it, and "
                             f"{m['move_san']} didn't stop it ({move_went(m)}).", c.quote(m["ply"]), board, [arrow]))
        elif q3.get("status") == "spotted" and q3["swing"] >= 0.2:
            out.append(_beat("threat_seen", m["ply"], q3["swing"] * 0.9,
                             f"Question 1, their idea · move {m['move_number']}", "You saw it coming",
                             f"You drew {q3['threat_san']} before it could happen. It was worth {pct(q3['swing'])} "
                             "to them.", c.quote(m["ply"]), board, [arrow]))
    return out


MISSED_LINE_PLIES = 5  # a weakness the engine's line reaches within three of the mover's moves


def weaknesses(c: Ctx) -> list[dict]:
    out = []
    for w in c.report["summary"].get("q1_list") or []:
        m = next((x for x in c.moves if x["move_number"] == w["move"]), None)
        if not m:
            continue
        sq = chess.parse_square(w["square"])
        kind = w["kind"].replace("loose ", "") + " loose" if w["kind"].startswith("loose") else w["kind"]
        kind = "weak square" if kind == "hole" else kind  # the chess term reads oddly in a headline
        if w.get("created_by"):
            board = chess.Board(w.get("fen_after") or m["fen"])
            why, frames = "", None
            out.append(_beat("weak_made", m["ply"], m["wp_loss"] * 2.5 + 0.2,
                             f"Question 2, weaknesses · move {m['move_number']}", "Your move made a weakness",
                             f"{w['created_by']} left your {kind} on {w['square']}, and the engine's reply goes "
                             "straight for it." + (" You'd pointed at it." if w.get("you") else ""),
                             c.quote(m["ply"]), board, fill={sq: ORANGE}))
        elif w.get("you") and w["side"] == "theirs":
            if w.get("you_move") and w["you_move"] != w["move"]:
                continue  # pointed at on another move: later is too late, and earlier the weakness wasn't there yet
            board = chess.Board(m["fen"])
            why, frames = _weak_line(board, w, sq, BLUE)
            when = f" at move {w['you_move']}" if w.get("you_move") else ""
            # the words quoted are the ones said on the move where it was pointed at, and about that square if any were
            at = next((x for x in c.moves if x["move_number"] == w.get("you_move")), m)
            about = [(sh.get("utterance") or "").strip() for sh in (c.windows.get(at["ply"]) or {}).get("shapes", [])
                     if w["square"] in (sh.get("from"), sh.get("to")) or w["square"] in str(sh.get("said") or "").lower()]
            said = next((u for u in about if len(u.split()) >= 3), None)
            found_quote = _short(said, 140) if said else c.quote(at["ply"])
            out.append(_beat("weak_found", m["ply"], 0.45, f"Question 2, weaknesses · move {m['move_number']}",
                             f"You spotted the {'weak square' if w['kind'] == 'hole' else w['kind']}",
                             f"You pointed at {w['square']}{when}, and the engine's best line goes right for it: "
                             f"their {kind} on {w['square']}.{why}", found_quote, board, fill={sq: BLUE},
                             frames=frames))
        elif not w.get("you") and 0.3 <= m["wp_before"] <= 0.7:  # a slow question: only while it's in the balance
            if len(re.sub(r"\d+\.(\.\.)?", " ", w.get("engine_line") or "").split()) > MISSED_LINE_PLIES:
                continue  # used only at the end of a long line: too far off to call missed
            board = chess.Board(m["fen"])
            whose = "their" if w["side"] == "theirs" else "your"
            why, frames = _weak_line(board, w, sq, ORANGE)
            out.append(_beat("weak_missed", m["ply"], 0.3, f"Question 2, weaknesses · move {m['move_number']}",
                             "Where are the weaknesses?", f"{whose.capitalize()} {kind} on {w['square']}: the engine's "
                             f"line used it, and it doesn't appear in your arrows or words.{why}", None, board,
                             fill={sq: ORANGE}, frames=frames))
    return out


STUCK_BELOW = 0.15  # share of its squares a piece can reach, at or under which it counts as stuck
HOME_ROOK_UNTIL = 20  # before this move a rook on the back rank is simply not developed yet


def worst_piece(c: Ctx) -> list[dict]:
    out = []
    for w in c.report["summary"].get("q2_list") or []:
        m = next((x for x in c.moves if x["move_number"] == w["move"]), None)
        if not m:
            continue
        board = chess.Board(m["fen"])
        sq = chess.parse_square(w["square"])
        line = w.get("engine_line")
        plan = f" The engine brings it to life: {line}." if line else ""
        frames = line_frames(board, line, sq) if line else None
        if w.get("you") == "named":
            out.append(_beat("worst_named", m["ply"], 0.5, f"Question 3, least active piece · move {m['move_number']}",
                             "You named your worst piece", f"Your {w['piece']} on {w['square']} could reach only "
                             f"{w['activity'] * 100:.0f}% of its squares, and you said so.{plan}", c.quote(m["ply"]),
                             board, fill={sq: BLUE}, frames=frames))
        elif not w.get("you") and (freed := _freed(c, m, sq)):
            # not in the recording at this move, but the piece was brought out within a few moves: say that, not "stuck"
            label, same, now = freed
            where = "the square the engine had in mind" if same else "a better square"
            had = "it had no squares to go to" if w["activity"] < 0.005 else f"it reached {w['activity'] * 100:.0f}% of its squares"
            how = (f"You didn't draw or say it, but your move, {label}, took it to {where}." if now else
                   f"It wasn't in your recorded thinking at this move, but you freed it soon after with {label}, {where}.")
            out.append(_beat("worst_freed", m["ply"], 0.4, f"Question 3, least active piece · move {m['move_number']}",
                             f"You brought your {w['piece']} back to life",
                             f"On {w['square']} {had}. {how}", None, board,
                             fill={sq: BLUE}, frames=frames))
        elif not w.get("you"):
            if w["piece"] == "rook" and m["move_number"] < HOME_ROOK_UNTIL and chess.square_rank(sq) in (0, 7):
                continue  # every rook on its back rank reaches little before the files open
            if w["activity"] > STUCK_BELOW:
                continue  # a piece with that many squares isn't stuck
            out.append(_beat("worst", m["ply"], 0.35 + (0.25 - w["activity"]),
                             f"Question 3, least active piece · move {m['move_number']}", f"Your {w['piece']} was stuck",
                             f"On {w['square']} it reached {w['activity'] * 100:.0f}% of its squares, and it wasn't "
                             f"in your recorded thinking.{plan}", None, board, fill={sq: PURPLE}, frames=frames))
    return out


FREED_WITHIN = 3  # your own moves after the one where the piece was stuck


def _freed(c: Ctx, m: dict, sq: int) -> tuple[str, bool, bool] | None:
    """Did you move the stuck piece within your next few moves? (the move's label, whether it went where the engine's
    line put it). None if it stayed, or was only captured."""
    want = None
    line = ((m.get("q2") or {}).get("worst") or {}).get("engine_move")
    later = [x for x in c.moves if m["ply"] <= x["ply"] <= m["ply"] + 2 * FREED_WITHIN]
    for x in later:
        try:
            b = chess.Board(x["fen"])
            mv = b.parse_san(x["move_san"])
        except (ValueError, KeyError):
            return None
        if want is None and line:
            try:
                want = chess.Board(m["fen"]).parse_san(line).to_square if chess.Board(m["fen"]).piece_at(sq) else None
            except ValueError:
                want = -1
        if mv.from_square == sq:
            if (x.get("wp_loss") or 0) >= 0.05:
                return None  # it moved, but the move cost you: not a piece brought to life
            same = line is not None and x["move_san"].rstrip("+#") == line.rstrip("+#")
            return _label(x["ply"], x["move_san"]), same, x["ply"] == m["ply"]
    return None


def line_frames(board: chess.Board, line_san: str, square: int, color: str = PURPLE, first: str = "Stuck here",
                last: str = ": it comes to life") -> list[dict]:
    """The engine's line, move by move, starting with `square` marked."""
    frames = [{"fen": board.fen(), "arrow": None, "last": None, "fill": {square: color}, "cap": first}]
    b = board.copy(stack=False)
    for tok in re.sub(r"\d+\.(\.\.)?", " ", line_san).split():
        try:
            mv = b.parse_san(tok)
        except ValueError:
            break
        label = _label(2 * b.fullmove_number - (1 if b.turn == chess.WHITE else 0), b.san(mv))
        b.push(mv)
        frames.append({"fen": b.fen(), "arrow": None, "last": (mv.from_square, mv.to_square), "fill": {}, "cap": label})
    frames[-1]["cap"] += last
    return frames


PIECE_NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook",
              chess.QUEEN: "queen", chess.KING: "king"}


def _weak_line(board: chess.Board, w: dict, square: int, color: str) -> tuple[str, list[dict] | None]:
    """Why a weak square matters: the engine's line that uses it, shown move by move, and what the
    piece that lands there hits from it."""
    line = w.get("engine_line")
    if not line:
        return "", None
    start = board.copy(stack=False)
    if w.get("if_passed"):
        start.push(chess.Move.null())
    frames = line_frames(start, line, square, color, f"{w['square']}", "")
    end = chess.Board(frames[-1]["fen"])
    piece = end.piece_at(square)
    hits = ""
    if piece and piece.piece_type != chess.PAWN:
        targets = sorted((s for s in end.attacks(square) if end.piece_at(s) and end.piece_at(s).color != piece.color
                          and end.piece_at(s).piece_type != chess.PAWN),
                         key=lambda s: -VALUE_OF[end.piece_at(s).piece_type])
        if targets:
            hits = (f" From {w['square']} the {PIECE_NAME[piece.piece_type]} hits "
                    + _and([f"the {PIECE_NAME[end.piece_at(s).piece_type]} on {chess.square_name(s)}" for s in targets[:3]]) + ".")
        elif w["kind"] == "hole":
            hits = f" The {PIECE_NAME[piece.piece_type]} settles on {w['square']} and can't be driven away by a pawn."
    if w["kind"] != "hole":
        # "falls" only when the capture can't simply be taken back
        taken = piece is not None and not end.is_attacked_by(not piece.color, square)
        what = "pawn" if "pawn" in w["kind"] else w["kind"].split()[-1]
        hits = f" The {what} on {w['square']} falls." if taken else ""
    frames[-1]["cap"] += f": on {w['square']}"
    lead = "If you passed, the engine's line is" if w.get("if_passed") else "The engine's line:"
    return f" {lead} {line}.{hits}", frames


VALUE_OF = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 10}


def _and(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


MENTAL = {"tide", "gave_up", "instinct", "inner"}  # from psych.py: their own cards, not counted with "your thoughts"


def insights(c: Ctx) -> list[dict]:
    out = []
    named = any(w.get("you") for w in c.report["summary"].get("q2_list") or [])
    for i in c.report.get("insights") or []:
        ply = i.get("ply") or 0
        m = c.by_ply.get(ply)
        if i["kind"] == "named_worst" and named:
            continue  # the worst-piece card shows the same thing on the board
        far = re.search(r"\. (\d+) moves later, ", i["body"]) if i["kind"] == "called_it" else None
        if far and int(far.group(1)) > CALLED_WITHIN:
            continue  # a square marked that long before is more likely coincidence than foresight
        if i["kind"] == "instinct" and c.report.get("commentary"):
            continue  # in a commentary the first arrow is often a pointer for viewers, not a first idea
        frames = move_frames(c, mentioned_moves(c, i["body"]), predicted=i["kind"] == "read_plan") if c.played else []
        board = chess.Board(m["fen"]) if m and i["kind"] not in ("read_plan",) and not frames else None
        mental = i["kind"] in MENTAL
        move_no = m["move_number"] if m else (ply + 1) // 2 if ply else None
        eyebrow = ("The mental game" if mental else "Your thoughts") + (f" · move {move_no}" if move_no else "")
        if mental and not board and not frames and c.board_before(ply + 1) is not None:
            board = c.board_before(ply + 1)  # the position right after the moment
        out.append(_beat(i["kind"] if mental else "insight", ply, i.get("weight", 0.5) * (0.9 if mental else 0.75),
                         eyebrow, i["head"], _short(i["body"], 260), None, board, frames=frames))
    return out


CALLED_WITHIN = 4  # moves between marking a square and the move that landed on it


COSTLY_STEP = 0.05  # a move in a forcing run that gave away this much win chance cost something


def strike(c: Ctx) -> list[dict]:
    s = c.report.get("strike")
    if not s:
        return []
    if s.get("side"):
        board = c.board_before(s["ply"])
        arrows = []
        if board is not None:
            mv = c.game and list(c.game.mainline_moves())[s["ply"] - 1]
            arrows = [(mv.from_square, mv.to_square, ORANGE)] if mv else []
        good = s["side"] == "you" and s["outcome"] == "worked"
        text = s["text"]
        if s["side"] == "them" and c.played:  # did you draw their strike before they played it?
            san = c.boards[s["ply"] - 1].san(c.played[s["ply"] - 1]).rstrip("+#")
            mv = c.played[s["ply"] - 1]
            squares = f"{chess.square_name(mv.from_square)}-{chess.square_name(mv.to_square)}"
            ideas = {i.rstrip("+#") for m in c.moves if s["ply"] - 6 <= m["ply"] < s["ply"]
                     for i in m.get("drawn_opponent_ideas") or []}
            if san in ideas or squares in ideas:
                text += " You saw it coming: you'd drawn it."
        if s.get("break"):
            # the first pawn break can come before the strike or after it
            text += (" Earlier, " if s["break"].get("ply", 0) <= s["ply"] else " Later, ") + s["break"]["text"][0].lower() + s["break"]["text"][1:]
        eyebrow, title = f"First strike · move {s['move_number']}", "You struck first" if s["side"] == "you" else "They struck first"
        quote = c.quote(s["ply"]) if s["side"] == "you" else None
        first = c.by_ply.get(s["ply"]) or {}
        if s["side"] == "you" and s["outcome"] == "backfired" and (first.get("wp_loss") or 0) < COSTLY_STEP:
            # The move that started the run was fine: the ground went in the moves after it. Say which, and don't pin
            # the whole drop (or a remark made about an earlier move) on the first one.
            n = len([t for t in (s.get("line") or "").replace("...", ". ").split() if not t.rstrip(".").isdigit()])
            later = [m for m in c.moves if s["ply"] < m["ply"] < s["ply"] + n and (m.get("wp_loss") or 0) >= COSTLY_STEP]
            if later:
                cost = ", ".join(f"{_label(m['ply'], m['move_san'])} ({pct(m['wp_loss'])})" for m in later[:3])
                eyebrow, title = f"The game opens up · move {s['move_number']}", "The exchange was fine; the follow-up cost"
                text = (f"{s['move']} itself held the balance; the ground was lost in the moves after it: {cost}. "
                        f"It started a run of forcing moves ({s['line']}), over which your win chance went "
                        f"{pct(s['wp_from'])} → {pct(s['wp_to'])}.")
                quote = None
        beat = _beat("strike", s["ply"], 0.8 if good else 0.6, eyebrow, title, text, quote, board, arrows)
        beat["note"] = STRIKE_EXPLAIN
        return [beat]
    if s.get("decided_by"):
        beat = _beat("decided", s["ply"], 0.4, f"First strike · move {(s['ply'] + 1) // 2}", "No strike needed",
                     s["text"].removeprefix("None: "), None, c.board_before(s["ply"] + 1))
        beat["note"] = STRIKE_EXPLAIN
        return [beat]
    return []


def clock(c: Ctx) -> list[dict]:
    tt_moves = [m for m in c.moves if c.in_tt(m)]
    if not tt_moves:
        return []
    lost = sum(m["wp_loss"] for m in tt_moves)
    if lost < 0.1:
        return []
    first = tt_moves[0]
    return [_beat("clock", first["ply"], lost * 1.5, f"The clock · move {first['move_number']}", "The clock took over",
                  f"From move {first['move_number']} you had under {c.tt:.0f}s. "
                  + (f"{pct(lost)} of win chance went in those {len(tt_moves)} moves." if lost <= 1 else
                     f"Your win chance swung back and forth: the drops over those {len(tt_moves)} moves add up to more than a whole game."), c.quote(first["ply"]), stat=f"{first['clock_before']:.0f}s")]


def _few(x: float) -> str:
    """2.5 -> '2 or 3', 2 -> '2'."""
    return f"{int(x)} or {int(x) + 1}" if x != int(x) else f"{int(x)}"


FIZZLE = 0.03  # win chance their move handed back, from which it wasn't the problem with yours


def _fizzled(c: Ctx, m: dict) -> bool:
    """Their threat was played right after your move and lost them ground: your move wasn't worse because of it."""
    threat, nxt = (m.get("q3") or {}).get("threat_san"), c.by_ply.get(m["ply"] + 2)
    if not threat or not nxt or not c.played or m["ply"] >= len(c.played) or m.get("wp_after") is None:
        return False
    reply = c.boards[m["ply"]].san(c.played[m["ply"]])
    return reply.rstrip("+#") == threat.rstrip("+#") and (nxt.get("wp_before") or 0) - m["wp_after"] >= FIZZLE


def threat_gone(m: dict) -> bool:
    """Your move removed their threat: after it, the threatening move can no longer be played (you took the piece that
    would have made it, or the square it was going to). Such a move answered the threat, whatever else it cost."""
    threat = (m.get("q3") or {}).get("threat_san")
    if not threat or not m.get("fen") or not m.get("move_san"):
        return False
    try:
        board = chess.Board(m["fen"])
        passed = board.copy()
        passed.push(chess.Move.null())           # their threat is their move "if you passed"
        mv = passed.parse_san(threat)
        piece, target = passed.piece_at(mv.from_square), passed.piece_at(mv.to_square)
        board.push_san(m["move_san"])
        # still there: the same piece can make the same move, and what it was going to take hasn't moved away
        return not (board.is_legal(mv) and board.piece_at(mv.from_square) == piece and board.piece_at(mv.to_square) == target)
    except ValueError:
        return False


def reply_seen(c: Ctx, m: dict) -> str | None:
    """Their reply to move m, when you'd drawn or said it before playing m (seen, not answered)."""
    if not c.played or m["ply"] >= len(c.played):
        return None
    reply = c.boards[m["ply"]].san(c.played[m["ply"]])
    ideas = [x.split(" (")[0].rstrip("+#") for x in m.get("drawn_opponent_ideas") or []]
    return reply if reply.rstrip("+#") in ideas else None


def masters_way(c: Ctx) -> list[dict]:
    """The deciding moment next to how masters handle the same kind of moment: whether a good move
    you'd found got dropped, and how wide the search was (master_baseline.json, via masters.py)."""
    drop_m, cands_m, many_m = masters.rate("trust"), masters.rate("search_cands"), masters.rate("search_many")
    costly = [m for m in c.moves if m["mistake"] and not c.in_tt(m)]
    if not costly or drop_m is None:
        return []
    m = max(costly, key=lambda m: m["wp_loss"])
    drawn = list(dict.fromkeys(d["move_san"] for d in m.get("drawn_candidates", []) if d.get("move_san")))
    best, label = m.get("best_move_san"), _label(m["ply"], m["move_san"])
    dropped = bool(best) and best in drawn and best != m["move_san"]
    wide = len(drawn) >= 8
    if not dropped and not wide:
        return []
    k, n = ((c.history or {}).get("yours") or {}).get("trust", (0, 0))
    parts = []
    if dropped:
        title = "Masters keep the move they find"
        parts.append(f"At {label}, {best} was among the moves you drew, and you played {m['move_san']}. When a good move "
                     f"is among a master's recorded ideas, they play a clearly worse one only about {drop_m:.0%} of the time"
                     + (f"; across your games you do it {k / n:.0%} of the time ({k} of {n})." if n >= 10 else "."))
    else:
        title = "Masters look at fewer moves"
    if wide:
        parts.append(f"You drew {len(drawn)} moves here. Masters usually weigh {_few(cands_m)} at a time and go to 8 or more on "
                     f"about {many_m:.0%} of their moves: they narrow it down first, then calculate the two that matter.")
    board = chess.Board(m["fen"])
    arrows = [_arrow(board, m["move_san"], DARK_BLUE), _arrow(board, best, GREEN) if best else None]
    return [_beat("masters", m["ply"], m["wp_loss"] * 2.6 + 0.25, f"How masters do it · move {m['move_number']}", title,
                  " ".join(parts), None, board, arrows, stat=went(m["wp_before"], m["wp_after"]))]


# A pattern card's headline says the habit itself: "<when>, <what you do more or less of>".
PATTERN_WHEN = {  # (split, bucket): the situation, short enough for a headline (else the split's own label)
    ("clock", "more"): "With time in hand", ("clock", "less"): "Behind on the clock", ("clock", "even"): "Level on the clock",
    ("think_len", "long"): "On long thinks", ("think_len", "normal"): "At your usual pace",
    ("after_slip", "after"): "Right after a costly move", ("session", "fresh"): "In a first game",
    ("session", "after_loss"): "In the game after a loss", ("session", "after_win"): "In the game after a win",
}
PATTERN_HABIT = {  # measure: (when your rate there is higher than across all your moves, when it is lower)
    "q3": ("their threats get through more often", "their threats get through less often"),
    "best": ("a good move is among your arrows more often", "a good move is among your arrows less often"),
    "shown": ("you record more of your thinking", "you record less of your thinking"),
    "costly": ("you make more costly moves", "you make fewer costly moves"),
    "cands": ("you draw more candidate moves", "you draw fewer candidate moves"),
    "think": ("you take longer over a move", "you move faster"),
    "talk": ("you talk more", "you talk less"),
    "worried": ("you sound worried more often", "you sound worried less often"),
}
TIPS = {  # (split, bucket): what to try, when a pattern shows there
    ("after_slip", "after"): "After a costly move the position is new: let the last move go and look at the board as it is now.",
    ("situation", "behind"): "When you're losing, look for the move that makes it hardest for them, and keep checking their threats.",
    ("situation", "ahead"): "When you're winning, keep asking what they want: that's when attention tends to drop.",
    ("their_move", "forcing"): "After a capture or check, the natural reply is often right: check one alternative and their threat first.",
    ("critical", "critical"): "When only one move holds, that's where your time belongs: these are the moves that decide games.",
    ("mood", "worried"): "When you hear yourself worried, name the threat out loud: a real one needs an answer, a vague one costs time.",
    ("mood", "upbeat"): "When it feels good, check their best reply once more: that's when the tactic lands.",
    ("mood", "quiet"): "When you go quiet, say your candidate moves out loud: it brings the search back.",
    ("opponent", "stronger"): "Against stronger players, play your own process: the same checks as any game.",
    ("opponent", "weaker"): "Against weaker players the same checks still apply: their tactics work too.",
    ("session", "after_loss"): "After a loss, take a few minutes before the next game, or make it a slower one.",
    ("clock", "less"): "Behind on the clock, keep the same checks but shorter: a quick blunder-check beats a long think you can't afford.",
    ("clock", "more"): "With time in hand, spend it where it counts: on the moves where only one move holds.",
    ("think_len", "quick"): "Before a quick move, one question: what does their last move want?",
    ("think_len", "long"): "On a long think, decide what you're looking for first, and stop when you've found it.",
    ("threat", "threat"): "When they have a threat, answer it before your own plan, or check your plan still works after it.",
    ("threat", "none"): "With no threat to answer, it's your move to improve: find your least active piece.",
}


def patterns(c: Ctx) -> list[dict]:
    """A move in this game where one of your cross-game patterns (splits.py) showed: you against masters
    in that kind of moment, and what to try. Only when the pattern is clear across your games."""
    from . import splits

    out = []
    am = {r.get("ply"): r for r in c.analysis.get("moves", [])}

    def _clock(sec) -> str:
        sec = int(sec or 0)
        return f"{sec // 60}:{sec % 60:02d}"

    for hit in (c.history or {}).get("split_moments") or []:
        f, m = hit["finding"], c.by_ply.get(hit["ply"])
        if not m:
            continue
        label = _label(m["ply"], m["move_san"])
        blabel = dict(splits.SPLITS[f["split"]][1])[f["bucket"]]
        here = {"situation": f"Your win chance was {pct(m.get('wp_before') or 0)} before {label}.",
                "after_slip": f"{label} came right after a costly move.",
                "their_move": f"{label} answered their capture or check.",
                "critical": f"Only one move held at {label}" + (f": {m['best_move_san']}." if m.get("best_move_san") else "."),
                "opponent": f"{label}, against a {'stronger' if f['bucket'] == 'stronger' else 'weaker' if f['bucket'] == 'weaker' else 'similar'} player.",
                "session": (f"{label}, in the game after your last {'loss' if f['bucket'] == 'after_loss' else 'win'}."
                            if f["bucket"] in ("after_loss", "after_win") else f"{label}, in your first game of the sitting."),
                "clock": f"{label}, with {_clock(m.get('clock_before'))} on your clock" + (
                    f" against their {_clock(am.get(m['ply'], {}).get('opp_clock'))}." if am.get(m["ply"], {}).get("opp_clock") else "."),
                "colour": f"{label}, playing {f['bucket']}.",
                "think_len": f"{label} took {am.get(m['ply'], {}).get('time_spent', 0):.0f} seconds.",
                "threat": (f"At {label} they had a real threat" + (f": {m['q3']['threat_san']}." if (m.get('q3') or {}).get('threat_san') else ".")
                           if f["bucket"] == "threat" else f"At {label} they had no real threat."),
                "phase": f"{label}, in the {dict(opening='opening', middle='middlegame', endgame='endgame').get(f['bucket'], 'game')}."}.get(f["split"], "")
        t = c.tone.get(m["ply"])
        if f["split"] == "mood":
            here = f"Around {label} you said: “{t['quote']}”." if t and t.get("quote") else f"{blabel} at {label}."
        if f["key"] == "quality":
            # The moves themselves cost more in this situation: what this one cost, how long it took, and the count behind it.
            sit = PATTERN_WHEN.get((f["split"], f["bucket"]), blabel)
            spent, usual = am.get(m["ply"], {}).get("time_spent"), (c.timing or {}).get("usual")
            took = (f"You spent {spent:.0f} seconds on it; your usual move this game took {usual:.0f}."
                    if spent is not None and usual and f["split"] != "think_len" else "")
            q, qn, usual_fast = (tuple(f.get("quick") or ()) + (0, 0, None))[:3]
            # Were the costly ones rushed? Most moves are faster than a game's average move, so the costly ones are
            # compared with the other moves in the same situation, not with the average itself.
            pace = ""
            if qn >= 5 and usual_fast is not None and f["split"] != "think_len":   # (a long or quick think is its own pace)
                d = q / qn - usual_fast
                pace = (f" Of those {qn} costly moves, {q} were played faster than your average move ({q / qn:.0%}, against {usual_fast:.0%} "
                        f"of your other moves there): " + ("they were the quick ones, so time was there to use." if d >= 0.15 else
                                                           "you took longer over them than usual, so more time is not the answer." if d <= -0.15 else
                                                           "about the same pace as the rest, so speed does not explain them."))
            across = (f"Across your games, {f['k']} of your {f['n']} moves {sit[0].lower() + sit[1:]} cost 10% or more of your win chance "
                      f"({f['mine']:.0%}). For your other moves it is {f['rest_k']} of {f['rest_n']} ({f['base']:.0%}). "
                      + ("That is a clear difference." if f.get("clear") else
                         "That gap is unlikely to be chance, but with this few moves it could still shrink: a pattern to watch.")
                      + pace)
            body = " ".join(x for x in (f"{label} cost {pct(m.get('wp_loss') or 0)} of your win chance.", here, took, across,
                                        TIPS.get((f["split"], f["bucket"]), "")) if x)
            board = c.board_before(m["ply"])
            arrows = [_arrow(board, m["move_san"], DARK_BLUE), _arrow(board, m.get("best_move_san"), GREEN)
                      if m.get("best_move_san") and m.get("best_move_san") != m["move_san"] else None] if board else []
            out.append(_beat("pattern", m["ply"], (m.get("wp_loss") or 0) * 2.4 + 0.3,
                             f"Your pattern · move {m['move_number']}", f"{sit}, your moves cost more", body,
                             t.get("quote") if t and f["split"] != "mood" else None, board, arrows,
                             stat=went(m["wp_before"], m["wp_after"]) if m.get("wp_before") is not None and m.get("wp_after") is not None else None))
            continue
        threat = ((m.get("q3") or {}).get("threat_san") or "").strip()
        held = (m.get("wp_loss") or 0) < 0.03
        # what happened on this move, said first and with the move in it: the card opens on the evidence
        what = {"q3": f"At {label} their threat{' ' + threat if threat else ''} went unstopped.",
                "best": (f"At {label} no good move was among the arrows you drew" + (": the move you played held, but it wasn't one of them."
                         if held else f"; the engine's best was {m.get('best_move_san')}." if m.get("best_move_san") else ".")),
                "shown": f"Nothing was drawn or said for {label}.",
                "costly": f"{label} cost {pct(m.get('wp_loss') or 0)} of your win chance.",
                "talk": f"You went quiet for {label}." if not t or t.get("mood") == "quiet" else f"You talked {label} through.",
                "worried": f"You sounded worried at {label}: “{t['quote']}”." if t and t.get("mood") == "worried" and t.get("quote")
                else ""}.get(f["key"], "")
        if f["key"] not in ("q3", "costly") and (m.get("wp_loss") or 0) >= 0.05:
            what += f" {m['move_san']} cost {pct(m['wp_loss'])} of your win chance."
        sit = PATTERN_WHEN.get((f["split"], f["bucket"]), blabel)
        more = (f.get("mine") or 0) > (f.get("base") or 0)
        habit = PATTERN_HABIT[f["key"]][0 if more else 1]
        # the numbers behind the headline, each one named: this situation, all your moves, and the masters' two
        fm, n = splits._fmt, f.get("n")
        across = (f"Across your games: {splits.MEASURES[f['key']][0].lower()}, {fm(f['key'], f['mine'])} {sit[0].lower() + sit[1:]}"
                  f"{f' ({n} moves)' if n else ''} against {fm(f['key'], f['base'])} across all your moves. "
                  f"Masters: {fm(f['key'], f['masters'])} in the same situation against {fm(f['key'], f['masters_all'])} overall."
                  if f.get("masters") is not None and f.get("mine") is not None else f"Across your games, {f['text'][0].lower() + f['text'][1:]}")
        body = " ".join(x for x in (what, here, across, TIPS.get((f["split"], f["bucket"]), "")) if x)
        board = c.board_before(m["ply"])
        arrows = [_arrow(board, m["move_san"], DARK_BLUE), _arrow(board, m.get("best_move_san"), GREEN)
                  if m.get("best_move_san") and m.get("best_move_san") != m["move_san"] else None] if board else []
        out.append(_beat("pattern", m["ply"], (m.get("wp_loss") or 0) * 2.4 + 0.3,
                         f"Your pattern · move {m['move_number']}", f"{sit}, {habit}", body,
                         t.get("quote") if t and f["split"] != "mood" else None, board, arrows,
                         stat=went(m["wp_before"], m["wp_after"]) if m.get("wp_before") is not None and m.get("wp_after") is not None else None))
    return out


SOURCES = (turning_point, rushed, moods, comfortable, trust, threat_late, threats, weaknesses, worst_piece, insights, strike, clock,
           masters_way, patterns)


def decisive(c: Ctx) -> bool:
    """Did one move decide the game? Costly enough on its own and most of everything you lost."""
    costly = [m["wp_loss"] for m in c.moves if m["mistake"]]
    return bool(costly) and max(costly) >= DECISIVE_LOSS and max(costly) >= DECISIVE_SHARE * sum(costly)


LOST_AT, LOST_STAYS = 0.27, 0.33   # win chance at or under LOST_AT, and never above LOST_STAYS again: the game was decided
LOST_KEEP = ("decided", "strike", "clock")   # moments that say how the game was lost stay, wherever they fall


def lost_from(c: Ctx) -> int | None:
    """The ply from which a lost game was already lost: your win chance before that move was at most LOST_AT and
    never rose above LOST_STAYS again. None when the game wasn't lost, or was never that far gone. What you played
    from there didn't change the result, so the story doesn't make a moment of it."""
    g = c.report["game"]
    res = g.get("result")
    if res not in ("1-0", "0-1") or (res == "1-0") == (g.get("my_color") == "white"):
        return None
    start = None
    for m in sorted(c.moves, key=lambda m: m["ply"]):
        if m["wp_before"] > LOST_STAYS:
            start = None
        elif start is None and m["wp_before"] <= LOST_AT:
            start = m["ply"]
    return start


def live_beats(c: Ctx, beats: list[dict]) -> list[dict]:
    """The beats without those from after a lost game was already lost (lost_from). If that would leave nothing to
    tell, they all stay: a game lost from early on still gets its story."""
    at = lost_from(c)
    if at is None:
        return beats
    kept = [b for b in beats if b["ply"] < at or b["kind"] in LOST_KEEP]
    return kept if any(b["kind"] != "masters" and b["score"] >= MIN_SCORE for b in kept) else beats


def pick(beats: list[dict], n: int = MAX_BEATS) -> list[dict]:
    """The best beats: one per move and one per kind (insights count by their own heads), each
    carrying at least RELATIVE of the top moment's weight."""
    chosen, plies, kinds = [], set(), set()
    ranked = sorted(beats, key=lambda b: -b["score"])
    floor = max(MIN_SCORE, RELATIVE * ranked[0]["score"]) if ranked else MIN_SCORE
    for b in ranked:
        if b["score"] < floor:
            break
        key = b["kind"] if b["kind"] != "insight" else "insight:" + b["title"]
        if b["kind"] == "masters":
            continue  # (added below, after its moment)
        if b["ply"] in plies or key in kinds:
            continue
        if b["kind"] == "insight" and sum(x["kind"] == "insight" for x in chosen) >= 2:
            continue
        chosen.append(b)
        plies.add(b["ply"])
        kinds.add(key)
        if len(chosen) == n:
            break
    # The masters card comes on top of the n, right after the moment it's about, when that made the cut.
    mb = max((b for b in beats if b["kind"] == "masters"), key=lambda b: b["score"], default=None)
    if mb and mb["ply"] in plies:
        chosen.append(mb)
    return sorted(chosen, key=lambda b: (b["ply"], b["kind"] == "masters"))


# ---------------------------------------------------------------- focus for next game

FOCUS = {
    "q3": ("Ask: what does my opponent want?", "Question 1, their idea",
           "When their move changes something, draw one arrow for the move they most want to play next."),
    "candidates": ("Find a second candidate", "Question 4, candidates",
                   "When there's time and the position isn't forced, draw a second, different move before you choose."),
    "trust": ("Trust your candidates", "Instinct vs calculation",
              "Explore a promising idea, look for a concrete reason against it, and when there isn't one, play it."),
    "q1": ("Ask: where are the weaknesses?", "Question 2, weaknesses",
           "Before a pawn move, circle the squares it stops guarding, on both sides."),
    "q2": ("Ask: which piece is doing least?", "Question 3, least active piece",
           "Make one of your candidates a move that brings your least active piece into play: that's how strong "
           "players answer this one."),
    "play_on": ("Play it out", "Your mindset",
                "When it feels lost, find the most stubborn move and keep thinking the same way: let the board "
                "decide it's over, not the mood."),
    "inner": ("Notice, don't judge", "Your mindset",
              "When a move goes wrong, say what happened in one plain sentence ('this drops the knight') and go "
              "back to the board. No verdicts on yourself."),
    "check": ("Look once more before you let go", "Blunder check",
              "Before you release the piece, ask one question: what does this move allow?"),
    "ahead": ("Stay alert when you're winning", "When you're ahead",
              "When the game is going your way and something changes, ask what their checks, captures and threats "
              "are. A good position is where their tactics hide."),
    "sharp": ("Slow down when it's sharp", "Time usage",
              "After a capture, a check or a surprise, ask before you move: is there only one move here? "
              "If there is, that's where your time goes."),
    "time": ("Bank time early", "Time usage",
             "Move faster in quiet positions before move 20, and spend the time where the game is sharp."),
    "input": ("Show your thinking", "Getting started",
              "Draw an arrow for each move you consider, theirs and yours, and say one sentence a move: a line, "
              "an opinion or how you feel."),
}
GUIDE = "https://thoughtcoach.org/play"  # how to draw and talk while you play
INPUT_MIN_MOVES, INPUT_SHARE = 10, 0.3  # under 30% of your moves with a thought: that comes first


def _thin_input(c: Ctx) -> str | None:
    """Why the review saw too little of your thinking to judge it, or None if it saw enough."""
    calm = [m for m in c.moves if not c.in_tt(m)]
    n = c.report["summary"].get("moves_with_thoughts", 0)
    if len(calm) < INPUT_MIN_MOVES or n >= INPUT_SHARE * len(calm):
        return None
    if not n:
        return ("Your game was recorded, but almost no arrows or words came through, so there weren't enough recorded ideas "
                "for a thinking comparison: only your moves could be reviewed. Next game, draw an arrow for each move "
                "you're seriously considering when a position needs a real decision.")
    return (f"Your game was recorded, but only {n} of your {len(calm)} moves had an arrow or words behind them: not "
            f"enough recorded ideas for a detailed thinking comparison. Next game, draw your two or three candidates "
            f"whenever a position needs a real decision.")


def record_tip(c: Ctx) -> str | None:
    """One sentence for the focus when one way of showing your thinking was barely used this game: voice was on but
    words about a move came through on few moves, or arrows were drawn on few moves. Counted over the moves outside
    time trouble, with the same share as _thin_input; None when both were used enough or the game is short."""
    calm = [m for m in c.moves if not c.in_tt(m)]
    if len(calm) < INPUT_MIN_MOVES or not c.windows:   # (no record of what was drawn or said: nothing to count)
        return None

    def n_with(source: str) -> int:
        return sum(1 for m in calm if any(sh.get("source", "arrow") == source for sh in (c.windows.get(m["ply"]) or {}).get("shapes", [])))

    words, arrows = n_with("voice"), n_with("arrow")
    if c.report.get("voice") == "on" and words < INPUT_SHARE * len(calm):
        return (f"Voice was on, but words about a move came through on only {words} of your {len(calm)} moves: next game, say one "
                "sentence a move, a line or what you think of the position.")
    if arrows < INPUT_SHARE * len(calm):
        return (f"Arrows were drawn on only {arrows} of your {len(calm)} moves: next game, draw one for each move you "
                "consider, theirs and yours.")
    return None


def aagaard_causes(c: Ctx) -> dict[str, list]:
    """Costly moves where the good move never came up, explained by one of Aagaard's questions:
    "q2" when the best move was the one that improves your worst piece and you never named it,
    "q1" when the engine's line went after a weakness you never marked. [(move, weakness/piece)]."""
    out: dict[str, list] = {"q1": [], "q2": []}
    for m in c.moves:
        if not m.get("mistake") or m.get("gap") not in ("missed_candidate", "no_thoughts") or c.in_tt(m):
            continue
        best = (m.get("best_move_san") or "").rstrip("+#")
        worst = (m.get("q2") or {}).get("worst")
        if worst and not worst.get("you") and best and (worst.get("engine_move") or "").rstrip("+#") == best:
            out["q2"].append((m, worst))
            continue
        weak = [w for w in (m.get("q1") or {}).get("weaknesses", []) if not w.get("you") and not w.get("created_by")]
        if weak:
            out["q1"].append((m, weak[0]))
    return out


TRUE_MISTAKE = 0.10  # in a game you won, a move that cost this much (and didn't leave you still winning) is worth a focus
STILL_WON = 0.90
KEEP_Q3, KEEP_CANDS, KEEP_STEADY = 0.75, 0.5, 0.85  # shares from which a habit counts as having worked this game


def _won(c: Ctx) -> bool:
    g = c.report["game"]
    return g.get("result") == ("1-0" if g.get("my_color") == "white" else "0-1")


def worked(c: Ctx) -> dict | None:
    """What went right in a game you won, counted from the review: the habit to keep. The clearest of: their threats
    answered, the best move in your recorded thinking, their moves predicted, or simply steady moves. None when the
    game wasn't won or nothing stands out."""
    if not _won(c) or not c.moves:
        return None
    s, found = c.report["summary"], []
    n, k = s.get("q3_real_threats") or 0, s.get("q3_handled") or 0
    if n >= 4 and k / n >= KEEP_Q3:
        found.append((k / n, {"title": "You dealt with their threats", "why": f"You answered {k} of their {n} real threats in this game.",
                              "habit": "Keep asking what your opponent wants before you choose your move."}))
    n, k = s.get("q4_positions") or 0, s.get("q4_best_considered") or 0
    if n >= 8 and k / n >= KEEP_CANDS:
        found.append((k / n + 0.25, {"title": "The best move was in your thinking",
                                     "why": f"On {k} of {n} moves the engine's best was among the moves you drew or said.",
                                     "habit": "Keep drawing more than one candidate before you choose."}))
    plan = next((i for i in c.report.get("insights") or [] if i.get("kind") == "read_plan"), None)
    share = re.search(r"(\d+) of the (\d+) different", (plan or {}).get("body") or "")
    if plan and share and int(share.group(1)) >= 4:  # (a couple of right guesses isn't a habit that worked)
        found.append((0.4 + int(share.group(1)) / max(1, int(share.group(2))), {"title": plan["head"], "why": plan["body"], "habit": "Keep predicting their next move before they play it."}))
    steady = sum(1 for m in c.moves if (m.get("wp_loss") or 0) < 0.03)
    if len(c.moves) >= 10 and steady / len(c.moves) >= KEEP_STEADY:
        found.append((steady / len(c.moves) - 0.2, {"title": "Steady moves all game",
                                                    "why": f"{steady} of your {len(c.moves)} moves kept the engine's evaluation (within 3%).",
                                                    "habit": "Keep the same pace and the same checks: they held up from start to finish."}))
    return max(found, key=lambda x: x[0])[1] if found else None


def true_mistakes(c: Ctx) -> list[dict]:
    """The moves of a won game that really cost something: a clear drop that didn't leave you winning anyway."""
    return [m for m in c.moves if (m.get("wp_loss") or 0) >= TRUE_MISTAKE and (m.get("wp_after") if m.get("wp_after") is not None else 0) < STILL_WON]


def focus(c: Ctx, history: dict | None = None) -> dict:
    f = _focus(c, history)
    w = worked(c)
    if not w or f["key"] == "input":
        return f
    if true_mistakes(c):  # a win with real mistakes: they stay the focus, and what worked is said with it
        return {**f, "worked": w}
    # a win with no real mistake: the focus is to keep doing what worked
    return {"key": "keep", "title": "Keep doing this: " + w["title"][0].lower() + w["title"][1:], "tag": "What worked", "habit": w["habit"],
            "why": w["why"] + " No move of yours cost enough in this game to be worth a focus of its own.", "across": None, "worked": w}


def _focus(c: Ctx, history: dict | None = None) -> dict:
    s = c.report["summary"]
    by = {k: v.get("wp_lost", 0) for k, v in s.get("by_gap", {}).items()}
    made = sum(m["wp_loss"] for m in c.moves
               if any(w.get("created_by") for w in (m.get("q1") or {}).get("weaknesses", [])))
    worst_missed = sum(1 for w in s.get("q2_list") or [] if not w.get("you"))
    score = {"q3": by.get("opponent_idea", 0), "candidates": by.get("missed_candidate", 0) + by.get("no_thoughts", 0),
             "trust": by.get("wrongly_rejected", 0), "time": by.get("time_trouble", 0), "q1": made,
             "q2": 0.03 * worst_missed,
             "check": 0.8 * sum(i.get("loss", 0) for i in c.report.get("insights") or [] if i["kind"] == "hindsight"),
             "play_on": sum(0.5 * (i["wp"] - 0.15) for i in c.report.get("insights") or [] if i["kind"] == "gave_up"),
             "inner": sum(0.5 * i.get("loss", 0) for i in c.report.get("insights") or [] if i["kind"] == "inner")}
    # The good move never came up: if one of Aagaard's questions explains why, it is that question's.
    causes = aagaard_causes(c)
    for q in ("q1", "q2"):
        lost = sum(m["wp_loss"] for m, _ in causes[q])
        score[q] += lost
        score["candidates"] -= lost
    # A costly move played fast where only one move held: the time is the cause (an unseen threat
    # or a missed weakness / worst piece stays with its question).
    explained = {m["ply"] for q in causes.values() for m, _ in q}  # plies a cause already explains
    # Comfortable, then caught: a costly move while you were winning (ahead.py).
    score["ahead"] = 0.0
    for m in c.caught:
        if m["ply"] in explained:
            continue
        score["ahead"] += m["wp_loss"]
        gap = c.by_ply.get(m["ply"], {}).get("gap")
        if gap == "wrongly_rejected":
            score["trust"] -= m["wp_loss"]
        elif gap in ("missed_candidate", "no_thoughts"):
            score["candidates"] -= m["wp_loss"]
        explained.add(m["ply"])
    score["sharp"] = 0.0
    for p in c.timing["rushed"]:
        if p["ply"] in explained or p["gap"] in ("opponent_idea", "time_trouble"):
            continue
        score["sharp"] += p["wp_loss"]
        if p["gap"] == "wrongly_rejected":
            score["trust"] -= p["wp_loss"]
        elif p["gap"] in ("missed_candidate", "no_thoughts"):
            score["candidates"] -= p["wp_loss"]
    reassigned = explained | {p["ply"] for p in c.timing["rushed"]}

    def costly(*gaps) -> list:
        return [m for m in c.moves if m["mistake"] and m.get("gap") in gaps and m["ply"] not in reassigned]

    made_moves = [m for m in c.moves if m["mistake"]
                  and any(w.get("created_by") for w in (m.get("q1") or {}).get("weaknesses", []))]
    why = {"q3": f"Threats left unstopped: {_tally(costly('opponent_idea'))}.",
           "candidates": f"Moves where the good move wasn't in your recorded thinking: {_tally(costly('missed_candidate', 'no_thoughts'))}.",
           "trust": f"Good moves you recorded and then dropped: {_tally(costly('wrongly_rejected'))}.",
           "time": f"Moves in time trouble: {_tally([m for m in c.moves if m['mistake'] and m.get('gap') == 'time_trouble'])}.",
           "sharp": "",
           "ahead": "",
           "q1": f"Weaknesses your own moves created: {_tally(made_moves)}.",
           "q2": f"{worst_missed} passive piece{'s' * (worst_missed != 1)} didn't appear in your arrows or words.",
           "play_on": next((f"You called it lost while the engine still gave you {pct(i['wp'])}." for i in
                            c.report.get("insights") or [] if i["kind"] == "gave_up"), ""),
           "inner": "The judging voice cost you more than the position did.",
           "check": "You found the right idea, out loud, just after moving: " + next(
               (f"{i['count']} time{'s' * (i['count'] != 1)}." for i in
                c.report.get("insights") or [] if i["kind"] == "hindsight"), "")}
    thin = _thin_input(c)
    if thin:
        title, tag, habit = FOCUS["input"]
        if c.report.get("voice") != "on":   # talking is only suggested to someone who has voice on
            habit = "Draw an arrow for each move you consider, theirs and yours."
        return {"key": "input", "title": title, "tag": tag, "habit": habit, "why": thin, "across": None}
    hist = history or {}
    for k, share in hist.get("share", {}).items():
        score[k] = score.get(k, 0) + 0.15 * share
    # Where you're furthest from masters across your games (masters.py) leans a little toward that
    # habit; level with masters or better adds nothing.
    for k, ratio in hist.get("vs_masters", {}).items():
        if k in score:
            score[k] += 0.05 * min(2.0, max(0.0, ratio - 1))
    key = max(score, key=score.get)
    title, tag, habit = FOCUS[key]
    across = hist.get("note", {}).get(key)
    reason = why[key]
    if key == "ahead" and c.caught:
        m = c.caught[0]
        reason = (f"At {_label(m['ply'], m['move_san'])} you were at {pct(m['wp_before'])} and took {m['time']:.0f} s; "
                  f"{m['reply'] or 'their reply'} took it to {pct(m['wp_after'])}.")
        said = [r for r in c.tone.values() if r["mood"] == "upbeat" and r["quote"] and m["ply"] - 4 <= r["ply"] <= m["ply"]]
        if said:
            reason += f" Just before, you'd said “{said[-1]['quote']}”."
        sw = (history or {}).get("swindled")
        # a game you were swindled in: what your swindled games have in common comes before the general ahead-or-level figures
        across = swindled.sentence(sw) if sw and swindled.giveback(c.analysis, c.report["game"]) else (history or {}).get("ahead")
    if key == "q3":
        worst = max(costly("opponent_idea"), key=lambda m: m["wp_loss"], default=None)
        seen = reply_seen(c, worst) if worst else None
        if seen:  # you saw it; the move didn't answer it
            title, tag = "Answer the threat you saw", "Question 1, their idea"
            habit = ("When you've drawn their threat, play it on the board in your head after your chosen move: "
                     "does your move still hold? Check where your pieces go after it.")
            reason = (f"At {_label(worst['ply'], worst['move_san'])} you'd drawn their {seen}, and it came next: "
                      f"your win chance went {move_went(worst)}.")
            m3 = masters.rate("q3")
            if m3 is not None:
                across = (f"Masters leave about {m3:.0%} of real threats unstopped, through this same review. You'd "
                          f"seen this one: answering it is where this game went.")
    if key == "sharp" and c.timing["rushed"]:
        p = c.timing["rushed"][0]
        reason = (f"At {timing.label(p, c.white)} only {p['best']} held, and you took {p['time']:.0f} s. "
                  f"Your win chance went {went(p['wp_before'], p['wp_after'])}.")
        long = next((q for q in c.timing["lingered"] if q["ply"] < p["ply"]), None)
        if long:
            reason += f" You'd spent {long['time']:.0f} s on {timing.label(long, c.white)}, where several moves were fine."
    if key in ("q1", "q2") and causes[key]:
        m, w = max(causes[key], key=lambda x: x[0]["wp_loss"])
        move, cost = _label(m["ply"], m["move_san"]), f"took your win chance from {pct(m['wp_before'])} to {pct(m['wp_after'])}"
        if key == "q2":
            reason = (f"At {move} the best move was {w['engine_move']}, bringing your {w['piece']} on {w['square']} "
                      f"into the game. It doesn't appear in your arrows or words, and {m['move_san']} {cost}.")
        else:
            whose = "their" if w["side"] == "theirs" else "your"
            reason = (f"At {move} the engine's best line went after {whose} {w['kind']} on {w['square']}, which "
                      f"none of your arrows or words pointed at. {m['move_san']} {cost}.")
            if w["side"] == "theirs":
                habit = ("Every few moves, circle the weakest point in their camp (a hole, a loose piece, a pawn "
                         "no pawn can defend) and aim a candidate at it.")
            else:
                habit = "Every few moves, circle the weakest point in your own camp, and ask how they would get at it."
    if key == "candidates":
        # Plenty of candidates, but the move that mattered was a forcing one you never looked at:
        # the habit isn't "more moves", it's checking the forcing ones first.
        worst = max((m for m in c.moves if m.get("gap") == "missed_candidate"), key=lambda m: m["wp_loss"], default=None)
        drawn = [d for d in (worst or {}).get("drawn_candidates", []) if d.get("legal")]
        best = (worst or {}).get("best_move_san") or ""
        if worst and len(drawn) >= 2 and ("+" in best or "x" in best or "#" in best):
            kind = "check" if "+" in best or "#" in best else "capture"
            title, tag = "Checks, captures and threats first", "Candidate moves"
            habit = "Before choosing, run through every check and capture, for both sides. It takes ten seconds."
            reason = (f"At {_label(worst['ply'], worst['move_san'])} you drew or said {len(drawn)} moves, but not "
                      f"{best}, a {kind}. {worst['move_san']} took your win chance from {pct(worst['wp_before'])} to "
                      f"{pct(worst['wp_after'])}.")
    tip = record_tip(c)  # one way of showing your thinking was barely used: said with the habit, the finding stays
    return {"key": key, "title": title, "tag": tag, "habit": habit + (" " + tip if tip else ""), "why": reason, "across": across,
            **({"record_tip": tip} if tip else {})}


def _tally(ms: list[dict]) -> str:
    """'3 times this game, the worst 22... Nf4 (75% → 56%)'."""
    if not ms:
        return "none this game"
    worst = max(ms, key=lambda m: m["wp_loss"])
    n = len(ms)
    head = "once this game" if n == 1 else f"{n} times this game, the worst"
    return f"{head} {_label(worst['ply'], worst['move_san'])} ({move_went(worst)})"



def history_from_profile(p: dict) -> dict:
    """Cross-game shares of the win chance lost by cause, and a sentence per focus, from profile.compute."""
    total = sum(v for _, v in p.get("gaps", [])) or 1
    g = dict(p.get("gaps", []))
    share = {"q3": g.get("opponent_idea", 0) / total, "candidates": (g.get("missed_candidate", 0) + g.get("no_thoughts", 0)) / total,
             "trust": g.get("wrongly_rejected", 0) / total, "time": g.get("time_trouble", 0) / total}
    n = len(p.get("games", []))
    q = p.get("questions", {})
    cause = {"q3": "threats left unstopped", "candidates": "moves where the good move wasn't in your recorded thinking",
             "trust": "good moves you recorded and then dropped", "time": "moves in time trouble"}
    note = {k: f"Across your {n} games, {cause[k]} account for {pct(v)} of all the win chance you've lost."
            for k, v in share.items() if v and n >= 2}  # one game isn't a pattern
    if q.get("q3", [0, 0])[1] and n >= 2:
        real = q["q3"][1]
        stopped = q["q3"][0] + p.get("q3_handled", 0)  # named, or answered without a word
        note["q3"] = (f"Across your {n} games you stopped {stopped} of {real} real threats against you: "
                      f"{bayes.span(stopped, real)}.")
    if q.get("q1", [0, 0])[1] and n >= 2:
        note["q1"] = f"Across your {n} games you pointed at {q['q1'][0]} of {q['q1'][1]} weaknesses: {bayes.span(*q['q1'])}."
    if q.get("q2", [0, 0])[1] and n >= 2:
        note["q2"] = f"Across your {n} games you noticed {q['q2'][0]} of {q['q2'][1]} worst pieces: {bayes.span(*q['q2'])}."
    truths = []
    if n >= 3:
        from .profile import findings

        strong, weak = findings(p)
        sure = [dict(f, good=f in strong) for f in strong + weak if f.get("sure") is not None]
        truths = sorted(sure, key=lambda f: -f["sure"])[:3]
    al = p.get("ahead")
    return {"share": share, "note": note, "truths": truths, "games": n,
            "ahead": ahead.sentence(al) if al else None}


# ---------------------------------------------------------------- putting it together


def build(report: dict, analysis: dict, thinking: dict | None, game: chess.pgn.Game | None,
          history: dict | None = None) -> dict:
    c = Ctx(report, analysis, thinking, game)
    c.history = history
    c.ahead_note = (history or {}).get("ahead")
    one = decisive(c)
    every = live_beats(c, [b for src in SOURCES for b in src(c)])
    beats = pick(every, DECISIVE_BEATS if one else MAX_BEATS)
    # Your voice gets a say: when it told something on its own and no such moment made the cut,
    # the strongest one is added.
    voiced = [b for b in every if b["kind"] in VOICE_KINDS and b["score"] >= MIN_SCORE]
    if voiced and not any(b["kind"] in VOICE_KINDS for b in beats):
        best = max(voiced, key=lambda b: b["score"])
        if best["ply"] not in {b["ply"] for b in beats}:
            beats = sorted(beats + [best], key=lambda b: b["ply"])
    # So does a pattern of yours across games (splits.py): the strongest moment where it showed here.
    pats = [b for b in every if b["kind"] == "pattern" and b["ply"] not in {x["ply"] for x in beats}]
    if pats and not any(b["kind"] == "pattern" for b in beats):
        beats = sorted(beats + [max(pats, key=lambda b: b["score"])], key=lambda b: b["ply"])
    # A study chapter to go deeper, for cards whose position a lichess course teaches.
    studies.attach(beats, lambda b: chess.Board(b["fen"]) if b.get("fen")
                   else c.boards[b["ply"] - 1] if 0 < b["ply"] <= len(c.boards) else None)
    # At most two of the moments are offered as an exercise first: your own costly decisions, with time to think
    # (the same positions the training picks, so the link finds them).
    from .training import MIN_LOSS
    tries = []
    for b in beats:
        m = c.by_ply.get(b.get("ply"))
        if m and m.get("fen") and not c.in_tt(m) and (m.get("wp_loss") or 0) >= MIN_LOSS and b["ply"] not in tries:
            tries.append(b["ply"])
    # A card that follows "what would you play here?" answers that question, whatever else it is about: its board
    # shows the move you played and the engine's best, and the card names the best move. (A card about their threat
    # used to follow the question showing only what they wanted.)
    for b in beats:
        m = c.by_ply.get(b.get("ply"))
        if b["ply"] not in tries[:MAX_TRIES] or not m or not b.get("fen") or b.get("frames"):
            continue
        board, cols = chess.Board(m["fen"]), {a[2] for a in b["arrows"]}
        best = m.get("best_move_san")
        if best and best != m["move_san"] and not cols & {GREEN, GREEN_DRAWN, SLATE}:
            if DARK_BLUE not in cols:
                b["arrows"] += [a for a in [_arrow(board, m["move_san"], DARK_BLUE)] if a]
            b["arrows"] += [a for a in [_arrow(board, best, GREEN)] if a]
    worst = max((m for m in c.moves if m["mistake"]), key=lambda m: m["wp_loss"], default=None)
    decided_by = _label(worst["ply"], worst["move_san"]) if one and worst else None
    g = report["game"]
    me, them = (g["white"], g["black"]) if g["my_color"] == "white" else (g["black"], g["white"])
    arrows = said = 0
    for w in c.windows.values():
        for sh in w.get("shapes", []):
            if sh.get("source") == "voice":
                said += 1
            elif sh.get("source") == "arrow":
                arrows += 1
    res = g.get("result", "*")
    won = (res == "1-0") == (g["my_color"] == "white") and res in ("1-0", "0-1")
    outcome = "a draw" if res == "1/2-1/2" else "a win" if won else "a loss"
    curve = [(r["ply"], 1.0 if r["move_san"].endswith("#") else r["wp_after"])
             for r in analysis.get("moves", []) if r.get("wp_after") is not None]
    return {"id": g["id"], "me": me, "them": them, "color": g["my_color"], "tc": g.get("time_control"),
            "result": res, "outcome": outcome, "arrows": arrows, "said": said,
            "moves_with_thoughts": report["summary"].get("moves_with_thoughts", 0), "beats": beats,
            "curve": curve, "focus": focus(c, history), "orientation": c.me, "decided_by": decided_by,
            "type": classify(analysis, g), "voice": voice_card(c), "plies": _plies(c), "last_focus": (history or {}).get("last_focus"),
            "badges": {str(p): b["primary"] for p, b in badges.of_report(report).items()},
            "marks": {str(m["ply"]): {"all": (badges.of_report(report).get(m["ply"]) or {}).get("all", []),
                                      "rejected": (m.get("q4") or {}).get("wrongly_rejected") or [],
                                      "threat": (m.get("q3") or {}).get("threat_san"), "played": m["move_san"],
                                      "threat_fizzled": _fizzled(c, m) or threat_gone(m)}
                      for m in report.get("moves", []) if not m.get("skipped")},
            "voice_off": report.get("voice") == "off", "tries": tries[:MAX_TRIES], "date": g.get("date"), "time": g.get("time"),
            "try_fen": {ply: c.by_ply[ply]["fen"] for ply in tries[:MAX_TRIES]},
            # the answer to "what would you play here?", for a card that can't draw it (an animated or a voice card)
            "try_best": {ply: c.by_ply[ply].get("best_move_san") for ply in tries[:MAX_TRIES]
                         if c.by_ply[ply].get("best_move_san") and c.by_ply[ply].get("best_move_san") != c.by_ply[ply].get("move_san")},
            "truths": [{"head": f["head"], "body": f["body"], "sure": f["sure"], "n": f["n"], "good": f["good"]}
                       for f in (history or {}).get("truths", [])], "games": (history or {}).get("games"),
            "style": style.compare((history or {}).get("style"), report),
            "style_map": style.place((history or {}).get("style"), report),
            "sins": {**sins.game(report, analysis), "across": (history or {}).get("sins")},  # the seven sins: this game, your games
            "slipped": benchmarks.slipped(report, analysis),  # clearly winning in this game, and not won
            "style_more": {k: (history or {}).get(k) for k in ("style_talk", "style_trail", "style_works", "style_this_talk")}}


X_MAX = 0.8  # the map's wide axis runs 0-80% (no one draws 4+ arrows on every decision)
STYLE_COLOR = {"sv": "#38d9a9", "cr": "#ff922b", "gu": "#4dabf7", "hu": "#f783ac"}


def _style_map(sm: dict, more: dict | None = None) -> str:
    """Your thinking style as a map: how wide you look (across) against what you look at first (up and down), split
    into four styles at the masters' average. Your usual is a white dot in its likely box, this game a yellow one.
    Hover or tap a style for what it means; the panel under the map says what this game was."""
    # Centred on the masters' average, so the four styles are the same size: each side of the centre has its own scale
    # (left 0% -> centre, right centre -> X_MAX; up centre -> 100%, down centre -> 0%). Which style and which side of
    # the masters stay true; distances aren't comparable across the centre, which is why the axes carry no numbers.
    bc, tc = sm["centre"]["breadth"], sm["centre"]["their_first"]

    def x(v):
        v = min(max(v, 0), X_MAX)
        return v / bc * 50 if v <= bc else 50 + (v - bc) / (X_MAX - bc) * 50

    def y(v):
        v = min(max(v, 0), 1)
        return 50 - (v - tc) / (1 - tc) * 50 if v >= tc else 50 + (tc - v) / tc * 50

    cx, cy = x(sm["centre"]["breadth"]), y(sm["centre"]["their_first"])
    areas = {"sv": (cx, 0, 100 - cx, cy), "cr": (cx, cy, 100 - cx, 100 - cy),
             "gu": (0, 0, cx, cy), "hu": (0, cy, cx, 100 - cy)}
    by_key = {v[1]: v for v in style.STYLES.values()}
    u, g = sm["usual"], sm["game"]
    ux, uy = x(u["breadth"]["mean"]), y(u["their_first"]["mean"])
    usual_key = next(v[1] for v in style.STYLES.values() if v[0] == sm["usual_style"])
    game_key = next((v[1] for v in style.STYLES.values() if v[0] == sm["game_style"]), None)

    quads, infos = [], []
    for key, (lx, ty, w, h) in areas.items():
        name, _, tag, looks, strong, watch = by_key[key]
        marks = " ".join(t for t, k in (("your usual", usual_key), ("this game", game_key)) if k == key)
        quads.append(f"<button type='button' class='q' data-s='{key}' style='left:{lx:.1f}%;top:{ty:.1f}%;width:{w:.1f}%;"
                     f"height:{h:.1f}%;--qc:{STYLE_COLOR[key]}' aria-label='{name}: {tag}'><span class='qn'>{name}</span></button>")
        infos.append(f"<div class='si' data-s='{key}' hidden style='--qc:{STYLE_COLOR[key]}'><p class='sin'>{name}"
                     f"<span>{_e(tag)}</span>{f'<em>{marks}</em>' if marks else ''}</p>"
                     f"<p><b>What it looks like</b>{_e(looks)}</p><p><b>Natural strength</b>{_e(strong)}</p>"
                     f"<p><b>Watch for</b>{_e(watch)}</p></div>")

    more = more or {}
    # where masters sit (their pooled spread, never one master), labelled inside; and your recent games, faint
    mr = style.MASTER_RANGE
    band = (f"<i class='mband' style='left:{x(mr['breadth'][0]):.1f}%;width:{x(mr['breadth'][1]) - x(mr['breadth'][0]):.1f}%;"
            f"top:{y(mr['their_first'][1]):.1f}%;height:{y(mr['their_first'][0]) - y(mr['their_first'][1]):.1f}%'>"
            f"<span>Masters</span></i>")
    tr = more.get("style_trail") or []
    past = "".join(f"<i class='pdot' style='left:{x(t['breadth']):.1f}%;top:{y(t['their_first']):.1f}%;"
                   f"opacity:{0.35 + 0.5 * (i + 1) / len(tr):.2f}'></i>" for i, t in enumerate(tr))
    dots = f"<i class='dot usual' style='left:{ux:.1f}%;top:{uy:.1f}%'><span>Your usual</span></i>"
    line = ""
    if len(g) == 2:
        gx, gy = x(g["breadth"]["rate"]), y(g["their_first"]["rate"])
        dots += f"<i class='dot game' style='left:{gx:.1f}%;top:{gy:.1f}%'><span>This game</span></i>"
        line = (f"<svg class='trail' viewBox='0 0 100 100' preserveAspectRatio='none' aria-hidden='true'>"
                f"<line x1='{ux:.1f}' y1='{uy:.1f}' x2='{gx:.1f}' y2='{gy:.1f}'/></svg>")

    # the headline and the plain-words comparison
    uname, gname = sm["usual_style"], sm["game_style"]
    ucol, gcol = STYLE_COLOR[usual_key], STYLE_COLOR.get(game_key or "", "#fff")
    if not gname:
        head = f"Usually, you're a <b style='color:{ucol}'>{uname}</b>"
    elif sm["same"] or gname == uname:
        head = f"This game: your usual <b style='color:{ucol}'>{uname}</b>"
    else:
        head = f"This game: <b style='color:{gcol}'>{gname}</b>"
    parts = []
    if "breadth" in g:
        b, d = g["breadth"], g["breadth"]["rate"] - u["breadth"]["mean"]
        how = "as wide as usual" if abs(d) < 0.15 else "wider than usual" if d > 0 else "narrower than usual"
        parts.append(f"You looked {how}: 4+ arrows on {b['k']} of {b['n']} decisions "
                     f"(usually {round(u['breadth']['mean'] * 100)}%).")
    if "their_first" in g:
        t, d = g["their_first"], g["their_first"]["rate"] - u["their_first"]["mean"]
        how = "as often as usual" if abs(d) < 0.15 else "more often than usual" if d > 0 else "less often than usual"
        parts.append(f"You started with their idea {how}: {t['k']} of {t['n']} times "
                     f"(usually {round(u['their_first']['mean'] * 100)}%).")
    lean = "" if sm["established"] else " (leaning that way: one of the two isn't settled yet)"
    usual_line = (f"Usually you're a <b style='color:{ucol}'>{uname}</b>{lean}, from {sm['games']} games. " if gname else
                  f"From {sm['games']} games{lean}. ")
    # A game is only placed on the map when both of its measures could be read. When one couldn't, say so, and don't
    # promise a "this game" dot in the key.
    if len(g) != 2:
        short = ("you drew your opponent's idea on too few moves to say how often it came first" if "breadth" in g
                 else "too few of its decisions had arrows to say how widely you looked" if "their_first" in g
                 else "too few of its moves had arrows")
        parts.append(f"This game isn't on the map: {short}.")
    summary = f"<div class='si sdef'><p>{usual_line}{' '.join(_e(x_) for x_ in parts)}</p><p class='tapme'>Tap or hover a style to see what it means.</p></div>"

    past_key = f"<span><i class='k past'></i>Your last {len(tr)} games</span>" if tr else ""
    return f"""<h2 class='shead'>{head}</h2>
<div class='sbox'>
<div class='smapw'>
  <div class='sgrid'>
    <div class='yax' aria-hidden='true'><b>Their idea<br>first</b><i class='ln'></i><b>Your move<br>first</b></div>
    <div class='smap' role='group' aria-label='Thinking style map. Up: you look at their idea first. Right: you draw more arrows, your moves and theirs.'>
      {''.join(quads)}
      <i class='mline v' style='left:{cx:.1f}%'></i><i class='mline h' style='top:{cy:.1f}%'></i>
      {band}{past}{line}{dots}
    </div>
    <div></div>
    <div class='xax' aria-hidden='true'><span class='xend'>◀ Fewer arrows drawn</span><span class='xend'>More arrows drawn ▶</span></div>
  </div>
  <p class='axcap'><b>Across:</b> how often you drew 4 or more arrows, your moves and theirs. <b>Up:</b> how often a look started with your opponent's idea, not a move of your own.</p>
  <p class='mkey'><span><i class='k usual'></i>Your usual</span>{"<span><i class='k game'></i>This game</span>" if len(g) == 2 else ""}{past_key}</p>
</div>
<div class='sinfo' aria-live='polite'>{summary}{''.join(infos)}</div>
</div>"""


def _talk_strip(more: dict | None) -> str:
    """How you talk, Judge <-> Calculator: your usual (once there's enough), this game, and the masters' average."""
    tp = (more or {}).get("style_talk")
    k, n = (more or {}).get("style_this_talk") or (0, 0)
    # voice on, enough said across your games AND in this one
    if not tp or tp["n"] < style.MIN_SENTENCES or tp["games"] < style.MIN_GAMES or n < style.MIN_GAME_TALK:
        return ""

    def pos(v):
        return f"{min(max(v, 0), 1) * 100:.1f}%"

    label = tp["label"]
    d = k / n - tp["mean"]
    now = " · this game more of a Calculator" if d >= 0.15 else " · this game more of a Judge" if d <= -0.15 else " · this game about your usual"
    head = (f"Usually a <b>{label}</b>" if label else "Between the two") + now
    say = style.TALK_TEXT.get(label) or "You mix spelled-out lines and quick verdicts about evenly."
    usual, centre, players = round(tp["mean"] * 100), round(style.TALK_CENTRE * 100), round(style.TALK_PLAYERS * 100)
    ends, infos = [], []
    for name, cls in (("Judge", "j"), ("Calculator", "c")):
        looks, strong, watch = style.TALK_ENDS[name]
        tag = "<em>you, usually</em>" if label == name else ""
        arrow = ("◀ ", "") if cls == "j" else ("", " ▶")
        ends.append(f"<button type='button' class='tend {cls}' data-t='{cls}' aria-label='{name}: what it means'>"
                    f"{arrow[0]}<b>{name}</b>{arrow[1]}</button>")
        infos.append(f"<div class='tinfo' data-t='{cls}' hidden><p class='tin'>{name}{tag}</p><p><b>What it looks like</b>{_e(looks)}</p>"
                     f"<p><b>Natural strength</b>{_e(strong)}</p><p><b>Watch for</b>{_e(watch)}</p></div>")
    return f"""<div class='talk'><p class='tk'>How you talk <span class='prov'>provisional</span></p><p class='th'>{head}</p>
<div class='tbar' role='img' aria-label='Judge to Calculator: your usual {usual}%, this game {round(k / n * 100)}%, masters {centre}%'>
<i class='tm' style='left:{pos(style.TALK_CENTRE)}'><span>masters {centre}%</span></i>
<i class='tdot usual' style='left:{pos(tp["mean"])}'><span>Your usual {usual}%</span></i>
<i class='tdot game' style='left:{pos(k / n)}'><span>This game {round(k / n * 100)}%</span></i></div>
<div class='tends'>{''.join(ends)}</div>
<div class='tpanel' aria-live='polite'><div class='tinfo tdef'><p>{_e(say)} Of the lines and verdicts you said, the share that were lines: {k} of {n} this game, {tp['n']} sentences over {tp['games']} games. Neither end is better.</p>
<p class='tnote'>Provisional: players using the extension run higher than masters (about {players}% against {centre}%), probably because masters were commenting for viewers. The middle will move once more players have games. Tap or hover Judge or Calculator to see what each means.</p></div>{''.join(infos)}</div></div>"""


def _works_slide(w: dict) -> str:
    """Which way of thinking has gone best in your games: each corner's share of decisions that went wrong."""
    by_key = {v[1]: v for v in style.STYLES.values()}
    rows = []
    worst = max((k / n for k, n in w["tally"].values() if n), default=0.01) or 0.01
    for key in ("sv", "cr", "gu", "hu"):
        k, n = w["tally"][key]
        name, _, tag = by_key[key][:3]
        r = k / n if n else 0
        val = f"{round(r * 100)}%" if n >= 5 else "–"
        rows.append(f"<div class='wrow{' best' if key == w['best'] else ''}' style='--qc:{STYLE_COLOR[key]}'>"
                    f"<p class='wn'>{name}<small>{_e(tag)}</small></p>"
                    f"<div class='wtrk'><i style='width:{(r / worst * 100) if n else 0:.0f}%'></i></div>"
                    f"<p class='wv'>{val}<small>{k} of {n}</small></p></div>")
    if w["best"]:
        name, _, tag = by_key[w["best"]][:3]
        k, n = w["tally"][w["best"]]
        rest_k, rest_n = sum(v[0] for v in w["tally"].values()) - k, w["n"] - n
        head = f"You go wrong least as a <b style='color:{STYLE_COLOR[w['best']]}'>{name}</b>"
        lead = (f"When you thought like a {name} ({tag.lower()}), {k} of {n} decisions went wrong ({round(k / n * 100)}%), "
                f"against {round(rest_k / rest_n * 100)}% the rest of the time. So far, that's where your decisions hold up best.")
    else:
        head = "No way of thinking works clearly best for you yet"
        lean = by_key[w["lean"]][0] if w.get("lean") else None
        lead = (f"Across {w['n']} decisions, each style goes wrong about as often as the others"
                + (f" ({lean} is slightly ahead, not clearly enough to call)" if lean else "") + ". More games will tell.")
    why = ui.disclose("How is this measured?", "<p>Every decision you drew arrows for (outside time trouble) goes in the corner you played it in: wide (4 or more arrows, your moves and theirs) or not, and their idea first or yours. The bar is the share of those decisions that were costly (a clear drop in win chance). A style is named only when it's clearly better than the rest together (80%+ sure). It shows what went with fewer mistakes in your games, not that one causes the other: some positions call for a wide look, others don't.</p>")
    return f"""<p class='eyebrow'>Your thinking style · beta</p><h2 class='shead'>{head}</h2>
<p class='lead'>{_e(lead)}</p><div class='works'>{''.join(rows)}</div><p class='wcap'>Share of your decisions that went wrong, by the way you thought</p>{why}"""


def _sins_slide(story: dict) -> str:
    """The seven sins (sins.py): which showed in this game, the clearest sign of each, and in how many of your games."""
    sn, N = story["sins"], sins.NAME
    found, across, top = sn["found"], sn.get("across"), sn.get("top")
    most = max((len(v) for v in found.values()), default=0) or 1
    rows = []
    for k in sins.ORDER:
        hits = found.get(k) or []
        yours = (f"<small>{across['tally'][k]['games']} of {across['games']} games</small>" if across else "")
        head = (f"<p class='sinn'>{sins.NAME[k]}{'<b>›</b>' if hits else ''}<small>{_e(sins.MEANS[k])}</small></p>"
                f"<div class='wtrk'><i style='width:{len(hits) / most * 100:.0f}%'></i></div>"
                f"<p class='wv'>{len(hits) or '–'}{yours}</p>")
        if hits:  # each sin that showed opens to its signs (the costliest sin starts open, with its clearest sign)
            signs = "".join(f"<p class='sinsign'>{_link_moves(_e(h['text']), story)}</p>" for h in hits[:2])
            signs += f"<p class='sinsign more'>and {len(hits) - 2} more in this game</p>" if len(hits) > 2 else ""
            rows.append(f"<details class='sinrow on{' top' if k == top else ''}'{' open' if k == top else ''}>"
                        f"<summary>{head}</summary>{signs}</details>")
        else:
            rows.append(f"<div class='sinrow'><div class='sinhead'>{head}</div></div>")
    if top:
        n = sum(1 for v in found.values() if v)
        head = f"What cost you most: <b>{sins.NAME[top]}</b>"
        lead = (f"{n} of seven common ways a game goes wrong showed in this one. Tap a row for its moves."
                if n > 1 else "One of seven common ways a game goes wrong showed in this one.")
        tip = f"<p class='sintip'><b>To try:</b> {_e(sins.TRY[top])}</p>"
    else:
        head, tip = "None of the seven showed in this game", ""
        lead = "Nothing in your moves, your clock or your recorded thinking fits any of seven common ways a game goes wrong."
    yours = f"<p class='wcap'>{_e(sins.sentence(across))}</p>" if across else ""
    novoice = "" if sn.get("voice") else f" “{sins.NAME['wanting']}” is read only from your voice, so it wasn't looked for in this game."
    why = ui.disclose("How is this read?", "<p>The seven follow the ways of going wrong that Jonathan Rowson describes in his writing on chess psychology. What counts as a sign of each here is Thought Coach's own reading of your moves, your clock and your recorded thinking, not his, and it is counted, not judged: a sign says what the record shows, not what was going on in your head.</p>"
                       f"<p><b>{N['thinking']}:</b> a long think (three times your usual, and a real share of your clock) that ended in a costly move, or a good first arrow left for a costly move. <b>{N['blinking']}:</b> only one move held the position, or their move had just handed you a chance, and your costly answer came no slower than usual. <b>{N['wanting']}:</b> you sounded sure of the result and the next moves gave it back, or you gave the game up out loud with real chances left. <b>{N['materialism']}:</b> a costly move that took material where the engine's best took nothing, or kept material where the engine's best gave it up. <b>{N['egoism']}:</b> a costly move decided by their idea, with ideas of your own in your recorded thinking and none of theirs. <b>{N['perfectionism']}:</b> long thinks where three or more moves were about as good, and time trouble later. <b>{N['looseness']}:</b> a second costly move within three moves of the first, or a run of small losses with no single big one.</p>"
                       f"<p>The bar counts the signs in this game; the number under it, the games of yours in which it showed at all.{novoice}</p>")
    return f"""<p class='eyebrow'>Where games go wrong · beta</p><h2 class='shead'>{head}</h2>
<p class='lead'>{_e(lead)}</p><div class='sins'>{''.join(rows)}</div>{yours}{tip}{why}"""


def _type_tag(t: dict | None) -> str:
    """'A swindle · You were down to 8% and won.' under the result."""
    return f"<p class='gtype'>{_e(t['label'])}<small>{_e(t['why'])}</small></p>" if t else ""


def _plies(c: Ctx) -> list[dict]:
    """Every position of the game for the clickable moves: [{"fen": placement, "label", "uci"}],
    index = plies played (0 = the start)."""
    if not c.boards:
        return []
    out = [{"fen": c.boards[0].board_fen(), "label": "the start", "uci": ""}]
    for i, mv in enumerate(c.played, 1):
        out.append({"fen": c.boards[i].board_fen(), "label": _label(i, c.boards[i - 1].san(mv)), "uci": mv.uci()})
    return out


SAN = r"(?:[KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?|O-O(?:-O)?)[+#]?"
MOVE_REF = re.compile(rf"\b(\d+)\.(\.\.)?\s?({SAN})|\b(move (\d+))\b")


def _link_moves(text: str, story: dict) -> str:
    """Moves written in a card ("27... Nxc3+", "move 11") as buttons that show that position."""
    plies = story.get("plies") or []
    if not plies:
        return text
    white = story.get("color") == "white"

    def swap(m: re.Match) -> str:
        if m.group(3):
            n, black = int(m.group(1)), bool(m.group(2))
            ply = 2 * n if black else 2 * n - 1
            if not (0 < ply < len(plies)) or plies[ply]["label"].split()[-1] != m.group(3):
                return m.group(0)
            return f"<button type='button' class='mv' data-ply='{ply}'>{m.group(0)}</button>"
        n = int(m.group(5))
        ply = (2 * n - 1 if white else 2 * n) - 1  # the position you faced at your move n
        if not (0 <= ply < len(plies)):
            return m.group(0)
        return f"<button type='button' class='mv' data-ply='{ply}'>{m.group(4)}</button>"

    return MOVE_REF.sub(swap, text)


def summary(story: dict) -> dict:
    """What the home page needs from a story (saved as <id>.story.json): no animation frames."""
    keep = ("kind", "ply", "eyebrow", "title", "body", "quote", "fen", "arrows", "fill", "stat", "note", "study")
    return {**{k: story[k] for k in ("id", "me", "them", "color", "tc", "result", "outcome", "arrows", "said",
                                     "moves_with_thoughts", "curve", "focus", "decided_by")},
            "voice": story.get("voice"),
            "type": story.get("type"),
            "orientation": "white" if story["orientation"] else "black",
            "beats": [{k: b.get(k) for k in keep} for b in story["beats"]]}


def _frames_svg(b: dict, orientation: chess.Color) -> str:
    """A board that plays through moves: the frames are stacked and shown one at a time."""
    svgs = []
    for f in b["frames"]:
        board = chess.Board(f["fen"])
        arrows = [chess.svg.Arrow(f["arrow"][0], f["arrow"][1], color=f["arrow"][2] + "dd")] if f["arrow"] else []
        last = chess.Move(*f["last"]) if f["last"] else None
        fill = {sq: col + "cc" for sq, col in (f.get("fill") or {}).items()}
        svg = chess.svg.board(board, orientation=orientation, arrows=arrows, lastmove=last, coordinates=False, size=420,
                              fill=fill)
        svgs.append(f"<div class='fr' data-cap='{_e(f['cap'])}'>{svg}</div>")
    return f"<div class='board anim'>{''.join(svgs)}</div><p class='framecap'></p>"


def _board_svg(b: dict, orientation: chess.Color) -> str:
    if not b.get("fen"):
        return ""
    board = chess.Board(b["fen"])
    arrows = [chess.svg.Arrow(f, t, color=col + "dd") for f, t, col in b["arrows"]]
    return chess.svg.board(board, orientation=orientation, arrows=arrows, coordinates=False, size=420,
                           fill={sq: col + "cc" for sq, col in b["fill"].items()})


KEY_ARROW = {BLUE: "you considered", DARK_BLUE: "you played", GREEN: "engine's best", GREEN_DRAWN: "strong move you found",
             SLATE: "engine's first choice", RED: "their threat",
             ORANGE: "the strike"}
KEY_FILL = {ORANGE: "the weakness", BLUE: "you saw it", PURPLE: "stuck piece"}


def _key(b: dict) -> str:
    items = []
    for _, _, col in b["arrows"]:
        if (col, KEY_ARROW.get(col)) not in items and col in KEY_ARROW:
            items.append((col, KEY_ARROW[col]))
    for col in b["fill"].values():
        if col in KEY_FILL and (col, KEY_FILL[col]) not in items:
            items.append((col, KEY_FILL[col]))
    return "<p class='key'>" + "".join(f"<span><i style='background:{c}'></i>{_e(t)}</span>" for c, t in items) + "</p>" if items else ""


def _voice_slide(story: dict) -> str:
    v = story["voice"]
    c = v["counts"]
    W, H, PAD, TOP = 600, 170, 16, 18
    curve = story["curve"]
    svg = ""
    if len(curve) >= 2:
        p0, p1 = curve[0][0], curve[-1][0]
        x = lambda p: PAD + (min(max(p, p0), p1) - p0) / max(1, p1 - p0) * (W - 2 * PAD)  # noqa: E731
        y = lambda w: TOP + (1 - w) * (H - TOP - 8)  # noqa: E731
        pts = " ".join(f"{x(p):.1f},{y(w):.1f}" for p, w in curve)
        dots = "".join(f"<circle cx='{x(p):.1f}' cy='{y(w):.1f}' r='{7 if mood != 'neutral' else 4}' "
                       f"style='fill:{MOOD_COLOR[mood]}'><title>move {(p + 1) // 2}: {MOOD_WORD[mood]}</title></circle>"
                       for p, mood, w in v["marks"])
        svg = (f"<svg class='curve mood' viewBox='0 0 {W} {H}' aria-label='Your win chance, with what you sounded like'>"
               f"<line x1='{PAD}' x2='{W - PAD}' y1='{y(0.5):.1f}' y2='{y(0.5):.1f}'/>"
               f"<polyline points='{pts}'/>{dots}</svg>")
    key = "".join(f"<span><i style='background:{MOOD_COLOR[k]}'></i>{MOOD_WORD[k]} {c[k]}</span>"
                  for k in ("upbeat", "worried", "neutral") if c[k])
    q = v.get("quote")
    quote = (f"<blockquote>“{_e(q['text'])}”<cite>said around {_e(q['move'])}</cite></blockquote>" if q else "")
    line = f"<p class='body'>{_e(v['line'])}</p>" if v.get("line") else ""
    return (f"<p class='eyebrow'>Your voice</p><h2>You talked through {v['talked']} of your {v['of']} moves"
            f"{'' if v.get('whole') else ' after the opening'}</h2>"
            f"<div class='visual wide'>{svg}</div><p class='key moodkey'>{key}</p>{quote}{line}")


def _curve_svg(curve, marks) -> str:
    if len(curve) < 2:
        return ""
    W, H, PAD, TOP = 600, 170, 16, 26  # room at the edges and on top for the numbers
    p0, p1 = curve[0][0], curve[-1][0]
    x = lambda p: PAD + (p - p0) / max(1, p1 - p0) * (W - 2 * PAD)  # noqa: E731
    y = lambda v: TOP + (1 - v) * (H - TOP - 8)  # noqa: E731
    pts = " ".join(f"{x(p):.1f},{y(v):.1f}" for p, v in curve)
    dots = "".join(f"<circle cx='{x(p):.1f}' cy='{y(v):.1f}' r='8'/><text x='{x(p):.1f}' y='{y(v) - 13:.1f}'>{i}</text>"
                   for i, (p, v) in enumerate(marks, 1))
    return (f"<svg class='curve' viewBox='0 0 {W} {H}' aria-label='Your win chance through the game'>"
            f"<line x1='{PAD}' x2='{W - PAD}' y1='{y(0.5):.1f}' y2='{y(0.5):.1f}'/>"
            f"<text class='ax' x='{W - PAD}' y='{y(0.5) - 5:.1f}'>50%</text><polyline points='{pts}'/>{dots}</svg>")


def _study(b: dict) -> str:
    """The lichess study chapter to go deeper, credited to its author."""
    st = b.get("study")
    if not st:
        return ""
    return (f"<p class='study'>Go deeper on {_e(st['about'])}: <a href='{_e(st['url'])}' target='_blank' rel='noopener'>"
            f"{_e(st['chapter'])}</a> <span>in {_e(st['study'])}, a lichess study by {_e(st['by'])}</span></p>")


VOICE_HINT = ("<p class='body' style='opacity:.75;font-size:.9em'>Voice was off this game, so this story comes from your "
              "arrows. Switch it on from the Thought Coach icon and the next one can also tell you what you were "
              "thinking.</p>")


MOVE_ONLY = re.compile(r"^\d+\.(\.\.)?\s*\S+$")


def _headline(b: dict, mark: dict | None) -> tuple[str, str]:
    """A coaching headline for a card whose title is only a move ("14... Nc7"): what the recording shows happened,
    with one line of evidence first and the card's own text after it (under "Why?")."""
    if not MOVE_ONLY.match(b["title"].strip()) or not mark:
        return b["title"], b["body"]
    kinds, played = mark.get("all") or [], mark.get("played") or "the move you played"
    if "rejected" in kinds and mark.get("rejected"):
        head, line = "You found the idea, then played something else", f"{mark['rejected'][0]}, a strong move, was in your recorded thinking, and you played {played}."
    elif "threat" in kinds and not mark.get("threat_fizzled"):
        head = "Their idea was left on the board"
        line = f"{mark['threat']} was still there after {played}." if mark.get("threat") else f"{played} didn't answer their threat."
    elif "not_recorded" in kinds:
        head, line = "The best move wasn't in your recorded thinking", f"You played {played}, and no strong move was drawn or said."
    elif "unknown" in kinds:
        head, line = "A costly move, with nothing recorded", "Nothing was drawn or said at this move, so there's no evidence of why."
    else:
        head, line = "The move that turned the game", f"You played {played}."
    return head, f"{line} {b['body']}"


def _split_first(text: str) -> tuple[str, str]:
    """The first sentence, and the rest. A sentence ends at . ! or ? followed by a capital, except after a bare move
    number ("14... Qd7", "At 22. Qc1"); after a move ("you played Ne1. Your win chance") it does end."""
    text = text or ""
    for m in re.finditer(r"[.!?]+\s+(?=[A-Z“'\"])", text):
        word = text[:m.start()].rsplit(" ", 1)[-1]
        if re.fullmatch(r"\d+\.*", word):  # "14" before "...", or "22" before "."
            continue
        return text[:m.start() + len(m.group(0).rstrip())], text[m.end():]
    return text, ""


POSITIVE = {"threat_seen", "weak_found", "worst_named", "worst_freed", "instinct", "tide"}


# the master-puzzle set that trains each focus: (category in the puzzle trainer, its name)
PUZZLES_FOR = {"q3": ("threats", "Opponent's Resources"), "ahead": ("threats", "Opponent's Resources"),
               "sharp": ("threats", "Opponent's Resources"), "check": ("threats", "Opponent's Resources"),
               "q3_quiet": ("threats", "Opponent's Resources"), "q1": ("weak", "Positional Weaknesses"),
               "candidates": ("cands", "Candidate Moves"), "trust": ("cands", "Candidate Moves"), "q2": ("piece", "Piece Improvement")}


def _strength(story: dict) -> str | None:
    """One thing that went well in THIS game, for the final card (a story is about its game: patterns across your
    games live on your home page). None when nothing stood out."""
    for b in story.get("beats") or []:
        if b["kind"] in POSITIVE and not (b["kind"] == "tide" and not b.get("took")) and "sometimes" not in b["title"]:
            return b["title"]  # (a mixed result, "sometimes right, sometimes not", is not a strength)
    return None


def try_slide(story: dict, b: dict, player: str | None, index: int) -> str:
    """'Before you read on: what would you play here?' The position before the move, no arrows: the reader takes half
    a minute to find two moves, then goes on to the next card. Nothing here leads out of the story."""
    fen = (story.get("try_fen") or {}).get(b["ply"]) or b.get("fen")
    if not fen:
        return ""
    board = chess.Board(fen)
    svg = _board_svg({"fen": fen, "arrows": [], "fill": {}}, chess.WHITE if story.get("color") != "black" else chess.BLACK)
    pid = f"{story['id']}-{b['ply']}"
    side = "White" if board.turn == chess.WHITE else "Black"
    # the same parts, in the same order, as a moment's card (so it lays out like one); "tryslide" keeps the words
    # addressed to the reader when the page is retold in the third person
    return (f"<p class='eyebrow tryslide'>Before you read on</p><h2 class='tryslide'>{side} to play. What would you play here?</h2>"
            f"<div class='visual'><div class='board'>{svg}</div></div>"
            f"<p class='body tryslide'>Take 30 seconds and come up with two moves for {side}. "
            "Then continue to the next card to see what happened.</p>"
            f"<p class='tried tryslide' data-ref='{'sample' if player else 'mine'}:{_e(pid)}' hidden></p>"
            "<div class='end tryslide'><button type='button' class='skip'>Continue</button></div>")


def _evline(went: str) -> str:
    """A card's evaluation line: what the two numbers are, whose they are, and where they come from."""
    a, _, b = went.partition(" → ")
    if a == b:
        return f"<p class='evline'><b>Your win chance</b> stayed at {_e(a)}<span> · engine estimate</span></p>"
    return (f"<p class='evline'><b>Your win chance</b> went from {_e(went.replace(' → ', ' to '))}"
            "<span> · engine estimate</span></p>")


def _best_line(b: dict, first: str) -> str:
    """The engine's best move in words, for a card whose board draws it as the green arrow. The arrow alone leaves the
    reader to work out the move; a card that says the win chance fell should say what would have kept it."""
    if not b.get("fen"):
        return ""
    board = chess.Board(b["fen"])
    # the engine's best first; else a strong move the player had marked (the lighter green), named as that
    for a in sorted((a for a in b.get("arrows") or [] if a[2] in (GREEN, GREEN_DRAWN)), key=lambda a: a[2] != GREEN):
        piece = board.piece_at(a[0])
        if not piece or piece.color != board.turn:   # their idea, drawn as if you passed: not a move of yours
            continue
        try:
            san = board.san(board.find_move(a[0], a[1]))
        except ValueError:
            continue
        if san.rstrip("+#") in first:   # the card's own words already name it
            return ""
        return (f"<p class='evline'><b>The engine's best</b> was {_e(san)}</p>" if a[2] == GREEN else
                f"<p class='evline'><b>A strong move already marked</b>: {_e(san)}</p>")
    return ""


def _name_the_numbers(page: str) -> str:
    """Every "(40% → 16%)" in the prose says what it is: "(win chance 40% → 16%)". Ones already named are left."""
    return re.sub(r"\((\d+% → \d+%)(?=[ )])", r"(win chance \1", page)


def render(story: dict, player: str | None = None) -> str:
    """`player`: whose game this is when it isn't the reader's own (the public sample): told in the third person."""
    slides = []
    # (first, so the intro's count and numbered dots match the cards)
    # a masters comparison on a move that already has its own card goes under that card's "Why?"
    folded = {}
    plies_with = {b["ply"] for b in story["beats"] if b["kind"] != "masters"}
    for b in story["beats"]:
        if b["kind"] == "masters" and b["ply"] in plies_with:
            folded[b["ply"]] = b
    story = {**story, "beats": [b for b in story["beats"] if not (b["kind"] == "masters" and b["ply"] in folded)]}
    o = story["orientation"]
    curve = {p: v for p, v in story["curve"]}
    marks = []
    for b in story["beats"]:
        v = curve.get(b["ply"]) or curve.get(b["ply"] + 1) or curve.get(b["ply"] - 1)
        if v is not None:
            marks.append((b["ply"], v))
    verdict = {"a win": "You won", "a loss": "You lost", "a draw": "A draw"}[story["outcome"]]
    n = len(story["beats"])
    if story.get("decided_by"):
        lead = f"It came down to one move: {story['decided_by']}."
    elif n:
        lead = f"The numbers are the {n} moments ahead."
    else:
        lead = "Nothing stood out enough for its own card."
    slides.append(("intro", f"""<span data-game-date='{_e(story.get('date') or '')}' hidden></span><p class='eyebrow'>{_e(human_tc(story['tc']))} · you had {_e(story['color'])} · {_e(story['result'])}</p>
<h1>{_e(story['me'])}<span>vs</span>{_e(story['them'])}</h1>
<p class='verdict'>{verdict}</p>{_type_tag(story.get('type'))}<div class='visual wide'>{_curve_svg(story['curve'], marks)}</div>
<p class='lead'>Your win chance, move by move. {lead} <span class='dur'>__DURATION__</span></p>
<div class='stats'><div title='Every arrow or circle you drew during the game'><b>{story['arrows']}</b>arrows drawn</div>
<div title='One stretch of talking between two pauses'><b>{story['said']}</b>speech segments recorded</div>
<div title='Your moves with at least one arrow or spoken chess idea tied to them'><b>{story['moves_with_thoughts']}</b>moves with thoughts</div></div>
<details class='statnote'><summary>What these count</summary><p><b>Arrows drawn:</b> every arrow or circle. <b>Speech segments:</b> one stretch of
talking between two pauses, so a long think can be several. <b>Moves with thoughts:</b> your moves that have at least one arrow or one spoken
chess idea (a move, a square, a piece) tied to them. A later card may say you <i>talked through</i> more moves than that: talking during a move
counts there even when no chess idea could be picked out of the words. The opening moves from memory are left out of the thinking measures.</p></details>"""))
    if story.get("voice"):
        slides.append(("voice", _voice_slide(story)))
    n = len(story["beats"])
    tried = set()  # one "what would you play?" card per position, even when two moments share a move
    for i, b in enumerate(story["beats"], 1):
        if b["ply"] in (story.get("tries") or []) and b["ply"] not in tried:
            tried.add(b["ply"])
            slides.append(("try", try_slide(story, b, player, len(slides))))
        meta = f"<span hidden class='meta' data-ply='{b['ply']}'></span>"
        board = _frames_svg(b, o) if b.get("frames") else _board_svg(b, o)
        # a big number is evidence, not the headline: shown small, under the explanation
        stat = ""
        inside = board if b.get("frames") else f"<div class='board'>{board}</div>{_key(b)}" if board else ""
        visual = f"<div class='visual'>{inside}</div>" if inside else ""
        quote = f"<blockquote>“{_e(b['quote'])}”<cite>{'he said, during the game' if player else 'you, during the game'}</cite></blockquote>" if b.get("quote") else ""
        bk = (story.get("badges") or {}).get(str(b["ply"]))
        chip = badges.chip(bk, True) + " " if bk and bk != "routine" else ""
        title, body_text = _headline(b, (story.get("marks") or {}).get(str(b["ply"])))
        # one explanation up front; the rest of it, the note and the study open under "Why?"
        first, rest = _split_first(body_text)
        mb = folded.get(b["ply"]) if b["kind"] != "masters" else None
        more = ((f"<p>{_link_moves(_e(rest), story)}</p>" if rest else "")
                + (f"<p><b>{_e(mb['title'])}.</b> {_link_moves(_e(mb['body']), story)}</p>" if mb else "")
                + (f"<p class='note'>{_e(b['note'])}</p>" if b.get("note") else "") + _study(b))
        why = ui.disclose("Why?", more) if more else ""
        # the evaluation, as supporting evidence under the coaching headline (not the headline itself)
        w0, w1 = curve.get(b["ply"] - 1), curve.get(b["ply"])
        # always said in words: a bare "40% → 16%" doesn't tell a reader what the numbers are
        bstat = b.get("stat") or ""
        ev = (_evline(went(w0, w1))
              if w0 is not None and w1 is not None and abs(w1 - w0) >= 0.03 else
              _evline(bstat) if re.fullmatch(r"\d+% → \d+%", bstat) else
              f"<p class='evline'>{_e(bstat)}</p>" if "%" in bstat else "")
        # the win chance fell (by the same two numbers the line above shows): name the move that kept it
        shown = re.fullmatch(r"(\d+)% → (\d+)%", bstat)
        fell = (w0 - w1 if w0 is not None and w1 is not None and abs(w1 - w0) >= 0.03
                else (int(shown.group(1)) - int(shown.group(2))) / 100 if shown else 0)
        if fell >= 0.03:
            ev += _best_line(b, first)
        # the card after "what would you play here?" always gives the answer, in words if its board doesn't
        tb = (story.get("try_best") or {}).get(b["ply"])
        if tb and "The engine's best" not in ev and "already marked" not in ev and tb.rstrip("+#") not in first:
            ev += f"<p class='evline'><b>The engine's best</b> was {_e(tb)}</p>"
        tryit = (f"<a class='u-btn tryit' href='/puzzles/#{'sample' if player else 'game'}/{_e(story['id'])}-{b['ply']}"
                 f"?back={urllib.parse.quote(game_url(story['id'], story=True) + '/#s' + str(len(slides) + 1), safe='/')}'>Practice this position</a>"
                 if b["ply"] in (story.get("tries") or []) else "")
        slides.append((b["kind"], meta + f"""<p class='eyebrow'><span class='n'>{i}</span>{chip}Moment {i} of {n} · {_e(b['eyebrow'])}</p>
<h2>{_e(title)}</h2>{stat}{visual}
<p class='body'>{_link_moves(_e(first), story)}</p>{ev}{quote}{why}{tryit}"""))
    # the "where games go wrong" card is shown when one of the seven showed in this game (a game with none isn't padded with an empty one)
    if story.get("sins") and not player and story["sins"].get("top"):
        slides.append(("sins", _sins_slide(story)))
    f = story["focus"]
    if story.get("style") and not player:
        rows = []
        for x in story["style"]:
            lo, hi = x["ends"]
            bar = (f"<div class='sbar' role='img' aria-label='This game {round(x['rate'] * 100)}%, your usual {round(x['usual'] * 100)}%'>"
                   f"<i class='usual' style='left:{x['usual'] * 100:.0f}%'></i><i class='this' style='left:{x['rate'] * 100:.0f}%'></i></div>"
                   f"<p class='sends'><span>{_e(lo)}</span><span>{_e(hi)}</span></p>")
            rows.append(f"<div class='srow'><p class='k'>{_e(x['title'])} · your style: <b>{_e(x['style'])}</b></p>"
                        f"<p class='sh'>{_e(x['how'])}</p>{bar}"
                        f"<p class='sd'>This game: {x['k']} of {x['n']} {_e(x['what'])} ({round(x['rate'] * 100)}%). "
                        f"Your usual: {round(x['usual'] * 100)}%, from {x['games']} games.</p></div>")
        measured = ui.disclose("How is this measured?", "<p>From the order and number of your arrows, outside time trouble. Across: of your decisions, the share where you drew 4 or more different arrows, your moves and theirs together. Up: on the moves where you drew your opponent's idea at all, the share of your looks that started with it. Each time you clear the board and draw again is one look, so going back and forth between their ideas and yours all counts, not only the first arrow. The centre, where the dashed lines cross, is the masters' average, and the grey box is where most masters sit, so the four styles are named against them. Each side of the centre has its own scale, so the map shows which style and which side of the masters, not exact distances. Your usual is shown only once your games put you clearly to one side on enough moves. It describes your recorded thinking, not your personality, and no style is better: strong players sit in all four.</p>")
        if story.get("style_map"):
            slides.append(("style", f"""<p class='eyebrow'>Your thinking style · beta</p>{_style_map(story['style_map'], story.get('style_more'))}
{_talk_strip(story.get('style_more'))}{measured}"""))
        else:
            slides.append(("style", f"""<p class='eyebrow'>Your thinking style · beta</p><h2>This game against your usual</h2>
<div class='srows'>{''.join(rows)}</div>
{measured}"""))
    # (patterns across your games aren't a card here: a story is about its game; they're on your home page)
    lf = story.get("last_focus")
    last = (f"<p class='lastfocus'><span>Last game's focus: <b>{_e(lf['title'])}</b></span>{_link_moves(_e(lf['line']), story)}"
            + (f"<small>{_e(lf['check'])}</small>" if lf.get("check") else "") + "</p>"
            if lf and lf.get("line") else "")
    strength = _strength(story) or (f.get("worked") or {}).get("title")
    wk = f.get("worked") if f.get("key") != "keep" else None
    workedp = (f"<p class='worked'><b>What worked, keep it:</b> {_e(wk['why'])} {_e(wk['habit'])}</p>" if wk else "")
    keep = (f"<div class='twocol'><div class='kept good'><p class='k'>One strength</p><p>{_e(strength)}</p></div>"
            f"<div class='kept'><p class='k'>One thing to work on</p><p>{_e(f['title'])}</p></div></div>") if strength and f.get("key") != "keep" else ""
    tries = [p for p in (story.get("tries") or [])]
    back = urllib.parse.quote(game_url(story["id"], story=True), safe="/")
    cat = PUZZLES_FOR.get(f.get("key"))
    more = (f"<a class='u-btn' href='/puzzles/#{cat[0]}/1'>Master Moments: {cat[1]}</a>" if cat else "")
    if player:
        practice = ""
    elif tries:
        n_ = len(tries)
        practice = (f"<p class='endgo'><a class='u-btn go practicenow' href='/puzzles/#game/{_e(story['id'])}-{tries[0]}?back={back}'>"
                    f"Practice this game's {'position' if n_ == 1 else str(n_) + ' positions'}</a>{more}"
                    "<a class='u-btn' href='/training/'>Today's training</a></p>")
    else:
        practice = f"<p class='endgo'><a class='u-btn go practicenow' href='/training/'>Practice it now</a>{more}</p>"
    slip = f"<p class='slipped'>{_e(story['slipped'])}</p>" if story.get("slipped") else ""
    slides.append(("focus", f"""{last}<p class='eyebrow'>Your focus for the next game · {_e(f['tag'])}</p><h2>{_e(f['title'])}</h2>{slip}
{keep}{workedp}<p class='habit'>{_e(f['habit'])}</p>{practice}{ui.disclose("Why this focus?", f"<p>{_link_moves(_e(f['why']), story)}{(' ' + _e(f['across'])) if f.get('across') else ''}</p>")}
{VOICE_HINT if story.get('voice_off') else ''}<div class='end'><a class='home' href='{_e(home_url())}'>{'&larr; About this sample' if player else '&larr; Back to your home page'}</a>{f"<a href='{GUIDE}'>How to show your thinking</a>" if f['key'] == 'input' else ''}<a href='{_e(game_url(story['id']))}'>See the full review</a><a href='https://lichess.org/{_e(story['id'])}{"/black" if story.get("color") == "black" else ""}' target='_blank' rel='noopener'>Analyze on lichess</a>
<button type='button' class='replay'>Watch again</button></div>"""))
    minutes = max(1, round(len(slides) * 12 / 60))  # about 12 seconds a card, read at your own pace
    slides = [(k, h.replace("__DURATION__", f"About {minutes} min to read.")) for k, h in slides]
    body = "".join(f"<section class='slide' data-kind='{k}' style='--accent:{ACCENT.get(k, '#495057')}'><div class='inner'>{h}</div></section>"
                   for k, h in slides)
    names = {"intro": "The game", "voice": "Your voice", "try": "Try it first", "style": "Your style", "truths": "Across your games",
             "focus": "Your focus", "sins": "Where it went wrong"}
    chapters = "".join(
        f"<li><button type='button' data-go='{k}'>{_e(names.get(kind) or re.sub(r'<[^>]+>', '', (re.search(r'<h2[^>]*>(.*?)</h2>', h) or [None, kind])[1]))}</button></li>"
        for k, (kind, h) in enumerate(slides))
    bars = "".join("<i><b></b></i>" for _ in slides)
    # Built outside the f-string: a backslash inside its braces needs Python 3.12 (the worker runs 3.11).
    # When the game was played (UTC), for the reader's own story: the "what would you play here?" cards are a quiz on a
    # game still fresh in mind, so the page leaves them out once a day has passed (QUIZ_HOURS in the script below).
    played = ""
    if not player and re.fullmatch(r"\d{4}\.\d\d\.\d\d", str(story.get("date") or "")) and re.fullmatch(r"\d\d:\d\d:\d\d", str(story.get("time") or "")):
        played = f" data-played='{story['date'].replace('.', '-')}T{story['time']}Z'"
    plies_json = json.dumps({"plies": story.get("plies") or [], "white": story.get("color") != "black"}).replace("</", "<\\/")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Your game · {_e(story['id'])}</title>
<style>{CSS}{badges.CSS}{ui.CSS}</style>{PRACTICE_GUARD}</head><body{played}><main class="story" aria-live="polite">
<div class="bars">{bars}</div><details class="chapters"><summary aria-label="All cards">☰</summary><ol>{chapters}</ol></details>
<div class="resume reader" hidden><button type="button" class="u-btn go">Resume where you left off</button><button type="button" class="u-btn fromstart">Start over</button></div><button class="close" type="button" onclick="location.href='{_e(game_url(story['id']))}'" aria-label="Close">×</button>
{body}<button class="nav prev" type="button" aria-label="Previous card"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg></button>
<button class="nav next" type="button" aria-label="Next card"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg></button>
<button class="flag" type="button" aria-haspopup="dialog">Feedback on this card</button>
<div class="fb" role="dialog" aria-label="Feedback on this card" hidden><p class="fbh">How is this card?</p>
<label><input type="radio" name="why" value="accurate" checked> Accurate</label>
<label><input type="radio" name="why" value="helpful"> Helpful: I learned something</label>
<label><input type="radio" name="why" value="unrecorded"> I did consider this, I just didn't draw or say it</label>
<label><input type="radio" name="why" value="misread"> It misreads what I was thinking</label>
<label><input type="radio" name="why" value="wrong"> It's wrong about the position</label>
<label><input type="radio" name="why" value="confusing"> It's confusing</label>
<label><input type="radio" name="why" value="other"> Something else</label>
<textarea maxlength="1000" placeholder="Tell us more (optional)"></textarea>
<div class="fbr"><button type="button" class="fbsend">Send</button><button type="button" class="fbcancel">Cancel</button></div>
<p class="fbdone" hidden>Thanks: every answer is read, and it helps check the coaching.</p></div>
<p class="hint"><span class="count"></span><span class="keys"> · use ← → to move between cards</span></p></main>
<script type="application/json" id="plies">{plies_json}</script>
<svg width="0" height="0" style="position:absolute" aria-hidden="true">{PIECE_DEFS}</svg>
<script>{JS}{MOVES_JS}{'' if player else REFLECT_JS}</script></body></html>"""
    page = _name_the_numbers(page)
    if player:
        from .coach import third_html
        page = third_html(page, keep=("habit", "tryslide", "reader", "hint"))  # the exercise and the controls speak to the reader
    return page


PIECE_DEFS = re.search(r"<defs>.*?</defs>", chess.svg.board(chess.Board(), coordinates=False), re.S).group(0)

# "How did the game feel?": the player's own account of a game, offered inside the story's opening card the first time
# a new game's story is opened. One button continues whether or not anything was chosen. Only on the player's own story,
# only when signed in as them; what they say is kept apart from what was recorded and is never shared or pooled.
REFLECT_JS = r"""
(() => {
  const m = /^\/u\/([^/]+)\/games\/([A-Za-z0-9]{8})\//.exec(location.pathname); if (!m) return;
  const gid = m[2], seenKey = 'tc-reflect-seen:' + gid, draftKey = 'tc-reflect-draft:' + gid, edit = /[?&]reflect=1/.test(location.search);
  const intro = document.querySelector(".slide[data-kind='intro']"), inner = intro && intro.querySelector('.inner'); if (!inner) return;
  const get = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const put = (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) {} };
  // offered once, on the first look at a game played in the last few days: not on a resume, a replay or an older game
  const at = +(get('tc-story-at:' + location.pathname) || 0), when = (inner.querySelector('[data-game-date]') || {}).dataset;
  const age = when && when.gameDate ? (Date.now() - Date.parse(when.gameDate.replace(/\./g, '-'))) / 864e5 : Infinity;
  if (!edit && (get(seenKey) || at > 0 || !(age < 4))) return;
  const FIRST = ['focused', 'confident', 'uncertain', 'rushed', 'overthinking', 'frustrated'], MORE = ['calm', 'distracted', 'tired', 'other'];
  const LABEL = { focused: 'Focused', calm: 'Calm', confident: 'Confident', uncertain: 'Uncertain', rushed: 'Rushed',
    overthinking: 'Overthinking', frustrated: 'Frustrated', distracted: 'Distracted', tired: 'Mentally tired', other: 'Other' };
  fetch('/api/reflections', { credentials: 'same-origin' }).then(r => r.json()).then(d => {
    if (!d.signed_in || d.id !== decodeURIComponent(m[1]).toLowerCase()) return;
    const had = (d.items || {})[gid]; if (had && !edit) { put(seenKey, '1'); return; }
    let draft = null; try { draft = JSON.parse(get(draftKey) || 'null'); } catch (e) {}
    const start = had || draft || { feelings: [], note: '' };
    const css = document.createElement('style');
    css.textContent = `.rf{margin:18px 0 0;padding:16px 18px;border-radius:16px;border:1px solid #ffffff2e;background:#ffffff0d;text-align:left;max-width:640px}
.rf h2{margin:0 0 2px;font-size:20px;line-height:1.2}.rf .rs{margin:0 0 12px;font-size:14.5px;color:#ffffffb8}
.rf .chips{display:flex;flex-wrap:wrap;gap:8px}
.rf .chips button{min-height:40px;padding:7px 14px;border-radius:999px;border:1px solid #ffffff47;background:none;color:inherit;font:inherit;font-size:14.5px;cursor:pointer}
.rf .chips button[aria-pressed=true]{background:#ffffff26;border-color:#fff;font-weight:700}.rf .chips button[aria-pressed=true]::before{content:"✓ "}
.rf .lk{background:none;border:0;padding:0;color:#ffffffc7;font:inherit;font-size:14px;cursor:pointer;text-decoration:underline;min-height:40px}
.rf .row2{display:flex;flex-wrap:wrap;gap:4px 18px;align-items:center;margin-top:6px}
.rf textarea{display:block;width:100%;box-sizing:border-box;min-height:76px;margin-top:6px;border-radius:12px;border:1px solid #ffffff47;background:#0006;color:inherit;font:inherit;font-size:15px;padding:10px 12px;resize:vertical}
.rf .go{min-height:46px;margin-top:12px;padding:10px 20px;border-radius:12px;border:0;background:#fff;color:#141413;font:inherit;font-weight:800;cursor:pointer}
.rf .pv{margin:10px 0 0;font-size:12.5px;color:#ffffff9c}.rf .pv a{color:inherit}.rf .er{margin:8px 0 0;font-size:13px;color:#ffe3b3}
.rf :focus-visible{outline:2px solid #fff;outline-offset:2px}
.slide.reflecting .visual,.slide.reflecting .lead,.slide.reflecting .stats,.slide.reflecting .gtype{display:none}`;
    document.head.appendChild(css);
    const chip = (k) => `<button type="button" data-k="${k}" aria-pressed="${start.feelings.includes(k)}">${LABEL[k]}</button>`;
    const moreOpen = MORE.some(k => start.feelings.includes(k));
    const el = document.createElement('section'); el.className = 'rf'; el.setAttribute('aria-labelledby', 'rf-h');
    el.innerHTML = `<h2 id="rf-h">How did the game feel?</h2><p class="rs">Take a moment to notice your experience. There's no right or wrong answer.</p>
<div class="chips">${FIRST.map(chip).join('')}<span class="more"${moreOpen ? '' : ' hidden'} style="display:contents">${MORE.map(chip).join('')}</span></div>
<div class="row2">${moreOpen ? '' : '<button type="button" class="lk morebtn">More</button>'}<button type="button" class="lk addnote"${start.note ? ' hidden' : ''}>+ Add a personal reflection</button></div>
<textarea maxlength="1000" aria-label="Your reflection" placeholder="What did you notice during the game?"${start.note ? '' : ' hidden'}></textarea>
<button type="button" class="go">${edit ? 'Save and continue' : 'Continue to Game Story'} &rarr;</button>
<p class="pv">Optional and private. <a href="/privacy" target="_blank" rel="noopener">How it's kept</a></p><p class="er" hidden></p>`;
    const moreEl = el.querySelector('.more'); if (!moreOpen) [...moreEl.children].forEach(b => b.hidden = true);
    const note = el.querySelector('textarea'); note.value = start.note || '';
    inner.appendChild(el); intro.classList.add('reflecting'); put(seenKey, '1');
    el.addEventListener('keydown', e => { if (e.target === note) e.stopPropagation(); });  // arrow keys in the note don't turn the card
    el.querySelectorAll('.chips button').forEach(bn => bn.onclick = () => bn.setAttribute('aria-pressed', bn.getAttribute('aria-pressed') !== 'true'));
    const mb = el.querySelector('.morebtn'); if (mb) mb.onclick = () => { moreEl.hidden = false; [...moreEl.children].forEach(x => x.hidden = false); mb.remove(); };
    el.querySelector('.addnote').onclick = (e) => { note.hidden = false; e.target.hidden = true; note.focus(); };
    const state = () => ({ feelings: [...el.querySelectorAll('.chips button[aria-pressed=true]')].map(x => x.dataset.k), note: note.value.trim() });
    const key = (v) => v.feelings.slice().sort().join() + '|' + v.note;
    let saved = key({ feelings: start.feelings || [], note: (had && had.note) || '' }), busy = null;
    // saved when you continue (by the button, the arrow or a key): nothing chosen means nothing is stored
    function save() {
      const v = state(); if ((!v.feelings.length && !v.note) || key(v) === saved) return Promise.resolve(true);
      if (busy) return busy;
      busy = fetch('/api/reflection', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ game: gid, feelings: v.feelings, note: v.note }) })
        .then(r => { if (!r.ok) throw new Error(r.status); saved = key(v); put(draftKey, null); return true; })
        .catch(() => { put(draftKey, JSON.stringify(v)); return false; }).finally(() => { busy = null; });
      return busy;
    }
    const done = () => { intro.classList.remove('reflecting'); el.hidden = true; };
    el.querySelector('.go').onclick = () => { save().then(ok => { if (!ok) { const er = el.querySelector('.er');
      er.textContent = "That didn't save just now. It's kept on this device and will be offered again."; er.hidden = false; put(seenKey, null); }
      const nx = document.querySelector('.nav.next'); if (nx) nx.click(); }); };
    new MutationObserver(() => { if (!intro.classList.contains('on') && !el.hidden) { save().then(ok => { if (ok) done(); else put(seenKey, null); }); } })
      .observe(intro, { attributes: true, attributeFilter: ['class'] });
  }).catch(() => {});
})();
"""

MOVES_JS = """
(() => {
  // A move named in a card: show that position on the card's board (and go back).
  const data = JSON.parse(document.getElementById('plies').textContent);
  const P = data.plies; if (!P.length) return;
  const NAME = { p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king' };
  const sqXY = (sq) => { const f = sq.charCodeAt(0) - 97, r = +sq[1] - 1;
    return data.white ? [f * 45, (7 - r) * 45] : [(7 - f) * 45, r * 45]; };
  function svg(ply) {
    const rows = P[ply].fen.split('/'), last = P[ply].uci, hi = last ? [last.slice(0, 2), last.slice(2, 4)] : [];
    let out = '';
    for (let r = 7; r >= 0; r--) for (let f = 0; f < 8; f++) {
      const sq = 'abcdefgh'[f] + (r + 1), [x, y] = sqXY(sq), light = (f + r) % 2 === 1;
      const on = hi.includes(sq);
      out += `<rect x="${x}" y="${y}" width="45" height="45" fill="${on ? (light ? '#cdd16a' : '#aaa23b') : (light ? '#ffce9e' : '#d18b47')}"/>`;
    }
    rows.forEach((row, i) => { let f = 0; for (const ch of row) {
      if (/\\d/.test(ch)) { f += +ch; continue; }
      const sq = 'abcdefgh'[f] + (8 - i), [x, y] = sqXY(sq);
      const id = (ch === ch.toUpperCase() ? 'white-' : 'black-') + NAME[ch.toLowerCase()];
      out += `<use href="#${id}" xlink:href="#${id}" transform="translate(${x}, ${y})"/>`; f++; } });
    return `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 360 360">${out}</svg>`;
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest('.mv'), back = e.target.closest('.mvback');
    const slide = (b || back) && (b || back).closest('.slide');
    if (!slide) return;
    let board = slide.querySelector('.board');
    if (!board) {  // a card without a board: give it one
      const v = document.createElement('div'); v.className = 'visual'; v.dataset.made = '1'; v.innerHTML = '<div class="board"></div>';
      slide.querySelector('.inner').prepend(v); board = v.querySelector('.board');
    }
    if (board.dataset.orig === undefined) board.dataset.orig = board.innerHTML;
    let cap = slide.querySelector('.mvcap');
    if (back) { const made = board.closest('[data-made]'); if (made) made.remove(); else board.innerHTML = board.dataset.orig;
      if (cap) cap.remove();
      slide.querySelectorAll('.mv.on').forEach(x => x.classList.remove('on')); return; }
    const ply = +b.dataset.ply;
    board.innerHTML = svg(ply);
    slide.querySelectorAll('.mv.on').forEach(x => x.classList.remove('on')); b.classList.add('on');
    if (!cap) { cap = document.createElement('p'); cap.className = 'mvcap'; board.after(cap); }
    cap.innerHTML = `${ply ? 'After ' + P[ply].label : 'The start'} &middot; <button type="button" class="mvback">back to this card</button>`;
  });
})();
"""

CSS = """
* { box-sizing:border-box; } html, body { margin:0; height:100%; background:#0b0b0c; color:#fff; overflow:hidden;
  font:17px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif; }
.story { position:relative; height:100%; max-width:560px; margin:0 auto; }
.slide { position:absolute; inset:0; display:flex; align-items:center; justify-content:center; padding:56px 22px 40px;
  background:radial-gradient(120% 80% at 50% 0%, color-mix(in srgb, var(--accent) 70%, #000) 0%, #0b0b0c 70%);
  opacity:0; visibility:hidden; transition:opacity .45s ease, visibility .45s; }
.slide.on { opacity:1; visibility:visible; }
.inner { width:100%; display:flex; flex-direction:column; gap:12px; }
.slide.on .inner > * { animation:rise .6s ease both; } .slide.on .inner > *:nth-child(2) { animation-delay:.12s; }
.slide.on .inner > *:nth-child(3) { animation-delay:.24s; } .slide.on .inner > *:nth-child(4) { animation-delay:.36s; }
.slide.on .inner > *:nth-child(5) { animation-delay:.48s; } .slide.on .inner > *:nth-child(6) { animation-delay:.6s; }
@keyframes rise { from { opacity:0; transform:translateY(14px); } to { opacity:1; transform:none; } }
@media (prefers-reduced-motion: reduce) { .slide { transition:none; } .slide.on .inner > * { animation:none; } }
.eyebrow { margin:0; font-size:12.5px; letter-spacing:.08em; text-transform:uppercase; color:#ffffffb3; display:flex; align-items:center; gap:8px; }
.eyebrow .n { width:22px; height:22px; border-radius:50%; background:#fff; color:#000; display:grid; place-items:center; font-weight:800; letter-spacing:0; }
h1 { font-size:clamp(34px, 9vw, 52px); line-height:1.05; margin:4px 0; display:flex; flex-direction:column; }
h1 span { font-size:.45em; color:#ffffff99; font-weight:500; margin:4px 0; }
h2 { font-size:clamp(28px, 7.5vw, 42px); line-height:1.08; margin:0; }
.stat { font-size:clamp(44px, 14vw, 72px); font-weight:800; line-height:1; color:var(--accent); filter:brightness(1.5); }
.board { width:min(100%, 42vh); align-self:center; border-radius:6px; overflow:hidden; box-shadow:0 12px 40px #0008; }
.board svg { display:block; width:100%; height:auto; }
.board.anim { display:grid; } .board.anim .fr { grid-area:1 / 1; opacity:0; transition:opacity .35s ease; } .board.anim .fr.on { opacity:1; }
.framecap { margin:-2px 0 0; text-align:center; font-weight:700; font-size:16px; min-height:1.4em; }
.story { user-select:none; -webkit-user-select:none; -webkit-tap-highlight-color:transparent; }
.body { margin:0; color:#ffffffe6; }
.key { margin:-4px 0 0; display:flex; flex-wrap:wrap; justify-content:center; gap:4px 14px; font-size:12.5px; color:#ffffffb3; }
.key span { display:inline-flex; align-items:center; gap:6px; } .key i { width:12px; height:12px; border-radius:3px; display:inline-block; } .lead { margin:8px 0 0; font-size:19px; color:#ffffffe6; }
blockquote { margin:0; padding:10px 14px; border-left:3px solid var(--accent); background:#ffffff10; border-radius:0 8px 8px 0;
  font-size:19px; font-style:italic; } blockquote cite { display:block; margin-top:4px; font-size:12px; font-style:normal; color:#ffffff99; }
.stats { display:grid; grid-template-columns:repeat(3, 1fr); gap:10px; margin-top:6px; }
.stats div { background:#ffffff12; border-radius:12px; padding:12px 10px; font-size:13px; color:#ffffffb3; }
.stats b { display:block; font-size:30px; color:#fff; line-height:1.1; }
.statnote { margin-top:8px; font-size:13.5px; color:#ffffffb3; } .statnote summary { cursor:pointer; color:#ffd8a8; font-weight:600; padding:8px 0; list-style:none; min-height:28px; }
.statnote summary::-webkit-details-marker { display:none; } .statnote summary::after { content:' ›'; } .statnote[open] summary::after { content:' ⌄'; } .statnote p { margin:2px 0 0; line-height:1.45; } .statnote b { color:#fff; }
.habit { margin:0; font-size:22px; font-weight:600; padding:14px 16px; border-radius:12px; background:#ffffff14; }
.gtype { display:inline-block; margin:8px 0 0; padding:4px 12px; border-radius:20px; font-size:14px; font-weight:700;
  background:color-mix(in srgb, var(--accent) 22%, transparent); color:#fff; }
.gtype small { font-weight:400; opacity:.8; margin-left:6px; font-size:13px; }
.verdict { margin:0; font-size:clamp(26px, 7vw, 38px); font-weight:800; color:var(--accent); filter:brightness(1.6); }
.curve { width:100%; height:auto; display:block; } .curve polyline { fill:none; stroke:#fff; stroke-width:3; }
.curve .ax { fill:#ffffff80; font-size:12px; font-weight:400; text-anchor:end; }
.curve line { stroke:#ffffff40; stroke-dasharray:4 4; }
.visual { display:flex; flex-direction:column; gap:10px; align-items:center; }
/* Desktop: the board (or chart) on the left, the words on the right. */
@media (min-width: 900px) and (min-height: 520px) {
  .story { max-width:1180px; }
  .slide { padding:64px 104px 44px; }
  .hint { bottom:12px; }
  .inner { max-width:1080px; margin:0 auto; }
  /* big monitors: the card's content scales up, so a story fills the screen it is on */
  @media (min-width:1900px) and (min-height:980px) { .story { max-width:1440px; } .inner { zoom:1.22; } }
  @media (min-width:2400px) and (min-height:1300px) { .story { max-width:1770px; } .inner { zoom:1.5; } }
  @media (min-width:3000px) and (min-height:1300px) { .story { max-width:2300px; } .inner { zoom:1.72; } }
  .inner:has(> .visual:not(.wide)) { display:grid; grid-template-columns:minmax(0, 1.05fr) minmax(0, 1fr); column-gap:56px;
    align-items:center; align-content:center; }
  .inner:has(> .visual:not(.wide)) > * { grid-column:2; }
  .inner:has(> .visual:not(.wide)) > .visual { grid-column:1; grid-row:1 / span 8; align-self:center; }
  .visual .board { width:min(100%, 72vh); }
  h1 { font-size:58px; } h2 { font-size:46px; } .body, .lead { font-size:20px; } blockquote { font-size:21px; }
  .stats b { font-size:36px; } .habit { font-size:26px; }
  .inner:not(:has(> .visual:not(.wide))) { max-width:820px; }
  .nav { top:50%; bottom:auto; transform:translateY(-50%); width:56px; height:56px; }
  .nav:hover { transform:translateY(-50%) scale(1.07); }
  .nav.prev { left:24px; } .nav.next { right:24px; }
}
.curve.mood circle { stroke:#0b0b0c; stroke-width:1.5; }
.moodkey { justify-content:flex-start; }
.mv { font:inherit; color:inherit; background:#ffffff1a; border:0; border-bottom:1px dashed #ffffffaa; border-radius:4px;
  padding:0 3px; cursor:pointer; } .mv:hover, .mv.on { background:#ffffff38; } .mv:focus-visible { outline:2px solid #fff; }
.mvcap { margin:6px 0 0; text-align:center; font-size:13px; color:#ffffffcc; }
.mvback { font:inherit; font-size:13px; color:#fff; background:none; border:0; text-decoration:underline; cursor:pointer; padding:0; }
.study { margin:8px 0 0; font-size:13px; line-height:1.45; color:#ffffffcc; }
.study a { color:#fff; font-weight:600; text-decoration:underline; text-underline-offset:2px; }
.study span { color:#ffffff99; }
.note { margin:0; font-size:13px; line-height:1.45; color:#ffffff99; border-top:1px solid #ffffff22; padding-top:8px; }
.lastfocus { margin:0 0 10px; padding:10px 14px; border-radius:10px; background:#ffffff12; font-size:15px; color:#ffffffd9; }
.flag { position:absolute; top:26px; right:12px; z-index:6; background:none; border:0; color:#ffffff73; font:inherit;
  font-size:12px; cursor:pointer; padding:4px 6px; border-radius:6px; }
.flag:hover, .flag:focus-visible { color:#fff; background:#ffffff1a; outline:none; }
.fb { position:absolute; top:58px; right:12px; z-index:7; width:min(320px, calc(100% - 24px)); background:#1b1b1a;
  border:1px solid #ffffff2e; border-radius:14px; padding:14px; box-shadow:0 12px 40px #000a; font-size:14px; }
[hidden] { display:none !important; }
.fb[hidden] { display:none; } .fb .fbh { margin:0 0 8px; font-weight:700; }
.fb label { display:flex; gap:8px; align-items:center; margin:4px 0; color:#ffffffd9; cursor:pointer; }
.fb textarea { width:100%; min-height:70px; margin:8px 0; border-radius:8px; border:1px solid #ffffff2e; background:#0b0b0c;
  color:#fff; font:inherit; font-size:13.5px; padding:8px; resize:vertical; }
.fbr { display:flex; gap:8px; } .fbr button { font:inherit; font-size:13.5px; border-radius:999px; padding:7px 14px; cursor:pointer; border:0; }
.fbsend { background:#fff; color:#000; font-weight:700; } .fbcancel { background:#ffffff1f; color:#fff; }
.fbdone { margin:6px 0 0; color:#8ce99a; }
.lastfocus small { display:block; margin-top:4px; font-size:13px; color:#ffffffb3; }
.truths { display:grid; gap:10px; }
.truth { padding:12px 14px; border-radius:12px; background:#ffffff12; border-left:3px solid #ffffff55; }
.truth.good { border-left-color:#51cf66; } .truth.weak { border-left-color:#ff922b; }
.truth .th { margin:0; font-weight:700; font-size:17px; } .truth .tb { margin:2px 0 6px; font-size:15px; color:#ffffffd9; }
.truth .ts { margin:0; display:flex; align-items:center; gap:10px; font-size:13px; color:#ffffffb3; }
.odots { width:118px; height:10px; flex:none; } .odots .on { fill:#fff; } .odots .off { fill:#ffffff33; }
.lastfocus span { display:block; font-size:12.5px; color:#ffffffa6; margin-bottom:2px; } .lastfocus b { color:#fff; }
.curve circle { fill:#f08c00; stroke:#0b0b0c; stroke-width:2; } .curve text { fill:#fff; font-size:14px; font-weight:700; text-anchor:middle; }
.end { display:flex; flex-wrap:wrap; gap:10px; margin-top:14px; padding-top:14px; border-top:1px solid #ffffff22; position:relative; z-index:5; }
.end a.home { background:#e8590c !important; color:#fff !important; font-weight:800; }
.tried { margin:12px 0 0; padding:10px 14px; border-radius:12px; background:#ffffff1a; font-size:15px; }
.end a, .end button { font:inherit; font-size:15px; color:#000; background:#fff; border:0; border-radius:999px; padding:10px 16px;
  text-decoration:none; cursor:pointer; } .end button { background:#ffffff26; color:#fff; }
.srows { display:grid; gap:14px; margin:10px 0; } .srow .k { margin:0; font-size:13px; color:#ffffffb3; } .srow .k b { color:#fff; }
.srow .sh { margin:2px 0 8px; font-size:20px; font-weight:800; } .srow .sd { margin:6px 0 0; font-size:13.5px; color:#ffffffcc; }
.shead { margin:4px 0 12px; } .shead b { font-weight:800; }
.sbox { display:grid; grid-template-columns:minmax(0, 1fr); gap:14px; align-items:center; }
@media (min-width:820px) { .sbox { grid-template-columns:minmax(0, 1.3fr) minmax(0, 1fr); gap:22px; } }
.smapw { max-width:560px; width:100%; }
.sgrid { display:grid; grid-template-columns:74px minmax(0, 1fr); gap:0 8px; }
/* the axes on the map's edges, in plain horizontal words: an up-down arrow with a label at each end, and one at each
   end of the bottom edge */
.yax { display:flex; flex-direction:column; align-items:flex-end; text-align:right; font-size:13px; font-weight:800; color:#fff;
  line-height:1.15; }
.yax .ln { flex:1; width:3px; margin:8px 12px 8px 0; background:#ffffffb3; border-radius:2px; position:relative; }
.yax .ln::before, .yax .ln::after { content:""; position:absolute; left:50%; margin-left:-6px; border:6px solid transparent; }
.yax .ln::before { top:-9px; border-bottom:8px solid #ffffffb3; border-top:0; }
.yax .ln::after { bottom:-9px; border-top:8px solid #ffffffb3; border-bottom:0; }
.xax { display:flex; justify-content:space-between; gap:8px; margin-top:8px; }
.xax .xend { font-size:13px; font-weight:800; color:#fff; white-space:nowrap; }
.smap { position:relative; aspect-ratio:5 / 4; border-radius:12px; overflow:hidden; border:2px solid #ffffff55; background:#0c0c0e; }
.smap .q { position:absolute; margin:0; padding:8px 10px; border:0; border-radius:0; cursor:pointer; text-align:left;
  display:flex; font:inherit; color:#fff; background:color-mix(in srgb, var(--qc) 20%, #0c0c0e);
  transition:background .15s, filter .15s; align-items:flex-start; }
.smap .q[data-s='cr'], .smap .q[data-s='hu'] { align-items:flex-end; }
.smap .q[data-s='sv'], .smap .q[data-s='cr'] { justify-content:flex-end; text-align:right; }
.smap .q:hover, .smap .q:focus-visible, .smap .q.on { background:color-mix(in srgb, var(--qc) 38%, #0c0c0e); outline:none; }
.smap .q:focus-visible { box-shadow:inset 0 0 0 3px #fff; }
.smap .qn { font-size:clamp(13px, 3.4vw, 19px); font-weight:900; letter-spacing:.04em; text-transform:uppercase;
  color:var(--qc); background:color-mix(in srgb, var(--qc) 18%, #0c0c0e); padding:2px 8px; border-radius:6px; }
.smap .mline { position:absolute; pointer-events:none; border:0 dashed #ffffffcc; }
.smap .mline.v { top:0; bottom:0; border-left-width:2px; } .smap .mline.h { left:0; right:0; border-top-width:2px; }
.smap .mlab { position:absolute; transform:translate(6px, 4px); font-size:10.5px; color:#fff; pointer-events:none;
  background:#000b; padding:1px 5px; border-radius:4px; white-space:nowrap; }
.smap .trail { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; }
.smap .trail line { stroke:#ffd43b; stroke-width:3; stroke-dasharray:6 4; vector-effect:non-scaling-stroke; }
.smap .mband { position:absolute; pointer-events:none; border-radius:12px; background:#3a3a40e6; border:2px solid #ffffffd9;
  display:grid; place-items:center; }
/* the name sits on the box's top edge, outside it: a dot inside the box never covers it */
.smap .mband span { position:absolute; left:-2px; bottom:100%; margin-bottom:3px; padding:1px 8px; border-radius:7px; background:#3a3a40; border:1px solid #ffffff8c;
  font-size:11px; font-weight:800; color:#fff; letter-spacing:.04em; text-transform:uppercase; white-space:nowrap; }
.smap .pdot { position:absolute; width:9px; height:9px; border-radius:50%; background:#b197fc; transform:translate(-50%, -50%);
  pointer-events:none; box-shadow:0 0 0 2px #0c0c0e; }
.mkey { display:flex; flex-wrap:wrap; gap:4px 14px; margin:6px 0 0 38px; font-size:12px; color:#ffffffb3; }
.mkey span { display:inline-flex; align-items:center; gap:6px; }
.mkey .k { display:inline-block; width:10px; height:10px; border-radius:50%; }
.mkey .k.usual { background:#fff; } .mkey .k.game { background:#ffd43b; } .mkey .k.past { background:#b197fc; }
.mkey .k.band { border-radius:3px; background:#ffffff1f; border:1px dashed #ffffff8c; }
.talk { max-width:560px; margin:16px 0 6px; padding:12px 14px; border-radius:12px; background:#ffffff0f; }
.talk .tk { margin:0; font-size:11px; letter-spacing:.06em; text-transform:uppercase; color:#ffffffb3; }
.talk .th { margin:2px 0 30px; font-size:17px; font-weight:800; } .talk .th b { color:#b197fc; }
.tbar { position:relative; height:10px; border-radius:5px; background:linear-gradient(90deg, #38d9a933, #ffffff12 50%, #b197fc33); }
.tbar i { position:absolute; top:50%; transform:translate(-50%, -50%); font-style:normal; }
.tbar .tm { width:2px; height:24px; background:#ffffffb3; }
.tbar .tm span { position:absolute; top:26px; left:50%; transform:translateX(-50%); font-size:10.5px; color:#ffffffb3; white-space:nowrap; }
.tbar .tdot { width:14px; height:14px; border-radius:50%; box-shadow:0 0 0 3px #0c0c0e; }
.tbar .tdot.usual { background:#fff; } .tbar .tdot.game { background:#ffd43b; }
.tbar .tdot span { position:absolute; bottom:calc(100% + 5px); left:50%; transform:translateX(-50%); font-size:11px; font-weight:800;
  color:#000; background:#fff; padding:0 5px; border-radius:4px; white-space:nowrap; }
.tbar .tdot.game span { background:#ffd43b; bottom:auto; top:calc(100% + 18px); }
.talk .tends { display:flex; justify-content:space-between; gap:8px; margin:46px 0 0; }
.talk .tend { font:inherit; font-size:13px; color:#ffffffd9; background:#ffffff0d; border:1px solid #ffffff26; border-radius:8px;
  padding:4px 10px; cursor:pointer; }
.talk .tend b { font-weight:800; } .talk .tend.j b { color:#63e6be; } .talk .tend.c b { color:#b197fc; }
.talk .tend:hover, .talk .tend:focus-visible, .talk .tend.on { background:#ffffff1f; border-color:#ffffff59; outline:none; }
.talk .prov { margin-left:6px; padding:1px 6px; border-radius:4px; border:1px solid #ffffff33; font-size:10px; letter-spacing:.04em; }
.talk .tpanel { margin-top:10px; min-height:92px; }
.talk .tinfo p { margin:0 0 6px; font-size:13px; line-height:1.45; color:#ffffffcc; } .talk .tinfo p:last-child { margin:0; }
.talk .tinfo p b { display:block; font-size:10.5px; text-transform:uppercase; letter-spacing:.06em; color:#ffffff99; }
.talk .tinfo .tin { font-size:16px; font-weight:800; color:#fff; } .talk .tinfo .tin em { margin-left:8px; font-style:normal;
  font-size:11px; font-weight:700; color:#ffffffb3; border:1px solid #ffffff40; padding:0 6px; border-radius:4px; }
.talk .tinfo[data-t='j'] .tin { color:#63e6be; } .talk .tinfo[data-t='c'] .tin { color:#b197fc; }
.talk .tnote { font-size:12px !important; color:#ffffff8c !important; }
.works { display:grid; gap:10px; max-width:560px; margin:12px 0 6px; }
.wrow { display:grid; grid-template-columns:minmax(0, 1.1fr) minmax(0, 1fr) 76px; gap:10px; align-items:center; padding:8px 10px;
  border-radius:10px; background:#ffffff0a; border-left:4px solid var(--qc); }
.wrow.best { background:color-mix(in srgb, var(--qc) 18%, transparent); }
.wrow .wn { margin:0; font-weight:800; color:var(--qc); font-size:15px; }
.wrow .wn small { display:block; font-weight:500; font-size:11.5px; color:#ffffffa6; }
.wrow .wtrk { height:10px; border-radius:5px; background:#ffffff14; overflow:hidden; }
.wrow .wtrk i { display:block; height:100%; background:var(--qc); opacity:.8; border-radius:5px; }
.wrow .wv { margin:0; text-align:right; font-weight:800; font-variant-numeric:tabular-nums; }
.wrow .wv small { display:block; font-weight:500; font-size:11px; color:#ffffffa6; }
.wcap { margin:0 0 6px; font-size:12px; color:#ffffff8c; }
.worked { margin:0 0 10px; font-size:15px; padding:10px 12px; border-radius:10px; background:#2f9e4433; border:1px solid #51cf6666; }
.sins { display:grid; gap:6px; max-width:620px; margin:12px 0 8px; }
.sinrow { padding:7px 10px; border-radius:10px; background:#ffffff0d; opacity:.55; }
.sinrow summary, .sinrow .sinhead { display:grid; grid-template-columns:minmax(0, 1.4fr) minmax(0, .8fr) 104px; gap:4px 10px; align-items:center; list-style:none; }
.sinrow summary { cursor:pointer; } .sinrow summary::-webkit-details-marker { display:none; }
.sinrow.on { opacity:1; } .sinrow.top { background:#ffffff24; outline:1px solid #ffffff59; }
.sinrow .sinn { margin:0; font-weight:800; font-size:15px; } .sinrow .sinn small { display:block; font-weight:500; font-size:11.5px; color:#ffffffa6; }
.sinrow .sinn b { display:inline-block; margin-left:6px; color:#ffffff8c; transition:transform .15s; } .sinrow[open] .sinn b { transform:rotate(90deg); }
.sinrow .sinsign.more { color:#ffffff8c; } .sintip { margin:0 0 6px; font-size:15px; padding:10px 12px; border-radius:10px; background:#ffffff14; }
.sinrow .wtrk { height:10px; border-radius:5px; background:#ffffff14; overflow:hidden; }
.sinrow .wtrk i { display:block; height:100%; background:#fff; opacity:.8; border-radius:5px; }
.sinrow .wv { margin:0; text-align:right; font-weight:800; font-variant-numeric:tabular-nums; }
.sinrow .wv small { display:block; font-weight:500; font-size:11px; color:#ffffffa6; white-space:nowrap; }
.sinrow .sinsign { margin:6px 0 0; font-size:13px; color:#ffffffd9; }
@media (max-width:520px) { .sinrow summary, .sinrow .sinhead { grid-template-columns:1fr 96px; } .sinrow .wtrk { display:none; } .sinrow:not(.on) .sinn small { display:none; } .sinrow { padding:5px 10px; } }
@media (max-width:520px) { .wrow { grid-template-columns:1fr 64px; } .wrow .wtrk { grid-column:1 / -1; grid-row:2; } .mkey { margin-left:30px; } }
.smap .ubox { position:absolute; pointer-events:none; border:2px solid #fff; background:#ffffff33; border-radius:8px; }
.smap .dot { position:absolute; width:16px; height:16px; border-radius:50%; transform:translate(-50%, -50%); pointer-events:none; }
.smap .dot.usual { background:#fff; box-shadow:0 0 0 3px #0c0c0e; }
.smap .dot.game { width:22px; height:22px; background:#ffd43b; box-shadow:0 0 0 3px #0c0c0e, 0 0 0 5px #ffd43b55;
  animation:spulse 1.8s ease-in-out 3; }
@keyframes spulse { 50% { box-shadow:0 0 0 3px #0c0c0e, 0 0 0 14px #ffd43b00; } }
@media (prefers-reduced-motion: reduce) { .smap .dot.game { animation:none; } }
.smap .dot span { position:absolute; left:50%; top:calc(100% + 5px); transform:translateX(-50%); white-space:nowrap;
  font-size:11.5px; font-weight:800; color:#000; background:#fff; padding:1px 6px; border-radius:5px; }
.smap .dot.game span { background:#ffd43b; top:auto; bottom:calc(100% + 6px); }
.axcap { margin:8px 0 0 82px; font-size:12px; color:#ffffffa6; } .axcap b { color:#ffffffd9; }
.sinfo { max-width:560px; min-height:120px; }
.sinfo .si { border-radius:12px; padding:12px 14px; background:#ffffff14; border-left:5px solid var(--qc, #ffd43b); }
.sinfo .si p { margin:0 0 7px; font-size:14px; line-height:1.45; color:#ffffffe0; } .sinfo .si p:last-child { margin:0; }
.sinfo .si p b { display:block; font-size:11px; text-transform:uppercase; letter-spacing:.06em; color:var(--qc); }
.sinfo .sdef p b { display:inline; font-size:inherit; text-transform:none; letter-spacing:0; }
.sinfo .sin { font-size:21px !important; font-weight:900; color:var(--qc) !important; }
.sinfo .sin span { display:block; font-size:13px; font-weight:600; color:#ffffffb3; }
.sinfo .sin em { display:inline-block; margin-top:4px; font-style:normal; font-size:11.5px; font-weight:800; color:#000;
  background:var(--qc); padding:1px 7px; border-radius:5px; }
.sinfo .tapme { font-size:12px !important; color:#ffffff8c !important; }
@media (max-width:520px) { .sgrid { grid-template-columns:62px minmax(0, 1fr); gap:0 6px; } .axcap { margin-left:68px; }
  .yax { font-size:11.5px; } .xax .xend { font-size:11.5px; }
  .smap .q { padding:6px 6px; } .smap .dot span { font-size:10.5px; } }
.sbar { position:relative; height:10px; border-radius:5px; background:linear-gradient(90deg, #ffffff22, #ffffff44); }
.sbar i { position:absolute; top:-4px; width:4px; height:18px; border-radius:2px; transform:translateX(-50%); }
.sbar .usual { background:#ffffff99; } .sbar .this { background:#ffd43b; width:6px; }
.sends { display:flex; justify-content:space-between; margin:4px 0 0; font-size:12px; color:#ffffff99; }
.evline { margin:6px 0 0; font-size:14.5px; color:#ffffffcc; font-variant-numeric:tabular-nums; } .evline b { color:#fff; font-weight:700; }
.evline span { color:#ffffff8c; }
.slide .u-more { margin-top:8px; } .slide .u-more > summary { color:#fff; } .slide .u-more > div { color:#ffffffd9; }
.slide .u-btn { margin-top:12px; } .slide .u-btn:not(.go) { color:#fff; background:#ffffff1f; border-color:#ffffff33; }
.slipped { margin:0 0 10px; padding:10px 14px; border-radius:12px; background:#ffffff12; border-left:4px solid #e8a400; font-size:15.5px; }
.endgo { display:flex; flex-wrap:wrap; gap:8px; margin:14px 0 0; } .endgo .u-btn { margin:0; }
.twocol { display:grid; grid-template-columns:1fr 1fr; gap:10px; margin:8px 0 12px; }
.kept { padding:10px 12px; border-radius:12px; background:#ffffff12; } .kept .k { margin:0 0 2px; font-size:12px; text-transform:uppercase;
  letter-spacing:.08em; color:#ffffffb3; } .kept p { margin:0; font-weight:700; } .kept.good { box-shadow:inset 3px 0 0 #51cf66; }
@media (max-width:520px) { .twocol { grid-template-columns:1fr; } }
.chapters { position:absolute; top:22px; left:12px; z-index:7; } .chapters > summary { list-style:none; cursor:pointer; color:#fff;
  font-size:20px; padding:4px 8px; border-radius:8px; } .chapters > summary::-webkit-details-marker { display:none; }
.chapters ol { position:absolute; top:36px; left:0; margin:0; padding:6px; list-style:none; min-width:240px; max-height:70vh; overflow:auto;
  background:#1d1d1b; border:1px solid #ffffff2e; border-radius:12px; box-shadow:0 12px 30px #0009; counter-reset:c; }
.chapters li { counter-increment:c; } .chapters li button { all:unset; display:block; width:100%; box-sizing:border-box; cursor:pointer;
  padding:8px 10px; border-radius:8px; color:#fff; font-size:14px; } .chapters li button::before { content:counter(c) ". "; color:#ffffff80; }
.chapters li button:hover, .chapters li button:focus-visible { background:#ffffff1a; }
.resume { position:absolute; left:50%; bottom:44px; transform:translateX(-50%); z-index:8; display:flex; gap:8px; flex-wrap:wrap; justify-content:center;
  padding:10px; border-radius:14px; background:#1d1d1bee; border:1px solid #ffffff2e; } .resume .fromstart { color:#fff; }
.dur { color:#ffffffb3; }
.bars { position:absolute; top:12px; left:48px; right:48px; display:flex; gap:4px; z-index:4; }
.bars i { flex:1; height:3px; background:#ffffff40; border-radius:2px; overflow:hidden; }
.bars b { display:block; height:100%; width:0; background:#fff; transition:width .35s ease; }
.close { position:absolute; top:4px; right:8px; z-index:6; background:none; border:0; color:#fff; font-size:28px; cursor:pointer; }
.nav { position:absolute; bottom:22px; z-index:5; width:48px; height:48px; border-radius:50%; display:grid; place-items:center;
  color:#fff; background:#ffffff1a; border:1px solid #ffffff38; box-shadow:0 6px 24px #0006; cursor:pointer;
  -webkit-backdrop-filter:blur(10px); backdrop-filter:blur(10px); transition:background .2s, transform .2s, opacity .25s; }
.nav svg { width:24px; height:24px; fill:none; stroke:currentColor; stroke-width:2.6; stroke-linecap:round; stroke-linejoin:round; }
.nav:hover { background:#ffffff33; transform:scale(1.07); } .nav:active { background:#ffffff4d; }
.nav:focus-visible { outline:2px solid #fff; outline-offset:3px; }
.nav.prev { left:18px; } .nav.next { right:18px; }
.nav[disabled] { opacity:0; pointer-events:none; }
.nav.next.invite { animation:invite 1.6s ease-in-out 1.2s 3; }
@keyframes invite { 0%, 100% { box-shadow:0 6px 24px #0006, 0 0 0 0 #ffffff55; } 50% { box-shadow:0 6px 24px #0006, 0 0 0 10px #ffffff00; } }
@media (prefers-reduced-motion: reduce) { .nav.next.invite { animation:none; } }
.slide { padding-bottom:92px; }
/* a card taller than the screen (a small phone, or the story shown in a frame) scrolls inside itself from its top,
   instead of spilling under the progress bars and the arrows */
.slide { overflow-y:auto; align-items:safe center; scrollbar-width:none; }
.slide::-webkit-scrollbar { display:none; }
/* where the arrows sit at the bottom of the screen the card ends above them, so its text never scrolls underneath */
@media (max-width:899.98px), (max-height:519.98px) { .slide { bottom:84px; padding-bottom:14px; } }
.hint { position:absolute; bottom:8px; width:100%; text-align:center; font-size:11.5px; color:#ffffff73; margin:0; z-index:4;
  pointer-events:none; }
@media (hover: none) { .hint .keys { display:none; } }
"""

JS = """
(() => {
  // The think-first cards are a quiz on a game still fresh in mind. A day after it was played those cards are taken out,
  // with their progress bar and their line in the list of cards; the numbers other cards are known by are shifted to match.
  const QUIZ_HOURS = 24, played = Date.parse(document.body.dataset.played || '');
  const every = [...document.querySelectorAll('.slide')];
  const gone = played && Date.now() - played > QUIZ_HOURS * 3600e3 ? every.map((s, k) => (s.dataset.kind === 'try' ? k : -1)).filter(k => k >= 0) : [];
  const remap = (k) => k - gone.filter(g => g < k).length;
  if (gone.length) {
    const bi = [...document.querySelectorAll('.bars i')], li = [...document.querySelectorAll('.chapters li')];
    gone.forEach(k => { every[k].remove(); if (bi[k]) bi[k].remove(); if (li[k]) li[k].remove(); });
    document.querySelectorAll('.chapters [data-go]').forEach(b => { b.dataset.go = remap(+b.dataset.go); });
  }
  const slides = [...document.querySelectorAll('.slide')], bars = [...document.querySelectorAll('.bars b')];
  const prev = document.querySelector('.nav.prev'), next = document.querySelector('.nav.next');
  const count = document.querySelector('.hint .count');
  const FRAME_MS = 2200;  // a board that plays through moves shows each frame this long
  let i = 0, frameTimer = 0;
  function frames(slide) {
    clearInterval(frameTimer);
    const fr = [...slide.querySelectorAll('.fr')], cap = slide.querySelector('.framecap');
    if (!fr.length) return;
    let k = 0;
    const step = () => { fr.forEach((f, j) => f.classList.toggle('on', j === k)); cap.textContent = fr[k].dataset.cap; };
    step();
    frameTimer = setInterval(() => { k = (k + 1) % fr.length; step(); }, FRAME_MS);
  }
  // anonymous counts: a player's own story opened, and read to the last card (the public sample counts separately)
  const own = location.pathname.indexOf('/u/') === 0; let ended = false;
  if (own) try { navigator.sendBeacon('/api/event', 'story_open'); } catch (e) {}
  // On a phone a card is made to fit the screen, so reading the story is only ever a tap, never a scroll: first the
  // board gets smaller (down to BOARD_MIN of the width), then the whole card. Below FIT_MIN the text would be too
  // small to read: then the card keeps that size and scrolls as before.
  const FIT_MIN = 0.72, BOARD_MIN = 0.58, phone = matchMedia('(max-width:899.98px), (max-height:519.98px)');
  function fit(slide) {
    const inner = slide && slide.querySelector('.inner');
    if (!inner) return;
    const vis = inner.querySelector(':scope > .visual');
    inner.style.zoom = '';
    if (vis) { vis.style.maxWidth = ''; vis.style.marginInline = ''; }
    if (!phone.matches) return;
    const cs = getComputedStyle(slide), room = slide.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
    let need = inner.offsetHeight;
    if (need > room + 1 && vis && vis.querySelector('.board')) {
      const w = vis.offsetWidth;
      vis.style.maxWidth = Math.max(BOARD_MIN * w, w - (need - room)) + 'px'; vis.style.marginInline = 'auto';
      need = inner.offsetHeight;
    }
    if (need > room + 1) inner.style.zoom = Math.max(FIT_MIN, room / need).toFixed(3);
    slide.scrollTop = 0;
  }
  addEventListener('resize', () => fit(slides[i]));
  addEventListener('toggle', e => { if (e.target.open === false) fit(slides[i]); }, true);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => fit(slides[i]));
  function show(n) {
    i = Math.max(0, Math.min(slides.length - 1, n));
    slides.forEach((s, k) => s.classList.toggle('on', k === i));
    fit(slides[i]);
    bars.forEach((b, k) => b.style.width = k <= i ? '100%' : '0');
    prev.disabled = i === 0;
    next.disabled = i === slides.length - 1;
    if (i === slides.length - 1 && !ended && own) { ended = true; try { navigator.sendBeacon('/api/event', 'story_end'); } catch (e) {} }
    count.textContent = `${i + 1} / ${slides.length}`;
    try { localStorage.setItem('tc-story-at:' + location.pathname, String(i)); } catch (e) {}
    const r = document.querySelector('.resume'); if (r && i > 0) r.hidden = true;
    frames(slides[i]);
  }
  prev.onclick = () => show(i - 1);
  next.onclick = () => { next.classList.remove('invite'); show(i + 1); };
  const replay = document.querySelector('.replay');
  if (replay) replay.onclick = () => show(0);
  document.querySelectorAll('.skip').forEach(b => b.onclick = () => show(i + 1));
  // back from practicing a position: what you chose there, and straight to that card
  document.querySelectorAll('.tried').forEach(t => { try { const r = JSON.parse(sessionStorage.getItem('tc-tried:' + t.dataset.ref) || 'null');
    if (r && r.san) { t.textContent = `You chose ${r.san} when you practiced it (${r.grade}). The next card shows what happened in the game.`; t.hidden = false;
      const nx = t.closest('.slide').nextElementSibling, inner = nx && nx.querySelector('.inner');  // and on the card it explains
      if (inner) { const c = document.createElement('p'); c.className = 'tried'; c.textContent = `You chose ${r.san} here (${r.grade}). This is what happened in the game.`; inner.prepend(c); } } } catch (e) {} });
  const hs = /^#s([0-9]+)$/.exec(location.hash); if (hs) setTimeout(() => show(remap(+hs[1])), 0);
  // the card list: jump to any card
  const chap = document.querySelector('.chapters');
  document.querySelectorAll('.chapters [data-go]').forEach(b => b.onclick = () => { chap.open = false; show(+b.dataset.go); });
  // resume where you stopped (this browser remembers the card you were on, per game)
  const RKEY = 'tc-story-at:' + location.pathname;
  const res = document.querySelector('.resume');
  try { const at = +localStorage.getItem(RKEY) || 0;
    if (!hs && at > 0 && at < slides.length - 1) { res.hidden = false;
      res.querySelector('.go').onclick = () => { res.hidden = true; show(at); };
      res.querySelector('.fromstart').onclick = () => { res.hidden = true; }; } } catch (e) {}
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !fb.hidden) { closeFb(); return; }
    if (busy(e)) return;
    if (e.key === 'ArrowRight' || e.key === 'PageDown') { e.preventDefault(); next.classList.remove('invite'); show(i + 1); }
    else if (e.key === 'ArrowLeft' || e.key === 'PageUp') { e.preventDefault(); show(i - 1); }
    else if (e.key === 'Home') show(0); else if (e.key === 'End') show(slides.length - 1);
  });
  // The style map: hovering (or tapping, or focusing) a style shows what it means under the map; leaving the map, or
  // tapping the same style again, goes back to what this game was.
  document.querySelectorAll('.smap').forEach((map) => {
    const panel = map.closest('.inner').querySelector('.sinfo');
    if (!panel) return;
    let pinned = null;
    const showS = (k) => {
      panel.querySelectorAll('.si').forEach((el) => { el.hidden = k ? el.dataset.s !== k : !el.classList.contains('sdef'); });
      map.querySelectorAll('.q').forEach((q) => q.classList.toggle('on', q.dataset.s === k));
    };
    map.querySelectorAll('.q').forEach((q) => {
      q.addEventListener('mouseenter', () => showS(q.dataset.s));
      q.addEventListener('focus', () => showS(q.dataset.s));
      q.addEventListener('click', () => { pinned = pinned === q.dataset.s ? null : q.dataset.s; showS(pinned); });
    });
    map.addEventListener('mouseleave', () => showS(pinned));
  });
  // How you talk: hovering or tapping Judge / Calculator explains it under the strip; leaving goes back.
  document.querySelectorAll('.talk').forEach((tk) => {
    let pinned = null;
    const showT = (t) => {
      tk.querySelectorAll('.tinfo').forEach((el) => { el.hidden = t ? el.dataset.t !== t : !el.classList.contains('tdef'); });
      tk.querySelectorAll('.tend').forEach((b) => b.classList.toggle('on', b.dataset.t === t));
    };
    tk.querySelectorAll('.tend').forEach((b) => {
      b.addEventListener('mouseenter', () => showT(b.dataset.t));
      b.addEventListener('focus', () => showT(b.dataset.t));
      b.addEventListener('click', () => { pinned = pinned === b.dataset.t ? null : b.dataset.t; showT(pinned); });
    });
    tk.querySelector('.tends').addEventListener('mouseleave', () => showT(pinned));
  });
  // Swipe on a touch screen: left for the next card, right to go back.
  let x0 = null, y0 = null;
  document.addEventListener('touchstart', e => { x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; }, { passive: true });
  document.addEventListener('touchend', e => {
    if (x0 === null || busy(e)) return;
    const dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0;
    if (Math.abs(dx) > 50 && Math.abs(dx) > 1.5 * Math.abs(dy)) show(i + (dx < 0 ? 1 : -1));
    x0 = null;
  });
  // "Doesn't make sense?": report the card on screen (kept privately, read to improve the stories).
  const flag = document.querySelector('.flag'), fb = document.querySelector('.fb');
  const m = location.pathname.match(/\\/u\\/([a-z0-9_-]+)\\/games\\/([A-Za-z0-9]{8})/) || location.pathname.match(/\\/games\\/([A-Za-z0-9]{8})/);
  const owner = m && m.length > 2 ? m[1] : '', gid = m ? m[m.length - 1] : '';
  const closeFb = () => { fb.hidden = true; flag.focus(); };
  flag.onclick = () => {
    fb.hidden = !fb.hidden;
    fb.querySelector('.fbdone').hidden = true; fb.querySelector('.fbr').hidden = false;
    if (!fb.hidden) fb.querySelector('input:checked').focus();
  };
  fb.querySelector('.fbcancel').onclick = closeFb;
  fb.querySelector('.fbsend').onclick = async () => {
    const s = slides[i], meta = s.querySelector('.meta');
    const body = { owner, game_id: gid, reason: fb.querySelector('input:checked').value,
      comment: fb.querySelector('textarea').value,
      card: { index: i, kind: s.dataset.kind, ply: meta ? +meta.dataset.ply : null,
              title: (s.querySelector('h1, h2') || {}).innerText || '', text: s.innerText.slice(0, 1500) } };
    try {
      await fetch('/api/feedback', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch (err) { /* offline: nothing to do */ }
    fb.querySelector('.fbr').hidden = true; fb.querySelector('.fbdone').hidden = false;
    fb.querySelector('textarea').value = '';
    setTimeout(() => { fb.hidden = true; }, 1600);
  };
  const busy = (e) => !fb.hidden || (e.target && e.target.closest && e.target.closest('.fb'));
  next.classList.add('invite');
  show(0);
})();
"""


def write(path, story: dict) -> None:
    path.write_text(render(story), encoding="utf-8")


def to_json(story: dict) -> str:
    return json.dumps({k: v for k, v in story.items() if k != "orientation"})
