"""Something we noticed: patterns across your games that only show up because the review has your arrows, your
voice and the engine together.

    findings(games, rows=None) -> [{"key", "title", "body", "n", "what", "p", "tone", "detail"}], surest first

Each finding compares two rates from your rapid and slower games, time trouble left out, and is only returned when
both sides have ui.MIN_LIMITED observations behind them and the difference is very likely real: NOTICE (90%), with
the same sceptical prior as the focus check, and bayes.VERY (95%) where the finding is the best of several tries (which
piece, which phase, which phrase), because looking in many places finds something by luck. Nothing is claimed
otherwise: an empty list is a fine answer. Two comparisons only count one way round, because the other way has an
obvious cause that isn't your thinking: moves with nothing recorded are mostly the easy ones, and positions where
you saw their reply coming are mostly the sharp ones.

The home page shows one finding at a time (card), the Training tab lists them all (section). Wording stays with the
evidence: what you recorded (drew or said), never what you considered.

  said_drawn   ideas you said out loud against ideas you only drew: how often each was a good move
  quiet_phase  the part of the game where your recording stops
  quiet_cost   moves with nothing recorded against moves with something
  long_think   long thinks with several recorded ideas against long thinks with one or none
  first_idea   playing your first recorded idea against switching to a later one
  blind_spot   a piece the engine's best moves use more than your recorded ideas do
  their_idea   their idea recorded first when you're winning against otherwise
  their_reply  their actual reply among your recorded ideas, and whether your move then held up
  after_slip   the three moves after a costly one against the rest

Reading meaning from speech (SPEECH, off until the classifier has been spot-checked by hand):

  outlook      upbeat remarks while the engine had you worse, worried ones while it had you better
  phrase       a phrase of yours that comes before costly moves more than your other remarks do
"""

from __future__ import annotations

import html
import statistics

from . import bayes, style, ui
from . import gaps

NOTICE = 0.90  # a difference is a finding from this chance on (the focus check says "improving" from 80%)
SPEECH = False  # the two findings that read meaning from what you said: shown only once the word lists are checked
AHEAD = 0.65  # win chance from which you're "winning"
SLIP, FOLLOW = 0.10, 3  # a costly move, and how many of your moves after it count as "after a slip"
LOW_S, LOW_SHARE = 60, 0.10  # a low clock: under a minute, or under a tenth of the starting time
OPENING_BOOK = 8  # moves left out of clock findings: the opening is played fast by everyone
LONG, LONG_MIN = 2.0, 20  # a long think: this many times that game's usual, and at least this many seconds
PHASES = (("the opening (to move 12)", 1, 12), ("the middlegame (moves 13 to 30)", 13, 30), ("the late game (after move 30)", 31, 999))
PIECES = {"N": "knight", "B": "bishop", "R": "rook", "Q": "queen", "K": "king"}
ROSY_BELOW, GLOOMY_ABOVE = 0.40, 0.60


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _moves(games: list[dict]):
    """(game, move, moves of that game) for every reviewed move outside time trouble."""
    for g in games:
        rep = g["report"]
        tt = (rep.get("thresholds") or {}).get("time_trouble", 30)
        ms = [m for m in rep.get("moves", []) if not m.get("skipped")]
        for m in ms:
            if m.get("clock_before") is not None and m["clock_before"] < tt:
                continue
            yield g, m, ms


def _recorded(m: dict) -> bool:
    return bool(m.get("drawn_candidates") or m.get("drawn_opponent_ideas"))


def _piece(san: str | None) -> str | None:
    """'rook' for Rxd5, 'pawn' for e4; None for castling or nothing."""
    if not san or san[0] == "O":
        return None
    return PIECES.get(san[0], "pawn" if san[0].islower() else None)


def _sure(ka: int, na: int, kb: int, nb: int) -> float | None:
    """The chance rate A is really above rate B, or None when either side is too thin to say or the counts
    themselves show no difference."""
    if min(na, nb) < ui.MIN_LIMITED or ka * nb == kb * na:
        return None
    p = bayes.prob_greater_prior(ka, na, kb, nb, bayes.sceptic((ka + kb) / (na + nb)))
    return p if (p > 0.5) == (ka * nb > kb * na) else None


