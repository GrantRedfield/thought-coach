"""The home page: your latest game up front (its story, the moment that decided it, your focus for
the next game), then your form across games (rating, accuracy, what you see), then every game.

    render(loaded, prof, stories, statuses, owner) -> the page's <main> content

`loaded` is profile.load(...) (oldest first), `prof` profile.compute(loaded), `stories` the saved
<id>.story.json summaries, `statuses` the review queue (game_id -> state) for games not done yet.
"""

from __future__ import annotations

import html
import json
import statistics
import urllib.parse

import chess
import chess.svg

from . import benchmarks, mental, metrics, profile, thinking, styledeep, style, ui
from . import story as story_mod
from .gametype import classify
from . import bayes, donate, habits, noticed, order, practice, progress_tab as progress, splits, timing, ui
from .fmt import ACCURACY_EXPLAIN, acc, accuracy, game_url, home_url, went
from .coach import human_tc

RECENT = 5  # "your form": the last few games against the ones before


def _e(x) -> str:
    return html.escape(str(x), quote=True)



# ---------------------------------------------------------------- per-game facts


def facts(loaded: list[dict], prof: dict) -> list[dict]:
    """One row per game, oldest first: who, result, rating, the win-chance curve, accuracy."""
    per = {g["id"]: g for g in prof["games"]}
    out = []
    for g in loaded:
        r, gid = g["report"]["game"], g["id"]
        mine = r["my_color"] == "white"
        p = per.get(gid, {})
        res = r.get("result", "*")
        won = (res == "1-0") == mine and res in ("1-0", "0-1")
        elo = r.get("white_elo" if mine else "black_elo")
        out.append({
            "id": gid, "date": r.get("date"), "tc": r.get("time_control"), "color": r["my_color"],
            "opp": r["black"] if mine else r["white"], "opp_elo": r.get("black_elo" if mine else "white_elo"),
            "elo": int(elo) if str(elo or "").isdigit() else None, "result": res,
            "outcome": "draw" if res == "1/2-1/2" else "won" if won else "lost", "opening": r.get("opening"),
            "per_move": p.get("per_move", 0.0), "costly": p.get("costly", 0), "moves": p.get("moves", 0),
            "before": p.get("before"), "after": p.get("after"), "acc": p.get("acc"),
            "curve": [(m["ply"], 1.0 if m["move_san"].endswith("#") else m["wp_after"])
                      for m in g["analysis"].get("moves", []) if m.get("wp_after") is not None],
            "strike": (p.get("strike") or {}).get("side"),
            "type": classify(g["analysis"], r),
            "timing": timing.game(g["analysis"], g["report"]),
        })
    return out


# ---------------------------------------------------------------- small charts


def _spark(curve: list[tuple[int, float]], w: int = 220, h: int = 56, cls: str = "spark") -> str:
    """Win chance through one game: a line with the 50% mark, shaded above and below it."""
    if len(curve) < 2:
        return ""
    p0, p1 = curve[0][0], curve[-1][0]
    x = lambda p: 2 + (p - p0) / max(1, p1 - p0) * (w - 4)  # noqa: E731
    y = lambda v: 3 + (1 - v) * (h - 6)  # noqa: E731
    pts = " ".join(f"{x(p):.1f},{y(v):.1f}" for p, v in curve)
    area = f"{x(p0):.1f},{y(0.5):.1f} {pts} {x(p1):.1f},{y(0.5):.1f}"
    return (f"<svg class='{cls}' viewBox='0 0 {w} {h}' preserveAspectRatio='none' aria-hidden='true'>"
            f"<polygon class='area' points='{area}'/><line class='mid' x1='0' x2='{w}' y1='{y(0.5):.1f}' y2='{y(0.5):.1f}'/>"
            f"<polyline class='ln' points='{pts}' pathLength='1'/></svg>")


def _trend(values: list[float | None], w: int = 120, h: int = 30) -> str:
    """A tiny line of one number across games (oldest to newest), last point marked."""
    pts = [(i, v) for i, v in enumerate(values) if v is not None]
    if len(pts) < 2:
        return ""
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    span = (hi - lo) or 1
    x = lambda i: 3 + i / max(1, len(values) - 1) * (w - 6)  # noqa: E731
    y = lambda v: 4 + (1 - (v - lo) / span) * (h - 8)  # noqa: E731
    line = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in pts)
    li, lv = pts[-1]
    return (f"<svg class='trend' viewBox='0 0 {w} {h}' aria-hidden='true'><polyline points='{line}'/>"
            f"<circle cx='{x(li):.1f}' cy='{y(lv):.1f}' r='3'/></svg>")


def _games_chart(rows: list[dict]) -> str:
    """Accuracy in every game (columns, coloured by result), with the 5-game average. Taller is better; the axis runs
    from 0 to 100% so the bars' heights compare honestly."""
    if len(rows) < 2:
        return "<p class='cap'>Your games show up here from the second one on.</p>"
    W, H, L, R, T, B = 1000, 240, 4, 4, 10, 4
    n = len(rows)
    slot = (W - L - R) / n
    bw = max(4, min(30, slot - 6))
    y = lambda v: T + (1 - v) * (H - T - B)  # noqa: E731
    parts, ylab = [], ""
    for v in (0.5, 0.75, 1.0):
        parts.append(f"<line class='grid' x1='{L}' x2='{W - R}' y1='{y(v):.1f}' y2='{y(v):.1f}'/>")
        ylab += f"<span class='yl' style='top:{y(v) / H:.2%}'>{v:.0%}</span>"
    parts.append(f"<line class='base' x1='{L}' x2='{W - R}' y1='{y(0):.1f}' y2='{y(0):.1f}'/>")
    ylab += f"<span class='yl' style='top:{y(0) / H:.2%}'>0%</span>"
    avg, seen = [], []
    for i, r in enumerate(rows):
        cx = L + slot * (i + 0.5)
        a = r.get("acc")
        h = max(2.0, y(0) - y(a)) if a is not None else 2.0
        tip = (f"{r['date'] or ''} vs {r['opp']} ({r['outcome']}): accuracy {acc(a)}, "
               f"{r['costly']} costly move{'s' * (r['costly'] != 1)}")
        parts.append(f"<a href='{_e(game_url(r['id']))}' class='col {r['outcome']}' data-tip='{_e(tip)}' aria-label='{_e(tip)}'>"
                     f"<rect class='hit' x='{cx - slot / 2:.1f}' y='{T}' width='{slot:.1f}' height='{H - T - B}'/>"
                     f"<rect class='bar' x='{cx - bw / 2:.1f}' y='{y(0) - h:.1f}' width='{bw:.1f}' height='{h:.1f}' rx='3'/></a>")
        if a is not None:
            seen.append(a)
            avg.append((cx, statistics.mean(seen[-5:])))
    if len(avg) >= 3:
        parts.append("<polyline class='avg' points='" + " ".join(f"{cx:.1f},{y(v):.1f}" for cx, v in avg) + "'/>")
    return (f"<div class='chartwrap'><div class='plot'><svg class='games' viewBox='0 0 {W} {H}' preserveAspectRatio='none' role='img' "
            f"aria-label='Your accuracy in each game, oldest to newest'>{''.join(parts)}</svg>{ylab}</div><div class='tip' hidden></div>"
            "<p class='xl'><span>oldest</span><span>newest</span></p></div>"
            "<p class='legend'><span><i class='sw won'></i>won</span><span><i class='sw lost'></i>lost</span>"
            "<span><i class='sw draw'></i>draw</span><span><i class='sw avg'></i>average of the last 5</span>"
            "<span class='muted'>taller bars are better · click a bar to open that game</span></p>")


def recent_row(rows: list[dict]) -> str:
    """Home, under the three cards: your last few games, each a tap from its story, beside your accuracy game by game.
    Both are things the other tabs hold in full; here they are a glance, and the way in."""
    if len(rows) < 2:
        return ""
    letter = {"won": "W", "lost": "L", "draw": "D"}
    games = "".join(
        f"<a class='hgm {r['outcome']}' href='{_e(game_url(r['id'], story=True))}'><span class='res'>{letter[r['outcome']]}</span>"
        f"<span class='who'><b>{_e(r['opp'])}</b><small>{_e(r['date'] or '')} · {_e(human_tc(r['tc']))}</small></span>"
        f"<span class='num'>{acc(r['acc']) if r.get('acc') is not None else '–'}</span><span class='go'>&#9654; Story</span></a>"
        for r in reversed(rows[-4:]))
    return ("<div class='hrow'><section class='card hgames'><p class='k'>Recent games</p>"
            f"<div class='rgs'>{games}</div><span class='links'><a href='#games' data-open-tab='games'>{'All ' + str(len(rows)) + ' games' if len(rows) > 1 else 'Your game'}</a></span></section>"
            "<section class='card hchart'><p class='k'>Your accuracy, game by game</p>"
            f"{_games_chart(rows)}<span class='links'><a href='#form' data-open-tab='form'>See your progress</a></span></section></div>")


# ---------------------------------------------------------------- the latest game


VERDICT = {"won": "You beat", "lost": "You lost to", "draw": "You drew with"}


def _short(text: str, n: int = 190) -> str:
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"


def _board(beat: dict | None, orientation: str) -> str:
    if not beat or not beat.get("fen"):
        return ""
    board = chess.Board(beat["fen"])
    arrows = [chess.svg.Arrow(f, t, color=c + "dd") for f, t, c in beat.get("arrows") or []]
    fill = {int(sq): c + "cc" for sq, c in (beat.get("fill") or {}).items()}
    return chess.svg.board(board, orientation=orientation == "white", arrows=arrows, fill=fill, coordinates=False, size=360)


def _type_chip(t: dict | None, big: bool = False) -> str:
    """The kind of game (gametype.py): a swindle, a crazy game, a stomp..."""
    if not t:
        return ""
    why = f"<small>{_e(t['why'])}</small>" if big else ""
    return f"<p class='gtype {t['kind']}{' big' if big else ''}' title='{_e(t['why'])}'>{_e(t['label'])}{why}</p>"


def hero(last: dict, story: dict | None, avg_before: tuple | None, recent: list[dict] | None = None) -> str:
    """The latest game's story, up front: the deciding position (click it to play the story), one headline, one big
    button, a row of short buttons, and the numbers small at the side. avg_before: your earlier games'
    (win chance lost per move, accuracy). recent: the games before it, for a row of their stories."""
    s = story or {}
    beats = s.get("beats") or []
    top = beats[0] if beats else None
    turning = next((b for b in beats if b.get("kind") == "turning"), None)
    # The position shown: the deciding move when one decided it, else the first moment with a board.
    key = (turning if s.get("decided_by") and turning and turning.get("fen")
           else next((b for b in beats if b.get("fen")), None))
    if s.get("decided_by"):
        headline = f"It came down to one move: {s['decided_by']}"
    elif top:
        headline = top["title"]
    else:
        headline = "A quiet game: nothing stood out enough for its own card."
    story_url = game_url(last["id"], story=True)
    elo = f" ({_e(last['opp_elo'])})" if last.get("opp_elo") else ""
    # the numbers: a small strip at the side, not the point of the page
    stats = [(acc(last["acc"]) if last.get("acc") is not None else None, "accuracy"), (last["costly"], "costly move" if last["costly"] == 1 else "costly moves"),
             (s.get("arrows"), "arrows"), (s.get("said"), "speech segments")]
    side = "".join(f"<div class='mini'><b data-count>{_e(v)}</b><span>{_e(t)}</span></div>" for v, t in stats if v is not None)
    if avg_before is not None and last["moves"] and last.get("acc") is not None:
        better = last["per_move"] <= avg_before[0]
        side += (f"<div class='mini {'up' if better else 'down'}'><b>{'Better' if better else 'Worse'}</b>"
                 f"<span>than usual ({acc(avg_before[1])})</span></div>")
    board = _board(key, s.get("orientation") or last["color"])
    figure = (f"<a class='hplay' href='{_e(story_url)}' aria-label='Watch your game story'><span class='brd'>{board}</span>"
              f"<span class='pbtn' aria-hidden='true'>&#9654;</span></a>" if board else "")
    buttons = [f"<a class='btn ghost' href='{_e(game_url(last['id']))}'>Full review</a>"]
    if key and key.get("ply") and key.get("fen"):
        back = urllib.parse.quote(home_url(), safe="/")
        buttons.append(f"<a class='btn ghost' href='/puzzles/#game/{_e(last['id'])}-{key['ply']}?back={back}'>Practice this moment</a>")
    buttons.append("<a class='btn ghost' href='/training/'>Today's training</a>")
    focus = s.get("focus")
    focus_html = (f"<p class='hfocus'><span>Next game</span>{_e(focus['title'])}</p>" if focus else "")
    meta = " · ".join(_e(x) for x in (last["date"], last["tc"], f"you had {last['color']}") if x)
    more = ""
    if recent:
        btns = "".join(f"<a class='sbtn {r['outcome']}' href='{_e(game_url(r['id'], story=True))}'>&#9654; "
                       f"<b>{ {'won': 'W', 'lost': 'L', 'draw': 'D'}[r['outcome']] }</b> vs {_e(r['opp'])}</a>"
                       for r in reversed(recent[-6:]))
        more = f"<div class='stories'><span class='slab'>Earlier stories</span>{btns}</div>"
    return f"""<section class="hero story-first {last['outcome']}">
  <div class="hstage">{figure}</div>
  <div class="htext">
    <p class="eyebrow">Your latest game · {meta}</p>{_type_chip(last.get('type'))}
    <h1><span class="verdict">{VERDICT[last['outcome']]}</span> {_e(last['opp'])}{elo}</h1>
    <p class="headline">{_e(headline)}</p>
    <a class="btn play big" href="{_e(story_url)}">&#9654; Watch your game story</a>
    <div class="cta">{''.join(buttons)}</div>{focus_html}
    <div class="hstats">{side}</div>
  </div>
</section>{more}"""


def train_hero(last: dict, story: dict | None) -> str:
    """Shown instead of the story hero once you've opened your latest story (the browser remembers which you've
    opened): the next training action leads, the latest story stays one tap away."""
    focus = (story or {}).get("focus") or {}
    res = {"won": "You beat", "lost": "You lost to", "draw": "A draw with"}[last["outcome"]]
    title = _e(focus.get("title") or "Your current focus")
    habit = f"<p class='headline'>{_e(focus['habit'])}</p>" if focus.get("habit") else ""
    return f"""<section class="hero train-first {last['outcome']}">
  <div class="htext">
    <p class="eyebrow">Your current focus</p>
    <h1 class="tf">{title}</h1>{habit}
    <div class="tfrow"><a class="btn play big" href="/training/">Continue training</a>
    <p class="tprog" data-train-progress>Today's training: loading…</p></div>
  </div>
  <a class="lateststory" href="{_e(game_url(last['id'], story=True))}"><span class="eyebrow">Latest game</span>
    <b>{res} {_e(last['opp'])}</b><small>{_e(_latest_line(last, story))}</small><span>&#9654; Watch your Game Story again</span></a>
</section>"""


def tiles_row(rows: list[dict], story: dict | None, focus_items: list[dict]) -> str:
    """Supporting tiles: what only Thought Coach knows first (focus, training, a skill trend), results and rating
    last and small (lichess has those already)."""
    focus = (story or {}).get("focus") or {}
    out = []
    if focus.get("title"):
        out.append(f"<div class='ht'><span class='l'>Current focus</span><b>{_e(focus['title'])}</b></div>")
    out.append("<a class='ht' href='/training/'><span class='l'>Today's training</span><b data-train-count>–</b></a>")
    if focus_items:
        e = focus_items[0]
        tone, badge, _ = focus_state(e)
        out.append(f"<div class='ht'><span class='l'>{_e(e['title'])}</span><b class='fs {tone}'>{_e(VERDICT_WORDS.get(badge, badge))}</b>"
                   f"<span class='s'>{e['games']} game{'s' * (e['games'] != 1)} since</span></div>")
    recent = rows[-10:]
    w, d = sum(r["outcome"] == "won" for r in recent), sum(r["outcome"] == "draw" for r in recent)
    lo = len(recent) - w - d
    out.append(f"<div class='ht'><span class='l'>Last {len(recent)} games</span><span class='wld' role='img' "
               f"aria-label='{w} won, {d} drawn, {lo} lost'><i class='w' style='flex:{w}'></i><i class='d' style='flex:{d}'></i>"
               f"<i class='lo' style='flex:{lo}'></i></span><span class='s'>{w} won · {d} drawn · {lo} lost</span></div>")
    return f"<div class='htiles'>{''.join(out)}</div>"


