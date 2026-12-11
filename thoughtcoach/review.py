"""The game review page: one synchronized board and a coaching workspace around it.

  summary     the coaching summary (coach.py): one focus for the next game, what went well, the decisions
              that mattered, and the headline numbers with their denominators
  workspace   one board for the whole page (left on desktop, sticky): move navigation, critical moments, the
              evaluation, arrows grouped by category; and beside it what the review says about the selected
              position: coaching, recorded thinking, engine analysis, the move list
  report      the Thinking Report: the review's findings by subject, every row opening its position on the board
  analysis    deeper material: the game chart, time, the questions with their positions, how the numbers are made

Every element that refers to a position sets the same board (data-pos). Everything is read from the gap report,
the engine analysis and the recording: no engine work and no judgement here beyond what those files hold.
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import quote

import chess
import chess.svg

from . import coach, depth as depth_mod, lab, questions, sharing, timing
from . import why as why_mod
from .critical import pick
from .dashboard import CSS as DASH_CSS, JS as DASH_JS, SHORT, game_chart, time_card
from .fmt import THEME_BUTTON, THEME_HEAD, game_url, home_url, pct, pts

CATS = [  # key, label, colour, dash, on by default
    ("cand", "Your candidates", "#15781B", "", True),
    ("idea", "Their ideas you noted", "#e8590c", "7 5", True),
    ("best", "Engine's best move", "#3987e5", "", True),
    ("reply", "Their best reply", "#c92a2a", "2 4", True),
    ("threat", "Their threat before your move", "#a61e4d", "1 5", False),
]


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _sans(line: str) -> list[str]:
    return [w for w in (re.sub(r"^\d+\.+", "", w) for w in (line or "").split()) if w]


def _line(fen: str, line_san: str, limit: int = 10) -> list[dict]:
    """A variation as positions: [{"san", "fen", "uci"}], from the position before the first move."""
    board, out = chess.Board(fen), []
    for san in _sans(line_san)[:limit]:
        try:
            mv = board.parse_san(san)
        except ValueError:
            break
        label = (f"{board.fullmove_number}." if board.turn == chess.WHITE else f"{board.fullmove_number}...") + san
        board.push(mv)
        out.append({"san": label, "fen": board.fen(), "uci": mv.uci()})
    return out


def _said(window: dict | None, tone: dict | None) -> list[str]:
    out = []
    for s in (window or {}).get("shapes", []):
        u = (s.get("utterance") or "").strip()
        if u and u not in out:
            out.append(u)
    q = (tone or {}).get("quote")
    if q and q not in out:
        out.insert(0, q)
    return out[:6]


def _shapes(window: dict | None, kind: str) -> list[list[str]]:
    out = []
    for s in (window or {}).get("shapes", []):
        if s.get("kind") == kind and s.get("from") and s.get("to") and [s["from"], s["to"]] not in out:
            out.append([s["from"], s["to"]])
    return out


def _circles(window: dict | None) -> list[str]:
    out = []
    for s in (window or {}).get("shapes", []):
        if s.get("kind") in ("key_square", "worst_piece") and s.get("from") and s["from"] not in out:
            out.append(s["from"])
    return out


def _events(window: dict | None, m: dict) -> dict:
    """What was recorded at one move, as it happened: {"cands": [...], "ideas": [...], "quotes": [...], "order": [...]}.
    Only what is in the recording: each move the first time it appears (an arrow or words before a piece merely held
    over a square), each thing said once, and the move played last. Nothing is filled in between."""
    cands, ideas, quotes, order = {}, {}, [], []
    for s in sorted((window or {}).get("shapes", []), key=lambda s: s.get("drawn_s") if s.get("drawn_s") is not None else 0):
        t, src = s.get("drawn_s"), s.get("source", "arrow")
        u = (s.get("utterance") or "").strip()
        if src == "voice" and u and u not in [q["text"] for q in quotes]:
            quotes.append({"text": u, "t": t})
            order.append({"k": "said", "text": u, "t": t})
        if s.get("kind") not in ("candidate", "opponent_idea") or not (s.get("from") and s.get("to") and s.get("legal") and s.get("move_san")):
            continue
        uci, how = s["from"] + s["to"], {"voice": "said", "hover": "hover"}.get(src, "arrow")
        book = cands if s["kind"] == "candidate" else ideas
        if uci not in book:
            book[uci] = {"san": s["move_san"], "uci": uci, "how": [how], "t": t}
            order.append({"k": "cand" if s["kind"] == "candidate" else "idea", "san": s["move_san"], "uci": uci, "how": how, "t": t})
        elif how not in book[uci]["how"]:
            book[uci]["how"].append(how)
            if how != "hover" and book[uci]["how"][0] == "hover":   # held first, then drawn or said: it counts as that
                next(o for o in order if o.get("uci") == uci and o["k"] != "said")["how"] = how
    for b in (cands, ideas):
        for v in b.values():
            v["how"] = [h for h in v["how"] if h != "hover"] or ["hover"]
    if order and m.get("move_san"):
        order.append({"k": "played", "san": m["move_san"], "t": m.get("own_time_s")})
    return {"cands": list(cands.values()), "ideas": list(ideas.values()), "quotes": quotes[:6], "order": order}


def decision(m: dict, rec: dict, window: dict | None, tone: dict | None, white: bool, crit: dict | None,
             thresholds: dict | None = None, next_san: str | None = None) -> dict:
    """Everything the page shows for one of your moves (the position before it)."""
    label = f"{m['move_number']}{'.' if white else '...'} {m['move_san']}"
    table = lab.rows(m, rec, thresholds or {})
    cls = lab.classify(m, rec, thresholds or {}, label, crit, next_san, table)
    cmp_rows = [{"san": r["san"], "uci": r["uci"], "wp": r["wp"], "diff": r["diff"], "tier": r["tier"], "first": r["first"],
                 "played": r["played"], "how": r["how"], "line": _line(m["fen"], r["line_san"], 8)} for r in table["rows"]]
    # the moves that matter most first: good ones and the move played, then the most drawn (the board shows the top few)
    legal = [d for d in m.get("drawn_candidates") or [] if d.get("legal") and d.get("move_uci")]
    legal.sort(key=lambda d: (not d.get("engine_candidate"), not d.get("played"), -(d.get("times_drawn") or 1)))
    cands = [[d["move_uci"][:2], d["move_uci"][2:4]] for d in legal]
    engine = [{"san": c["move_san"], "wp": c.get("wp"), "line": _line(m["fen"], c.get("line_san") or c["move_san"])}
              for c in (rec.get("candidates") or [])[:3]]
    best_uci = (rec.get("candidates") or [{}])[0].get("move_uci")
    played = rec.get("move_uci") or ""
    reply = m.get("reply") or {}
    threat = (rec.get("threat") or {})
    q3 = m.get("q3") or {}
    drawn_sans = {d["move_san"] for d in m.get("drawn_candidates") or [] if d.get("legal")}
    loss = m.get("wp_loss") or 0
    return {
        "ply": m["ply"], "label": label, "played": played, "best": best_uci, "cands": cands, "depth": depth_mod.words(m.get("depth")),
        "ideas": _shapes(window, "opponent_idea"), "circles": _circles(window),
        "threat": threat.get("move_uci") if q3.get("status") in ("spotted", "handled", "not_drawn") else None,
        "threat_san": q3.get("threat_san"), "reply": reply or None, "said": _said(window, tone),
        "drawn": [d["move_san"] for d in m.get("drawn_candidates") or [] if d.get("legal")],
        "noted": m.get("drawn_opponent_ideas") or [],
        "wp_before": m["wp_before"], "wp_after": m["wp_after"], "loss": loss, "costly": bool(m.get("mistake")),
        "gap": SHORT.get(m.get("gap"), "") if m.get("mistake") else "",
        "time": m.get("time_spent_pgn"), "engine": engine,
        "played_line": _line(m["fen"], rec.get("played_line_san") or ""),
        "why": why_mod.better(m, rec),  # on a costly move: why the engine's choice was better, from its two lines
        "cls": cls, "cmp": cmp_rows, "held": table["held"], "rec": _events(window, m),
        "tl": {"n": sum(1 for r in table["rows"] if r["how"] and r["how"] != ["hover"]),
               "strong": any(r["how"] and r["tier"] == "strong" for r in table["rows"]), "ev": lab._evidence(m),
               "q3": ({"spotted": "met" if not m.get("mistake") else "open", "handled": "quiet",
                       "not_drawn": "quiet" if not m.get("mistake") else "open"}.get(q3.get("status"))),
               "crit": bool(crit and crit.get("critical") and not crit.get("obvious")), "clock": m.get("clock_before")},
    }


def _positions(game, analysis: dict) -> tuple[list[str], list[str], list[str]]:
    """FENs after 0..N plies, the SAN labels and the UCI moves of the whole game."""
    if game is not None:
        board = game.board()
        fens, sans, ucis = [board.fen()], [], []
        for mv in game.mainline_moves():
            sans.append((f"{board.fullmove_number}." if board.turn == chess.WHITE else f"{board.fullmove_number}...") + board.san(mv))
            ucis.append(mv.uci())
            board.push(mv)
            fens.append(board.fen())
        return fens, sans, ucis
    # (no game record: the positions the analysis has, in order)
    recs = [r for r in analysis.get("moves", []) if r.get("fen") and r.get("move_uci")]
    fens, sans, ucis = [], [], []
    for r in recs:
        b = chess.Board(r["fen"])
        fens.append(r["fen"]); sans.append(f"{r['move_number']}{'.' if b.turn else '...'}{r['move_san']}"); ucis.append(r["move_uci"])
    if recs:
        b = chess.Board(recs[-1]["fen"]); b.push_uci(recs[-1]["move_uci"]); fens.append(b.fen())
    return fens, sans, ucis


def _stats_html(stats: list[dict]) -> str:
    return "".join(
        f"<div class='st' title='{_e(s.get('tip', ''))}'><b>{_e(s['value'])}</b><span>{_e(s['label'])}"
        + ("<em>small sample</em>" if s.get("small") else "") + "</span></div>" for s in stats)


def _segbar(title: str, segs: list[tuple[str, str, list[int]]]) -> str:
    """A bar in parts, each a button that lists its decisions: [(label, tone, positions)]. Parts with nothing in them
    are left out of the bar and named after it, so a zero is said and not drawn as a sliver."""
    total = sum(len(p) for _, _, p in segs)
    if not total:
        return ""
    bar = "".join(f"<i class='t-{tone}' style='flex-grow:{len(ps)}'></i>" for _, tone, ps in segs if ps)
    keys = "".join(f"<button type='button' class='segb' data-seg='{','.join(map(str, ps))}' data-label='{_e(label)}' aria-expanded='false'>"
                   f"<i class='t-{tone}'></i><b>{len(ps)}</b><span>{_e(label)}</span></button>" for label, tone, ps in segs if ps)
    none = [label for label, _, ps in segs if not ps]
    return (f"<div class='segwrap'><p class='segt'>{_e(title)} <small>of {total}</small></p><div class='seg' aria-hidden='true'>{bar}</div>"
            f"<div class='segleg' role='group' aria-label='{_e(title)}'>{keys}</div>"
            + (f"<p class='segnone'>None this game: {_e('; '.join(none).lower())}.</p>" if none else "") + "</div>")


STYLE_COLOR = {"sv": "#20c997", "cr": "#fd7e14", "gu": "#339af0", "hu": "#e64980"}   # as on the Thinking Profile (thinking.COLOR)
HIST_SHORT = {"rejected": "Strong candidate passed over", "not_recorded": "Strong move not among the recorded candidates",
              "resource": "Their strongest reply not recorded", "threat_seen": "Threat recorded, not dealt with"}


def _rows(rows: list[tuple[int | None, str]], limit: int = 6, none: str = "Nothing to show for this game.") -> str:
    """Rows that open their position; past `limit` the rest wait behind "Show all N"."""
    one = lambda p, t: f"<button type='button' class='row' data-pos='{p}'>{t}</button>" if p is not None else f"<p class='row'>{t}</p>"  # noqa: E731
    if not rows:
        return f"<p class='quiet'>{none}</p>"
    head = "".join(one(p, t) for p, t in rows[:limit])
    rest = "".join(one(p, t) for p, t in rows[limit:])
    return head + (f"<details class='u-more'><summary>Show all {len(rows)}</summary><div>{rest}</div></details>" if rest else "")


def _block(title: str, stat: str, body: str, intro: str = "") -> str:
    return (f"<section class='dblock'><h3>{_e(title)}{f' <small>{stat}</small>' if stat else ''}</h3>"
            + (f"<p class='intro'>{intro}</p>" if intro else "") + body + "</section>")


def _gcard(key: str, title: str, body: str, wide: bool = False) -> str:
    return f"<section class='gcard{' wide' if wide else ''}' id='g-{key}'><h3>{_e(title)}</h3>{body}</section>"


def _big(value: str, label: str, sub: str = "") -> str:
    return f"<div class='gstat'><b>{_e(value)}</b><span>{_e(label)}</span>{f'<small>{_e(sub)}</small>' if sub else ''}</div>"


def _ratebar(label: str, k: int, n: int, tone: str, seg: list[int], drill: str) -> str:
    """One rate as a bar that opens the decisions it counts: `k of n`, drawn against the whole."""
    w = 100 * k / n if n else 0
    return (f"<button type='button' class='rate' data-seg='{','.join(map(str, seg))}' data-label='{_e(drill)}' aria-expanded='false'{'' if seg else ' disabled'}>"
            f"<span class='rl'>{_e(label)}</span><span class='rt' aria-hidden='true'><i class='t-{tone}' style='width:{max(w, 1.5):.1f}%'></i></span>"
            f"<b>{coach.ratio(k, n) if n else 'none'}</b></button>")


def _range(label: str, f: dict) -> str:
    """This game as a dot against the band its earlier games span (lo to hi), with their pooled rate as a tick."""
    (hk, hn), (bk, bn) = f["here"], f["before"]
    if not hn or not bn or not f["range"]:
        return ""
    lo, hi = f["range"]
    where = {"above": "above that range", "below": "below that range", "within": "inside that range"}.get(f["where"], "too few here to place")
    return (f"<div class='rng'><p><b>{_e(label)}</b> {pct(hk / hn)} here <small>({hk} of {hn}) · earlier games {pct(lo)} to {pct(hi)} · {where}</small></p>"
            f"<div class='rtrack' role='img' aria-label='{_e(label)}: {pct(hk / hn)} in this game; earlier games from {pct(lo)} to {pct(hi)}'>"
            f"<i style='left:{lo * 100:.1f}%;width:{max((hi - lo) * 100, 1):.1f}%'></i><u style='left:{bk / bn * 100:.1f}%'></u><b style='left:{hk / hn * 100:.1f}%'></b></div></div>")


def game_parts(report: dict, analysis: dict, decisions: dict, white: bool) -> dict:
    """The one set of counts every view of a game reads (Insights and each Explore destination), worked out once from
    lab.threat_state and lab.cand_state, so two views can't disagree about the same thing."""
    from .questions import best_move

    s, moves = report["summary"], [m for m in report["moves"] if m["ply"] - 1 in decisions]
    lab_ = lambda m: f"{m['move_number']}{'.' if white else '...'} {m['move_san']}"  # noqa: E731
    by_no = {m["move_number"]: m for m in moves}
    threats = {k: [] for k, _ in lab.THREAT_STATES}
    for m in moves:
        st_ = lab.threat_state(m)
        if st_:
            threats[st_].append(m)
    cands = {k: [] for k, _ in lab.CAND_STATES}
    for m in moves:
        cands[lab.cand_state(m)].append(m)
    with_c = [m for m in moves if lab.cand_state(m) != "none"]
    t = timing.game(analysis, report) if analysis.get("moves") else None
    weak = [dict(w, pos=by_no[w["move"]]["ply"] - 1) for w in s.get("q1_list") or [] if w.get("move") in by_no]
    pieces = [dict(w, pos=by_no[w["move"]]["ply"] - 1) for w in s.get("q2_list") or [] if w.get("move") in by_no]
    return {"moves": moves, "lab": lab_, "threats": threats, "n_threats": sum(len(v) for v in threats.values()),
            "dealt": len(threats["rec_met"]) + len(threats["quiet"]), "recorded": len(threats["rec_met"]) + len(threats["rec_open"]),
            "cands": cands, "with_c": with_c, "strong": len(cands["strong_played"]) + len(cands["strong_passed"]),
            "bm": best_move([{"id": report["game"].get("id"), "report": report}]), "weak": weak, "pieces": pieces, "time": t, "s": s,
            "pos": lambda ms: [m["ply"] - 1 for m in ms]}


def _seg_of(title: str, groups: dict, names: tuple, tones: dict, P: dict) -> str:
    return _segbar(title, [(label, tones[k], P["pos"](groups[k])) for k, label in names])


T_TONE = {"rec_met": "good", "rec_open": "select", "quiet": "quiet", "open": "opp"}
C_TONE = {"strong_played": "good", "strong_passed": "select", "no_strong": "bad", "none": "none"}
T_SHORT = (("rec_met", "Recorded, dealt with"), ("rec_open", "Recorded, not dealt with"), ("quiet", "Dealt with, not recorded"), ("open", "Neither"))
C_SHORT = (("strong_played", "Strong, and played"), ("strong_passed", "Strong, passed over"), ("no_strong", "None strong"), ("none", "None recorded"))


def _mod(key: str, title: str, body: str, go: str, link: str) -> str:
    return (f"<section class='mod' id='g-{key}'><h3>{_e(title)}</h3>{body}"
            f"<button type='button' class='modgo' data-view-go='deep' data-sub-go='{go}'>{_e(link)} &rarr;</button></section>")


def insights_view(report: dict, P: dict, ins: dict, summ: dict, sty: dict, hist: dict | None, trn: dict, decisions: dict,
                  train_html: str, hist_line: str) -> str:
    """Insights: the one thing this game showed, three numbers behind it, four small charts that each open their
    evidence, one thing that went well and one thing to train."""
    pos = lambda ps: [p - 1 for p in ps if p - 1 in decisions]  # noqa: E731
    short = lambda v: re.sub(r"^(\d+) of (\d+).*$", r"\1/\2", v)  # noqa: E731
    metrics = "".join(f"<button type='button' class='im' data-seg='{','.join(map(str, pos(x['plies'])))}' data-label='{_e(x['label'])}' "
                      f"data-explain='{_e(x['explain'])}' aria-expanded='false'><b>{_e(short(x['value']))}</b><span>{_e(x['label'])}</span></button>" for x in ins["metrics"])
    lead = (f"<section class='gi-lead' id='game-takeaway'><div class='gl-main'><p class='eyebrow'>What this game showed</p><h2>{_e(ins['title'])}</h2><p class='ib'>{_e(ins['body'])}</p>"
            f"<p class='ih habit'><b>{_e(ins['habit'][0])}.</b> {_e(ins['habit'][1])}</p>{hist_line}"
            f"</div><div class='ins-metrics' role='group' aria-label='The numbers behind it'>{metrics}</div></section>")
    mods = []
    nc, bm = len(P["with_c"]), P["bm"]
    if nc:
        mods.append(_mod("cands", "Finding and choosing", f"<p class='mbig'><b>{pct(P['strong'] / nc)}</b><span>had a strong move among your candidates <small>{P['strong']} of {nc}</small></span></p>"
                         + _seg_of("Your reviewed moves", P["cands"], C_SHORT, C_TONE, P), "cands", "Candidate Decisions"))
    if P["n_threats"]:
        n = P["n_threats"]
        mods.append(_mod("threats", "Their threats", f"<p class='mbig'><b>{pct(P['dealt'] / n) if n >= 5 else coach.ratio(P['dealt'], n)}</b><span>dealt with by your moves "
                         f"<small>{P['dealt']} of {n} · {P['recorded']} recorded</small></span></p>"
                         + _seg_of("Their real threats", P["threats"], T_SHORT, T_TONE, P), "four", "The Four Questions"))
    cs = lab.clock_split(report)
    (hk, hn, hp), (lk, ln, lp) = cs["hi"], cs["lo"]
    mins = f"{cs['low_s'] / 60:.0f} min" if cs["low_s"] >= 120 else f"{cs['low_s']:.0f} s"
    t = P["time"]
    if hn or ln:
        body = ("<p class='gsub'>Costly moves, by time left</p>" + _ratebar(f"Over {mins}", hk, hn, "bad", pos(hp), f"Costly with more than {mins} left")
                + _ratebar(f"Under {mins}", lk, ln, "bad", pos(lp), f"Costly with under {mins} left"))
        if t:
            body += f"<p class='gnote'>Median think: {t['crit_median']:.0f} s where one move held, {t['other_median']:.0f} s elsewhere.</p>"
        mods.append(_mod("time", "Time", body, "time", "Time Management"))
    reviewed = len(P["moves"])
    if sty["enough"]:
        mods.append(_mod("styles", "How you decided", _segbar("Placed decisions by approach", [(sty["names"][k], f"s-{k}", pos(sty["by"][k]["plies"])) for k in lab.STYLE_ORDER])
                         + f"<p class='gnote'>{reviewed - sty['n']} of {reviewed} had too little recorded to place. A description, not a ranking.</p>", "styles", "Thinking Styles"))
    else:
        mods.append(_mod("styles", "How you decided", f"<p>{_e(sty['lines'][0])}</p>", "styles", "Thinking Styles"))
    well = summ["well"][:1]
    foot = ((f"<section class='mod well'><h3>What went well</h3><p>{_e(well[0]['text'])}{' <em>small sample</em>' if well[0].get('small') else ''}</p></section>" if well else "")
            + f"<section class='mod train' id='g-train'><h3>What to train next</h3>{train_html}</section>")
    return lead + f"<div class='gi-mods n{len(mods)}'>{''.join(mods)}</div><div class='gi-foot'>{foot}</div>"


# ---------------------------------------------------------------- Explore: six destinations, one board
DEEP = (("four", "The Four Questions"), ("cands", "Candidate Decisions"), ("styles", "Thinking Styles"), ("history", "Historical Patterns"),
        ("time", "Time Management"), ("found", "Recorded Discoveries"))
QUESTIONS = (("threats", "What does my opponent want?", "Their threats"), ("weak", "Where are the weaknesses?", "Weaknesses"),
             ("pieces", "Which piece is worst placed?", "Worst-placed piece"), ("cands", "What are my candidates?", "Candidate moves"))


def _xrow(pos: int, main: str, side: str = "", cat: str = "", note: str = "", hl: str = "", cats: str = "", tone: str = "") -> str:
    """One position in a list: selecting it puts it on the Explore board with its evidence."""
    return (f"<button type='button' class='xrow' data-xpos='{pos}' data-cat='{cat}' data-note='{_e(note)}' data-hl='{hl}' data-cats='{cats}'>"
            + (f"<i class='dot t-{tone}' aria-hidden='true'></i>" if tone else "") + f"<span class='xm'>{main}</span><span class='xs'>{side}</span></button>")


def _chips(opts: list[tuple[str, str, int]], tones: dict | None = None) -> str:
    """Filter chips for a list: [(key, label, count)]; "all" is added in front."""
    total = sum(n for _, _, n in opts)
    out = f"<button type='button' class='fchip on' data-f='' aria-pressed='true'>All <b>{total}</b></button>"
    out += "".join(f"<button type='button' class='fchip' data-f='{k}' aria-pressed='false'>" + (f"<i class='dot t-{tones[k]}'></i>" if tones else "")
                   + f"{_e(lb)} <b>{n}</b></button>" for k, lb, n in opts if n)
    return f"<div class='fchips' role='group' aria-label='Show which'>{out}</div>"


def _empty(text: str) -> str:
    return f"<p class='empty'>{_e(text)}</p>"


def _qcard(key: str, q: str, value: str, unit: str, viz: str, n: int) -> str:
    return (f"<button type='button' class='qcard2{'' if n else ' none'}' data-q='{key}' aria-pressed='false'><span class='qq'>{_e(q)}</span>"
            + (f"<span class='qv'><b>{value}</b><span>{unit}</span></span>{viz}<span class='qgo'>Explore {n} position{'s' * (n != 1)} &rarr;</span>" if n
               else f"<span class='qnone'>{unit}</span>") + "</button>")


def _minibar(groups: list[tuple[str, int]]) -> str:
    return "<span class='seg mini' aria-hidden='true'>" + "".join(f"<i class='t-{tone}' style='flex-grow:{n}'></i>" for tone, n in groups if n) + "</span>"