def _pc(k: int, n: int) -> str:
    return f"{k} of {n} ({k / n:.0%})"


def _finding(key, title, body, n, what, p, tone="neutral", detail="") -> dict:
    return {"key": key, "title": title, "body": body, "n": n, "what": what, "p": p, "tone": tone, "detail": detail}


def _split(key, a, b, title_a, title_b, body, what, bad_high=True, detail="", bar=None) -> dict | None:
    """A finding from two (k, n) rates when their difference is likely real. title_a when A's rate is the higher
    one, title_b when B's is. body(a, b) -> the sentence with the counts. bad_high: a higher rate is the worse one
    (costly moves); None when neither side is better."""
    p = _sure(*a, *b)
    bar = NOTICE if bar is None else bar
    if p is None or (p < bar and p > 1 - bar):
        return None
    a_high = p >= bar
    title = title_a if a_high else title_b
    if not title:
        return None
    sure = max(p, 1 - p)
    tone = "neutral" if bad_high is None else "caution"
    how = ("Very likely a real difference in your games so far." if sure >= bayes.VERY else
           f"{bayes.odds(sure).capitalize()} that the difference is real.")
    return _finding(key, title, f"{body(a, b)} {how}",
                    min(a[1], b[1]), what, sure, tone, detail)


# ---------------------------------------------------------------- arrows, clocks and the engine


def said_drawn(games):
    said, drawn = [0, 0], [0, 0]
    for _, m, _ in _moves(games):
        for d in m.get("drawn_candidates") or []:
            if not d.get("legal") or d.get("how") not in ("arrow", "said", "arrow+said"):
                continue
            side = drawn if d["how"] == "arrow" else said
            side[0] += bool(d.get("engine_candidate"))
            side[1] += 1
    return _split("said_drawn", tuple(said), tuple(drawn),
                  "The ideas you say out loud are your better ones", "The ideas you only draw are your better ones",
                  lambda a, b: (f"Of the moves you said out loud, {_pc(*a)} were good moves by the engine's count; of the "
                                f"moves you only drew, {_pc(*b)}."),
                  "moves you said out loud" if said[1] <= drawn[1] else "moves you only drew", bad_high=None,
                  detail="A good move is one within the engine's margin of the best. Said includes moves you both drew and said.")


def _base(rep: dict) -> int:
    """The game's starting time in seconds (600 for 10+0)."""
    try:
        return max(1, int(str(rep["game"].get("time_control") or "600").split("+")[0]))
    except ValueError:
        return 600


def _low(m: dict, rep: dict) -> bool:
    """A low clock: under a minute, or under a tenth of the starting time. (Wider than time trouble, which is the
    last 30 seconds and is left out of thinking measures altogether.)"""
    c = m.get("clock_before")
    return c is not None and c < max(LOW_S, LOW_SHARE * _base(rep))


def quiet_phase(games):
    """The part of the game where your recording stops, with the clock taken out: a move made on a low clock is left
    out of both sides, so what is found is about the phase and not about running short of time (which nobody can
    record their way out of). It is about what was recorded, not how you played, and is shown after the other
    observations (LAST)."""
    per = {name: [0, 0] for name, _, _ in PHASES}
    where = {name: [] for name, _, _ in PHASES}  # the game of each unrecorded move, by phase
    for g, m, _ in _moves(games):
        if _low(m, g["report"]):
            continue
        for name, lo, hi in PHASES:
            if lo <= m["move_number"] <= hi:
                per[name][0] += not _recorded(m)
                per[name][1] += 1
                if not _recorded(m):
                    where[name].append(g["id"])
    total = _sum(per.values())
    best = None
    for name, (k, n) in per.items():
        rest = (total[0] - k, total[1] - n)
        f = _split("quiet_phase", (k, n), rest, f"Your recording stops in {name.split(' (')[0]}", "",
                   lambda a, b, name=name: (f"In {name}, {_pc(*a)} of your moves have no arrow and no words; in the rest of "
                                            f"the game, {_pc(*b)}. Moves made on a low clock are left out of both."),
                   f"moves in {name.split(' (')[0]}" if n <= rest[1] else "moves in the rest of the game",
                   detail="This is not the clock: moves with under a minute, or under a tenth of your time, left are not "
                          "counted. Where nothing is recorded the review can't tell what you saw, so its findings there "
                          "are thinner. One arrow on the move you are about to play is enough to change that.",
                   bar=bayes.VERY)
        if not f:
            continue
        quiet = where[name]
        top = max((quiet.count(x) for x in set(quiet)), default=0)
        if quiet and top > len(quiet) / 2:
            continue  # most of it is one game: an incident, not a pattern
        if best is None or f["p"] > best["p"]:
            best = f
    return best