# the focus verdicts, in the brief's words (no "working": a change after a focus doesn't prove the focus caused it)
VERDICT_WORDS = {"working": "Improving", "looks promising": "Promising trend", "no change yet": "No clear change",
                 "too early": "Insufficient evidence", "waiting": "Insufficient evidence", "slipping": "Recent decline",
                 "not yet": "Recent decline"}


# ---------------------------------------------------------------- your form


def form(rows: list[dict], prof: dict) -> str:
    n = len(rows)
    won = sum(r["outcome"] == "won" for r in rows)
    drawn = sum(r["outcome"] == "draw" for r in rows)
    recent, before = rows[-RECENT:], rows[:-RECENT]
    tiles, more = [], []

    def tile(value, label, trend="", delta="", tone="", hint="", extra=False):
        (more if extra else tiles).append(f"<div class='tile {tone}'><span class='lab'>{label}</span><b>{value}</b>"
                     f"{f'<span class=hint>{hint}</span>' if hint else ''}{trend}"
                     f"{f'<span class=delta>{delta}</span>' if delta else ''}</div>")

    elos = [r["elo"] for r in rows]
    if any(elos):
        known = [e for e in elos if e]
        change = known[-1] - known[0] if len(known) > 1 else 0
        tile(known[-1], "Rating (lichess)", _trend(elos),
             f"{'+' if change >= 0 else ''}{change} since your first review" if len(known) > 1 else "",
             "up" if change > 0 else "down" if change < 0 else "")
    tile(n, "Games reviewed", "", f"{won} won · {drawn} drawn · {n - won - drawn} lost", extra=True)
    per = [r["per_move"] for r in rows]
    if before:
        d = statistics.mean(x["per_move"] for x in recent) - statistics.mean(x["per_move"] for x in before)
        mean = lambda rs, k: statistics.mean(x[k] for x in rs if x.get(k) is not None)  # noqa: E731
        delta = f"last {len(recent)} games: {acc(mean(recent, 'acc'))} · before that: {acc(mean(before, 'acc'))}"
        tone = "up" if d <= 0 else "down"
    else:
        delta, tone = "", ""
    known = [r["acc"] for r in rows if r.get("acc") is not None]
    tile(acc(statistics.mean(known)) if known else "?",
         f"<span title='{_e(ACCURACY_EXPLAIN)}'>Accuracy</span>", _trend(known), delta, tone,
         "like lichess's: 100% = no move gave away winning chances")
    tile(f"{statistics.mean(r['costly'] for r in rows):.1f}", "Costly moves per game", _trend([r["costly"] for r in rows]))
    tm = [r["timing"] for r in rows if r.get("timing")]
    if tm:
        crit = statistics.median([x for t in tm for x in t["crit_times"]])
        other = statistics.median([x for t in tm for x in t["other_times"]])
        cc, costly = sum(t["costly_critical"] for t in tm), sum(t["costly"] for t in tm)
        rushed = sum(len(t["rushed"]) for t in tm)
        n_crit, n_all = sum(t["critical"] for t in tm), sum(t["positions"] for t in tm)
        worse = bayes.prob_greater_prior(cc, n_crit, costly - cc, n_all - n_crit, bayes.sceptic(costly / n_all if n_all else 0.25))
        tile(f"{crit:.0f}s<small> vs {other:.0f}s</small>", "Think time, one move holds vs rest",
             "", f"{cc} of {costly} costly moves · {rushed} fast · "
                 f"{bayes.verdict(worse).capitalize()}: costlier",
             "down" if crit <= other else "up", extra=True)
    q = prof["questions"]
    if q["q3"][1]:
        # stopped = named before it could happen, or answered by your move without a word
        s3 = (q["q3"][0] + prof.get("q3_handled", 0), q["q3"][1])
        lo3, hi3 = bayes.interval(*s3)
        tile(f"{s3[0] / s3[1] * 100:.0f}%", "Their threats you stopped", bayes.range_svg(*s3, 200),
             f"{s3[0]} of {s3[1]} · named {q['q3'][0]} · probably {lo3 * 100:.0f}–{hi3 * 100:.0f}%",
             extra=True)
    if q["q4"][1]:
        tile(f"{q['q4'][0] / q['q4'][1] * 100:.0f}%", "Best move among your candidates", bayes.range_svg(*q['q4'], 200),
             f"{q['q4'][0]} of {q['q4'][1]} · probably {bayes.interval(*q['q4'])[0] * 100:.0f}–{bayes.interval(*q['q4'])[1] * 100:.0f}%")
    st = prof["strikes"]
    if st["games"]:
        tile(f"{st['you']['n']}<small>/{st['games']}</small>", "Games where you struck first", "",
             f"won {st['you']['won']} of those" if st["you"]["n"] else "", extra=True)
    fold = (f"<details class='fold more'><summary>More numbers</summary><div class='tiles'>{''.join(more)}</div></details>"
            if more else "")
    return (f"<section class='form'><h2>Your form <small>{n} games · {won} won · {drawn} drawn · {n - won - drawn} lost</small></h2>"
            f"<div class='tiles'>{''.join(tiles)}</div>{fold}</section>")


# ---------------------------------------------------------------- every game


def cards(rows: list[dict], statuses: dict[str, dict]) -> str:
    out = []
    for gid, st in statuses.items():  # still being reviewed, or failed
        if st["state"] == "done":  # reviewed, but its saved review can't be read for the summaries
            out.append(f"<a class='gcard' href='{_e(game_url(gid))}'><p class='gtop'><span class='res'>✓</span>"
                       f"<b>{_e(gid)}</b></p><p class='wait'>Reviewed: open the dashboard</p></a>")
            continue
        label = {"queued": "Waiting to be reviewed…", "running": "Being reviewed right now…"}.get(st["state"], "Not reviewed" if st.get("declined") else "Review failed")
        err = f"<small>{_e(st.get('error') or '')}</small>" if st["state"] == "error" else ""
        out.append(f"<div class='gcard pending {st['state']}'><p class='gtop'><span class='res'>…</span>"
                   f"<a href='https://lichess.org/{_e(gid)}'>{_e(gid)}</a></p><p class='wait'>{label}</p>{err}</div>")
    for r in reversed(rows):
        res = {"won": "W", "lost": "L", "draw": "D"}[r["outcome"]]
        out.append(f"""<a class='gcard {r['outcome']}' href='{_e(game_url(r['id']))}'>
<p class='gtop'><span class='res'>{res}</span><b>vs {_e(r['opp'])}</b><span class='gdate'>{_e(r['date'] or '')}</span></p>{_type_chip(r.get('type'))}
{_spark(r['curve'])}
<p class='gmeta'>{_e(human_tc(r['tc']))} · {_e(r['color'])} · {r['costly']} costly · {acc(r.get('acc'))} accuracy</p>
<span class='gplay' data-href='{_e(game_url(r['id'], story=True))}'>&#9654; story</span></a>""")
    return "".join(out)


# ---------------------------------------------------------------- the page


STYLE_COLOR = {"sv": "#20c997", "cr": "#fd7e14", "gu": "#339af0", "hu": "#e64980"}


def style_print(games: list[dict]) -> str:
    """Your thinking style at a glance (beta): how wide you look, where you start, how you talk, each against the
    masters' average, and which way of thinking has gone best for you. Nothing until a style is settled."""
    from . import style

    prof = style.profile(games) if games else {}
    talk = style.talk_profile(games) if games else None
    works = style.what_works(games) if games else None
    rows = []

    def row(title, lo_name, hi_name, mean, centre, label, n, games_, what, unit="moves"):
        pos = lambda v: f"{min(max(v, 0), 1) * 100:.1f}%"  # noqa: E731
        settled = f"<b>{_e(label)}</b>" if label else "<span class='unset'>not settled yet</span>"
        rows.append(f"<div class='fp'><p class='fpt'>{_e(title)} · {settled}</p>"
                    f"<div class='fpbar' role='img' aria-label='{_e(title)}: you {round(mean * 100)}%, masters {round(centre * 100)}%'>"
                    f"<i class='fpm' style='left:{pos(centre)}' title='masters {round(centre * 100)}%'></i>"
                    f"<i class='fpd{'' if label else ' faint'}' style='left:{pos(mean)}' title='you {round(mean * 100)}%'></i></div>"
                    f"<p class='fpe'><span>{_e(lo_name)}</span><span>{_e(hi_name)}</span></p>"
                    f"<p class='fpn'>You {round(mean * 100)}% · masters {round(centre * 100)}% · {_e(what)}, {n} {unit} over {games_} games</p></div>")

    for ax, (title, hi_name, lo_name, what) in style.AXES.items():
        p = prof.get(ax) or {}
        if p.get("n"):
            # breadth runs 0-80% on the map; here a plain 0-100% line for both
            row(title, lo_name, hi_name, p["mean"], style.CENTRE[ax], p.get("label"), p["n"], p["games"], what)
    if talk and talk["n"] >= style.MIN_SENTENCES:
        row("How you talk", "Judge", "Calculator", talk["mean"], style.TALK_CENTRE, talk.get("label"), talk["n"], talk["games"],
            "lines among the lines and verdicts you said", "sentences")
    if not rows or not any((prof.get(a) or {}).get("label") for a in style.AXES):
        return ""
    corner = ""
    u = [prof[a] for a in ("breadth", "their_first")]
    if all(x.get("label") for x in u):
        name, key = style.corner(u[0]["mean"], u[1]["mean"])[:2]
        corner = f" You're usually a <b style='color:{STYLE_COLOR[key]}'>{name}</b>."
    best = ""
    if works:
        by = {v[1]: v[0] for v in style.STYLES.values()}
        if works["best"]:
            k, n = works["tally"][works["best"]]
            best = (f"<p class='fpbest' style='--qc:{STYLE_COLOR[works['best']]}'><b>What works for you:</b> thinking like a "
                    f"<b class='nm'>{by[works['best']]}</b>. {k} of {n} of those decisions went wrong ({round(k / n * 100)}%), "
                    f"against {round(works['rate'] * 100)}% across all your decisions.</p>")
        else:
            best = (f"<p class='fpbest'><b>What works for you:</b> no clear winner yet across {works['n']} decisions: "
                    f"each way of thinking goes wrong about as often.</p>")
    return f"""<section class="profile stylefp"><h2>Your thinking style <small>beta</small></h2>
<p class="sub">From the order and number of your arrows and what you said, outside time trouble.{corner} The grey line is the masters' average; no end is better.</p>
{''.join(rows)}{best}</section>"""


def focus_lead(items: list[dict], story: dict | None) -> str:
    """The Progress tab's first card: your current focus (the one your latest game gave you) and whether its rate has
    moved since you first got it. A focus you haven't played a rapid game with yet says so."""
    cur = (story or {}).get("focus") or {}
    e = next((x for x in items if x["key"] == cur.get("key")), None)
    if e:
        g = e["games"]
        body = _focus_card(e, f"Your current focus · yours in {g} rapid or classical game{'s' * (g != 1)} so far")
    elif cur.get("title"):
        why = ("Your latest game gave you this one: no rapid or classical game with it yet, so there's nothing to compare."
               if cur.get("key") in habits.MEASURE else
               "This focus is about your voice and mood: it has no simple rate to track yet.")
        body = (f"<div class='fcard'><p class='peyebrow'>Your current focus</p><p class='ftop'><b>{_e(cur['title'])}</b>"
                f"<span class='fbadge'>{VERDICT_WORDS['waiting']}</span></p><p class='ftext'>{why}</p></div>")
    else:
        return ""
    cat = story_mod.PUZZLES_FOR.get(cur.get("key"))
    go = ("<p class='pfgo'><a class='u-btn go' href='/training/'>Practice this focus</a>"
          + (f"<a class='u-btn' href='/puzzles/#{cat[0]}/1'>Master Moments: {cat[1]}</a>" if cat else "") + ""
          "<a class='u-btn' href='#games' data-open-tab='games' data-game-speed='slow'>The games behind it</a></p>")
    return f"<section class='pfocus'><h2>Is your focus working?</h2>{body}{go}</section>"


def focus_state(e: dict) -> tuple[str, str, str]:
    """(css tone, badge, plain sentence) for one focus: how sure we are it changed, in words."""
    (kb, nb), (ka, na) = e["before"], e["since"]
    p = e["p"]
    if not na:
        return "", "waiting", "It hasn't come up yet in the games since."
    if p is None or e["games"] < habits.MIN_GAMES:
        g = e["games"]
        return "", "too early", (f"Only {g} game{'s' * (g != 1)} so far: one game says almost nothing. "
                                 f"Give it {habits.MIN_GAMES - g} more.")
    n = round(p * 10)
    if p >= bayes.LIKELY:
        if p >= 0.95:
            return "up", "working", "Improving, and the evidence for a real change is strong so far."
        return "up", "working", f"Working. The odds this is a real change, not luck: about {n} in 10."
    if p >= 0.6:
        return "lean", "looks promising", (f"Heading the right way, but not sure yet: about {n} in 10 that it's real. "
                                           "A few more games will settle it.")
    if p > 0.4:
        return "", "no change yet", "No real difference yet: it could go either way."
    if p > 1 - bayes.LIKELY:
        return "slip", "slipping", "Slightly the wrong way so far, but that could still be luck."
    return "down", "not yet", ("Going the wrong way: almost certainly a real drop, not luck." if n <= 0 else
                               f"Going the wrong way: about {10 - n} in 10 that it really got worse.")


def _focus_card(e: dict, lead: str = "") -> str:
    """One focus, before against since. lead: an eyebrow line for the Progress tab's current focus, which also says
    how much the comparison rests on."""
    (kb, nb), (ka, na) = e["before"], e["since"]
    tone, badge, words = focus_state(e)
    up = habits.MEASURE[e["key"]][2]
    rb, ra = (kb / nb if nb else None), (ka / na if na else None)
    top = max([x for x in (rb, ra) if x is not None] + [0.05])

    def bar(label, r, k, n, cls):
        if r is None:
            return f"<div class='fbar'><span class='fl'>{label}</span><span class='ftrk'></span><span class='fv'>none yet</span></div>"
        return (f"<div class='fbar'><span class='fl'>{label}</span><span class='ftrk'><i class='{cls}' "
                f"style='width:{max(2, r / top * 100):.0f}%'></i></span><span class='fv'><b>{r:.0%}</b> "
                f"<small>{k} of {n}</small></span></div>")
    better = ra is not None and rb is not None and ((ra > rb) == up) and ra != rb
    if lead:  # on the Progress tab green means a supported improvement, not just a better number
        better = better and tone in ("up", "lean")
    bars = bar("Before", rb, kb, nb, "b0") + bar("Since", ra, ka, na, "b1 good" if better else "b1")
    g = e["games"]
    if lead:
        ev = (ui.evidence(min(na, nb), "chances to use it since you took it on" if na <= nb else
                          "chances to use it in the games before") if na and nb else "")
        return (f"<div class='fcard {tone}'><p class='peyebrow'>{_e(lead)}</p><p class='ftop'><b>{_e(e['title'])}</b>"
                f"<span class='fbadge'>{_e(VERDICT_WORDS.get(badge, badge))}</span></p>"
                f"<p class='fwhat'>{_e(e['label'].capitalize())} ({'higher' if up else 'lower'} is better)</p>{bars}"
                f"<p class='ftext'>{_e(words)}</p>{ev}</div>")
    return (f"<div class='fcard {tone}'><p class='ftop'><b>{_e(e['title'])}</b><span class='fbadge'>{_e(VERDICT_WORDS.get(badge, badge))}</span></p>"
            f"<p class='fwhat'>{_e(e['label'].capitalize())} ({'higher' if up else 'lower'} is better) · "
            f"{g} game{'s' * (g != 1)} since</p>{bars}<p class='ftext'>{_e(words)}</p></div>")


