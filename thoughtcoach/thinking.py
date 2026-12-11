"""The Thinking Profile: how you approach decisions, and which approach has gone best for you.

A destination of its own (it used to be a section of Progress). Three depths, top to bottom: who you are on the map in
a sentence; the map, the fingerprint and the four styles to explore; then the deep dive, where every finding carries
how far it can be trusted and most, for a new player, honestly say "not enough yet". Styles are descriptions of
recorded behaviour, never grades: no corner is better, and moving on the map is a change, not an improvement.
"""

from __future__ import annotations

import html
import re
import json

from . import mental, progress_tab as progress, style, styledeep as deep, ui
from .fmt import game_url

COLOR = {"sv": "#20c997", "cr": "#fd7e14", "gu": "#339af0", "hu": "#e64980"}
STYLE = {v[1]: v for v in style.STYLES.values()}  # key -> (name, key, short, description, strength, cost)
WHEN = {"gu": "Sharp positions where one threat decides the game, and games where the clock matters.",
        "sv": "Critical positions with time on the clock, where both sides have real ideas.",
        "hu": "Clear positions, forcing lines and time trouble, where a second look costs more than it finds.",
        "cr": "Open, unforced positions where the best plan is not the obvious one."}
TONE = {"insufficient": "neutral", "early": "neutral", "promising": "caution", "well": "good"}


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _pc(x: float | None) -> str:
    return "–" if x is None else f"{x:.0%}"


def badge(state: str) -> str:
    return f"<span class='ev {TONE[state]}'>{deep.STATES[state]}</span>"


def full_name(prof: dict, st: tuple) -> str:
    """The name shown for a style. Depth (Intuitive / Calculating) is on the fingerprint and deliberately not in the
    name: across strong players it follows breadth (r = 0.92), so in the name it would repeat what the style already says."""
    return st[0]


_WHO = re.compile(r"\b(your opponent(?:&#x27;s)?|your own|yours|your(?= (?:ideas?|moves?|plans?|candidates?)\b)|theirs|their)\b", re.I)  # "your opponent" is them, not you


def who(text: str) -> str:
    """Escaped text with 'your' and 'their' marked, so a description shows at a glance whose idea it is talking about:
    yours in one colour, theirs in another, both bold (colour is never the only cue: the word itself says which)."""
    return _WHO.sub(lambda m: f"<b class='{'w-me' if m.group(1).lower().startswith('you') and 'opponent' not in m.group(1).lower() else 'w-them'}'>{m.group(1)}</b>", _e(text))


def name_of(prof: dict) -> tuple | None:
    if not all(prof.get(ax, {}).get("n") for ax in style.AXES):
        return None
    return style.corner(prof["breadth"]["mean"], prof["their_first"]["mean"])


def _quadmap(prof: dict, st: tuple) -> str:
    """The four corners in colour, where most masters sit, and your dot."""
    x, y = progress._xy(prof["breadth"]["mean"], prof["their_first"]["mean"])
    quads = "".join(f"<i class='q {k}{' on' if k == st[1] else ''}' style='--qc:{COLOR[k]}' data-style-tip='{k}'><span>{_e(STYLE[k][0])}</span></i>"
                    for k in ("gu", "sv", "hu", "cr"))
    mr = style.MASTER_RANGE
    (mx0, my1), (mx1, my0) = progress._xy(mr["breadth"][0], mr["their_first"][0]), progress._xy(mr["breadth"][1], mr["their_first"][1])
    box = f"<i class='box' style='left:{mx0:.1f}%;top:{my0:.1f}%;width:{mx1 - mx0:.1f}%;height:{my1 - my0:.1f}%'>Masters</i>"
    return (f"<div class='tpmap' role='img' aria-label='Your place on the thinking-style map: {_e(st[0])}'>{quads}{box}"
            f"<i class='dot' style='left:{x:.0f}%;top:{y:.0f}%'></i></div>")


def identity(prof: dict, talk: dict | None, decs: list[dict]) -> str:
    """Level 1: the style in a sentence, what it rests on, and whether it has settled."""
    st = name_of(prof)
    if not st:
        return ("<section class='tp-id'><p class='tp-eyebrow'>Your thinking profile</p><h2 class='tp-name'>Still taking shape</h2>"
                "<p class='tp-lead'>Your style shows once your arrows cover enough decisions. Draw each move you consider, "
                "and what your opponent wants, in rapid or classical games.</p></section>")
    settled = all(prof[ax].get("label") for ax in style.AXES)
    games = max(prof[ax]["games"] for ax in style.AXES)
    b, t = prof["breadth"], prof["their_first"]
    facts = [f"4 or more arrows on <b>{b['mean']:.0%}</b> of decisions",
             f"their idea first on <b>{t['mean']:.0%}</b>"]
    if prof.get("follow", {}).get("n"):
        facts.append(f"<b>{prof['follow']['mean']:.0%}</b> of candidates taken a move further")
    if prof.get("tempo", {}).get("n"):
        facts.append(f"decided in under {style.QUICK_S} s on <b>{prof['tempo']['mean']:.0%}</b>")
    if talk and talk.get("label"):
        facts.append(f"<b>{talk['mean']:.0%}</b> of what you say is lines, not verdicts")
    state = ("Settled enough to name" if settled else
             f"Still developing: it takes {style.MIN_MOVES} recorded decisions over {style.MIN_GAMES} games to settle")
    return (f"<section class='tp-id tp-hero' style='--qc:{COLOR[st[1]]}'><div><p class='tp-eyebrow'>Your thinking profile · beta</p>"
            f"<h2 class='tp-name'>The {_e(full_name(prof, st))}</h2><p class='tp-lead'>{who(st[3])}</p>"
            f"<ul class='tp-facts'>{''.join(f'<li>{f}</li>' for f in facts)}</ul>"
            f"<p class='tp-ev'>{_e(state)} · {games} rapid or classical game{'s' * (games != 1)} · {b['n']} recorded decisions</p>"
            "<p class='tp-note'>This describes how you have been deciding, from your arrows. It is not a fixed type, "
            "and no style is better than another. <a href='#profile/name' class='nm-link'>Where this name comes from</a></p>" + card_button(prof, st, facts, games)
            + f"</div><div class='tp-prev tp-hmap'>{_quadmap(prof, st)}<p class='tp-mapcap'>The white dot is you. Up: their idea "
            "first. Right: more candidates.</p></div></section>")


def naming(prof: dict) -> str:
    """Where the name comes from: three questions about your recorded thinking, each answered next to strong players'
    average, and the two-step sum that turns the answers into 'Calculating Creator'."""
    st = name_of(prof)
    if not st:
        return ""
    from . import depth

    b, t, f = prof["breadth"], prof["their_first"], prof.get("follow") or {}
    wide, theirs = b["mean"] >= style.CENTRE["breadth"], t["mean"] >= style.CENTRE["their_first"]
    deep = (f.get("label") or "Near the average") if f.get("n") else None   # shown, but not part of the name

    def row(n: int, ask: str, counted: str, lo: str, hi: str, mine: float | None, centre: float, top: float, answer: str, note: str = "") -> str:
        x = lambda v: max(2.0, min(98.0, v / top * 100))  # noqa: E731
        bar = (f"<div class='nm-bar' role='img' aria-label='You {mine:.0%}, strong players {centre:.0%}'><i class='c' style='left:{x(centre):.1f}%'></i>"
               f"<i class='d' style='left:{x(mine):.1f}%'></i></div>" if mine is not None else "<div class='nm-bar off'></div>")
        nums = (f"<b>You {mine:.0%}</b> · strong players average {centre:.0%}" if mine is not None else "Not enough recorded yet")
        return (f"<div class='nm-row'><span class='nm-n'>{n}</span><div class='nm-q'><b>{who(ask)}</b><small>{who(counted)}</small></div>"
                f"<div class='nm-scale'><div class='nm-ends'><span>{who(lo)}</span><span>{who(hi)}</span></div>{bar}<p class='nm-v'>{nums}</p></div>"
                f"<div class='nm-a'>{answer}{f'<small>{note}</small>' if note else ''}</div></div>")

    word = lambda text, color="var(--fg)": f"<b class='nm-w' style='--wc:{color}'>{text}</b>"  # noqa: E731
    rows = (
        row(1, "Many moves, or few?", "decisions where you drew 4 or more arrows, your moves and theirs", "Few", "Many",
            b["mean"], style.CENTRE["breadth"], 0.8, word("Many" if wide else "Few"))
        + row(2, "Your move first, or your opponent's?", "looks that started with their idea, not a move of your own (each time you clear the board and draw again is one look)",
              "Your own", "Your opponent's", t["mean"], style.CENTRE["their_first"], 1.0, word("Their idea first" if theirs else "Your move first"))
        + row(3, "Surface moves, or deep lines?", "candidates you took at least a move further: their reply, or your next move",
              "Surface", "Deep", f.get("mean"), depth.CENTRE, 0.9,
              word(deep, "var(--fg2)") if deep else word("Not read yet", "var(--muted)"),
              "on your fingerprint, not in your name" if deep else "your games are still being read for this"))
    grid = "".join(
        f"<div class='nm-cell{' on' if k == st[1] else ''}' style='--qc:{COLOR[k]}'><small>{a} · {who(c)}</small><b>{_e(STYLE[k][0])}</b></div>"
        for k, a, c in (("gu", "Few", "their idea first"), ("sv", "Many", "their idea first"), ("hu", "Few", "your move first"), ("cr", "Many", "your move first")))
    total = (f"<p class='nm-sum'>{word('Many' if wide else 'Few')}<i>+</i>{word('their idea first' if theirs else 'your move first')}<i>=</i>"
             f"<b class='nm-name' style='color:{COLOR[st[1]]}'>The {_e(st[0])}</b></p>")
    return ("<section class='tp-sec nm' id='your-name'><h2>Where your name comes from</h2><p class='tp-sub'>Three questions about what "
            "you drew and said before each move, each answered next to strong players' average. The first two pick your style. "
            "The third, depth, is measured and shown, but kept out of the name: in strong players' games it mostly follows the "
            "first (those who consider many moves also take them further), so it would say the same thing twice.</p>"
            f"<div class='nm-rows'>{rows}</div><div class='nm-foot'><div class='nm-grid'>{grid}</div>{total}</div>"
            f"<p class='tp-fine'>Each answer needs {style.MIN_MOVES} recorded decisions over {style.MIN_GAMES} rapid or classical games "
            "before it counts. The name describes how you have been deciding. It can change, and no name is better than another.</p></section>")


