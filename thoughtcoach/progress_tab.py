"""The Progress tab: am I getting better at how I think? (redesign phase 6)

From your rapid and slower games only, in this order: the four questions, each as your last few games against the
ones before (questions); where your recent games sit on the style map (style_trail); and milestones, only the ones
that are true (milestones). The current focus leads the tab and is drawn by home.py, which owns the focus wording.
(progress.py is something else: the "reviewing move 12 of 40" messages while a game is being reviewed.)

Every figure says how many positions it rests on and how sure the change is. A change is coloured only when the
evidence supports it; under ui.MIN_LIMITED positions on either side nothing is claimed.
"""

from __future__ import annotations

import calendar
import html
import re

from . import bayes, depth, habits, style, ui
from .fmt import game_url

RECENT = 5  # the last few games, against the ones before
STREAK = 3  # games in a row before a streak is worth saying
SHOWN = 0.9  # share of moves with an arrow or words for a game to count towards the recording streak
GAMES_MARKS = (5, 10, 25, 50, 100, 250)
X_MAX = 0.8  # the map's wide axis runs 0-80%, as in the game story
STYLE_COLOR = {"sv": "#20c997", "cr": "#fd7e14", "gu": "#339af0", "hu": "#e64980"}


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' * (n != 1)}"


# ---------------------------------------------------------------- the four questions


def _stopped(g) -> tuple[int, int]:
    k, n = habits._unstopped(g)
    return n - k, n


# key: (the question, what is counted, how to count it in one game). More is better for all four.
QUESTIONS = {  # in the order shown: the two that most often move a game first
    "q3": ("What does my opponent want?", "real threats your move stopped", _stopped),
    "q4": ("What are my candidate moves?", "positions with the best move among the moves you recorded",
           habits.MEASURE["candidates"][1]),
    "q1": ("Where are the weaknesses?", "weaknesses you pointed at", habits.MEASURE["q1"][1]),
    "q2": ("Which piece is doing least?", "least active pieces you named or brought into play", habits.MEASURE["q2"][1]),
}


def _sum(pairs) -> tuple[int, int]:
    pairs = list(pairs)
    return sum(k for k, _ in pairs), sum(n for _, n in pairs)


def change(p: float | None, limited: bool = False) -> tuple[str, str, str]:
    """(ui tone, badge, sentence) for the chance p that a rate really went up. With limited evidence the badge
    stops at a trend: a few positions can't carry "improving"."""
    if p is None:
        return "neutral", "Not enough yet", ""
    odds = bayes.odds(max(p, 1 - p))
    if p >= bayes.LIKELY:
        if limited:
            return "good", "▲ Promising trend", f"Up, on few positions so far: {odds} that it's a real change."
        if p >= bayes.VERY:
            return "good", "▲ Improving", "The evidence for a real change is strong so far."
        return "good", "▲ Improving", f"Probably a real change: {odds}."
    if p >= 0.6:
        return "good", "▲ Promising trend", f"Heading up, but not sure yet: {odds} that it's real."
    if p > 0.4:
        return "neutral", "± No clear change", "No real difference: it could go either way."
    if p > 1 - bayes.LIKELY or limited:
        return "caution", "▼ Recent decline", f"Slightly down, but that could still be luck: {odds} that it's real."
    return "bad", "▼ Recent decline", f"Down, and probably not luck: {odds} that it's a real change."


def question_trends(games: list[dict]) -> list[dict]:
    """One entry per question: your last RECENT games against the games before, the chance the rate really rose
    (sceptical prior, as for a focus) and the rate over a rolling RECENT games, oldest first."""
    out = []
    for key, (title, label, count) in QUESTIONS.items():
        per = [count(g) for g in games]
        (ka, na), (kb, nb) = _sum(per[-RECENT:]), _sum(per[:-RECENT])
        rolling = []
        for i in range(len(per)):
            k, n = _sum(per[max(0, i - RECENT + 1): i + 1])
            rolling.append(k / n if n >= 4 else None)
        enough = min(na, nb) >= ui.MIN_LIMITED
        p = (bayes.prob_greater_prior(ka, na, kb, nb, bayes.sceptic((ka + kb) / (na + nb))) if enough else None)
        if p is not None and (ka * nb == kb * na or (p > 0.5) != (ka * nb > kb * na)):
            p = 0.5  # never claim a direction the counts themselves don't show (the same rate on both sides is no change)
        out.append({"key": key, "title": title, "label": label, "recent": (ka, na), "before": (kb, nb), "p": p,
                    "limited": min(na, nb) < ui.MIN_STRONG, "games": len(per[-RECENT:]), "rolling": rolling})
    return out


def _question_card(t: dict) -> str:
    (ka, na), (kb, nb) = t["recent"], t["before"]
    tone, badge, words = change(t["p"], t["limited"])
    last = f"your last {_plural(t['games'], 'game')}"
    if t["p"] is None:
        have = f"{ka} of {na} in {last}" if na else f"none came up in {last}"
        body = (f"<p class='pqv off'>{ka} of {na}</p>" if na else "<p class='pqv off'>–</p>")
        why = ("no earlier games to compare with yet" if not nb and na >= ui.MIN_LIMITED else
               f"it takes {ui.MIN_LIMITED} in {last} and {ui.MIN_LIMITED} before to show a trend")
        need = ui.MIN_LIMITED
        meter = (f"<div class='pqm' role='img' aria-label='{min(na, need)} of the {need} positions a trend needs'>"
                 f"<i style='width:{min(1.0, na / need):.0%}'></i></div><p class='pqd'>{min(na, need)} of {need} positions for a trend</p>")
        body = body.replace("</p>", f"<span class='u-trend neutral'>{badge}</span></p>", 1).replace("<p class='pqv off'>", "<p class='pqv off'><b>").replace("<span class='u-trend", "</b><span class='u-trend", 1)
        return (f"<div class='pq wait'><p class='pqt'><span>{_e(t['title'])}</span></p>"
                f"{body}{meter}<p class='pqs'>{_e(t['label'].capitalize())}: {have}; {why}.</p></div>")
    spark = ui.spark(t["rolling"], tone, w=280, h=72, label=f"{t['label']}, rate over a rolling {RECENT} games")
    diff = round(ka / na * 100) - round(kb / nb * 100)  # the two figures as shown, so the sum on the card adds up
    moved = "no change" if diff == 0 else f"{'+' if diff > 0 else '−'}{abs(diff)} point{'s' * (abs(diff) != 1)}"
    more = ui.disclose(f"{ka} of {na} positions in {last} · view evidence", f"<p>{_e(t['label'].capitalize())}: {ka} of {na} in {last}, {kb} of {nb} in the games before. "
                                         f"The line is the rate over a rolling {RECENT} games.</p>"
                       + ui.evidence(min(na, nb), f'positions in {last}' if na <= nb else 'positions in the games before'))
    return (f"<div class='pq'><p class='pqt'><span>{_e(t['title'])}</span></p>"
            f"<p class='pqv'><b>{ka / na:.0%}</b><span class='u-trend {tone}'>{badge}</span></p><p class='pqd'>Previously {kb / nb:.0%} · {moved}</p>{spark}"
            f"<p class='pqs'>{_e(words)}</p>{more}</div>")