def four_view(P: dict, decisions: dict) -> str:
    L, pos = P["lab"], P["pos"]
    th, n_t = P["threats"], P["n_threats"]
    cd, nc, bm = P["cands"], len(P["with_c"]), P["bm"]
    weak, pieces = P["weak"], P["pieces"]
    w_rec = sum(1 for w in weak if w.get("you"))
    p_rec = sum(1 for w in pieces if w.get("you"))
    grid = (_qcard("threats", QUESTIONS[0][1], pct(P["dealt"] / n_t) if n_t >= 5 else coach.ratio(P["dealt"], n_t) if n_t else "", f"{P['dealt']} of {n_t} dealt with by your moves" if n_t else "No real threats in the positions reviewed.",
                   _minibar([(T_TONE[k], len(th[k])) for k, _ in lab.THREAT_STATES]), n_t)
            + _qcard("weak", QUESTIONS[1][1], f"{w_rec} of {len(weak)}", "weaknesses in your recorded thinking" if weak else "No lasting weaknesses found in this game.",
                     _minibar([("good", w_rec), ("none", len(weak) - w_rec)]), len(weak))
            + _qcard("pieces", QUESTIONS[2][1], f"{p_rec} of {len(pieces)}", "worst-placed pieces in your recorded thinking" if pieces else "No position in this game qualified: no piece stayed badly placed for long.",
                     _minibar([("good", p_rec), ("none", len(pieces) - p_rec)]), len(pieces))
            + _qcard("cands", QUESTIONS[3][1], pct(P["strong"] / nc) if nc else "", f"{P['strong']} of {nc} with a strong move among your candidates" if nc else "No candidates were recorded in this game.",
                     _minibar([(C_TONE[k], len(cd[k])) for k, _ in lab.CAND_STATES if k != "none"]), nc))
    panels = []
    # 1. their threats: was it recorded, and did the move deal with it (two separate facts)
    rows = "".join(_xrow(m["ply"] - 1, f"<b>{_e(L(m))}</b> threat {_e(m['q3']['threat_san'])}", dict(T_SHORT)[k], k, f"Their threat was {m['q3']['threat_san']}. {lb}.",
                         cats="cand,idea,threat", tone=T_TONE[k]) for k, lb in lab.THREAT_STATES for m in th[k])
    panels.append(("threats", _chips([(k, lb, len(th[k])) for k, lb in T_SHORT], T_TONE) + f"<div class='xlist'>{rows}</div>",
                   "Whether your move dealt with a threat is the engine's reading of the move. Whether you recorded it is only what was drawn or said: a threat dealt with and not recorded may well have been seen."))
    rows = "".join(_xrow(w["pos"], f"<b>{_e(w['kind'].capitalize())} on {_e(w['square'])}</b> <small>{'yours' if w.get('side') == 'yours' else 'theirs'} · from move {w['move']}</small>",
                         (f"recorded at move {w.get('you_move', w['move'])} ({_e(w['you'])})" if w.get("you") else "not recorded"), "rec" if w.get("you") else "not",
                         f"{w['kind'].capitalize()} on {w['square']} ({'your side' if w.get('side') == 'yours' else 'their side'}), {'at move %s' % w['move'] if w.get('last', w['move']) == w['move'] else 'there from move %s to move %s' % (w['move'], w.get('last'))}."
                         + (f" The engine's line through it: {w['engine_line']}." if w.get("engine_line") else ""), hl=w["square"], cats="cand,idea", tone="good" if w.get("you") else "none") for w in weak)
    panels.append(("weak", _chips([("rec", "Recorded", w_rec), ("not", "Not recorded", len(weak) - w_rec)], {"rec": "good", "not": "none"}) + f"<div class='xlist'>{rows}</div>",
                   "Each weakness is counted once, however many moves it lasted, and counts as recorded if you marked the square or drew through it at any point."))
    rows = "".join(_xrow(w["pos"], f"<b>{_e(w['piece'].capitalize())} on {_e(w['square'])}</b> <small>move {w['move']} · reached {pct(w.get('activity') or 0)} of its squares</small>",
                         _e(w["you"]) if w.get("you") else "not recorded", "rec" if w.get("you") else "not",
                         f"Your {w['piece']} on {w['square']} did least." + (f" The engine's way to improve it: {w['engine_line']}." if w.get("engine_line") else ""), hl=w["square"], cats="cand,best",
                         tone="good" if w.get("you") else "none") for w in pieces)
    panels.append(("pieces", (_chips([("rec", "Recorded", p_rec), ("not", "Not recorded", len(pieces) - p_rec)], {"rec": "good", "not": "none"}) + f"<div class='xlist'>{rows}</div>") if pieces else "",
                   "A piece qualifies when it reached few of its squares over the moves that followed."))
    rows = "".join(_xrow(m["ply"] - 1, f"<b>{_e(L(m))}</b>", dict(C_SHORT)[k] + (" · engine's first choice" if m.get("best_move_san") in decisions[m['ply'] - 1]['drawn'] else ""), k,
                         f"{lb}." + (" The engine's exact first choice was among them." if m.get("best_move_san") in decisions[m['ply'] - 1]['drawn'] else ""), cats="cand,best", tone=C_TONE[k])
                   for k, lb in lab.CAND_STATES for m in cd[k])
    panels.append(("cands", _chips([(k, lb, len(cd[k])) for k, lb in C_SHORT], C_TONE) + f"<div class='xlist'>{rows}</div>",
                   f"A strong move is one within 5 points of the engine's first choice, so an equally good alternative counts. The engine's exact first choice was among your candidates {coach.ratio(bm['found'], bm['total'])}: a narrower count, shown apart."))
    body = "".join(f"<div class='qpanel' data-q='{k}' hidden><p class='qh'><b>{_e(dict((a, c) for a, _, c in QUESTIONS)[k])}</b></p>{html_}<p class='gnote'>{_e(note)}</p></div>" for k, html_, note in panels if html_)
    return (f"<div class='qgrid' role='group' aria-label='The four questions'>{grid}</div>"
            "<p class='gnote qlead'>These four counts measure different things: the first is what your moves did, the others what was recorded. Select a question to walk through its positions on one board.</p>" + body)


def cands_view(P: dict, decisions: dict) -> str:
    L, cd, nc = P["lab"], P["cands"], len(P["with_c"])
    if not P["moves"]:
        return _empty("No reviewed decisions in this game.")
    chose = len(cd["strong_played"])
    flow = ("<div class='flow'>"
            f"<div class='fstep'><small>Finding</small><b>{coach.ratio(P['strong'], nc) if nc else 'none'}</b><span>decisions with a strong move among your recorded candidates</span></div><span class='farrow' aria-hidden='true'>&rarr;</span>"
            f"<div class='fstep'><small>Choosing</small><b>{coach.ratio(chose, P['strong']) if P['strong'] else 'none'}</b><span>of those where the move you played was strong too</span></div></div>")
    def row(m, k, lb):
        d = decisions[m["ply"] - 1]
        rec = [r for r in d["cmp"] if r["how"]]
        top = max(rec, key=lambda r: r["wp"]) if rec else None
        loss = round((m.get("wp_loss") or 0) * 100)
        secs = f"{m['time_spent_pgn']:.0f} s" if m.get("time_spent_pgn") is not None else ""
        return (f"<button type='button' class='xrow trow' data-xpos='{m['ply'] - 1}' data-cat='{k}' data-note='{_e(lb)}.' data-hl='' data-cats='cand,best'><span class='tc-m'><i class='dot t-{C_TONE[k]}'></i><b>{_e(L(m))}</b></span>"
                f"<span class='tc-k'>{_e(dict(C_SHORT)[k])}</span>"
                f"<span class='tc-r'>{_e(top['san']) + ' <small>' + pct(top['wp']) + '</small>' if top else '<small>none</small>'}</span>"
                f"<span class='tc-p'>{pct(m['wp_after'])}</span><span class='tc-l{' cost' if m.get('mistake') and k != 'strong_played' else ''}'>{'−' + str(loss) if loss else '0'}</span>"
                f"<span class='tc-t'>{secs}</span></button>")
    rows = "".join(row(m, k, lb) for m in P["moves"] for k, lb in lab.CAND_STATES if lab.cand_state(m) == k)
    return (flow + _seg_static("All reviewed decisions", [(lb, C_TONE[k], len(cd[k])) for k, lb in lab.CAND_STATES])
            + _chips([(k, lb, len(cd[k])) for k, lb in C_SHORT], C_TONE)
            + "<div class='thead' aria-hidden='true'><span>Move</span><span>Decision</span><span>Best recorded</span><span>After</span><span>Pts</span><span>Time</span></div>"
            + f"<div class='xlist table'>{rows}</div>"
            + "<p class='gnote'>Best recorded: the strongest move in your recorded thinking, and its win chance. After: your win chance after the move played. Pts: points of win chance the move gave up.</p>")


def _seg_static(title: str, segs: list[tuple[str, str, int]]) -> str:
    total = sum(n for _, _, n in segs)
    if not total:
        return ""
    return (f"<div class='segwrap'><p class='segt'>{_e(title)} <small>of {total}</small></p><div class='seg' role='img' aria-label='{_e('; '.join(f'{lb}: {n}' for lb, _, n in segs))}'>"
            + "".join(f"<i class='t-{tone}' style='flex-grow:{n}'></i>" for _, tone, n in segs if n) + "</div></div>")


def styles_view(P: dict, sty: dict, decisions: dict) -> str:
    if not sty["n"]:
        return _empty(sty["lines"][0] if sty["lines"] else "Too little was recorded in this game to place any decision.")
    from . import style
    tag = {v[1]: v[2] for v in style.STYLES.values()}
    L, moves, n = P["lab"], P["moves"], len(P["moves"])
    DOT, DOT_C = "<i></i>", "<i class='c'></i>"
    bit = lambda k, c: "<i class='t-s-%s' style='flex-grow:%d'></i>" % (k, c[k])  # noqa: E731
    cnt = lambda c: " · ".join("%s %d" % (sty["names"][k], c[k]) for k in lab.STYLE_ORDER if c.get(k))  # noqa: E731
    quad = lambda k: (f"<button type='button' class='quad q-{k}' data-f='{k}' aria-pressed='false'><span class='qn'>{_e(sty['names'][k])}</span><b>{len(sty['by'][k]['plies'])}</b>"  # noqa: E731
                      f"<span class='qdots' aria-hidden='true'>{''.join(DOT_C if p in sty['by'][k]['costly'] else DOT for p in sty['by'][k]['plies'])}</span><small>{_e(tag[k])}</small></button>")
    qmap = ("<div class='qmap'><span class='ax ay'>Exploratory<i>four or more arrows</i></span><span class='ax ay2'>Focused<i>up to three</i></span>"
            f"<div class='quads' role='group' aria-label='Decisions by approach'>{quad('sv')}{quad('cr')}{quad('gu')}{quad('hu')}</div>"
            "<span class='ax ax1'>&larr; Opponent's ideas first</span><span class='ax ax2'>Own ideas first &rarr;</span></div>")
    strip = "".join(f"<button type='button' class='stc{' s-' + sty['per'][m['ply']] if m['ply'] in sty['per'] else ' un'}{' cost' if m.get('mistake') else ''}' data-xpos='{m['ply'] - 1}' "
                    f"data-note='{_e(sty['names'][sty['per'][m['ply']]] + ': ' + tag[sty['per'][m['ply']]].lower() + '.' if m['ply'] in sty['per'] else 'Too little recorded to place this decision.')}' data-hl='' data-cats='cand,idea' "
                    f"title='{_e(L(m))}: {_e(sty['names'][sty['per'][m['ply']]] if m['ply'] in sty['per'] else 'not placed')}' aria-label='{_e(L(m))}'></button>" for m in moves)
    phases = "".join(f"<div class='ph'><span>{_e(name.capitalize())}</span><span class='seg' aria-hidden='true'>{''.join(bit(k, c) for k in lab.STYLE_ORDER if c.get(k))}</span>"
                     f"<small>{cnt(c)}</small></div>" for name, c in sty["phases"] if c)
    rows = "".join(_xrow(m["ply"] - 1, f"<b>{_e(L(m))}</b>", _e(sty["names"][sty["per"][m["ply"]]]) + (" · costly" if m.get("mistake") else ""), sty["per"][m["ply"]],
                         f"{sty['names'][sty['per'][m['ply']]]}: {tag[sty['per'][m['ply']]].lower()}.", cats="cand,idea", tone=f"s-{sty['per'][m['ply']]}") for m in moves if m["ply"] in sty["per"])
    return (f"<div class='stgrid'><div>{qmap}</div><div class='stside'>"
            f"<p class='ststat'><b>{sty['n']} of {n}</b> reviewed decisions had enough recorded to place.</p>"
            + (f"<p class='ststat'><b>{sty['switches']} of {sty['n'] - 1}</b> times your approach changed from one placed decision to the next.</p>" if sty["n"] > 1 else "")
            + f"<p class='gsub'>In order through the game</p><div class='ststrip'>{strip}</div><p class='gnote'>Hollow: not placed. Red edge: a costly move.</p>"
            + (f"<p class='gsub'>By phase</p>{phases}" if phases else "") + "</div></div>"
            + f"<div class='xlist'>{rows}</div>"
            + "<p class='gnote'>How a decision was made, not how good it was: no approach is better, and one game is too few to compare them. Not a type of player; your approach changes from move to move.</p>")


def history_view(P: dict, hist: dict | None, decisions: dict) -> str:
    if not hist:
        return _empty("No earlier games are set beside this review.")
    if not hist["enough"]:
        return "<div id='g-history'>" + _empty(hist["lines"][0][1] if hist["lines"] else "Too few earlier games at this speed to compare with yet.") + "</div>"
    def rng(label, f, go):
        (hk, hn), (bk, bn) = f["here"], f["before"]
        if not hn or not bn or not f["range"]:
            return ""
        lo, hi = f["range"]
        small = hn < 10
        return (f"<div class='hr'><p class='hr-t'><b>{_e(label)}</b>{' <em>small sample</em>' if small else ''}</p>"
                f"<div class='hr-n'><span><b>{pct(hk / hn)}</b> this game <small>{hk} of {hn}</small></span><span><b>{pct(bk / bn)}</b> earlier games together <small>{bk} of {bn}</small></span>"
                f"<span><b>{pct(lo)}–{pct(hi)}</b> game by game</span></div>"
                f"<div class='rtrack' role='img' aria-label='{_e(label)}: {pct(hk / hn)} in this game; earlier games {pct(lo)} to {pct(hi)}, {pct(bk / bn)} together'>"
                f"<i style='left:{lo * 100:.1f}%;width:{max((hi - lo) * 100, 1):.1f}%'></i><u style='left:{bk / bn * 100:.1f}%'></u><b style='left:{hk / hn * 100:.1f}%'></b></div>"
                f"<p class='gnote'>{f'Only {hn} here: too few to read this game against the others.' if small else 'The band is where your earlier games fell, not a margin of error; one game inside or outside it is not a trend.'}</p></div>")
    ranges = rng("A strong move among your candidates", hist["strong"], "cands") + rng("Their threats dealt with", hist["threats"], "four")
    rec = ""
    for k, text in HIST_SHORT.items():
        c = hist["classes"][k]
        if not c["games"]:
            continue
        here = sum(1 for d in decisions.values() if d["cls"]["key"] == k)
        state = "recurring" if c["games"] >= lab.RECURRING else "seen before"
        ex = "".join(f"<a href='{_e(game_url(e['gid']))}/#pos-{e['ply'] - 1}'><b>{_e(e['label'])}</b><small>vs {_e(e['opp'])}</small></a>" for e in c["examples"])
        rec += (f"<details class='recur'><summary><span class='rc-t'>{_e(text)}</span><span class='rt' aria-hidden='true'><i class='t-select' style='width:{c['games'] / hist['n'] * 100:.0f}%'></i></span>"
                f"<b>{c['games']} of {hist['n']} games</b><em class='h-{state.split()[0]}'>{state}</em><small>{c['count']} decisions in those games{f' · {here} in this one' if here else ''}</small></summary>"
                f"<div class='sims'>{ex}</div></details>")
    return (f"<div id='g-history'><p class='qlead2'>Set beside your <b>{hist['n']}</b> earlier {_e(hist['speed'] or '')} games, played before this one.</p>"
            f"<div class='hgrid'><div><p class='gsub'>This game against the others</p>{ranges or _empty('Too few decisions of these kinds here to place.')}</div>"
            f"<div><p class='gsub'>In how many earlier games each pattern appeared</p>{rec or _empty('None of the patterns the review tracks appeared in your earlier games.')}"
            f"<p class='gnote'>Called recurring from {lab.RECURRING} games out of at least {lab.MIN_HISTORY}. Open a pattern for its positions.</p></div></div></div>")


def time_view(report: dict, P: dict, white: bool) -> str:
    t = P["time"]
    if not t:
        return _empty("No clock data came with this game.")
    cs = lab.clock_split(report)
    (hk, hn, _), (lk, ln, _) = cs["hi"], cs["lo"]
    mins = f"{cs['low_s'] / 60:.0f} min" if cs["low_s"] >= 120 else f"{cs['low_s']:.0f} s"
    top = max(t["crit_median"], t["other_median"], 1)
    bar = lambda lb, v, tone: (f"<div class='rate still'><span class='rl'>{lb}</span><span class='rt' aria-hidden='true'><i class='t-{tone}' style='width:{max(v / top * 100, 1.5):.1f}%'></i></span><b>{v:.0f} s</b></div>")  # noqa: E731
    rb = lambda lb, k, n: (f"<div class='rate still'><span class='rl'>{lb}</span><span class='rt' aria-hidden='true'><i class='t-bad' style='width:{(100 * k / n if n else 0):.1f}%'></i></span><b>{coach.ratio(k, n) if n else 'none'}</b></div>")  # noqa: E731
    ex = "".join(_xrow(p["ply"] - 1, f"<b>{_e(timing.label(p, white))}</b>", f"{p['time']:.0f} s · only {_e(p['best'])} held", "rushed", f"Only {p['best']} held here, and the move took {p['time']:.0f} s.", cats="cand,best", tone="bad") for p in t["rushed"][:3])
    ex += "".join(_xrow(p["ply"] - 1, f"<b>{_e(timing.label(p, white))}</b>", f"{p['time']:.0f} s · {p['good']} moves about equal", "lingered", f"{p['good']} moves were about equally good here, and the move took {p['time']:.0f} s.", cats="cand,best", tone="time") for p in t["lingered"][:2])
    return ("<div class='tmgrid'><div class='tmchart'><svg id='tm' tabindex='0' role='img' aria-label='Win chance, both clocks and the time spent on each of your moves, on one move axis. Select a point, or use the arrow keys, to read that move.'></svg><p class='tmread' id='tmread' aria-live='polite'></p>"
            "<p class='gnote'>Top: your win chance (engine estimate). Middle: time left, yours solid and theirs dashed. Bottom: seconds on each of your moves; red is a costly move, a dot under a bar marks a position where only one move held.</p></div>"
            f"<div class='tmside'><p class='gsub'>Median think time</p>{bar('Where one move held (%d)' % t['critical'], t['crit_median'], 'time')}{bar('Everywhere else', t['other_median'], 'time')}"
            f"<p class='gsub'>Costly moves, by time left</p>{rb(f'Over {mins} left', hk, hn)}{rb(f'Under {mins} left', lk, ln)}"
            f"<p class='gnote'>{_e(timing.sentence(t))} Counts, not causes: late positions are often harder too.</p>"
            + (f"<p class='gsub'>Timing worth a look</p><div class='xlist'>{ex}</div>" if ex else "") + "</div></div>")


def found_view(report: dict, P: dict, decisions: dict, white: bool) -> str:
    from .insights import _phrase
    me = "white" if white else "black"
    out = []
    for i in sorted(report.get("insights") or [], key=lambda i: -i.get("weight", 0)):
        body = i.get("body") or ""
        q = re.search(r"'([^']{6,}?)'(?=[ ,.:;)]|$)", body)
        quote = q.group(1) if q else ""
        if i.get("kind") == "reaction" and quote and _phrase(quote, me) is None:
            continue   # the words turn out to be about the opponent's position (stored before that was read from the player's side)
        said = body[:q.start()].rstrip(" :,") + " …" + body[q.end():] if q else body
        said = re.sub(r"^\s*…\s*", "", said).strip()
        said = said[:1].upper() + said[1:]
        ply = i.get("ply")
        pos = ply - 1 if ply and ply - 1 in decisions else ply if ply in decisions else None
        went = re.search(r"\((\d+% → \d+%)\)", body)
        out.append(f"<article class='disc'><h4>{_e(i['head'])}</h4>"
                   + (f"<p class='dmeta'>{_e(decisions[pos]['label'])}{f' · win chance {went.group(1)}' if went else ''}</p>" if pos is not None else "")
                   + (f"<blockquote class='dq'><small>Recorded</small>“{_e(quote)}”</blockquote>" if quote else "")
                   + f"<p class='dsys'><small>The review's reading</small>{_e(said)}</p>"
                   + (f"<button type='button' class='xrow dgo' data-xpos='{pos}' data-cat='' data-note='{_e(i['head'])}.' data-hl='' data-cats='cand,idea,best'><span class='xm'>See it on the board</span><span class='xs'>&rarr;</span></button>" if pos is not None else "")
                   + "</article>")
    if not out:
        return _empty("Nothing in the arrows or words of this game stood out beyond the move-by-move review.")
    return (f"<div class='discs'>{''.join(out[:8])}</div>"
            "<p class='gnote'>Each of these is read from what was drawn and said. The recorded words are quoted as heard; the reading beside them is the review's, and a mood word is evidence, not a diagnosis.</p>")


def explore_view(report: dict, analysis: dict, P: dict, sty: dict, hist: dict | None, decisions: dict, white: bool) -> str:
    """Explore: an overview of six destinations, each a chart whose parts list their positions, all read on one board."""
    t, nc, n_t = P["time"], len(P["with_c"]), P["n_threats"]
    found = found_view(report, P, decisions, white)
    n_found = found.count("<article")
    rec_n = sum(1 for k in HIST_SHORT if hist and hist["enough"] and hist["classes"][k]["games"] >= lab.RECURRING)
    prev = {
        "four": (f"<b>{coach.ratio(P['dealt'], n_t)}</b> threats dealt with" if n_t else "<b>No</b> real threats") + (f" · <b>{coach.ratio(P['strong'], nc)}</b> with a strong candidate" if nc else ""),
        "cands": _minibar([(C_TONE[k], len(P["cands"][k])) for k, _ in lab.CAND_STATES]) + f"<b>{len(P['cands']['strong_passed'])}</b> strong candidate{'s' * (len(P['cands']['strong_passed']) != 1)} passed over",
        "styles": (_minibar([(f"s-{k}", len(sty["by"][k]["plies"])) for k in lab.STYLE_ORDER]) + f"<b>{sty['n']} of {len(P['moves'])}</b> decisions placed") if sty["n"] else "Too little recorded to place",
        "history": (f"<b>{hist['n']}</b> earlier {_e(hist['speed'] or '')} games · <b>{rec_n}</b> recurring pattern{'s' * (rec_n != 1)}" if hist and hist["enough"] else "Not enough earlier games yet" if hist else "No earlier games here"),
        "time": f"<b>{t['crit_median']:.0f} s</b> where one move held · <b>{t['other_median']:.0f} s</b> elsewhere" if t else "No clock data",
        "found": f"<b>{n_found}</b> from your arrows and words" if n_found else "Nothing stood out",
    }
    what = {"four": "Threats, weaknesses, the worst piece and candidates: what the recording shows for each.", "cands": "Did you find a strong move, and did you play one?",
            "styles": "How each decision was made: wide or narrow, their idea or yours first.", "history": "How this game sits beside your earlier ones.",
            "time": "Where the clock went, and whether it went where it mattered.", "found": "What the arrows and words showed that an engine alone can't."}
    home = "<div class='xhome'>" + "".join(f"<button type='button' class='xcard' data-sub-go='{k}'><span class='xc-t'>{_e(tt)}</span><span class='xc-w'>{what[k]}</span><span class='xc-p'>{prev[k]}</span></button>" for k, tt in DEEP) + "</div>"
    views = {"four": four_view(P, decisions), "cands": cands_view(P, decisions), "styles": styles_view(P, sty, decisions), "history": history_view(P, hist, decisions),
             "time": time_view(report, P, white), "found": found}
    nav = ("<button type='button' role='tab' data-sub-go='home' aria-selected='false'>Overview</button>"
           + "".join(f"<button type='button' role='tab' data-sub-go='{k}' aria-selected='false'>{_e(t_)}</button>" for k, t_ in DEEP)
           + "<button type='button' class='methgo' data-method>How the numbers are made</button>")
    lead = {"four": "The four questions", "cands": "Did you find a strong move, and did you play one?", "styles": "How each decision was made", "history": "How does this game relate to your earlier games?",
            "time": "Where the time went", "found": "What your arrows and words showed"}
    return (f"<nav class='subtabs' role='tablist' aria-label='Explore'>{nav}</nav><div class='xwrap'><div class='xmain'>"
            f"<div class='subv' data-sub='home' role='tabpanel' hidden>{home}</div>"
            + "".join(f"<div class='subv' data-sub='{k}' role='tabpanel' hidden><h2 class='xh'>{_e(lead[k])}</h2>{views[k]}</div>" for k, _ in DEEP)
            + "</div><aside class='xp' id='xp' aria-label='The selected position' hidden><div class='xp-head'><button type='button' class='xp-back' data-xclose>&larr; Back</button><b class='xp-title'></b>"
              "<span class='xp-nav'><button type='button' data-xstep='-1' aria-label='Previous position in this list'>&#9664;</button><span class='xp-count'></span><button type='button' data-xstep='1' aria-label='Next position in this list'>&#9654;</button></span></div>"
              "<div class='xp-board'><svg class='board xb' viewBox='0 0 360 360' role='img' aria-label='The selected position'></svg></div><div class='xp-ev'></div></aside></div>"
            f"<dialog id='method' aria-label='How the numbers are made'><div class='method'><button type='button' class='mclose' data-mclose aria-label='Close'>&times;</button><h3>How the numbers are made</h3>{METHOD}</div></dialog>")


METHOD = """<p><b>Win chance</b> is an engine estimate (Stockfish evaluation, mapped to the chance of winning the way lichess
does), from your side. A change of 40% → 8% is 32 percentage points.</p>
<p><b>Costly</b> means a move that lowered your win chance by 5 points or more. Moves played with under 30 seconds on the clock are put
down to time trouble and not counted against your thinking.</p>
<p><b>Recorded thinking</b> is what you drew (arrows, circles) and said, tied to the move you were on. A move or threat that isn't in it
may still have been in your head: the review says "not in your recorded thinking", never "you missed it".</p>
<p><b>Their threat</b> is the move they would play if it were their turn before your move. <b>Their best reply</b> is the engine's answer
to the move you actually played. They are different: a costly move is put down to a threat only when the threat is their best reply.</p>
<p><b>Strong candidate</b>: a move whose win chance is within 5 points of the engine's first choice. At this search size the
engine can't reliably tell such moves apart, so a strong alternative counts as a strong move found, whether or not it is the engine's
exact first choice. A move that gives up 5 points or more is costly. Differences between win chances are in percentage points.</p>
<p><b>Their best reply</b> shown after your move is the engine's expectation, which is often not the move your opponent played: the
page says which is which.</p>
<p><b>Small sample</b>: rates over fewer than 5 cases are shown as counts, not as percentages to trust.</p>"""