def since_visit(slow: list[dict], srows: list[dict], items: list[dict], story: dict | None) -> str:
    """The summary that greets a returning player: what's new since the last visit (this browser remembers when; a
    first visit gets the last 7 days), the focus and whether it's moving, the one question that clearly moved, a
    streak or milestone if one is true, and one next step. Drawn hidden; the page's script counts the games since the
    visit and shows it, or leaves it hidden when there's nothing new to say."""
    games = progress.visit_games(slow)
    if not games:
        return ""

    def row(label, main, sub="", tone="", extra=True):
        small = f"<span class='s {tone}'>{_e(sub)}</span>" if sub else ""
        return (f"<div class='sr'{' data-since-extra' if extra else ''}><span class='l'>{_e(label)}</span>"
                f"<b>{_e(main)}</b>{small}</div>")

    rows = ["<div class='sr'><span class='l' data-since-label></span><b data-since-games></b>"
            "<span class='s' data-since-moves></span></div>"]
    cur = (story or {}).get("focus") or {}
    e = next((x for x in items if x["key"] == cur.get("key")), None)
    if e:
        _, badge, _ = focus_state(e)
        (kb, nb), (ka, na) = e["before"], e["since"]
        counts = f" · {e['label']}: {kb} of {nb} before, {ka} of {na} since" if na and nb else ""
        rows.append(row("Your focus", e["title"], VERDICT_WORDS.get(badge, badge) + counts, extra=False))
    elif cur.get("title"):
        rows.append(row("Your focus", cur["title"], "No rapid or classical game with it yet", extra=False))
    trends = progress.question_trends(slow) if len(slow) > 1 else []
    m = progress.moved(trends)
    if m:
        (ka, na), (kb, nb) = m["recent"], m["before"]
        tone, _, words = progress.change(m["p"], m["limited"])
        rows.append(row("What's moving", m["title"],
                        f"{ka / na:.0%}, was {kb / nb:.0%}. {m['label'].capitalize()}: {ka} of {na} in your last "
                        f"{m['games']} games, {kb} of {nb} before. {words}", tone))
    elif any(t["p"] is not None for t in trends):
        rows.append(row("What's moving", "Nothing moved clearly", "The four questions are about where they were in the games before."))
    miles = progress.milestones(slow, srows, items)
    if miles:
        rows.append(row("Streak" if miles[0]["kind"] == "streak" else "Milestone", miles[0]["text"], miles[0]["sub"]))
    return (f"<section class='since' hidden data-games='{_e(json.dumps(games, separators=(',', ':')))}' "
            f"data-focus='{_e(cur.get('title') or '')}' aria-label='Since your last visit'>"
            f"<p class='peyebrow' data-since-head>Since your last visit</p>"
            f"<button type='button' class='sx' aria-label='Hide this summary'>&times;</button>"
            f"<div class='srows'>{''.join(rows)}</div>"
            f"<p class='sgo'><a class='u-btn' href='#form' data-open-tab='form'>See your progress</a></p></section>")


def progress_tab(rows: list[dict], srows: list[dict], slow: list[dict], sprof: dict | None, latest_story: dict | None,
                 items: list[dict], note: str, parts: dict | None = None) -> str:
    """Am I getting better at how I think? The current focus, the four questions, the style map over time and what's
    true of streaks and milestones, from rapid and slower games; the plain results and every game folded underneath."""
    fold = lambda title, body: (f"<section class='profile'><details class='fold big'><summary>{title}</summary>"  # noqa: E731
                                f"{body}</details></section>" if body else "")
    chart = ("<section class='chart'><p class='cap'>Your accuracy in each game: how close your moves came to the engine's "
             f"best, where 100% is perfect. Taller is better.</p>{_games_chart(rows)}</section>")
    if not srows:
        lead = ("<div class='pempty'><b>Your progress starts with your first rapid game</b>How your thinking changes is "
                "measured on rapid and classical games (10+0 or slower): at blitz speed there's too little drawing and "
                "talking to measure.</div>")
        return lead + fold("Every game at a glance", chart)
    current = (latest_story or {}).get("focus") or {}
    earlier = [e for e in items if e["key"] != current.get("key")][:4]
    miles = progress.milestones_html(progress.milestones(slow, srows, items))
    head = ("<h1 class='ph'>Progress</h1><p class='ps'>Am I getting better at how I think? Your trends game by game; how "
            "you think is on your <a href='#profile' data-open-tab='profile'>Thinking Profile</a>.</p>")
    # what you see first is the pictures: the four questions' trends, then every game as a column; the focus and the
    # small print about which games count come after them
    glance = chart.replace("<section class='chart'>", "<section class='chart pglance'><h2>Game by game</h2>", 1)
    parts = parts or {}
    # Four views, one question each. Overview: am I becoming a stronger decision-maker? The rest is the evidence, by subject.
    changed = coach_read(slow) or highlight(slow)
    skills = (progress.depth_trend(slow) + benchmarks.section(slow)[0]
              + fold("The four questions: the evidence behind each", parts.get("questions", ""))
              + fold("Candidate moves: the order of your arrows", order.section(slow) if slow else ""))
    clock = clock_use(slow)
    history = (miles + fold("Rating, accuracy and results", form(srows, sprof)).replace("<details class='fold big'>", "<details class='fold big' open>", 1)
               + fold("Your best game as a template", noticed.best_game(slow, srows))
               + fold("Earlier focuses", f"<p class='cap'>Games before each focus against the games since.</p><div class='fgrid'>"
                      f"{''.join(_focus_card(e) for e in earlier)}</div>" if earlier else ""))
    nxt = lambda key, t, b: f"<a href='#form/{key}'><b>{t}</b><span>{b}</span><i>Open &rsaquo;</i></a>"  # noqa: E731
    more = ("<section class='svmore'><h2>Go deeper</h2><div class='sv-next'>"
            + (nxt("skills", "Thinking skills", "How far you take your lines, how you compare at your rating, and the evidence behind the four questions.") if skills else "")
            + (nxt("time", "Time management", "How you spend your clock, and how your accuracy holds as it runs down.") if clock else "")
            + (nxt("history", "History", "Milestones, rating and results, your best game and earlier focuses.") if history else "")
            + "</div></section>")
    views = [("overview", "Overview", progress.questions(slow) + glance + note + focus_lead(items, latest_story)
              + (f"<section class='svchg'><h2>What changed recently</h2><div class='cards'>{changed}</div></section>" if changed else "") + more),
             ("skills", "Thinking skills", skills), ("time", "Time management", clock), ("history", "History", history)]
    views = [v for v in views if v[2]]
    return (head + ui.subnav("form", [(k, t) for k, t, _ in views], "Progress views")
            + "".join(ui.subview(k, body, first=i == 0) for i, (k, _, body) in enumerate(views)))


def _latest_line(last: dict, story: dict | None) -> str:
    """One line about the latest game for its small card: accuracy and the story's headline."""
    s = story or {}
    beats = s.get("beats") or []
    head = f"It came down to {s['decided_by']}" if s.get("decided_by") else (beats[0]["title"] if beats else "")
    bits = [f"{acc(last['acc'])} accuracy" if last.get("acc") is not None else "", head]
    return " · ".join(b for b in bits if b)


def _versus(rows: list[tuple[str, int, int]], good: int | None = None) -> str:
    """Two or three rates as bars: (label, k, n). `good`: the row to colour as the better one, if one is."""
    top = max([k / n for _, k, n in rows if n] + [0.05])
    out = ""
    for i, (label, k, n) in enumerate(rows):
        r = k / n if n else None
        cls = "good" if good == i else "hi" if good is None and r is not None and r == top and len(rows) > 1 else ""
        out += (f"<div class='r'><span class='l'>{_e(label)}</span><span class='v'>{'–' if r is None else f'{r:.0%}'}"
                f"<small>{k} of {n}</small></span><span class='t'><i class='{cls}' style='width:{0 if r is None else max(2, r / top * 100):.0f}%'></i></span></div>")
    return f"<div class='vs'>{out}</div>"


def coach_read(slow: list[dict]) -> str:
    """Home: two related measures read together, when they tell one story. Today there is one such pair: finding
    strong candidates (the engine's best among the moves you recorded) and keeping them (strong candidates you
    recorded and then dropped). If the first clearly rose while the second didn't improve, the opportunity has moved
    from generating candidates to weighing them. Offered as a hypothesis, with both counts shown: the two measures
    count different positions, and neither proves the other. Nothing is returned unless both sides have enough behind them."""
    if len(slow) <= progress.RECENT:
        return ""
    q4 = next((t for t in progress.question_trends(slow) if t["key"] == "q4"), None)
    if not q4 or q4["p"] is None or q4["p"] < bayes.LIKELY:
        return ""
    count = habits.MEASURE["trust"][1]
    per = [count(g) for g in slow]
    sum2 = lambda xs: (sum(k for k, _ in xs), sum(n for _, n in xs))  # noqa: E731
    (ra, rn), (rb, rm) = sum2(per[-progress.RECENT:]), sum2(per[:-progress.RECENT])
    if min(rn, rm) < ui.MIN_LIMITED or ra * rm < rb * rn:  # too few chances, or dropping them less often: no such story
        return ""
    (ka, na), (kb, nb) = q4["recent"], q4["before"]
    n = q4["games"]
    return ("<div class='card'><p class='k'>Your coach's read · a hypothesis to test</p>"
            "<h3>You're finding stronger candidates. Choosing among them hasn't moved.</h3>"
            + _versus([("Best move among your candidates, before", kb, nb), (f"…in your last {n} games", ka, na)], good=1)
            + _versus([("Strong candidates recorded, then dropped, before", rb, rm), (f"…in your last {n} games", ra, rn)])
            + "<p class='b'>Your next step may be weighing the candidates you already find, more than finding new ones.</p>"
            "<p class='b fine'>The two measures count different positions, so this is a lead, not a conclusion: your next games will "
            "show whether it holds.</p>"
            "<span class='links'><a href='/puzzles/#cands/1'>Practice comparing candidates</a>"
            "<a href='#form' data-open-tab='form'>See your progress</a></span></div>")


def clock_use(slow: list[dict]) -> str:
    """Progress: how you use your clock, across rapid and classical games. Plain counts with what they rest on; the
    comparisons that are likely real show up under Discoveries."""
    left, low_games, low, rest, quick, slower, think = [], 0, [0, 0], [0, 0], [0, 0], [0, 0], []
    for g in slow:
        rep = g["report"]
        base = noticed._base(rep)
        ms = [m for m in rep.get("moves", []) if not m.get("skipped") and m.get("clock_before") is not None]
        if len(ms) < 10:
            continue
        left.append(ms[-1]["clock_before"] / base)
        times = [m["own_time_s"] for m in ms if m.get("own_time_s")]
        usual = statistics.median(times) if times else 0
        hit = False
        for m in ms:
            side = low if noticed._low(m, rep) else rest
            side[0] += bool(m.get("mistake")); side[1] += 1
            hit = hit or side is low
            t = m.get("own_time_s")
            if t and usual and m["clock_before"] >= base / 3 and m["move_number"] > noticed.OPENING_BOOK:
                s2 = quick if t < usual / 2 else slower if t > usual else None
                if s2 is not None:
                    s2[0] += bool(m.get("mistake")); s2[1] += 1
            if t and m.get("mistake"):
                think.append(t)
        low_games += hit
    if len(left) < 3:
        return ""
    pc = lambda k, n: "–" if not n else f"{k / n:.0%}"  # noqa: E731
    tile = lambda label, value, sub: (f"<div class='ck'><span class='l'>{label}</span><b>{value}</b><small>{sub}</small></div>")  # noqa: E731
    # next to players at your rating where there's a benchmark; those tiles then replace the plain counts
    bench = benchmarks.section(slow)[1]
    tiles = (("" if bench else
              tile("Clock left at your last move", f"{statistics.median(left):.0%}", f"of your starting time, typical over {len(left)} games")
              + tile("Games that reached a low clock", f"{low_games} of {len(left)}", "under a minute, or under a tenth of your time"))
             + tile("Costly moves with a low clock", pc(*low), f"{low[0]} of {low[1]} · with time in hand {pc(*rest)}" if low[1] else "no moves with a low clock yet")
             + tile("Costly moves with time in hand: quick against slow", f"{pc(*quick)} / {pc(*slower)}",
                    f"{quick[0]} of {quick[1]} played fast · {slower[0]} of {slower[1]} played slowly")
             + (tile("Time spent on your costly moves", f"{statistics.median(think):.0f} s", f"typical, over {len(think)} costly moves") if len(think) >= 5 else ""))
    read = ""
    if low_games >= 2 and low[1] >= 8 and low[0] / low[1] > 1.5 * (rest[0] / rest[1] if rest[1] else 1):
        read = "Your costly moves come more often once the clock is low: banking time earlier is the thing to try."
    elif quick[1] >= 15 and slower[1] >= 15 and quick[0] / quick[1] > 1.5 * (slower[0] / slower[1] or 0.01):
        read = "Your quick moves go wrong more than your slow ones even with time in hand: the time is there and isn't being used."
    elif quick[1] >= 15 and slower[1] >= 15 and slower[0] / slower[1] > 1.5 * (quick[0] / quick[1] or 0.01):
        read = "Your slow moves go wrong more than your quick ones: the time is being spent, often on positions that were hard anyway."
    return ("<section class='pclock'><h2>How you use your clock</h2><p class='cap'>Counts across your rapid and classical games. "
            "Harder positions take longer and go wrong more for everyone, so read these as description.</p>"
            f"{bench}<div class='ckgrid'{' style=margin-top:14px' if bench else ''}>{tiles}</div>"
            f"{f'<p class=ckread>{_e(read)}</p>' if read else ''}</section>")


def highlight(slow: list[dict]) -> str:
    """Home: the one question that clearly moved in your recent games, or a plain "nothing moved" (never a made-up trend)."""
    if len(slow) < 2:
        return ""
    trends = progress.question_trends(slow)
    m = progress.moved(trends)
    link = "<span class='links'><a href='#form' data-open-tab='form'>See your progress</a></span>"
    if not m:
        if not any(t["p"] is not None for t in trends):
            return ""
        return ("<div class='card'><p class='k'>Recent progress</p><h3>No clear change lately</h3><p class='b'>The four questions "
                f"are about where they were in the games before. That is a finding too: nothing is slipping.</p>{link}</div>")
    (ka, na), (kb, nb) = m["recent"], m["before"]
    up = ka * nb > kb * na
    _, _, words = progress.change(m["p"], m["limited"])
    return (f"<div class='card'><p class='k'>Recent progress · {'up' if up else 'down'} in your last {m['games']} games</p><h3>{_e(m['title'])}</h3>"
            + _versus([("The games before", kb, nb), (f"Your last {m['games']} games", ka, na)], good=1 if up else None)
            + f"<p class='b'>{_e(m['label'].capitalize())}. {_e(words)}</p>{link}</div>")