def card_button(prof: dict, st: tuple, facts: list[str], games: int) -> str:
    """A profile card you can save as an image and post: your style, the map with your place on it and, if you
    choose, your tendencies. Drawn in your browser from the numbers below, so nothing is published by making one, and
    it carries no games, opponents, words or account details."""
    import re

    x, y = progress._xy(prof["breadth"]["mean"], prof["their_first"]["mean"])
    mr = style.MASTER_RANGE
    (mx0, my1), (mx1, my0) = progress._xy(mr["breadth"][0], mr["their_first"][0]), progress._xy(mr["breadth"][1], mr["their_first"][1])
    data = {"name": st[0], "key": st[1], "color": COLOR[st[1]], "desc": st[3], "x": round(x, 1), "y": round(y, 1),
            "box": [round(v, 1) for v in (mx0, my0, mx1, my1)], "facts": [re.sub(r"<[^>]+>", "", f) for f in facts],
            "games": games, "decisions": prof["breadth"]["n"],
            "quads": {k: [STYLE[k][0], COLOR[k]] for k in ("gu", "sv", "hu", "cr")}}
    return ("<p class='tp-share'><button type='button' class='u-btn' data-card-open>Make a profile card to share</button></p>"
            "<dialog class='tp-card' aria-label='Your Thinking Profile card'><div class='tc-in'>"
            "<h2>Your Thinking Profile card</h2><p class='tp-sub'>An image you can save and post. Making one publishes nothing: "
            "your games, reviews and words stay private, and the card never shows opponents or your account.</p>"
            "<canvas width='1200' height='630' role='img' aria-label='Preview of your profile card'></canvas>"
            "<div class='tc-opts'><label>Shape<select data-card='size'><option value='wide'>Wide (posts, Discord)</option>"
            "<option value='tall'>Tall (phones, stories)</option><option value='square'>Square</option></select></label>"
            "<label class='ck'><input type='checkbox' data-card='facts' checked> Show my tendencies</label>"
            "<label class='ck'><input type='checkbox' data-card='evidence' checked> Show how many games it rests on</label></div>"
            "<p class='tc-go'><button type='button' class='u-btn go' data-card-save>Save image</button>"
            "<button type='button' class='u-btn' data-card-close>Close</button></p></div>"
            f"<script type='application/json' class='tp-card-data'>{json.dumps(data, separators=(',', ':'))}</script></dialog>")


def preview(prof: dict) -> str:
    """Home's compact card: the style, one line, a small map, and the way in."""
    st = name_of(prof)
    if not st:
        return ""
    x, y = progress._xy(prof["breadth"]["mean"], prof["their_first"]["mean"])
    quads = "".join(f"<i class='q {k}{' on' if k == st[1] else ''}' style='--qc:{COLOR[k]}' data-style-tip='{k}'><span>{_e(STYLE[k][0])}</span></i>"
                    for k in ("gu", "sv", "hu", "cr"))
    mr = style.MASTER_RANGE
    (mx0, my1), (mx1, my0) = progress._xy(mr["breadth"][0], mr["their_first"][0]), progress._xy(mr["breadth"][1], mr["their_first"][1])
    box = f"<i class='box' style='left:{mx0:.1f}%;top:{my0:.1f}%;width:{mx1 - mx0:.1f}%;height:{my1 - my0:.1f}%'>Masters</i>"
    b, t = prof["breadth"], prof["their_first"]
    facts = (f"<ul class='tpf'><li><b>{b['mean']:.0%}</b> of decisions with 4 or more arrows</li>"
             f"<li><b>{t['mean']:.0%}</b> with their idea first</li></ul>")
    return (f"<a class='card tp-prev' href='#profile' data-open-tab='profile' style='--qc:{COLOR[st[1]]}'>"
            f"<div><p class='k'>Your thinking style</p><h3>The {_e(full_name(prof, st))}</h3><p class='b'>{who(st[3])}</p>{facts}"
            f"<span class='go'>Explore your Thinking Profile</span></div>"
            f"<div class='tpmap' role='img' aria-label='Your place on the thinking-style map: {_e(st[0])}'>{quads}{box}"
            f"<i class='dot' style='left:{x:.0f}%;top:{y:.0f}%'></i></div></a>")


def explorer(decs: list[dict], dec: dict, by_game: dict, usual: str | None) -> str:
    """The four styles, one at a time: what it is, what it's good for, what it costs, and your own decisions made
    that way."""
    tabs, panes = [], []
    for k in ("gu", "sv", "hu", "cr"):
        name, _, short, desc, plus, minus = STYLE[k]
        c = dec["corners"][k]
        tabs.append(f"<button type='button' class='sx-tab' data-k='{k}' data-style-tip='{k}' style='--qc:{COLOR[k]}' aria-selected='{str(k == usual).lower()}'>"
                    f"{_e(name)}{'<small>your usual</small>' if k == usual else ''}</button>")
        if c["n"]:
            ci = f" (likely between {c['ci'][0]:.0%} and {c['ci'][1]:.0%})" if c.get("ci") else ""
            yours = (f"<p class='sx-y'><b>{c['n']}</b> of your recorded decisions were made this way, in {c['games']} "
                     f"game{'s' * (c['games'] != 1)}. <b>{c['costly']}</b> went wrong ({_pc(c['rate'])}){ci}; of your other "
                     f"decisions, {c['rest']['costly']} of {c['rest']['n']} ({_pc(c['rest']['rate'])}).</p>")
            ex = "".join(f"<a href='{_e(game_url(d['game']))}'>{_e(d['label'])}<small>{'cost ' + format(d['loss'], '.0%') if d['costly'] else 'sound'}</small></a>"
                         for d in c["moves"][:5])
            yours += f"<p class='sx-k'>Decisions of yours made this way</p><div class='sx-ex'>{ex}</div>" if ex else ""
        else:
            yours = "<p class='sx-y'>None of your recorded decisions has been made this way yet.</p>"
        played = by_game["styles"][k]["games"]
        link = (f"<a class='u-btn' href='#games' data-open-tab='games' data-game-style='{k}'>Your {played} game{'s' * (played != 1)} "
                f"played mostly this way</a>" if played else "")
        panes.append(f"<div class='sx-pane' data-k='{k}' style='--qc:{COLOR[k]}'{'' if k == usual else ' hidden'}>"
                     f"<p class='sx-s'>{who(short)}</p><p class='sx-d'>{who(desc)}</p>"
                     f"<div class='sx-two'><div><p class='sx-k'>What it's good for</p><p>{who(plus)}</p></div>"
                     f"<div><p class='sx-k'>What it can cost</p><p>{who(minus)}</p></div></div>"
                     f"<p class='sx-k'>Where it tends to fit</p><p class='sx-w'>{_e(WHEN[k])}</p>{yours}{link}</div>")
    return ("<section class='tp-sec sx'><h2>The four styles</h2><p class='tp-sub'>Each one is a way of deciding with its own "
            "strengths and costs. Strong players use more than one.</p>"
            f"<div class='sx-tabs' role='tablist'>{''.join(tabs)}</div>{''.join(panes)}</section>")


def _bar(rate: float | None, ci, top: float, color: str) -> str:
    if rate is None:
        return "<span class='dd-trk'></span>"
    rng = (f"<i class='rg' style='left:{ci[0] / top * 100:.1f}%;width:{max(1.0, (ci[1] - ci[0]) / top * 100):.1f}%'></i>" if ci else "")
    return f"<span class='dd-trk'><i class='fill' style='width:{max(1.5, rate / top * 100):.1f}%;background:{color}'></i>{rng}</span>"