_LOADED: dict = {}


def earlier_games(out_dir, games_dir, gid: str) -> list[dict] | None:
    """The same player's reviews played before this game, oldest first (for `render(earlier=...)`). None when they
    can't be read: the page then says nothing about other games."""
    try:
        from pathlib import Path

        from . import profile
        # rebuilding every page of a player asks this once per game: the saved reviews are read once while none changes
        key = (str(out_dir), tuple(sorted((p.name, p.stat().st_mtime_ns) for p in Path(out_dir).glob("*.gaps.json"))),
               len(list(Path(games_dir).glob("*.pgn"))))
        if _LOADED.get("key") != key:
            _LOADED.update(key=key, games=profile.load(out_dir, games_dir))
        loaded = _LOADED["games"]
        ids = [g["id"] for g in loaded]
        return loaded[:ids.index(gid)] if gid in ids else None
    except Exception:  # noqa: BLE001 - history is an extra: a review must never fail for it
        return None


def render(report: dict, analysis: dict, thinking: dict | None, n: int = 3, line_for=None, game=None, player: str | None = None,
           earlier: list[dict] | None = None) -> str:
    """The single-game review: three views of one game (Review, Insights, Explore) in one page.

    `player`: whose game this is, when it isn't the reader's own (the public sample): the page says so up front.
    `earlier`: the reader's own reviews played before this one (earlier_games); None leaves other games out."""
    g, s = report["game"], report["summary"]
    white = g["my_color"] == "white"
    windows = {w["ply"]: w for w in (thinking or {}).get("windows", [])}
    recs = {r["ply"]: r for r in analysis.get("moves", []) if r.get("ply") is not None}
    tone = {t["ply"]: t for t in (report.get("tone") or {}).get("moves", [])}
    crit = {p["ply"]: p for p in timing.positions(analysis, report)} if analysis.get("moves") else {}
    fens, sans, ucis = _positions(game, analysis)
    decisions = {}
    for m in report["moves"]:
        rec = recs.get(m["ply"]) or {}
        if m.get("fen"):
            decisions[m["ply"] - 1] = decision(m, rec, windows.get(m["ply"]), tone.get(m["ply"]), white, crit.get(m["ply"]),
                                               report.get("thresholds") or {}, sans[m["ply"]] if m["ply"] < len(sans) else None)
    from . import badges, ui
    # One class per decision (lab.classify), and the badge that stands for it in the move list: the same six badges as
    # everywhere else, chosen from this page's reading of the decision so the two never disagree.
    KIND = {"rejected": "rejected", "threat_seen": "threat", "resource": "threat", "not_recorded": "not_recorded", "costly": "not_recorded",
            "unknown": "unknown", "time": "unknown", "limited": "routine", "found_only": "found", "found": "found", "threat_met": "found",
            "threat_handled": "routine", "routine": "routine"}
    RAIL = {"not_recorded": lab.CLASSES["not_recorded"][0]}  # this page's name for the badge, the same as in the decision's heading
    classes = {d["ply"]: d["cls"] for d in decisions.values()}
    sty = lab.styles(report)
    for d_ in decisions.values():
        d_["badge"] = KIND[d_["cls"]["key"]]
        d_["tl"]["st"] = sty["per"].get(d_["ply"])
        lead, rest = lab.brief(d_["cls"]["improve"])
        d_["cls"] = dict(d_["cls"], head=lab.HEADLINE[d_["cls"]["key"]], lead=lead, rest=rest)   # the short form the page leads with
    ins = lab.insight(report, analysis, classes)
    hist = lab.history(report, classes, earlier) if earlier is not None and not player else None
    trn = lab.training(ins, report, classes)
    picked = lab.moments(report, analysis, classes, 4) if analysis.get("moves") else []
    # your win chance at each position (from your side), carried forward where a position wasn't reviewed
    wp, last = [], 0.5
    after = {m["ply"]: m["wp_after"] for m in report["moves"]}
    before = {m["ply"] - 1: m["wp_before"] for m in report["moves"]}
    for i in range(len(fens)):
        last = before.get(i, after.get(i, last))
        wp.append(round(last, 3))
    summ = coach.summary(report, analysis)
    moments = [{"pos": x["ply"] - 1, "label": decisions[x["ply"] - 1]["label"], "costly": x["key"] not in lab.POSITIVE,
                "tone": x["tone"], "what": x["label"]} for x in picked if x["ply"] - 1 in decisions]
    # the page opens on the decision with the most to teach, which is often not the biggest loss
    focus_pos = next((x["ply"] - 1 for x in picked if x.get("first")), (summ["focus"]["start"] - 1) if summ["focus"].get("start") else 0)
    T = coach.third if player else (lambda x: x)  # someone else's game: "he", "his"
    if player:
        for w in summ["well"]:
            w["text"] = T(w["text"])
        for st_ in summ["stats"]:
            st_["label"], st_["tip"] = T(st_["label"]), T(st_.get("tip", ""))
        for d_ in decisions.values():
            c_ = d_["cls"]
            about_him = c_["key"] in ("found_only", "found", "threat_met", "threat_seen", "limited")   # the rest is advice to the reader
            d_["cls"] = dict(c_, what=T(c_["what"]), evidence=T(c_["evidence"]), head=T(c_["head"]),
                             lead=T(c_["lead"]) if about_him else c_["lead"], rest=T(c_["rest"]) if about_him else c_["rest"])
        ins = dict(ins, title=T(ins["title"]), body=T(ins["body"]),
                   metrics=[dict(x, label=T(x["label"]), explain=T(x["explain"])) for x in ins["metrics"]],
                   also=[dict(a, text=T(a["text"])) for a in ins["also"]])
    gid_ = report["game"].get("id") or ""
    data = {"fens": fens, "sans": sans, "ucis": ucis, "wp": wp, "white": white, "dec": decisions, "moments": moments, "third": bool(player),
            "gid": gid_, "src": "sample" if player else "game", "back": game_url(gid_) + "/", "obs": ins["title"],
            "hist": ({"n": hist["n"], "enough": hist["enough"], "speed": hist["speed"],
                      "cls": {k: {"games": v["games"], "count": v["count"],
                                  "ex": [{"href": f"{game_url(e['gid'])}/#pos-{e['ply'] - 1}", "label": e["label"], "opp": e["opp"]} for e in v["examples"]]}
                              for k, v in hist["classes"].items() if v["examples"]}} if hist else None),
            "modes": {k: [v, lab.MODE_NAME[v]] for k, v in lab.CLASS_MODE.items()},
            "styles": {k: [sty["names"][k], STYLE_COLOR[k]] for k in lab.STYLE_ORDER} if sty["n"] else None,
            "ck": [[r["ply"], r.get("clock_after"), r.get("opp_clock")] for r in analysis.get("moves", []) if r.get("ply") is not None and r.get("clock_after") is not None],
            "tm": [{"p": m["ply"] - 1, "t": m.get("time_spent_pgn"), "c": (recs.get(m["ply"]) or {}).get("clock_after"),
                    "o": (recs.get(m["ply"]) or {}).get("opp_clock"), "x": bool(m.get("mistake")), "k": bool((crit.get(m["ply"]) or {}).get("critical"))}
                   for m in report["moves"] if m["ply"] - 1 in decisions] if analysis.get("moves") else [],
            "start": focus_pos, "kinds": {k: [v[0], RAIL.get(k, v[1]), v[2], v[3]] for k, v in badges.KINDS.items()},
            "cats": [{"key": k, "label": lb, "color": c, "dash": d, "on": on} for k, lb, c, d, on in CATS]}
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    pieces = "".join(chess.svg.PIECES[sym].replace('id="', 'id="p-', 1) for sym in "PNBRQKpnbrqk")

    me, them = (g["white"], g["black"]) if white else (g["black"], g["white"])
    res = g.get("result", "*")
    outcome = "Draw" if res == "1/2-1/2" else ("Win" if (res == "1-0") == white else "Loss") if res in ("1-0", "0-1") else "Unfinished"
    legend = "".join(
        f"<label class='cat'><input type='checkbox' data-cat='{k}'{' checked' if on else ''}><svg viewBox='0 0 28 10' aria-hidden='true'>"
        f"<line x1='1' y1='5' x2='27' y2='5' stroke='{c}' stroke-width='3' stroke-dasharray='{d}'/></svg>{_e(lb)}</label>"
        for k, lb, c, d, on in CATS)
    # little or nothing recorded: the page says so at the top, because without arrows or words this is an engine review
    n_th, n_mv = s.get("moves_with_thoughts", 0), s.get("moves_reviewed", 0)
    thin = ""
    if not player and n_mv >= 10 and n_th < 0.3 * n_mv:
        seen = "Almost no arrows or words came through this game" if not n_th else f"Only {n_th} of your {n_mv} reviewed moves had an arrow or words behind them"
        thin = (f"<p class='note thin'><b>{seen}.</b> Your moves are reviewed below, but the thinking comparison needs your thinking: "
                "which moves you considered, and what you expected from your opponent. Next game, draw two or three candidate arrows "
                "or say them out loud when a position needs a real decision. "
                "<a href='https://thoughtcoach.org/play'>How to show your thinking</a></p>")
    notes = thin + ("<p class='note'>Voice was off this game: the thinking here comes from your arrows and circles only.</p>"
                    if report.get("voice") == "off" else "")
    story_url = game_url(g["id"], story=True)
    # this game beside the earlier ones: one line with the game's finding (the finding's own kind first)
    hist_line = ""
    if hist:
        WANT = {"selection": "rejected", "widen": "not_recorded", "resource": "resource", "threats": "threats", "candidates": "strong"}
        lead_h = next((t for k, t in hist["lines"] if k == WANT.get(ins["key"])), hist["lines"][0][1] if hist["lines"] else "")
        if lead_h:
            hist_line = f"<p class='ih hl'><b>Across your games.</b> {_e(lead_h)}</p>"
    practise = "".join(
        f"<a class='tgo' href='/puzzles/#game/{_e(gid_)}-{p}?back={quote(game_url(gid_) + '/#pos-' + str(p - 1), safe='')}'>Practice {_e(decisions[p - 1]['label'])}</a>"
        for p in trn["plies"] if p - 1 in decisions) if not player else ""
    train = (f"<div class='trainrec' id='practice'><p><b>{_e(trn['title'])}.</b> {_e(T(trn['why']))}</p><p class='tgos'>{practise}"
             + (f"<a class='tgo alt' href='/puzzles/#{trn['mode']}/1'>Master Moments: {_e(trn['mode_name'])}</a>" if trn["mode"] else
                "<a class='tgo alt' href='https://thoughtcoach.org/play'>How to show your thinking</a>")
             + ("" if player else "<a class='tgo alt' href='/training/'>Your training</a>") + "</p></div>")
    P = game_parts(report, analysis, decisions, white)
    insights_html = (insights_view(report, P, ins, summ, sty, hist, trn, decisions, train, hist_line))
    deep_html = explore_view(report, analysis, P, sty, hist, decisions, white)
    keys = ("<span class='keys' role='group' aria-label='Step through the important decisions'><button type='button' data-key='prev' aria-label='Previous of these decisions'>&#9664;</button>"
            "<span class='keylab'>Key moments</span><button type='button' data-key='next' aria-label='Next of these decisions'>&#9654;</button></span>")

    page = f"""<!doctype html>
<html lang="en" data-theme="dark"><head><meta charset="utf-8"><meta name="robots" content="noindex"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Thought Coach · {_e(g['white'])} vs {_e(g['black'])}</title>{THEME_HEAD}<style>{DASH_CSS}{questions.CSS}{sharing.CSS}{badges.CSS}{ui.CSS}{CSS}</style></head><body>{THEME_BUTTON}
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>{pieces}
{''.join(f"<marker id='ah-{k}' viewBox='0 0 10 10' refX='5' refY='5' markerWidth='3.2' markerHeight='3.2' orient='auto-start-reverse'><path d='M0 0 10 5 0 10z' fill='{c}'/></marker>" for k, _, c, _, _ in CATS)}
<marker id='ah-var' viewBox='0 0 10 10' refX='5' refY='5' markerWidth='3.2' markerHeight='3.2' orient='auto'><path d='M0 0 10 5 0 10z' fill='#9c36b5'/></marker></defs></svg>
<div class="review" data-view="review">
  <header class="gh">
    <div class="gh-id">{'' if player else f'<a class="homelink" href="{_e(home_url())}" aria-label="Home: back to your home page"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 11l9-7 9 7"/><path d="M5 10v10h14V10"/></svg><span>Home</span></a>'}
      <div><h1>{_e(g['white'])} <span class="vs">vs</span> {_e(g['black'])}</h1>
      <p class="gamemeta"><b class="result {outcome.lower()}">{outcome} {_e(res.replace('-', '–'))}</b><span>{_e(coach.human_tc(g.get('time_control')))}</span><span>{_e(g['my_color'].capitalize())}</span>
        <span>{len(analysis.get('moves') or []) or s['moves_reviewed']} moves, {s['moves_reviewed']} reviewed</span>{f"<span>{_e(player)}'s game, shared with his permission</span>" if player else ""}</p></div></div>
    <nav class="vtabs" role="tablist" aria-label="Views of this game"><button type="button" role="tab" data-view="review" aria-selected="true">Review</button>
      <button type="button" role="tab" data-view="insights" aria-selected="false">Insights</button><button type="button" role="tab" data-view="deep" aria-selected="false">Explore</button></nav>
    <div class="gh-act">{'' if player else sharing.BUTTON}<a class="storycta" href="{_e(story_url)}">&#9654; <span class="lg">Watch Game </span>Story</a></div></header>
  {notes}
  <section class="view v-review" data-v="review" aria-label="Review, position by position">
    <p class="obs"></p>
    <div class="ws" id="workspace">
      <div class="boardcol">
        <div class="pl them"><span class="dotc {'b' if white else 'w'}"></span>{_e(them)}</div>
        <div class="boardwrap"><div class="evalbar" aria-hidden="true"><i></i><span></span></div>
          <svg class="board" viewBox="0 0 360 360" role="img" aria-label="Chess board"></svg></div>
        <div class="pl me"><span class="dotc {'w' if white else 'b'}"></span>{_e(me)}</div>
        <div class="under"><div class="varbar" hidden><span class="vt"></span><button type="button" class="vback">&#8617; Back to the game</button></div>
          <p class="arrowkey" id="arrowkey" aria-live="polite"></p></div>
        <div class="ctlrow">
          <div class="ctl" role="group" aria-label="Move navigation">
            <button type="button" data-go="first" aria-label="First position">&#9198;</button><button type="button" data-go="prev" aria-label="Previous move">&#9664;</button>
            <span class="mv" aria-live="polite"></span>
            <button type="button" data-go="next" aria-label="Next move">&#9654;</button><button type="button" data-go="last" aria-label="Last position">&#9197;</button>
            {keys}<button type="button" class="movesbtn" data-sheet="open" aria-haspopup="dialog">Moves</button></div>
          <div class="ovr"><div class="overlay-presets" role="group" aria-label="What the arrows show"><button type="button" data-preset="recorded">Recorded</button>
              <button type="button" data-preset="compare">Compare</button><button type="button" data-preset="engine">Engine</button></div>
            <button type="button" data-go="flip" aria-label="Flip the board">&#8645;</button>
            <details class="ovl"><summary aria-label="Choose which arrows are shown">&#9881;</summary><div class="ovl-pop"><div class="legend">{legend}</div>
              <label class="cat all"><input type="checkbox" data-all> Every recorded arrow (the board shows the most relevant few)</label>
              <p class="hint">Line style tells them apart as well as colour. Purple is a move you selected or a variation.</p></div></details></div></div>
      </div>
      <div class="ctxcol">
        <div class="ctxhead"><div class="ch-top"><h2 class="cl"></h2><span class="cb"></span></div><p class="cw"></p><p class="chl prose"></p></div>
        <div class="dtabs" role="tablist" aria-label="About this decision"><button type="button" role="tab" data-dtab="coach">Coaching</button>
          <button type="button" role="tab" data-dtab="think"><span class="wide">Recorded Thinking</span><span class="narrow">Thoughts</span></button><button type="button" role="tab" data-dtab="engine">Engine</button></div>
        <div class="dpanel c-coach" data-panel="coach" role="tabpanel"></div>
        <div class="dpanel c-think" data-panel="think" role="tabpanel" hidden></div>
        <div class="dpanel c-engine" data-panel="engine" role="tabpanel" hidden></div>
      </div>
      <aside class="moves" id="move-history" aria-label="Move history">
        <div class="mhead"><b>Moves</b><select id="mfilter" aria-label="Show which decisions"></select><button type="button" class="notesbtn" id="mnotes" aria-pressed="false" title="Under each of your moves: what was said, and the moves drawn" hidden>Notes</button><button type="button" class="sheetx" data-sheet="close" aria-label="Close the move list">&times;</button></div>
        <div class="c-moves"></div></aside>
    </div>
    <section class="tl" aria-label="Thinking Timeline"><div class="tlhead"><b>Thinking Timeline</b>
        <select id="tllayer" aria-label="What the timeline shows"><option value="wp">Win chance</option><option value="time">Thinking time</option><option value="cands">Candidate breadth</option>
          <option value="threats">Opponent awareness</option>{'<option value="styles">Thinking styles</option>' if sty["n"] else ''}<option value="crit">Critical decisions</option><option value="cover">Recording coverage</option></select>
        <button type="button" class="tlinfo" aria-expanded="false" aria-controls="tlkey" aria-label="What this layer shows">i</button>{keys}
        <span class="tlaxis" aria-hidden="true"><span class="tlnow"></span><span class="tlend"></span></span></div>
      <p class="tlkey" id="tlkey" hidden></p>
      <div class="tlbox"><svg id="tl" role="img" aria-label="The game from first move to last. Select a point to open that decision."></svg></div></section>
  </section>
  <section class="view v-insights" data-v="insights" aria-label="Insights" hidden>{insights_html}</section>
  <section class="view v-deep" data-v="deep" aria-label="Explore" hidden>{deep_html}</section>
</div>
<div class="sheetbg" data-sheet="close" hidden></div>
{'' if player else sharing.PANEL}<div id="tip"></div>
<script type="application/json" id="rvdata">{blob}</script>
<script>{DASH_JS}</script><script>{JS}</script>{'' if player else f"<script>{sharing.JS}</script>"}
</body></html>"""
    return coach.third_html(page, keep=("habit", "method", "trainrec")) if player else page