def depth_trend(games: list[dict]) -> str:
    """Depth of your lines over your games: the share of your candidates you took a move further, as the four questions are shown."""
    if len(games) < 2:
        return ""
    per = [depth.counts(g["report"]) for g in games]
    if not sum(n for _, n in per):
        return ""
    (ka, na), (kb, nb) = _sum(per[-RECENT:]), _sum(per[:-RECENT])
    rolling = []
    for i in range(len(per)):
        k, n = _sum(per[max(0, i - RECENT + 1): i + 1])
        rolling.append(k / n if n >= 4 else None)
    enough = min(na, nb) >= ui.MIN_LIMITED
    p = bayes.prob_greater_prior(ka, na, kb, nb, bayes.sceptic((ka + kb) / (na + nb))) if enough else None
    if p is not None and (ka * nb == kb * na or (p > 0.5) != (ka * nb > kb * na)):
        p = 0.5
    t = {"key": "follow", "title": "How far do I take my lines?", "label": "candidates you took a move further", "recent": (ka, na),
         "before": (kb, nb), "p": p, "limited": min(na, nb) < ui.MIN_STRONG, "games": len(per[-RECENT:]), "rolling": rolling}
    card = _question_card(t).replace("u-trend good", "u-trend neutral").replace("u-trend bad", "u-trend neutral").replace("u-trend caution", "u-trend neutral")
    card = card.replace("▲ Improving", "▲ Deeper lately").replace("▲ Promising trend", "▲ Deeper lately").replace("▼ Recent decline", "▼ Shorter lately")
    return ("<section class='pdepth'><h2>Depth of your lines</h2><p class='cap'>Of the candidates you record, the share you take a move "
            "further: their reply, or your next move. Only legal lines count. This describes how you search; in the masters' games "
            f"deeper lines did not go wrong less often, so more is not better by itself.</p><div class='pqgrid one'>{card}"
            f"{_depth_beside(per)}</div></section>")


def _depth_beside(per: list[tuple[int, int]]) -> str:
    """Beside the trend: where all your games together sit on strong players' range, and each game as a bar over that range."""
    k, n = _sum(per)
    you, (lo, hi) = k / n, depth.MASTER_RANGE
    where = ("inside the range most strong players sit in" if lo <= you <= hi else
             "past the deep end of strong players' usual range" if you > hi else "short of strong players' usual range")
    strip = (f"<div class='dstrip' role='img' aria-label='You {you:.0%}; strong players average {depth.CENTRE:.0%}, between {lo:.0%} and {hi:.0%}'>"
             f"<i class='band' style='left:{lo:.0%};width:{hi - lo:.0%}'></i><i class='avg' style='left:{depth.CENTRE:.0%}'></i>"
             f"<i class='you' style='left:{min(max(you, 0.02), 0.98):.1%}'></i></div>"
             "<p class='dends'><span>Surface: one move at a time</span><span>Deep: lines taken further</span></p>")
    bars = "".join(
        (f"<i style='height:{max(kk / nn, 0.02):.0%}' title='Game {i + 1}: {kk} of {nn} candidates taken further ({kk / nn:.0%})'></i>" if nn >= 4
         else f"<i class='none' title='Game {i + 1}: too few candidates recorded'></i>") for i, (kk, nn) in enumerate(per))
    return ("<div class='pq dside'><p class='pqt'><span>Next to strong players</span></p>"
            f"<p class='dyou'><b>{you:.0%}</b> across all your games, {where}.</p>{strip}"
            f"<p class='dkey'><span class='k-you'>You</span><span class='k-band'>Most strong players, {lo:.0%} to {hi:.0%}</span>"
            f"<span class='k-avg'>Their average, {depth.CENTRE:.0%}</span></p>"
            f"<p class='pqt dsub'><span>Game by game</span><small>oldest to newest · taller is deeper, not better</small></p>"
            f"<div class='dplot'><i class='band' style='bottom:{lo:.0%};height:{hi - lo:.0%}'></i><i class='avg' style='bottom:{depth.CENTRE:.0%}'></i>"
            f"<span class='yl' style='bottom:100%'>100%</span><span class='yl' style='bottom:{depth.CENTRE:.0%}'>{depth.CENTRE:.0%}</span><span class='yl' style='bottom:0'>0%</span>"
            f"<div class='dbars'>{bars}</div></div>"
            "<p class='pqs'>Everyone goes deeper on a long think than a quick move, so a game of hard positions reads deeper. "
            "Your review shows the longest line at each decision.</p></div>")


def questions(games: list[dict]) -> str:
    if len(games) < 2:
        return ""
    trends = question_trends(games)
    n = len(games)
    recent = min(RECENT, n)
    cap = (f"Your last {_plural(recent, 'game')} against the {n - recent} before. The line is the rate over a rolling "
           f"{RECENT} games." if n > RECENT else
           f"A trend needs more than {RECENT} rapid games: you have {n}. Until then, the counts so far.")
    return (f"<section class='pquestions'><h2>The four questions</h2><p class='cap'>{cap}</p>"
            f"<div class='pqgrid'>{''.join(_question_card(t) for t in trends)}</div></section>")


def moved(trends: list[dict]) -> dict | None:
    """The one question whose change is best supported (up or down), or None when nothing moved clearly."""
    clear = [t for t in trends if t["p"] is not None and (t["p"] >= bayes.LIKELY or t["p"] <= 1 - bayes.LIKELY)]
    return max(clear, key=lambda t: abs(t["p"] - 0.5), default=None)


def played_ms(g: dict) -> int | None:
    """When a game was played, as epoch milliseconds (UTC), from "2026.11.17 20:43:21" or just the date."""
    m = re.match(r"(\d{4})\D(\d\d)\D(\d\d)(?:\D+(\d\d):(\d\d):(\d\d))?", str(g.get("played") or ""))
    if not m:
        return None
    try:
        return calendar.timegm(tuple(int(x or 0) for x in m.groups())) * 1000
    except (ValueError, OverflowError):
        return None


def visit_games(games: list[dict]) -> list[dict]:
    """What the "since your last visit" panel counts in the browser: per game, when it was played and how many of
    its moves have an arrow or words."""
    out = []
    for g in games:
        t = played_ms(g)
        if t is not None:
            k, n = habits._shown(g)
            out.append({"t": t, "k": k, "n": n})
    return out


# ---------------------------------------------------------------- the style map over time


def _xy(breadth: float, their_first: float) -> tuple[float, float]:
    """Map position in %, centred on the masters' average with each side on its own scale (as in the game story)."""
    bc, tc = style.CENTRE["breadth"], style.CENTRE["their_first"]
    b, t = min(max(breadth, 0), X_MAX), min(max(their_first, 0), 1)
    x = b / bc * 50 if b <= bc else 50 + (b - bc) / (X_MAX - bc) * 50
    y = 50 - (t - tc) / (1 - tc) * 50 if t >= tc else 50 + (tc - t) / tc * 50
    return x, y