def observation(f: dict | None, more: int = 0, evidence: bool = False) -> str:
    """A discovery as a card: the headline, the comparison as bars when the sentence carries two rates, how much it
    rests on, and what to do about it."""
    if not f:
        return ""
    import re

    body = re.sub(r"\s*(Almost certainly a real difference\.|[A-Z][^.]*that the difference is real\.)\s*$", "", f["body"])
    parts = [x.strip() for x in re.split(r";\s*", body)]
    found = [(x, re.search(r"(\d+) of (\d+) \(\d+%\)", x)) for x in parts]
    bars = ""
    if len(found) == 2 and all(m for _, m in found):
        rows = []
        for text, m in found:
            label = text[: m.start()].strip(" ,:").rstrip(",") or text[m.end():].strip(" ,.")
            rows.append((label[:1].upper() + label[1:], int(m.group(1)), int(m.group(2))))
        bars = _versus(rows)
    text = "" if bars else f"<p class='b'>{_e(body)}</p>"
    sure = "Very likely a real difference in your games so far" if f["p"] >= 0.95 else "Likely a real difference in your games so far"
    act = ""
    if f.get("detail"):
        d = f["detail"]
        tip = d.split("What helps either way:")[-1].strip() if "What helps either way:" in d else ""
        note = d.split("What helps either way:")[0].strip() if tip else d
        act = (f"<p class='act'><b>Try:</b> {_e(tip[:1].upper() + tip[1:])}</p>" if tip else "") + f"<p class='b fine'>{_e(note)}</p>"
    links = (f"<span class='links'><a href='#discoveries' data-open-tab='discoveries'>"
             f"{'All ' + str(more) + ' discoveries' if more > 1 else 'See the evidence'}</a></span>" if more else "")
    if evidence:  # on Discoveries: the full sentence with its counts, and the way to practice it
        links = (ui.disclose("Show the evidence", f"<p>{_e(f['body'])}</p>")
                 + "<span class='links'><a href='/training/'>Practice it</a><a href='#games' data-open-tab='games'>Your games</a></span>")
    return (f"<div class='card disc {f['tone']}'><p class='k'>Coach's observation</p><h3>{_e(f['title'])}</h3>{bars}{text}"
            f"{ui.evidence(f['n'], f['what'])}<p class='b fine'>{sure}, not proof of a cause.</p>{act}{links}</div>")


STYLE_NAME = {v[1]: v[0] for v in style.STYLES.values()}


def library(rows: list[dict], loaded: list[dict], stories: dict[str, dict], statuses: dict[str, dict]) -> str:
    """Games: the latest one up front, then every game as a list you can search, filter and sort."""
    by = {g["id"]: g for g in loaded}
    pending = cards([], statuses)
    head = "<h1 class='ph'>Games</h1><p class='ps'>Every reviewed game: its story, its full review, and the positions to practice.</p>"
    if not rows:
        return head + (f"<div class='grid'>{pending}</div>" if pending else "<div class='pempty'><b>No games yet</b>Play on lichess with the extension on.</div>")
    last = rows[-1]
    s = stories.get(last["id"]) or {}
    res = {"won": "You beat", "lost": "You lost to", "draw": "You drew with"}[last["outcome"]]
    st = styledeep.game_style(by[last["id"]]["report"]) if last["id"] in by else None
    chip = (f"<span class='gst' style='--qc:{STYLE_COLOR[st]}' data-style-tip='{st}' tabindex='0'>{STYLE_NAME[st]}</span>" if st else "")
    bits = " · ".join(x for x in (_e(last["date"] or ""), _e(human_tc(last["tc"])), f"you had {last['color']}",
                                   f"{acc(last['acc'])} accuracy" if last.get("acc") is not None else "",
                                   f"{last['costly']} costly decision{'s' * (last['costly'] != 1)}") if x)
    beats = s.get("beats") or []
    insight = f"It came down to one move: {s['decided_by']}" if s.get("decided_by") else (beats[0]["title"] if beats else "")
    # the shape of your recent games at a glance: one bar a game, as tall as its accuracy, coloured by result
    recent = rows[-24:]
    W_, H_ = 14, 84
    bars = ""
    for i, r in enumerate(recent):
        hgt = max(6, (r.get("acc") or 0.5) * H_)
        tip = f"{r['opp']}: {r['outcome']}" + (f", {acc(r['acc'])} accuracy" if r.get("acc") is not None else "")
        bars += (f"<a href='{_e(game_url(r['id']))}'><rect x='{i * W_ + 2}' y='{H_ - hgt:.0f}' width='{W_ - 4}' height='{hgt:.0f}' rx='3' "
                 f"class='{r['outcome']}'><title>{_e(tip)}</title></rect></a>")
    n_w, n_d, n_l = (sum(r["outcome"] == k for r in rows) for k in ("won", "draw", "lost"))
    accs = [r["acc"] for r in rows if r.get("acc") is not None]
    avg = f"<div><b>{acc(sum(accs) / len(accs))}</b><small>average accuracy</small></div>" if accs else ""
    vis = (f"<div class='lib-vis'><div class='lv-t'><div><b>{n_w}<i>W</i> {n_d}<i>D</i> {n_l}<i>L</i></b><small>{len(rows)} reviewed game{'s' * (len(rows) != 1)}</small></div>"
           f"{avg}</div><svg viewBox='0 0 {len(recent) * W_} {H_}' preserveAspectRatio='none' role='img' "
           f"aria-label='Accuracy of your last {len(recent)} games, coloured by result'>{bars}</svg>"
           f"<p class='lv-c'>{'Your last ' + str(len(recent)) + ' games, oldest to newest: taller is more accurate.' if len(recent) > 1 else 'Your first game. Each new one adds a bar: taller is more accurate.'}</p></div>")
    feature = (f"<section class='card lib-top'><div class='lib-main'><p class='k'>Your latest game</p><h3>{res} {_e(last['opp'])}"
               f"{' (' + _e(last['opp_elo']) + ')' if last.get('opp_elo') else ''} {chip}</h3><p class='b'>{bits}</p>"
               + (f"<p class='act'>{_e(insight)}</p>" if insight else "")
               + f"<p class='lib-go'><a class='u-btn go' href='{_e(game_url(last['id'], story=True))}'>&#9654; Game Story</a>"
               f"<a class='u-btn' href='{_e(game_url(last['id']))}'>Full review</a>"
               f"<a class='u-btn' href='/puzzles/#mine/1'>Practice positions</a></p></div>{vis}</section>")
    out = []
    for r in reversed(rows):
        g = by.get(r["id"])
        st = styledeep.game_style(g["report"]) if g else None
        speed = "slow" if g and profile.serious(g) else "fast"
        letter = {"won": "W", "lost": "L", "draw": "D"}[r["outcome"]]
        stc = f"<span class='gst' style='--qc:{STYLE_COLOR[st]}' data-style-tip='{st}'>{STYLE_NAME[st]}</span>" if st else "<span class='gst none'>–</span>"
        a = r.get("acc")
        out.append(
            f"<div class='grow {r['outcome']}' data-res='{r['outcome']}' data-color='{r['color']}' data-speed='{speed}' data-style='{st or ''}' "
            f"data-acc='{'' if a is None else round(a * 100, 1)}' data-costly='{r['costly']}' data-date='{_e(r['date'] or '')}' data-opp='{_e((r['opp'] or '').lower())}'>"
            f"<a class='gmain' href='{_e(game_url(r['id']))}'><span class='res'>{letter}</span>"
            f"<span class='who'><b>{_e(r['opp'])}</b><small>{_e(r['date'] or '')} · {_e(human_tc(r['tc']))} · {r['color']}</small></span>"
            f"{stc}<span class='num'><b>{acc(a) if a is not None else '–'}</b><small>accuracy</small></span>"
            f"<span class='num'><b>{r['costly']}</b><small>costly</small></span></a>"
            f"<a class='gstory' href='{_e(game_url(r['id'], story=True))}' aria-label='Game Story vs {_e(r['opp'])}'>&#9654;<span> Story</span></a></div>")
    sel = lambda key, label, opts: (f"<label>{label}<select data-lib='{key}'>"  # noqa: E731
                                    + "".join(f"<option value='{v}'>{t}</option>" for v, t in opts) + "</select></label>")
    filters = (sel("res", "Result", [("", "All"), ("won", "Won"), ("draw", "Drawn"), ("lost", "Lost")])
               + sel("color", "Colour", [("", "Both"), ("white", "White"), ("black", "Black")])
               + sel("speed", "Speed", [("", "All"), ("slow", "Rapid and classical"), ("fast", "Blitz")])
               + sel("style", "Thinking style", [("", "Any")] + [(k, STYLE_NAME[k]) for k in ("gu", "sv", "hu", "cr")])
               + sel("sort", "Sort by", [("date", "Most recent"), ("acc", "Highest accuracy"), ("costly", "Most costly decisions")]))
    return (head + feature + (f"<div class='grid'>{pending}</div>" if pending else "")
            + f"<section class='lib' aria-label='Game history'><div class='lib-bar'><input type='search' data-lib='q' placeholder='Search by opponent' "
            f"aria-label='Search by opponent'><details class='lib-f'><summary>Filter and sort</summary><div class='lib-fs'>{filters}"
            f"<button type='button' class='u-btn' data-lib-reset>Clear</button></div></details><span class='lib-n' data-lib-count>{len(rows)} game{'s' * (len(rows) != 1)}</span></div>"
            f"<div class='lib-list'>{''.join(out)}</div><p class='pempty' data-lib-none hidden><b>No games match</b>Clear the filters to see them all.</p></section>")


def training_panel(slow: list[dict], latest_story: dict | None, syn: dict | None) -> str:
    """Training: today's session first; the library one tap away; your own positions folded underneath."""
    focus = (latest_story or {}).get("focus") or {}
    title = _e(focus.get("title") or "Positions from your games")
    habit = f"<p class='b'>{_e(focus['habit'])}</p>" if focus.get("habit") else ""
    lead = (f"<section class='card tr-lead'><div class='u-ring action' data-train-ring style='--p:0; --s:132px' role='img' aria-label='Today&#39;s session'>"
            f"<span><b>0<small>/5</small></b><i>today</i></span></div><div><p class='k'>Your current focus</p><h3>{title}</h3>{habit}"
            f"<p class='b' data-train-progress>Today's personalized session: 5 positions, about 10 minutes.</p>"
            f"<p><a class='u-btn go' href='/training/' data-train-go>Start session</a></p>"
            f"<p class='b fine'>The session is as long as you make it: stop after one position or keep going.</p></div></section>")
    fcat = story_mod.PUZZLES_FOR.get(focus.get("key"))
    tile = lambda href, k, h, b: (f"<a class='card' href='{href}'><p class='k'>{k}</p><h3>{h}</h3><p class='b'>{b}</p><span class='go'>Open</span></a>")  # noqa: E731
    lib = ("<div class='cards'>"
           + tile("/training/", "Due for review", "<span data-train-due>Your review queue</span>", "Positions you have tried before, back when they are due.")
           + tile("/puzzles/#mine/1", "My Mistakes", "Positions from your own games", "Where your thinking slipped, on the board again.")
           + (tile(f"/puzzles/#{fcat[0]}/1", "Master Moments for your focus", fcat[1], "Positions from master games that train this one habit.") if fcat else
              tile("/puzzles/", "Master Moments", "Think first, then compare", "Draw their idea and your candidates, then see what a master considered."))
           + "</div>")
    flex = ""
    if syn and syn.get("best"):
        flex = (f"<section class='card tr-flex' style='border-left:5px solid {STYLE_COLOR[syn['best']]}'><p class='k'>A different approach to practice</p>"
                f"<h3>{_e(syn['try'])}</h3><p class='b'>{_e(syn['text'])} An early pattern, worth trying on a few positions.</p>"
                "<span class='links'><a href='/puzzles/'>Try it on a master moment</a><a href='#profile' data-open-tab='profile'>Why this?</a></span></section>")
    own = practice.section(slow, focus.get("key")) if slow else ""
    own = (f"<section class='profile'><details class='fold big'><summary>Positions from your own games, as questions</summary>{own}</details></section>" if own else "")
    return ("<h1 class='ph'>Training</h1><p class='ps'>Practice what your own games say you need. Finishing exercises is not the "
            "proof: whether it helps shows in your next games, under Progress.</p>" + lead + flex + lib + own)


def discoveries_panel(found: list[dict], slow: list[dict], parts: dict, note: str, latest_story: dict | None = None) -> str:
    """Discoveries: what the analysis turned up, strongest first, each with its evidence; the detail folded below."""
    head = ("<h1 class='ph'>Discoveries</h1><p class='ps'>Patterns across your rapid and classical games. Each one is an "
            "association in what you recorded, with how much it rests on: a thing to look into, not a verdict.</p>")
    cost = [f for f in found if f["tone"] == "caution"]
    how = [f for f in found if f["tone"] != "caution"]
    sec = lambda title, sub, body: (f"<section class='dmod'><h2 class='dq'>{title}<small>{sub}</small></h2><div class='cards'>{body}</div></section>" if body else "")  # noqa: E731
    focus = (latest_story or {}).get("focus") or {}
    cat = story_mod.PUZZLES_FOR.get(focus.get("key"))
    practice = ""
    if focus.get("title"):
        practice = (f"<div class='card'><p class='k'>Your current focus</p><h3>{_e(focus['title'])}</h3><p class='b'>{_e(focus.get('habit') or '')}</p>"
                    "<span class='links'><a href='/training/'>Today's session</a>"
                    + (f"<a href='/puzzles/#{cat[0]}/1'>Master Moments: {cat[1]}</a>" if cat else "")
                    + "<a href='#form' data-open-tab='form'>Is it changing?</a></span></div>")
    # one set, what may be costing you first and the surest first within that; each card says what it is about, so the
    # filter above can show one subject at a time. A discovery sits in exactly one subject.
    mark = lambda f: observation(f, evidence=True).replace("<div class='card disc", f"<div data-sv='{DISC_CAT.get(f['key'], 'decision')}' class='card disc", 1)  # noqa: E731
    grow = lambda body: body.replace("<section class='dmod'>", "<section class='dmod' data-sv='growth'>", 1)  # noqa: E731
    top = (sec("What your games show", "what may be costing you first, then how you work: each one a thing to look into, not a verdict",
               "".join(mark(f) for f in cost + how)).replace("<section class='dmod'>", "<section class='dmod' data-sv-group>", 1)
           + grow(sec("What has changed recently?", "your last few games against the ones before", coach_read(slow) or highlight(slow)))
           + grow(sec("What should you practice?", "the one thing your latest game pointed at", practice)))
    # the count of what was found, in colour, before the cards themselves
    tile = lambda n, label, tone: f"<div class='dsum-t' style='--tc:{tone}'><b>{n}</b><span>{label}</span></div>"  # noqa: E731
    moves = sum(1 for g in slow for m in g["report"].get("moves", []) if not m.get("skipped"))
    if found:
        head += ("<div class='dsum'>" + tile(len(cost), "pattern" + "s" * (len(cost) != 1) + " that may be costing you", "var(--c-caution)")
                 + tile(len(how), "habit" + "s" * (len(how) != 1) + " in how you work", "#4dabf7")
                 + tile(len(slow), "rapid and classical games behind them", "var(--c-good)")
                 + tile(moves, "of your moves looked at", "var(--c-action)") + "</div>")
    if not found:
        top = ("<div class='pempty'><b>Nothing has stood out yet</b>Discoveries appear once a pattern is likely real, which takes a "
               "handful of recorded rapid games.</div>") + top
    fold = lambda t, b, cat: (f"<section class='profile' data-sv='{cat}'><details class='fold big'><summary>{t}</summary>{b}</details></section>" if b else "")  # noqa: E731
    # the order of your arrows and the four questions' evidence live on Progress > Thinking skills: said once, linked from here
    more = (fold("Situations: when your play changes", splits.section(slow) if slow else "", "decision")
            + fold("Your numbers across games", parts.get("summary", "") + parts.get("charts", ""), "growth")
            + fold("Your voice and your play", parts.get("voice", ""), "mental")
            + fold("How things are measured", metrics.glossary(), "all"))
    have = {DISC_CAT.get(f["key"], "decision") for f in found} | ({"growth"} if "data-sv='growth'" in top + more else set()) | ({"mental"} if parts.get("voice") else set())
    count = lambda k: sum(1 for f in found if DISC_CAT.get(f["key"], "decision") == k)  # noqa: E731
    nav = ui.subnav("discoveries", [("all", "All discoveries")] + [(k, t) for k, t in DISC_CATS if k in have], "Filter discoveries")
    for k, _ in DISC_CATS:  # how many discoveries sit under each subject, beside its name
        if count(k):
            nav = nav.replace(
                f"#discoveries/{k}' data-sub='{k}' aria-selected='false'>{dict(DISC_CATS)[k]}", f"#discoveries/{k}' data-sub='{k}' aria-selected='false'>{dict(DISC_CATS)[k]}<small>{count(k)}</small>", 1)
    none = "<p class='pempty' data-sv-none hidden><b>Nothing under this subject yet</b>Discoveries appear once a pattern is likely real.</p>"
    link = ("<p class='cap' data-sv='decision'>The evidence behind the four questions and the order of your arrows is on "
            "<a href='#form/skills'>Progress &rsaquo; Thinking skills</a>.</p>")
    return (head + nav + (note if parts else "") + top + none
            + ("<h2 class='tp-h' data-sv='all'>Explore further<small>the detail behind the discoveries</small></h2>" + more + link if more else ""))