def works(dec: dict, usual: str | None) -> str:
    """Decision level: how often each way of deciding went wrong for you."""
    al = dec["all"]
    if al["n"] < deep.MIN_DEC:
        return ("<section class='tp-sec'><h2>Which way of thinking works best for you?</h2><p class='tp-sub'>Not enough recorded "
                f"decisions yet ({al['n']}). This fills in as you record more games.</p></section>")
    top = 1.0  # shown as the share of decisions that were sound (the move lost under 5% of win chance), so a longer bar is better
    held = lambda c: None if c.get("rate") is None else 1 - c["rate"]  # noqa: E731
    flip = lambda ci: (1 - ci[1], 1 - ci[0]) if ci else None  # noqa: E731
    rows = []
    for k in ("gu", "sv", "hu", "cr"):
        c = dec["corners"][k]
        mark = "<small class='you'>your usual</small>" if k == usual else ""
        val = (f"<b>{_pc(held(c))}</b><small>{c['n'] - c['costly']} of {c['n']} sound · your other decisions {_pc(held(c['rest']))}</small>" if c["n"] else "<small>none yet</small>")
        rows.append(f"<div class='dd-row'><span class='dd-l' style='color:{COLOR[k]}' data-style-tip='{k}' tabindex='0'>{_e(deep.NAME[k])}{mark}</span>"
                    f"{_bar(held(c) if c['n'] else None, flip(c.get('ci')), top, COLOR[k])}<span class='dd-v'>{val}</span>{badge(c['state'])}</div>")
    rows.append(f"<div class='dd-row all'><span class='dd-l'>All your decisions</span>{_bar(held(al), None, top, 'var(--c-neutral)')}"
                f"<span class='dd-v'><b>{_pc(held(al))}</b><small>{al['n'] - al['costly']} of {al['n']} sound · {al['games']} games</small></span><span></span></div>")
    best = dec["best"]
    if best and best != usual:
        head = (f"Your usual style is <b style='color:{COLOR[usual]}'>{deep.NAME[usual]}</b>. Your "
                f"<b style='color:{COLOR[best]}'>{deep.NAME[best]}</b>-like decisions have led to a sound move most often." if usual else
                f"Your <b style='color:{COLOR[best]}'>{deep.NAME[best]}</b>-like decisions have led to a sound move most often.")
    elif best:
        head = f"Your usual style, <b style='color:{COLOR[best]}'>{deep.NAME[best]}</b>, is also the one whose decisions have led to a sound move most often."
    else:
        head = "No way of deciding has clearly gone better than the others for you yet."
    how = ("<p>Each recorded decision outside time trouble is put in the corner it was made in: four or more arrows drawn (your moves and theirs) "
           "or not, their idea drawn first or yours. That uses only what you recorded, never how the move turned out. A "
           "decision is “sound” when the move you played lost less than 5% of your win chance against the engine's best move. It is "
           "about that one move: not your accuracy over the game, and not whether you won.</p>"
           "<p>Each style is compared with the decisions that are <i>not</i> that style (“your others”), so no decision is "
           "counted on both sides.</p>"
           "<p>The shaded range on each bar is where the rate likely sits (80%), found by resampling whole games, because "
           "decisions from one game are not independent. The label says how far the difference from your other decisions "
           f"can be trusted. {dec['examined']} comparisons were looked at here, so one of them looking good by chance is "
           "expected: a single promising pattern is a thing to try, not a proven result.</p>"
           "<p>The positions differ too: you may think like a Guardian mostly when the position is simpler. An association, "
           "not proof that deciding that way causes better moves.</p>")
    return ("<section class='tp-sec dd'><h2>Which way of thinking works best for you?</h2>"
            f"<p class='tp-sub'>{head}</p><p class='dd-cap'><b>Sound moves, by the way you decided.</b> A move is sound when it lost less than 5% of your win chance "
            "(engine estimate). Longer bars are better. This rates each move, not the game's result.</p>"
            f"<div class='dd-rows'>{''.join(rows)}</div>"
            f"{ui.evidence(al['n'], 'recorded decisions in ' + str(al['games']) + ' games')}"
            f"{ui.disclose('How is this calculated, and how reliable is it?', how)}</section>")


def results(bg: dict) -> str:
    """Game level: results by the style each game was played in, next to what the ratings predicted."""
    rows, any_ = [], False
    for k in ("gu", "sv", "hu", "cr"):
        t = bg["styles"][k]
        n = t["games"]
        any_ = any_ or n > 0
        if not n:
            rows.append(f"<tr><th style='color:{COLOR[k]}'>{_e(deep.NAME[k])}</th><td colspan='6' class='none'>No games played mostly this way yet</td></tr>")
            continue
        wld = (f"<span class='wld' role='img' aria-label='{t['won']} won, {t['drawn']} drawn, {t['lost']} lost'>"
               f"<i class='w' style='flex:{t['won']}'></i><i class='d' style='flex:{t['drawn']}'></i><i class='lo' style='flex:{t['lost']}'></i></span>"
               f"<small>{t['won']}–{t['drawn']}–{t['lost']}</small>")
        gap = (f"{t['score'] - t['expected']:+.0%}" if t["expected"] is not None else "–")
        rows.append(f"<tr><th style='color:{COLOR[k]}'><a href='#games' data-open-tab='games' data-game-style='{k}'>{_e(deep.NAME[k])}</a></th>"
                    f"<td data-l='Games'>{n}</td><td class='w' data-l='Won–drawn–lost'>{wld}</td><td data-l='Points scored'>{_pc(t['score'])}</td>"
                    f"<td data-l='Expected'>{_pc(t['expected'])}<small>vs {t['opp'] or '–'}</small></td>"
                    f"<td data-l='Against expected'>{gap}</td><td data-l='Accuracy'>{_pc(t['acc'])}</td></tr>")
    if not any_:
        return ""
    left = bg["games"] - bg["placed"]
    note = (f" {left} game{'s' * (left != 1)} had too few recorded decisions to place." if left else "")
    return ("<section class='tp-sec'><h2>Results by the style of the game</h2>"
            "<p class='tp-sub'><b>Not enough comparable games to identify a reliable difference yet.</b> A style needs many "
            "games before its results mean anything, and a raw win rate mostly reflects who you played: the “expected” "
            "column is the score your ratings predicted.</p>"
            "<div class='tp-scroll'><table class='tp-t stack'><thead><tr><th>Style</th><th>Games</th><th>Won–drawn–lost</th><th>Points scored</th>"
            "<th>Expected</th><th>Against expected</th><th>Accuracy</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div><p class='tp-fine'>Each game is placed by its own recorded decisions.{note}</p></section>")


def compare(dec: dict, bg: dict) -> str:
    """Any two styles side by side: the page's script fills the table from the numbers below."""
    data = {}
    for k in ("gu", "sv", "hu", "cr"):
        c, t = dec["corners"][k], bg["styles"][k]
        data[k] = {"name": deep.NAME[k], "color": COLOR[k], "n": c["n"], "dgames": c["games"],
                   "rate": c["rate"], "loss": c["loss"], "found": c["found"] / c["n"] if c["n"] else None,
                   "rejected": c["rejected"] / c["n"] if c["n"] else None, "time": c["time"],
                   "games": t["games"], "score": t["score"], "expected": t["expected"], "acc": t["acc"]}
    opts = "".join(f"<option value='{k}'>{_e(deep.NAME[k])}</option>" for k in ("gu", "sv", "hu", "cr"))
    return ("<section class='tp-sec cmp'><h2>Compare two styles</h2><p class='tp-sub'>Side by side, from your own decisions and "
            "games. Each style trades something for something: there is no overall ranking.</p>"
            f"<p class='cmp-pick'><select aria-label='First style' data-cmp='a'>{opts}</select><span>against</span>"
            f"<select aria-label='Second style' data-cmp='b'>{opts}</select></p><div class='cmp-out'></div>"
            f"<script type='application/json' class='cmp-data'>{json.dumps(data, separators=(',', ':'))}</script></section>")


def outcomes(br: dict) -> str:
    """Your thinking in the games you won, drew and lost, while the game was still in the balance."""
    have = [r for r in ("won", "draw", "lost") if br[r]["n"]]
    if len(have) < 2:
        return ""
    head = "".join(f"<th><a href='#games' data-open-tab='games' data-game-res='{r}'>{ {'won': 'Games you won', 'draw': 'Games you drew', 'lost': 'Games you lost'}[r] }</a>"
                   f"<small>{br[r]['games']} game{'s' * (br[r]['games'] != 1)} · {br[r]['n']} decisions</small></th>" for r in have)
    lines = [("wide", "Four or more arrows drawn"), ("their", "Their idea drawn first"),
             ("rejected", "A good candidate recorded, then dropped"), ("costly", "Decisions that went wrong")]
    body = "".join(f"<tr><th>{label}</th>{''.join(f'<td>{_pc(br[r][key])}</td>' for r in have)}</tr>" for key, label in lines)
    weak = min(br[r]["games"] for r in have) < deep.MIN_GAMES
    verdict = ("<b>Not enough games on one side to compare yet.</b> " if weak else "")
    return ("<section class='tp-sec'><h2>Wins against losses</h2>"
            f"<p class='tp-sub'>{verdict}Only decisions made while the game was still in the balance (30% to 70%) are counted, "
            "so this isn't just “I think differently once I'm winning”. It still can't say which came first.</p>"
            f"<div class='tp-scroll'><table class='tp-t'><thead><tr><th></th>{head}</tr></thead><tbody>{body}</tbody></table></div></section>")


def situations(ctx: list[dict], clock: dict) -> str:
    """How you think, and how it goes, in different situations; the approach that worked only where it's supported."""
    rows = []
    for c in ctx:
        if not c["n"]:
            continue
        if c["best"]:
            best = (f"<b style='color:{COLOR[c['best']]}'>{deep.NAME[c['best']]}</b><small>{_pc(c['best_rate'])} of {c['best_n']} went wrong</small>"
                    f"{badge(c['state'])}")
        else:
            best = "<span class='none'>Not enough yet</span>"
        rows.append(f"<tr><th>{_e(c['label'])}<small>{c['n']} decisions · {c['games']} games</small></th><td data-l='Went wrong'>{_pc(c['rate'])}</td>"
                    f"<td data-l='4+ arrows'>{_pc(c['wide'])}</td><td data-l='Their idea first'>{_pc(c['their'])}</td><td class='best' data-l='What has worked'>{best}</td></tr>")
    p = clock["pressed"]
    if p["n"]:
        rows.append(f"<tr><th>Under 30 seconds<small>{p['n']} decisions · {p['games']} games</small></th><td data-l='Went wrong'>{_pc(p['rate'])}</td>"
                    f"<td data-l='4+ arrows'>{_pc(p['wide'])}</td><td data-l='Their idea first'>{_pc(p['their'])}</td><td class='best' data-l='What has worked'><span class='none'>Not compared</span></td></tr>")
    if not rows:
        return ""
    return ("<section class='tp-sec'><h2>How your thinking changes with the situation</h2>"
            "<p class='tp-sub'>The middle columns show how you adapt: how often you look wide, and how often you start with "
            "their idea. The last column names an approach only when your own decisions support it.</p>"
            "<div class='tp-scroll'><table class='tp-t stack'><thead><tr><th>Situation</th><th>Went wrong</th><th>4+ arrows</th>"
            "<th>Their idea first</th><th>What has worked for you</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
            "<p class='tp-fine'>Harder situations go wrong more for everyone: a high number in “when only one move holds” is "
            "partly the position, not a weakness of yours. Changing how you think between rows is not better or worse by itself; "
            "what matters is whether it fits the position.</p></section>")


