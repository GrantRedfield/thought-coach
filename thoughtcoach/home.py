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

from . import profile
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
    """Win chance lost per move in every game (columns, coloured by result), with the 5-game average."""
    if len(rows) < 2:
        return "<p class='cap'>Your games show up here from the second one on.</p>"
    W, H, L, R, T, B = 1000, 220, 4, 4, 8, 6
    top = max(r["per_move"] for r in rows) * 1.15 or 0.01
    n = len(rows)
    slot = (W - L - R) / n
    bw = max(4, min(26, slot - 4))
    y = lambda v: T + (1 - v / top) * (H - T - B)  # noqa: E731
    parts = []
    for frac in (0.5, 1.0):
        v = top * frac / 1.15
        parts.append(f"<line class='grid' x1='{L}' x2='{W - R}' y1='{y(v):.1f}' y2='{y(v):.1f}'/>")
    parts.append(f"<line class='base' x1='{L}' x2='{W - R}' y1='{y(0):.1f}' y2='{y(0):.1f}'/>")
    avg = []
    for i, r in enumerate(rows):
        cx = L + slot * (i + 0.5)
        h = max(2.0, y(0) - y(r["per_move"]))
        tip = (f"{r['date'] or ''} vs {r['opp']} ({r['outcome']}): accuracy {acc(r.get('acc'))}, "
               f"{r['costly']} costly move{'s' * (r['costly'] != 1)}")
        parts.append(f"<a href='{_e(game_url(r['id']))}' class='col {r['outcome']}' data-tip='{_e(tip)}'>"
                     f"<rect class='hit' x='{cx - slot / 2:.1f}' y='{T}' width='{slot:.1f}' height='{H - T - B}'/>"
                     f"<rect class='bar' x='{cx - bw / 2:.1f}' y='{y(0) - h:.1f}' width='{bw:.1f}' height='{h:.1f}' rx='3'/></a>")
        window = [x["per_move"] for x in rows[max(0, i - 4): i + 1]]
        avg.append((cx, statistics.mean(window)))
    if n >= 3:
        parts.append("<polyline class='avg' points='" + " ".join(f"{cx:.1f},{y(v):.1f}" for cx, v in avg) + "'/>")
    return (f"<div class='chartwrap'><svg class='games' viewBox='0 0 {W} {H}' preserveAspectRatio='none' role='img' "
            f"aria-label='How much your average move cost in each game'>{''.join(parts)}</svg><div class='tip' hidden></div></div>"
            "<p class='legend'><span><i class='sw won'></i>won</span><span><i class='sw lost'></i>lost</span>"
            "<span><i class='sw draw'></i>draw</span><span><i class='sw avg'></i>average of the last 5</span>"
            "<span class='muted'>lower is better · oldest game on the left, newest on the right · click a column to open it</span></p>")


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
    <p class="tprog" data-train-progress>Today's training: loading…</p>
    <a class="btn play big" href="/training/">Continue training</a>
  </div>
  <a class="lateststory" href="{_e(game_url(last['id'], story=True))}"><span class="eyebrow">Latest game</span>
    <b>{res} {_e(last['opp'])}</b><span>&#9654; Watch your Game Story again</span></a>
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
        label = {"queued": "Waiting to be reviewed…", "running": "Being reviewed right now…"}.get(st["state"], "Review failed")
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
    return f"<section class='pfocus'><h2>Am I getting better at how I think?</h2>{body}</section>"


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
            return "up", "working", "Working, and almost certainly a real change, not luck."
        return "up", "working", f"Working. The odds this is a real change, not luck: about {n} in 10."
    if p >= 0.6:
        return "lean", "looks promising", (f"Heading the right way, but not sure yet: about {n} in 10 that it's real. "
                                           "A few more games will settle it.")
    if p > 0.4:
        return "", "no change yet", "No real difference yet: it could go either way."
    if p > 1 - bayes.LIKELY:
        return "slip", "slipping", "Slightly the wrong way so far, but that could still be luck."
    return "down", "not yet", f"Going the wrong way: about {10 - n} in 10 that it really got worse."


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
            f"<p class='sgo'><a class='u-btn go' href='/training/'>Open today's training</a>"
            f"<a class='u-btn' href='#form' data-open-tab='form'>See your progress</a></p></section>")


