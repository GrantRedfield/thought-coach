"""The Thinking Profile: how you approach decisions, and which approach has gone best for you.

A destination of its own (it used to be a section of Progress). Three depths, top to bottom: who you are on the map in
a sentence; the map, the fingerprint and the four styles to explore; then the deep dive, where every finding carries
how far it can be trusted and most, for a new player, honestly say "not enough yet". Styles are descriptions of
recorded behaviour, never grades: no corner is better, and moving on the map is a change, not an improvement.
"""

from __future__ import annotations

import html
import json

from . import progress_tab as progress, style, styledeep as deep, ui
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


def name_of(prof: dict) -> tuple | None:
    if not all(prof.get(ax, {}).get("n") for ax in style.AXES):
        return None
    return style.corner(prof["breadth"]["mean"], prof["their_first"]["mean"])


def identity(prof: dict, talk: dict | None, decs: list[dict]) -> str:
    """Level 1: the style in a sentence, what it rests on, and whether it has settled."""
    st = name_of(prof)
    if not st:
        return ("<section class='tp-id'><p class='tp-eyebrow'>Your thinking profile</p><h1>Still taking shape</h1>"
                "<p class='tp-lead'>Your style shows once your arrows cover enough decisions. Draw each move you consider, "
                "and what your opponent wants, in rapid or classical games.</p></section>")
    settled = all(prof[ax].get("label") for ax in style.AXES)
    games = max(prof[ax]["games"] for ax in style.AXES)
    b, t = prof["breadth"], prof["their_first"]
    facts = [f"3 or more candidates on <b>{b['mean']:.0%}</b> of decisions",
             f"their idea first on <b>{t['mean']:.0%}</b>"]
    if talk and talk.get("label"):
        facts.append(f"<b>{talk['mean']:.0%}</b> of what you say is lines, not verdicts")
    state = ("Settled enough to name" if settled else
             f"Still developing: it takes {style.MIN_MOVES} recorded decisions over {style.MIN_GAMES} games to settle")
    return (f"<section class='tp-id' style='--qc:{COLOR[st[1]]}'><p class='tp-eyebrow'>Your thinking profile · beta</p>"
            f"<h1>The {_e(st[0])}</h1><p class='tp-lead'>{_e(st[3])}</p>"
            f"<ul class='tp-facts'>{''.join(f'<li>{f}</li>' for f in facts)}</ul>"
            f"<p class='tp-ev'>{_e(state)} · {games} rapid or classical game{'s' * (games != 1)} · {b['n']} recorded decisions</p>"
            "<p class='tp-note'>This describes how you have been deciding, from your arrows. It is not a fixed type, "
            "and no style is better than another.</p></section>")


def preview(prof: dict) -> str:
    """Home's compact card: the style, one line, a small map, and the way in."""
    st = name_of(prof)
    if not st:
        return ""
    x, y = progress._xy(prof["breadth"]["mean"], prof["their_first"]["mean"])
    quads = "".join(f"<i class='q {k}' style='--qc:{COLOR[k]}'></i>" for k in ("gu", "sv", "hu", "cr"))
    return (f"<a class='card tp-prev' href='#profile' data-open-tab='profile' style='--qc:{COLOR[st[1]]}'>"
            f"<div><p class='k'>Your thinking style</p><h3>The {_e(st[0])}</h3><p class='b'>{_e(st[3])}</p>"
            f"<span class='go'>Explore your Thinking Profile</span></div>"
            f"<div class='tpmap' aria-hidden='true'>{quads}<i class='dot' style='left:{x:.0f}%;top:{y:.0f}%'></i></div></a>")