def coach(syn: dict | None) -> str:
    if not syn:
        return ""
    if not syn.get("best"):
        return f"<section class='tp-sec tp-coach'><p class='k'>Your coach's read</p><h2>{_e(syn['text'])}</h2></section>"
    return (f"<section class='tp-sec tp-coach' style='--qc:{COLOR[syn['best']]}'><p class='k'>Your coach's read {badge(syn['state'])}</p>"
            f"<h2>{_e(syn['text'])}</h2><p class='try'><b>An experiment to try:</b> {_e(syn['try'])}</p>"
            "<p class='tp-fine'>Something to add to how you think, not a change of style. It's an association from your games "
            "so far, and the next games will show whether it holds.</p>"
            "<p><a class='u-btn go' href='/training/'>Practice this approach</a> <a class='u-btn' href='/puzzles/'>Master Moments</a></p></section>")


def panel(slow: list[dict], srows: list[dict]) -> str:
    """The whole Thinking Profile tab."""
    prof = style.profile(slow) if slow else {}
    if not slow:
        return ("<div class='pempty'><b>Your Thinking Profile starts with your first rapid game</b>It is built from the arrows "
                "you draw and the order you draw them in. Play 10+0 or slower with the extension on.</div>")
    if not any(prof.get(ax, {}).get("n") for ax in style.AXES):
        # rapid games, but nothing drawn in them: saying "starts with your first rapid game" would be wrong
        n = len(slow)
        return (f"<div class='pempty'><b>Your Thinking Profile needs your arrows</b>Your {'rapid game has' if n == 1 else f'{n} rapid games have'} "
                "too few arrows to describe how you decide. In your next game, draw an arrow for each move you consider, yours and "
                "your opponent's, as the ideas come up: a few a move is plenty. <a href='/play'>How to record your thinking</a> · "
                "<a href='/puzzles/'>Practice drawing on a Master Moment</a></div>")
    talk = style.talk_profile(slow)
    decs = deep.decisions(slow)
    dec, bg = deep.by_decision(decs), deep.by_game(slow, srows)
    st = name_of(prof)
    usual = st[1] if st else None
    # which style works, then where; results by decision and by game sit side by side; the style-against-style table last
    deepdive = (works(dec, usual) + situations(deep.by_context(decs), deep.under_clock(decs))
                + "<div class='tp-two'>" + outcomes(deep.by_result(decs)) + results(bg) + "</div>" + compare(dec, bg))
    masters = ("<section class='tp-sec tp-cols'><h2>You and the masters</h2><p class='tp-sub'>The grey box on the map and the bands on the "
               "strips are where most masters sit, pooled across many games. They are a reference, not a target: masters "
               "differ from each other, this set doesn't cover every strong way of thinking, and sharing a style with them "
               "says nothing about strength.</p><p class='tp-sub'><b>Sitting where the masters sit isn't the goal.</b> A master can keep "
               "the list short or decide fast because years of patterns do much of the checking for them: that is the usual "
               "explanation for how strong players think, not something measured here. If those patterns are still being built, "
               "copying a master's short list means skipping the check they no longer need. Checking your work (their reply, one "
               "more candidate) matters more for you than it does for them.</p></section>")
    q = lambda title, sub: f"<h2 class='tp-h'>{title}<small>{sub}</small></h2>"  # noqa: E731
    from . import ui

    # Four views, one question each. The map over time is in Evolution only: the profile's own map is the one large map here.
    trail = progress.style_trail(slow, srows)
    fp = progress.fingerprint(slow)
    views = [("overview", "Overview",
              # One screen: the name, then the picture of it (your games on the map, your fingerprint). With the big map
              # right below, the top card drops its small copy of the same map. On a desktop window the three are sized to
              # the window (tp-fit), so nothing here needs scrolling; the explanations have a view of their own.
              f"<div class='tp-ov{' tp-fit' if trail and fp else ''}'>"
              + (identity(prof, talk, decs).replace("class='tp-id tp-hero'", "class='tp-id tp-hero nomap'", 1) if trail else identity(prof, talk, decs))
              + "<div class='tp-two'>" + trail + fp + "</div></div>"),
             ("name", "Your style explained", naming(prof) + explorer(decs, dec, bg, usual) + masters),
             ("effectiveness", "Effectiveness",
              q("When do I think best?", "your decisions and games, with how far each finding can be trusted") + deepdive
              + q("How can I think better?", "one thing to try, and where to practice it") + coach(deep.synthesis(prof, dec))),
             ("mental", "Mental game", q("The mental game", "attention, commitment and recovery: observations, never a score. Only you see this.") + mental.section(slow))]
    views = [v for v in views if v[2]]
    return (ui.subnav("profile", [(k, t) for k, t, _ in views], "Thinking Profile views")
            + "".join(ui.subview(k, body, first=i == 0) for i, (k, _, body) in enumerate(views)))