def _shift(games: list[dict], ids: list[str]) -> list[str]:
    """Has either axis really moved? The last RECENT games on the map against the ones before, as pooled counts."""
    on_map = [style.counts(g["report"]) for g in games if g["id"] in ids]
    if len(on_map) <= RECENT:
        return []
    out = []
    words = {"breadth": ("looking wider", "looking narrower", "4+ arrows drawn on"),
             "their_first": ("starting with their idea more often", "starting with your own moves more often",
                             "their idea recorded first on")}
    for ax, (up, down, what) in words.items():
        (ka, na), (kb, nb) = _sum(c[ax] for c in on_map[-RECENT:]), _sum(c[ax] for c in on_map[:-RECENT])
        if min(na, nb) < ui.MIN_LIMITED:
            continue
        p = bayes.prob_greater_prior(ka, na, kb, nb, bayes.sceptic((ka + kb) / (na + nb)))
        if p >= bayes.LIKELY or p <= 1 - bayes.LIKELY:
            counted = (f"{ka / na:.0%} of your looks started with their idea over {na} decisions in your last {RECENT} games, "
                       f"{kb / nb:.0%} over {nb} before" if ax == "their_first" else  # (every pass counts: a share of looks)
                       f"{what} {ka} of {na} decisions ({ka / na:.0%}) in your last {RECENT} games, {kb} of {nb} ({kb / nb:.0%}) before")
            out.append(f"Lately you've been {up if p >= bayes.LIKELY else down}: {counted}. "
                       f"{bayes.odds(max(p, 1 - p)).capitalize()} that it's a real shift.")
    return out


# Labels are written on the map wherever they touch nothing, and named in the key under it only when they would.
# Sizes are shares of the map, as wide as they get on a phone (they are smaller on a wide screen).
LABEL_H = 8.0
LABEL_W = {"latest": 13.0, "usual": 21.0}
TOUCH = 1.0  # two labels may come this close
DOT_PAD = (3.5, 5.5)   # room kept around a game's dot, across and down
RING_PAD = (6.5, 10.5)  # and around the your-usual ring


def _crosses(r: tuple, a: tuple, b: tuple) -> bool:
    """Does the line from a to b pass through rectangle r (Liang-Barsky)."""
    (ax, ay), (bx, by), t0, t1 = a, b, 0.0, 1.0
    for pp, q in ((ax - bx, ax - r[0]), (bx - ax, r[2] - ax), (ay - by, ay - r[1]), (by - ay, r[3] - ay)):
        if pp == 0:
            if q < 0:
                return False
        else:
            t = q / pp
            if pp < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
    return t0 <= t1


def _clear(r: tuple, pts: list[tuple], ring: list[tuple], taken: list[tuple]) -> bool:
    """Whether rectangle r (in % of the map) is free of games, the lines between them, the ring, the map's own
    corner names and axis labels, and anything already placed."""
    if r[0] < 1 or r[2] > 99 or r[1] < 12 or r[3] > 88:
        return False  # the corner names and the two axis labels live in the top and bottom strips
    near = lambda q, pad: r[0] - pad[0] < q[0] < r[2] + pad[0] and r[1] - pad[1] < q[1] < r[3] + pad[1]
    if any(near(q, DOT_PAD) for q in pts) or any(near(q, RING_PAD) for q in ring):
        return False
    if any(_crosses(r, a, b) for a, b in zip(pts, pts[1:])):
        return False
    return not any(r[0] + TOUCH < t[2] and t[0] + TOUCH < r[2] and r[1] + TOUCH < t[3] and t[1] + TOUCH < r[3] for t in taken)


def _beside(at: tuple, w: float, pad: tuple, order: str) -> list[tuple]:
    """The places a label can go beside a point, as (side, rectangle): below, top, right, left in `order`, then the
    four corners."""
    x, y = at
    dx, dy = pad[0] * 0.7, pad[1] * 0.7
    spots = {"b": (x - w / 2, y + pad[1], x + w / 2, y + pad[1] + LABEL_H),
             "t": (x - w / 2, y - pad[1] - LABEL_H, x + w / 2, y - pad[1]),
             "r": (x + pad[0], y - LABEL_H / 2, x + pad[0] + w, y + LABEL_H / 2),
             "l": (x - pad[0] - w, y - LABEL_H / 2, x - pad[0], y + LABEL_H / 2),
             "br": (x + dx, y + dy, x + dx + w, y + dy + LABEL_H), "bl": (x - dx - w, y + dy, x - dx, y + dy + LABEL_H),
             "tr": (x + dx, y - dy - LABEL_H, x + dx + w, y - dy), "tl": (x - dx - w, y - dy - LABEL_H, x - dx, y - dy)}
    return [(k, spots[k]) for k in list(order) + ["br", "bl", "tr", "tl"]]


def _place(pts: list[tuple], ring: list[tuple], box: tuple) -> dict:
    """Where the two labels of yours go: {"latest": side, "usual": side}; one with no free place is left out, and
    the key under the map names it instead."""
    x0, y0, x1, y1 = box
    out, taken = {}, [box]  # "Masters" is always written in the middle of its box, so the other labels stay off it
    last, rest = pts[-1], pts[:-1]
    for side, r in _beside(last, LABEL_W["latest"], DOT_PAD, "btrl"):
        if _clear(r, rest, ring, taken):
            out["latest"] = side
            taken.append(r)
            break
    if ring:
        for side, r in _beside(ring[0], LABEL_W["usual"], RING_PAD, "tbrl"):
            if _clear(r, pts, [], taken):
                out["usual"] = side
                break
    return out