def explorer(decs: list[dict], dec: dict, by_game: dict, usual: str | None) -> str:
    """The four styles, one at a time: what it is, what it's good for, what it costs, and your own decisions made
    that way."""
    tabs, panes = [], []
    for k in ("gu", "sv", "hu", "cr"):
        name, _, short, desc, plus, minus = STYLE[k]
        c = dec["corners"][k]
        tabs.append(f"<button type='button' class='sx-tab' data-k='{k}' style='--qc:{COLOR[k]}' aria-selected='{str(k == usual).lower()}'>"
                    f"{_e(name)}{'<small>your usual</small>' if k == usual else ''}</button>")
        if c["n"]:
            ci = f" (likely between {c['ci'][0]:.0%} and {c['ci'][1]:.0%})" if c.get("ci") else ""
            yours = (f"<p class='sx-y'><b>{c['n']}</b> of your recorded decisions were made this way, in {c['games']} "
                     f"game{'s' * (c['games'] != 1)}. <b>{c['costly']}</b> went wrong ({_pc(c['rate'])}){ci}; across all your "
                     f"decisions it's {_pc(dec['all']['rate'])}.</p>")
            ex = "".join(f"<a href='{_e(game_url(d['game']))}'>{_e(d['label'])}<small>{'cost ' + format(d['loss'], '.0%') if d['costly'] else 'held'}</small></a>"
                         for d in c["moves"][:5])
            yours += f"<p class='sx-k'>Decisions of yours made this way</p><div class='sx-ex'>{ex}</div>" if ex else ""
        else:
            yours = "<p class='sx-y'>None of your recorded decisions has been made this way yet.</p>"
        played = by_game["styles"][k]["games"]
        link = (f"<a class='u-btn' href='#games' data-open-tab='games' data-game-style='{k}'>Your {played} game{'s' * (played != 1)} "
                f"played mostly this way</a>" if played else "")
        panes.append(f"<div class='sx-pane' data-k='{k}' style='--qc:{COLOR[k]}'{'' if k == usual else ' hidden'}>"
                     f"<p class='sx-s'>{_e(short)}</p><p class='sx-d'>{_e(desc)}</p>"
                     f"<div class='sx-two'><div><p class='sx-k'>What it's good for</p><p>{_e(plus)}</p></div>"
                     f"<div><p class='sx-k'>What it can cost</p><p>{_e(minus)}</p></div></div>"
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
    top = max([c["ci"][1] if c.get("ci") else (c["rate"] or 0) for c in dec["corners"].values()] + [al["rate"] or 0, 0.2]) * 1.08
    rows = []
    for k in ("gu", "sv", "hu", "cr"):
        c = dec["corners"][k]
        mark = "<small class='you'>your usual</small>" if k == usual else ""
        val = (f"<b>{_pc(c['rate'])}</b><small>{c['costly']} of {c['n']} · {c['games']} games</small>" if c["n"] else "<small>none yet</small>")
        rows.append(f"<div class='dd-row'><span class='dd-l' style='color:{COLOR[k]}'>{_e(deep.NAME[k])}{mark}</span>"
                    f"{_bar(c['rate'] if c['n'] else None, c.get('ci'), top, COLOR[k])}<span class='dd-v'>{val}</span>{badge(c['state'])}</div>")
    rows.append(f"<div class='dd-row all'><span class='dd-l'>All your decisions</span>{_bar(al['rate'], None, top, 'var(--c-neutral)')}"
                f"<span class='dd-v'><b>{_pc(al['rate'])}</b><small>{al['costly']} of {al['n']} · {al['games']} games</small></span><span></span></div>")
    best = dec["best"]
    if best and best != usual:
        head = (f"Your usual style is <b style='color:{COLOR[usual]}'>{deep.NAME[usual]}</b>. Your "
                f"<b style='color:{COLOR[best]}'>{deep.NAME[best]}</b>-like decisions have gone wrong least often." if usual else
                f"Your <b style='color:{COLOR[best]}'>{deep.NAME[best]}</b>-like decisions have gone wrong least often.")
    elif best:
        head = f"Your usual style, <b style='color:{COLOR[best]}'>{deep.NAME[best]}</b>, is also the one that has gone wrong least often."
    else:
        head = "No way of deciding has clearly gone better than the others for you yet."
    how = ("<p>Each recorded decision outside time trouble is put in the corner it was made in: three or more ideas drawn "
           "or not, their idea drawn first or yours. That uses only what you recorded, never how the move turned out. A "
           "decision “went wrong” when the move cost 5% or more of your win chance (engine estimate).</p>"
           "<p>The shaded range on each bar is where the rate likely sits (80%), found by resampling whole games, because "
           "decisions from one game are not independent. The label says how far the difference from your other decisions "
           f"can be trusted. {dec['examined']} comparisons were looked at here, so one of them looking good by chance is "
           "expected: a single promising pattern is a thing to try, not a proven result.</p>"
           "<p>The positions differ too: you may think like a Guardian mostly when the position is simpler. An association, "
           "not proof that deciding that way causes better moves.</p>")
    return ("<section class='tp-sec dd'><h2>Which way of thinking works best for you?</h2>"
            f"<p class='tp-sub'>{head}</p><p class='dd-cap'>How often decisions made each way went wrong (lower is better)</p>"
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
    head = "".join(f"<th>{ {'won': 'Games you won', 'draw': 'Games you drew', 'lost': 'Games you lost'}[r] }"
                   f"<small>{br[r]['games']} game{'s' * (br[r]['games'] != 1)} · {br[r]['n']} decisions</small></th>" for r in have)
    lines = [("wide", "Three or more ideas drawn"), ("their", "Their idea drawn first"),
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
                    f"<td data-l='3+ ideas'>{_pc(c['wide'])}</td><td data-l='Their idea first'>{_pc(c['their'])}</td><td class='best' data-l='What has worked'>{best}</td></tr>")
    p = clock["pressed"]
    if p["n"]:
        rows.append(f"<tr><th>Under 30 seconds<small>{p['n']} decisions · {p['games']} games</small></th><td data-l='Went wrong'>{_pc(p['rate'])}</td>"
                    f"<td data-l='3+ ideas'>{_pc(p['wide'])}</td><td data-l='Their idea first'>{_pc(p['their'])}</td><td class='best' data-l='What has worked'><span class='none'>Not compared</span></td></tr>")
    if not rows:
        return ""
    return ("<section class='tp-sec'><h2>How your thinking changes with the situation</h2>"
            "<p class='tp-sub'>The middle columns show how you adapt: how often you look wide, and how often you start with "
            "their idea. The last column names an approach only when your own decisions support it.</p>"
            "<div class='tp-scroll'><table class='tp-t stack'><thead><tr><th>Situation</th><th>Went wrong</th><th>3+ ideas</th>"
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
            "<p><a class='u-btn go' href='/training/'>Practice this approach</a> <a class='u-btn' href='/puzzles/'>Master puzzles</a></p></section>")


def panel(slow: list[dict], srows: list[dict]) -> str:
    """The whole Thinking Profile tab."""
    prof = style.profile(slow) if slow else {}
    if not slow or not any(prof.get(ax, {}).get("n") for ax in style.AXES):
        return ("<div class='pempty'><b>Your Thinking Profile starts with your first rapid game</b>It is built from the arrows "
                "you draw and the order you draw them in. Play 10+0 or slower with the extension on.</div>")
    talk = style.talk_profile(slow)
    decs = deep.decisions(slow)
    dec, bg = deep.by_decision(decs), deep.by_game(slow, srows)
    st = name_of(prof)
    usual = st[1] if st else None
    deepdive = (works(dec, usual) + situations(deep.by_context(decs), deep.under_clock(decs)) + outcomes(deep.by_result(decs))
                + results(bg) + compare(dec, bg))
    masters = ("<section class='tp-sec'><h2>You and the masters</h2><p class='tp-sub'>The grey box on the map and the bands on the "
               "strips are where most masters sit, pooled across many games. They are a reference, not a target: masters "
               "differ from each other, this set doesn't cover every strong way of thinking, and sharing a style with them "
               "says nothing about strength.</p></section>")
    return (identity(prof, talk, decs)
            + "<div class='tp-two'>" + progress.style_trail(slow, srows) + progress.fingerprint(slow) + "</div>"
            + explorer(decs, dec, bg, usual)
            + "<h2 class='tp-h'>The deep dive<small>which way of thinking works for you</small></h2>"
            + coach(deep.synthesis(prof, dec)) + deepdive + masters)


CSS = """
.tp-id { padding:6px 0 10px; } .tp-eyebrow { margin:0 0 6px; font-size:13px; color:var(--fg2); font-weight:600; }
.tp-id h1 { margin:0 0 8px; font-size:clamp(34px, 6vw, 60px); line-height:1.02; letter-spacing:-.02em; color:var(--qc, var(--fg)); }
.tp-lead { margin:0 0 12px; font-size:clamp(17px, 2vw, 21px); line-height:1.4; max-width:44ch; }
.tp-facts { list-style:none; margin:0 0 12px; padding:0; display:flex; flex-wrap:wrap; gap:8px; }
.tp-facts li { padding:6px 12px; border-radius:999px; background:var(--card); border:1px solid var(--line); font-size:14px; color:var(--fg2); }
.tp-facts b { color:var(--fg); } .tp-ev { margin:0 0 4px; font-size:13.5px; color:var(--fg2); } .tp-note { margin:0; font-size:13.5px; color:var(--muted); }
.tp-two { display:grid; gap:16px; grid-template-columns:repeat(auto-fit, minmax(min(100%, 380px), 1fr)); align-items:start; margin:18px 0 0; }
.tp-two > section { margin:0 !important; }
.tp-sec { background:var(--card); border:1px solid var(--line); border-radius:18px; padding:18px 20px; margin:16px 0 0; }
.tp-sec h2, .pmapw h2, .pfp h2 { margin:0 0 6px; font-size:clamp(19px, 2.2vw, 23px); line-height:1.25; text-transform:none; letter-spacing:0; color:var(--fg); font-weight:700; } .tp-sub { margin:0 0 14px; color:var(--fg2); font-size:15px; max-width:70ch; }
.tp-fine { margin:10px 0 0; font-size:13px; color:var(--muted); max-width:74ch; }
.tp-h { margin:34px 0 0; font-size:clamp(24px, 3vw, 32px); letter-spacing:-.01em; } .tp-h small { display:block; font-size:15px; font-weight:500; color:var(--fg2); letter-spacing:0; }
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
.card.tp-prev { display:grid; grid-template-columns:minmax(0, 1fr) 96px; gap:14px; align-items:center; border-left:5px solid var(--qc); }
.tp-prev h3 { color:var(--qc); } .tp-prev .tpmap { position:relative; width:96px; height:96px; border-radius:12px; overflow:hidden; display:grid; grid-template-columns:1fr 1fr; grid-template-rows:1fr 1fr; }
.tp-prev .tpmap .q { display:block; }
.tp-prev .tpmap .q { background:color-mix(in srgb, var(--qc) 26%, var(--bg)); }
.tp-prev .tpmap .dot { position:absolute; width:14px; height:14px; margin:-7px 0 0 -7px; border-radius:50%; background:#fff; box-shadow:0 0 0 3px #0008; }
@media (max-width:700px) { .tp-t { min-width:0; } .tp-t.stack thead { display:none; } .tp-t.stack tr { display:grid; grid-template-columns:1fr 1fr; gap:2px 12px; padding:12px 0; border-bottom:1px solid var(--line); }
  .tp-t.stack th, .tp-t.stack td { border:0; padding:2px 0; } .tp-t.stack tbody th { grid-column:1 / -1; font-size:15.5px; } .tp-t.stack td[colspan] { grid-column:1 / -1; }
  .tp-t.stack td::before { content:attr(data-l); display:block; font-size:11.5px; color:var(--muted); font-weight:600; } .tp-t.stack td.best { grid-column:1 / -1; }
  .dd-row { grid-template-columns:86px minmax(0, 1fr) auto; } .dd-row .ev { grid-column:2 / -1; justify-self:start; }
  .cmp-row { grid-template-columns:minmax(0, 1fr) minmax(90px, 1fr) minmax(0, 1fr); gap:6px; } .cmp-row b { font-size:16px; } .sx-tabs { grid-template-columns:1fr 1fr; } .tp-sec { padding:16px 14px; border-radius:16px; } }
"""

JS = """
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