def progress_tab(rows: list[dict], srows: list[dict], slow: list[dict], sprof: dict | None, latest_story: dict | None,
                 items: list[dict], note: str) -> str:
    """Am I getting better at how I think? The current focus, the four questions, the style map over time and what's
    true of streaks and milestones, from rapid and slower games; the plain results and every game folded underneath."""
    fold = lambda title, body: (f"<section class='profile'><details class='fold big'><summary>{title}</summary>"  # noqa: E731
                                f"{body}</details></section>" if body else "")
    chart = ("<section class='chart'><p class='cap'>Win chance an average move gave away, game by game (lower is better; "
             f"hover a column for its accuracy)</p>{_games_chart(rows)}</section>")
    if not srows:
        lead = ("<div class='pempty'><b>Your progress starts with your first rapid game</b>How your thinking changes is "
                "measured on rapid and classical games (10+0 or slower): at blitz speed there's too little drawing and "
                "talking to measure.</div>")
        return lead + fold("Every game at a glance", chart)
    current = (latest_story or {}).get("focus") or {}
    earlier = [e for e in items if e["key"] != current.get("key")][:4]
    miles = progress.milestones_html(progress.milestones(slow, srows, items))
    trail = progress.style_trail(slow, srows)
    cols = f"<div class='pcols{'' if trail and miles else ' one'}'>{trail}{miles}</div>" if trail or miles else ""
    return (note + progress.fingerprint(slow) + focus_lead(items, latest_story) + progress.questions(slow) + cols
            + fold("Rating, accuracy and results", form(srows, sprof))
            + fold("Your thinking style in detail", style_print(slow))
            + fold("Your best game as a template", noticed.best_game(slow, srows))
            + fold("Earlier focuses", f"<p class='cap'>Games before each focus against the games since.</p><div class='fgrid'>"
                   f"{''.join(_focus_card(e) for e in earlier)}</div>" if earlier else "")
            + fold("Every game at a glance", chart))


def render(loaded: list[dict], prof: dict | None, stories: dict[str, dict], statuses: dict[str, dict]) -> str:
    rows = facts(loaded, prof) if prof else []
    if not rows:
        waiting = cards([], statuses)
        return f"""<section class="hero empty"><div class="htext"><p class="eyebrow">Thought Coach</p>
<h1>Your first review is on its way</h1><p class="headline">Play a game on lichess with the extension on: about five
minutes after it ends, its story shows up here. Draw an arrow for each move you consider and think out
loud: the more the review sees, the more it can tell you.</p><div class="cta"><a class="btn play" href="https://lichess.org/">Play on lichess</a>
<a class="btn ghost" href="https://thoughtcoach.org/play">Tips for your first games</a>
<a class="btn ghost" href="/puzzles/">Meanwhile: thinking puzzles</a></div></div></section>{f"<div class='grid'>{waiting}</div>" if waiting else ''}"""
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
    home_panel = ((since_visit(slow, srows, items, latest_story) if slow else "") + noticed.card(found)
                  + f"<div class='adapt' data-latest='{_e(last['id'])}'>"
                  f"<div data-state='unread'>{hero(last, latest_story, avg, rows[:-1])}</div>"
                  f"<div data-state='reviewed' hidden>{train_hero(last, latest_story)}</div></div>"
                  + tiles_row(rows, latest_story, items) + donate.card(len(rows)))
    training = (practice.section(slow, ((latest_story or {}).get("focus") or {}).get("key")) if slow else "") + (
        (note if parts else "") + noticed.section(found) + parts.get("summary", "") + (order.section(slow) if slow else "")
        + (splits.section(slow) if slow else "") + parts.get("charts", "")
        + "".join(f"<section class='profile'><details class='fold big'><summary>{t}</summary>{parts[k]}</details></section>"
                  for k, t in (("questions", "The four questions"), ("voice", "Your voice and your play")) if parts.get(k)))
    if training:
        training = ("<p class='trainlink'><a class='u-btn go' href='/training/'>Open today's training</a> "
                    "<span>Your patterns below, and positions from your games to practice.</span></p>" + training)
    tabs = [("home", "Home", home_panel),
            ("form", "Progress", progress_tab(rows, srows, slow, sprof, latest_story, items, note)),
            ("games", f"Games<small>{len(rows)}</small>", f"<section><div class='grid'>{cards(rows, statuses)}</div></section>"),
            ("training", "Training", training)]
    tabs = [t for t in tabs if t[2]]
    nav = "".join(f"<button type='button' role='tab' class='tab' data-tab='{k}' "
                  f"aria-selected='{'true' if k == 'home' else 'false'}'>{label}</button>" for k, label, _ in tabs)
    panels = "".join(f"<div class='panel' role='tabpanel' data-panel='{k}'{'' if k == 'home' else ' hidden'}>{html_}</div>"
                     for k, _, html_ in tabs)
    return f"""<nav class="hometabs" role="tablist" aria-label="Your home page">{nav}</nav>
{panels}"""