# What a discovery is about. One subject each, so the same card never shows under two filters.
DISC_CATS = (("decision", "Decision-making"), ("opponent", "Opponent awareness"), ("time", "Time management"),
             ("mental", "Mental game"), ("growth", "Strengths and improvement"))
DISC_CAT = {"said_drawn": "decision", "quiet_phase": "decision", "quiet_cost": "decision", "first_idea": "decision",
            "blind_spot": "opponent", "their_idea": "opponent", "their_reply": "opponent",
            "long_think": "time", "low_clock": "time", "time_in_hand": "time",
            "after_slip": "mental", "outlook": "mental", "phrase": "mental"}


EMPTY = {"form": ("Your progress starts with your first rapid game", "It is measured on rapid and classical games (10+0 or slower)."),
         "profile": ("Your Thinking Profile starts with your first rapid game", "It is built from the arrows you draw and the order you draw them in."),
         "games": ("No games yet", "Play on lichess with the extension on: the review arrives about five minutes after the game."),
         "training": ("Training starts with your first review", "Until then, Master Moments are ready."),
         "discoveries": ("Nothing to discover yet", "Patterns appear after a handful of recorded rapid games.")}


def _panels(tabs: list[tuple[str, str]]) -> str:
    return "".join(f"<div class='panel' role='tabpanel' data-panel='{k}'{'' if k == 'home' else ' hidden'}>{body}</div>" for k, body in tabs)


def render(loaded: list[dict], prof: dict | None, stories: dict[str, dict], statuses: dict[str, dict]) -> str:
    rows = facts(loaded, prof) if prof else []
    if not rows:
        waiting = cards([], statuses)
        first = f"""<section class="hero empty"><div class="htext"><p class="eyebrow">Welcome to Thought Coach</p>
<h1>Discover how you think</h1><p class="headline">Play a game on lichess with the extension on: about five
minutes after it ends, its story shows up here. Draw an arrow for each move you consider and think out
loud: the more the review sees, the more it can tell you.</p><div class="cta"><a class="btn play" href="https://lichess.org/">Record your first game</a>
<a class="btn ghost" href="/puzzles/">Try a Master Moment</a>
<a class="btn ghost" href="/sample/">Explore a sample review</a></div></div></section>{f"<div class='grid'>{waiting}</div>" if waiting else ''}"""
        return _panels([("home", first)] + [(k, f"<div class='pempty'><b>{t}</b>{b}</div>") for k, (t, b) in EMPTY.items()])
    last = rows[-1]
    before = [r for r in rows[:-1] if r["moves"] and r.get("acc") is not None]
    # Progress and patterns count rapid and slower games only: in blitz the arrows and words mostly stop.
    slow = [g for g in loaded if profile.serious(g)]
    ids = {g["id"] for g in slow}
    srows = [r for r in rows if r["id"] in ids]
    sprof = profile.compute(slow) if len(slow) != len(loaded) and slow else (prof if slow else None)
    parts = profile.sections(sprof, kpis_shown=False) if len(srows) >= 2 else {}
    fast = len(rows) - len(srows)
    note = (f"<p class='cap slownote'>Counting your {len(srows)} rapid and classical game{'s' * (len(srows) != 1)}. "
            f"{fast} blitz game{'s' * (fast != 1)} {'aren' if fast != 1 else 'isn'}'t counted: at that speed there's "
            f"too little drawing and talking to measure your thinking. Play 10+0 or slower for the full coaching.</p>"
            if fast else "")
    latest_story = stories.get(last["id"])
    avg = ((statistics.mean(r["per_move"] for r in before), statistics.mean(r["acc"] for r in before)) if before else None)
    items = habits.compute(slow, stories) if slow else []
    found = noticed.findings(slow) if len(slow) >= 2 else []
    sty = style.profile(slow) if slow else {}
    syn = None
    if slow and all(sty.get(ax, {}).get("n") for ax in style.AXES):
        syn = styledeep.synthesis(sty, styledeep.by_decision(styledeep.decisions(slow)))
    # Home: what to do next, then three things worth knowing, then the week (never the other way round)
    trio = thinking.preview(sty) + (coach_read(slow) or highlight(slow)) + observation(found[0] if found else None, more=len(found))
    home_panel = (f"<div class='adapt' data-latest='{_e(last['id'])}'>"
                  f"<div data-state='unread'>{hero(last, latest_story, avg, rows[:-1])}</div>"
                  f"<div data-state='reviewed' hidden>{train_hero(last, latest_story)}</div></div>"
                  + (f"<div class='cards lead3'>{trio}</div>" if trio else "") + recent_row(rows)
                  + (since_visit(slow, srows, items, latest_story) if slow else "") + donate.card(len(rows)))
    tabs = [("home", home_panel),
            ("form", progress_tab(rows, srows, slow, sprof, latest_story, items, note, parts)),
            ("profile", "<h1 class='ph sr'>Thinking Profile</h1>" + thinking.panel(slow, srows)),
            ("games", library(rows, loaded, stories, statuses)),
            ("training", training_panel(slow, latest_story, syn)),
            ("discoveries", discoveries_panel(found, slow, parts, note, latest_story))]
    return _panels([(k, body) for k, body in tabs if body])