CSS = """
.tp-t thead th a { color:inherit; text-decoration:underline dotted; }
.stip { position:fixed; z-index:60; max-width:min(340px, calc(100vw - 20px)); padding:14px 16px; border-radius:14px; background:#1d1d1b; color:#f0efec;
  border:1px solid #3a3a36; border-top:4px solid var(--qc, #888); box-shadow:0 18px 44px #000c; font-size:14px; line-height:1.4; pointer-events:none; }
.stip b { display:block; font-size:17px; color:var(--qc); } .stip .s { display:block; font-size:12.5px; font-weight:700; color:#c3c2b7; margin:0 0 6px; }
.stip p { margin:0 0 6px; } .stip .pm { display:flex; gap:8px; align-items:flex-start; color:#c3c2b7; margin:0 0 4px; }
.stip .pm i { flex:none; width:18px; height:18px; border-radius:50%; display:grid; place-items:center; font-style:normal; font-weight:900; font-size:13px; color:#fff; margin-top:1px; }
.stip .pl { background:#2b8a3e; } .stip .mi { background:#e8590c; }
[data-style-tip] { cursor:help; } .sx-tab[data-style-tip] { cursor:pointer; } .pmq[data-style-tip] { pointer-events:auto; }
.pmq[data-style-tip]:focus-visible, .dd-l[data-style-tip]:focus-visible { outline:2px solid var(--fg); outline-offset:3px; border-radius:4px; }
.tp-share { margin:14px 0 0; }
dialog.tp-card { border:1px solid var(--line); border-radius:20px; background:var(--card); color:var(--fg); padding:0; width:min(760px, calc(100vw - 24px)); max-height:calc(100vh - 24px); }
dialog.tp-card::backdrop { background:#000b; } .tp-card .tc-in { padding:20px; } .tp-card h2 { margin:0 0 6px; font-size:22px; text-transform:none; letter-spacing:0; color:var(--fg); }
.tp-card canvas { display:block; width:100%; height:auto; max-height:52vh; object-fit:contain; border-radius:12px; background:#0b0b0c; }
.tc-opts { display:flex; flex-wrap:wrap; gap:10px 18px; align-items:flex-end; margin:14px 0 0; } .tc-opts label { display:grid; gap:4px; font-size:13px; color:var(--fg2); font-weight:600; }
.tc-opts label.ck { display:flex; align-items:center; gap:8px; font-size:14.5px; color:var(--fg); min-height:44px; } .tc-opts input { width:18px; height:18px; }
.tc-opts select { font:inherit; padding:9px 10px; border-radius:10px; border:1px solid var(--line); background:var(--bg); color:var(--fg); min-height:44px; }
.tc-go { display:flex; flex-wrap:wrap; gap:8px; margin:16px 0 0; }
/* always a word inside its sentence, whatever the section does to its other bold text */
b.w-me, b.w-them { display:inline !important; font-size:inherit !important; line-height:inherit !important; font-weight:800; padding:0 .22em; border-radius:.3em; white-space:nowrap; }
b.w-me { color:#ffc078 !important; background:#ffc0781f; } b.w-them { color:#e599f7 !important; background:#e599f71f; }
.nm-rows { display:grid; gap:10px; }
.nm-row { display:grid; grid-template-columns:30px minmax(0, 1.1fr) minmax(0, 1.3fr) minmax(150px, .7fr); gap:8px 18px; align-items:center; padding:12px 16px; border-radius:14px;
  background:var(--card); border:1px solid var(--line); }
.nm-n { width:26px; height:26px; border-radius:50%; display:grid; place-items:center; font-size:13px; font-weight:800; background:color-mix(in srgb, var(--fg) 12%, transparent); }
.nm-q b { display:block; font-size:16.5px; line-height:1.25; } .nm-q small { display:block; margin-top:2px; font-size:13px; color:var(--fg2); line-height:1.35; }
.nm-ends { display:flex; justify-content:space-between; font-size:12.5px; font-weight:700; color:var(--fg2); margin-bottom:5px; }
.nm-bar { position:relative; height:10px; border-radius:5px; background:color-mix(in srgb, var(--fg) 10%, transparent); } .nm-bar.off { opacity:.45; }
.nm-bar .c { position:absolute; top:-5px; width:2px; height:20px; margin-left:-1px; background:var(--fg2); }
.nm-bar .d { position:absolute; top:50%; width:18px; height:18px; border-radius:50%; background:var(--c-action); box-shadow:0 0 0 3px var(--card); transform:translate(-50%, -50%); }
.nm-v { margin:8px 0 0; font-size:13px; color:var(--fg2); } .nm-v b { color:var(--fg); }
.nm-a { text-align:right; } .nm-a small { display:block; margin-top:4px; font-size:12.5px; color:var(--muted); line-height:1.3; }
.nm-w { display:inline-block; padding:5px 12px; border-radius:999px; border:1.5px solid color-mix(in srgb, var(--wc) 60%, transparent); background:color-mix(in srgb, var(--wc) 14%, transparent);
  color:var(--wc); font-size:14.5px; font-weight:800; white-space:nowrap; }
.nm-foot { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1.4fr); gap:16px 24px; align-items:center; margin:14px 0 10px; }
.nm-grid { display:grid; grid-template-columns:1fr 1fr; gap:6px; }
.nm-cell { padding:8px 12px; border-radius:10px; border:1px solid var(--line); background:color-mix(in srgb, var(--qc) 10%, transparent); opacity:.62; }
.nm-cell.on { opacity:1; border-color:var(--qc); background:color-mix(in srgb, var(--qc) 24%, transparent); }
.nm-cell small { display:block; font-size:12px; color:var(--fg2); } .nm-cell b { font-size:15.5px; color:var(--qc); }
.nm-sum { margin:0; display:flex; flex-wrap:wrap; gap:8px 10px; align-items:center; font-size:15px; } .nm-sum i { font-style:normal; color:var(--fg2); }
.nm-name { flex-basis:100%; font-size:clamp(24px, 2.2vw, 32px); line-height:1.1; letter-spacing:-.01em; }
@media (max-width:900px) { .nm-row { grid-template-columns:30px minmax(0, 1fr); } .nm-scale, .nm-a { grid-column:2; } .nm-a { text-align:left; } .nm-foot { grid-template-columns:1fr; } }
.tp-hero { display:grid; grid-template-columns:minmax(0, 1fr) minmax(260px, 360px); gap:clamp(18px, 2.4vw, 36px); align-items:center; padding:20px 24px !important;
  margin:0 0 8px; border-radius:22px; border:1px solid var(--line);
  background:radial-gradient(110% 140% at 0% 0%, color-mix(in srgb, var(--qc) 30%, transparent), transparent 62%), var(--card); }
.tp-hero.nomap { grid-template-columns:1fr; } .tp-hero.nomap .tp-hmap { display:none; }
/* On a wide screen the header is two columns (the name and what it means; the numbers behind it), so the map and the
   fingerprint under it are in view without scrolling. */
@media (min-width:1000px) {
  .tp-hero.nomap { padding:14px 22px !important; margin:0; }
  .tp-hero.nomap > div { display:grid; grid-template-columns:minmax(300px, 36%) minmax(0, 1fr); column-gap:clamp(20px, 3vw, 44px); align-items:center; }
  .tp-hero.nomap .tp-eyebrow { grid-column:1; grid-row:1; margin:0; } .tp-hero.nomap .tp-name { grid-column:1; grid-row:2; margin:0 0 4px; font-size:clamp(30px, 2.6vw, 40px); }
  .tp-hero.nomap .tp-lead { grid-column:1; grid-row:3; margin:0; font-size:17px; line-height:1.35; max-width:none; }
  .tp-hero.nomap .tp-facts { grid-column:2; grid-row:1 / span 2; margin:0 0 8px; gap:6px; align-self:end; } .tp-hero.nomap .tp-facts li { padding:4px 11px; font-size:13.5px; }
  .tp-hero.nomap .tp-ev { grid-column:2; grid-row:3; margin:0; align-self:start; }
  .tp-hero.nomap .tp-note { grid-column:2; grid-row:4; margin:4px 0 0; } .tp-hero.nomap .tp-share { grid-column:1; grid-row:4; margin:8px 0 0; }
  .tp-hero.nomap + .tp-two { margin-top:12px; }
  .tp-hero.nomap .tp-ev { align-self:end; } .tp-hero.nomap .tp-note { align-self:start; }
  /* the two panels under it, sized to the window: the map no taller than the space left, the fingerprint's strips closer */
  .tp-two > section { padding:14px 18px; } .tp-two .pmapw h2, .tp-two .pfp h2 { margin-bottom:8px; }
  .tp-two .pmap { max-height:max(260px, calc(100vh - 500px)); }
  .tp-two .fprows { gap:2px; padding-top:16px; } .tp-two .fpt { margin:0; } .tp-two .fpp { margin:0 0 3px; } .tp-two .fpw { font-size:14.5px; line-height:1.2; }
  .tp-two .fpb { height:12px; margin-bottom:18px; } .tp-two .fpb .fpd { width:16px; height:16px; margin-left:-8px; } .tp-two .fpd span { top:18px; font-size:12px; }
  .tp-two .fpb .fpi { top:4px; }
}
/* The Overview on a desktop window is one screen: the name card, then the map and the fingerprint sharing the height
   that is left. Nothing scrolls. (Short or narrow windows, and phones, keep the ordinary flowing page.) */
.tp-ov { display:block; } .tp-cols .tp-sub { max-width:none; }
@media (min-width:1000px) { .tp-cols { display:grid; grid-template-columns:1fr 1fr; column-gap:clamp(24px, 3vw, 48px); } .tp-cols h2 { grid-column:1 / -1; } .tp-cols .tp-sub { margin:0; } }
@media (min-width:1400px) and (min-height:720px), (min-width:1100px) and (min-height:780px) {
  .tp-fit { display:flex; flex-direction:column; gap:12px; height:calc(100vh - var(--tp-top, 122px)); margin-bottom:-44px; }
  .tp-fit .tp-hero.nomap { flex:none; margin:0; padding:12px 22px !important; }
  .tp-fit .tp-hero.nomap > div { grid-template-columns:minmax(300px, 36%) minmax(0, 1fr) auto; }
  .tp-fit .tp-hero.nomap .tp-facts { display:none; } .tp-fit .tp-hero.nomap .tp-name { font-size:clamp(28px, 2.4vw, 38px); }
  .tp-fit .tp-hero.nomap .tp-lead { font-size:16.5px; } .tp-fit .tp-hero.nomap .tp-ev { grid-row:1 / span 2; align-self:end; font-size:14px; }
  .tp-fit .tp-hero.nomap .tp-note { grid-row:3; margin:2px 0 0; font-size:13.5px; align-self:start; }
  .tp-fit .tp-hero.nomap .tp-share { grid-column:3; grid-row:1 / span 3; align-self:center; margin:0; }
  .tp-fit .tp-two { flex:1 1 0; min-height:0; margin:0 !important; gap:14px; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); grid-template-rows:minmax(0, 1fr); }
  .tp-fit .tp-two > section { display:flex; flex-direction:column; min-height:0; overflow:hidden; padding:12px 18px 12px; }
  .tp-fit .pmapw h2, .tp-fit .pfp h2 { flex:none; margin:0 0 6px; font-size:clamp(18px, 1.4vw, 23px); }
  .tp-fit .pmap { flex:1 1 0; min-height:120px; max-height:none; aspect-ratio:auto; width:100%; }
  .tp-fit .pmaxis { flex:none; margin:4px 0 0; font-size:12px !important; } .tp-fit .pmkey { flex:none; margin:3px 0 0; font-size:12.5px !important; }
  .tp-fit .pms { flex:none; margin:5px 0 0; max-width:none; font-size:13.5px !important; line-height:1.35; } .tp-fit .pms.muted { font-size:12.5px !important; margin-top:3px; }
  .tp-fit .pms .ax { display:none; } .tp-fit .pmapw .u-ev { flex:none; margin:5px 0 0; font-size:12px; }
  .tp-fit .pfp { position:relative; } .tp-fit .pfp .peyebrow { flex:none; margin:0 0 2px; font-size:11.5px; }
  .tp-fit .fprows { flex:1 1 0; min-height:0; gap:0; padding-top:16px; margin-bottom:62px; grid-auto-rows:minmax(0, 1fr); }
  .tp-fit .fpc { bottom:6px; } .tp-fit .fpc span { background:var(--card); padding:0 4px; }
  /* one line a strip: its two ends, and what it measures between them */
  .tp-fit .fpr { display:grid; grid-template-columns:minmax(0, 1fr); align-content:center; }
  .tp-fit .fpt, .tp-fit .fpp { grid-column:1; grid-row:1; } .tp-fit .fpp { margin:0 0 4px; align-items:end; }
  .tp-fit .fpt { justify-self:center; align-self:end; z-index:1; margin:0 0 5px; padding:0 8px; background:var(--card); font-size:12.5px !important; white-space:nowrap; }
  .tp-fit .fpw { font-size:15px !important; line-height:1.2; min-height:0; }
  .tp-fit .fpb { height:10px; margin-bottom:17px; } .tp-fit .fpb .fpd { width:14px; height:14px; margin-left:-7px; } .tp-fit .fpb .fpi { top:3px; }
  .tp-fit .fpd span { top:15px; font-size:11.5px !important; }
  /* what a word means: a note pinned to the foot of the card, which grows over the strips (never past the card) while
     you read it; for the two lowest strips it moves to the top so it doesn't cover the word you are pointing at */
  .tp-fit .fpinfo { position:absolute; left:18px; right:18px; bottom:12px; margin:0; min-height:0; padding:8px 12px; background:#2a2a28; box-shadow:0 -10px 30px #0009; pointer-events:none; z-index:3; }
  .tp-fit .fpinfo p { font-size:13px !important; line-height:1.38; } .tp-fit .fpinfo small { font-size:12px !important; margin-top:2px; } .tp-fit .fpinfo b { font-size:14px; display:inline; margin-right:6px; }
  .tp-fit .pfp:has(.fpr:nth-last-child(-n+2) .fpw.on) .fpinfo { bottom:auto; top:64px; box-shadow:0 10px 30px #0009; }
}
@media (min-width:1700px) and (min-height:720px) { .tp-fit { --tp-top:126px; } }
/* a short window: the name card loses its small label and the map its key (the dots are labelled on the map itself) */
@media (min-width:1400px) and (min-height:720px) and (max-height:839px), (min-width:1100px) and (min-height:780px) and (max-height:839px) { .tp-fit .tp-hero.nomap .tp-eyebrow, .tp-fit .pmkey { display:none; }
  .tp-fit .tp-hero.nomap .tp-name { grid-row:1; } .tp-fit .tp-hero.nomap .tp-lead { grid-row:2; } .tp-fit .tp-hero.nomap .tp-ev { grid-row:1; } .tp-fit .tp-hero.nomap .tp-note { grid-row:2; }
  .tp-fit .tp-hero.nomap .tp-share { grid-row:1 / span 2; }
  /* the strips are close together here, so each figure sits beside its dot, not under it */
  .tp-fit .fpb { margin-bottom:8px; } .tp-fit .fpd span { top:50%; left:calc(100% + 6px); transform:translateY(-50%); padding:0 5px; border-radius:6px; background:var(--card); }
  .tp-fit .fpd.r span { left:auto; right:calc(100% + 6px); } }
@media (min-width:1100px) and (max-width:1320px) and (min-height:780px) { .tp-fit .fprows { margin-bottom:82px; } .tp-fit .tp-hero.nomap > div { grid-template-columns:minmax(260px, 40%) minmax(0, 1fr) auto; } }
@media (min-width:1100px) and (min-height:900px) {
  .tp-fit .tp-hero.nomap { padding:16px 24px !important; } .tp-fit .pms { font-size:14.5px !important; } .tp-fit .pmaxis, .tp-fit .pmkey { font-size:13px !important; }
  .tp-fit .fpw { font-size:17px !important; } .tp-fit .fpt { font-size:13.5px !important; } .tp-fit .fpd span { font-size:12.5px !important; top:17px; }
  .tp-fit .fpb { height:12px; } .tp-fit .fpb .fpd { width:16px; height:16px; margin-left:-8px; } .tp-fit .fpb .fpi { top:4px; }
  .tp-fit .fpinfo p { font-size:14px !important; } .tp-fit .fprows { margin-bottom:70px; }
}
.tp-hmap .tpmap { aspect-ratio:4 / 3 !important; box-shadow:0 18px 50px #0008; } .tp-hmap .tpmap .q { padding:12px 14px !important; }
.tp-hmap .tpmap .q span { font-size:clamp(11px, 1vw, 15px) !important; } .tp-hmap .tpmap .dot { width:22px !important; }
.tp-mapcap { margin:10px 0 0; font-size:13px; color:var(--muted); text-align:center; }
@media (max-width:900px) { .tp-hero { grid-template-columns:1fr; } .tp-hmap { order:-1; max-width:420px; width:100%; margin:0 auto; } }
.tp-id { padding:6px 0 10px; } .tp-eyebrow { margin:0 0 6px; font-size:13px; color:var(--fg2); font-weight:600; }
.tp-id .tp-name { margin:0 0 6px; text-transform:none; font-size:clamp(34px, 3vw, 46px); line-height:1.02; letter-spacing:-.02em; color:var(--qc, var(--fg)); }
.tp-lead { margin:0 0 12px; font-size:clamp(17px, 2vw, 21px); line-height:1.4; max-width:44ch; }
.tp-facts { list-style:none; margin:0 0 12px; padding:0; display:flex; flex-wrap:wrap; gap:8px; }
.tp-facts li { padding:6px 12px; border-radius:999px; background:var(--card); border:1px solid var(--line); font-size:14px; color:var(--fg2); }
.tp-facts b { color:var(--fg); } .tp-ev { margin:0 0 4px; font-size:13.5px; color:var(--fg2); } .tp-note { margin:0; font-size:13.5px; color:var(--muted); }
.tp-two { display:grid; gap:16px; grid-template-columns:repeat(auto-fit, minmax(min(100%, 380px), 1fr)); align-items:stretch; margin:18px 0 0; }
.tp-two > section { margin:0 !important; background:var(--card); border:1px solid var(--line); border-radius:16px; padding:18px 20px; min-width:0; }
.tp-two .pmap, .tp-two .pmaxis { max-width:none !important; }
.tp-sec { background:var(--sec, var(--card)); border:1px solid var(--line); border-radius:18px; padding:18px 20px; margin:16px 0 0; }
.tp-sec h2, .pmapw h2, .pfp h2 { margin:0 0 6px; font-size:clamp(19px, 2.2vw, 23px); line-height:1.25; text-transform:none; letter-spacing:0; color:var(--fg); font-weight:700; } .tp-sub { margin:0 0 14px; color:var(--fg2); font-size:15px; max-width:70ch; }
.tp-fine { margin:10px 0 0; font-size:13px; color:var(--muted); max-width:74ch; }
.tp-h { margin:26px 0 0; font-size:clamp(22px, 2vw, 24px); letter-spacing:-.01em; } .tp-h small { display:block; font-size:15px; font-weight:500; color:var(--fg2); letter-spacing:0; }
.ev { display:inline-block; font-size:11.5px; font-weight:700; padding:2px 9px; border-radius:999px; white-space:nowrap;
  color:var(--tone, var(--c-neutral)); background:color-mix(in srgb, var(--tone, var(--c-neutral)) 16%, transparent); }
.sx-tabs { display:grid; grid-template-columns:repeat(4, 1fr); gap:8px; margin:0 0 14px; }
.sx-tab { font:inherit; font-weight:800; font-size:15px; padding:12px 8px; border-radius:12px; cursor:pointer; color:var(--qc);
  background:color-mix(in srgb, var(--qc) 10%, var(--card)); border:2px solid transparent; display:grid; gap:2px; min-height:48px; }
.sx-tab small { font-weight:600; font-size:11px; color:var(--fg2); } .sx-tab[aria-selected='true'] { border-color:var(--qc); background:color-mix(in srgb, var(--qc) 22%, var(--card)); }
.sx-tab:focus-visible { outline:2px solid var(--fg); outline-offset:2px; }
.sx-pane { border-left:4px solid var(--qc); padding:2px 0 2px 16px; } .sx-s { margin:0 0 4px; font-weight:700; color:var(--qc); }
.sx-d { margin:0 0 12px; font-size:16px; } .sx-two { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 240px), 1fr)); gap:12px 24px; margin:0 0 12px; }
.sx-two p, .sx-w { margin:0; color:var(--fg2); font-size:14.5px; } .sx-k { margin:0 0 3px !important; font-size:12.5px !important; font-weight:700; color:var(--fg) !important; }
.sx-y { margin:14px 0 10px; font-size:14.5px; color:var(--fg2); } .sx-y b { color:var(--fg); }
.sx-ex { display:flex; flex-wrap:wrap; gap:6px; margin:0 0 12px; } .sx-ex a { display:grid; padding:6px 10px; border-radius:10px; background:var(--bg);
  border:1px solid var(--line); color:var(--fg); text-decoration:none; font-size:13.5px; font-weight:600; } .sx-ex small { font-weight:500; color:var(--muted); font-size:11.5px; }
.dd-cap { margin:0 0 10px; font-size:13px; color:var(--fg2); } .dd-rows { display:grid; gap:12px; } .dd-row.all { padding-top:10px; border-top:1px solid var(--line); } .dd-row.all .dd-l { font-weight:600; font-size:13.5px; color:var(--fg2); }
.dd-row { display:grid; grid-template-columns:104px minmax(0, 1fr) 132px auto; gap:10px; align-items:center; }
.dd-l { font-weight:800; font-size:15px; display:grid; } .dd-l .you { font-size:11px; font-weight:600; color:var(--fg2); }
.dd-trk { position:relative; height:16px; border-radius:8px; background:color-mix(in srgb, var(--fg) 7%, transparent); display:block; }
.dd-trk .fill { position:absolute; inset:0 auto 0 0; border-radius:8px; } .dd-trk .rg { position:absolute; top:5px; height:6px; border-radius:3px; background:var(--fg); opacity:.55; }
.dd-v { display:grid; font-variant-numeric:tabular-nums; } .dd-v b { font-size:17px; } .dd-v small { font-size:11.5px; color:var(--muted); }
.dd-avg { position:absolute; top:0; bottom:0; border-left:2px dashed var(--muted); margin-left:114px; pointer-events:none; width:0; }
.dd-avg span { position:absolute; top:-2px; left:6px; font-size:11.5px; color:var(--muted); white-space:nowrap; font-style:normal; }
.dd-rows { --w:calc(100% - 114px - 142px - 110px); } .dd-avg { left:0; }
.tp-scroll { overflow-x:auto; } .tp-t { width:100%; border-collapse:collapse; background:none; border:0; font-size:14.5px; min-width:520px; }
.tp-t th, .tp-t td { padding:9px 10px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; font-variant-numeric:tabular-nums; }
.tp-t thead th { font-size:12.5px; color:var(--fg2); font-weight:600; } .tp-t tbody th { font-weight:700; } .tp-t small { display:block; font-weight:500; font-size:11.5px; color:var(--muted); }
.tp-t .none { color:var(--muted); font-size:13.5px; } .tp-t th a { color:inherit; } .tp-t .best .ev { margin-top:3px; }
.tp-t .wld { display:flex; gap:2px; height:9px; width:90px; border-radius:5px; overflow:hidden; margin:5px 0 2px; }
.tp-t .wld .w { background:var(--c-good); } .tp-t .wld .d { background:var(--c-neutral); } .tp-t .wld .lo { background:var(--c-bad); }
.cmp-pick { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin:0 0 12px; color:var(--fg2); }
.cmp-pick select { font:inherit; font-weight:700; padding:9px 12px; border-radius:10px; background:var(--bg); color:var(--fg); border:1px solid var(--line); min-height:44px; }
.cmp-row { display:grid; grid-template-columns:minmax(0, 1fr) minmax(120px, 1.1fr) minmax(0, 1fr); gap:10px; align-items:center; padding:9px 0; border-bottom:1px solid var(--line); }
.cmp-row .m { text-align:center; font-size:13px; color:var(--fg2); } .cmp-row b { font-size:18px; font-variant-numeric:tabular-nums; }
.cmp-row .a { text-align:right; } .cmp-row small { display:block; font-size:11.5px; color:var(--muted); }
.cmp-head { font-weight:800; font-size:16px; } .cmp-head .m { font-weight:500; }
.tp-coach { border-left:5px solid var(--qc, var(--c-action)); } .tp-coach .k { margin:0 0 6px; font-size:13px; font-weight:700; color:var(--fg2); display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
.tp-coach h2 { font-size:clamp(18px, 2.2vw, 22px); font-weight:700; } .tp-coach .try { margin:10px 0 0; font-size:16px; }
.card.tp-prev { display:grid; grid-template-columns:minmax(0, 1fr) clamp(150px, 44%, 320px); gap:18px; align-items:start; border-left:5px solid var(--qc); }
.tp-prev h3 { font-size:clamp(26px, 2.3vw, 38px) !important; line-height:1.05; letter-spacing:-.01em; }
.tpf { list-style:none; margin:0 0 12px; padding:0; display:grid; gap:4px; font-size:14.5px; color:var(--fg2); } .tpf b { color:var(--fg); font-size:1.1em; }
.tp-prev h3 { color:var(--qc); } .tp-prev .tpmap { position:relative; width:100%; aspect-ratio:1; border-radius:16px; overflow:hidden; display:grid; grid-template-columns:1fr 1fr; grid-template-rows:1fr 1fr; border:1px solid var(--line); }
.tp-prev .tpmap .q { display:flex; padding:8px 9px; font-style:normal; } .tp-prev .tpmap .q span { font-size:clamp(9.5px, .78vw, 12.5px); font-weight:900; letter-spacing:.05em; text-transform:uppercase; color:var(--qc); }
.tp-prev .tpmap .q.sv, .tp-prev .tpmap .q.cr { justify-content:flex-end; } .tp-prev .tpmap .q.hu, .tp-prev .tpmap .q.cr { align-items:flex-end; }
.tp-prev .tpmap .q.on { background:color-mix(in srgb, var(--qc) 46%, var(--bg)); }
.tp-prev .tpmap::before, .tp-prev .tpmap::after { content:''; position:absolute; border:0 dashed #ffffff8c; z-index:1; }
.tp-prev .tpmap::before { left:50%; top:0; bottom:0; border-left-width:1.5px; } .tp-prev .tpmap::after { top:50%; left:0; right:0; border-top-width:1.5px; }
.tp-prev .tpmap .box { position:absolute; z-index:2; border-radius:8px; background:#3a3a40e0; border:1.5px solid #ffffffc0; display:grid; place-items:center; font-style:normal;
  font-size:clamp(8.5px, .7vw, 11px); font-weight:800; letter-spacing:.05em; text-transform:uppercase; color:#fff; }
.tp-prev .tpmap .q { background:color-mix(in srgb, var(--qc) 26%, var(--bg)); }
.tp-prev .tpmap .dot { position:absolute; z-index:3; width:clamp(14px, 1.2vw, 20px); aspect-ratio:1; transform:translate(-50%, -50%); border-radius:50%; background:#fff; box-shadow:0 0 0 4px #121211; }
@media (max-width:520px) { .card.tp-prev { grid-template-columns:minmax(0, 1fr) 132px; } .tpf { display:none; } }
/* in Home's row on a desktop the card stands tall: the words, then the map across the full width of the card */
@media (min-width:1200px) { .lead3 .card.tp-prev { grid-template-columns:minmax(0, 1fr) clamp(170px, 40%, 260px); align-items:start; gap:14px; } .lead3 .tp-prev .tpmap { aspect-ratio:4 / 3; }
  .lead3 .tp-prev .tpmap .q { padding:8px 9px; } .lead3 .tp-prev .tpmap .q span { font-size:11.5px; letter-spacing:.03em; } .lead3 .tp-prev .tpmap .box { font-size:10.5px; border-radius:8px; }
  .lead3 .tp-prev .tpmap .dot { width:17px; } .lead3 .tpf { grid-template-columns:1fr 1fr; gap:4px 18px; font-size:15.5px; } }
/* big screens: the profile's pictures and numbers at a size that reads from a desk chair */
@media (min-width:1200px) {
  .tp-lead { font-size:clamp(20px, 1.5vw, 25px); max-width:56ch; } .tp-facts li { font-size:15.5px; padding:8px 14px; } .tp-ev, .tp-note { font-size:15px; }
  .tp-sec { padding:26px 28px; border-radius:20px; margin-top:20px; } .tp-sec h2, .pmapw h2, .pfp h2 { font-size:clamp(22px, 1.6vw, 27px); } .tp-sub { font-size:16.5px; } .tp-fine { font-size:14.5px; }
  .tp-two { gap:22px; grid-template-columns:repeat(auto-fit, minmax(min(100%, 480px), 1fr)); }
  .dd-rows { gap:16px; } .dd-row { grid-template-columns:150px minmax(0, 1fr) 200px auto; gap:16px; } .dd-l { font-size:18px; } .dd-l .you { font-size:13px; }
  .dd-trk { height:22px; border-radius:11px; } .dd-trk .fill { border-radius:11px; } .dd-trk .rg { top:7px; height:8px; } .dd-v b { font-size:22px; } .dd-v small { font-size:13.5px; } .dd-cap { font-size:15px; }
  .ev { font-size:13px; padding:4px 11px; } .tp-t { font-size:16px; } .tp-t th, .tp-t td { padding:12px 12px; } .tp-t thead th { font-size:14px; } .tp-t small { font-size:13px; }
  .sx-tab { font-size:17px; padding:14px 10px; } .sx-tab small { font-size:12.5px; } .sx-d { font-size:18px; } .sx-two p, .sx-w, .sx-y { font-size:16px; } .sx-k { font-size:14px !important; }
  .sx-ex a { font-size:15px; padding:8px 12px; } .sx-ex small { font-size:12.5px; } .cmp-row b { font-size:21px; } .cmp-row .m { font-size:15px; } .cmp-row small { font-size:13px; }
  .tp-coach h2 { font-size:clamp(21px, 1.6vw, 26px); } .tp-coach .try { font-size:17.5px; } .tp-h { font-size:24px; margin-top:28px; } .tp-h small { font-size:15px; }
}
@media (max-width:700px) { .tp-t { min-width:0; } .tp-t.stack thead { display:none; } .tp-t.stack tr { display:grid; grid-template-columns:1fr 1fr; gap:2px 12px; padding:12px 0; border-bottom:1px solid var(--line); }
  .tp-t.stack th, .tp-t.stack td { border:0; padding:2px 0; } .tp-t.stack tbody th { grid-column:1 / -1; font-size:15.5px; } .tp-t.stack td[colspan] { grid-column:1 / -1; }
  .tp-t.stack td::before { content:attr(data-l); display:block; font-size:11.5px; color:var(--muted); font-weight:600; } .tp-t.stack td.best { grid-column:1 / -1; }
  .dd-row { grid-template-columns:86px minmax(0, 1fr) auto; } .dd-row .ev { grid-column:2 / -1; justify-self:start; }
  .cmp-row { grid-template-columns:minmax(0, 1fr) minmax(90px, 1fr) minmax(0, 1fr); gap:6px; } .cmp-row b { font-size:16px; } .sx-tabs { grid-template-columns:1fr 1fr; } .tp-sec { padding:16px 14px; border-radius:16px; } }
"""