CSS = """
/* ---- the page: a compact header, then one of three views */
.review { --radius:12px; --sel:#9c36b5; max-width:1900px; margin:0 auto; padding:10px 20px 14px; display:flex; flex-direction:column; gap:8px; min-height:100svh; }
.gh { display:flex; align-items:center; gap:10px 18px; flex-wrap:wrap; }
.gh-id { display:flex; align-items:center; gap:10px; min-width:0; flex:1 1 260px; }
.gh-id .homelink { margin:0 4px 0 0; display:inline-flex; align-items:center; gap:8px; height:44px; padding:0 18px 0 14px; border-radius:12px; background:var(--c-action); color:#fff;
  font-size:16px; font-weight:800; text-decoration:none; white-space:nowrap; flex:none; } .gh-id .homelink:hover { filter:brightness(1.12); }
.gh-id .homelink:focus-visible { outline:2px solid #ffc078; outline-offset:2px; }
.gh-id h1 { margin:0; font-size:18px; letter-spacing:-.01em; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; } .gh-id .vs { color:var(--muted); font-weight:400; }
.gh-id > div { min-width:0; }
.gamemeta { margin:1px 0 0; display:flex; flex-wrap:wrap; gap:0 10px; font-size:12.5px; color:var(--fg2); } .gamemeta span::before { content:"·"; margin-right:10px; color:var(--muted); }
.result.win { color:var(--c-good); } .result.loss { color:var(--c-bad); } .result { font-weight:700; }
.vtabs { display:flex; gap:2px; padding:3px; border-radius:10px; background:var(--sec); border:1px solid var(--line); }
.vtabs button, .dtabs button, .subtabs button { all:unset; box-sizing:border-box; cursor:pointer; text-align:center; white-space:nowrap; color:var(--fg2); font-weight:600; }
.vtabs button { padding:7px 16px; border-radius:7px; font-size:13.5px; min-height:34px; }
.vtabs button[aria-selected=true] { background:var(--accent); color:var(--accent-fg); }
.vtabs button:focus-visible, .dtabs button:focus-visible, .subtabs button:focus-visible, .ctl button:focus-visible, .ovr button:focus-visible, .keys button:focus-visible,
.cmpr:focus-visible, .ev:focus-visible, .lnk:focus-visible, .row:focus-visible, [data-seg]:focus-visible, .mchip:focus-visible, .tgo:focus-visible, .nx:focus-visible,
.sims a:focus-visible, .rpbig:focus-visible, .rpctl button:focus-visible, .playline:focus-visible, .movelist button:focus-visible, select:focus-visible, .tlinfo:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.gh-act { display:flex; align-items:center; gap:8px; margin-left:auto; }
.storycta { display:inline-flex; align-items:center; min-height:36px; padding:0 14px; border-radius:8px; background:var(--c-action); color:#fff; text-decoration:none; font-weight:700; font-size:13px; white-space:nowrap; } .storycta:hover { filter:brightness(1.12); }
.note { margin:0; padding:8px 12px; border-radius:9px; border:1px solid var(--line); background:var(--sec); font-size:13px; color:var(--fg2); } .note b { color:var(--fg); } .note a { color:var(--accent); }
.view[hidden] { display:none !important; }
.quiet { margin:0; color:var(--fg2); font-size:13.5px; line-height:1.5; }
.lnk { all:unset; cursor:pointer; color:var(--accent); font-weight:600; font-size:inherit; text-decoration:underline; text-underline-offset:2px; }

/* ---- Review: board | decision | moves, with the timeline across the bottom */
.v-review { display:flex; flex-direction:column; gap:8px; min-height:0; }
.obs { margin:0; display:flex; align-items:center; gap:10px; font-size:13px; color:var(--fg2); min-height:24px; white-space:nowrap; overflow:hidden; }
.obs .obs-t { overflow:hidden; text-overflow:ellipsis; } .obs .obs-t b { color:var(--fg); font-weight:600; } .obs button { flex:none; }
.obs .backi { all:unset; cursor:pointer; padding:3px 10px; border-radius:999px; border:1px solid var(--accent); color:var(--fg); font-weight:700; font-size:12.5px; }
.obs .clr { all:unset; cursor:pointer; width:24px; height:24px; display:inline-grid; place-items:center; border-radius:50%; color:var(--fg2); } .obs .clr:hover { background:var(--s1-soft); }
.ws { display:grid; grid-template-columns:minmax(0,43fr) minmax(0,42fr) minmax(176px,15fr); gap:10px; min-height:0; }
.boardcol, .ctxcol, .moves, .tl { background:var(--sec); border:1px solid var(--line); border-radius:var(--radius); min-width:0; }
.boardcol { display:flex; flex-direction:column; gap:5px; padding:8px 10px; min-height:0; }
.pl { display:flex; align-items:center; gap:7px; font-size:12.5px; font-weight:600; line-height:1.2; }
.dotc { width:11px; height:11px; border-radius:50%; border:1px solid var(--muted); flex:none; } .dotc.w { background:#f0f0f0; } .dotc.b { background:#222; }
.boardwrap { display:flex; justify-content:center; gap:6px; container-type:inline-size; }
svg.board { --b:calc(100cqw - 22px); width:var(--b); height:var(--b); border-radius:5px; display:block; touch-action:pan-y; }
.evalbar { position:relative; width:16px; border-radius:3px; background:#2b2b2b; overflow:hidden; flex:none; }
.evalbar i { position:absolute; left:0; right:0; bottom:0; background:#eee; transition:height .25s; }
.evalbar span { position:absolute; left:50%; top:4px; transform:translateX(-50%); writing-mode:vertical-rl; font-size:10.5px; color:#888; white-space:nowrap; }
.varbar { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:5px 9px; border-radius:8px; border:1px solid var(--sel); background:color-mix(in srgb, var(--sel) 12%, transparent); font-size:12.5px; }
.varbar .vt { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; } .varbar .vt b { color:#e599f7; } .varbar[hidden] { display:none; }
.vback { all:unset; cursor:pointer; font-weight:700; font-size:12.5px; white-space:nowrap; }
.ctlrow { display:flex; align-items:center; justify-content:space-between; gap:6px 10px; flex-wrap:wrap; }
.ctl, .ovr, .keys { display:flex; align-items:center; gap:4px; }
.ctl button, .ovr > button, .keys button, .ovl summary { all:unset; box-sizing:border-box; cursor:pointer; display:inline-grid; place-items:center; min-width:34px; height:34px; border-radius:7px; border:1px solid var(--line); background:var(--card); color:var(--fg); font-size:13px; }
.ctl button:hover, .ovr > button:hover, .keys button:hover, .ovl summary:hover { border-color:var(--fg2); }
.ctl .mv { min-width:74px; text-align:center; font-weight:700; font-variant-numeric:tabular-nums; font-size:13.5px; }
.keys .keylab { font-size:12px; color:var(--fg2); padding:0 4px; white-space:nowrap; max-width:230px; overflow:hidden; text-overflow:ellipsis; } .keys button { border-color:color-mix(in srgb, var(--accent) 55%, var(--line)); }
.ctl .keys, .movesbtn { display:none !important; }
.overlay-presets { display:flex; gap:2px; padding:2px; border-radius:8px; border:1px solid var(--line); background:var(--card); }
.overlay-presets button { all:unset; box-sizing:border-box; cursor:pointer; padding:0 10px; height:28px; display:inline-flex; align-items:center; border-radius:6px; font-size:12.5px; color:var(--fg2); font-weight:600; }
.overlay-presets button.on { background:color-mix(in srgb, var(--accent) 22%, transparent); color:var(--fg); box-shadow:inset 0 0 0 1px var(--accent); }
.ovl { position:relative; } .ovl summary { list-style:none; } .ovl summary::-webkit-details-marker { display:none; } .ovl[open] summary { border-color:var(--accent); }
.ovl-pop { position:absolute; right:0; bottom:40px; z-index:6; width:min(300px, 86vw); padding:10px 12px; border-radius:10px; border:1px solid var(--line2, var(--line)); background:var(--card); box-shadow:0 8px 28px rgba(0,0,0,.5); }
.legend { display:grid; gap:2px; } .cat { display:flex; align-items:center; gap:7px; font-size:13px; min-height:30px; cursor:pointer; } .cat svg { width:28px; height:10px; flex:none; } .cat.all { margin-top:6px; padding-top:6px; border-top:1px solid var(--line); }
.hint { margin:6px 0 0; font-size:12px; color:var(--muted); }
.arrowkey { margin:0; display:flex; flex-wrap:wrap; gap:1px 12px; font-size:12px; color:var(--fg2); line-height:1.3; } .arrowkey[hidden] { display:none; }
.arrowkey span { display:inline-flex; align-items:center; gap:5px; } .arrowkey svg { width:22px; height:10px; flex:none; } .arrowkey .aknote { color:var(--muted); }

.ctxcol { display:flex; flex-direction:column; min-height:0; }
.ctxhead { padding:10px 14px 9px; border-bottom:1px solid var(--line); }
.ch-top { display:flex; align-items:baseline; justify-content:space-between; gap:6px 12px; flex-wrap:wrap; }
.ctxhead h2 { margin:0; font-size:21px; letter-spacing:-.02em; line-height:1.15; }
.ctxhead .cb { display:inline-flex; align-items:center; gap:6px; font-size:12.5px; color:var(--fg2); } .ctxhead .cb .alsoc { color:var(--muted); }
.ctxhead .cw { margin:2px 0 0; font-size:13px; color:var(--fg2); font-variant-numeric:tabular-nums; }
.ctxhead .chl { margin:6px 0 0; font-size:16.5px; font-weight:650; line-height:1.3; color:var(--fg); } .ctxhead .chl:empty { display:none; }
.dtabs { display:flex; gap:0; padding:0 8px; border-bottom:1px solid var(--line); }
.dtabs button { padding:8px 12px; font-size:13px; border-bottom:2px solid transparent; margin-bottom:-1px; min-height:36px; } .dtabs button[aria-selected=true] { color:var(--fg); border-bottom-color:var(--accent); }
.dtabs .narrow { display:none; }
.dpanel { padding:10px 14px 12px; min-height:0; overflow-y:auto; scrollbar-width:thin; flex:1; } .dpanel[hidden] { display:none; }

/* candidates compared: the centrepiece of a decision */
.cmp { display:grid; gap:3px; }
.cmpr { all:unset; box-sizing:border-box; cursor:pointer; display:grid; grid-template-columns:minmax(0,1.3fr) minmax(64px,1.5fr) 40px minmax(74px,auto); gap:2px 10px; align-items:center; padding:5px 8px; border-radius:8px; border:1px solid transparent; min-height:38px; }
.cmpr:hover { background:var(--s1-soft); } .cmpr.on { border-color:var(--sel); background:color-mix(in srgb, var(--sel) 12%, transparent); }
.cm { display:flex; align-items:baseline; gap:4px 8px; flex-wrap:wrap; min-width:0; } .cm b { font-size:15.5px; font-variant-numeric:tabular-nums; }
.tg { font-size:11.5px; color:var(--fg2); white-space:nowrap; } .tg.played { color:var(--accent); font-weight:700; } .tg.none { color:var(--muted); }
.cbar { position:relative; height:12px; border-radius:4px; background:color-mix(in srgb, var(--fg) 9%, transparent); } .cbar i { position:absolute; left:0; top:0; bottom:0; border-radius:4px; background:var(--c-neutral); }
.cmpr.strong .cbar i { background:var(--c-good); } .cmpr.reasonable .cbar i { background:var(--c-caution); } .cmpr.costly .cbar i { background:var(--c-bad); }
.cbar u { position:absolute; top:-3px; bottom:-3px; width:2px; background:var(--fg); opacity:.5; }
.cv { font-size:14.5px; font-weight:700; text-align:right; font-variant-numeric:tabular-nums; } .cd { font-size:12px; color:var(--fg2); white-space:nowrap; font-variant-numeric:tabular-nums; }
.cmpmore { margin:4px 0 0 8px; font-size:12.5px; }
.cmpd { margin:6px 0 0; padding:7px 10px; border-radius:8px; border:1px solid var(--sel); background:color-mix(in srgb, var(--sel) 10%, transparent); font-size:13px; color:var(--fg2); display:flex; flex-wrap:wrap; align-items:center; gap:6px 10px; }
.cmpd[hidden] { display:none; } .cmpd p { margin:0; flex:1 1 220px; line-height:1.4; } .cmpd b { color:var(--fg); } .cmpd .linetxt { flex-basis:100%; font-variant-numeric:tabular-nums; } .cmpd .linetxt[hidden] { display:none; }
.playline { all:unset; box-sizing:border-box; cursor:pointer; font-weight:700; font-size:12.5px; padding:5px 10px; border-radius:7px; border:1px solid var(--line); background:var(--card); min-height:32px; display:inline-flex; align-items:center; } .playline:hover { border-color:var(--sel); }
.voice { margin:10px 0 0; display:flex; align-items:baseline; gap:8px; flex-wrap:wrap; padding:6px 11px; border-radius:10px; border-left:3px solid var(--accent); background:color-mix(in srgb, var(--accent) 8%, transparent); }
.voice q { font-size:15px; font-style:italic; color:var(--fg); quotes:"\\201C" "\\201D"; } .voice small { font-size:11.5px; color:var(--muted); } .voice > span { color:var(--accent); font-size:15px; }
.voice.none { border-left-color:var(--c-neutral); background:none; color:var(--fg2); font-size:13px; padding:2px 0 2px 10px; }
.reco { margin:10px 0 0; font-size:14px; line-height:1.5; padding-left:10px; border-left:3px solid var(--accent); } .reco.keep { border-left-color:var(--c-good); }
.reco b { font-size:11px; letter-spacing:.07em; text-transform:uppercase; color:var(--muted); margin-right:6px; }
.acts { margin:10px 0 0; display:flex; flex-wrap:wrap; gap:6px; align-items:center; }
.acts a.go, .tgo { display:inline-flex; align-items:center; min-height:34px; padding:5px 12px; border-radius:7px; background:#e27930; color:#1a1108; text-decoration:none; font-size:12.5px; font-weight:800; }
.nx, .acts .savepos, .tgo.alt { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:center; min-height:34px; padding:5px 11px; border-radius:7px; border:1px solid var(--line); color:var(--fg); background:none; font-size:12.5px; font-weight:600; text-decoration:none; }
.nx:hover, .sims a:hover, .acts .savepos:hover, .tgo.alt:hover { border-color:var(--fg2); } .acts .savepos[disabled] { opacity:.6; cursor:default; }
.full { margin:10px 0 0; } .full > summary { font-size:12.5px; }
.cq { margin:8px 0 0; padding-left:10px; border-left:2px solid var(--line2, var(--line)); } .cq .ck { margin:0; font-size:11.5px; font-weight:700; color:var(--muted); } .cq .ct { margin:1px 0 0; font-size:13.5px; line-height:1.5; color:var(--fg); max-width:74ch; }
.simk { margin:10px 0 4px; font-size:12.5px; color:var(--fg2); } .sims { display:flex; flex-wrap:wrap; gap:6px; }
.sims a { display:inline-flex; align-items:baseline; gap:6px; min-height:32px; padding:5px 10px; border-radius:7px; border:1px solid var(--line); text-decoration:none; color:var(--fg); font-size:12.5px; } .sims small { color:var(--muted); font-size:11.5px; }
.cmpnote { margin:8px 0 0; font-size:12px; color:var(--muted); line-height:1.4; }

/* recorded thinking: what was recorded, in order */
.rphead { display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; margin:0 0 8px; }
.rpbig { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:center; gap:6px; min-height:36px; padding:5px 14px; border-radius:999px; background:var(--accent); color:var(--accent-fg); font-size:13px; font-weight:800; }
.rpctl { display:inline-flex; gap:4px; align-items:center; } .rpctl button { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:center; justify-content:center; min-height:34px; min-width:34px; padding:2px 10px; border-radius:999px; border:1px solid var(--accent); font-size:12.5px; font-weight:700; } .rpctl button[disabled] { opacity:.35; cursor:default; }
.rphead small { font-size:12px; color:var(--muted); }
.rstrip { list-style:none; margin:0; padding:0; display:flex; flex-wrap:wrap; gap:6px 0; align-items:center; }
.rstrip li { display:inline-flex; align-items:center; max-width:100%; } .rstrip li + li::before { content:"\\2192"; color:var(--muted); margin:0 5px; font-size:12px; }
.ev { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:baseline; gap:5px; padding:4px 9px; min-height:32px; border-radius:8px; border:1px solid var(--line); background:var(--card); font-size:13px; min-width:0; }
.ev .ic { font-size:11px; color:var(--muted); align-self:center; } .ev b { font-variant-numeric:tabular-nums; } .ev small { font-size:11px; color:var(--muted); white-space:nowrap; } .ev em { font-style:normal; font-size:11.5px; color:var(--fg2); }
.ev-cand { border-left:3px solid #15781B; } .ev-idea { border-left:3px dashed #e8590c; } .ev-said { border-radius:12px 12px 12px 2px; border-color:color-mix(in srgb, var(--accent) 45%, var(--line)); font-style:italic; }
.ev-said b { font-weight:500; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:22ch; } .ev-played { background:color-mix(in srgb, var(--accent) 18%, transparent); border-color:var(--accent); font-weight:700; }
.ev.how-hover { border-left-style:dotted; } .ev:hover { border-color:var(--fg2); } .ev.on { border-color:var(--sel); background:color-mix(in srgb, var(--sel) 14%, transparent); }
.ev.later { opacity:.3; } .ev.now { box-shadow:0 0 0 2px var(--accent); }
.rlab { margin:12px 0 5px; font-size:12px; font-weight:700; color:var(--fg2); } .rlab i { font-style:normal; font-weight:400; color:var(--muted); margin-left:6px; }
.qcards { display:flex; flex-wrap:wrap; gap:6px; } .qcard { margin:0; padding:6px 11px 7px; border-radius:10px; border-left:3px solid var(--accent); background:color-mix(in srgb, var(--accent) 8%, transparent); font-size:14.5px; line-height:1.45; font-style:italic; max-width:72ch; }
.qcard.on { box-shadow:0 0 0 2px var(--sel); }
.tag { display:inline-block; padding:3px 8px; border-radius:7px; border:1px solid var(--line); font-size:13px; margin:0 4px 4px 0; }
.dline, .rfoot { margin:10px 0 0; font-size:12.5px; color:var(--fg2); } .rfoot { color:var(--muted); }
.eline { all:unset; box-sizing:border-box; cursor:pointer; display:block; width:100%; padding:7px 10px; margin:0 0 5px; border:1px solid var(--line); border-radius:8px; font-size:13px; background:var(--card); }
.eline:hover { border-color:var(--sel); } .eline b { display:block; line-height:1.45; overflow-wrap:anywhere; } .eline small { color:var(--muted); font-size:11.5px; }
.cl-line { margin:0 0 6px; font-size:13px; color:var(--fg2); line-height:1.45; } .cl-line b { color:var(--fg); }
.cl-line.why { margin:0 0 10px; padding:9px 11px; border:1px solid var(--line); border-left:3px solid var(--accent); border-radius:8px; background:var(--card); color:var(--fg); overflow-wrap:anywhere; } .cl-line.why b { display:block; margin-bottom:3px; } .cl-line.why small { display:block; margin-top:4px; color:var(--muted); font-size:11.5px; }

/* move history */
.moves { display:flex; flex-direction:column; min-height:0; }
.mhead { display:flex; align-items:center; gap:8px; padding:8px 10px; border-bottom:1px solid var(--line); } .mhead b { font-size:13.5px; }
.mhead select, .tlhead select { appearance:auto; background:var(--card); color:var(--fg); border:1px solid var(--line); border-radius:7px; padding:4px 6px; font:inherit; font-size:12.5px; min-height:30px; max-width:100%; min-width:0; flex:1; }
.sheetx { all:unset; display:none; cursor:pointer; width:36px; height:36px; place-items:center; font-size:22px; border-radius:8px; }
.c-moves { flex:1; min-height:0; overflow-y:auto; scrollbar-width:thin; padding:4px 6px 8px; }
.movelist { display:grid; grid-template-columns:30px 1fr 1fr; gap:1px 2px; font-variant-numeric:tabular-nums; }
.movelist .no { color:var(--muted); padding:5px 3px; font-size:11.5px; align-self:center; }
.movelist button { all:unset; box-sizing:border-box; cursor:pointer; padding:3px 6px; border-radius:6px; font-size:12.5px; min-height:28px; display:flex; align-items:center; gap:4px; }
.movelist button:hover { background:var(--s1-soft); } .movelist button.cur { color:#f6d1aa; background:#47301f; box-shadow:inset 0 0 0 1px var(--accent); font-weight:700; }
.movelist button.costly { font-weight:700; } .movelist .tbadge.sm { width:15px; height:15px; font-size:9.5px; border-radius:4px; } .movelist.filtered button:not(.hit):not(.cur) { opacity:.3; }
.movelist.filtered button.hit:not(.cur) { box-shadow:inset 0 0 0 1px color-mix(in srgb, var(--accent) 50%, transparent); }
/* Notes: one move per row, and under each of your moves what was said and which moves were drawn or named */
.notesbtn { all:unset; box-sizing:border-box; cursor:pointer; font-size:12.5px; padding:0 9px; min-height:30px; display:inline-flex; align-items:center; border:1px solid var(--line); border-radius:7px; white-space:nowrap; }
.notesbtn[hidden] { display:none; } .notesbtn[aria-pressed=true] { background:#47301f; color:#f6d1aa; border-color:var(--accent); } .notesbtn:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.movelist button.mnote { display:none; }
.movelist.notes { grid-template-columns:30px minmax(0,1fr); } .movelist.notes > button { grid-column:2; } .movelist.notes > button.bl::before { content:'\\2026'; color:var(--muted); }
.movelist.notes button.mnote { display:block; min-height:0; margin:0 0 6px; padding:5px 8px; border-left:2px solid var(--line); border-radius:0 6px 6px 0; font-size:12px; line-height:1.4; color:var(--muted); font-variant-numeric:normal; }
.movelist.notes button.mnote.on { border-left-color:var(--accent); background:var(--s1-soft); }
.mnote q { display:block; color:var(--fg); font-style:italic; } .mnote span { display:block; } .mnote span b { color:var(--fg); font-weight:600; }
.movelist.filtered button.mnote { opacity:1; }
@media (min-width:1100px) { .ws.wnotes { grid-template-columns:minmax(0,40fr) minmax(0,36fr) minmax(250px,24fr); } }

/* the Thinking Timeline: the whole game on one line */
.tl { padding:6px 12px 6px; }
.tlhead { display:flex; align-items:center; gap:10px; flex-wrap:wrap; } .tlhead > b { font-size:13px; } .tlhead select { flex:0 1 190px; }
.tlinfo { all:unset; box-sizing:border-box; cursor:pointer; width:24px; height:24px; border-radius:50%; border:1px solid var(--line); display:inline-grid; place-items:center; font-size:12px; font-weight:700; font-style:italic; color:var(--fg2); font-family:Georgia, serif; }
.tlinfo[aria-expanded=true] { border-color:var(--accent); color:var(--fg); }
.tlaxis { margin-left:auto; display:flex; gap:12px; font-size:11.5px; color:var(--muted); font-variant-numeric:tabular-nums; } .tlnow { color:var(--accent); font-weight:700; }
.tlkey { margin:4px 0 0; font-size:12px; color:var(--fg2); line-height:1.4; max-width:120ch; } .tlkey[hidden] { display:none; }
.tlbox { margin-top:2px; } #tl { display:block; width:100%; cursor:pointer; color:var(--fg2); } #tl text { font-family:inherit; }

/* ---- Game Insights */
.v-insights, .v-deep { display:block; }
.gi-lead { display:grid; grid-template-columns:minmax(0,1.6fr) minmax(0,1fr); gap:14px 22px; align-items:start; padding:14px 18px; border-radius:var(--radius); border:1px solid color-mix(in srgb, var(--accent) 45%, var(--line)); background:var(--sec); }
.gi-lead h2 { margin:0 0 4px; font-size:23px; letter-spacing:-.02em; line-height:1.2; } .gi-lead .ib { margin:0 0 8px; font-size:14px; color:var(--fg2); line-height:1.5; }
.ih { margin:0 0 5px; font-size:13.5px; line-height:1.45; padding-left:10px; border-left:3px solid var(--c-good); } .ih.hl { border-left-color:var(--c-neutral); color:var(--fg2); }
.alsoline { margin:8px 0 0; display:flex; flex-wrap:wrap; gap:5px 6px; align-items:center; font-size:12px; color:var(--muted); }
.alsob { all:unset; box-sizing:border-box; font-size:12.5px; color:var(--fg2); padding:4px 10px; border-radius:999px; border:1px solid var(--line); } button.alsob { cursor:pointer; } button.alsob:hover { border-color:var(--fg2); color:var(--fg); }
.ins-metrics { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; align-content:start; }
.im { all:unset; box-sizing:border-box; cursor:pointer; padding:9px 11px; border-radius:10px; border:1px solid var(--line); background:var(--card); display:grid; gap:2px; align-content:start; }
.im b { font-size:22px; font-variant-numeric:tabular-nums; letter-spacing:-.02em; } .im span { font-size:12px; color:var(--fg2); line-height:1.3; }
.im:hover, [data-seg][aria-expanded=true] { border-color:var(--accent); }
.gi-grid { margin-top:12px; display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:12px; align-items:start; }
.gcard { padding:13px 15px 14px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); min-width:0; }
.gcard h3, .dblock h3 { margin:0 0 9px; font-size:15px; letter-spacing:-.01em; } .dblock h3 small { font-weight:400; color:var(--muted); font-size:12.5px; margin-left:8px; }
.gstats { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:10px 14px; margin:0 0 10px; }
.gstat b { display:block; font-size:28px; font-weight:800; letter-spacing:-.02em; line-height:1.05; font-variant-numeric:tabular-nums; } .gstat span { display:block; font-size:12.5px; color:var(--fg); line-height:1.3; margin-top:2px; } .gstat small { font-size:12px; color:var(--muted); }
.gnote { margin:9px 0 0; font-size:12px; color:var(--muted); line-height:1.45; } .gsub { margin:10px 0 5px; font-size:12.5px; color:var(--fg2); font-weight:600; } .gsub:first-child { margin-top:0; }
.segwrap { margin:0; } .segt { margin:0 0 5px; font-size:12.5px; color:var(--fg2); font-weight:600; } .segt small { font-weight:400; color:var(--muted); }
.seg { display:flex; gap:2px; height:12px; border-radius:4px; overflow:hidden; } .seg i { display:block; min-width:4px; }
.segleg { display:flex; flex-wrap:wrap; gap:5px; margin-top:7px; }
.segb { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:center; gap:6px; padding:4px 9px 4px 7px; min-height:32px; border-radius:8px; border:1px solid var(--line); background:var(--card); font-size:12.5px; color:var(--fg2); }
.segb b { font-size:14.5px; color:var(--fg); font-variant-numeric:tabular-nums; } .segb i { width:11px; height:11px; border-radius:3px; flex:none; } .segb:hover { border-color:var(--fg2); color:var(--fg); }
.seg i.t-good, .segb i.t-good, .rt i.t-good { background:#2f9e44; } .seg i.t-quiet, .segb i.t-quiet { background:repeating-linear-gradient(135deg, #2f9e44 0 3px, transparent 3px 6px); box-shadow:inset 0 0 0 1.5px #2f9e44; }
.seg i.t-opp, .segb i.t-opp { background:#9c36b5; } .seg i.t-select, .segb i.t-select { background:#e8a400; } .seg i.t-bad, .segb i.t-bad, .rt i.t-bad { background:#e03131; }
.seg i.t-none, .segb i.t-none { background:transparent; box-shadow:inset 0 0 0 1.5px var(--c-neutral); } .rt i.t-time { background:var(--s1); }
.seg i.t-s-sv, .segb i.t-s-sv { background:#20c997; } .seg i.t-s-cr, .segb i.t-s-cr { background:#fd7e14; } .seg i.t-s-gu, .segb i.t-s-gu { background:#339af0; } .seg i.t-s-hu, .segb i.t-s-hu { background:#e64980; }
.segnone { margin:6px 0 0; font-size:12px; color:var(--muted); }
.rate { all:unset; box-sizing:border-box; display:grid; grid-template-columns:minmax(0,1fr) minmax(60px,1.2fr) auto; gap:8px; align-items:center; width:100%; padding:4px 6px; border-radius:7px; border:1px solid transparent; min-height:32px; font-size:13px; }
button.rate { cursor:pointer; } button.rate:hover:not([disabled]) { background:var(--s1-soft); } .rate .rl { color:var(--fg2); } .rate b { font-variant-numeric:tabular-nums; white-space:nowrap; }
.rt { display:block; height:10px; border-radius:4px; background:color-mix(in srgb, var(--fg) 9%, transparent); overflow:hidden; } .rt i { display:block; height:100%; border-radius:4px; }
.hrow { all:unset; box-sizing:border-box; cursor:pointer; display:grid; grid-template-columns:auto minmax(0,1fr) auto; gap:9px; align-items:baseline; width:100%; padding:5px 6px; border-radius:7px; border:1px solid transparent; font-size:13px; min-height:32px; }
.hrow:hover { background:var(--s1-soft); } .hrow b { font-variant-numeric:tabular-nums; white-space:nowrap; } .hrow span { color:var(--fg2); } .hrow em { font-style:normal; font-size:11.5px; padding:1px 7px; border-radius:999px; border:1px solid var(--line); color:var(--fg2); white-space:nowrap; }
.hrow em.h-recurring { border-color:var(--c-caution); color:var(--fg); }
.rng { margin:10px 0 0; } .rng p { margin:0 0 5px; font-size:13px; } .rng p small { color:var(--muted); font-size:12px; }
.rtrack { position:relative; height:12px; border-radius:6px; background:color-mix(in srgb, var(--fg) 8%, transparent); }
.rtrack i { position:absolute; top:0; bottom:0; border-radius:6px; background:color-mix(in srgb, var(--s1) 45%, transparent); } .rtrack u { position:absolute; top:-2px; bottom:-2px; width:2px; background:var(--fg2); }
.rtrack b { position:absolute; top:50%; width:12px; height:12px; margin:-6px 0 0 -6px; border-radius:50%; background:var(--accent); box-shadow:0 0 0 2px var(--sec); }
.wl { margin:0; padding-left:18px; font-size:13.5px; color:var(--fg2); line-height:1.5; } .wl em { color:var(--muted); font-size:12px; }
.trainrec p { margin:0; font-size:13.5px; line-height:1.5; } .tgos { display:flex; flex-wrap:wrap; gap:7px; margin-top:10px !important; }
.drill { margin:10px 0 0; padding:9px 11px; border-radius:9px; border:1px solid var(--accent); background:var(--card); }
.drill p { margin:0 0 7px; font-size:13px; color:var(--fg2); line-height:1.45; } .drill p b { color:var(--fg); }
.dchips { display:flex; flex-wrap:wrap; gap:5px; max-height:124px; overflow-y:auto; scrollbar-width:thin; }
.mchip { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; flex-direction:column; justify-content:center; padding:3px 9px; min-height:36px; border-radius:8px; border:1px solid var(--line); background:var(--sec); line-height:1.25; }
.mchip b { font-size:13px; } .mchip small { font-size:11px; color:var(--muted); } .mchip:hover { border-color:var(--accent); }
.gi-lead .drill { grid-column:1 / -1; margin:0; }

/* ---- Deep Analysis: one subject at a time */
.subtabs { display:flex; flex-wrap:wrap; gap:2px; border-bottom:1px solid var(--line); margin-bottom:12px; }
.subtabs button { padding:9px 13px; font-size:13.5px; border-bottom:2px solid transparent; margin-bottom:-1px; min-height:38px; } .subtabs button[aria-selected=true] { color:var(--fg); border-bottom-color:var(--accent); }
.subv[hidden] { display:none; }
.dblock { padding:14px 16px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); margin:0 0 12px; min-width:0; }
.dblock .intro { margin:-3px 0 10px; font-size:13px; color:var(--fg2); line-height:1.5; max-width:110ch; }
.row { all:unset; box-sizing:border-box; display:block; width:100%; padding:8px 10px; border-top:1px solid var(--line); font-size:13.5px; color:var(--fg2); line-height:1.45; } button.row { cursor:pointer; } button.row:hover { background:var(--s1-soft); }
.row b { color:var(--fg); } p.row { margin:0; }
.chartbox { min-width:0; } .chartbox svg.timeline { height:auto; min-height:230px; cursor:pointer; }
.stats { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:8px; } .stats .st { padding:9px 11px; border-radius:9px; border:1px solid var(--line); background:var(--card); }
.stats .st b { display:block; font-size:19px; font-variant-numeric:tabular-nums; } .stats .st span { font-size:12px; color:var(--fg2); } .stats .st em { display:block; font-style:normal; color:var(--muted); font-size:11px; }
.method p { margin:0 0 9px; font-size:13.5px; color:var(--fg2); line-height:1.55; max-width:100ch; } .method b { color:var(--fg); }
.sheetbg { position:fixed; inset:0; background:rgba(0,0,0,.55); z-index:19; } .sheetbg[hidden] { display:none; }

/* ---- desktop: the Review fills the window and nothing but its own panels scroll */
@media (min-width:861px) and (min-height:600px) {
  .review[data-view=review] { height:100svh; } .v-review { flex:1; } .ws { flex:1; }
  .boardwrap { flex:1; min-height:0; container-type:size; } svg.board { --b:min(100cqw - 22px, 100cqh); } .evalbar { height:min(100cqw - 22px, 100cqh); }
}
@media (min-width:861px) and (max-height:599px) { .boardwrap { max-width:440px; width:100%; margin:0 auto; } .dpanel { max-height:420px; } .c-moves { max-height:420px; } }
/* a narrower desktop or a tablet on its side: board and decision, with the move list in a sheet */
@media (min-width:861px) and (max-width:1099px) {
  .ws { grid-template-columns:minmax(0,47fr) minmax(0,53fr); } .movesbtn { display:inline-grid !important; padding:0 10px; }
}
@media (max-width:1099px) {
  .moves { position:fixed; left:0; right:0; bottom:0; z-index:20; max-height:72svh; border-radius:16px 16px 0 0; transform:translateY(105%); transition:transform .2s; visibility:hidden; }
  .sheet-open .moves { transform:none; visibility:visible; } .sheetx { display:inline-grid; } .movelist button { min-height:40px; font-size:14px; } .movelist.notes button.mnote { min-height:0; font-size:13.5px; } .movelist .no { font-size:13px; }
  .mhead select { min-height:38px; }
}
@media (max-width:1280px) { .gi-grid { grid-template-columns:repeat(2, minmax(0,1fr)); } .gi-lead { grid-template-columns:1fr; } .vtabs button { padding:7px 12px; } }
/* ---- a phone (and a tablet upright): the decision, the board, the timeline, then one panel at a time */
@media (max-width:860px) {
  .review { padding:8px 10px 70px; gap:7px; min-height:0; }
  .gh { gap:7px 10px; } .gh-id { flex-basis:100%; } .gh-id h1 { font-size:16px; } .gamemeta { font-size:12px; gap:0 7px; } .gamemeta span::before { margin-right:7px; }
  .vtabs { flex:1; } .vtabs button { flex:1; padding:6px 4px; font-size:13px; min-height:36px; } .gh-act .storycta { min-height:36px; padding:0 10px; font-size:12px; } .gh-act .share-btn span { display:none; }
  .obs:not(.focus) { display:none; }
  .ws, .ctxcol { display:contents; } .v-review { gap:7px; }
  .ctxhead { order:1; background:var(--sec); border:1px solid var(--line); border-radius:var(--radius); padding:8px 12px; } .ctxhead h2 { font-size:18px; } .ctxhead .chl { font-size:15px; margin-top:4px; } .ctxhead .cb .alsoc { display:none; }
  .boardcol { order:2; padding:7px; } .tl { order:3; } .dtabs { order:4; background:var(--sec); border:1px solid var(--line); border-radius:var(--radius) var(--radius) 0 0; border-bottom:0; margin-bottom:-7px; padding:0 4px; }
  .dtabs button { flex:1; min-height:44px; } .dtabs .wide { display:none; } .dtabs .narrow { display:inline; }
  .dpanel { order:5; background:var(--sec); border:1px solid var(--line); border-radius:0 0 var(--radius) var(--radius); overflow:visible; padding:10px 12px 12px; }
  svg.board { --b:calc(100cqw - 20px); } .evalbar { width:14px; }
  .ctl { position:fixed; left:0; right:0; bottom:0; z-index:15; padding:7px 10px calc(7px + env(safe-area-inset-bottom)); background:color-mix(in srgb, var(--bg) 94%, transparent); border-top:1px solid var(--line); justify-content:space-between; backdrop-filter:blur(6px); }
  .ctl button { min-width:42px; height:42px; } .ctl [data-go=first], .ctl [data-go=last] { display:none; } .ctl .mv { min-width:62px; }
  .ctl .keys { display:inline-flex !important; } .ctl .keys .keylab { display:none; } .tlhead .keys { display:none; } .movesbtn { display:inline-grid !important; padding:0 12px; font-weight:700; }
  .ovr { width:100%; justify-content:space-between; } .ovr > button, .ovl summary { min-width:40px; height:38px; } .overlay-presets button { height:34px; padding:0 12px; } .ovl-pop { bottom:44px; }
  .tlhead select { flex:1; min-height:36px; } .tlaxis .tlend { display:none; } .tlinfo { width:32px; height:32px; }
  .cmpr { grid-template-columns:minmax(0,1fr) 44px auto; min-height:44px; } .cmpr .cm { grid-column:1 / -1; } .cmpr .cbar { grid-column:1; }
  .ev, .nx, .sims a, .acts .savepos, .segb, .playline { min-height:40px; } .acts a.go, .tgo, .rpbig { min-height:44px; } .rpctl button { min-height:40px; min-width:40px; }
  .gi-grid { grid-template-columns:1fr; } .gi-lead { padding:12px 13px; } .gi-lead h2 { font-size:20px; } .gcard, .dblock { padding:12px 13px; } .gstat b { font-size:24px; }
  .im { padding:8px 9px; } .im b { font-size:18px; } .im span { font-size:11.5px; } .rate { grid-template-columns:minmax(0,1.2fr) minmax(40px,1fr) auto; }
  .subtabs { flex-wrap:nowrap; overflow-x:auto; scrollbar-width:none; } .subtabs button { min-height:44px; flex:none; } .mchip { min-height:40px; }
}
@media (prefers-reduced-motion:reduce) { .moves, .evalbar i { transition:none; } }

/* under the board: what the arrows are, or the variation / replay being shown (one fixed slot, so the board never jumps) */
.under { min-height:32px; display:flex; align-items:center; } .under > * { flex:1; min-width:0; }
@media (min-width:861px) { .under { height:32px; overflow:hidden; } .arrowkey { max-height:32px; overflow:hidden; } }
@media (min-width:861px) and (max-height:760px) { .obs:not(.focus) { display:none; } .review { padding-top:6px; padding-bottom:8px; gap:6px; } .v-review { gap:6px; } }
@media (max-width:860px) { .boardwrap { width:100%; max-width:calc(100svh - 400px); min-width:min(100%, 280px); margin:0 auto; } }
.rate.still { cursor:default; }
.gh-act .share-btn, .gh-act [data-share] { min-height:36px; }
button[disabled] { opacity:.45; cursor:default; }
/* Game Insights cards pack into columns, so a short card never leaves a hole beside a tall one */
.gi-grid { display:block; columns:3; column-gap:12px; } .gcard { break-inside:avoid; margin:0 0 12px; }
@media (max-width:1280px) { .gi-grid { display:block; columns:2; } }
@media (max-width:860px) { .gi-grid { columns:1; }
  .gh-id { flex:1 1 0; order:1; } .gh-act { order:2; margin-left:0; } .vtabs { order:3; flex:1 1 100%; } .storycta .lg { display:none; }
  .ctl .keys button { font-size:11px; line-height:1; } .ctl .keys button::after { content:"key"; font-size:9.5px; color:var(--fg2); font-weight:600; } }
/* the shared time card inside its Deep Analysis block: the block already carries its title, sentence and rows */
.dblock .timecard { border:0; padding:0; margin:0 0 6px; background:none; } .dblock .timecard h3, .dblock .timecard .tc-lead, .dblock .timecard .tc-list { display:none; }
.storycta { gap:5px; }

/* ---- Insights: one aligned dashboard */
.eyebrow { margin:0 0 4px; font-size:11.5px; font-weight:700; letter-spacing:.06em; text-transform:uppercase; color:var(--fg2); }
.gi-mods { margin-top:12px; display:grid; grid-template-columns:repeat(4, minmax(0,1fr)); gap:12px; align-items:stretch; }
.gi-mods.n3 { grid-template-columns:repeat(3, minmax(0,1fr)); } .gi-mods.n2 { grid-template-columns:repeat(2, minmax(0,1fr)); } .gi-mods.n1 { grid-template-columns:minmax(0,1fr); }
.mod { display:flex; flex-direction:column; gap:8px; padding:13px 15px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); min-width:0; }
.mod h3 { margin:0; font-size:14.5px; letter-spacing:-.01em; }
.mod p { margin:0; font-size:13.5px; line-height:1.5; color:var(--fg2); }
.mod .gnote { margin:0; }
.mbig { display:grid; grid-template-columns:auto minmax(0,1fr); gap:10px; align-items:center; }
.mbig b { font-size:30px; letter-spacing:-.03em; color:var(--fg); font-variant-numeric:tabular-nums; line-height:1; }
.mbig span { font-size:12.5px; color:var(--fg2); line-height:1.35; } .mbig small { display:block; color:var(--muted); font-size:11.5px; }
.modgo { all:unset; box-sizing:border-box; cursor:pointer; margin-top:auto; padding-top:6px; font-size:12.5px; font-weight:700; color:var(--fg); min-height:30px; display:inline-flex; align-items:center; }
.modgo:hover { text-decoration:underline; } .modgo:focus-visible, .xrow:focus-visible, .fchip:focus-visible, .qcard2:focus-visible, .quad:focus-visible, .stc:focus-visible, .xcard:focus-visible, #tm:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.mod .drill { margin:0; }
.gi-foot { margin-top:12px; display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.5fr); gap:12px; align-items:stretch; }
.gi-foot .mod:only-child { grid-column:1 / -1; }
.mod.well { border-left:3px solid var(--c-good); } .mod.well p { color:var(--fg); }
.mod.train .trainrec { margin:0; padding:0; border:0; background:none; }

/* ---- Explore */
.subtabs button.methgo { margin-left:auto; font-size:12.5px; font-weight:500; color:var(--muted); text-decoration:underline; text-underline-offset:2px; }
.xwrap { display:grid; grid-template-columns:minmax(0,1fr); gap:16px; align-items:start; }
.xwrap.with-xp { grid-template-columns:minmax(0,1fr) clamp(330px, 29vw, 470px); }
.xh { margin:0 0 10px; font-size:19px; letter-spacing:-.02em; line-height:1.25; }
.xhome { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:12px; }
.xcard { all:unset; box-sizing:border-box; cursor:pointer; display:grid; gap:5px; align-content:start; padding:14px 16px; min-height:128px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); }
.xcard:hover { border-color:var(--fg2); }
.xc-t { font-size:15.5px; font-weight:700; letter-spacing:-.01em; } .xc-w { font-size:12.5px; color:var(--fg2); line-height:1.4; }
.xc-p { margin-top:4px; font-size:13px; color:var(--fg2); line-height:1.6; } .xc-p .seg { margin:2px 0 7px; } .xc-p b { color:var(--fg); font-size:15px; font-variant-numeric:tabular-nums; }
.seg.mini { height:8px; display:flex; }
.empty { margin:0; padding:22px 18px; border:1px dashed var(--line); border-radius:var(--radius); color:var(--fg2); font-size:13.5px; line-height:1.5; text-align:center; }
.qlead { margin:10px 0 12px; } .qlead2 { margin:0 0 12px; font-size:13.5px; color:var(--fg2); }

.qgrid { display:grid; grid-template-columns:repeat(2, minmax(0,1fr)); gap:12px; }
.qcard2 { all:unset; box-sizing:border-box; cursor:pointer; display:grid; gap:8px; align-content:start; padding:14px 16px; min-height:138px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); }
.qcard2:hover:not(.none) { border-color:var(--fg2); } .qcard2[aria-pressed=true] { border-color:var(--fg); box-shadow:inset 0 -3px 0 var(--fg); }
.qcard2.none { cursor:default; border-style:dashed; background:none; }
.qq { font-size:14.5px; font-weight:700; } .qv { display:grid; grid-template-columns:auto minmax(0,1fr); gap:10px; align-items:center; }
.qv b { font-size:30px; letter-spacing:-.03em; line-height:1; font-variant-numeric:tabular-nums; } .qv span { font-size:12.5px; color:var(--fg2); line-height:1.35; }
.qgo { font-size:12.5px; font-weight:700; } .qnone { font-size:13px; color:var(--fg2); line-height:1.45; }
.qgrid.picked { grid-template-columns:repeat(4, minmax(0,1fr)); gap:8px; }
.qgrid.picked .qcard2 { min-height:0; padding:9px 12px; gap:4px; } .qgrid.picked .seg, .qgrid.picked .qgo, .qgrid.picked .qv span, .qgrid.picked .qnone { display:none; }
.qgrid.picked .qq { font-size:12.5px; font-weight:600; color:var(--fg2); } .qgrid.picked .qv b { font-size:20px; }
.subv[data-q]:not([data-q=""]) .qlead { display:none; }
.qpanel { margin-top:12px; } .qh { margin:0 0 8px; font-size:15px; }

.fchips { display:flex; flex-wrap:wrap; gap:6px; margin:0 0 8px; }
.fchip { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:center; gap:6px; min-height:32px; padding:4px 11px; border-radius:16px; border:1px solid var(--line); font-size:12.5px; color:var(--fg2); }
.fchip b { color:var(--fg); font-variant-numeric:tabular-nums; } .fchip:hover { border-color:var(--fg2); }
.fchip.on { border-color:var(--fg); color:var(--fg); background:var(--card); }
.dot { display:inline-block; width:10px; height:10px; border-radius:3px; flex:none; }
.dot.t-good { background:#2f9e44; } .dot.t-select { background:#e8a400; } .dot.t-bad { background:#e03131; } .dot.t-opp { background:#9c36b5; } .dot.t-time { background:#339af0; }
.dot.t-none { box-shadow:inset 0 0 0 1.5px var(--c-neutral); } .dot.t-quiet { background:repeating-linear-gradient(135deg, #2f9e44 0 3px, transparent 3px 6px); box-shadow:inset 0 0 0 1.5px #2f9e44; }
.dot.t-s-sv { background:#20c997; } .dot.t-s-cr { background:#fd7e14; } .dot.t-s-gu { background:#339af0; } .dot.t-s-hu { background:#e64980; }
.xlist { display:grid; border-top:1px solid var(--line); }
.xrow { all:unset; box-sizing:border-box; cursor:pointer; display:grid; grid-template-columns:auto minmax(0,1fr) auto; gap:9px; align-items:center; padding:8px 10px; min-height:42px; border-bottom:1px solid var(--line); font-size:13.5px; }
.xrow[hidden] { display:none; } .xmore { display:none; } .xrow:hover { background:var(--s1-soft); }
.xrow.on { background:color-mix(in srgb, var(--fg) 9%, transparent); box-shadow:inset 3px 0 0 var(--accent); }
.xrow:not(:has(> .dot)) { grid-template-columns:minmax(0,1fr) auto; }
.xm small { color:var(--muted); font-size:12px; margin-left:4px; } .xs { font-size:12.5px; color:var(--fg2); text-align:right; }

.flow { display:flex; align-items:stretch; gap:10px; margin:0 0 12px; }
.fstep { flex:1; display:grid; gap:2px; align-content:start; padding:11px 14px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); }
.fstep small { font-size:11.5px; font-weight:700; letter-spacing:.06em; text-transform:uppercase; color:var(--fg2); }
.fstep b { font-size:24px; letter-spacing:-.02em; font-variant-numeric:tabular-nums; } .fstep span { font-size:12.5px; color:var(--fg2); line-height:1.35; }
.farrow { align-self:center; color:var(--muted); font-size:20px; }
.v-deep .segwrap { margin:0 0 10px; } .v-deep .segt small, .mod .segt small { font-size:11.5px; }
.thead, .xrow.trow { display:grid; grid-template-columns:minmax(92px,1fr) minmax(0,1.5fr) minmax(74px,1fr) 46px 40px 44px; gap:8px; align-items:center; }
.thead { padding:0 10px 5px; font-size:11.5px; font-weight:700; color:var(--muted); letter-spacing:.03em; }
.thead span:nth-child(n+4), .tc-p, .tc-l, .tc-t { text-align:right; font-variant-numeric:tabular-nums; }
.tc-m { display:inline-flex; align-items:center; gap:8px; } .tc-k { font-size:12.5px; color:var(--fg2); } .tc-r small { color:var(--muted); font-size:11.5px; }
.tc-l.cost { color:#ff8787; font-weight:700; }

.stgrid { display:grid; grid-template-columns:minmax(0,1.05fr) minmax(0,1fr); gap:20px; align-items:start; margin-bottom:12px; }
.qmap { display:grid; grid-template-columns:84px minmax(0,1fr) minmax(0,1fr); grid-template-rows:1fr 1fr auto; gap:6px; }
.ax { font-size:11.5px; font-weight:700; color:var(--fg2); } .ax i { display:block; font-style:normal; font-weight:400; color:var(--muted); }
.ay { grid-area:1 / 1; align-self:center; } .ay2 { grid-area:2 / 1; align-self:center; } .ax1 { grid-area:3 / 2; } .ax2 { grid-area:3 / 3; text-align:right; }
.quads { grid-area:1 / 2 / 3 / 4; display:grid; grid-template-columns:1fr 1fr; grid-auto-rows:1fr; gap:6px; }
.quad { all:unset; box-sizing:border-box; cursor:pointer; display:grid; gap:3px; align-content:start; padding:10px 12px; min-height:104px; border-radius:10px; border:1px solid color-mix(in srgb, var(--q) 55%, transparent); background:color-mix(in srgb, var(--q) 11%, transparent); }
.q-sv { --q:#20c997; } .q-cr { --q:#fd7e14; } .q-gu { --q:#339af0; } .q-hu { --q:#e64980; }
.quad:hover { border-color:var(--q); } .quad.on { border-color:var(--q); box-shadow:inset 0 0 0 2px var(--q); }
.quad .qn { font-size:13px; font-weight:700; } .quad b { font-size:26px; line-height:1; font-variant-numeric:tabular-nums; } .quad small { font-size:11.5px; color:var(--fg2); line-height:1.3; }
.qdots { display:flex; flex-wrap:wrap; gap:3px; min-height:9px; } .qdots i { width:9px; height:9px; border-radius:50%; background:var(--q); } .qdots i.c { box-shadow:0 0 0 2px #e03131; }
.ststat { margin:0 0 5px; font-size:13.5px; color:var(--fg2); line-height:1.45; } .ststat b { color:var(--fg); }
.ststrip { display:flex; flex-wrap:wrap; gap:3px; }
.stc { all:unset; box-sizing:border-box; cursor:pointer; width:24px; height:28px; border-radius:5px; }
.stc.s-sv { background:#20c997; } .stc.s-cr { background:#fd7e14; } .stc.s-gu { background:#339af0; } .stc.s-hu { background:#e64980; }
.stc.un { box-shadow:inset 0 0 0 1.5px var(--c-neutral); } .stc.cost { border-bottom:4px solid #e03131; }
.stc.on { outline:2px solid var(--fg); outline-offset:1px; } .stc.dim { opacity:.22; }
.ph { display:grid; grid-template-columns:78px minmax(0,1fr); gap:3px 10px; align-items:center; margin:0 0 7px; font-size:12.5px; color:var(--fg2); }
.ph small { grid-column:2; color:var(--muted); font-size:11.5px; }

.hgrid { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:24px; align-items:start; }
.hr { margin:0 0 16px; } .hr-t { margin:0 0 6px; font-size:14px; } .hr-t em, .mod em { font-style:normal; font-size:11px; color:var(--muted); border:1px solid var(--line); border-radius:8px; padding:1px 6px; margin-left:4px; }
.hr-n { display:flex; flex-wrap:wrap; gap:4px 18px; margin:0 0 9px; font-size:12.5px; color:var(--fg2); } .hr-n b { color:var(--fg); font-size:16px; font-variant-numeric:tabular-nums; } .hr-n small { color:var(--muted); font-size:11.5px; }
.recur { border-bottom:1px solid var(--line); }
.recur summary { cursor:pointer; list-style:none; display:grid; grid-template-columns:minmax(0,1.5fr) minmax(46px,.8fr) auto auto; gap:4px 10px; align-items:center; padding:9px 4px; min-height:42px; font-size:13.5px; }
.recur summary::-webkit-details-marker { display:none; }
.recur .rt { display:block; height:8px; border-radius:4px; overflow:hidden; background:color-mix(in srgb, var(--fg) 9%, transparent); } .recur .rt i { display:block; height:100%; border-radius:4px; }
.recur summary small { grid-column:1 / -1; color:var(--muted); font-size:12px; } .recur summary em { font-style:normal; font-size:11.5px; padding:1px 7px; border-radius:8px; border:1px solid var(--line); color:var(--fg2); }
.recur summary b { font-variant-numeric:tabular-nums; white-space:nowrap; } .recur[open] summary { background:var(--s1-soft); } .recur .sims { padding:4px 4px 10px; }

.tmgrid { display:grid; grid-template-columns:minmax(0,1.7fr) minmax(250px,1fr); gap:20px; align-items:start; }
.tmchart { min-width:0; } #tm { display:block; max-width:100%; cursor:pointer; }
.tml { font-size:11.5px; font-weight:700; fill:var(--fg2); } .tml2 { font-size:10.5px; fill:var(--muted); } .tmn { font-size:10.5px; fill:var(--muted); text-anchor:middle; } .tmn.s { text-anchor:start; }
.tmax { stroke:var(--line); } .tmmid { stroke:var(--line); stroke-dasharray:3 4; }
.tmwp { fill:none; stroke:var(--fg); stroke-width:2; stroke-linejoin:round; } .tmc { fill:none; stroke-width:2; stroke-linejoin:round; } .tmc.me { stroke:#339af0; } .tmc.op { stroke:#868e96; stroke-dasharray:5 4; }
.tmb { fill:#339af0; } .tmb.x, .tmx { fill:#e03131; } .tmk { fill:var(--fg2); } .tmcur { stroke:var(--accent); stroke-width:1.5; }
.tmread { margin:8px 0 0; padding:7px 10px; border-radius:8px; background:var(--sec); border:1px solid var(--line); font-size:13px; color:var(--fg2); min-height:34px; } .tmread b { color:var(--fg); }
.tmside .rate.still { cursor:default; }

.discs { display:grid; grid-template-columns:repeat(auto-fill, minmax(270px, 1fr)); gap:10px; }
.disc { display:flex; flex-direction:column; gap:6px; padding:12px 14px 4px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); min-width:0; }
.disc h4 { margin:0; font-size:14.5px; letter-spacing:-.01em; } .dmeta { margin:0; font-size:12px; color:var(--muted); }
.dq, .xq { margin:0; padding:2px 0 2px 10px; border-left:3px solid var(--fg2); font-size:13.5px; line-height:1.45; color:var(--fg); overflow-wrap:anywhere; }
.dq small, .dsys small, .xq small { display:block; font-size:11px; font-weight:700; letter-spacing:.05em; text-transform:uppercase; color:var(--muted); font-style:normal; }
.dsys { margin:0; font-size:13px; line-height:1.45; color:var(--fg2); }
.disc .dgo { margin-top:auto; border-bottom:0; border-top:1px solid var(--line); padding:6px 0; font-size:12.5px; font-weight:700; min-height:38px; }
.disc .dgo.on { box-shadow:none; background:none; } .disc:has(.dgo.on) { border-color:var(--fg); }

.xp { position:sticky; top:10px; display:grid; gap:9px; padding:11px 12px 12px; border-radius:var(--radius); border:1px solid var(--line); background:var(--sec); min-width:0; }
.xp[hidden] { display:none; }
.xp-head { display:flex; align-items:center; gap:8px; } .xp-title { font-size:15px; flex:1; min-width:0; }
.xp-nav { display:inline-flex; align-items:center; gap:6px; font-size:12px; color:var(--fg2); font-variant-numeric:tabular-nums; }
.xp-nav button, .xp-back { all:unset; box-sizing:border-box; cursor:pointer; min-width:34px; height:34px; padding:0 8px; border-radius:7px; border:1px solid var(--line); text-align:center; font-size:12.5px; }
.xp-back { display:none; } .xp-nav button:disabled { opacity:.35; cursor:default; } .xp-nav button:hover:not(:disabled) { border-color:var(--fg2); }
.xp-board { width:100%; margin:0 auto; } .xp-board svg { display:block; width:100%; height:auto; aspect-ratio:1; border-radius:6px; }
.xp-ev { display:grid; gap:8px; } .xp-ev p { margin:0; }
.xnote { font-size:13.5px; line-height:1.45; color:var(--fg); } .xcls { font-size:12.5px; color:var(--fg2); } .xcls b { color:var(--fg); }
.xcmp { display:grid; gap:5px; } .xc { display:grid; grid-template-columns:minmax(0,1.3fr) minmax(50px,1fr) 38px; gap:8px; align-items:center; font-size:13px; }
.xc-m small { display:block; font-size:11.5px; color:var(--muted); } .xc-v { text-align:right; font-variant-numeric:tabular-nums; } .xc.played .xc-m b { text-decoration:underline; text-underline-offset:3px; }
.xc.strong .cbar i { background:var(--c-good); } .xq.none { border-left-color:var(--line); color:var(--fg2); font-size:12.5px; }
.xacts { display:flex; flex-wrap:wrap; gap:8px; } .xacts .go { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:center; min-height:36px; padding:5px 13px; border-radius:7px; background:#e27930; color:#1a1108; font-size:12.5px; font-weight:800; }
dialog#method { max-width:min(860px, 92vw); max-height:86vh; padding:20px 22px; border-radius:14px; border:1px solid var(--line); background:var(--sec); color:var(--fg); }
dialog#method::backdrop { background:rgba(0,0,0,.6); } dialog#method h3 { margin:0 0 12px; font-size:17px; }
.mclose { all:unset; cursor:pointer; float:right; width:34px; height:34px; text-align:center; font-size:22px; border-radius:7px; } .mclose:hover { background:var(--card); }

/* ---- Review polish: engine lines as compact rows; when each recorded step fell within the think */
.eline { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:10px; align-items:baseline; margin:0; padding:8px 4px; border:0; border-bottom:1px solid var(--line); border-radius:0; background:none; min-height:38px; }
.eline:hover { background:var(--s1-soft); } .eline b { font-weight:600; } .eline small { white-space:nowrap; }
.tstrip { display:grid; grid-template-columns:auto minmax(0,1fr) auto; gap:8px; align-items:center; margin:0 0 9px; }
.tsl { font-size:11px; color:var(--muted); font-variant-numeric:tabular-nums; } .tsbar { position:relative; height:14px; border-radius:7px; background:color-mix(in srgb, var(--fg) 8%, transparent); }
.tsbar i { position:absolute; top:2px; bottom:2px; width:4px; margin-left:-2px; border-radius:2px; background:#2f9e44; } .tsbar i.ts-idea { background:#9c36b5; } .tsbar i.ts-said { background:var(--fg2); } .tsbar i.ts-played { background:var(--fg); width:3px; top:0; bottom:0; }

@media (min-width:861px) {
  .v-deep .xlist { max-height:max(220px, calc(100svh - 372px)); overflow-y:auto; scrollbar-width:thin; }
  .subv[data-sub=styles] .xlist { max-height:max(150px, calc(100svh - 528px)); }
  .xp { max-height:calc(100svh - 124px); overflow-y:auto; scrollbar-width:thin; } .xp-board { max-width:max(240px, calc(100svh - 440px)); }
}
@media (max-width:1380px) { .gi-mods, .gi-mods.n3 { grid-template-columns:repeat(2, minmax(0,1fr)); } .tmgrid { grid-template-columns:minmax(0,1fr); } .hgrid { gap:16px; } }
@media (max-width:1180px) { .stgrid { grid-template-columns:minmax(0,1fr); } .xwrap.with-xp { grid-template-columns:minmax(0,1fr) 330px; } }
@media (max-width:860px) {
  .gi-mods, .gi-mods.n3, .gi-mods.n2, .gi-foot, .hgrid, .stgrid { grid-template-columns:minmax(0,1fr); }
  .xhome { grid-template-columns:repeat(2, minmax(0,1fr)); gap:8px; } .xcard { min-height:0; padding:11px 12px; } .xc-w { display:none; } .xc-t { font-size:14px; }
  .xwrap.with-xp { grid-template-columns:minmax(0,1fr); }
  .xp { position:fixed; inset:0; z-index:70; border:0; border-radius:0; overflow-y:auto; align-content:start; padding:10px 12px 24px; background:var(--bg, #121212); }
  body.xp-open { overflow:hidden; } .xp-back { display:inline-block; line-height:34px; padding:0 12px; font-weight:700; } .xp-nav button { min-width:44px; height:44px; } .xp-back { height:44px; line-height:44px; }
  .xp-board { max-width:min(100%, 56svh); margin:0 auto; width:100%; }
  .qgrid, .qgrid.picked { grid-template-columns:repeat(2, minmax(0,1fr)); gap:8px; } .qcard2 { min-height:0; padding:11px 12px; } .qv b { font-size:24px; } .qq { font-size:13.5px; }
  .xrow.cut { display:none; } .xmore:not([hidden]) { all:unset; box-sizing:border-box; cursor:pointer; display:block; width:100%; text-align:center; min-height:44px; line-height:44px; font-size:13px; font-weight:700; border-bottom:1px solid var(--line); }
  .xrow { min-height:46px; } .fchip { min-height:38px; } .xh { font-size:17px; }
  .flow { gap:6px; } .fstep { padding:9px 10px; } .fstep b { font-size:20px; } .farrow { display:none; }
  .thead { display:none; } .xrow.trow { grid-template-columns:minmax(0,1fr) auto 40px 44px; grid-template-areas:"m r l t" "k k k k"; gap:2px 8px; padding:8px 10px; }
  .tc-m { grid-area:m; } .tc-r { grid-area:r; font-size:12.5px; } .tc-l { grid-area:l; } .tc-t { grid-area:t; font-size:12.5px; color:var(--fg2); } .tc-k { grid-area:k; font-size:12px; } .tc-p { display:none; }
  .qmap { grid-template-columns:64px minmax(0,1fr) minmax(0,1fr); } .quad { min-height:92px; padding:8px 9px; } .stc { width:30px; height:38px; }
  .recur summary { grid-template-columns:minmax(0,1fr) auto; } .recur summary .rt { display:none; } .recur summary .rc-t { grid-column:1 / -1; }
  .discs { grid-template-columns:minmax(0,1fr); } .subtabs button.methgo { margin-left:0; }
  dialog#method { padding:16px; }
}
"""