CSS = """/* Home's second row: recent games beside the accuracy chart. */
.hrow { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1.5fr); gap:16px; margin-top:16px; align-items:stretch; }
.hrow .card { display:flex; flex-direction:column; gap:8px; margin:0 !important; } .hrow .links { margin-top:auto; }
.rgs { display:grid; gap:2px; } .hgm { display:grid; grid-template-columns:30px minmax(0, 1fr) auto auto; gap:12px; align-items:center; padding:3px 10px; border-radius:10px;
  border:1px solid transparent; color:var(--fg); text-decoration:none; min-height:40px; }
.hgm:hover, .hgm:focus-visible { border-color:var(--line2, #505050); background:color-mix(in srgb, var(--fg) 4%, transparent); outline:none; }
.hgm .res { width:28px; height:28px; border-radius:8px; display:grid; place-items:center; font-weight:800; font-size:13.5px; background:color-mix(in srgb, var(--c-neutral) 26%, transparent); }
.hgm.won .res { background:color-mix(in srgb, #2f9e44 34%, transparent); color:#8ce99a; } .hgm.lost .res { background:color-mix(in srgb, #e5534b 30%, transparent); color:#ffa8a8; }
.hgm .who b { display:block; font-size:15px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; } .hgm .who small { color:var(--muted); font-size:12.5px; }
.hgm .num { font-weight:700; font-variant-numeric:tabular-nums; font-size:15px; } .hgm .go { color:var(--c-action); font-weight:700; font-size:13.5px; white-space:nowrap; }
.hchart .chartwrap { border:0; padding:6px 0 0 46px; background:none; } .hchart svg.games { height:clamp(120px, 16vh, 150px); } .hchart .legend, .hchart .xl { display:none; }
.hgm .who small { display:inline; margin-left:8px; } .hgm .who b { display:inline; }
@media (max-width:900px) { .hrow { grid-template-columns:1fr; } .hgm .go { display:none; } }
/* A module: one analytical section on a slightly raised surface, its cards one step above that. */
.panel[data-panel='form'] > .subv > section:not(.profile), .panel[data-panel='discoveries'] > .dmod {
  background:var(--sec, #191918); border:1px solid var(--line); border-radius:16px; padding:16px 20px 18px; margin:0 0 16px; }
.panel[data-panel='form'] > .subv > section:not(.profile) > h2, .dmod > h2 { margin:0 0 4px !important; font-size:22px; line-height:1.2; letter-spacing:-.01em; }
.panel[data-panel='form'] > .subv > section:not(.profile) > .cap { margin:0 0 12px; font-size:14px; color:var(--fg2); max-width:none; }
.panel[data-panel='form'] > .ps, .panel[data-panel='form'] > .subv > .pquestions, .panel[data-panel='form'] > .subv > .pglance { grid-column:1 / -1; }
.panel[data-panel='form'] > .subv > section.profile { margin:0 0 12px; }
@media (max-width:640px) { .panel[data-panel='form'] > .subv > section:not(.profile), .panel[data-panel='discoveries'] > .dmod { padding:16px 14px 18px; border-radius:16px; margin-bottom:14px; } }
a.card { transition:border-color .15s, transform .15s; } a.card:hover { border-color:var(--line2, #505050); }
.dsum { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 200px), 1fr)); gap:12px; margin:6px 0 4px; }
.dsum-t { padding:11px 16px; border-radius:14px; border:1px solid var(--line); border-top:4px solid var(--tc);
  background:linear-gradient(180deg, color-mix(in srgb, var(--tc) 16%, transparent), transparent 70%), var(--card); display:grid; gap:2px; }
.dsum-t b { font-size:30px; line-height:1; color:var(--tc); font-variant-numeric:tabular-nums; } .dsum-t span { font-size:14px; color:var(--fg2); }
@media (max-width:640px) { .dsum { grid-template-columns:1fr 1fr; } }
[data-panel='discoveries'] .cards > :only-child { grid-column:1 / -1; max-width:none; }
section.card.lib-top { display:grid !important; grid-template-columns:minmax(0, 1fr) minmax(280px, 520px); gap:28px; align-items:center;
  background:radial-gradient(100% 160% at 0% 0%, color-mix(in srgb, var(--c-action) 22%, transparent), transparent 60%), var(--card) !important; }
.lib-vis svg { display:block; width:100%; height:84px; } .lib-vis rect.won { fill:#2f9e44; } .lib-vis rect.lost { fill:#e5534b; } .lib-vis rect.draw { fill:#868e96; }
.lib-vis a:hover rect { filter:brightness(1.3); } .lv-t { display:flex; gap:24px; margin:0 0 8px; } .lv-t b { display:block; font-size:24px; line-height:1.1; font-variant-numeric:tabular-nums; }
.lv-t b i { font-style:normal; font-size:14px; color:var(--muted); margin:0 6px 0 2px; } .lv-t small, .lv-c { font-size:13px; color:var(--muted); } .lv-c { margin:8px 0 0; }
@media (max-width:900px) { section.card.lib-top { grid-template-columns:1fr; } }
""" + ".pglance { margin-bottom:14px; } .pglance h2 { margin:0 0 4px; } " + bayes.RANGE_CSS + metrics.CSS + benchmarks.CSS + mental.CSS + practice.CSS + splits.CSS + donate.CSS + order.CSS + progress.CSS + noticed.CSS + thinking.CSS + """
[hidden] { display:none !important; }
.stylefp h2 small { font-size:12px; font-weight:600; color:var(--muted); letter-spacing:.04em; text-transform:uppercase; }
.stylefp .fp { margin:14px 0 0; max-width:560px; }
.stylefp .fpt { margin:0 0 8px; font-size:14px; color:var(--fg2); } .stylefp .fpt b { color:var(--fg); }
.stylefp .unset { color:var(--muted); }
.stylefp .fpbar { position:relative; height:8px; border-radius:4px; background:var(--line); }
.stylefp .fpbar i { position:absolute; top:50%; transform:translate(-50%, -50%); }
.stylefp .fpm { width:2px; height:18px; background:var(--muted); border-radius:1px; }
.stylefp .fpd { width:14px; height:14px; border-radius:50%; background:var(--fg); box-shadow:0 0 0 3px var(--bg, #111); }
.stylefp .fpd.faint { opacity:.45; }
.stylefp .fpe { display:flex; justify-content:space-between; margin:6px 0 0; font-size:12px; color:var(--muted); }
.stylefp .fpn { margin:2px 0 0; font-size:12px; color:var(--muted); }
.stylefp .fpbest { margin:16px 0 0; max-width:560px; padding:10px 12px; border-radius:10px; background:var(--card);
  border-left:4px solid var(--qc, var(--line)); font-size:14px; color:var(--fg2); }
.stylefp .fpbest .nm { color:var(--qc); }  /* hidden wins over display:grid/flex (the donation card's Not now) */
.htiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 190px), 1fr)); gap:10px; margin:14px 0 18px; }
.ht { display:grid; gap:4px; align-content:start; padding:12px 14px; border-radius:14px; background:var(--card); border:1px solid var(--line);
  color:var(--fg); text-decoration:none; min-width:0; }
a.ht:hover { border-color:var(--fg2); } .ht .l { font-size:12.5px; color:var(--fg2); } .ht b { font-size:17px; line-height:1.25; }
.ht .s { font-size:12px; color:var(--muted); } .ht .fs.up { color:var(--good); } .ht .fs.down, .ht .fs.slip { color:var(--warn); }
.ht .wld { display:flex; gap:2px; height:9px; border-radius:5px; overflow:hidden; margin:4px 0 2px; }
.ht .wld i { display:block; } .ht .wld .w { background:var(--c-good); } .ht .wld .d { background:var(--c-neutral); } .ht .wld .lo { background:var(--c-bad); }
.hero.train-first { grid-template-columns:minmax(0, 1.5fr) minmax(0, 1fr); align-items:center; padding:20px 26px !important; gap:22px !important; }
.hero.train-first .eyebrow { margin:0 0 4px; } .hero.train-first .headline { font-size:clamp(15.5px, 1.15vw, 18px) !important; margin:0 0 8px; font-weight:500; color:var(--fg2); }
.hero.train-first .tfrow { display:flex; flex-wrap:wrap; align-items:center; gap:10px 16px; } .hero.train-first .tprog { margin:0; font-size:14.5px; }
.hero.train-first .btn.big { padding:10px 20px; font-size:15.5px; box-shadow:none; } .hero.train-first .lateststory { padding:12px 16px; } .hero.train-first .lateststory b { font-size:17px; }
.hero .tf { font-size:clamp(24px, 2.4vw, 34px); margin:0 0 6px; } .tprog { color:var(--fg2); margin:0 0 16px; font-size:15px; }
.lateststory { display:grid; gap:4px; padding:16px 18px; border-radius:16px; background:var(--card); border:1px solid var(--line);
  color:var(--fg); text-decoration:none; } .lateststory:hover { border-color:var(--glow); } .lateststory b { font-size:18px; }
.lateststory span:last-child { color:var(--glow); font-weight:700; font-size:14px; }
.trainlink { display:flex; flex-wrap:wrap; gap:10px 14px; align-items:center; margin:0 0 8px; } .trainlink span { color:var(--fg2); font-size:14px; }
#live-banner .rv { display:flex; flex-wrap:wrap; align-items:center; gap:10px 14px; margin:0 0 16px; padding:16px 18px; border-radius:16px;
  background:color-mix(in srgb, var(--accent) 14%, var(--card)); border:1px solid var(--accent); }
#live-banner .rv > div { flex:1 1 260px; display:grid; gap:2px; } .rvask { margin:6px 0 0; font-size:13.5px; color:var(--fg2); } .rvask a { font-weight:700; } #live-banner .rv small { color:var(--fg2); font-size:13.5px; }
@media (max-width:860px) { .hero.train-first { grid-template-columns:1fr; } }

.slownote { margin:0 0 12px; }
.form h2 small { font-weight:400; color:var(--muted); font-size:13px; margin-left:8px; }
details.fold.more { margin-top:10px; }
details.fold.more > summary, details.fold.big > summary { padding:8px 2px; }
details.fold.big { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:6px 14px; margin-top:12px; }
details.fold.big > summary { font-size:13px; }
details.fold.big[open] { padding-bottom:12px; }
details.fold.big .profile h2 { margin-top:8px; }
.panel section + section { margin-top:22px; }
.panel .grid { grid-template-columns:repeat(auto-fill, minmax(200px, 1fr)); gap:8px; }
.panel .gcard { padding:10px 12px; border-radius:12px; }
.gcard .spark { height:36px; } .gcard .spark .area { fill:color-mix(in srgb, var(--glow) 8%, transparent); }
.gcard .spark .ln { stroke-width:1.6; opacity:.85; }
.gcard .gmeta { margin-top:4px; }
@media (max-width:640px) { .panel .grid { grid-template-columns:1fr 1fr; gap:6px; } .panel .gcard { padding:8px 10px; }
  .gcard .gtop { font-size:13px; gap:6px; } .gcard .gdate { display:none; } .gcard .gmeta { font-size:11px; } }
.hometabs { display:flex; gap:8px; align-items:stretch; margin:4px 0 18px; overflow-x:auto; padding:2px 2px 6px;
  scrollbar-width:thin; }
.hometabs .tab { flex:none; font:inherit; font-size:14px; font-weight:600; color:var(--fg2); background:var(--card);
  border:1px solid var(--line); border-radius:999px; padding:8px 16px; cursor:pointer; white-space:nowrap;
  display:flex; align-items:center; gap:8px; }
.hometabs .tab small { font-weight:500; color:var(--muted); font-size:12px; }
.hometabs .tab:hover { color:var(--fg); border-color:var(--fg2); }
.hometabs .tab[aria-selected="true"] { color:var(--fg); border-color:var(--fg); }
.hometabs .tab.story { font-size:15.5px; padding:10px 20px; color:#fff; border:0;
  background:linear-gradient(135deg, #e8590c, #d9480f 55%, #c2255c); box-shadow:0 6px 20px #d9480f40; }
.hometabs .tab.story small { color:#ffffffcc; }
.hometabs .tab.story[aria-selected="true"] { outline:2px solid var(--fg); outline-offset:2px; }
.hometabs .tab:focus-visible { outline:2px solid var(--accent, #f59331); outline-offset:2px; }
.panel[hidden] { display:none; }
@media (max-width:640px) { .hometabs { flex-wrap:wrap; overflow:visible; gap:6px; }
  .hometabs .tab { font-size:13px; padding:7px 12px; }
  .hometabs .tab.story { flex:1 1 100%; justify-content:center; font-size:15px; padding:12px 16px; } }

.wrap { max-width:1180px; margin:0 auto; }
/* Wide monitors: use the width instead of scrolling. The page widens, and the long tabs (Progress, Training) lay
   their sections out in two columns; anything marked full-width, and each tab's opening line, spans both. */
@media (min-width:1400px) {
  .wrap { max-width:min(94vw, 2200px); }
  .panel[data-panel='training']:not([hidden]), .panel[data-panel='form']:not([hidden]) {
    display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); gap:0 28px; align-items:start; }
  .panel[data-panel='training'] > .trainlink, .panel[data-panel='training'] > .slownote, .panel[data-panel='form'] > .subv > .slownote,
  .panel > .span2, .panel > section.practice, .panel[data-panel='form'] > :first-child { grid-column:1 / -1; }
  .panel[data-panel='games'] .grid { grid-template-columns:repeat(auto-fill, minmax(300px, 1fr)); }
}
.topbar { display:flex; align-items:center; gap:18px; margin:0 0 22px; }
.topbar .brand { font-weight:700; font-size:17px; color:var(--fg); text-decoration:none; display:flex; align-items:center; gap:8px; }
.topbar .brand img { width:24px; height:24px; } .topbar .sp { flex:1; }
.topbar a.nav { color:var(--fg2); text-decoration:none; font-size:14px; } .topbar a.nav:hover { color:var(--fg); }
.topbar .who { color:var(--muted); font-size:14px; }
.acct { position:relative; } .acct > summary { cursor:pointer; list-style:none; color:var(--fg2); font-size:14px; padding:6px 10px;
  border:1px solid var(--line); border-radius:999px; } .acct > summary::-webkit-details-marker { display:none; }
.acct > summary::after { content:" ▾"; } .acct[open] > summary { color:var(--fg); border-color:var(--fg2); }
.acctm { position:absolute; right:0; top:calc(100% + 6px); z-index:20; display:grid; min-width:200px; padding:6px; border-radius:12px;
  background:var(--card); border:1px solid var(--line); box-shadow:0 12px 30px -10px rgba(0,0,0,.6); }
.acctm a { color:var(--fg); text-decoration:none; padding:10px 12px; border-radius:8px; font-size:14px; } .acctm a:hover { background:var(--line); }

section h2 { font-size:19px; color:var(--fg); margin:30px 0 8px; font-weight:700; line-height:1.25; }
.cap { color:var(--muted); font-size:13px; margin:-4px 0 10px; }

#live-banner > a { display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin:0 0 16px; padding:14px 18px; border-radius:14px;
  text-decoration:none; color:var(--fg); background:color-mix(in srgb, var(--accent) 16%, var(--card)); border:1px solid var(--accent); }
#live-banner > a span:last-child { margin-left:auto; color:var(--accent); font-weight:700; }
#live-banner .dot { width:10px; height:10px; border-radius:50%; background:var(--accent); animation:pulse-dot .8s infinite alternate; }

/* the latest game */
.hero { --glow:#f59331; position:relative; overflow:hidden; display:grid; grid-template-columns:minmax(0, 1.35fr) minmax(0, 1fr);
  gap:24px; padding:14px 20px; border-radius:18px; border:1px solid var(--line); align-items:center;
  background:radial-gradient(120% 140% at 0% 0%, color-mix(in srgb, var(--glow) 34%, transparent) 0%, transparent 55%),
             radial-gradient(90% 120% at 100% 100%, color-mix(in srgb, var(--glow) 16%, transparent) 0%, transparent 60%), var(--card); }
.hero.won { --glow:#3fa95c; } .hero.lost { --glow:#e0703a; } .hero.draw { --glow:#8a8fa0; }
.hero.empty { grid-template-columns:1fr; }
.hero .eyebrow { margin:0 0 10px; color:var(--fg2); font-size:12.5px; text-transform:uppercase; letter-spacing:.08em; }
.hero h1 { font-size:clamp(26px, 2.3vw, 36px); line-height:1.08; margin:0 0 8px; letter-spacing:-.02em; }
.hero h1 .verdict { color:var(--glow); }
.hero .headline { font-size:clamp(17px, 1.3vw, 20px); font-weight:650; margin:0 0 6px; color:var(--fg); max-width:60ch; }
.hero .detail { margin:0 0 12px; color:var(--fg2); font-size:15px; max-width:56ch; }
.hcurve { margin:6px 0 14px; } .hcurve span { display:block; font-size:12px; color:var(--muted); margin-top:2px; }
.spark { width:100%; height:56px; display:block; } .spark.big { height:90px; }
.spark .area { fill:color-mix(in srgb, var(--glow, var(--accent)) 18%, transparent); }
.spark .mid { stroke:var(--muted); stroke-dasharray:3 4; stroke-width:1; vector-effect:non-scaling-stroke; }
.spark .ln { fill:none; stroke:var(--glow, var(--accent)); stroke-width:2.2; vector-effect:non-scaling-stroke; stroke-linejoin:round; }
.chips { display:flex; flex-wrap:wrap; gap:8px; margin:0 0 20px; }
.chip { background:color-mix(in srgb, var(--fg) 6%, transparent); border:1px solid var(--line); border-radius:12px; padding:7px 12px;
  font-size:12.5px; color:var(--fg2); line-height:1.25; }
.chip b { display:block; font-size:20px; color:var(--fg); font-variant-numeric:tabular-nums; }
.chip.up b { color:var(--good); } .chip.down b { color:var(--warn); }
.cta { display:flex; flex-wrap:wrap; gap:10px; }
.btn { display:inline-flex; align-items:center; gap:8px; padding:12px 22px; border-radius:12px; font-weight:700; text-decoration:none; font-size:16px; }
.btn.play { background:var(--c-action, #e8590c); color:#fff; box-shadow:0 8px 28px -8px var(--c-action, #e8590c); }  /* orange: the next thing to do */
.btn.play:hover { filter:brightness(1.1); }
.btn.ghost { border:1px solid var(--line); color:var(--fg); background:color-mix(in srgb, var(--fg) 4%, transparent); }
.btn.ghost:hover { border-color:var(--glow); }
.hside { display:flex; flex-direction:column; gap:14px; justify-content:center; }
figure.hfig { margin:0; } .hfig .brd svg { width:100%; max-width:360px; height:auto; display:block; margin:0 auto; border-radius:10px;
  box-shadow:0 18px 40px -18px rgba(0,0,0,.6); }
.hfig figcaption { text-align:center; color:var(--fg2); font-size:12.5px; margin-top:8px; }
.focus { border-radius:14px; padding:14px 16px; background:color-mix(in srgb, var(--glow) 12%, var(--card)); border:1px solid color-mix(in srgb, var(--glow) 40%, transparent); }
.trainnext { display:block; margin-top:12px; border-radius:14px; padding:14px 16px; text-decoration:none; color:var(--fg);
  background:var(--card); border:2px solid #15781b; } .trainnext:hover { border-color:#2f9e44; }
.trainnext .eyebrow { display:block; margin:0 0 4px; font-size:11.5px; } .trainnext b { display:block; font-size:17px; }
.trainnext small { display:block; color:var(--fg2); font-size:13.5px; margin-top:4px; }
.focus .eyebrow { margin:0 0 4px; font-size:11.5px; } .focus h3 { margin:0 0 4px; font-size:17px; } .focus p { margin:0; color:var(--fg2); font-size:14px; }
@keyframes rise { from { opacity:0; transform:translateY(14px); } to { opacity:1; transform:none; } }
@keyframes draw { from { stroke-dashoffset:1; } to { stroke-dashoffset:0; } }
@keyframes pulse { 0%, 100% { box-shadow:0 8px 28px -8px var(--glow); } 50% { box-shadow:0 8px 40px -2px var(--glow); } }
.hero .htext > *, .hero .hside > * { animation:rise .6s cubic-bezier(.2,.7,.2,1) both; }
.hero .htext > :nth-child(2) { animation-delay:.08s; } .hero .htext > :nth-child(3) { animation-delay:.16s; }
.hero .htext > :nth-child(4) { animation-delay:.24s; } .hero .htext > :nth-child(5) { animation-delay:.32s; }
.hero .htext > :nth-child(6) { animation-delay:.40s; } .hero .hside > * { animation-delay:.3s; } .hero .hside > :nth-child(2) { animation-delay:.45s; }
.spark.big .ln { stroke-dasharray:1; animation:draw 1.6s ease-out .4s both; }

/* the latest game, story first: the board plays the story; the numbers are a small strip at the side */
.hero.story-first { grid-template-columns:minmax(0, 1fr) minmax(0, 1.05fr); align-items:center; gap:26px; padding:14px 20px; }
.hstage { display:flex; justify-content:center; }
.hplay { position:relative; display:block; width:100%; max-width:min(320px, 36vh); border-radius:12px; }
.hplay .brd svg { width:100%; height:auto; display:block; border-radius:12px; box-shadow:0 22px 50px -20px rgba(0,0,0,.7);
  transition:filter .2s, transform .2s; }
.hplay:hover .brd svg { filter:brightness(.8); transform:scale(1.01); }
.hplay .pbtn { position:absolute; inset:0; margin:auto; width:96px; height:96px; border-radius:50%; display:grid; place-items:center;
  font-size:40px; color:#fff; padding-left:8px; background:color-mix(in srgb, var(--glow) 88%, #000);
  box-shadow:0 10px 40px -6px var(--glow); animation:pulse 2.6s ease-in-out 1.4s infinite; transition:transform .2s; }
.hplay:hover .pbtn { transform:scale(1.08); }
.story-first h1 { margin-bottom:10px; } .story-first .headline { margin-bottom:22px; }
.btn.play.big { font-size:17px; padding:12px 24px; border-radius:12px; margin:0 0 10px; }
.story-first .cta .btn { font-size:14px; padding:9px 16px; font-weight:600; }
.hfocus { margin:16px 0 0; font-size:15px; font-weight:650; }
.hfocus span { display:inline-block; margin-right:10px; padding:2px 9px; border-radius:20px; font-size:11.5px; font-weight:700;
  text-transform:uppercase; letter-spacing:.06em; background:color-mix(in srgb, var(--glow) 25%, transparent); color:var(--fg); }
.hstats { display:flex; flex-wrap:wrap; gap:6px 16px; margin-top:18px; padding-top:14px; border-top:1px solid var(--line); }
.mini { display:flex; align-items:baseline; gap:6px; font-size:12.5px; color:var(--muted); }
.mini b { font-size:15px; color:var(--fg2); font-variant-numeric:tabular-nums; }
.mini.up b { color:var(--good); } .mini.down b { color:var(--warn); }
.stories { display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin:14px 0 18px; }
.stories .slab { font-size:12px; color:var(--muted); text-transform:uppercase; letter-spacing:.08em; margin-right:4px; }
.sbtn { --glow:var(--s1); padding:7px 13px; border-radius:999px; border:1px solid var(--line); background:var(--card); color:var(--fg);
  text-decoration:none; font-size:13.5px; white-space:nowrap; } .sbtn:hover { border-color:var(--glow); }
.sbtn.lost { --glow:var(--s2); } .sbtn.draw { --glow:var(--bar-tt); } .sbtn b { color:var(--glow); }
@media (max-width:860px) { .hero.story-first { grid-template-columns:1fr; gap:18px; padding:18px 16px; }
  .hplay { max-width:340px; } .hplay .pbtn { width:76px; height:76px; font-size:32px; }
  .btn.play.big { width:100%; justify-content:center; } }

/* your form */
.focuscheck { margin:26px 0 8px; } .focuscheck h2 { margin:0 0 4px; }
.fgrid { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 300px), 1fr)); gap:12px; margin-top:10px; }
.fcard { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px 16px; }
.fcard .ftop { display:flex; justify-content:space-between; gap:10px; align-items:baseline; margin:0 0 8px; }
.fbadge { font-size:11.5px; font-weight:700; padding:2px 9px; border-radius:20px; background:var(--soft, rgba(127,127,127,.15)); white-space:nowrap; }
.fcard.up .fbadge { background:color-mix(in srgb, #2f9e44 30%, transparent); }
.fcard.down .fbadge { background:color-mix(in srgb, #e03131 26%, transparent); }
.fmeter { display:block; height:6px; border-radius:3px; background:var(--soft, rgba(127,127,127,.15)); overflow:hidden; margin:0 0 8px; }
.fmeter span { display:block; height:100%; background:var(--fg2); } .fcard.up .fmeter span { background:#2f9e44; }
.fcard.down .fmeter span { background:#e03131; }
.fcard.lean .fbadge { background:color-mix(in srgb, #2f9e44 15%, transparent); }
.fcard.slip .fbadge { background:color-mix(in srgb, #e03131 13%, transparent); }
.fwhat { margin:0 0 8px; font-size:12.5px; color:var(--muted); }
.fbar { display:grid; grid-template-columns:52px 1fr 96px; gap:8px; align-items:center; margin:4px 0; font-size:12.5px; }
.fbar .fl { color:var(--fg2); } .fbar .fv { text-align:right; } .fbar .fv small { color:var(--muted); }
.ftrk { height:8px; border-radius:4px; background:var(--line); overflow:hidden; display:block; }
.ftrk i { display:block; height:100%; border-radius:4px; background:var(--fg2); opacity:.55; }
.ftrk i.b1 { opacity:1; } .ftrk i.good { background:#2f9e44; }
.ftext { margin:0; font-size:13.5px; color:var(--fg2); }
.tiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(122px, 1fr)); gap:8px; }
.tile { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:12px 14px; display:flex; flex-direction:column; gap:2px;
  animation:rise .5s ease-out both; }
.tile .lab { color:var(--fg2); font-size:12px; line-height:1.3; } .tile b { font-size:24px; font-variant-numeric:tabular-nums; line-height:1.15; }
.tile b small { font-size:16px; color:var(--fg2); font-weight:600; } .tile .delta { font-size:12px; color:var(--muted); }
.tile.up .delta { color:var(--good); } .tile.down .delta { color:var(--warn); }
.tile .hint { font-size:11.5px; color:var(--muted); line-height:1.3; }
svg.trend { width:100%; height:30px; margin-top:4px; } .trend polyline { fill:none; stroke:var(--accent); stroke-width:2; }
.trend circle { fill:var(--accent); stroke:var(--card); stroke-width:2; }

/* every game */
.chart { } .chartwrap { position:relative; background:var(--card); border:1px solid var(--line); border-radius:16px; padding:16px 16px 6px 54px; }
svg.games { width:100%; height:clamp(140px, 20vh, 210px); display:block; }
@media (max-height:840px) { .panel[data-panel='form'] > .ps { margin-bottom:10px; } .panel[data-panel='form'] > .subv > section:not(.profile) { padding-top:12px; padding-bottom:14px; margin-bottom:12px; } }
.chartwrap .plot { position:relative; } .chartwrap .yl { position:absolute; left:-46px; width:40px; text-align:right; transform:translateY(-50%); font-size:12.5px; color:var(--fg2); font-variant-numeric:tabular-nums; pointer-events:none; }
.chartwrap .xl { display:flex; justify-content:space-between; margin:6px 0 4px; font-size:12px; color:var(--muted); }
svg.games line, svg.games polyline { vector-effect:non-scaling-stroke; } .games .ax { fill:var(--muted); font-size:11px; }
.games .grid { stroke:color-mix(in srgb, var(--fg) 14%, transparent); stroke-dasharray:3 4; } .games .base { stroke:var(--muted); }
.games .bar { fill:var(--c-good, #2f9e44); } .games .lost .bar { fill:#e5534b; } .games .draw .bar { fill:var(--c-neutral, #868e96); }
.games .hit { fill:transparent; } .games .col:hover .bar { filter:brightness(1.25); }
.games .avg { fill:none; stroke:var(--fg); stroke-width:2; stroke-linejoin:round; opacity:.85; }
.tip { position:absolute; pointer-events:none; background:var(--bg); border:1px solid var(--line); border-radius:8px; padding:6px 9px;
  font-size:12.5px; max-width:280px; box-shadow:0 8px 20px -10px rgba(0,0,0,.5); }
.legend { display:flex; flex-wrap:wrap; gap:14px; font-size:12.5px; color:var(--fg2); margin:8px 2px 0; align-items:center; }
.legend .sw { display:inline-block; width:11px; height:11px; border-radius:3px; margin-right:5px; vertical-align:-1px; }
.sw.won { background:var(--c-good, #2f9e44); } .sw.lost { background:#e5534b; } .sw.draw { background:var(--c-neutral, #868e96); }
.sw.avg { background:var(--fg); height:3px; border-radius:2px; vertical-align:3px; } .legend .muted { color:var(--muted); }
.grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(230px, 1fr)); gap:10px; }
.gcard { --glow:var(--s1); position:relative; display:block; background:var(--card); border:1px solid var(--line); border-radius:14px;
  padding:12px 14px; color:var(--fg); text-decoration:none; transition:transform .15s, border-color .15s; }
.gcard:hover { transform:translateY(-2px); border-color:var(--glow); }
.gcard.lost { --glow:var(--s2); } .gcard.draw { --glow:var(--bar-tt); }
.gtop { display:flex; align-items:center; gap:8px; margin:0 0 6px; font-size:14px; }
.gtop b { flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; } .gdate { color:var(--muted); font-size:12px; }
.res { width:24px; height:24px; border-radius:7px; display:grid; place-items:center; font-weight:800; font-size:12px; color:#fff; background:var(--glow); }
.gmeta { margin:6px 0 0; font-size:12px; color:var(--fg2); }
.gtype { display:inline-block; margin:4px 0 2px; padding:2px 9px; border-radius:20px; font-size:11.5px; font-weight:700;
  letter-spacing:.02em; background:var(--soft, rgba(127,127,127,.15)); color:var(--fg); }
.gtype.big { font-size:14px; padding:4px 12px; margin:0 0 12px; }
.gtype.big small { font-weight:400; color:var(--fg2); margin-left:8px; font-size:13px; }
.gtype.swindle, .gtype.stomp { background:color-mix(in srgb, #2f9e44 28%, transparent); }
.gtype.swindled, .gtype.stomped { background:color-mix(in srgb, #e03131 26%, transparent); }
.gtype.crazy { background:color-mix(in srgb, #f08c00 30%, transparent); }
.gplay { display:block; width:max-content; margin:6px 0 0 auto; font-size:12px; font-weight:700; color:var(--glow); }  /* its own line: never on top of the meta */
.gcard.pending .res { background:var(--muted); } .gcard .wait { color:var(--fg2); font-size:13px; margin:8px 0 0; }
.gcard.running .wait::after { content:""; display:inline-block; width:8px; height:8px; margin-left:8px; border-radius:50%;
  background:var(--accent); animation:pulse-dot 1s infinite alternate; }
@keyframes pulse-dot { from { opacity:.3; } to { opacity:1; } }
@media (max-width:600px) { .topbar { flex-wrap:wrap; gap:6px 14px; } .topbar .who { display:none; }
  .topbar .brand { white-space:nowrap; } .topbar .sp { flex-basis:100%; height:0; } }
@media (max-width:860px) { .hero { grid-template-columns:1fr; padding:22px 18px; } .hfig .brd svg { max-width:300px; } }
@media (prefers-reduced-motion: reduce) { .hero *, .tile, .btn.play, .spark.big .ln { animation:none !important; } }
"""