def style_trail(games: list[dict], rows: list[dict] | None = None) -> str:
    """Your recent games on the style map, oldest faint, latest marked, your usual as a ring. Nothing until two
    games have enough recorded decisions on both axes."""
    trail = style.trail(games)
    if len(trail) < 2:
        return ""
    prof = style.profile(games)
    by_row = {r["id"]: r for r in rows or []}
    by_key = {v[1]: v[0] for v in style.STYLES.values()}
    cx, cy = _xy(style.CENTRE["breadth"], style.CENTRE["their_first"])
    quads = "".join(f"<span class='pmq {key}' style='--qc:{STYLE_COLOR[key]}' data-style-tip='{key}' tabindex='0' role='button' "
                    f"aria-label='{by_key[key]}: what this style means'>{by_key[key]}</span>" for key in ("gu", "sv", "hu", "cr"))
    mr = style.MASTER_RANGE
    (mx0, my1), (mx1, my0) = _xy(mr["breadth"][0], mr["their_first"][0]), _xy(mr["breadth"][1], mr["their_first"][1])
    pts = [_xy(t["breadth"], t["their_first"]) for t in trail]
    line = ("<svg viewBox='0 0 100 100' preserveAspectRatio='none' aria-hidden='true'>"
            + "".join(f"<line x1='{a[0]:.1f}' y1='{a[1]:.1f}' x2='{b[0]:.1f}' y2='{b[1]:.1f}' style='stroke-opacity:{0.25 + 0.65 * (i + 1) / max(1, len(pts) - 1):.2f}'/>"
                      for i, (a, b) in enumerate(zip(pts, pts[1:]))) + "</svg>")
    dots = []
    for i, (t, (x, y)) in enumerate(zip(trail, pts)):
        r = by_row.get(t["id"]) or {}
        tip = " · ".join(str(v) for v in (r.get("date"), f"vs {r['opp']}" if r.get("opp") else None) if v) or "Game"
        if t.get("games", 1) > 1:  # several games with little recorded in each, placed together
            tip = f"{t['games']} games together" + (f", up to {r['date']}" if r.get("date") else "")
        latest = i == len(trail) - 1
        dots.append(f"<a class='pmd{' latest @LATEST@' if latest else ''}' href='{_e(game_url(t['id']))}' title='{_e(tip)}' "
                    f"aria-label='{_e(tip)}' style='left:{x:.1f}%;top:{y:.1f}%;opacity:{0.35 + 0.65 * (i + 1) / len(trail):.2f}'></a>")
    usual, name = "", None
    settled = all(prof[ax].get("label") for ax in style.AXES)
    if all(prof[ax]["n"] for ax in style.AXES):
        ux, uy = _xy(prof["breadth"]["mean"], prof["their_first"]["mean"])
        usual = f"<i class='pmu' style='left:{ux:.1f}%;top:{uy:.1f}%' title='Your usual'></i>"
        name = style.corner(prof["breadth"]["mean"], prof["their_first"]["mean"])
    # "Masters" is written on the map only where it touches nothing: no game, no line between games, no ring
    ring = [(ux, uy)] if usual else []
    put = _place(pts, ring, (mx0, my0, mx1, my1))
    dots[-1] = dots[-1].replace(" @LATEST@", f" lb-{put['latest']}" if put.get("latest") else "")
    if usual and put.get("usual"):
        usual = usual.replace("class='pmu'", f"class='pmu lb-{put['usual']}'")
    band = (f"<i class='pmband' style='left:{mx0:.1f}%;top:{my0:.1f}%;width:{mx1 - mx0:.1f}%;height:{my1 - my0:.1f}%' "
            f"title='Where masters sit, pooled'></i>")
    # the same box again on top of everything: it dims whatever lies inside it, so the word stays readable
    veil = f"<i class='pmveil' style='left:{mx0:.1f}%;top:{my0:.1f}%;width:{mx1 - mx0:.1f}%;height:{my1 - my0:.1f}%'><span>Masters</span></i>"
    last = trail[-1]
    now = style.corner(last["breadth"], last["their_first"])
    ids = [i for t in trail for i in t.get("ids") or [t["id"]]]
    pooled = any(t.get("games", 1) > 1 for t in trail)
    latest_words = f"latest {last['games']} games" if last.get("games", 1) > 1 else "latest game"
    if name and settled:
        same = now[0] == name[0]
        head = (f"Your usual: <b style='color:{STYLE_COLOR[name[1]]}'>{name[0]}</b>. Your {latest_words}: "
                + ("the same." if same else f"<b style='color:{STYLE_COLOR[now[1]]}'>{now[0]}</b>."))
    else:
        head = (f"Your {latest_words}: <b style='color:{STYLE_COLOR[now[1]]}'>{now[0]}</b>. Your usual isn't settled yet"
                f" (it takes {style.MIN_MOVES} recorded decisions over {style.MIN_GAMES} games).")
    shift = _shift(games, ids) or ["No clear shift between your recent games and the ones before."
                                                        if len(trail) > RECENT else ""]
    n = sum(style.counts(g["report"])["breadth"][1] for g in games if g["id"] in set(ids))
    usual_key = "<span><i class='k usual'></i>your usual</span>" if usual and not put.get("usual") else ""
    latest_key = "" if put.get("latest") else f"<span><i class='k latest'></i>{latest_words}</span>"
    return (f"<section class='pmapw'><h2>Your style map over time <small>beta</small></h2>"
            f"<div class='pmap' style='--cx:{cx:.1f}%;--cy:{cy:.1f}%' role='img' aria-label='Your last {len(ids)} games on the thinking-style map'>"
            f"{quads}<i class='pml v' style='left:{cx:.1f}%'></i><i class='pml h' style='top:{cy:.1f}%'></i>{band}{line}{usual}{''.join(dots)}{veil}</div>"
            f"<p class='pmaxis'><span>&larr; Focused</span><span class='t'>how wide you look</span><span>Explorer &rarr;</span></p>"
            f"<p class='pmkey'>{latest_key}<span><i class='k'></i>earlier games, oldest faintest</span>"
            f"{usual_key}</p>"
            f"<p class='pms'>{head} {' '.join(_e(s) for s in shift if s)}</p>"
            f"<p class='pms muted'><span class='ax'>Up is their idea first, down is your own moves first. </span>Moving on this map is a change, "
            f"not an improvement: no corner is better."
            + (" A dot can be several games: games with few recorded decisions are placed together." if pooled else "") + "</p>"
            f"{ui.evidence(n, f'recorded decisions in {len(ids)} games')}</section>")


# ---------------------------------------------------------------- streaks and milestones