def low_clock(games):
    """Do your costly moves cluster when the clock is low? Every reviewed move counts here, time trouble included."""
    low, rest, hit = [0, 0], [0, 0], set()
    for g in games:
        for m in g["report"].get("moves", []):
            if m.get("skipped") or m.get("clock_before") is None:
                continue
            side = low if _low(m, g["report"]) else rest
            side[0] += bool(m.get("mistake"))
            side[1] += 1
            if side is low:
                hit.add(g["id"])
    if len(hit) < 2:
        return None  # a low clock in one game is not a habit
    return _split("low_clock", tuple(low), tuple(rest), "Your costly moves cluster when the clock runs low", "",
                  lambda a, b: f"With a low clock, {_pc(*a)} of your moves were costly; with time in hand, {_pc(*b)}.",
                  "moves with a low clock" if low[1] <= rest[1] else "moves with time in hand",
                  detail=(f"A low clock is under a minute, or under a tenth of your starting time. It happened in {len(hit)} of your "
                          f"{len(games)} games. Positions late in a game are harder too, so part of this is the position. What helps "
                          "either way: bank time earlier by moving faster where one move is clearly best."))


def time_in_hand(games):
    """With plenty of clock, do your quick moves go wrong more than your slower ones, or the other way round?"""
    quick, slow = [0, 0], [0, 0]
    for g in games:
        times = [m["own_time_s"] for _, m, _ in _moves([g]) if m.get("own_time_s")]
        if len(times) < 6:
            continue
        usual = statistics.median(times)
        base = _base(g["report"])
        for _, m, _ in _moves([g]):
            t, c = m.get("own_time_s"), m.get("clock_before")
            if not t or c is None or c < base / 3 or m["move_number"] <= OPENING_BOOK:
                continue
            side = quick if t < usual / 2 else slow if t > usual else None
            if side is not None:
                side[0] += bool(m.get("mistake"))
                side[1] += 1
    return _split("time_in_hand", tuple(quick), tuple(slow),
                  "With time on the clock, your quick moves go wrong more often",
                  "With time on the clock, your slower moves go wrong more often",
                  lambda a, b: (f"With a third or more of your time left, moves played in under half your usual time: "
                                f"{_pc(*a)} costly; moves you took longer than usual over: {_pc(*b)}."),
                  "quick moves with time in hand" if quick[1] <= slow[1] else "slower moves with time in hand",
                  detail=("If the quick ones go wrong, the clock isn't the problem: the time was there and wasn't used. If the "
                          "slower ones do, the time is being spent without settling the question, often on positions that were "
                          "hard anyway. Opening moves are left out."))


def quiet_cost(games):
    quiet, shown = [0, 0], [0, 0]
    for _, m, _ in _moves(games):
        side = shown if _recorded(m) else quiet
        side[0] += bool(m.get("mistake"))
        side[1] += 1
    return _split("quiet_cost", tuple(quiet), tuple(shown),
                  "Moves with nothing recorded go wrong more often", "",
                  lambda a, b: (f"With no arrow and no words, {_pc(*a)} of your moves were costly; with something "
                                f"recorded, {_pc(*b)}."),
                  "moves with nothing recorded" if quiet[1] <= shown[1] else "moves with something recorded",
                  detail="A costly move gave away 5% or more of your winning chances.")