JS = """
(() => {
  // The destinations: one at a time. The same buttons sit in the sidebar and in the phone's bottom bar; the
  // address remembers which is open (#games...), and the old tab names still work.
  const tabs = [...document.querySelectorAll('.tab[data-tab]')], panels = [...document.querySelectorAll('.panel')];
  const open = (k, push) => {
    let sub = '';
    [k, sub] = (k || '').split('?')[0].split('/');
    k = { story: 'home', practice: 'training', patterns: 'discoveries', progress: 'form', style: 'profile', noticed: 'discoveries' }[k] || k;
    if (!panels.some(p => p.dataset.panel === k)) k = 'home';
    tabs.forEach(t => t.setAttribute('aria-selected', String(t.dataset.tab === k)));
    panels.forEach(p => { p.hidden = p.dataset.panel !== k; });
    // the view inside the destination: from the address, else the one you had open last, else the first
    const nav = document.querySelector(`.subnav[data-subnav="${k}"]`), keys = nav ? [...nav.querySelectorAll('[data-sub]')].map(a => a.dataset.sub) : [];
    if (nav) {
      if (!keys.includes(sub)) { try { sub = sessionStorage.getItem('tc-sub:' + k); } catch (e) {} }
      if (!keys.includes(sub)) sub = keys[0];
      const panel = panels.find(p => p.dataset.panel === k), all = sub === 'all';
      panel.querySelectorAll('[data-sv]').forEach((el) => { el.hidden = !(all || el.dataset.sv.split(' ').includes(sub)); });
      panel.querySelectorAll('[data-sv-group]').forEach((g) => { g.hidden = !g.querySelector('[data-sv]:not([hidden])'); });
      const none = panel.querySelector('[data-sv-none]'); if (none) none.hidden = !!panel.querySelector('[data-sv]:not([hidden])');
      nav.querySelectorAll('[data-sub]').forEach((a) => { const on = a.dataset.sub === sub; a.setAttribute('aria-selected', String(on)); a.tabIndex = on ? 0 : -1; });
      try { sessionStorage.setItem('tc-sub:' + k, sub); } catch (e) {}
    }
    if (push) history.replaceState(null, '', k === 'home' ? location.pathname : '#' + k + (nav && sub !== keys[0] ? '/' + sub : ''));
  };
  // Secondary navigation: plain links, so every view has an address and Back and Forward walk through them. Changing
  // view starts it from its top (only if you had scrolled past the navigation: nothing jumps otherwise); arrow keys move along it.
  document.querySelectorAll('.subnav').forEach((nav) => {
    nav.addEventListener('click', (e) => { const a = e.target.closest('[data-sub]'); if (!a) return;
      if (scrollY > nav.offsetTop) requestAnimationFrame(() => scrollTo(0, 0)); });
    nav.addEventListener('keydown', (e) => { const step = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0; if (!step) return;
      const ls = [...nav.querySelectorAll('[data-sub]')], i = ls.indexOf(document.activeElement); if (i < 0) return;
      e.preventDefault(); const t = ls[(i + step + ls.length) % ls.length]; t.focus(); t.click(); });
  });
  tabs.forEach(t => t.addEventListener('click', () => { open(t.dataset.tab, true); scrollTo(0, 0); }));
  document.querySelectorAll('[role=tablist]').forEach((list) => list.addEventListener('keydown', (e) => {
    const mine = [...list.querySelectorAll('.tab[data-tab]')], i = mine.findIndex(t => t.getAttribute('aria-selected') === 'true');
    const step = ['ArrowRight', 'ArrowDown'].includes(e.key) ? 1 : ['ArrowLeft', 'ArrowUp'].includes(e.key) ? -1 : 0;
    if (!step || !mine.length) return;
    e.preventDefault();
    const t = mine[(Math.max(0, i) + step + mine.length) % mine.length]; t.focus(); open(t.dataset.tab, true);
  }));
  addEventListener('hashchange', () => open(location.hash.slice(1) || 'home', false));
  // The games library: search, filter and sort in place.
  const lib = document.querySelector('.lib');
  if (lib) {
    const list = lib.querySelector('.lib-list'), rows = [...list.children], ctl = {};
    lib.querySelectorAll('[data-lib]').forEach((c) => { ctl[c.dataset.lib] = c; });
    const apply = () => {
      const q = ctl.q.value.trim().toLowerCase();
      let shown = 0;
      rows.forEach((r) => {
        const ok = (!q || r.dataset.opp.includes(q)) && ['res', 'color', 'speed', 'style'].every(k => !ctl[k].value || r.dataset[k] === ctl[k].value);
        r.hidden = !ok; shown += ok;
      });
      const key = ctl.sort.value, num = (r) => parseFloat(r.dataset[key]) || 0;
      [...rows].sort((a, b) => key === 'date' ? rows.indexOf(a) - rows.indexOf(b) : num(b) - num(a)).forEach(r => list.appendChild(r));
      lib.querySelector('[data-lib-count]').textContent = shown === rows.length ? `${rows.length} game${rows.length === 1 ? '' : 's'}` : `${shown} of ${rows.length} games`;
      lib.querySelector('[data-lib-none]').hidden = shown > 0;
      const on = ['res', 'color', 'speed', 'style'].filter(k => ctl[k].value).length + (key !== 'date');
      lib.querySelector('.lib-f > summary').textContent = on ? `Filter and sort (${on} on)` : 'Filter and sort';
    };
    // your filters stay as you left them when you come back from a game (this browser tab remembers)
    const keep = () => { try { sessionStorage.setItem('tc-lib', JSON.stringify(Object.fromEntries(Object.entries(ctl).map(([k, c]) => [k, c.value])))); } catch (e) {} };
    try { const was = JSON.parse(sessionStorage.getItem('tc-lib') || 'null'); if (was) { Object.entries(was).forEach(([k, v]) => { if (ctl[k]) ctl[k].value = v; }); apply(); } } catch (e) {}
    Object.values(ctl).forEach(c => c.addEventListener('input', () => { apply(); keep(); }));
    lib.querySelector('[data-lib-reset]').addEventListener('click', () => { Object.values(ctl).forEach((c) => { c.value = c.dataset.lib === 'sort' ? 'date' : ''; }); apply(); });
    window.tcLib = (set) => { ['res', 'color', 'speed', 'style'].forEach((k) => { ctl[k].value = ''; }); ctl.q.value = '';
      Object.entries(set).forEach(([k, v]) => { if (ctl[k]) ctl[k].value = v; }); lib.querySelector('.lib-f').open = true; apply(); keep(); };
  }
  // ...and so does the place on the page, per destination
  const spot = () => 'tc-y:' + (location.hash || '#home');
  addEventListener('pagehide', () => { try { sessionStorage.setItem(spot(), String(scrollY)); } catch (e) {} });
  addEventListener('pageshow', () => { try { const y = +sessionStorage.getItem(spot()); if (y) setTimeout(() => scrollTo(0, y), 60); } catch (e) {} });
  const proxy = document.querySelector('[data-share-proxy]');
  if (proxy) proxy.addEventListener('click', () => { const b = document.querySelector('[data-share]'); if (b) b.click(); proxy.closest('details').open = false; });
  if (tabs.length) open(location.hash.slice(1) || 'home', false);
  // The home tab adapts: your latest story leads until you've opened it (this browser remembers which you
  // have), then your next training does.
  const adapt = document.querySelector('.adapt');
  if (adapt) {
    let seen = [];
    try { seen = JSON.parse(localStorage.getItem('tc-seen') || '[]'); } catch (e) {}
    const read = seen.includes(adapt.dataset.latest);
    adapt.querySelector('[data-state=unread]').hidden = read;
    adapt.querySelector('[data-state=reviewed]').hidden = !read;
  }
  // Since your last visit: this browser remembers when you were last here; the page lists when each rapid game was
  // played. New games since then show the summary; a week or more away without one gets one nudge, then silence.
  // A first visit gets the last 7 days. The summary stays for the rest of this browser session.
  // a Home card is one target: anywhere on it goes where its link goes (its own links and buttons still do their own thing)
  document.querySelectorAll('.cards.lead3 > .card:not(a), .hrow > .card').forEach((c) => {
    const go = c.querySelector('a[data-open-tab]'); if (!go) return;
    c.dataset.cardGo = go.dataset.openTab; c.tabIndex = 0; c.setAttribute('role', 'link'); c.setAttribute('aria-label', go.textContent.trim());
    c.addEventListener('click', (e) => { if (e.target.closest('a, button, summary, details, input, svg.games')) return; go.click(); });
    c.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target === c) go.click(); });
  });
  document.querySelectorAll('[data-open-tab]').forEach(a => a.addEventListener('click', (e) => {
    e.preventDefault(); open(a.dataset.openTab, true); scrollTo(0, 0);
    const want = {}; if (a.dataset.gameStyle) want.style = a.dataset.gameStyle; if (a.dataset.gameRes) want.res = a.dataset.gameRes;
    if (a.dataset.gameSpeed) want.speed = a.dataset.gameSpeed;
    if (Object.keys(want).length && window.tcLib) window.tcLib(want);
    const m = a.closest('details.mmenu'); if (m) m.open = false;
  }));
  const since = document.querySelector('.since');
  if (since) {
    const now = Date.now(), DAY = 864e5, get = (s, k) => { try { return s.getItem(k); } catch (e) { return null; } },
      put = (s, k, v) => { try { s.setItem(k, v); } catch (e) {} };
    let prev = get(sessionStorage, 'tc-prev-visit');
    if (prev === null) {
      prev = get(localStorage, 'tc-last-visit') || '';
      put(sessionStorage, 'tc-prev-visit', prev); put(localStorage, 'tc-last-visit', String(now));
    }
    prev = Number(prev) || 0;
    let games = [];
    try { games = JSON.parse(since.dataset.games || '[]'); } catch (e) {}
    const from = prev || now - 7 * DAY, fresh = games.filter(g => g.t > from);
    const latest = games.reduce((m, g) => Math.max(m, g.t), 0), days = Math.floor((now - from) / DAY);
    const ago = days < 1 ? 'earlier today' : days === 1 ? 'yesterday' : `${days} days ago`;
    const quiet = !fresh.length && now - from >= 7 * DAY && get(localStorage, 'tc-nudged') !== String(latest);
    if ((fresh.length || quiet) && get(sessionStorage, 'tc-since-hide') !== '1') {
      since.querySelector('[data-since-head]').textContent = prev ? `Since your last visit · ${ago}` : 'Your last 7 days';
      since.querySelector('[data-since-label]').textContent = prev ? 'New since then' : 'This week';
      const k = fresh.reduce((s, g) => s + g.k, 0), n = fresh.reduce((s, g) => s + g.n, 0);
      since.querySelector('[data-since-games]').textContent = fresh.length
        ? `${fresh.length} rapid or classical game${fresh.length === 1 ? '' : 's'} reviewed` : 'No rapid or classical games';
      since.querySelector('[data-since-moves]').textContent = fresh.length
        ? (n ? `${k} of ${n} moves with an arrow or words` : '')
        : (since.dataset.focus ? 'Your focus is waiting for your next game.' : 'Play 10+0 or slower for the full coaching.');
      if (quiet) {
        since.querySelectorAll('[data-since-extra]').forEach(r => { r.hidden = true; });
        addEventListener('pagehide', () => put(localStorage, 'tc-nudged', String(latest)));
      }
      since.hidden = false;
      since.querySelector('.sx').addEventListener('click', () => { since.hidden = true; put(sessionStorage, 'tc-since-hide', '1'); });
    }
  }
  // Today's training, from your own training data (signed in only).
  const tc = document.querySelector('[data-train-count]'), tp = document.querySelector('[data-train-progress]');
  if (tc || tp) fetch('/api/training', { cache: 'no-store' }).then(r => r.ok ? r.json() : null).then((t) => {
    if (!t) { if (tc) tc.textContent = 'Start'; if (tp) tp.textContent = 'Positions from your games, picked for your focus.'; return; }
    const day = new Date(); day.setHours(0, 0, 0, 0);
    const done = (t.attempts || []).filter(a => (a.t || 0) * 1000 >= day.getTime()).length;
    const due = (t.due || []).length, goal = 5;
    if (tc) tc.textContent = done >= goal ? `${done} done ✓` : `${done} of ${goal}`;
    document.querySelectorAll('[data-train-ring]').forEach((r) => { r.style.setProperty('--p', Math.min(100, Math.round(done / goal * 100)));
      r.querySelector('b').innerHTML = `${done}<small>/${goal}</small>`; r.setAttribute('aria-label', `Today's session: ${done} of ${goal} positions done`); });
    document.querySelectorAll('[data-train-due]').forEach((x) => { x.textContent = due ? `${due} due` : 'None due'; });
    document.querySelectorAll('[data-train-go]').forEach((x) => { x.textContent = done >= goal ? 'Keep practicing' : done ? 'Continue session' : 'Start session'; });
    if (tp) tp.textContent = done >= goal ? `Today's training done (${done} positions).` + (due ? ` ${due} due for review.` : '')
      : `${goal - done} position${goal - done === 1 ? '' : 's'} left in today's session` + (due ? ` · ${due} due for review` : '') + '.';
  }).catch(() => {});
  // Chart tooltips, and the "story" shortcut inside each game card.
  document.querySelectorAll('.chartwrap').forEach((wrap) => {
    const tip = wrap.querySelector('.tip');
    wrap.querySelectorAll('[data-tip]').forEach((el) => {
      el.addEventListener('mousemove', (e) => {
        const r = wrap.getBoundingClientRect();
        tip.hidden = false; tip.textContent = el.dataset.tip;
        const x = Math.min(e.clientX - r.left + 12, r.width - tip.offsetWidth - 6);
        tip.style.left = Math.max(6, x) + 'px'; tip.style.top = (e.clientY - r.top - tip.offsetHeight - 10) + 'px';
      });
      el.addEventListener('mouseleave', () => { tip.hidden = true; });
    });
  });
  document.querySelectorAll('.gplay').forEach((s) => s.addEventListener('click', (e) => {
    e.preventDefault(); e.stopPropagation(); location.href = s.dataset.href;
  }));
  // Hosted: a review running right now gets a banner to its live page.
  const banner = document.getElementById('live-banner');
  if (banner) {
    const u = banner.dataset.user;
    fetch(`/api/u/${u}/active`, { cache: 'no-store' }).then((r) => r.json()).then(({ active, queue }) => {
      if (!active || !active.length) return;
      const a = active[0], f = a.facts || {};
      const esc = (x) => String(x).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
      const q = queue || {};
      // while it waits: how many games are ahead and about how long; when the queue is long, what would shorten it
      const ahead = a.state === 'queued' && q.waiting > 1 ? ` ${q.waiting - 1} game${q.waiting === 2 ? '' : 's'} ahead of yours, about ${q.eta_min} minutes.` : (a.state === 'queued' && q.eta_min ? ` About ${q.eta_min} minutes.` : '');
      const ask = q.busy && q.donate ? `<p class="rvask">It's busy right now. Thought Coach is free; donations pay for more review servers, which is what shortens this wait. <a href="${esc(q.donate)}" target="_blank" rel="noopener">Chip in</a></p>` : '';
      const st = (a.state === 'queued' ? 'Waiting for a server.' : 'Being reviewed now.') + ahead;
      banner.innerHTML = `<div class="rv"><span class="dot"></span><div><b>Your game${f.opp ? ' vs ' + esc(f.opp) : ''} is being reviewed.</b>`
        + `<small>${st} Your Game Story opens here when it's ready.</small>${ask}</div>`
        + `<a class="u-btn go" href="/live?u=${u}&g=${a.game_id}">Watch it come together</a>`
        + `<a class="u-btn" href="/puzzles/">A master moment while you wait</a></div>`;
      banner.hidden = false;
    }).catch(() => {});
  }
  // Count the hero's numbers up once.
  if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
    document.querySelectorAll('[data-count]').forEach((el) => {
      const m = el.textContent.match(/^([0-9.]+)(%?)$/); if (!m) return;
      const end = parseFloat(m[1]), dec = (m[1].split('.')[1] || '').length, t0 = performance.now() + 300;
      const step = (t) => { const k = Math.min(1, Math.max(0, (t - t0) / 900)), v = end * (1 - Math.pow(1 - k, 3));
        el.textContent = v.toFixed(dec) + m[2]; if (k < 1) requestAnimationFrame(step); };
      el.textContent = (0).toFixed(dec) + m[2]; requestAnimationFrame(step);
    });
  }
})();
"""