# ---------------------------------------------------------------- the thinking fingerprint
# Each measure that held up in the research as one strip, centred on the masters' average like the style map: the
# two poles, where most masters sit, and you with the likely range. (key, title, what is counted, low pole, high
# pole, what the low pole means, what the high pole means.) Behaviour, not ability: neither end is better.
FINGERPRINT = [
    ("follow", "How far you take a line", "the share of your recorded candidates that you took a move further: their reply, or your next move",
     "Intuitive", "Calculating",
     "You mostly judge a candidate by its first move: the line isn't taken further in your recorded thinking. Fast and natural; the reply that refutes it can go unseen.",
     "You take your candidates further: their reply, then your next move. Players who record more candidates tend to do this more, so it goes with how wide you look."),
    ("breadth", "How wide you look", "the share of your decisions with 4 or more arrows drawn, your moves and theirs together",
     "Focused", "Explorer",
     "On most decisions you draw up to three arrows, your moves and theirs, and choose. It saves time; the cost can be a better move you never drew.",
     "You often draw four or more arrows, your moves and theirs, before choosing. More options get seen; it costs clock time."),
    ("their_first", "What you look at first", "how often a look started with your opponent's idea, not a move of your own (each time you clear the board and draw again is one look)",
     "Your move first", "Their idea first",
     "Your looks usually start with your own ideas. Their reply gets checked afterwards, or not at all.",
     "Your looks often start with what your opponent wants, more often than most masters' do."),
    ("tempo", "How fast you decide", "the share of your decisions made in under 10 seconds, outside time trouble",
     "Deliberate", "Quick",
     "Few of your moves are played quickly: you take time over most decisions. More gets checked; the clock pays for it.",
     "Many of your moves are played within a few seconds. It keeps your clock healthy; a hard position can go by without a real look."),
    # shown the other way round from how it is counted (style.plans_profile counts the strategic share), so the concrete
    # end sits on the right like Lines and deeper lines do
    ("plans", "What you point at", "the share of what you record that is a specific move, not a square, a piece's route or a badly placed piece",
     "Plans", "Moves",
     "Much of what you record is a square, a route or a piece to improve, not one move. It keeps the plan in view; the exact move still has to be checked.",
     "Most of what you record is a specific move: yours, or your opponent's. Concrete and checkable; the plan behind the moves can go unsaid."),
    ("talk", "How you talk it through", "the share of your spoken sentences that are lines, of lines and verdicts together",
     "Verdicts", "Lines",
     "When you talk, it is mostly verdicts: “this looks better for me”. Quick to say; it can skip the concrete line.",
     "When you talk, it is mostly lines: “if he takes, I take, then…”. Concrete; it can lose the bigger picture."),
]
FP_JS = ("<script>(()=>{const s=document.currentScript.parentElement,I=s.querySelector('.fpinfo');let pin=null;"
         "const show=k=>{I.querySelectorAll('.fpx').forEach(e=>e.hidden=k?e.dataset.k!==k:!e.classList.contains('fpdef'));"
         "s.querySelectorAll('.fpw').forEach(b=>b.classList.toggle('on',b.dataset.k===k));};"
         "s.querySelectorAll('.fpw').forEach(b=>{b.addEventListener('mouseenter',()=>show(b.dataset.k));"
         "b.addEventListener('focus',()=>show(b.dataset.k));"
         "b.addEventListener('click',()=>{pin=pin===b.dataset.k?null:b.dataset.k;show(pin);});});"
         "s.querySelector('.fprows').addEventListener('mouseleave',()=>show(pin));})();</script>")


def _fp_x(v: float, c: float, top: float) -> float:
    """Across a strip: the masters' average sits in the middle, and each side has its own scale."""
    v = min(max(v, 0), top)
    return v / c * 50 if v <= c else 50 + (v - c) / (top - c) * 50


def fingerprint(games: list[dict]) -> str:
    """Your thinking fingerprint: one strip per measure you have enough rapid games for (nothing without any). The
    words at the ends explain themselves on hover, focus or tap."""
    prof, talk, plans = style.profile(games), style.talk_profile(games), style.plans_profile(games)
    rows, info, names = [], [], {}
    for key, title, counted, lo_w, hi_w, lo_t, hi_t in FINGERPRINT:
        p = talk if key == "talk" else plans if key == "plans" else prof.get(key)
        need = style.MIN_SENTENCES if key == "talk" else style.MIN_MOVES
        if not p or p["n"] < need or p["games"] < style.MIN_GAMES:
            continue
        c = (style.TALK_CENTRE if key == "talk" else p["centre"] if key == "plans" else depth.CENTRE if key == "follow"
             else style.TEMPO_CENTRE if key == "tempo" else style.CENTRE[key])
        top = 0.8 if key in ("breadth", "follow", "tempo", "plans") else 1.0
        band = p["band"] if key == "plans" else depth.MASTER_RANGE if key == "follow" else style.TEMPO_RANGE if key == "tempo" else style.MASTER_RANGE.get(key)
        if key == "plans":  # arrows and words are counted apart: say which this strip rests on, and each one's own figure
            ps = p["parts"]
            counted = (counted + {"both": f". Your arrows ({1 - ps['arrow']:.0%}; masters about {1 - style.PLAN_CENTRE['arrow']:.0%}) and your words "
                                          f"({1 - ps['voice']:.0%}; masters about {1 - style.PLAN_CENTRE['voice']:.0%}) are counted apart and averaged, because "
                                          "speech names squares far more than arrows do" if p["basis"] == "both" else "",
                                  "arrow": ", in your arrows only (too few spoken ideas to count)",
                                  "voice": ", in what you say only (too few arrows to count)"}[p["basis"]])
        names[key] = p.get("label")
        flip = key == "plans"
        x = (lambda v: 100 - _fp_x(v, c, top)) if flip else (lambda v: _fp_x(v, c, top))  # noqa: E731
        mine_pct, c_pct = round(p["mean"] * 100), round(c * 100)
        if flip:
            mine_pct, c_pct = 100 - mine_pct, 100 - c_pct
        band_html = ""
        if band:
            b0, b1 = sorted((x(band[0]), x(band[1])))
            band_html = f"<i class='fpm' style='left:{b0:.1f}%;width:{b1 - b0:.1f}%'></i>"
        i0, i1 = sorted((x(p["lo"]), x(p["hi"])))
        rows.append(
            f"<div class='fpr'><p class='fpt'>{_e(title)}</p>"
            f"<div class='fpp'><button type='button' class='fpw' data-k='{key}-lo'>{_e(lo_w)}</button>"
            f"<button type='button' class='fpw' data-k='{key}-hi'>{_e(hi_w)}</button></div>"
            f"<div class='fpb' role='img' aria-label='{_e(title)}: you {mine_pct}%, masters average {c_pct}%'>{band_html}"
            f"<i class='fpi' style='left:{i0:.1f}%;width:{max(1.0, i1 - i0):.1f}%'></i>"
            f"<i class='fpd{' r' if x(p['mean']) > 80 else ''}' style='left:{x(p['mean']):.1f}%'><span>You {mine_pct}%</span></i></div></div>")
        for side, word, text in (("lo", lo_w, lo_t), ("hi", hi_w, hi_t)):
            you = " · you" if {"Calculator": "Lines", "Judge": "Verdicts"}.get(p.get("label"), p.get("label")) == word else ""  # the talk strip's own words
            info.append(f"<p class='fpx' data-k='{key}-{side}' hidden><b>{_e(word)}{you}</b>{_e(text)} "
                        f"<small>Measured as {_e(counted)}: yours is {mine_pct}% over {p['games']} games; "
                        f"the masters' average is {c_pct}%.</small></p>")
    if not rows:
        return ""
    both = names.get("breadth") and names.get("their_first")
    corner = style.corner(prof["breadth"]["mean"], prof["their_first"]["mean"])[0] if both else None
    tail = {"Calculator": " who talks in lines", "Judge": " who talks in verdicts"}.get(names.get("talk") or "", "")
    head = f"{corner}{tail}" if corner else "Your thinking, next to the masters’"
    return (f"<section class='pfp'><p class='peyebrow'>Your thinking fingerprint · beta</p><h2>{_e(head)}</h2>"
            f"<div class='fprows'><i class='fpc' aria-hidden='true'><span>masters’ average</span></i>{''.join(rows)}</div>"
            "<div class='fpinfo' aria-live='polite'><p class='fpx fpdef'>Hover or tap a word to see what it means. The dot is "
            "you, with the likely range; the grey band is where most masters sit. Neither end of a strip is better.</p>"
            f"{''.join(info)}</div>{FP_JS}</section>")