def long_think(games):
    wide, narrow = [0, 0], [0, 0]
    for g in games:
        times = [m["own_time_s"] for _, m, _ in _moves([g]) if m.get("own_time_s")]
        if len(times) < 6:
            continue
        usual = statistics.median(times)
        for _, m, _ in _moves([g]):
            t = m.get("own_time_s") or 0
            if t < LONG_MIN or t < LONG * usual:
                continue
            ideas = len({d.get("move_san") for d in m.get("drawn_candidates") or [] if d.get("legal")})
            side = wide if ideas >= 3 else narrow if ideas <= 1 else None
            if side is not None:
                side[0] += bool(m.get("mistake"))
                side[1] += 1
    return _split("long_think", tuple(narrow), tuple(wide),
                  "Your long thinks go better when there's more on the board",
                  "Your long thinks with several ideas go wrong more often",
                  lambda a, b: (f"Long thinks with one recorded idea or none: {_pc(*a)} costly. Long thinks with three or "
                                f"more recorded ideas: {_pc(*b)}."),
                  "long thinks with few ideas" if narrow[1] <= wide[1] else "long thinks with several ideas",
                  detail=f"A long think is at least {LONG:g} times your usual in that game and {LONG_MIN} seconds.")


def first_idea(games):
    first, later = [0, 0], [0, 0]
    for _, m, _ in _moves(games):
        o = m.get("order") or {}
        if (o.get("ideas") or 0) < 2 or o.get("first_played") is None:
            continue
        side = first if o["first_played"] else later
        side[0] += bool(m.get("mistake"))
        side[1] += 1
    return _split("first_idea", tuple(later), tuple(first),
                  "Your first idea holds up better than the ones you switch to",
                  "Switching away from your first idea pays off",
                  lambda a, b: (f"When you played a later idea, {_pc(*a)} of those moves were costly; when you played "
                                f"your first recorded idea, {_pc(*b)}."),
                  "moves where you switched" if later[1] <= first[1] else "moves where you played your first idea",
                  detail="Counted on moves where you recorded two or more different ideas of your own.")


def blind_spot(games):
    best, ideas = {}, {}
    nb = ni = 0
    for _, m, _ in _moves(games):
        p = _piece(m.get("best_move_san"))
        if p:
            best[p] = best.get(p, 0) + 1
            nb += 1
        for d in m.get("drawn_candidates") or []:
            q = _piece(d.get("move_san")) if d.get("legal") else None
            if q:
                ideas[q] = ideas.get(q, 0) + 1
                ni += 1
    out = None
    for piece, k in best.items():
        f = _split("blind_spot", (k, nb), (ideas.get(piece, 0), ni), f"Your {piece} moves get fewer arrows than they earn", "",
                   lambda a, b, piece=piece: (f"The engine's best move was a {piece} move in {_pc(*a)} positions; {piece} "
                                              f"moves are {_pc(*b)} of the ideas you recorded."),
                   "positions" if nb <= ni else "recorded ideas", bad_high=None,
                   detail="Not every best move needs an arrow, but a piece that rarely gets one is worth one more look.",
                   bar=bayes.VERY)
        if f and k >= ui.MIN_LIMITED and (out is None or f["p"] > out["p"]):
            out = f
    return out


def their_idea(games):
    ahead, other = [0, 0, 0], [0, 0, 0]  # passes that started with their idea, passes, decisions
    for _, m, _ in _moves(games):
        o = m.get("order") or {}
        s = gaps.starts(o)
        if s is None or m.get("wp_before") is None:
            continue
        side = ahead if m["wp_before"] >= AHEAD else other
        side[0] += s[0]  # every pass counts: the passes that started with their idea, of all passes
        side[1] += s[1]
        side[2] += 1
    # the share is of passes; it is weighed as that many decisions (passes on one decision aren't separate evidence)
    other, ahead = ([round(d * k / n), d] if n else [0, 0] for k, n, d in (other, ahead))
    return _split("their_idea", tuple(other), tuple(ahead),
                  "When you're winning, their idea comes later", "When you're winning, you check their idea first more often",
                  lambda a, b: (f"When the game was level or against you, {a[0] / a[1]:.0%} of your looks started with their "
                                f"idea (over {a[1]} decisions); when you were winning, {b[0] / b[1]:.0%} (over {b[1]})."),
                  "decisions while winning" if ahead[1] <= other[1] else "decisions while level or behind", bad_high=None,
                  detail=f"Winning: the engine had you at {AHEAD:.0%} or better before the move.")