JS += donate.JS + noticed.JS + thinking.JS

CSS += """
/* ---- the redesign: one column of meaning per destination, no outcome-coloured page */
.hero.won, .hero.lost, .hero.draw { --glow:#e8590c; }
.panel[data-panel]:not([hidden]) { display:block !important; }
.ph.sr { position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0 0 0 0); }
.eyebrow, .peyebrow { text-transform:none !important; letter-spacing:0 !important; font-size:13px !important; }
.hero .btn.big { max-width:100%; box-sizing:border-box; white-space:normal; text-align:center; justify-content:center; }
details.fold.big > summary { text-transform:none !important; letter-spacing:0 !important; font-size:15px !important; font-weight:600; color:var(--fg) !important; min-height:36px; }
.dq { margin:30px 0 0 !important; font-size:clamp(22px, 1.8vw, 28px) !important; } .dmod > .dq { margin:0 0 14px !important; font-size:22px !important; } .dq small { display:block; font-size:15px; font-weight:500; color:var(--fg2); }
.dq + .cards { margin-top:12px; }
.ckgrid { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 230px), 1fr)); gap:12px; }
.ck { display:grid; gap:3px; align-content:start; padding:14px 16px; border-radius:14px; background:var(--card); border:1px solid var(--line); }
.ck .l { font-size:13.5px; color:var(--fg2); } .ck b { font-size:26px; font-variant-numeric:tabular-nums; line-height:1.1; } .ck small { font-size:12.5px; color:var(--muted); }
.ckread { margin:12px 0 0; font-size:15.5px; }
.pfgo { display:flex; flex-wrap:wrap; gap:8px; margin:12px 0 0; }
/* big screens: wider rows, larger numbers, and the map and charts allowed to use the room */
@media (min-width:861px) { .hero.story-first { grid-template-columns:minmax(200px, min(300px, 34vh)) minmax(0, 1fr); } .hplay { max-width:none; } }
@media (min-width:1200px) {
  .gmain { grid-template-columns:38px minmax(0, 1fr) 130px 110px 90px; gap:16px; padding:8px 18px; min-height:58px; } .gmain .who b { font-size:16px; } .gmain small { font-size:13px; }
  .gmain .num b { font-size:17px; } .gmain .res { width:32px; height:32px; font-size:15px; } .gst { font-size:13px; padding:4px 12px; } .gstory { font-size:15.5px; padding:0 22px; }
  .lib-top h3 { font-size:clamp(24px, 1.9vw, 30px); } .lib-bar input[type=search], .lib-f > summary { font-size:16px; }
  .card.tr-lead { gap:24px; padding:20px 24px; } .card.tr-lead h3 { font-size:clamp(22px, 1.6vw, 28px); } .card.tr-lead .u-ring { --s:120px !important; }
  .pmap { max-width:none !important; } .pmap .pmq { font-size:14px !important; } .pmaxis, .pmkey, .pms { font-size:15px !important; }
  .pfp .fpt { font-size:14.5px !important; } .pfp .fpw { font-size:18px !important; } .pfp .fpd span { font-size:14px !important; } .fpinfo p { font-size:15.5px !important; } .fpinfo small { font-size:13.5px !important; }
  .pfocus .fcard { padding:16px 20px; } .pfocus .fbar { font-size:15.5px !important; max-width:980px !important; } .pfocus .ftext { font-size:16.5px !important; } .pfocus .peyebrow { font-size:14px !important; }
  .pfocus .ftop b { font-size:clamp(20px, 1.4vw, 24px) !important; } .pfocus .fbadge { font-size:14px !important; }
  .pqgrid { gap:16px; } .hero .headline { font-size:clamp(20px, 1.5vw, 25px); } .tprog { font-size:17px; } .lateststory b { font-size:21px; } .lateststory small { font-size:15px; }
  .since .sr b { font-size:17px; } .since .sr .s, .since .sr .l { font-size:14px; }
  section h2 { font-size:22px; } .cap { font-size:14.5px; }
}
.card .fine { font-size:13px; color:var(--muted); margin:6px 0 0; } .card.disc { border-left:5px solid var(--tone, var(--c-neutral)); }
.card.disc.caution { --tone:var(--c-caution); } .card.disc.neutral { --tone:var(--c-neutral); }
.lateststory small { color:var(--fg2); font-size:13.5px; }
.since { margin-top:16px !important; }
/* games library */
.lib-top h3 { display:flex; flex-wrap:wrap; gap:8px 12px; align-items:center; } .lib-go { display:flex; flex-wrap:wrap; gap:8px; margin:12px 0 0; }
.gst { display:inline-block; font-size:12px; font-weight:800; padding:3px 10px; border-radius:999px; color:var(--qc); background:color-mix(in srgb, var(--qc) 16%, transparent); white-space:nowrap; }
.gst.none { color:var(--muted); background:none; } .gmain .gst { justify-self:start; }
.lib { margin-top:18px; } .lib-bar { display:flex; flex-wrap:wrap; gap:10px; align-items:flex-start; margin:0 0 10px; }
.lib-bar input[type=search] { flex:1 1 220px; font:inherit; padding:10px 14px; border-radius:12px; border:1px solid var(--line); background:var(--card); color:var(--fg); min-height:44px; box-sizing:border-box; }
.lib-f { flex:0 1 auto; } .lib-f > summary { list-style:none; cursor:pointer; padding:10px 14px; border-radius:12px; border:1px solid var(--line); background:var(--card);
  font-weight:600; font-size:14.5px; min-height:44px; box-sizing:border-box; display:flex; align-items:center; } .lib-f > summary::-webkit-details-marker { display:none; }
.lib-f[open] { flex:1 1 100%; } .lib-fs { display:flex; flex-wrap:wrap; gap:10px 14px; align-items:flex-end; margin:10px 0 0; padding:14px; border-radius:14px; background:var(--card); border:1px solid var(--line); }
.lib-fs label { display:grid; gap:4px; font-size:12.5px; color:var(--fg2); font-weight:600; }
.lib-fs select { font:inherit; padding:9px 10px; border-radius:10px; border:1px solid var(--line); background:var(--bg); color:var(--fg); min-height:44px; }
.lib-n { margin-left:auto; align-self:center; font-size:13.5px; color:var(--muted); }
.lib-list { display:grid; gap:6px; } .grow { display:grid; grid-template-columns:minmax(0, 1fr) auto; gap:6px; }
.gmain { display:grid; grid-template-columns:34px minmax(0, 1fr) 96px 78px 62px; gap:12px; align-items:center; padding:10px 14px; border-radius:14px; background:var(--card);
  border:1px solid var(--line); color:var(--fg); text-decoration:none; min-height:56px; box-sizing:border-box; } .gmain:hover, .gstory:hover { border-color:var(--fg2); }
.gmain .res { width:30px; height:30px; border-radius:9px; display:grid; place-items:center; font-weight:800; font-size:14px; background:color-mix(in srgb, var(--c-neutral) 26%, transparent); }
.grow.won .res { background:color-mix(in srgb, var(--c-good) 30%, transparent); color:#b2f2bb; } .grow.lost .res { background:color-mix(in srgb, var(--c-bad) 26%, transparent); color:#ffc9c9; }
.gmain .who { display:grid; min-width:0; } .gmain .who b { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; } .gmain small { font-size:12px; color:var(--muted); font-weight:500; }
.gmain .num { display:grid; text-align:right; font-variant-numeric:tabular-nums; }
.gstory { display:flex; align-items:center; padding:0 16px; border-radius:14px; background:var(--card); border:1px solid var(--line); color:var(--c-action); font-weight:700; text-decoration:none; font-size:14px; }
@media (max-width:700px) { .gmain { grid-template-columns:30px minmax(0, 1fr) auto; gap:10px; padding:10px 12px; } .gmain .gst { display:none; } .gmain .num:last-child { display:none; }
  .gstory span { display:none; } .gstory { padding:0 14px; } .lib-n { flex-basis:100%; margin:0; } }
/* training */
.card.tr-lead { display:grid; grid-template-columns:auto minmax(0, 1fr); gap:22px; align-items:center; } .tr-lead h3 { font-size:clamp(22px, 3vw, 30px); }
.tr-flex { margin-top:14px; } @media (max-width:600px) { .card.tr-lead { grid-template-columns:1fr; justify-items:start; } }
"""