TIPS = json.dumps({k: {"name": v[0], "short": v[2], "desc": v[3], "plus": v[4], "minus": v[5], "color": COLOR[k]} for k, v in STYLE.items()},
                  separators=(",", ":"))

CARD_JS = r"""
(() => {
  // The profile card: drawn on a canvas here in the browser, saved as a PNG. Nothing is sent anywhere.
  const dlg = document.querySelector('dialog.tp-card'), open = document.querySelector('[data-card-open]');
  if (!dlg || !open) return;
  const D = JSON.parse(dlg.querySelector('.tp-card-data').textContent), cv = dlg.querySelector('canvas'), g = cv.getContext('2d');
  const SIZE = { wide: [1200, 630], tall: [1080, 1350], square: [1080, 1080] }, F = 'system-ui, -apple-system, "Segoe UI", sans-serif';
  const mix = (hex, k) => { const n = parseInt(hex.slice(1), 16), b = [18, 18, 17];
    return 'rgb(' + [n >> 16, (n >> 8) & 255, n & 255].map((c, i) => Math.round(b[i] + (c - b[i]) * k)).join(',') + ')'; };
  const wrap = (text, x, y, w, lh) => { let line = ''; for (const word of text.split(' ')) { const t = line ? line + ' ' + word : word;
      if (g.measureText(t).width > w && line) { g.fillText(line, x, y); y += lh; line = word; } else line = t; }
    if (line) { g.fillText(line, x, y); y += lh; } return y; };
  const round = (x, y, w, h, r) => { g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r); g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath(); };
  const map = (x, y, s) => {
    g.save(); round(x, y, s, s, s * .045); g.clip();
    [['gu', 0, 0], ['sv', 1, 0], ['hu', 0, 1], ['cr', 1, 1]].forEach(([k, i, j]) => { g.fillStyle = mix(D.quads[k][1], k === D.key ? .5 : .24); g.fillRect(x + i * s / 2, y + j * s / 2, s / 2, s / 2); });
    g.restore();
    g.strokeStyle = '#ffffffb0'; g.lineWidth = Math.max(2, s / 220); g.setLineDash([s / 60, s / 70]);
    g.beginPath(); g.moveTo(x + s / 2, y); g.lineTo(x + s / 2, y + s); g.moveTo(x, y + s / 2); g.lineTo(x + s, y + s / 2); g.stroke(); g.setLineDash([]);
    const [b0, b1, b2, b3] = D.box; g.fillStyle = '#3a3a40e6'; g.strokeStyle = '#ffffffd0'; round(x + b0 / 100 * s, y + b1 / 100 * s, (b2 - b0) / 100 * s, (b3 - b1) / 100 * s, s * .02); g.fill(); g.stroke();
    g.fillStyle = '#fff'; g.font = `800 ${s * .034}px ${F}`; g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillText('MASTERS', x + (b0 + b2) / 200 * s, y + (b1 + b3) / 200 * s);
    g.font = `900 ${s * .046}px ${F}`; g.textBaseline = 'alphabetic';
    [['gu', 0, 0], ['sv', 1, 0], ['hu', 0, 1], ['cr', 1, 1]].forEach(([k, i, j]) => { g.fillStyle = D.quads[k][1]; g.textAlign = i ? 'right' : 'left';
      g.fillText(D.quads[k][0].toUpperCase(), x + (i ? s - s * .04 : s * .04), y + (j ? s - s * .045 : s * .085)); });
    const px = x + D.x / 100 * s, py = y + D.y / 100 * s;
    g.fillStyle = '#121211'; g.beginPath(); g.arc(px, py, s * .048, 0, 7); g.fill(); g.fillStyle = '#fff'; g.beginPath(); g.arc(px, py, s * .034, 0, 7); g.fill();
    g.textAlign = 'left';
  };
  const icon = new Image(); icon.onload = () => { if (dlg.open) draw(); }; icon.src = '/icon.svg';
  const draw = () => {
    const shape = dlg.querySelector('[data-card=size]').value, facts = dlg.querySelector('[data-card=facts]').checked, ev = dlg.querySelector('[data-card=evidence]').checked;
    const [W, H] = SIZE[shape]; cv.width = W; cv.height = H;
    // sizes per shape: [name, description, its line, a tendency, its line, the small print, the question, the address]
    const Z = { wide: [78, 26, 36, 22, 31, 16, 30, 26], tall: [104, 34, 46, 30, 42, 22, 42, 34], square: [88, 29, 39, 24, 33, 19, 36, 30] }[shape];
    const bg = g.createRadialGradient(W * .1, 0, 0, W * .1, 0, Math.max(W, H)); bg.addColorStop(0, '#6e2e0f'); bg.addColorStop(.5, '#221310'); bg.addColorStop(1, '#0b0b0c');
    g.fillStyle = bg; g.fillRect(0, 0, W, H);
    const m = Math.round(W * .055), wide = shape === 'wide';
    if (icon.complete && icon.naturalWidth) g.drawImage(icon, m, m, 42, 42); else { g.fillStyle = '#ffc94d'; round(m, m, 42, 42, 10); g.fill(); }
    g.textAlign = 'left'; g.textBaseline = 'alphabetic'; g.fillStyle = '#fff'; g.font = `800 30px ${F}`; g.fillText('Thought Coach', m + 56, m + 31);
    const colW = wide ? W * .5 - m : W - 2 * m; let y = m + 104;
    g.fillStyle = '#ffffffb0'; g.font = `700 21px ${F}`; g.fillText('MY THINKING STYLE', m, y); y += Z[0] * .98;
    g.fillStyle = D.color; g.font = `900 ${Z[0]}px ${F}`; g.fillText('The ' + D.name, m, y); y += Z[2] * 1.45;
    g.fillStyle = '#ffffffe6'; g.font = `600 ${Z[1]}px ${F}`; y = wrap(D.desc, m, y, colW, Z[2]) + 6;
    // the foot of the card is kept clear: the question and the address
    const foot = wide ? H - m - 6 : H - m - Z[7] - 14;
    const text = (facts ? D.facts.length * (Z[4] + 4) + 12 : 0) + (ev ? Z[5] * 1.6 + 10 : 0);
    if (wide) { const s = H - 2 * m - 64; map(W - m - s, m + 6, s); }
    else { const s = Math.max(200, Math.min(W - 2 * m, foot - Z[6] - 36 - text - y - 24)); map((W - s) / 2, y, s); y += s + Z[4] + 14; }
    if (facts) { g.font = `600 ${Z[3]}px ${F}`; for (const f of D.facts) { g.fillStyle = D.color; g.fillText('•', m, y); g.fillStyle = '#ffffffd9'; y = wrap(f, m + 26, y, colW - 26, Z[4]) + 4; } y += 6; }
    if (ev) { g.fillStyle = '#ffffff8c'; g.font = `500 ${Z[5]}px ${F}`; g.fillText(`${D.decisions} recorded decisions · ${D.games} games · a description, not a rating`, m, y + 4); }
    g.fillStyle = '#fff'; g.font = `800 ${Z[6]}px ${F}`; g.fillText("What's your thinking style?", m, foot);
    g.fillStyle = '#ffb067'; g.font = `800 ${Z[7]}px ${F}`;
    if (wide) { g.textAlign = 'right'; g.fillText('thoughtcoach.org', W - m, foot); g.textAlign = 'left'; } else g.fillText('thoughtcoach.org', m, foot + Z[7] + 12);
  };
  open.addEventListener('click', () => { draw(); dlg.showModal ? dlg.showModal() : dlg.setAttribute('open', ''); });
  dlg.querySelectorAll('[data-card]').forEach(c => c.addEventListener('input', draw));
  dlg.querySelector('[data-card-close]').addEventListener('click', () => dlg.close ? dlg.close() : dlg.removeAttribute('open'));
  dlg.querySelector('[data-card-save]').addEventListener('click', () => { const a = document.createElement('a');
    a.download = `thought-coach-${D.name.toLowerCase()}.png`; a.href = cv.toDataURL('image/png'); a.click();
    try { navigator.sendBeacon('/api/event', 'profile_card'); } catch (e) {} });
})();
"""