def their_reply(games):
    seen, unseen = [0, 0], [0, 0]
    for _, m, _ in _moves(games):
        r = m.get("reply")
        if not r or not _recorded(m):
            continue
        side = seen if r.get("recorded") else unseen
        side[0] += bool(m.get("mistake"))
        side[1] += 1
    total = seen[1] + unseen[1]
    lead = f"Their actual reply was among your recorded ideas on {_pc(seen[1], total)} moves. " if total else ""
    return _split("their_reply", tuple(unseen), tuple(seen),
                  "Your moves hold up better when you've recorded their reply", "",
                  lambda a, b: (f"{lead}When it wasn't, {_pc(*a)} of your moves were costly; when it was, {_pc(*b)}."),
                  "moves with their reply recorded" if seen[1] <= unseen[1] else "moves without their reply recorded",
                  detail="Their reply counts as recorded when you drew or said the move they went on to play, before you moved.")


def after_slip(games):
    after, rest = [0, 0], [0, 0]
    for g in games:
        left = 0
        for m in [m for m in g["report"].get("moves", []) if not m.get("skipped")]:
            tt = (g["report"].get("thresholds") or {}).get("time_trouble", 30)
            if not (m.get("clock_before") is not None and m["clock_before"] < tt):
                side = after if left else rest
                side[0] += bool(m.get("mistake"))
                side[1] += 1
            left = FOLLOW if (m.get("wp_loss") or 0) >= SLIP else max(0, left - 1)
    return _split("after_slip", tuple(after), tuple(rest),
                  "One slip tends to bring another", "You steady yourself after a slip",
                  lambda a, b: (f"In the {FOLLOW} moves after one that cost {SLIP:.0%} or more, {_pc(*a)} were costly; "
                                f"otherwise, {_pc(*b)}."),
                  "moves after a slip" if after[1] <= rest[1] else "other moves",
                  detail="Positions after a slip are often harder, so part of this is the position and not you. What helps "
                         "either way: one plain sentence about what happened, then a fresh look at their threats.")


# ---------------------------------------------------------------- reading meaning from speech (off until checked)


def _tone_rows(games):
    for g in games:
        for r in (g["report"].get("tone") or {}).get("moves") or []:
            if not r.get("tt"):
                yield g, r


def outlook(games):
    """Do you sound better or worse than the board? Upbeat remarks with the engine below ROSY_BELOW against worried
    remarks with it above GLOOMY_ABOVE."""
    up = [r for _, r in _tone_rows(games) if r["mood"] == "upbeat"]
    wo = [r for _, r in _tone_rows(games) if r["mood"] == "worried"]
    rosy, gloomy = sum(r["wp_before"] < ROSY_BELOW for r in up), sum(r["wp_before"] > GLOOMY_ABOVE for r in wo)
    return _split("outlook", (gloomy, len(wo)), (rosy, len(up)),
                  "You tend to sound worse than your position is", "You tend to sound better than your position is",
                  lambda a, b: (f"Of your worried remarks, {_pc(*a)} came with the engine giving you {GLOOMY_ABOVE:.0%} or more; "
                                f"of your upbeat ones, {_pc(*b)} came with it giving you under {ROSY_BELOW:.0%}."),
                  "worried remarks" if len(wo) <= len(up) else "upbeat remarks", bad_high=None,
                  detail="Mood comes from plain word lists, set against the engine's number at that move.")