CSS = bayes.RANGE_CSS + practice.CSS + splits.CSS + donate.CSS + order.CSS + progress.CSS + noticed.CSS + """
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
.hero.train-first { grid-template-columns:minmax(0, 1.4fr) minmax(0, 1fr); align-items:center; }
.hero .tf { font-size:clamp(28px, 4vw, 44px); } .tprog { color:var(--fg2); margin:0 0 16px; font-size:15px; }
.lateststory { display:grid; gap:4px; padding:16px 18px; border-radius:16px; background:var(--card); border:1px solid var(--line);
  color:var(--fg); text-decoration:none; } .lateststory:hover { border-color:var(--glow); } .lateststory b { font-size:18px; }
.lateststory span:last-child { color:var(--glow); font-weight:700; font-size:14px; }
.trainlink { display:flex; flex-wrap:wrap; gap:10px 14px; align-items:center; margin:0 0 8px; } .trainlink span { color:var(--fg2); font-size:14px; }
#live-banner .rv { display:flex; flex-wrap:wrap; align-items:center; gap:10px 14px; margin:0 0 16px; padding:16px 18px; border-radius:16px;
  background:color-mix(in srgb, var(--accent) 14%, var(--card)); border:1px solid var(--accent); }
#live-banner .rv > div { flex:1 1 260px; display:grid; gap:2px; } #live-banner .rv small { color:var(--fg2); font-size:13.5px; }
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
.hometabs .tab:focus-visible { outline:2px solid var(--accent, #2a78d6); outline-offset:2px; }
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
  .panel[data-panel='training'] > .trainlink, .panel[data-panel='training'] > .slownote, .panel[data-panel='form'] > .slownote,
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

section h2 { font-size:13px; text-transform:uppercase; letter-spacing:.08em; color:var(--fg2); margin:34px 0 10px; font-weight:600; }
.cap { color:var(--muted); font-size:13px; margin:-4px 0 10px; }

#live-banner > a { display:flex; flex-wrap:wrap; align-items:center; gap:10px; margin:0 0 16px; padding:14px 18px; border-radius:14px;
  text-decoration:none; color:var(--fg); background:color-mix(in srgb, var(--accent) 16%, var(--card)); border:1px solid var(--accent); }
#live-banner > a span:last-child { margin-left:auto; color:var(--accent); font-weight:700; }
#live-banner .dot { width:10px; height:10px; border-radius:50%; background:var(--accent); animation:pulse-dot .8s infinite alternate; }

/* the latest game */
.hero { --glow:#3987e5; position:relative; overflow:hidden; display:grid; grid-template-columns:minmax(0, 1.35fr) minmax(0, 1fr);
  gap:28px; padding:30px 32px; border-radius:22px; border:1px solid var(--line);
  background:radial-gradient(120% 140% at 0% 0%, color-mix(in srgb, var(--glow) 34%, transparent) 0%, transparent 55%),
             radial-gradient(90% 120% at 100% 100%, color-mix(in srgb, var(--glow) 16%, transparent) 0%, transparent 60%), var(--card); }
.hero.won { --glow:#3fa95c; } .hero.lost { --glow:#e0703a; } .hero.draw { --glow:#8a8fa0; }
.hero.empty { grid-template-columns:1fr; }
.hero .eyebrow { margin:0 0 10px; color:var(--fg2); font-size:12.5px; text-transform:uppercase; letter-spacing:.08em; }
.hero h1 { font-size:clamp(30px, 4.4vw, 50px); line-height:1.05; margin:0 0 12px; letter-spacing:-.02em; }
.hero h1 .verdict { color:var(--glow); }
.hero .headline { font-size:clamp(19px, 2vw, 24px); font-weight:650; margin:0 0 6px; color:var(--fg); max-width:38ch; }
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
.hero.story-first { grid-template-columns:minmax(0, 1fr) minmax(0, 1.05fr); align-items:center; gap:34px; padding:28px 32px; }
.hstage { display:flex; justify-content:center; }
.hplay { position:relative; display:block; width:100%; max-width:440px; border-radius:14px; }
.hplay .brd svg { width:100%; height:auto; display:block; border-radius:12px; box-shadow:0 22px 50px -20px rgba(0,0,0,.7);
  transition:filter .2s, transform .2s; }
.hplay:hover .brd svg { filter:brightness(.8); transform:scale(1.01); }
.hplay .pbtn { position:absolute; inset:0; margin:auto; width:96px; height:96px; border-radius:50%; display:grid; place-items:center;
  font-size:40px; color:#fff; padding-left:8px; background:color-mix(in srgb, var(--glow) 88%, #000);
  box-shadow:0 10px 40px -6px var(--glow); animation:pulse 2.6s ease-in-out 1.4s infinite; transition:transform .2s; }
.hplay:hover .pbtn { transform:scale(1.08); }
.story-first h1 { margin-bottom:10px; } .story-first .headline { margin-bottom:22px; }
.btn.play.big { font-size:19px; padding:16px 30px; border-radius:14px; margin:0 0 14px; }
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
.chart { } .chartwrap { position:relative; background:var(--card); border:1px solid var(--line); border-radius:14px; padding:10px 8px 2px; }
svg.games { width:100%; height:clamp(120px, 22vh, 200px); display:block; }
svg.games line, svg.games polyline { vector-effect:non-scaling-stroke; } .games .ax { fill:var(--muted); font-size:11px; }
.games .grid { stroke:var(--line); } .games .base { stroke:var(--muted); }
.games .bar { fill:var(--s1); } .games .lost .bar { fill:var(--s2); } .games .draw .bar { fill:var(--bar-tt); }
.games .hit { fill:transparent; } .games .col:hover .bar { filter:brightness(1.25); }
.games .avg { fill:none; stroke:var(--fg); stroke-width:2; stroke-linejoin:round; opacity:.85; }
.tip { position:absolute; pointer-events:none; background:var(--bg); border:1px solid var(--line); border-radius:8px; padding:6px 9px;
  font-size:12.5px; max-width:280px; box-shadow:0 8px 20px -10px rgba(0,0,0,.5); }
.legend { display:flex; flex-wrap:wrap; gap:14px; font-size:12.5px; color:var(--fg2); margin:8px 2px 0; align-items:center; }
.legend .sw { display:inline-block; width:11px; height:11px; border-radius:3px; margin-right:5px; vertical-align:-1px; }
.sw.won { background:var(--s1); } .sw.lost { background:var(--s2); } .sw.draw { background:var(--bar-tt); }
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
  // Home page tabs: one section at a time; the address remembers which (#games...).
  const tabs = [...document.querySelectorAll('.hometabs .tab')], panels = [...document.querySelectorAll('.panel')];
  const open = (k, push) => {
    k = { story: 'home', practice: 'training', patterns: 'training' }[k] || k;  // the old tab names still open
    if (!tabs.some(t => t.dataset.tab === k)) k = 'home';
    tabs.forEach(t => t.setAttribute('aria-selected', String(t.dataset.tab === k)));
    panels.forEach(p => { p.hidden = p.dataset.panel !== k; });
    if (push) history.replaceState(null, '', k === 'home' ? location.pathname : '#' + k);
  };
  tabs.forEach(t => t.addEventListener('click', () => open(t.dataset.tab, true)));
  document.querySelector('.hometabs')?.addEventListener('keydown', (e) => {
    const i = tabs.findIndex(t => t.getAttribute('aria-selected') === 'true');
    const j = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : null;
    if (j === null || !tabs[(j + tabs.length) % tabs.length]) return;
    const t = tabs[(j + tabs.length) % tabs.length]; t.focus(); open(t.dataset.tab, true);
  });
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
  document.querySelectorAll('[data-open-tab]').forEach(a => a.addEventListener('click', (e) => {
    e.preventDefault(); open(a.dataset.openTab, true); scrollTo(0, 0);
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
    fetch(`/api/u/${u}/active`, { cache: 'no-store' }).then((r) => r.json()).then(({ active }) => {
      if (!active || !active.length) return;
      const a = active[0], f = a.facts || {};
      const esc = (x) => String(x).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
      const st = a.state === 'queued' ? 'Waiting for a server' : 'Being reviewed now';
      banner.innerHTML = `<div class="rv"><span class="dot"></span><div><b>Your game${f.opp ? ' vs ' + esc(f.opp) : ''} is being reviewed.</b>`
        + `<small>${st}. Your Game Story opens here when it's ready.</small></div>`
        + `<a class="u-btn go" href="/live?u=${u}&g=${a.game_id}">Watch it come together</a>`
        + `<a class="u-btn" href="/puzzles/">A master puzzle while you wait</a></div>`;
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

JS += donate.JS + noticed.JS