JS = CARD_JS + "(() => { const TIPS = " + TIPS + """;
  // Wherever a style is named: its summary on hover or keyboard focus, and on tap where a tap does nothing else.
  const tip = document.createElement('div'); tip.className = 'stip'; tip.setAttribute('role', 'tooltip'); tip.hidden = true; document.body.appendChild(tip);
  const esc = (x) => String(x).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  let shown = null, at = 0;
  const hide = () => { tip.hidden = true; shown = null; };
  const show = (el) => {
    const t = TIPS[el.dataset.styleTip]; if (!t) return;
    tip.style.setProperty('--qc', t.color);
    const who = (x) => esc(x).replace(/(^|[^a-z])(your opponent(?:&#39;s)?|your own|yours|your(?= (?:ideas?|moves?|plans?|candidates?)(?![a-z]))|theirs|their)(?![a-z])/gi, (m, pre, w) => `${pre}<b class="${/^you/i.test(w) && !/opponent/i.test(w) ? 'w-me' : 'w-them'}" style="display:inline;font-size:inherit">${w}</b>`);
    tip.innerHTML = `<b>${esc(t.name)}</b><span class="s">${who(t.short)}</span><p>${who(t.desc)}</p>`
      + `<p class="pm"><i class="pl">+</i>${esc(t.plus)}</p><p class="pm"><i class="mi">&minus;</i>${esc(t.minus)}</p>`;
    tip.hidden = false; shown = el; at = Date.now();
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight, pad = 10;
    let x = Math.min(Math.max(pad, r.left + r.width / 2 - w / 2), innerWidth - w - pad);
    let y = r.bottom + 8; if (y + h > innerHeight - pad) y = Math.max(pad, r.top - h - 8);
    tip.style.left = x + 'px'; tip.style.top = y + 'px';
  };
  const hover = matchMedia('(hover: hover)').matches;
  document.querySelectorAll('[data-style-tip]').forEach((el) => {
    if (hover) { el.addEventListener('mouseenter', () => show(el)); el.addEventListener('mouseleave', hide); }
    el.addEventListener('focus', () => show(el)); el.addEventListener('blur', hide);
    const plain = !el.closest('a, button') || el.classList.contains('pmq');  // a tap on a link or tab keeps its own job
    // (a tap focuses first, which already showed it: only a later tap closes it)
    if (plain) el.addEventListener('click', (e) => { e.stopPropagation(); if (shown !== el) show(el); else if (Date.now() - at > 400) hide(); });
  });
  addEventListener('scroll', () => { if (Date.now() - at > 400) hide(); }, { passive: true, capture: true }); addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
  document.addEventListener('click', () => { if (shown && !hover) hide(); });
})();
""" + """
(() => {
  // The four styles: one at a time.
  document.querySelectorAll('.sx').forEach((s) => {
    const tabs = [...s.querySelectorAll('.sx-tab')], panes = [...s.querySelectorAll('.sx-pane')];
    const show = (k) => { tabs.forEach(t => t.setAttribute('aria-selected', String(t.dataset.k === k))); panes.forEach(p => { p.hidden = p.dataset.k !== k; }); };
    tabs.forEach(t => t.addEventListener('click', () => show(t.dataset.k)));
    if (!tabs.some(t => t.getAttribute('aria-selected') === 'true') && tabs[0]) show(tabs[0].dataset.k);
  });
  // Compare two styles.
  document.querySelectorAll('.cmp').forEach((s) => {
    const D = JSON.parse(s.querySelector('.cmp-data').textContent), a = s.querySelector('[data-cmp=a]'), b = s.querySelector('[data-cmp=b]'), out = s.querySelector('.cmp-out');
    const pc = (x) => x == null ? '–' : Math.round(x * 100) + '%', esc = (x) => String(x).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
    const ROWS = [['Recorded decisions made this way', x => x.n ? String(x.n) : '–', x => x.n ? x.dgames + ' games' : ''],
      ['Decisions that went wrong', x => x.n ? pc(x.rate) : '–', () => 'lower is better'], ['Win chance lost per decision', x => x.n ? (x.loss * 100).toFixed(1) + '%' : '–', () => 'engine estimate'],
      ["Engine's best among your candidates", x => x.n ? pc(x.found) : '–', () => ''], ['Good candidate recorded, then dropped', x => x.n ? pc(x.rejected) : '–', () => ''],
      ['Time per decision', x => x.n && x.time != null ? Math.round(x.time) + ' s' : '–', () => ''], ['Games played mostly this way', x => String(x.games), () => ''],
      ['Points scored', x => x.games ? pc(x.score) : '–', x => x.games && x.expected != null ? 'ratings predicted ' + pc(x.expected) : ''],
      ['Accuracy in those games', x => x.games ? pc(x.acc) : '–', () => '']];
    const draw = () => { const A = D[a.value], B = D[b.value];
      out.innerHTML = `<div class="cmp-row cmp-head"><span class="a" style="color:${A.color}">${esc(A.name)}</span><span class="m"></span><span style="color:${B.color}">${esc(B.name)}</span></div>`
        + ROWS.map(([label, v, sub]) => `<div class="cmp-row"><span class="a"><b>${v(A)}</b><small>${sub(A)}</small></span><span class="m">${label}</span><span><b>${v(B)}</b><small>${sub(B)}</small></span></div>`).join('')
        + ((A.n < 20 || B.n < 20) ? '<p class="tp-fine">One of these has under 20 recorded decisions: too few to read a difference into.</p>' : ''); };
    const ks = Object.keys(D).sort((x, y) => D[y].n - D[x].n); a.value = ks[0]; b.value = ks[1];
    a.addEventListener('change', draw); b.addEventListener('change', draw); draw();
  });
})();
"""