def phrase(games):
    """A phrase of yours that comes before costly moves more than the rest of what you say."""
    per, total = {}, [0, 0]
    for _, r in _tone_rows(games):
        if r["mood"] == "quiet":
            continue
        total[0] += bool(r["costly"])
        total[1] += 1
        for ph in set(r.get("phrases") or []):
            k = per.setdefault(ph, [0, 0])
            k[0] += bool(r["costly"])
            k[1] += 1
    best = None
    for ph, (k, n) in per.items():
        f = _split("phrase", (k, n), (total[0] - k, total[1] - n), f"“{ph}” tends to come before a costly move", "",
                   lambda a, b, ph=ph: (f"On moves where you said “{ph}”, {_pc(*a)} were costly; on the other moves you "
                                        f"talked through, {_pc(*b)}."),
                   f"moves where you said “{ph}”",
                   detail="When you hear yourself say it, that's the moment to look once more.", bar=bayes.VERY)
        if f and (best is None or f["p"] > best["p"]):
            best = f
    return best


def _sum(pairs) -> tuple[int, int]:
    pairs = list(pairs)
    return sum(k for k, _ in pairs), sum(n for _, n in pairs)


PLAIN = (said_drawn, quiet_phase, quiet_cost, long_think, first_idea, blind_spot, their_idea, their_reply, after_slip,
         low_clock, time_in_hand)
FROM_SPEECH = (outlook, phrase)


LAST = {"quiet_phase"}  # about what was recorded, not about a decision: shown after every observation about your play


def findings(games: list[dict], speech: bool | None = None) -> list[dict]:
    """Every finding your games support right now, the surest first; those about the recording itself (LAST) after
    the ones about your play, however sure."""
    use = PLAIN + (FROM_SPEECH if (SPEECH if speech is None else speech) else ())
    out = []
    for fn in use:
        try:
            f = fn(games)
        except (KeyError, TypeError, ValueError, ZeroDivisionError):  # an old or odd report must not take the page down
            f = None
        if f:
            out.append(f)
    return sorted(out, key=lambda f: (f["key"] in LAST, -f["p"]))


# ---------------------------------------------------------------- your best game as a template


def best_game(games: list[dict], rows: list[dict]) -> str:
    """What your recorded thinking looked like in your most accurate game, next to your usual. Descriptive only: one
    game can't show what caused what."""
    by_id = {g["id"]: g for g in games}
    scored = [r for r in rows if r.get("acc") is not None and r.get("moves", 0) >= 10 and r["id"] in by_id]
    if len(scored) < 5:
        return ""
    top = max(scored, key=lambda r: r["acc"])

    def shape(gs):
        ms = [m for _, m, _ in _moves(gs)]
        with_order = [m["order"] for m in ms if m.get("order")]
        n_wide = sum(style.wide(m) for m in ms if m.get("order"))
        tf = [s for s in (gaps.starts(o) for o in with_order) if s is not None]
        return {"shown": (sum(_recorded(m) for m in ms), len(ms)),
                "wide": (n_wide, len(with_order)),
                "their": (sum(s[0] for s in tf), sum(s[1] for s in tf))}

    one, usual = shape([by_id[top["id"]]]), shape([g for g in games if g["id"] != top["id"]])
    lines = []
    for key, label in (("shown", "Moves with an arrow or words"), ("wide", "Decisions with 4+ arrows drawn"),
                       ("their", "Looks that started with their idea")):
        (k, n), (ku, nu) = one[key], usual[key]
        if n >= 6 and nu >= ui.MIN_LIMITED:
            lines.append(f"<tr><td>{label}</td><td><b>{k / n:.0%}</b> <small>{k} of {n}</small></td>"
                         f"<td>{ku / nu:.0%} <small>{ku} of {nu}</small></td></tr>")
    if not lines:
        return ""
    from .fmt import game_url
    who = f" against {_e(top['opp'])}" if top.get("opp") else ""
    return (f"<p class='cap'>Your most accurate rapid or classical game so far ({top['acc']:.0%}{who}, "
            f"<a href='{_e(game_url(top['id']))}'>open it</a>) next to your other games. One game shows what your thinking "
            f"looked like that day, not what caused the result.</p>"
            f"<table class='ntbest'><tr><th></th><th>That game</th><th>Your other games</th></tr>{''.join(lines)}</table>")