JS = """
(() => {
  const D = JSON.parse(document.getElementById('rvdata').textContent);
  const $ = (s, r) => (r || document).querySelector(s), $$ = (s, r) => [...(r || document).querySelectorAll(s)];
  const root = $('.review'), svg = $('svg.board'), BOARD = svg, NS = 'http://www.w3.org/2000/svg';
  const st = { pos: 0, flip: !D.white, v: null, sel: null, rp: null, all: false, cats: Object.fromEntries(D.cats.map(c => [c.key, c.on])),
    view: 'review', sub: 'home', dtab: 'coach', layer: 'wp', filter: 'all', focus: null, showAll: false, evAll: false, line: false, q: null };
  const PIECE = { p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king' };
  const sq = (s) => { const f = s.charCodeAt(0) - 97, r = +s[1] - 1; return st.flip ? [7 - f, r] : [f, 7 - r]; };
  const el = (t, a) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const phone = () => matchMedia('(max-width:860px)').matches;
  const decs = Object.keys(D.dec).map(Number).sort((a, b) => a - b), NPOS = D.fens.length - 1;
  const pctx = (x) => Math.round(x * 100) + '%';
  const T = (s) => !D.third ? s : s.replace(/\\byou'd\\b/g, "he'd").replace(/\\bYour\\b/g, 'His').replace(/\\byour\\b/g, 'his')
    .replace(/\\bYou\\b/g, 'He').replace(/\\byou\\b/g, 'he');

  // ---- the board
  function draw(fen, arrows, last, circles, into, hl) {
    const svg = into || BOARD;
    svg.textContent = '';
    for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++)
      svg.append(el('rect', { x: x * 45, y: y * 45, width: 45, height: 45, fill: (x + y) % 2 ? '#b58863' : '#f0d9b5' }));
    if (last) for (const s of [last.slice(0, 2), last.slice(2, 4)]) { const [x, y] = sq(s);
      svg.append(el('rect', { x: x * 45, y: y * 45, width: 45, height: 45, fill: '#cdd26a', opacity: .55 })); }
    for (const s of hl || []) { const [x, y] = sq(s);
      svg.append(el('rect', { x: x * 45 + 1.5, y: y * 45 + 1.5, width: 42, height: 42, fill: '#e8590c', 'fill-opacity': .38, stroke: '#e8590c', 'stroke-width': 3 })); }
    const rows = fen.split(' ')[0].split('/');
    rows.forEach((row, ri) => { let fi = 0; for (const ch of row) { if (/\\d/.test(ch)) { fi += +ch; continue; }
      const name = (ch === ch.toUpperCase() ? 'white-' : 'black-') + PIECE[ch.toLowerCase()];
      const s = String.fromCharCode(97 + fi) + (8 - ri), [x, y] = sq(s);
      svg.append(el('use', { href: '#p-' + name, transform: `translate(${x * 45} ${y * 45})` })); fi++; } });
    for (const s of circles || []) { const [x, y] = sq(s);
      svg.append(el('circle', { cx: x * 45 + 22.5, cy: y * 45 + 22.5, r: 19, fill: 'none', stroke: '#e8590c', 'stroke-width': 3, 'stroke-dasharray': '7 5', opacity: .85 })); }
    for (const a of arrows) { const [x1, y1] = sq(a.f), [x2, y2] = sq(a.t);
      const cx1 = x1 * 45 + 22.5, cy1 = y1 * 45 + 22.5, cx2 = x2 * 45 + 22.5, cy2 = y2 * 45 + 22.5, len = Math.hypot(cx2 - cx1, cy2 - cy1) || 1;
      const ex = cx2 - (cx2 - cx1) / len * 10, ey = cy2 - (cy2 - cy1) / len * 10;
      svg.append(el('line', { x1: cx1, y1: cy1, x2: ex, y2: ey, stroke: a.c, 'stroke-width': 7, 'stroke-dasharray': a.d || '', 'stroke-linecap': a.d ? 'butt' : 'round',
        opacity: .82, 'marker-end': `url(#ah-${a.k})` })); }
  }
  const cat = (k) => D.cats.find(c => c.key === k);
  const VAR = (u) => ({ f: u.slice(0, 2), t: u.slice(2, 4), c: '#9c36b5', d: '', k: 'var' });
  function arrowsFor(pos, only) {
    const out = [], add = (k, u) => { if (!(only ? only.includes(k) : st.cats[k]) || !u) return; const c = cat(k); out.push({ f: u.slice(0, 2), t: u.slice(2, 4), c: c.color, d: c.dash, k }); };
    const d = D.dec[pos];
    if (d) { (st.all ? d.cands : d.cands.slice(0, 5)).forEach(c => add('cand', c[0] + c[1])); (st.all ? d.ideas : d.ideas.slice(0, 4)).forEach(c => add('idea', c[0] + c[1])); add('best', d.best); add('threat', d.threat); }
    const prev = D.dec[pos - 1];  // after your move: their best reply to it
    if (prev && prev.reply && prev.reply.uci) add('reply', prev.reply.uci);
    return out;
  }

  // ---- Replay: the recorded events of one decision, one at a time, in the order they were recorded. Only what is in
  // the recording is drawn, at an even pace (not the real timing), and nothing is filled in between.
  function rpStop() { if (st.rp && st.rp.timer) clearTimeout(st.rp.timer); st.rp = null; }
  function rpShow(i) { if (!st.rp) return; const O = D.dec[st.rp.pos].rec.order; st.rp.i = Math.max(0, Math.min(O.length - 1, i));
    if (st.rp.timer) clearTimeout(st.rp.timer); st.rp.timer = null;
    if (st.rp.auto && st.rp.i < O.length - 1) st.rp.timer = setTimeout(() => rpShow(st.rp.i + 1), 1300); else st.rp.auto = false;
    render(); }
  function rpStart() { st.v = null; st.sel = null; st.rp = { pos: st.pos, i: 0, auto: !matchMedia('(prefers-reduced-motion: reduce)').matches, timer: null }; rpShow(0);
    if (phone()) $('.boardcol').scrollIntoView({ block: 'start', behavior: 'smooth' }); }
  const rpWhat = (o) => o.k === 'said' ? T('you said') + ' \\u201c' + o.text + '\\u201d' : o.k === 'played' ? T('you played ') + o.san
    : (o.k === 'idea' ? 'their ' : '') + o.san + (o.how === 'hover' ? ' (piece held over it)' : o.how === 'said' ? ' (said)' : ' (arrow)');

  // ---- which decisions the stepper walks: a set opened from Game Insights, else the move filter, else the key moments
  const FILTERS = [['all', 'All moves', () => true], ['strong', 'Strong decisions', d => d.badge === 'found'], ['costly', 'Costly moves', d => d.costly],
    ['rejected', 'Rejected candidates', d => d.cls.key === 'rejected'], ['opp', 'Opponent resources', d => d.badge === 'threat' || !!d.tl.q3],
    ['thin', 'Insufficient evidence', d => d.badge === 'unknown' || d.cls.key === 'limited']];
  const fset = (k) => { const f = FILTERS.find(x => x[0] === k); return decs.filter(p => f[2](D.dec[p])); };
  const keyset = () => st.focus ? st.focus.list : st.filter !== 'all' ? fset(st.filter) : D.moments.map(m => m.pos).sort((a, b) => a - b);
  const keyname = () => st.focus ? st.focus.label : st.filter !== 'all' ? FILTERS.find(x => x[0] === st.filter)[1] : 'Key moments';
  function keystep(k) { const L = keyset(); if (!L.length) return;
    const nxt = k > 0 ? (L.find(p => p > st.pos) ?? L[0]) : ([...L].reverse().find(p => p < st.pos) ?? L[L.length - 1]); go(nxt); }

  function render() {
    let fen, last, arrows, circles = [];
    if (st.rp && (st.rp.pos !== st.pos || st.v || st.sel || !D.dec[st.pos])) rpStop();
    const vbar = $('.varbar'), ak = document.getElementById('arrowkey');
    $('.vback', vbar).textContent = st.rp ? 'End replay' : '\\u21a9 Back to the game';
    if (st.rp) {
      const d = D.dec[st.pos], O = d.rec.order, cc = cat('cand'), ci = cat('idea'); fen = D.fens[st.pos]; last = st.pos ? D.ucis[st.pos - 1] : null; arrows = [];
      O.slice(0, st.rp.i + 1).forEach(o => { const u = o.k === 'played' ? d.played : o.uci; if (!u) return; const c = o.k === 'idea' ? ci : cc;
        arrows.push(o.k === 'played' ? VAR(u) : { f: u.slice(0, 2), t: u.slice(2, 4), c: c.color, d: c.dash, k: c.key }); });
      $('.vt', vbar).innerHTML = `<b>Replay</b> ${st.rp.i + 1} of ${O.length}: ${esc(rpWhat(O[st.rp.i]))}`;
    } else if (st.v) {
      const step = st.v.line[st.v.i]; fen = step ? step.fen : D.fens[st.v.pos]; last = step ? step.uci : null;
      arrows = []; const nxt = st.v.line[st.v.i + 1];
      if (nxt) arrows.push(VAR(nxt.uci));
      $('.vt', vbar).innerHTML = '<b>Variation, not played:</b> ' + st.v.line.slice(0, st.v.i + 1).map(s => esc(s.san)).join(' ');
    } else {
      fen = D.fens[st.pos]; last = st.pos ? D.ucis[st.pos - 1] : null; arrows = arrowsFor(st.pos);
      if (st.sel) arrows.push(VAR(st.sel));
      const d = D.dec[st.pos]; if (d && st.cats.idea) circles = d.circles;
    }
    vbar.hidden = !(st.rp || st.v);
    draw(fen, arrows, last, circles);
    // What each arrow on the board is, in words. The engine's best move and the opponent's threat are two answers to
    // different questions about the same position, not a move and its reply: said outright when both are drawn.
    const KEYS = { cand: T('your candidates'), idea: T('their ideas you noted'), best: "engine's best move", reply: 'their best reply to the move played',
      threat: 'their threat if nothing is done', 'var': st.v ? 'next move of the variation' : st.rp ? 'the move played' : 'the move selected' };
    const seen = [...new Set(arrows.map(a => a.k))];
    ak.hidden = !vbar.hidden;
    ak.innerHTML = seen.map(k => { const a = arrows.find(x => x.k === k);
      return `<span><svg viewBox="0 0 28 10" aria-hidden="true"><line x1="1" y1="5" x2="27" y2="5" stroke="${a.c}" stroke-width="3" stroke-dasharray="${a.d || ''}"/></svg>${esc(KEYS[k] || k)}</span>`; }).join('')
      + (seen.includes('best') && seen.includes('threat') ? '<span class="aknote">best move and threat are not a sequence</span>' : '');
    const w = D.wp[st.pos] ?? .5;
    $('.evalbar i').style.height = ((D.white ? w : 1 - w) * 100) + '%';
    $('.evalbar span').textContent = T('You ') + pctx(w);
    $('.ctl .mv').textContent = st.pos ? D.sans[st.pos - 1] : 'Start';
    context();
    $$('[data-pos]').forEach(b => b.classList.toggle('on', +b.dataset.pos === st.pos));
    $$('.movelist button:not(.mnote)').forEach(b => b.classList.toggle('cur', +b.dataset.pos === st.pos));
    $$('.movelist .mnote').forEach(b => b.classList.toggle('on', +b.dataset.pos === st.pos));
    // the line above the board: the game's one finding, or the set of decisions opened from Game Insights
    const obs = $('.obs'), F = st.focus; obs.classList.toggle('focus', !!F);
    if (F) { const i = F.list.indexOf(st.pos);
      obs.innerHTML = `<button type='button' class='backi' data-view-go='${F.from || 'insights'}'>\\u2190 ${F.from ? 'Explore' : 'Insights'}</button><span class='obs-t'><b>${esc(F.label)}</b> \\u00b7 ${i >= 0 ? (i + 1) + ' of ' + F.list.length : F.list.length + ' decisions'}</span>`
        + `<button type='button' class='clr' data-clear aria-label='Stop following these decisions'>\\u00d7</button>`; }
    else obs.innerHTML = `<span class='obs-t'>This game: <b>${esc(D.obs)}</b></span><button type='button' class='lnk' data-view-go='insights'>See why</button>`;
    const L = keyset(), ki = L.indexOf(st.pos);
    $$('.keylab').forEach(k => { k.textContent = keyname() + (L.length ? ' \\u00b7 ' + (ki >= 0 ? (ki + 1) + '/' : '') + L.length : ''); k.title = keyname(); });
    $$('[data-key]').forEach(b => b.disabled = !L.length);
    tlcursor();
    const cur = $('.movelist button.cur'), box = $('.c-moves');
    if (cur && box.scrollHeight > box.clientHeight) { const a = cur.getBoundingClientRect(), b = box.getBoundingClientRect();
      if (a.top < b.top || a.bottom > b.bottom) box.scrollTop += a.top - b.top - box.clientHeight / 2; }
  }

  // ---- the decision panel
  const HOW = { arrow: 'arrow', said: 'said', hover: 'piece held over it' };
  function pickRows(rows) {   // the played move, the best recorded one, the engine's first choice and one more; the rest on request
    const all = rows.map((r, i) => i);
    if (st.showAll || rows.length <= 4) return all;
    const by = [...all].sort((a, b) => rows[b].wp - rows[a].wp), idx = new Set();
    const add = (f) => { const i = by.find(i => !idx.has(i) && f(rows[i])); if (i != null) idx.add(i); };
    add(r => r.played); add(r => !r.played && r.how.some(h => h !== 'hover')); add(r => r.first);
    while (idx.size < 4) add(() => true);
    const s = rows.findIndex(r => r.uci === st.sel); if (s >= 0) idx.add(s);
    return all.filter(i => idx.has(i));
  }
  function compare(d) {
    const rows = d.cmp || [];
    if (!rows.length) return "<p class='cl-line'>No engine comparison saved for this move.</p>";
    const top = Math.round(d.wp_before * 100), shown = pickRows(rows);
    let h = `<div class='cmp' role='group' aria-label='Candidate moves compared'>` + shown.map(i => { const r = rows[i], gap = Math.max(0, top - Math.round(r.wp * 100));
      const tags = (r.played ? `<span class='tg played'>played</span>` : '') + (r.first ? `<span class='tg'>engine's first choice</span>` : '')
        + (r.how.length ? `<span class='tg rec'>recorded: ${r.how.map(x => HOW[x] || x).join(' + ')}</span>` : `<span class='tg none'>not recorded</span>`);
      return `<button type='button' class='cmpr ${r.tier}${r.played ? ' played' : ''}${st.sel === r.uci ? ' on' : ''}' data-i='${i}' aria-pressed='${st.sel === r.uci}'>`
        + `<span class='cm'><b>${esc(r.san)}</b>${tags}</span>`
        + `<span class='cbar' aria-hidden='true'><i style='width:${Math.max(1, r.wp * 100)}%'></i><u style='left:${d.wp_before * 100}%'></u></span>`
        + `<span class='cv'>${pctx(r.wp)}</span><span class='cd'>${gap ? '\\u2212' + gap + (gap === 1 ? ' pt' : ' pts') : (r.first ? 'best' : 'equal')} \\u00b7 ${r.tier}</span></button>`; }).join('') + '</div>';
    if (rows.length > 4) h += `<p class='cmpmore'><button type='button' class='lnk' data-showall>${st.showAll ? 'Show fewer' : 'Show all ' + rows.length + ' candidates'}</button></p>`;
    const r = rows.find(x => x.uci === st.sel);
    if (r) { const gap = Math.max(0, top - Math.round(r.wp * 100)), pl = rows.find(x => x.played), actual = D.sans[st.pos + 1];
      const what = r.played ? 'The move played.' + (actual ? ' The game went on from here.' : '')
        : r.tier === 'strong' ? (pl && pl.tier === 'strong' ? 'An equally good alternative: choosing differently here was not a mistake.' : "A strong move: within 5 points of the engine's first choice.")
        : `About ${gap} point${gap === 1 ? '' : 's'} below the engine's first choice.`;
      h += `<div class='cmpd'><p><b>${esc(r.san)}</b> ${what}</p>` + (r.line.length ? `<button type='button' class='playline'>&#9654; Explore the line</button>`
        + `<button type='button' class='lnk' data-line aria-expanded='${st.line}'>${st.line ? 'Hide the moves' : 'Show the moves'}</button>`
        + `<p class='linetxt'${st.line ? '' : ' hidden'}>${esc(r.line.slice(0, 7).map(x => x.san).join(' '))}</p>` : '') + '</div>'; }
    return h;
  }
  function setTab(t) { st.dtab = t;
    $$('.dtabs button').forEach(b => b.setAttribute('aria-selected', b.dataset.dtab === t));
    $$('.dpanel').forEach(p => p.hidden = p.dataset.panel !== t); }
  function context() {
    const d = D.dec[st.pos], h = $('.ctxhead'), coach = $('.c-coach'), think = $('.c-think'), eng = $('.c-engine');
    if (!d) {
      const prev = D.dec[st.pos - 1];
      $('.cl', h).textContent = st.pos ? 'After ' + D.sans[st.pos - 1] : 'The starting position';
      $('.cb', h).innerHTML = ''; $('.chl', h).textContent = '';
      $('.cw', h).textContent = T('Your win chance: about ') + pctx(D.wp[st.pos] ?? .5) + ' (engine estimate)';
      coach.innerHTML = (prev ? (prev.reply && prev.reply.san ? `<p class='cl-line'>Their best reply to ${esc(prev.label)} was <b>${esc(prev.reply.san)}</b>`
        + T(prev.reply.recorded ? ', and it is in your recorded thinking.' : ', not in your recorded thinking.') + '</p>' : '')
        + (D.sans[st.pos] ? `<p class='cl-line'><b>${esc(D.sans[st.pos])}</b> was their move.</p>` : '')
        : "<p class='cl-line'>" + T('Not one of your reviewed moves.') + '</p>')
        + `<p class='acts'><button type='button' class='nx' data-key='prev'>&#9664; Previous key moment</button><button type='button' class='nx' data-key='next'>Next key moment &#9654;</button></p>`;
      think.innerHTML = "<p class='cl-line'>" + T('Recorded thinking is shown on the position before each of your moves.') + '</p>';
      eng.innerHTML = "<p class='cl-line'>Engine lines are shown on the position before each reviewed move.</p>";
      return;
    }
    const c = d.cls, TONE = { good: ['\\u2713', 'found'], select: ['!', 'rejected'], bad: ['\\u2715', 'notrec'], opp: ['\\u2691', 'threat'], none: ['?', 'unknown'] };
    const tn = c.key === 'routine' ? ['\\u00b7', 'routine'] : TONE[c.tone];
    const drop = Math.round(d.wp_before * 100) - Math.round(d.wp_after * 100);
    $('.cl', h).textContent = T('Your move: ') + d.label;
    $('.cb', h).innerHTML = `<span class='tbadge sm ${tn[1]}' aria-hidden='true'>${tn[0]}</span><b>${esc(c.label)}</b>` + (c.also.length ? `<span class='alsoc'>also: ${c.also.map(esc).join(' \\u00b7 ')}</span>` : '');
    $('.cw', h).textContent = `Win chance ${pctx(d.wp_before)} \\u2192 ${pctx(d.wp_after)}` + (drop >= 1 ? ` (\\u2212${drop})` : '') + ' \\u00b7 engine estimate' + (d.time != null ? ` \\u00b7 ${Math.round(d.time)} s` : '');
    $('.chl', h).textContent = c.head;

    // Coaching: the comparison first, then one recorded line and one thing to try; the rest waits behind a label
    const R = d.rec || { cands: [], ideas: [], quotes: [], order: [] };
    const quotes = R.quotes.length ? R.quotes.map(q => q.text) : d.said, trim = (q) => q.replace(/[,.\\s]+$/, '');
    const nrec = R.cands.length + R.ideas.length || d.drawn.length + d.noted.length;
    const q0 = quotes[0] ? (trim(quotes[0]).length > 110 ? trim(quotes[0]).slice(0, 104).replace(/\\s+\\S*$/, '') + '\\u2026' : trim(quotes[0])) : '';
    const voice = q0 ? `<p class='voice'><q class='prose'>${esc(q0)}</q><small>recorded voice</small>` + (quotes.length > 1 || nrec ? `<button type='button' class='lnk' data-dtab-go='think'>all recorded thinking</button>` : '') + '</p>'
      : `<p class='voice none'>` + (nrec ? `No words at this move; ${nrec} arrow${nrec === 1 ? '' : 's'} recorded. <button type='button' class='lnk' data-dtab-go='think'>See them</button>` : 'Nothing was recorded at this move.') + '</p>';
    const keep = ['found', 'found_only', 'threat_met'].includes(c.key);
    let acts = '';
    if (d.costly && D.gid && (!D.tries || D.tries.includes(d.ply))) {
      const back = encodeURIComponent(D.back + '#pos-' + st.pos);
      acts += `<a class='go' href="/puzzles/#${D.src}/${esc(D.gid)}-${d.ply}?back=${back}">Practice this position</a>` + (D.src === 'game' ? `<button type='button' class='savepos'>Save to training</button>` : '');
    }
    const md = c.key !== 'routine' && D.modes[c.key], H = D.hist && D.hist.cls[c.key], sp = D.hist && D.hist.speed ? D.hist.speed + ' ' : '';
    if (md) acts += `<a class='nx' href="/puzzles/#${md[0]}/1">Compare with masters: ${esc(md[1])}</a>`;
    let more = '';
    const q = (k, t) => t ? `<div class='cq'><p class='ck'>${k}</p><p class='ct'>${esc(t)}</p></div>` : '';
    more += q('What happened', c.what) + q(T('What your recording shows'), c.evidence) + q(keep ? 'More on keeping it' : 'More on what to try', c.rest);
    if (H) more += `<p class='simk'>${D.hist.enough && H.games >= 3 ? 'A recurring kind of decision' : D.hist.enough ? 'Seen before, not yet a pattern' : 'The same kind of decision before (too few games yet to call it a pattern)'}`
      + `: ${H.count} in ${H.games} of your ${D.hist.n} earlier ${sp}game${D.hist.n === 1 ? '' : 's'}</p><div class='sims'>`
      + H.ex.map(x => `<a href="${esc(x.href)}"><b>${esc(x.label)}</b><small>vs ${esc(x.opp)}</small></a>`).join('') + '</div>';
    else if (D.hist && ['rejected', 'not_recorded', 'resource', 'threat_seen'].includes(c.key))
      more += `<p class='simk'>${D.hist.n ? `Specific to this game so far: none of your ${D.hist.n} earlier ${sp}game${D.hist.n === 1 ? ' has' : 's have'} a decision of this kind.` : 'Specific to this game: no earlier ' + sp + 'game of yours has been reviewed.'}</p>`;
    more += (d.held ? `<p class='cmpnote'>${d.held} more move${d.held === 1 ? '' : 's'} where a piece was only held over a square (each losing 15 points or more) ${d.held === 1 ? 'is' : 'are'} left out of the comparison.</p>` : '')
      + `<p class='cmpnote'>Strong means within 5 points of the engine's first choice: the engine can't reliably tell such moves apart.</p>`;
    // on a costly move: why the engine's choice was better, from its two saved lines (why.py)
    const why = d.why ? `<p class='cl-line why'><b>Why ${esc(d.why.best)} was better</b>${esc(d.why.text)}<small>From the engine's own lines (on the Engine tab, to step through): a forecast, not the game.</small></p>` : '';
    coach.innerHTML = compare(d) + why + voice
      + (c.lead ? `<p class='reco${keep ? ' keep' : ''}'><b>${keep ? 'Keep' : 'Training focus'}</b><span class='prose'>${esc(c.lead)}</span></p>` : '')
      + (acts ? `<p class='acts'>${acts}</p>` : '')
      + `<details class='u-more full'${st.full ? ' open' : ''}><summary>Full explanation</summary><div>${more}</div></details>`;
    const rows = d.cmp || [];
    $$('.cmpr', coach).forEach(b => b.onclick = () => { const r = rows[+b.dataset.i]; st.sel = st.sel === r.uci ? null : r.uci; st.v = null; st.line = false; render(); });
    const pl = $('.playline', coach); if (pl) pl.onclick = () => { const r = rows.find(x => x.uci === st.sel); st.v = { pos: st.pos, line: r.line, i: 0 }; render(); };
    const ln = $('[data-line]', coach); if (ln) ln.onclick = () => { st.line = !st.line; render(); };
    const sa = $('[data-showall]', coach); if (sa) sa.onclick = () => { st.showAll = !st.showAll; render(); };
    $('.full', coach).ontoggle = (e) => { st.full = e.target.open; };
    const sv = $('.savepos', coach);
    if (sv) sv.onclick = () => { sv.disabled = true; fetch('/api/training/save', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ref: 'mine:' + D.gid + '-' + d.ply, on: true, from: location.pathname + '#pos-' + st.pos }) })
      .then(r => { sv.textContent = r.ok ? 'Saved to your training' : r.status === 401 ? 'Sign in to save' : 'Not in your training set'; }).catch(() => { sv.textContent = 'Could not save'; }); };

    // Recorded Thinking: what was recorded, in the order it was recorded
    const when = (t) => t == null ? '' : t < 0 ? 'before their move' : Math.round(t) + ' s';
    const rp = st.rp, O = R.order, can = O.length >= 2, cap = st.evAll ? O.length : 12;
    const IC = { cand: '\\u2197', idea: '\\u2691', said: '\\u201c', played: '\\u25b6' };
    const evs = O.slice(0, cap).map((o, i) => { const on = o.k === 'said' ? st.q === o.text : o.k === 'played' ? st.sel === d.played : st.sel === o.uci;
      return `<li><button type='button' class='ev ev-${o.k}${o.how === 'hover' ? ' how-hover' : ''}${rp ? (i === rp.i ? ' now' : i > rp.i ? ' later' : '') : ''}${on && !rp ? ' on' : ''}' data-ev='${i}' `
        + `title='${esc(o.k === 'said' ? 'Said' : o.k === 'played' ? 'The move played' : (o.k === 'idea' ? 'An idea noted for the opponent' : 'A candidate') + ' (' + (HOW[o.how] || o.how) + ')')}${when(o.t) ? ', ' + when(o.t) : ''}'>`
        + `<span class='ic' aria-hidden='true'>${o.how === 'hover' ? '\\u25cc' : IC[o.k]}</span>`
        + (o.k === 'said' ? `<b>${esc(trim(o.text))}</b>` : o.k === 'played' ? `<b>played ${esc(o.san)}</b>` : `<b>${o.k === 'idea' ? 'their ' : ''}${esc(o.san)}</b>${o.how === 'said' ? '<em>said</em>' : o.how === 'hover' ? '<em>held</em>' : ''}`)
        + '</button></li>'; }).join('');
    const tags = (xs) => xs.map(x => `<span class='tag'>${esc(x)}</span>`).join('');
    const TT = O.filter(o => typeof o.t === 'number' && o.t >= 0), tmx = Math.max(d.time || 0, ...TT.map(o => o.t));
    const tstrip = TT.length >= 2 && tmx > 2 ? `<div class='tstrip' role='img' aria-label='When each step was recorded, over ${Math.round(tmx)} seconds'><span class='tsl'>0 s</span><span class='tsbar'>`
      + TT.map(o => `<i class='ts-${o.k}' style='left:${(o.t / tmx * 100).toFixed(1)}%'></i>`).join('') + `</span><span class='tsl'>${Math.round(tmx)} s</span></div>` : '';
    if (!O.length && !quotes.length && !d.drawn.length && !d.noted.length)
      think.innerHTML = `<p class='quiet'>Nothing was recorded at this move. That is not the same as no thinking: the review only has what was drawn or said.</p>`;
    else think.innerHTML = (can ? `<div class='rphead'>` + (rp
          ? `<span class='rpctl'><button type='button' data-rp='back' aria-label='Previous recorded step'${rp.i ? '' : ' disabled'}>&#9664;</button><button type='button' data-rp='fwd' aria-label='Next recorded step'${rp.i < O.length - 1 ? '' : ' disabled'}>&#9654;</button><button type='button' data-rp='end'>End replay</button></span>`
          : `<button type='button' class='rpbig' data-rp='start'>&#9654; ${T('Replay my thinking')}</button>`) + `<small>${O.length} recorded steps, in order</small></div>` : '')
      + tstrip + (evs ? `<ol class='rstrip'>${evs}</ol>` + (O.length > 12 ? `<p class='cmpmore'><button type='button' class='lnk' data-evall>${st.evAll ? 'Show fewer' : 'Show all ' + O.length}</button></p>` : '')
        : (d.drawn.length ? `<p class='rlab'>${T('Candidates you recorded')}</p>${tags(d.drawn)}` : '') + (d.noted.length ? `<p class='rlab'>${T('Ideas you noted for your opponent')}</p>${tags(d.noted)}` : ''))
      + (quotes.length ? `<p class='rlab'>Said <i>transcript, as heard</i></p><div class='qcards'>` + quotes.slice(0, 3).map(x => `<blockquote class='qcard${st.q === x ? ' on' : ''}'>\\u201c${esc(trim(x))}\\u201d</blockquote>`).join('') + '</div>'
          + (quotes.length > 3 ? `<details class='u-more'><summary>${quotes.length - 3} more</summary><div class='qcards'>` + quotes.slice(3).map(x => `<blockquote class='qcard${st.q === x ? ' on' : ''}'>\\u201c${esc(trim(x))}\\u201d</blockquote>`).join('') + '</div></details>' : '') : '')
      + (d.depth ? `<p class='dline'><b>Longest line recorded:</b> ${esc(d.depth)}</p>` : '')
      + `<p class='rfoot'>Only what was recorded. What isn't here may still have been in ${T('your')} head.</p>`;
    $$('[data-rp]', think).forEach(b => b.onclick = () => { const a = b.dataset.rp;
      if (a === 'start') rpStart(); else if (a === 'end') { rpStop(); render(); } else { st.rp.auto = false; rpShow(st.rp.i + (a === 'fwd' ? 1 : -1)); } });
    $$('.ev', think).forEach(b => b.onclick = () => { const i = +b.dataset.ev, o = O[i];
      if (st.rp) { st.rp.auto = false; rpShow(i); return; }
      st.v = null; if (o.k === 'said') { st.q = st.q === o.text ? null : o.text; st.sel = null; } else { const u = o.k === 'played' ? d.played : o.uci; st.sel = st.sel === u ? null : u; st.q = null; }
      render(); });
    const ea = $('[data-evall]', think); if (ea) ea.onclick = () => { st.evAll = !st.evAll; render(); };

    // Engine: its lines, each one playable on the board
    let e = '';
    const sameAsBest = d.engine[0] && d.engine[0].line[0] && d.played_line[0] && d.engine[0].line[0].uci === d.played_line[0].uci;
    const actual = D.sans[st.pos + 1], expect = d.played_line[1];
    d.engine.forEach((x, i) => { if (x.line.length) e += `<button type='button' class='eline' data-line='${i}'><b>${i ? '' : "Engine's first choice: "}${esc(x.line.map(s => s.san).slice(0, 5).join(' '))}</b><small>${x.wp != null ? pctx(x.wp) : ''} \\u00b7 step through it</small></button>`; });
    if (d.played_line.length && !sameAsBest) e += `<button type='button' class='eline' data-line='played'><b>${T('After your move, the engine expects:')} ${esc(d.played_line.map(s => s.san).slice(0, 5).join(' '))}</b><small>${pctx(d.wp_after)} \\u00b7 a variation, not the game \\u00b7 step through it</small></button>`;
    if (actual) e += `<p class='cl-line'>In the game: <b>${esc(actual)}</b>${expect && expect.san.replace(/\\s/g, '') !== actual.replace(/\\s/g, '') ? ` (the engine expected ${esc(expect.san)})` : expect ? ', the reply the engine expected' : ''}.</p>`;
    if (d.threat_san) e += `<p class='cl-line'>${T('Their threat before your move:')} <b>${esc(d.threat_san)}</b></p>`;
    if (d.reply && d.reply.san) e += `<p class='cl-line'>${T('Their strongest reply to your move (engine):')} <b>${esc(d.reply.san)}</b>${d.reply.recorded ? T(' (in your recorded thinking)') : ''}</p>`;
    eng.innerHTML = e || "<p class='cl-line'>No engine lines saved for this move.</p>";
    $$('.eline', eng).forEach(b => b.onclick = () => { st.v = { pos: st.pos, line: b.dataset.line === 'played' ? d.played_line : d.engine[+b.dataset.line].line, i: 0 }; render(); });
  }

  // ---- the Thinking Timeline: the whole game on one line, one layer at a time, with a marker where something happened
  const TLS = document.getElementById('tl');
  const TONE_C = { good: '#2f9e44', select: '#e8a400', bad: '#e03131', opp: '#9c36b5', none: '#868e96' };
  const EVENT = ['rejected', 'found_only', 'threat_seen', 'resource', 'not_recorded', 'unknown', 'threat_met', 'time', 'costly'];
  const KEYPOS = new Set(D.moments.map(m => m.pos));
  const TLKEY = { wp: T('Your win chance (engine estimate), move by move. The dashed line is 50%.'), time: T('Seconds you spent on each reviewed move. Red: a costly move.'),
    cands: T('How many candidates you recorded at each move. Green: one of them was strong. A ring on the line: none recorded.'),
    threats: 'Their real threats. Filled: recorded and dealt with. Ring: dealt with by the move, not recorded. Diamond: not dealt with.',
    crit: 'Positions where only one move held. Green: the move played held. Red: it was costly.',
    styles: T('How each placed decision was made, in order: one lane per approach, joined to show where it changed. A square with a red edge was a costly move. A description, not a ranking: no approach is better. Moves with too little recorded are left out.'),
    cover: T('Where your thinking was recorded. Filled: a candidate or an idea of theirs. Outline: nothing recorded (not the same as no thinking).') };
  const mark = (tone, x, y, r) => tone === 'select' ? `<path d="M${x} ${y - r}L${x + r} ${y + r * .8}L${x - r} ${y + r * .8}Z" fill="${TONE_C.select}"/>`
    : tone === 'opp' ? `<path d="M${x} ${y - r}L${x + r} ${y}L${x} ${y + r}L${x - r} ${y}Z" fill="${TONE_C.opp}"/>`
    : tone === 'bad' ? `<rect x="${x - r * .8}" y="${y - r * .8}" width="${r * 1.6}" height="${r * 1.6}" rx="1.5" fill="${TONE_C.bad}"/>`
    : tone === 'none' ? `<circle cx="${x}" cy="${y}" r="${r * .8}" fill="none" stroke="${TONE_C.none}" stroke-width="2"/>`
    : `<circle cx="${x}" cy="${y}" r="${r * .85}" fill="${TONE_C.good}"/>`;
  function timeline() {
    const W = Math.round(TLS.parentElement.clientWidth); if (W < 60) return;
    const H = 86, L = 10, Rr = 10, top = 24, bot = 80;
    TLS.setAttribute('viewBox', `0 0 ${W} ${H}`); TLS.style.height = H + 'px';
    const X = (p) => L + (W - L - Rr) * (NPOS ? p / NPOS : 0), bw = Math.max(2, Math.min(9, (W - L - Rr) / Math.max(1, NPOS) * 1.5));
    let g = `<line x1="${L}" y1="${bot}" x2="${W - Rr}" y2="${bot}" stroke="currentColor" opacity=".25"/>`;
    const tip = (d, extra) => `<title>${esc(d.label)}: ${esc(d.cls.label)}${extra ? ' \\u00b7 ' + esc(extra) : ''}</title>`;
    if (st.layer === 'wp') {
      const Y = (w) => bot - (bot - top) * w;
      g += `<line x1="${L}" y1="${Y(.5)}" x2="${W - Rr}" y2="${Y(.5)}" stroke="currentColor" opacity=".3" stroke-dasharray="3 4"/>`
        + `<polyline fill="none" stroke="#3987e5" stroke-width="2" stroke-linejoin="round" points="${D.wp.map((w, i) => X(i).toFixed(1) + ',' + Y(w).toFixed(1)).join(' ')}"/>`;
    } else if (st.layer === 'time') {
      const ts = decs.map(p => D.dec[p].time || 0).sort((a, b) => a - b), cap = Math.max(10, ts[Math.floor(ts.length * .95)] || 10);
      for (const p of decs) { const d = D.dec[p]; if (d.time == null) continue; const h = Math.max(1.5, (bot - top) * Math.min(1, d.time / cap));
        g += `<rect x="${X(p) - bw / 2}" y="${bot - h}" width="${bw}" height="${h}" rx="1.5" fill="${d.costly ? TONE_C.bad : '#3987e5'}">${tip(d, Math.round(d.time) + ' s')}</rect>`; }
    } else if (st.layer === 'cands') {
      const mx = Math.max(3, ...decs.map(p => D.dec[p].tl.n));
      for (const p of decs) { const d = D.dec[p], n = d.tl.n;
        g += n ? `<rect x="${X(p) - bw / 2}" y="${bot - (bot - top) * n / mx}" width="${bw}" height="${(bot - top) * n / mx}" rx="1.5" fill="${d.tl.strong ? TONE_C.good : TONE_C.none}">${tip(d, n + ' recorded' + (d.tl.strong ? ', one strong' : ', none strong'))}</rect>`
          : `<circle cx="${X(p)}" cy="${bot}" r="2.6" fill="var(--sec, #1c1c1c)" stroke="${TONE_C.none}" stroke-width="1.4">${tip(d, 'no candidate recorded')}</circle>`; }
    } else if (st.layer === 'threats') {
      const lane = { met: top + 8, quiet: (top + bot) / 2, open: bot - 8 };
      for (const k in lane) g += `<line x1="${L}" y1="${lane[k]}" x2="${W - Rr}" y2="${lane[k]}" stroke="currentColor" opacity=".1"/>`;
      for (const p of decs) { const d = D.dec[p], q = d.tl.q3; if (!q) continue; const x = X(p), y = lane[q];
        g += `<g>${tip(d, q === 'met' ? 'threat recorded and dealt with' : q === 'quiet' ? 'threat dealt with, not recorded' : 'threat not dealt with')}`
          + (q === 'met' ? `<circle cx="${x}" cy="${y}" r="4.5" fill="${TONE_C.good}"/>` : q === 'quiet' ? `<circle cx="${x}" cy="${y}" r="3.8" fill="none" stroke="${TONE_C.good}" stroke-width="2"/>` : mark('opp', x, y, 5.5)) + '</g>'; }
    } else if (st.layer === 'crit') {
      for (const p of decs) { const d = D.dec[p]; if (!d.tl.crit) continue;
        g += `<g>${tip(d, d.costly ? 'only one move held; the move played was costly' : 'only one move held, and it was played')}<line x1="${X(p)}" y1="${top + 14}" x2="${X(p)}" y2="${bot}" stroke="${d.costly ? TONE_C.bad : TONE_C.good}" stroke-width="2"/>${mark(d.costly ? 'bad' : 'good', X(p), top + 10, 5.5)}</g>`; }
    } else if (st.layer === 'styles' && D.styles) {
      const ks = Object.keys(D.styles), Y = {}; ks.forEach((k, i) => { Y[k] = top + 9 + (bot - top - 14) * i / (ks.length - 1);
        g += `<line x1="${L}" y1="${Y[k]}" x2="${W - Rr}" y2="${Y[k]}" stroke="currentColor" opacity=".1"/><text x="${L}" y="${Y[k] - 3}" font-size="9.5" fill="currentColor" opacity=".65">${esc(D.styles[k][0])}</text>`; });
      const placed = decs.filter(p => D.dec[p].tl.st);
      g += `<polyline fill="none" stroke="currentColor" opacity=".3" stroke-width="1" points="${placed.map(p => X(p).toFixed(1) + ',' + Y[D.dec[p].tl.st].toFixed(1)).join(' ')}"/>`;
      for (const p of placed) { const d = D.dec[p], k = d.tl.st, x = X(p), y = Y[k], col = D.styles[k][1];
        g += `<g>${tip(d, D.styles[k][0] + (d.costly ? ', costly move' : ''))}` + (d.costly ? `<rect x="${x - 4.5}" y="${y - 4.5}" width="9" height="9" fill="${col}" stroke="#e03131" stroke-width="2"/>` : `<circle cx="${x}" cy="${y}" r="4.2" fill="${col}"/>`) + '</g>'; }
    } else {
      for (const p of decs) { const d = D.dec[p], y = (top + bot) / 2 - 9;
        g += `<rect x="${X(p) - bw / 2}" y="${y}" width="${bw}" height="18" rx="2" fill="${d.tl.ev ? '#e8590c' : 'none'}" stroke="${d.tl.ev ? 'none' : TONE_C.none}" stroke-width="1.2">${tip(d, d.tl.ev ? 'thinking recorded' : 'nothing recorded')}</rect>`; }
    }
    // what happened where: one marker per decision that is more than routine (shape and colour both say which kind);
    // the game's key moments carry a ring as well
    for (const p of decs) { const d = D.dec[p], ev = EVENT.includes(d.cls.key) && !(d.cls.key === 'time' && !d.costly), key = KEYPOS.has(p); if (!ev && !key) continue;
      g += `<g class="tlev">${tip(d, key ? 'key moment' : '')}` + (key ? `<circle cx="${X(p)}" cy="11" r="9" fill="none" stroke="#e8590c" stroke-width="1.5"/>` : '') + mark(ev ? d.cls.tone : 'good', X(p), 11, key ? 5 : 5.5) + '</g>'; }
    g += `<line id="tlcur" x1="0" y1="1" x2="0" y2="${bot}" stroke="#e8590c" stroke-width="2"/><circle id="tldot" cx="0" cy="${bot}" r="4" fill="#e8590c"/>`;
    TLS.innerHTML = g; TLS._X = X;
    $('.tlkey').textContent = TLKEY[st.layer] + ' Markers along the top: green circle, a strong decision; yellow triangle, a strong candidate passed over; red square, a strong move not recorded; purple diamond, an opponent resource; grey ring, too little recorded; an orange ring marks a key moment. Gaps are moves the review did not cover.';
    $('.tlend').textContent = 'move ' + Math.ceil(NPOS / 2);
    tlcursor();
  }
  function tlcursor() { if (!TLS._X) return; const x = TLS._X(st.v ? st.v.pos : st.pos);
    for (const id of ['tlcur', 'tldot']) { const e = document.getElementById(id); if (e) { e.setAttribute(id === 'tlcur' ? 'x1' : 'cx', x); if (id === 'tlcur') e.setAttribute('x2', x); } }
    $('.tlnow').textContent = st.pos ? D.sans[st.pos - 1] : ''; }
  TLS.addEventListener('click', (e) => { const r = TLS.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * TLS.viewBox.baseVal.width; if (!decs.length) return;
    let best = decs[0]; for (const p of decs) if (Math.abs(TLS._X(p) - x) < Math.abs(TLS._X(best) - x)) best = p; go(best); });
  $('#tllayer').onchange = (e) => { st.layer = e.target.value; timeline(); };
  $('.tlinfo').onclick = (e) => { const k = $('.tlkey'); k.hidden = !k.hidden; e.currentTarget.setAttribute('aria-expanded', !k.hidden); };
  let tlw = 0; new ResizeObserver(() => { const w = TLS.parentElement.clientWidth; if (w > 60 && Math.abs(w - tlw) > 4) { tlw = w; timeline(); } }).observe(TLS.parentElement);

  // ---- views, and the address that names them: #pos-N (Review), #insights:N, #deep-<part>:N
  const hash = () => st.view === 'review' ? '#pos-' + st.pos : st.view === 'insights' ? '#insights:' + st.pos : '#explore-' + st.sub + ':' + st.pos;
  function closeSheet() { document.body.classList.remove('sheet-open'); $('.sheetbg').hidden = true; }
  function setView(v, sub, push) {
    const changed = v !== st.view || (!!sub && sub !== st.sub); st.view = v; if (sub) st.sub = sub;
    root.dataset.view = v;
    $$('.view').forEach(s => s.hidden = s.dataset.v !== v);
    $$('.vtabs button').forEach(b => b.setAttribute('aria-selected', b.dataset.view === v));
    $$('.subtabs button').forEach(b => b.setAttribute('aria-selected', b.dataset.subGo === st.sub));
    $$('.subv').forEach(s => s.hidden = s.dataset.sub !== st.sub);
    closeSheet();
    if (push && changed) history.pushState(null, '', hash()); else history.replaceState(null, '', hash());
    if (v === 'review') { timeline(); render(); }
    if (v === 'deep') xsync();
    if (changed) window.scrollTo(0, 0);
  }
  function route() {
    const h = location.hash; let m;
    if ((m = /^#pos-(\\d+)$/.exec(h))) { st.pos = Math.min(NPOS, +m[1]); setView('review'); }
    else if ((m = /^#insights(?::(\\d+))?$/.exec(h))) { if (m[1]) st.pos = Math.min(NPOS, +m[1]); setView('insights'); }
    else if ((m = /^#(?:deep|explore)(?:-([a-z]+))?(?::(\\d+))?$/.exec(h))) { if (m[2]) st.pos = Math.min(NPOS, +m[2]); setView('deep', ({ eval: 'time', method: 'home' })[m[1]] || ($(`.subv[data-sub="${m[1]}"]`) ? m[1] : 'home')); }
    else if (/^#(practice|game-takeaway|thinking-report|g-)/.test(h)) setView('insights');
    else setView('review');
    render();
  }
  addEventListener('popstate', route);
  function go(p, cats) {
    rpStop(); st.v = null; st.sel = null; st.q = null; st.line = false;
    const np = Math.max(0, Math.min(NPOS, p)); if (np !== st.pos) { st.showAll = false; st.evAll = false; } st.pos = np;
    if (cats) { const on = cats.split(','); D.cats.forEach(c => st.cats[c.key] = on.includes(c.key));
      $$('[data-cat]').forEach(i => i.checked = st.cats[i.dataset.cat]); presets(); }
    history.replaceState(null, '', hash()); render();
  }
  function step(k) {
    // during a replay the board's own arrows (and the keyboard's) step through what was recorded; past either end leaves it
    if (st.rp) { const n = st.rp.i + k; if (n < 0 || n >= D.dec[st.rp.pos].rec.order.length) { rpStop(); render(); return; } st.rp.auto = false; rpShow(n); return; }
    if (st.v) { const n = st.v.i + k; if (n < 0) { st.v = null; render(); return; } st.v.i = Math.min(st.v.line.length - 1, n); render(); return; }
    go(st.pos + k);
  }
  $('.vback').onclick = () => { st.v = null; rpStop(); render(); };
  $$('[data-go]').forEach(b => b.onclick = () => { const g = b.dataset.go;
    if (g === 'flip') { st.flip = !st.flip; render(); } else if (g === 'prev') step(-1); else if (g === 'next') step(1); else if (g === 'first') go(0); else go(NPOS); });
  const PRE = { recorded: ['cand', 'idea'], compare: ['cand', 'idea', 'best', 'reply'], engine: ['best', 'reply', 'threat'] };
  function presets() { const on = D.cats.filter(c => st.cats[c.key]).map(c => c.key).sort().join();
    $$('[data-preset]').forEach(b => { const hit = PRE[b.dataset.preset].slice().sort().join() === on; b.classList.toggle('on', hit); b.setAttribute('aria-pressed', hit); }); }
  $$('[data-preset]').forEach(b => b.onclick = () => { D.cats.forEach(c => st.cats[c.key] = PRE[b.dataset.preset].includes(c.key));
    $$('[data-cat]').forEach(i => i.checked = st.cats[i.dataset.cat]); presets(); render(); });
  presets();
  $$('[data-cat]').forEach(i => i.onchange = () => { st.cats[i.dataset.cat] = i.checked; presets(); render(); });
  $('[data-all]').onchange = (e) => { st.all = e.target.checked; render(); };
  $$('.dtabs button').forEach(b => b.onclick = () => setTab(b.dataset.dtab));
  $$('.vtabs button').forEach(b => b.onclick = () => setView(b.dataset.view, null, true));

  // ---- a part of a chart (Game Insights) lists the decisions it counts; one of them opens the Review on that set
  const chipsFor = (ps) => ps.map(p => `<button type='button' class='mchip' data-pos='${p}' data-cats='cand,idea,best,reply'><b>${esc(D.dec[p].label)}</b><small>${esc(D.dec[p].cls.label)}</small></button>`).join('');
  function drill(b) {
    const card = b.closest('.gcard, .gi-lead, .mod'); if (!card) return;
    const was = b.getAttribute('aria-expanded') === 'true'; let box = $('.drill', card);
    $$('[data-seg]', card).forEach(x => x.setAttribute('aria-expanded', 'false'));
    if (was) { if (box) box.remove(); return; }
    if (!box) { box = document.createElement('div'); box.className = 'drill'; card.append(box); }
    b.setAttribute('aria-expanded', 'true');
    const ps = b.dataset.seg.split(',').filter(Boolean).map(Number).filter(p => D.dec[p]);
    box.dataset.label = b.dataset.label; box.dataset.list = ps.join(',');
    box.innerHTML = `<p><b>${esc(b.dataset.label)}</b>` + (b.dataset.explain ? ' ' + esc(b.dataset.explain) : '') + (ps.length ? ` ${ps.length} decision${ps.length === 1 ? '' : 's'}: select one to open it in Review.` : ' No single decision to open.') + '</p>'
      + (ps.length ? `<div class='dchips'>${chipsFor(ps)}</div>` : '');
    box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  document.addEventListener('click', (e) => {
    const t = e.target;
    const ov = $('.ovl'); if (ov.open && !t.closest('.ovl')) ov.open = false;
    let b;
    if ((b = t.closest('[data-clear]'))) { st.focus = null; render(); return; }
    if ((b = t.closest('[data-view-go]'))) { setView(b.dataset.viewGo, b.dataset.subGo, true); return; }
    if ((b = t.closest('[data-sub-go]'))) { setView('deep', b.dataset.subGo, true); return; }
    if ((b = t.closest('[data-dtab-go]'))) { setTab(b.dataset.dtabGo); return; }
    if ((b = t.closest('[data-key]'))) { keystep(b.dataset.key === 'next' ? 1 : -1); return; }
    if ((b = t.closest('[data-sheet]'))) { if (b.dataset.sheet === 'open') { document.body.classList.add('sheet-open'); $('.sheetbg').hidden = false; const c = $('.movelist button.cur'); if (c) c.scrollIntoView({ block: 'center' }); } else closeSheet(); return; }
    if ((b = t.closest('[data-seg]')) && b.tagName === 'BUTTON') { drill(b); return; }
    if ((b = t.closest('[data-pos]'))) {
      const box = b.closest('.drill');
      if (box) st.focus = { label: box.dataset.label, list: box.dataset.list.split(',').map(Number) };
      else if (st.view !== 'review') st.focus = null;
      const inList = !!b.closest('.moves');
      go(+b.dataset.pos, b.dataset.cats);
      if (st.view !== 'review') setView('review', null, true);
      if (inList) closeSheet(); else if (phone() && !b.closest('.ws')) window.scrollTo(0, 0);
    }
  });
  document.addEventListener('keydown', (e) => { if (/input|textarea|select/i.test(document.activeElement.tagName)) return;
    if (e.key === 'Escape') { if (document.body.classList.contains('xp-open')) { if (xs.pushed) { xs.pushed = false; history.back(); } else xclose(); } else if (document.body.classList.contains('sheet-open')) closeSheet(); else if (st.v || st.rp) { st.v = null; rpStop(); render(); } return; }
    if (st.view !== 'review') return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); } else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); } });
  let sx = null;  // a horizontal swipe on the board steps through the game (the buttons do the same)
  svg.addEventListener('touchstart', (e) => { sx = e.touches[0].clientX; }, { passive: true });
  svg.addEventListener('touchend', (e) => { if (sx == null) return; const dx = e.changedTouches[0].clientX - sx; sx = null;
    if (Math.abs(dx) > 40) step(dx < 0 ? 1 : -1); });

  // ---- the move list and its filter
  // A note under one of your moves: the words recorded before it, then the moves drawn or named (a piece only held over a
  // square is left out). Only what the recording holds: a move with nothing recorded gets no note.
  function noteOf(d) {
    if (!d) return '';
    const r = d.rec || {}, said = r.quotes && r.quotes.length ? r.quotes.map(x => x.text) : (d.said || []);
    const mv = (a) => (a || []).filter(x => x.how[0] !== 'hover').map(x => esc(x.san)).join(', ');
    const own = mv(r.cands), their = mv(r.ideas);
    return said.map(x => `<q>${esc(x.replace(/[,\\s]+$/, ''))}</q>`).join('')
      + (own ? `<span>Looked at <b>${own}</b></span>` : '') + (their ? `<span>Their ideas <b>${their}</b></span>` : '');
  }
  const list = document.createElement('div'); list.className = 'movelist';
  D.sans.forEach((s, i) => { if (i % 2 === 0) { const no = document.createElement('span'); no.className = 'no'; no.textContent = (i / 2 + 1) + '.'; list.append(no); }
    const b = document.createElement('button'); b.type = 'button'; b.dataset.pos = i + 1; b.textContent = s.replace(/^\\d+\\.+/, '');
    if (i % 2) b.classList.add('bl');
    const d = D.dec[i]; if (d && d.costly) b.classList.add('costly');
    if (d && d.badge && d.badge !== 'routine') { const k = D.kinds[d.badge], t = document.createElement('span');
      t.className = 'tbadge sm ' + k[3]; t.textContent = k[0]; t.setAttribute('role', 'img'); t.setAttribute('aria-label', k[1]); t.title = k[1]; b.append(t); }
    list.append(b);
    const nt = noteOf(d); if (nt) { const n = document.createElement('button'); n.type = 'button'; n.className = 'mnote'; n.dataset.pos = i; n.innerHTML = nt;
      n.setAttribute('aria-label', 'What was recorded before ' + s + '. Opens that decision.'); list.append(n); } });
  $('.c-moves').append(list);
  const nb = $('#mnotes');
  function setNotes(on, keep) { list.classList.toggle('notes', on); $('.ws').classList.toggle('wnotes', on); nb.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (keep) try { localStorage.setItem('tc-notes', on ? '1' : '0'); } catch (e) {}
    const c = $('.movelist button.cur') || $('.movelist .mnote.on'); if (c && keep) c.scrollIntoView({ block: 'center' }); }
  if ($('.mnote', list)) { nb.hidden = false; nb.onclick = () => setNotes(!list.classList.contains('notes'), true);
    let was = null; try { was = localStorage.getItem('tc-notes'); } catch (e) {}
    if (was === '1') setNotes(true, false); }
  // a move in the list shows the position after it; a decision is the position before, so the filter marks the move itself
  const mf = $('#mfilter');
  mf.innerHTML = FILTERS.map(f => `<option value='${f[0]}'>${f[1]}${f[0] === 'all' ? '' : ' (' + fset(f[0]).length + ')'}</option>`).join('');
  mf.onchange = () => { st.filter = mf.value; const hit = new Set(fset(st.filter).map(p => p + 1));
    list.classList.toggle('filtered', st.filter !== 'all'); $$('button:not(.mnote)', list).forEach(b => b.classList.toggle('hit', st.filter !== 'all' && hit.has(+b.dataset.pos))); render(); };
  // the full chart (Deep Analysis): a click opens the nearest move in Review
  const chart = $('.chartbox svg.timeline');
  if (chart) chart.addEventListener('click', (e) => {
    const pts = JSON.parse(chart.nextElementSibling.textContent);
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(chart.getScreenCTM().inverse());
    let best = pts[0]; for (const q of pts) if (Math.abs(q.x - p.x) < Math.abs(best.x - p.x)) best = q;
    const i = D.sans.findIndex(s => s.replace(/\\s/g, '') === best.label.replace(/\\s/g, '')); if (i >= 0) { st.focus = null; go(i); setView('review', null, true); } });

  // ---- Explore: every list of positions is read on one board. A row puts its position there with the evidence for it.
  const XP = document.getElementById('xp'), XB = $('svg.xb'), XW = $('.xwrap'), xs = { rows: [], i: -1, pushed: false };
  const NOX = ['home', 'history'];
  const curSub = () => $(`.subv[data-sub="${st.sub}"]`);
  const shown = (r) => !r.hidden && r.offsetParent !== null;
  const xlistOf = (row) => { const box = row.closest('.xlist, .ststrip, .discs'); return box ? $$('[data-xpos]', box).filter(shown) : [row]; };
  function xclose() { document.body.classList.remove('xp-open'); if (phone()) { XP.hidden = true; XW.classList.remove('with-xp'); } }
  function xevidence(r, pos) {
    const d = D.dec[pos]; let h = r.dataset.note ? `<p class='xnote'>${esc(T(r.dataset.note))}</p>` : '';
    if (d) {
      const drop = Math.round(d.wp_before * 100) - Math.round(d.wp_after * 100);
      h += `<p class='xcls'><b>${esc(d.cls.label)}</b> <span>Win chance ${pctx(d.wp_before)} &rarr; ${pctx(d.wp_after)}${drop >= 1 ? ' (&minus;' + drop + ')' : ''}${d.time != null ? ' &middot; ' + Math.round(d.time) + ' s' : ''}</span></p>`;
      const rows = d.cmp || [], by = [...rows].sort((a, b) => b.wp - a.wp), pick = [];
      const add = (f) => { const x = by.find(x => !pick.includes(x) && f(x)); if (x) pick.push(x); };
      add(x => x.played); add(x => !x.played && x.how.some(k => k !== 'hover')); add(x => x.first); if (pick.length < 3) add(() => true);
      pick.sort((a, b) => b.wp - a.wp);
      if (pick.length) h += `<div class='xcmp'>` + pick.map(x => `<div class='xc ${x.tier}${x.played ? ' played' : ''}'><span class='xc-m'><b>${esc(x.san)}</b>`
        + `<small>${[x.played ? 'played' : '', x.first ? "engine's first choice" : '', x.how.length ? 'recorded' : 'not recorded'].filter(Boolean).join(' &middot; ')}</small></span>`
        + `<span class='cbar' aria-hidden='true'><i style='width:${Math.max(1, x.wp * 100)}%'></i></span><span class='xc-v'>${pctx(x.wp)}</span></div>`).join('') + '</div>';
      const q = d.rec && d.rec.quotes.length ? d.rec.quotes[0].text : d.said[0];
      if (q) h += `<blockquote class='xq'><small>Recorded</small>&ldquo;${esc(q.length > 150 ? q.slice(0, 146) + '...' : q)}&rdquo;</blockquote>`;
      else h += `<p class='xq none'>${d.drawn.length + d.noted.length ? 'No words at this move; ' + (d.drawn.length + d.noted.length) + ' arrows recorded.' : 'Nothing was recorded at this move, which is not the same as no thinking.'}</p>`;
    }
    h += `<p class='xacts'><button type='button' class='go' data-xopen>Open in Review</button>`
      + (d && d.costly && D.gid ? `<a class='nx' href="/puzzles/#${D.src}/${esc(D.gid)}-${d.ply}?back=${encodeURIComponent(D.back + hash())}">Practice it</a>` : '') + '</p>';
    return h;
  }
  function xshow(open) {
    const r = xs.rows[xs.i];
    if (!r) { XP.hidden = true; XW.classList.remove('with-xp'); document.body.classList.remove('xp-open'); return; }
    const pos = +r.dataset.xpos, d = D.dec[pos], sub = curSub();
    st.pos = pos; history.replaceState(null, '', hash());
    $$('[data-xpos]', sub).forEach(x => x.classList.toggle('on', x === r || (+x.dataset.xpos === pos && (x.classList.contains('stc') || r.classList.contains('stc')))));
    if (st.sub === 'time') tmcursor();
    if (phone()) { if (!open && !document.body.classList.contains('xp-open')) return; document.body.classList.add('xp-open'); }
    XP.hidden = false; XW.classList.add('with-xp');
    $('.xp-title', XP).textContent = d ? d.label : pos ? 'After ' + D.sans[pos - 1] : 'Start';
    $('.xp-count', XP).textContent = xs.rows.length > 1 ? (xs.i + 1) + ' of ' + xs.rows.length : '';
    $$('[data-xstep]', XP).forEach(b => b.disabled = xs.rows.length < 2);
    const cats = (r.dataset.cats || 'cand,best').split(','), hl = (r.dataset.hl || '').split(',').filter(Boolean);
    draw(D.fens[pos], arrowsFor(pos, cats), pos ? D.ucis[pos - 1] : null, d && cats.includes('idea') ? d.circles : [], XB, hl);
    $('.xp-ev', XP).innerHTML = xevidence(r, pos);
    if (!phone() && r.isConnected) r.scrollIntoView({ block: 'nearest' });
  }
  function xpick(r, open) {
    xs.rows = r.isConnected ? xlistOf(r) : TMROWS; xs.i = Math.max(0, xs.rows.indexOf(r));
    if (open && phone() && !document.body.classList.contains('xp-open')) { history.pushState(null, '', hash()); xs.pushed = true; }
    xshow(open);
  }
  function xsync() {   // on entering a destination: the board follows the first position of its list (wide screens)
    xs.rows = []; xs.i = -1; document.body.classList.remove('xp-open'); xs.pushed = false; root.dataset.sub = st.sub;
    if (st.sub === 'time') tmdraw();
    if (NOX.includes(st.sub) || phone()) { XP.hidden = true; XW.classList.remove('with-xp'); return; }
    const rows = $$('.xlist [data-xpos], .discs [data-xpos]', curSub()).filter(shown);
    const r = rows.find(x => +x.dataset.xpos === st.pos) || rows[0];
    if (r) xpick(r); else { XP.hidden = true; XW.classList.remove('with-xp'); }
    if (st.sub === 'time') tmdraw();
  }
  function xcap(list) {   // phones: a long list shows its first twelve, the rest on request
    const every = $$('[data-xpos]', list), rows = every.filter(r => !r.hidden), all = list.dataset.all === '1';
    every.forEach(r => r.classList.toggle('cut', !all && rows.indexOf(r) >= 12));
    let m = list.nextElementSibling; if (!m || !m.classList.contains('xmore')) { m = document.createElement('button'); m.type = 'button'; m.className = 'xmore'; list.after(m);
      m.onclick = () => { list.dataset.all = '1'; xcap(list); }; }
    m.textContent = 'Show all ' + rows.length; m.hidden = all || rows.length <= 12;
  }
  $$('.xlist').forEach(xcap);
  function xfilter(box, f) {
    $$('.fchip, .quad', box).forEach(c => { const on = (c.dataset.f || '') === f; c.classList.toggle('on', on); c.setAttribute('aria-pressed', on); });
    $$('.xlist [data-xpos]', box).forEach(r => r.hidden = !!f && r.dataset.cat !== f);
    $$('.stc', box).forEach(c => c.classList.toggle('dim', !!f && !c.classList.contains('s-' + f)));
    $$('.xlist', box).forEach(xcap);
    if (!phone()) { const r = $$('.xlist [data-xpos]', box).filter(shown)[0]; if (r) xpick(r); }
  }
  function qpick(k) {
    const sub = $('.subv[data-sub="four"]'), was = sub.dataset.q === k; sub.dataset.q = was ? '' : k;
    $$('.qcard2', sub).forEach(c => c.setAttribute('aria-pressed', !was && c.dataset.q === k));
    $$('.qpanel', sub).forEach(p => p.hidden = was || p.dataset.q !== k);
    $('.qgrid', sub).classList.toggle('picked', !was);
    xs.rows = []; xs.i = -1; XP.hidden = true; XW.classList.remove('with-xp');
    if (!was) { const p = $(`.qpanel[data-q="${k}"]`, sub); xfilter(p, ''); if (phone()) p.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
  }
  document.addEventListener('click', (e) => {
    const t = e.target; let b;
    if ((b = t.closest('[data-method]'))) { document.getElementById('method').showModal(); return; }
    if ((b = t.closest('[data-mclose]')) || t.id === 'method') { document.getElementById('method').close(); return; }
    if ((b = t.closest('.qcard2'))) { if (!b.classList.contains('none')) qpick(b.dataset.q); return; }
    if ((b = t.closest('.fchip'))) { xfilter(b.closest('.qpanel, .subv'), b.dataset.f || ''); return; }
    if ((b = t.closest('.quad'))) { xfilter(b.closest('.subv'), b.classList.contains('on') ? '' : b.dataset.f); return; }
    if ((b = t.closest('[data-xstep]'))) { const n = xs.rows.length; if (n) { xs.i = (xs.i + +b.dataset.xstep + n) % n; xshow(true); } return; }
    if ((b = t.closest('[data-xclose]'))) { if (xs.pushed) { xs.pushed = false; history.back(); } else xclose(); return; }
    if ((b = t.closest('[data-xopen]'))) { const ps = [...new Set(xs.rows.map(r => +r.dataset.xpos))].filter(p => D.dec[p]).sort((a, c) => a - c);
      const name = ($('.subtabs button[aria-selected=true]') || {}).textContent || 'Explore';
      st.focus = ps.length > 1 ? { label: name, list: ps, from: 'deep' } : null; document.body.classList.remove('xp-open'); xs.pushed = false;
      go(st.pos, (xs.rows[xs.i] || b).dataset.cats); setView('review', null, true); return; }
    if ((b = t.closest('[data-xsheet]'))) { const r = TMROWS.find(x => +x.dataset.xpos === st.pos); if (r) xpick(r, true); return; }
    if ((b = t.closest('[data-xpos]'))) { xpick(b, true); return; }
  });

  // ---- Time Management: win chance, both clocks and the seconds on each move, on one move axis with one cursor
  const TM = document.getElementById('tm'), TMD = D.tm || [];
  const TMROWS = TMD.map(m => { const b = document.createElement('button'); b.dataset.xpos = m.p; b.dataset.cats = 'cand,best';
    b.dataset.note = (m.t != null ? Math.round(m.t) + ' s on this move' : 'No time recorded for this move') + (m.k ? ', where only one move held.' : '.'); return b; });
  const mmss = (s) => s == null ? '' : Math.floor(s / 60) + ':' + String(Math.round(s % 60)).padStart(2, '0');
  function tmdraw() {
    if (!TM || !TMD.length) return; const W = Math.floor(TM.parentElement.clientWidth); if (W < 120) return;
    const ph = W < 520, L = 44, R = 10, h = ph ? 64 : 82, gap = 20, y0 = 6, y1 = y0 + h + gap, y2 = y1 + h + gap, H = y2 + h + 30;
    TM.setAttribute('viewBox', `0 0 ${W} ${H}`); TM.setAttribute('width', W); TM.setAttribute('height', H);
    const X = (p) => L + (W - L - R) * p / Math.max(1, NPOS);
    const cmax = Math.max(1, ...TMD.map(m => Math.max(m.c || 0, m.o || 0)), ...(D.ck || []).map(m => Math.max(m[1] || 0, m[2] || 0))), tmax = Math.max(1, ...TMD.map(m => m.t || 0));
    const lab = (y, a, b2) => `<text x="0" y="${y + 11}" class="tml">${a}</text><text x="0" y="${y + 25}" class="tml2">${b2}</text>`;
    const base = (y) => `<line x1="${L}" x2="${W - R}" y1="${y + h}" y2="${y + h}" class="tmax"/>`;
    let s = lab(y0, 'Win', 'chance') + base(y0) + `<line x1="${L}" x2="${W - R}" y1="${y0 + h / 2}" y2="${y0 + h / 2}" class="tmmid"/>`
      + `<polyline class="tmwp" points="${D.wp.map((w, i) => X(i).toFixed(1) + ',' + (y0 + h * (1 - w)).toFixed(1)).join(' ')}"/>`
      + TMD.filter(m => m.x).map(m => `<rect class="tmx" x="${(X(m.p + 1) - 3.5).toFixed(1)}" y="${(y0 + h * (1 - (D.wp[m.p + 1] ?? .5)) - 3.5).toFixed(1)}" width="7" height="7" rx="1.5"/>`).join('');
    const CK = D.ck && D.ck.length ? D.ck : TMD.map(m => [m.p + 1, m.c, m.o]);
    const line = (k) => CK.filter(m => m[k] != null).map(m => X(m[0]).toFixed(1) + ',' + (y1 + h * (1 - m[k] / cmax)).toFixed(1)).join(' ');
    s += lab(y1, 'Clock', mmss(cmax)) + base(y1) + `<polyline class="tmc op" points="${line(2)}"/><polyline class="tmc me" points="${line(1)}"/>`;
    const bw = Math.max(3, Math.min(14, (W - L - R) / Math.max(1, NPOS) * 1.3));
    s += lab(y2, 'Seconds', 'max ' + Math.round(tmax)) + base(y2) + TMD.map(m => { const bh = Math.max(2, h * (m.t || 0) / tmax);
      return `<rect class="tmb${m.x ? ' x' : ''}" x="${(X(m.p) - bw / 2).toFixed(1)}" y="${(y2 + h - bh).toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="2"/>`
        + (m.k ? `<circle class="tmk" cx="${X(m.p).toFixed(1)}" cy="${y2 + h + 7}" r="2.5"/>` : ''); }).join('');
    const every = Math.max(1, Math.ceil(NPOS / 2 / (ph ? 6 : 12) / 5) * 5);
    for (let n = every; n * 2 - 2 <= NPOS; n += every) s += `<text x="${X(n * 2 - 2).toFixed(1)}" y="${H - 4}" class="tmn">${n}</text>`;
    s += `<text x="${L}" y="${H - 4}" class="tmn s">move</text><line id="tmcur" class="tmcur" y1="${y0}" y2="${y2 + h}" x1="0" x2="0"/>`;
    TM.innerHTML = s; TM._X = X; tmcursor();
  }
  function tmcursor() {
    const c = document.getElementById('tmcur'); if (!c || !TM._X) return;
    const m = TMD.find(x => x.p === st.pos), rd = document.getElementById('tmread');
    c.style.display = m ? '' : 'none'; if (!m) { rd.innerHTML = 'Select a point on the chart to read that move.'; return; }
    const x = TM._X(st.pos); c.setAttribute('x1', x); c.setAttribute('x2', x); const d = D.dec[m.p];
    rd.innerHTML = `<b>${esc(d.label)}</b> ${m.t != null ? Math.round(m.t) + ' s' : ''}` + (m.c != null ? ` &middot; clock ${mmss(m.c)}` + (m.o != null ? ` (theirs ${mmss(m.o)})` : '') : '')
      + ` &middot; win chance ${pctx(d.wp_before)} &rarr; ${pctx(d.wp_after)}` + (m.k ? ' &middot; only one move held' : '') + (m.x ? ' &middot; costly' : '')
      + (phone() ? ` <button type='button' class='lnk' data-xsheet>See the position</button>` : '');
  }
  if (TM) {
    const near = (e) => { const b = TM.getBoundingClientRect(), x = e.clientX - b.left; let best = 0;
      TMD.forEach((m, i) => { if (Math.abs(TM._X(m.p) - x) < Math.abs(TM._X(TMD[best].p) - x)) best = i; }); return best; };
    TM.addEventListener('click', (e) => { if (TM._X) xpick(TMROWS[near(e)]); });
    TM.addEventListener('keydown', (e) => { if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return; e.preventDefault(); e.stopPropagation();
      const i = TMD.findIndex(m => m.p === st.pos), n = Math.max(0, Math.min(TMD.length - 1, (i < 0 ? 0 : i) + (e.key === 'ArrowRight' ? 1 : -1))); xpick(TMROWS[n]); });
    let tw = 0; new ResizeObserver(() => { const w = TM.parentElement.clientWidth; if (w > 120 && Math.abs(w - tw) > 4) { tw = w; tmdraw(); } }).observe(TM.parentElement);
  }
  st.pos = D.start; setTab('coach'); route();
})();
"""