def _run(flags: list[bool]) -> int:
    """How many of the latest games in a row hold."""
    n = 0
    for f in reversed(flags):
        if not f:
            break
        n += 1
    return n


def milestones(games: list[dict], rows: list[dict] | None = None, focus_items: list[dict] | None = None) -> list[dict]:
    """Only what is true right now: [{"kind": "streak" | "done", "text", "sub"}], streaks first."""
    out = []
    shown = [habits._shown(g) for g in games]
    run = _run([n > 0 and k / n >= SHOWN for k, n in shown])
    if run >= STREAK:
        k, n = _sum(shown[-run:])
        out.append({"kind": "streak", "text": f"{run} games in a row with an arrow or words on at least 9 of every 10 moves",
                    "sub": f"{k} of {n} moves with recorded thinking in those games"})
    threats = [habits._unstopped(g) for g in games]
    faced = [(k, n) for k, n in threats if n]  # games with no real threat neither keep nor break the run
    run = _run([k == 0 for k, _ in faced])
    if run >= STREAK:
        out.append({"kind": "streak", "text": f"{run} games in a row with every real threat stopped",
                    "sub": f"{_sum(faced[-run:])[1]} threats faced in those games, outside time trouble"})
    for e in focus_items or []:
        if e.get("p") is not None and e["p"] >= bayes.LIKELY and e["games"] >= habits.MIN_GAMES:
            (kb, nb), (ka, na) = e["before"], e["since"]
            out.append({"kind": "done", "text": f"Improving since you took it on: {e['title']}",
                        "sub": f"{e['label'].capitalize()}: {kb} of {nb} before, {ka} of {na} since. "
                               f"{bayes.odds(e['p']).capitalize()} that it's a real change"})
    prof = style.profile(games) if games else {}
    labels = [prof[ax]["label"] for ax in style.AXES if (prof.get(ax) or {}).get("label")]
    if labels:
        n, used = max(prof[ax]["n"] for ax in style.AXES), max(prof[ax]["games"] for ax in style.AXES)
        out.append({"kind": "done", "text": f"Thinking style settled: {', '.join(labels)}",
                    "sub": f"From {n} recorded decisions over {used} games"})
    scored = [r for r in rows or [] if r.get("acc") is not None and r.get("moves")]
    if len(scored) >= RECENT and scored[-1]["acc"] > max(r["acc"] for r in scored[:-1]):
        out.append({"kind": "done", "text": f"Your latest game was your most accurate so far: {scored[-1]['acc']:.0%}",
                    "sub": f"Out of {len(scored)} rapid and classical games"})
    mark = max((m for m in GAMES_MARKS if m <= len(games)), default=None)
    if mark:
        out.append({"kind": "done", "text": f"{mark} rapid and classical games reviewed",
                    "sub": f"{len(games)} so far" if len(games) > mark else ""})
    return out


def milestones_html(items: list[dict]) -> str:
    if not items:
        return ""
    rows = ""
    for m in items:
        sub = f"<small>{_e(m['sub'])}</small>" if m["sub"] else ""
        rows += (f"<li class='{m['kind']}'><span class='pmi' aria-hidden='true'>{'▲' if m['kind'] == 'streak' else '✓'}</span>"
                 f"<span><b>{_e(m['text'])}</b>{sub}</span></li>")
    return f"<section class='pmiles'><h2>Streaks and milestones</h2><ul>{rows}</ul></section>"