# ---------------------------------------------------------------- the home card and the Training list


def _sig(f: dict) -> str:
    return f"{f['key']}:{f['title']}"  # a finding that flips direction is news again


def card(items: list[dict]) -> str:
    """Home: one finding at a time. All are drawn hidden; the page's script shows the first one this browser hasn't
    seen, and nothing once they've all been seen."""
    if not items:
        return ""
    cards = "".join(
        f"<div class='ntc' data-sig='{_e(_sig(f))}' hidden>{ui.insight('observation', f['title'], f['body'], f['tone'])}"
        f"{ui.evidence(f['n'], f['what'])}</div>" for f in items)
    return (f"<section class='noticed' hidden aria-label='Something we noticed'><p class='peyebrow'>Something we noticed "
            f"<small>from your arrows, your voice and the engine together</small></p>{cards}"
            f"<p class='ntgo'><button type='button' class='u-btn' data-noticed-next>Got it</button>"
            f"<a class='u-btn' href='#training' data-open-tab='training' data-noticed-all>All {len(items)} "
            f"finding{'s' * (len(items) != 1)}</a></p></section>")


def section(items: list[dict]) -> str:
    """Training: every finding, one line each, opening in place."""
    if not items:
        return ""
    rows = ""
    for f in items:
        detail = f"<p>{_e(f['detail'])}</p>" if f["detail"] else ""
        rows += ui.disclose(f["title"], f"<p>{_e(f['body'])}</p>{detail}{ui.evidence(f['n'], f['what'])}")
    return (f"<section class='noticedall' id='noticed'><h2>What we've noticed</h2><p class='cap'>Patterns across your rapid "
            f"and classical games that are likely real. Only what you recorded counts: an idea you had but didn't draw "
            f"or say isn't here.</p>{rows}</section>")


CSS = """
.noticed { margin:0 0 16px; } .noticed .peyebrow { margin:0 0 8px; font-size:12px; text-transform:uppercase; letter-spacing:.08em;
  color:var(--fg2); font-weight:600; } .noticed .peyebrow small { text-transform:none; letter-spacing:0; font-weight:400; color:var(--muted); margin-left:6px; }
.noticed .ntgo { display:flex; flex-wrap:wrap; gap:10px; margin:10px 0 0; }
.noticedall .u-more { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:4px 14px; margin:0 0 8px; }
.noticedall .u-more > summary { color:var(--fg); font-size:15px; padding:10px 0; } .noticedall .u-more p { margin:0 0 6px; }
.ntbest { border-collapse:collapse; width:auto; max-width:640px; } .ntbest td, .ntbest th { padding:8px 14px 8px 0; font-size:14px; }
.ntbest small { color:var(--muted); }
"""

JS = """
(() => {
  // Something we noticed: one finding at a time; this browser remembers which you've seen.
  const box = document.querySelector('.noticed'); if (!box) return;
  const cards = [...box.querySelectorAll('.ntc')];
  const load = () => { try { return JSON.parse(localStorage.getItem('tc-noticed') || '[]'); } catch (e) { return []; } };
  const show = () => {
    const seen = load(), next = cards.find(c => !seen.includes(c.dataset.sig));
    cards.forEach(c => { c.hidden = c !== next; });
    box.hidden = !next;
    return next;
  };
  const mark = () => {
    const cur = cards.find(c => !c.hidden); if (!cur) return;
    try { localStorage.setItem('tc-noticed', JSON.stringify([...new Set([...load(), cur.dataset.sig])].slice(-60))); } catch (e) {}
  };
  box.querySelector('[data-noticed-next]').addEventListener('click', () => { mark(); box.hidden = true; });
  box.querySelector('[data-noticed-all]').addEventListener('click', () => { mark(); box.hidden = true; });
  show();
})();
"""