CSS = """
.pfp { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:18px 20px; margin:0 0 16px; }
.pfp .peyebrow { margin:0 0 4px; font-size:12px; text-transform:uppercase; letter-spacing:.08em; color:var(--fg2); font-weight:600; }
.pfp h2 { margin:0 0 14px; font-size:clamp(20px, 2.4vw, 26px); text-transform:none; letter-spacing:0; color:var(--fg); font-weight:800; }
.fprows { position:relative; display:grid; gap:22px; padding-top:20px; }
.fpc { position:absolute; left:50%; top:0; bottom:18px; border-left:2px dashed var(--muted); pointer-events:none; }
.fpc span { position:absolute; top:-2px; left:8px; font-size:11.5px; color:var(--muted); white-space:nowrap; font-style:normal; }
.fpr { position:relative; } .fpt { margin:0 0 2px; font-size:12.5px; color:var(--fg2); }
.fpp { display:flex; justify-content:space-between; gap:12px; margin:0 0 8px; }
.fpw { all:unset; cursor:pointer; font-weight:800; font-size:16px; color:var(--fg); border-bottom:1px dashed var(--muted); line-height:1.3; }
.fpw:hover, .fpw:focus-visible, .fpw.on { color:var(--c-action, #e8590c); border-bottom-color:currentColor; }
.fpw:focus-visible { outline:2px solid var(--accent); outline-offset:3px; border-radius:3px; }
.fpb { position:relative; height:14px; border-radius:7px; background:var(--s1-soft, #ffffff14); margin-bottom:24px; }
.fpb i { position:absolute; top:0; height:100%; font-style:normal; }
.fpb .fpm { border-radius:7px; background:color-mix(in srgb, var(--fg2) 34%, transparent); }
.fpb .fpi { top:5px; height:4px; border-radius:2px; background:var(--c-action, #e8590c); }
.fpb .fpd { width:18px; height:18px; top:-2px; margin-left:-9px; border-radius:50%; background:var(--c-action, #e8590c);
  box-shadow:0 0 0 2px var(--card); }
.fpd span { position:absolute; top:22px; left:50%; transform:translateX(-50%); font-size:12.5px; font-weight:700; white-space:nowrap; color:var(--fg); }
.fpinfo { margin:2px 0 0; min-height:66px; padding:10px 14px; border-radius:12px; background:var(--s1-soft, #ffffff0f); border-left:4px solid var(--c-action, #e8590c); }
.fpinfo p { margin:0; font-size:14px; line-height:1.45; color:var(--fg2); } .fpinfo p.fpdef { color:var(--muted); }
.fpinfo b { display:block; color:var(--fg); font-size:15px; margin-bottom:2px; }
.fpinfo small { display:block; margin-top:4px; font-size:12px; color:var(--muted); }
.pfocus .fcard { padding:18px 20px; } .pfocus .ftop b { font-size:clamp(19px, 2.4vw, 24px); line-height:1.2; }
.pfocus .peyebrow { margin:0 0 6px; font-size:12px; text-transform:uppercase; letter-spacing:.08em; color:var(--fg2); font-weight:600; }
.pfocus .fbadge { font-size:12.5px; padding:3px 11px; } .pfocus .fbar { font-size:13.5px; max-width:640px; }
.pfocus .ftext { margin:10px 0 0; font-size:14.5px; color:var(--fg2); }
.pqgrid { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 250px), 1fr)); gap:14px; }\n.pqgrid.one { grid-template-columns:minmax(0, 340px) minmax(0, 1fr); } .pq.note { background:none; }\n.dside { display:flex; flex-direction:column; gap:8px; min-width:0; } .dside p { margin:0; } .dyou { font-size:15px; color:var(--fg2); } .dyou b { font-size:22px; color:var(--fg); margin-right:4px; }\n.dstrip { position:relative; height:12px; border-radius:999px; background:color-mix(in srgb, var(--fg) 9%, transparent); margin:8px 0 0; }\n.dstrip .band, .dplot .band { position:absolute; background:color-mix(in srgb, var(--fg) 20%, transparent); } .dstrip .band { top:0; bottom:0; border-radius:999px; }\n.dstrip .avg { position:absolute; top:-4px; bottom:-4px; width:2px; margin-left:-1px; background:var(--fg2); }\n.dstrip .you { position:absolute; top:50%; width:18px; height:18px; margin:-9px 0 0 -9px; border-radius:50%; background:var(--accent, #f59331); box-shadow:0 0 0 3px var(--card); }\n.dends, .dkey { display:flex; flex-wrap:wrap; justify-content:space-between; gap:4px 16px; font-size:12.5px; color:var(--muted); } .dkey { justify-content:flex-start; }\n.dkey span::before { content:''; display:inline-block; vertical-align:middle; margin-right:6px; } .dkey .k-you::before { width:10px; height:10px; border-radius:50%; background:var(--accent, #f59331); }\n.dkey .k-band::before { width:16px; height:9px; border-radius:3px; background:color-mix(in srgb, var(--fg) 24%, transparent); } .dkey .k-avg::before { width:2px; height:12px; background:var(--fg2); }\n.dsub { margin-top:10px !important; display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; } .dsub small { color:var(--muted); font-weight:400; font-size:12.5px; }\n.dplot { position:relative; flex:1 1 auto; min-height:120px; margin:6px 0 2px 38px; border-bottom:1px solid var(--line); } .dplot .band { left:0; right:0; }\n.dplot .avg { position:absolute; left:0; right:0; border-top:1px dashed var(--fg2); opacity:.7; } .dplot .yl { position:absolute; left:-38px; width:32px; text-align:right; font-size:11px; color:var(--muted); transform:translateY(50%); }\n.dbars { position:absolute; inset:0; display:flex; align-items:flex-end; gap:clamp(2px, .5vw, 8px); padding:0 4px; }\n.dbars i { flex:1 1 0; max-width:84px; min-width:3px; border-radius:4px 4px 0 0; background:var(--accent, #f59331); opacity:.9; } .dbars i:hover { opacity:1; outline:2px solid var(--fg); }\n.dbars i.none { height:3px; background:color-mix(in srgb, var(--fg) 25%, transparent); } @media (max-width:700px) { .pqgrid.one { grid-template-columns:1fr; } }
.pq { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:14px 18px 12px; display:flex; flex-direction:column; gap:3px; min-width:0; transition:border-color .15s; }
.pq:hover { border-color:var(--line2, #505050); }
.pq .pqt { margin:0 0 6px; font-size:15.5px; line-height:1.3; color:var(--fg); font-weight:600; }
.pq .u-trend { white-space:nowrap; flex:none; } .pq .pqv { margin:0; display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; }\n.pq .pqv b { font-size:34px; font-weight:800; line-height:1; letter-spacing:-.02em; font-variant-numeric:tabular-nums; }
.pq .pqv.off { color:var(--fg2); } .pq .pqd { margin:2px 0 0; font-size:13.5px; color:var(--fg2); font-variant-numeric:tabular-nums; }
.pq .u-spark { height:52px; margin:6px 0 6px; } .pq .pqs { margin:0; font-size:14px; color:var(--fg); line-height:1.4; }
.pq .u-more { margin-top:auto; padding-top:2px; } .pq .u-more > summary { font-size:12.5px; font-weight:500; color:var(--fg2); } .pq .u-more p { font-size:13px; color:var(--fg2); margin:4px 0; }
.pq .pqm { height:8px; border-radius:4px; background:color-mix(in srgb, var(--fg) 10%, transparent); margin:10px 0 2px; overflow:hidden; }
.pq .pqm i { display:block; height:100%; border-radius:4px; background:var(--c-neutral, #868e96); } .pq.wait .pqs { margin-top:10px; font-size:13.5px; color:var(--fg2); }
.pcols { display:grid; grid-template-columns:minmax(0, 1.2fr) minmax(0, 1fr); gap:0 28px; align-items:start; }
.pcols.one { grid-template-columns:minmax(0, 1fr); } @media (max-width:860px) { .pcols { grid-template-columns:minmax(0, 1fr); } }
.pmapw h2 small { font-size:12px; font-weight:600; color:var(--muted); letter-spacing:.04em; }
.pmap { position:relative; aspect-ratio:5 / 3; max-width:620px; border-radius:18px; overflow:hidden; border:1.5px solid color-mix(in srgb, var(--fg) 22%, transparent);
  box-shadow:0 20px 50px #0009, inset 0 0 60px #0006;
  background:linear-gradient(to right, color-mix(in srgb, #339af0 24%, #141413) 0 var(--cx, 50%), color-mix(in srgb, #20c997 22%, #141413) var(--cx, 50%) 100%) top / 100% var(--cy, 50%) no-repeat,
    linear-gradient(to right, color-mix(in srgb, #e64980 22%, #141413) 0 var(--cx, 50%), color-mix(in srgb, #fd7e14 26%, #141413) var(--cx, 50%) 100%) bottom / 100% calc(100% - var(--cy, 50%)) no-repeat; }
.pmap::before, .pmap::after { position:absolute; left:var(--cx, 50%); transform:translateX(-50%); z-index:1; padding:2px 8px; border-radius:999px; background:#0009;
  font-size:11.5px; font-weight:800; color:#fff; white-space:nowrap; pointer-events:none; text-transform:uppercase; letter-spacing:.06em; background:#000c; }
.pmap::before { content:"\\2191  their idea first"; top:8px; } .pmap::after { content:"\\2193  your move first"; bottom:8px; }
.pmap .pmq { position:absolute; z-index:2; font-size:13px; font-weight:900; letter-spacing:.07em; text-transform:uppercase; color:color-mix(in srgb, var(--qc) 70%, #fff); padding:10px 12px; text-shadow:0 1px 2px #000a; }
.pmap .pmq.gu { left:0; top:0; } .pmap .pmq.sv { right:0; top:0; } .pmap .pmq.hu { left:0; bottom:0; } .pmap .pmq.cr { right:0; bottom:0; }
.pmap .pml { position:absolute; border:0 solid #ffffffa6; } .pmap .pml.v { top:0; bottom:0; border-left-width:1.5px; }
.pmap .pml.h { left:0; right:0; border-top-width:1.5px; }
/* the two centre lines are the axes: solid, with an arrowhead at each end of the horizontal one (the vertical one ends in its two labels) */
.pmap .pml.h::before, .pmap .pml.h::after { content:""; position:absolute; top:-5.75px; border:5px solid transparent; }
.pmap .pml.h::before { left:3px; border-right-color:#ffffffd0; border-left-width:0; } .pmap .pml.h::after { right:3px; border-left-color:#ffffffd0; border-right-width:0; }
.pmap .pmband { position:absolute; border-radius:10px; border:2px solid #ffd43b; background:#3a3a40b8; display:grid; place-items:center; }
.pmap .pmband span, .pmap .pmu::after, .pmap .pmd::after { font-style:normal; } .pmap .pmband span { font-size:11px; font-weight:800; color:#fff; text-transform:uppercase; letter-spacing:.09em; white-space:nowrap; line-height:1; }
.pmap .pmveil { position:absolute; z-index:4; border-radius:10px; background:#3a3a4066; display:grid; place-items:center; pointer-events:none; }
.pmap .pmveil span { font-style:normal; font-size:12px; font-weight:900; color:#141413; background:#ffd43b; padding:3px 10px; border-radius:999px; text-transform:uppercase; letter-spacing:.09em; white-space:nowrap; line-height:1.15; box-shadow:0 0 0 2px #141413, 0 3px 10px #000a; }
.pmap svg { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; z-index:2; }
.pmap line { stroke:#fff; stroke-width:2.5; vector-effect:non-scaling-stroke; stroke-linecap:round; }
.pmap .pmd { position:absolute; z-index:3; width:13px; height:13px; border-radius:50%; background:#fff; box-shadow:0 0 0 3px #141413; transform:translate(-50%, -50%); transition:transform .12s; }
.pmap .pmd:hover, .pmap .pmd:focus-visible { outline:2px solid #fff; outline-offset:3px; opacity:1 !important; transform:translate(-50%, -50%) scale(1.35); }
.pmap .pmd.latest { width:22px; height:22px; background:var(--c-action); box-shadow:0 0 0 4px #141413, 0 0 22px 6px color-mix(in srgb, var(--c-action) 70%, transparent); }
.pmap .pmd.latest::after { content:none; position:absolute; padding:1px 8px; border-radius:999px; background:var(--c-action);
  color:#fff; font-size:11.5px; font-weight:800; white-space:nowrap; }
.pmap .pmu { position:absolute; z-index:3; width:38px; height:38px; border-radius:50%; border:3px solid #fff; background:#ffffff26; box-shadow:0 0 0 2px #141413; transform:translate(-50%, -50%); pointer-events:none; }
.pmap .pmu::after { content:none; position:absolute; padding:1px 8px; border-radius:999px; background:#fff; color:#141413;
  font-size:11.5px; font-weight:800; white-space:nowrap; }
.pmap .pmd.latest[class*="lb-"]::after { content:"latest"; } .pmap .pmu[class*="lb-"]::after { content:"your usual"; }
.pmap .lb-b::after { left:50%; top:calc(100% + 6px); transform:translateX(-50%); } .pmap .lb-t::after { left:50%; bottom:calc(100% + 6px); transform:translateX(-50%); }
.pmap .lb-r::after { left:calc(100% + 7px); top:50%; transform:translateY(-50%); } .pmap .lb-l::after { right:calc(100% + 7px); top:50%; transform:translateY(-50%); }
.pmap .lb-br::after { left:88%; top:88%; } .pmap .lb-bl::after { right:88%; top:88%; } .pmap .lb-tr::after { left:88%; bottom:88%; } .pmap .lb-tl::after { right:88%; bottom:88%; }
.pmaxis { display:flex; justify-content:space-between; align-items:baseline; max-width:620px; margin:7px 0 0; font-size:13px; font-weight:700; color:var(--fg); }
.pmaxis .t { font-size:.88em; font-weight:800; text-transform:uppercase; letter-spacing:.07em; color:var(--fg2); } .pmap { box-shadow:none; }
.pmkey { display:flex; flex-wrap:wrap; gap:6px 8px; margin:10px 0 0; font-size:13.5px; font-weight:600; color:var(--fg); }
.pmkey > span { display:inline-flex; align-items:center; padding:4px 11px 4px 9px; border-radius:999px; background:color-mix(in srgb, var(--fg) 9%, transparent);
  border:1px solid color-mix(in srgb, var(--fg) 20%, transparent); white-space:nowrap; }
.pmkey .k { display:inline-block; flex:none; width:12px; height:12px; border-radius:50%; background:#fff; opacity:.7; margin-right:7px; box-shadow:0 0 0 2px #141413; }
.pmkey .k.band { width:16px; height:9px; border-radius:3px; background:#3a3a40; border:1.5px solid #ffffffb0; opacity:1; vertical-align:-1px; }
.pmkey .k.latest { background:var(--c-action); opacity:1; } .pmkey .k.usual { background:#ffffff26; border:2px solid #fff; opacity:1; box-shadow:none; }
.pms { margin:10px 0 0; font-size:14px; color:var(--fg2); max-width:620px; } .pms.muted { color:var(--muted); font-size:12.5px; margin-top:6px; }
.pmiles ul { list-style:none; margin:0; padding:0; display:grid; gap:8px; }
.pmiles li { display:flex; gap:12px; align-items:flex-start; background:var(--card); border:1px solid var(--line); border-radius:12px; padding:12px 14px; }
.pmiles .pmi { flex:none; width:26px; height:26px; border-radius:50%; display:grid; place-items:center; font-size:12px; font-weight:800;
  color:var(--c-good); background:color-mix(in srgb, var(--c-good) 16%, transparent); }
.pmiles li.streak .pmi { color:var(--c-action); background:color-mix(in srgb, var(--c-action) 16%, transparent); }
.pmiles li b { display:block; font-size:14.5px; line-height:1.35; } .pmiles li small { display:block; margin-top:2px; font-size:12.5px; color:var(--muted); }
.since { position:relative; background:var(--card); border:1px solid var(--line); border-radius:16px; padding:14px 18px 16px; margin:0 0 16px; }
.since .peyebrow { margin:0 34px 10px 0; font-size:12px; text-transform:uppercase; letter-spacing:.08em; color:var(--fg2); font-weight:600; }
.since .sx { position:absolute; top:6px; right:6px; width:36px; height:36px; border:0; border-radius:50%; background:none; color:var(--muted);
  font-size:20px; line-height:1; cursor:pointer; } .since .sx:hover, .since .sx:focus-visible { color:var(--fg); background:var(--line); outline:none; }
.since .srows { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 230px), 1fr)); gap:12px 22px; }
.since .sr { display:grid; gap:2px; align-content:start; min-width:0; } .since .sr .l { font-size:12.5px; color:var(--fg2); }
.since .sr b { font-size:16px; line-height:1.3; } .since .sr .s { font-size:12.5px; color:var(--muted); line-height:1.4; }
.since .sr .s.good { color:var(--c-good); } .since .sr .s.caution { color:var(--c-caution); } .since .sr .s.bad { color:var(--c-bad); }
.since .sgo { display:flex; flex-wrap:wrap; gap:10px; margin:14px 0 0; }
.pempty { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; color:var(--fg2); max-width:640px; }
.pempty b { display:block; color:var(--fg); font-size:17px; margin-bottom:4px; }
"""
