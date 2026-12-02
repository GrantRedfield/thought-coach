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
    # The coaching for this position, from what was recorded and what the engine found.
    lines = []
    went = f"Win chance {pct(m['wp_before'])} → {pct(m['wp_after'])} (engine estimate)."
    if m.get("mistake"):
        lines.append(("what", f"{label} cost {pts(loss)} of win chance. {went}"))
        if m.get("gap") == "time_trouble":
            lines.append(("why", "Played in time trouble: the review doesn't count this against your thinking."))
        if m["best_move_san"] in drawn_sans:
            lines.append(("good", f"The engine's best move, {m['best_move_san']}, was among your candidates."))
        elif m.get("best_move_san"):
            lines.append(("gap", f"The engine's best move, {m['best_move_san']}, isn't in your recorded thinking."))
        if reply.get("san"):
            lines.append(("why", f"Their best reply was {reply['san']}: " + (
                "it is in your recorded thinking, and the move you chose didn't answer it." if reply.get("recorded")
                else "it isn't in your recorded thinking (you may still have seen it).")))
        lesson = {"wrongly_rejected": coach.FOCUS["keep_best"][1], "opponent_idea": coach.FOCUS["their_idea"][1],
                  "missed_candidate": coach.FOCUS["widen"][1], "no_thoughts": coach.FOCUS["widen"][1],
                  "time_trouble": coach.FOCUS["clock"][1]}.get(m.get("gap"), coach.FOCUS["test_reply"][1])
        if reply.get("recorded"):
            lesson = coach.FOCUS["test_reply"][1]
        lines.append(("lesson", lesson))
    elif crit and crit.get("critical") and not crit.get("obvious"):
        lines.append(("good", f"Only one move held here, {crit['best']}, and you found it. {went}"))
    else:
        lines.append(("what", f"{label} held. {went}"))
        if m["best_move_san"] in drawn_sans and m["move_san"] == m["best_move_san"]:
            lines.append(("good", "The engine's best move: you drew it and played it."))
    if q3.get("status") in ("spotted", "handled", "not_drawn"):
        rec_txt = "is in your recorded thinking" if q3["status"] == "spotted" else "isn't in your recorded thinking"
        res_txt = "your move dealt with it" if (q3["status"] == "handled" or not m.get("mistake")) else "your move didn't hold against it"
        lines.append(("threat", f"Their threat before your move, {q3['threat_san']}, {rec_txt}; {res_txt}."))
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
        "coach": lines, "cls": cls, "cmp": cmp_rows, "held": table["held"], "rec": _events(window, m),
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


def _report_section(key: str, title: str, stat: str, rows: list[tuple[int | None, str]], intro: str = "", open_: bool = False,
                    fold: bool = False) -> str:
    """fold: the rows sit behind "All N, one by one" (for a section that opens with a chart of the same rows)."""
    if fold and rows:
        inner = "".join(f"<button type='button' class='row' data-pos='{p}'>{t}</button>" if p is not None else f"<p class='row'>{t}</p>" for p, t in rows)
        body = (f"<p class='intro'>{intro}</p>" if intro else "") + f"<details class='u-more'><summary>All {len(rows)}, one by one</summary><div>{inner}</div></details>"
        return (f"<details class='rs' id='r-{key}'{' open' if open_ else ''}><summary><span class='rt'>{_e(title)}</span>"
                f"<span class='rv'>{stat}</span></summary><div class='rb'>{body}</div></details>")
    body = (f"<p class='intro'>{intro}</p>" if intro else "") + ("".join(
        f"<button type='button' class='row' data-pos='{p}'>{t}</button>" if p is not None else f"<p class='row'>{t}</p>"
        for p, t in rows) if rows else "<p class='none'>Nothing to show for this game.</p>")
    return (f"<details class='rs' id='r-{key}'{' open' if open_ else ''}><summary><span class='rt'>{_e(title)}</span>"
            f"<span class='rv'>{stat}</span></summary><div class='rb'>{body}</div></details>")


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
            + (f"<p class='segnone'>None this game: {_e('; '.join(none).lower())}.</p>" if none else "") + "<div class='segout' hidden></div></div>")


STYLE_COLOR = {"sv": "#20c997", "cr": "#fd7e14", "gu": "#339af0", "hu": "#e64980"}   # as on the Thinking Profile (thinking.COLOR)


def _styles_section(sty: dict, decisions: dict) -> str:
    """How the approach changed within the game: a bar by style (each part lists its decisions), then what the counts
    say by phase, by clock and by outcome. Descriptive: no style is ranked."""
    from . import style
    tag = {v[1]: v[2] for v in style.STYLES.values()}
    pos = lambda ps: [p - 1 for p in ps if p - 1 in decisions]  # noqa: E731
    bar = _segbar("Placed decisions by approach", [(f"{sty['names'][k]} ({tag[k].lower()})", f"s-{k}", pos(sty["by"][k]["plies"])) for k in lab.STYLE_ORDER]) if sty["enough"] else ""
    rows = [(None, _e(t)) for t in sty["lines"]]
    stat = (" · ".join(f"{sty['names'][k]} {len(sty['by'][k]['plies'])}" for k in lab.STYLE_ORDER if sty["by"][k]["plies"]) if sty["enough"] else "too little recorded")
    return _report_section("styles", "How your thinking changed", stat, rows,
                           "Each decision with enough recorded is placed by how wide you looked (three or more candidates) and whose idea came "
                           "first. These describe how a decision was made, not how good it was, and not a fixed type of player. The Styles layer of the "
                           "Thinking Timeline shows them in order.", open_=True).replace("<div class='rb'>", "<div class='rb'>" + bar, 1)


def _history_section(hist: dict) -> str:
    rows = [(None, _e(t)) for _, t in hist["lines"]]
    stat = f"{hist['n']} earlier {hist['speed'] or ''} game{'s' * (hist['n'] != 1)}".replace("  ", " ")
    return _report_section("history", "This game beside your earlier games", stat, rows,
                           "Only your own reviewed games at the same speed, played before this one. A kind of decision is called recurring from "
                           f"{lab.RECURRING} games out of at least {lab.MIN_HISTORY}; a single game is never called better or worse, only placed against the range of the others. "
                           "Each decision's own earlier examples are linked beside it.", open_=True)


def thinking_report(report: dict, analysis: dict, decisions: dict, white: bool, sty: dict | None = None, hist: dict | None = None) -> str:
    s, moves = report["summary"], report["moves"]
    lab = lambda m: f"{m['move_number']}{'.' if white else '...'} {m['move_san']}"  # noqa: E731
    out = []
    # Their threats: recognition and resolution, apart.
    real = [m for m in moves if (m.get("q3") or {}).get("status") in ("spotted", "handled", "not_drawn")]
    rec_n = sum(1 for m in real if m["q3"]["status"] == "spotted")
    held = coach._held(report)
    rows = []
    for m in real:
        st = m["q3"]["status"]
        rows.append((m["ply"] - 1, f"<b>{_e(lab(m))}</b> threat {_e(m['q3']['threat_san'])}: "
                     + ("in your recorded thinking" if st == "spotted" else "not in your recorded thinking")
                     + "; " + ("your move dealt with it" if st == "handled" or not m.get("mistake") else "your move didn't hold")))
    met = [m["ply"] - 1 for m in real if m["q3"]["status"] == "spotted" and not m.get("mistake")]
    quiet = [m["ply"] - 1 for m in real if m["q3"]["status"] != "spotted" and (m["q3"]["status"] == "handled" or not m.get("mistake"))]
    open_ = [m["ply"] - 1 for m in real if m["ply"] - 1 not in met and m["ply"] - 1 not in quiet]
    seg = _segbar("Their real threats", [("Recorded, and your move dealt with it", "good", met),
                                         ("Dealt with by your move, not recorded", "quiet", quiet), ("Not dealt with", "opp", open_)])
    out.append(_report_section("threats", "Opponent threats", f"your moves dealt with {coach.ratio(len(met) + len(quiet), len(real))} · recorded {coach.ratio(rec_n, len(real))}",
                               rows, "Two separate questions: did the move you played deal with their threat, and was the threat in your arrows or words? "
                               "Where it wasn't recorded, the review can't tell whether you saw it or the move happened to cover it.", open_=True, fold=True).replace(
                                   "<div class='rb'>", "<div class='rb'>" + seg, 1))
    # Candidates.
    from .questions import best_move  # the same count as the summary and the four questions

    bm = best_move([{"id": report["game"].get("id"), "report": report}])
    k, n = bm["found"], bm["total"]
    tt_ = report.get("thresholds", {}).get("time_trouble", 30)
    rej = [m for m in moves if m.get("mistake") and (m.get("q4") or {}).get("wrongly_rejected")
           and not (m.get("clock_before") is not None and m["clock_before"] < tt_)]
    rows = [(m["ply"] - 1, f"<b>{_e(lab(m))}</b>: a strong move ({_e(', '.join(m['q4']['wrongly_rejected'][:2]))}) was among your "
                           f"candidates, and the move played cost {pts(m['wp_loss'])}") for m in rej]
    with_c = [m for m in moves if any(d.get("legal") for d in m.get("drawn_candidates") or [])]
    strong_n = sum(1 for m in with_c if (m.get("q4") or {}).get("found"))
    rows += [(m["ply"] - 1, f"<b>{_e(lab(m))}</b>: best move {_e(m['best_move_san'])}, " + (lambda c: f"your only candidate" if c == 1 else f"among your {c} candidates")(len(decisions[m['ply'] - 1]['drawn'])))
             for m in moves if m["ply"] - 1 in decisions and m["best_move_san"] in decisions[m["ply"] - 1]["drawn"]
             and not m.get("mistake")][:4]
    out.append(_report_section("cands", "Candidate moves", f"strong move among yours {coach.ratio(strong_n, len(with_c))} · engine's first choice {coach.ratio(k, n)}"
                               + (f" · strong candidate passed over {len(rej)}" if rej else ""), rows,
                               "A strong move is one within 5 points of the engine's first choice: an equally good alternative counts.", open_=True).replace(
                                   "<div class='rb'>", "<div class='rb'>" + _segbar("Your reviewed moves", [
                                       ("Strong move recorded, strong move played", "good", [m["ply"] - 1 for m in with_c if (m.get("q4") or {}).get("found") and not m.get("mistake")]),
                                       ("Strong move recorded, weaker move played", "select", [m["ply"] - 1 for m in with_c if (m.get("q4") or {}).get("found") and m.get("mistake")]),
                                       ("Candidates recorded, none of them strong", "bad", [m["ply"] - 1 for m in with_c if not (m.get("q4") or {}).get("found")]),
                                       ("No candidate recorded", "none", [m["ply"] - 1 for m in moves if m not in with_c and m["ply"] - 1 in decisions])]), 1))
    if sty:
        out.append(_styles_section(sty, decisions))
    if hist:
        out.append(_history_section(hist))
    # Weaknesses and worst pieces (Aagaard's questions 2 and 4).
    w_rows, p_rows = [], []
    for m in moves:
        for w in (m.get("q1") or {}).get("weaknesses") or []:
            w_rows.append((m["ply"] - 1, f"<b>{_e(lab(m))}</b>: {_e(w.get('kind', 'weakness'))} on {_e(w.get('square'))} ({_e(w.get('side', ''))})"
                           + (" · in your recorded thinking" if w.get("you") else " · not in your recorded thinking")))
        wp = (m.get("q2") or {}).get("worst")
        if wp:
            p_rows.append((m["ply"] - 1, f"<b>{_e(lab(m))}</b>: your {_e(wp.get('piece'))} on {_e(wp.get('square'))} reached {pct(wp.get('activity') or 0)} "
                           f"of its squares; the engine's way: {_e(wp.get('engine_line', ''))}"))
    out.append(_report_section("weak", "Positional weaknesses",
                               coach.ratio(s.get("q1_found", 0), s.get("q1_weaknesses", 0)) + " recorded" if s.get("q1_weaknesses") else "none found",
                               w_rows[:6]))
    out.append(_report_section("pieces", "Worst-placed pieces",
                               coach.ratio(s.get("q2_found", 0), s.get("q2_positions", 0)) + " recorded" if s.get("q2_positions") else "none found",
                               p_rows[:6]))
    # Psychology: what was said, set against the engine (insights.py), each at its move.
    ins = [i for i in report.get("insights") or [] if i.get("kind") in ("reaction", "rosy", "gloomy", "gave_up", "inner", "hindsight", "instinct", "read_plan", "planned", "right_piece")]
    rows = [(i["ply"] - 1 if i.get("ply") else None, f"<b>{_e(i['head'])}</b> {_e(i['body'])}") for i in ins]
    out.append(_report_section("mind", "Psychology and confidence", f"{len(ins)} observation{'s' * (len(ins) != 1)}" if ins else "none",
                               rows, "Read from what you said and drew, set against the engine. A mood word is evidence, not a diagnosis."))
    # Time.
    t = timing.game(analysis, report) if analysis.get("moves") else None
    rows = []
    if t:
        for p in t["rushed"][:3]:
            rows.append((p["ply"] - 1, f"<b>{_e(timing.label(p, white))}</b> {p['time']:.0f} s: only {_e(p['best'])} held"))
        for p in t["lingered"][:2]:
            rows.append((p["ply"] - 1, f"<b>{_e(timing.label(p, white))}</b> {p['time']:.0f} s with {p['good']} moves about equally good"))
    stat = (f"{t['crit_median']:.0f} s on critical moves ({t['critical']}) · {t['other_median']:.0f} s elsewhere" if t else "not enough data")
    out.append(_report_section("time", "Time management", stat, rows, _e(timing.sentence(t)) if t else ""))
    # Critical decisions.
    chosen = pick(report, analysis, 4) if analysis.get("moves") else []
    rows = [(c["move"]["ply"] - 1, f"<b>{_e(lab(c['move']))}</b> " + (f"{pct(c['move']['wp_before'])} → {pct(c['move']['wp_after'])}"
            + (f" · {_e(SHORT.get(c['move']['gap'], ''))}" if c["move"].get("gap") else "") if c["why"] == "costly" else "only one move held"))
            for c in chosen]
    out.append(_report_section("critical", "Critical decisions", f"{len(chosen)}", rows))
    return "".join(out)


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
    """`player`: whose game this is, when it isn't the reader's own (the public sample): the page says so up front.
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
    # One class per decision (lab.classify), and the badge that stands for it in the move list and the filters: the
    # same six badges as everywhere else, chosen from this page's reading of the decision so the two never disagree.
    KIND = {"rejected": "rejected", "threat_seen": "threat", "resource": "threat", "not_recorded": "not_recorded", "costly": "not_recorded",
            "unknown": "unknown", "time": "unknown", "limited": "routine", "found_only": "found", "found": "found", "threat_met": "found",
            "threat_handled": "routine", "routine": "routine"}
    RAIL = {"not_recorded": lab.CLASSES["not_recorded"][0]}  # this page's name for the badge, the same as in the decision's heading
    classes = {d["ply"]: d["cls"] for d in decisions.values()}
    cnt = {k: 0 for k in badges.ORDER}
    for d_ in decisions.values():
        d_["badge"] = KIND[d_["cls"]["key"]]
        cnt[d_["badge"]] += 1
    ins = lab.insight(report, analysis, classes)
    sty = lab.styles(report)
    for d_ in decisions.values():
        d_["tl"]["st"] = sty["per"].get(d_["ply"])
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
    chosen = pick(report, analysis, n) if analysis.get("moves") else []
    moments = [{"pos": x["ply"] - 1, "label": decisions[x["ply"] - 1]["label"], "costly": x["key"] not in lab.POSITIVE,
                "tone": x["tone"], "what": x["label"]} for x in picked if x["ply"] - 1 in decisions]
    # the page opens on the decision with the most to teach, which is often not the biggest loss
    focus_pos = next((x["ply"] - 1 for x in picked if x.get("first")), (summ["focus"]["start"] - 1) if summ["focus"].get("start") else 0)
    T = coach.third if player else (lambda x: x)  # someone else's game: "he", "his"
    if player:
        summ["focus"]["why"] = T(summ["focus"]["why"])
        for w in summ["well"]:
            w["text"] = T(w["text"])
        for st_ in summ["stats"]:
            st_["label"], st_["tip"] = T(st_["label"]), T(st_.get("tip", ""))
        for d_ in decisions.values():
            d_["coach"] = [(k, t if k == "lesson" else T(t)) for k, t in d_["coach"]]
            d_["cls"] = dict(d_["cls"], what=T(d_["cls"]["what"]), evidence=T(d_["cls"]["evidence"]))
            if d_["cls"]["key"] in ("found_only", "found", "threat_met", "threat_seen", "limited"):  # about him, not advice to the reader
                d_["cls"]["improve"] = T(d_["cls"]["improve"])
        ins = dict(ins, title=T(ins["title"]), body=T(ins["body"]),
                   metrics=[dict(x, label=T(x["label"]), explain=T(x["explain"])) for x in ins["metrics"]],
                   also=[dict(a, text=T(a["text"])) for a in ins["also"]])
    gid_ = report["game"].get("id") or ""
    data = {"fens": fens, "sans": sans, "ucis": ucis, "wp": wp, "white": white, "dec": decisions, "moments": moments, "third": bool(player),
            "gid": gid_, "src": "sample" if player else "game", "back": game_url(gid_) + "/",
            "ins": {"metrics": [{"explain": x["explain"], "pos": [q - 1 for q in x["plies"] if q - 1 in decisions]} for x in ins["metrics"]],
                    "also": [[q - 1 for q in a["plies"] if q - 1 in decisions] for a in ins["also"]]},
            "hist": ({"n": hist["n"], "enough": hist["enough"], "speed": hist["speed"],
                      "cls": {k: {"games": v["games"], "count": v["count"],
                                  "ex": [{"href": f"{game_url(e['gid'])}/#pos-{e['ply'] - 1}", "label": e["label"], "opp": e["opp"]} for e in v["examples"]]}
                              for k, v in hist["classes"].items() if v["examples"]}} if hist else None),
            "modes": {k: [v, lab.MODE_NAME[v]] for k, v in lab.CLASS_MODE.items()},
            "styles": {k: [sty["names"][k], STYLE_COLOR[k]] for k in lab.STYLE_ORDER} if sty["n"] else None,
            "start": focus_pos, "kinds": {k: [v[0], RAIL.get(k, v[1]), v[2], v[3]] for k, v in badges.KINDS.items()}, "cats": [{"key": k, "label": lb, "color": c, "dash": d, "on": on} for k, lb, c, d, on in CATS]}
    blob = json.dumps(data, separators=(",", ":")).replace("</", "<\\/")
    pieces = "".join(chess.svg.PIECES[sym].replace('id="', 'id="p-', 1) for sym in "PNBRQKpnbrqk")

    me, them = (g["white"], g["black"]) if white else (g["black"], g["white"])
    res = g.get("result", "*")
    outcome = "Draw" if res == "1/2-1/2" else ("Win" if (res == "1-0") == white else "Loss") if res in ("1-0", "0-1") else "Unfinished"
    f = summ["focus"]
    well = "".join(f"<li>{_e(w['text'])}{' <em>small sample</em>' if w.get('small') else ''}</li>" for w in summ["well"])
    dec = "".join(f"<button type='button' class='mchip {d['kind']}' data-pos='{d['ply'] - 1}' data-cats='cand,idea,best,reply'>"
                  f"<b>{_e(d['label'])}</b><small>{_e(d['text'])}</small></button>" for d in summ["decisions"])
    mom = "".join(f"<button type='button' class='mchip t-{m['tone']}' data-pos='{m['pos']}' data-cats='cand,idea,best,reply'>"
                  f"<b>{_e(m['label'])}</b><small>{_e(m['what'])}</small></button>" for m in moments)
    legend = "".join(
        f"<label class='cat'><input type='checkbox' data-cat='{k}'{' checked' if on else ''}><svg viewBox='0 0 28 10' aria-hidden='true'>"
        f"<line x1='1' y1='5' x2='27' y2='5' stroke='{c}' stroke-width='3' stroke-dasharray='{d}'/></svg>{_e(lb)}</label>"
        for k, lb, c, d, on in CATS)
    sample = ""  # whose game it is rides in the meta line (below), not in a block of its own
    # little or nothing recorded: the page says so at the top, because without arrows or words this is an engine review
    n_th, n_mv = s.get("moves_with_thoughts", 0), s.get("moves_reviewed", 0)
    thin = ""
    if not player and n_mv >= 10 and n_th < 0.3 * n_mv:
        seen = "Almost no arrows or words came through this game" if not n_th else f"Only {n_th} of your {n_mv} reviewed moves had an arrow or words behind them"
        thin = (f"<p class='note thin'><b>{seen}.</b> Your moves are reviewed below, but the thinking comparison needs your thinking: "
                "which moves you considered, and what you expected from your opponent. Next game, draw two or three candidate arrows "
                "or say them out loud when a position needs a real decision. "
                "<a href='https://thoughtcoach.org/play'>How to show your thinking</a></p>")
    voice_off = sample + thin + ("<p class='note'>Voice was off this game: the thinking here comes from your arrows and circles only.</p>"
                 if report.get("voice") == "off" else "")
    chart = game_chart(report, analysis, [x["ply"] for x in picked], "." if white else "...") if analysis.get("moves") else ""
    aagaard = questions.render(questions.compute([{"id": g["id"], "report": report}], examples=6),
                               title="The four questions, position by position", link="lichess",
                               sub="Every position where the engine found something to see, and whether it is in your recorded thinking.")
    story_url = game_url(g["id"], story=True)
    # the takeaway's first sentence leads; the rest opens under "Why?"
    from .story import _split_first  # (never splits at a move number: "At 22. Qc1")
    why_first, why_rest = _split_first(f["why"])
    short = lambda v: re.sub(r"^(\d+) of (\d+).*$", r"\1/\2", v)  # noqa: E731
    stats = summ["stats"]
    ins_metrics = "".join(f"<button type='button' class='im' data-m='{i}' aria-expanded='false'><b>{_e(short(x['value']))}</b>"
                          f"<span>{_e(x['label'])}</span></button>" for i, x in enumerate(ins["metrics"]))
    ins_also = "".join(f"<button type='button' class='alsob' data-also='{i}'>{_e(a['text'])}</button>" if a["plies"] else
                       f"<span class='alsob'>{_e(a['text'])}</span>" for i, a in enumerate(ins["also"]))
    rail = ("<div class='tsr railfilters'>"
            + "".join(f"<button type='button' class='tsb' data-kind='{k}' title='{RAIL.get(k, badges.KINDS[k][1])}: show these moves'>"
                      f"{badges.chip(k)}<b>{cnt[k]}</b><span>{RAIL.get(k, badges.KINDS[k][1])}</span></button>"
                      for k in badges.ORDER if cnt[k] and k != "routine") + "</div>") if any(cnt.values()) else ""
    strip = ("<section class='tstrip' aria-label='Your decisions at a glance'><p class='k'>Your decisions</p><div class='tsr'>"
             + "".join(f"<button type='button' class='tsb' data-kind='{k}' title='{RAIL.get(k, badges.KINDS[k][1])}: show these moves'>"
                       f"{badges.chip(k)}<b>{cnt[k]}</b><span>{RAIL.get(k, badges.KINDS[k][1])}</span></button>"
                       for k in badges.ORDER if cnt[k] and k != "routine")
             + (f"<span class='tsr-r'>{badges.chip('routine', True)} {cnt['routine']} routine</span>" if cnt["routine"] else "")
             + "</div></section>") if any(cnt.values()) else ""

    # this game beside the earlier ones: one line in the band (the finding's own kind first), the rest in the report
    hist_line = ""
    if hist:
        WANT = {"selection": "rejected", "widen": "not_recorded", "resource": "resource", "threats": "threats", "candidates": "strong"}
        lead_h = next((t for k, t in hist["lines"] if k == WANT.get(ins["key"])), hist["lines"][0][1] if hist["lines"] else "")
        if lead_h:
            hist_line = f"<p class='ih hl'><b>Across your games.</b> {_e(lead_h)} <a href='#r-history'>More</a></p>"
    practise = "".join(
        f"<a class='tgo' href='/puzzles/#game/{_e(gid_)}-{p}?back={quote(game_url(gid_) + '/#pos-' + str(p - 1), safe='')}'>Practice {_e(decisions[p - 1]['label'])}</a>"
        for p in trn["plies"] if p - 1 in decisions) if not player else ""
    train = (f"<div class='trainrec' id='practice'><p class='k'>Recommended practice</p><p><b>{_e(trn['title'])}.</b> {_e(T(trn['why']))}</p><p class='tgos'>{practise}"
             + (f"<a class='tgo alt' href='/puzzles/#{trn['mode']}/1'>Master Moments: {_e(trn['mode_name'])}</a>" if trn["mode"] else
                "<a class='tgo alt' href='https://thoughtcoach.org/play'>How to show your thinking</a>")
             + ("" if player else "<a class='tgo alt' href='/training/'>Your training</a>") + "</p></div>")

    page = f"""<!doctype html>
<html lang="en" data-theme="dark"><head><meta charset="utf-8"><meta name="robots" content="noindex"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Thought Coach · {_e(g['white'])} vs {_e(g['black'])}</title>{THEME_HEAD}<style>{DASH_CSS}{questions.CSS}{sharing.CSS}{badges.CSS}{ui.CSS}{CSS}</style></head><body>{THEME_BUTTON}
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>{pieces}
{''.join(f"<marker id='ah-{k}' viewBox='0 0 10 10' refX='5' refY='5' markerWidth='3.2' markerHeight='3.2' orient='auto-start-reverse'><path d='M0 0 10 5 0 10z' fill='{c}'/></marker>" for k, _, c, _, _ in CATS)}
<marker id='ah-var' viewBox='0 0 10 10' refX='5' refY='5' markerWidth='3.2' markerHeight='3.2' orient='auto'><path d='M0 0 10 5 0 10z' fill='#9c36b5'/></marker></defs></svg>
<div class="review">
  <header class="top"><div class="gameheading">
      {'' if player else f'<a class="homelink" href="{_e(home_url())}">&larr; Back to your home page</a>'}
      <h1>{_e(g['white'])} <span class="vs">vs</span> {_e(g['black'])}</h1>
      <div class="gamemeta"><b class="result {outcome.lower()}">{outcome} · {_e(res.replace('-', '–'))}</b><span>{_e(coach.human_tc(g.get('time_control')))}</span>
        <span>{_e(g['my_color'].capitalize())}</span><span>{len(analysis.get('moves') or []) or s['moves_reviewed']} moves · {s['moves_reviewed']} reviewed</span>{f"<span>{_e(player)}'s game, shared with his permission</span>" if player else ""}</div></div>
    <div class="headeractions">{'' if player else sharing.BUTTON}<a class="storycta" href="{_e(story_url)}">&#9654; Watch Game Story</a></div></header>
  <nav class="reviewnav" aria-label="Review sections"><a class="active" href="#workspace">Move by move</a><a href="#report">Thinking Report</a>
    <a href="#analysis">Deep Analysis</a><span class="navnote">Post-game analysis</span></nav>
  {voice_off}
  <section class="insight" id="game-takeaway" aria-label="What this game shows">
    <div class="ins-main"><p class="k">What this game shows</p><h2>{_e(ins['title'])}</h2><p class="ib">{_e(ins['body'])}</p>
      <p class="ih habit"><b>{_e(ins['habit'][0])}.</b> {_e(ins['habit'][1])}</p>{hist_line}</div>
    <div class="ins-metrics" role="group" aria-label="The numbers behind it">{ins_metrics}</div>
    <div class="ins-explain" hidden></div>
    <div class="ins-foot">{f"<div class='dec'><p class='k'>Key moments</p><div class='chips'>{mom}</div></div>" if mom else ""}</div>
    {ui.disclose(T("More from this game"), (f"<div class='also'><p class='k'>Also in this game</p>{ins_also}</div>" if ins_also else "")
        + (f"<p class='k'>What went well</p><ul class='wl'>{well}</ul>" if well else "") + f"<div class='stats'>{_stats_html(summ['stats'])}</div>")}
  </section>
  <section class="ws" id="workspace" aria-label="The board and the selected position">
    <div class="boardcol board-panel"><div class="panelheading"><span>Position</span><a class="jumpmoves" href="#move-history">Moves &darr;</a></div>
      <div class="pl them"><span class="dotc {'b' if white else 'w'}"></span>{_e(them)}</div>
      <div class="boardwrap"><div class="evalbar" aria-hidden="true"><i></i><span></span></div>
        <svg class="board" viewBox="0 0 360 360" role="img" aria-label="Chess board"></svg></div>
      <div class="pl me"><span class="dotc {'w' if white else 'b'}"></span>{_e(me)}</div>
      <div class="varbar" hidden><span class="vt"></span><button type="button" class="vback">&#8617; Back to the game</button></div>
      <div class="nav" role="group" aria-label="Move navigation">
        <button type="button" data-go="first" aria-label="First position">&#9198;</button><button type="button" data-go="prev" aria-label="Previous move">&#9664;</button>
        <span class="mv" aria-live="polite"></span>
        <button type="button" data-go="next" aria-label="Next move">&#9654;</button><button type="button" data-go="last" aria-label="Last position">&#9197;</button>
        <button type="button" data-go="flip" aria-label="Flip the board">&#8645;</button></div>
      <div class="overlay-presets" role="group" aria-label="What the arrows show"><button type="button" data-preset="recorded">Recorded</button>
        <button type="button" data-preset="compare">Compare</button><button type="button" data-preset="engine">Engine</button></div>
      <p class="arrowkey" id="arrowkey" aria-live="polite" hidden></p>
      <details class="cats"><summary>Customize overlays</summary><div class="legend">{legend}</div>
        <label class="cat all"><input type="checkbox" data-all> Show every recorded arrow (the board shows the most relevant few)</label>
        <p class="hint">Line style tells them apart as well as colour. Purple shows an engine variation you're exploring.</p></details>
      <section class="tl" aria-label="Thinking Timeline"><div class="tlhead"><p class="k">Thinking Timeline</p>
          <div class="tllayers" role="group" aria-label="What the timeline shows"><button type="button" data-layer="wp">Win chance</button><button type="button" data-layer="time">Think time</button>
            <button type="button" data-layer="cands">Candidates</button><button type="button" data-layer="threats">Threats</button>
            <button type="button" data-layer="crit">Critical</button><button type="button" data-layer="cover">Recording</button>{'<button type="button" data-layer="styles">Styles</button>' if sty["n"] else ''}</div></div>
        <div class="tlbox"><svg id="tl" role="img" aria-label="The game from first move to last. Select a point to open that decision."></svg></div>
        <div class="tlaxis" aria-hidden="true"><span>move 1</span><span class="tlnow"></span><span class="tlend"></span></div>
        <p class="tlkey"></p></section>
    </div>
    <div class="ctxcol analysis-panel">
      <div class="ctxhead"><p class="eyebrow">SELECTED DECISION</p><h2 class="cl"></h2><p class="cw"></p><div class="cb"></div></div>
      <section class="coachbox" aria-label="Coaching for this decision"><div class="c-coach"></div></section>
      <details class="ctx" open><summary>Recorded thinking</summary><div class="c-think"></div></details>
      <section class="ctx cmpbox" aria-label="Candidates compared"><h3>Candidates compared <small>win chance after each move (engine estimate)</small></h3><div class="c-cmp"></div></section>
      <details class="ctx"><summary>Engine details</summary><div class="c-engine"></div></details>
    </div>
    <details class="ctx move-rail" id="move-history" open><summary>Move history</summary>
      <div class="c-moves">{rail}<div class="move-col-head"><span>#</span><span>White</span><span>Black</span></div></div>
      <p class="railhint">Select a reviewed move to see the position before the decision. Use &larr; / &rarr; to step through the game.</p></details>
  </section>

  <section class="report" id="report"><h2>Thinking Report</h2>
    <p class="sectiondesc">Review the patterns in {'his' if player else 'your'} decisions, then select any row to return to its position.</p>
    {T(thinking_report(report, analysis, decisions, white, sty, hist))}
  </section>

  <section class="deep" id="analysis"><h2>Deep Analysis</h2><p class="sectiondesc">Explore the evaluation, clocks, thinking time, and position-by-position evidence.</p>
    <details class="rs" open><summary><span class="rt">The game, move by move</span><span class="rv">win chance, clocks, think time</span></summary>
      <div class="rb chartbox">{chart}</div></details>
    <details class="rs"><summary><span class="rt">Time where it mattered</span><span class="rv">median think time</span></summary><div class="rb">{time_card(report, analysis) if analysis.get("moves") else ""}</div></details>
    <details class="rs"><summary><span class="rt">The four questions, position by position</span><span class="rv">boards from this game</span></summary><div class="rb">{coach.third_html(aagaard) if player else aagaard}</div></details>
    <details class="rs"><summary><span class="rt">How the numbers are made</span><span class="rv">methodology</span></summary><div class="rb method">{METHOD}</div></details>
  </section>
  <section class="practice"><p class="k">{'What to take from his game' if player else 'Before your next game'}</p><p><b>{_e(ins['habit'][0])}.</b> {_e(ins['habit'][1])}</p>{train}</section>
</div>
{'' if player else sharing.PANEL}<div id="tip"></div>
<script type="application/json" id="rvdata">{blob}</script>
<script>{DASH_JS}</script><script>{JS}</script>{'' if player else f"<script>{sharing.JS}</script>"}
</body></html>"""
    return coach.third_html(page, keep=("habit", "method", "practice")) if player else page


CSS = """
body { overflow:auto; }
.review { max-width:1400px; margin:0 auto; padding:12px 18px 40px; }
.review .k { font-size:11.5px; letter-spacing:.08em; text-transform:uppercase; color:var(--muted); font-weight:700; margin:0 0 6px; }
.review em { font-style:normal; font-size:11px; color:var(--warn); border:1px solid currentColor; border-radius:6px; padding:0 5px; margin-left:6px; white-space:nowrap; }
header.top { display:grid; grid-template-columns:minmax(0, 1fr) auto auto; gap:4px 12px; align-items:end; margin-bottom:12px; }
header.top .homelink { grid-column:1 / -1; }
header.top h1 { margin:0; font-size:20px; } header.top h1 span { color:var(--muted); font-weight:400; }
header.top .gi p { margin:2px 0 0; color:var(--fg2); font-size:13.5px; }
.modes { display:flex; border:1px solid var(--line); border-radius:10px; overflow:hidden; }
.modes .mode { padding:9px 14px; color:var(--fg2); text-decoration:none; font-size:14px; font-weight:600; border-left:1px solid var(--line); min-height:40px; display:flex; align-items:center; }
.modes .mode:first-child { border-left:0; } .modes .mode:hover { background:var(--s1-soft); color:var(--fg); }
.modes .mode.story { background:var(--accent); color:var(--accent-fg, #fff); }
.note { margin:0 0 12px; padding:8px 12px; border:1px solid var(--line); border-radius:10px; font-size:14px; color:var(--fg2); }
.summary2 { display:grid; grid-template-columns:minmax(0, 1.5fr) minmax(0, 1fr); gap:14px; margin:6px 0 8px; align-items:start; }
.summary2 .habit { margin:0 0 10px; } .summary2 .wl { margin:0 0 10px; padding-left:18px; } .summary2 .wl li::marker { content:"✓  "; color:var(--good); }
.side2 { display:grid; gap:10px; align-content:start; } .storylink { width:100%; }
@media (max-width:860px) { .summary2 { grid-template-columns:1fr; } }
.summary { display:grid; grid-template-columns:minmax(0, 1.1fr) minmax(0, 1fr); gap:14px; margin-bottom:14px; align-items:start; }
.focus { background:var(--card); border:1px solid color-mix(in srgb, var(--accent) 45%, var(--line)); border-left:4px solid var(--accent); border-radius:14px; padding:16px 18px; }
.focus h2 { margin:0 0 8px; font-size:21px; line-height:1.2; } .focus p { margin:0 0 10px; color:var(--fg2); font-size:14.5px; line-height:1.5; }
.focus .habit { margin:0; padding:10px 12px; border-radius:10px; background:color-mix(in srgb, var(--good) 10%, transparent); border-left:3px solid var(--good); color:var(--fg); }
.side { display:grid; gap:10px; align-content:start; }
.well ul { margin:0; padding-left:18px; color:var(--fg2); font-size:14px; } .well li { margin:3px 0; } .well li::marker { content:"✓  "; color:var(--good); }
.stats { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:8px; }
.st { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:8px 10px; cursor:help; }
.st b { display:block; font-size:17px; font-variant-numeric:tabular-nums; } .st span { color:var(--fg2); font-size:12.5px; }
.chips { display:flex; flex-wrap:wrap; gap:6px; }
.mchip { all:unset; box-sizing:border-box; cursor:pointer; display:inline-flex; align-items:center; gap:8px; min-height:40px; padding:6px 11px;
  border-radius:10px; border:1px solid var(--line); background:var(--card); font-size:13.5px; }
.mchip small { color:var(--muted); font-size:12px; } .mchip .n { display:inline-grid; place-items:center; width:20px; height:20px; border-radius:50%;
  background:var(--accent); color:var(--accent-fg, #fff); font-size:11.5px; font-weight:700; }
.cl-line.practice a { font-weight:700; } .cl-line.practice .savepos { font:inherit; background:none; border:0; padding:0; color:var(--accent); cursor:pointer; font-weight:600; }
.mchip.costly { border-left:3px solid var(--s2); } .mchip.good { border-left:3px solid var(--good); }
.mchip:hover, .mchip.on { border-color:var(--accent); background:var(--s1-soft); }
.mchip:focus-visible, .row:focus-visible, .nav button:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.storybtn { display:none; }
.ws { display:grid; grid-template-columns:minmax(320px, 560px) minmax(0, 1fr); gap:18px; align-items:start; margin:6px 0 24px; }
.boardcol { position:sticky; top:10px; display:grid; gap:8px; }
.moments { display:flex; flex-wrap:wrap; gap:6px; align-items:center; } .moments .k { margin:0 4px 0 0; }
.pl { display:flex; align-items:center; gap:8px; font-size:14px; font-weight:600; }
.dotc { width:12px; height:12px; border-radius:50%; border:1px solid var(--muted); } .dotc.w { background:#f0f0f0; } .dotc.b { background:#222; }
.boardwrap { display:grid; grid-template-columns:14px minmax(0, 1fr); gap:6px; }
.board { width:100%; height:auto; aspect-ratio:1; display:block; border-radius:6px; box-shadow:0 6px 20px #0005; touch-action:pan-y; }
.evalbar { position:relative; border-radius:4px; background:#2b2b2b; overflow:hidden; }
.evalbar i { position:absolute; left:0; right:0; bottom:0; background:#eee; transition:height .25s; }
.evalbar span { position:absolute; left:50%; top:4px; transform:translateX(-50%); writing-mode:vertical-rl; font-size:10px; color:#888; }
.varbar { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:8px 10px; border-radius:10px;
  background:color-mix(in srgb, #9c36b5 16%, transparent); border:1px solid #9c36b5; font-size:13.5px; }
.varbar .vt b { color:#e599f7; } .varbar[hidden] { display:none; }
.vback { all:unset; cursor:pointer; font-weight:700; min-height:36px; display:flex; align-items:center; }
.nav { display:flex; align-items:center; gap:6px; }
.nav button { all:unset; box-sizing:border-box; cursor:pointer; min-width:48px; height:44px; display:grid; place-items:center; border-radius:10px;
  border:1px solid var(--line); background:var(--card); font-size:16px; }
.nav button:hover { border-color:var(--accent); }
.nav .mv { flex:1; text-align:center; font-weight:700; font-variant-numeric:tabular-nums; font-size:14px; }
.cats summary { cursor:pointer; font-size:13px; color:var(--fg2); min-height:32px; display:flex; align-items:center; }
.legend { display:flex; flex-wrap:wrap; gap:6px 14px; } .cat { display:inline-flex; align-items:center; gap:6px; font-size:13px; color:var(--fg2); min-height:32px; cursor:pointer; }
.arrowkey { margin:4px 0 0; display:flex; flex-wrap:wrap; gap:2px 14px; font-size:12.5px; color:var(--fg2); line-height:1.35; } .arrowkey[hidden] { display:none; }
.arrowkey span { display:inline-flex; align-items:center; gap:6px; } .arrowkey svg { width:26px; height:10px; flex:none; } .arrowkey .aknote { flex-basis:100%; display:block; white-space:normal; color:var(--muted); font-size:12px; border:0; padding:0; }
.cat svg { width:28px; height:10px; } .hint { margin:6px 0 0; font-size:12px; color:var(--muted); }
.ctxcol { display:grid; gap:10px; min-width:0; }
.ctxhead h2 { margin:0; font-size:19px; } .ctxhead p { margin:2px 0 0; color:var(--fg2); font-size:14px; }
.ctx { background:var(--card); border:1px solid var(--line); border-radius:12px; }
.ctx > summary { cursor:pointer; padding:10px 14px; font-weight:700; font-size:14px; min-height:44px; display:flex; align-items:center; }
.ctx > div { padding:0 14px 12px; font-size:14px; color:var(--fg2); }
.cl-line { margin:0 0 8px; padding-left:10px; border-left:3px solid var(--line); line-height:1.45; }
.cl-line.good { border-color:var(--good); } .cl-line.gap, .cl-line.why { border-color:var(--warn); } .cl-line.lesson { border-color:var(--accent); color:var(--fg); }
.cl-line.threat { border-color:#a61e4d; } .cl-line b { color:var(--fg); }
.tag { display:inline-block; font-size:12px; padding:2px 8px; border-radius:999px; border:1px solid var(--line); margin:2px 4px 2px 0; }
.quote { font-style:italic; color:var(--fg); margin:6px 0; padding:6px 10px; border-left:3px solid var(--s2); background:var(--s1-soft); border-radius:0 8px 8px 0; }
.eline { all:unset; box-sizing:border-box; cursor:pointer; display:block; width:100%; padding:8px 10px; margin:4px 0; border:1px solid var(--line); border-radius:8px; font-size:13.5px; }
.eline:hover { border-color:#9c36b5; } .eline b { color:var(--fg); } .eline small { color:var(--muted); display:block; }
.tstrip { margin:18px 0 6px; } .tstrip .k { margin:0 0 6px; }
.tsr { display:flex; flex-wrap:wrap; gap:8px; align-items:center; }
.tsb { all:unset; cursor:pointer; display:inline-flex; align-items:center; gap:8px; padding:7px 12px 7px 8px; border-radius:12px;
  background:var(--card); border:1px solid var(--line); font-size:13.5px; color:var(--fg2); }
.tsb b { color:var(--fg); font-size:16px; font-variant-numeric:tabular-nums; } .tsb:hover, .tsb.on { border-color:var(--fg2); color:var(--fg); }
.tsb:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
.tsr-r { font-size:13px; color:var(--muted); display:inline-flex; gap:6px; align-items:center; }
.movelist button .tbadge { margin-left:6px; }
.ctxhead .cb { display:grid; gap:4px; margin-top:8px; } .cbr { margin:0; font-size:13.5px; display:flex; gap:8px; align-items:baseline; flex-wrap:wrap; }
.cbr span:last-child { color:var(--fg2); } .cbr .tbadge { align-self:center; }
@media (max-width:640px) { .tsb span { display:none; } }
.movelist { display:grid; grid-template-columns:42px 1fr 1fr; gap:2px; max-height:360px; overflow-y:auto; font-variant-numeric:tabular-nums; }
.movelist .no { color:var(--muted); padding:5px 4px; font-size:13px; }
.movelist button { all:unset; cursor:pointer; padding:5px 8px; border-radius:6px; font-size:13.5px; min-height:36px; display:flex; align-items:center; }
.movelist button.cur { background:var(--accent); color:var(--accent-fg, #fff); } .movelist button.costly { color:var(--s2); font-weight:700; }
/* (critical moments are the chips above the board; "!" is the rejected-candidate badge) */
.report, .deep { margin-top:8px; } .report h2, .deep h2 { font-size:20px; margin:20px 0 4px; } .report .sub { color:var(--fg2); margin:0 0 12px; font-size:14px; }
details.rs { background:var(--card); border:1px solid var(--line); border-radius:12px; margin:0 0 8px; }
details.rs > summary { cursor:pointer; list-style:none; display:grid; grid-template-columns:minmax(0, 1fr) auto; gap:4px 12px; align-items:center;
  padding:12px 14px; min-height:48px; }
details.rs > summary::-webkit-details-marker { display:none; }
details.rs > summary::after { content:"+"; color:var(--muted); font-size:18px; grid-column:2; grid-row:1; }
details.rs[open] > summary::after { content:"–"; }
.rt { font-weight:700; font-size:15px; } .rv { grid-column:1; color:var(--muted); font-size:13px; }
.rb { padding:0 14px 12px; } .rb .intro { color:var(--muted); font-size:13px; margin:0 0 6px; }
.row { all:unset; box-sizing:border-box; display:block; width:100%; padding:9px 10px; border-top:1px solid var(--line); font-size:14px; color:var(--fg2); cursor:pointer; line-height:1.45; }
p.row { cursor:default; } .row b { color:var(--fg); } button.row:hover { background:var(--s1-soft); }
.none { color:var(--muted); font-size:13.5px; } .method p { color:var(--fg2); font-size:14px; line-height:1.5; }
.chartbox .timeline { width:100%; height:auto; cursor:pointer; }
.practice { margin-top:18px; padding:14px 16px; border-radius:12px; border:1px solid color-mix(in srgb, var(--good) 45%, var(--line));
  background:color-mix(in srgb, var(--good) 8%, transparent); } .practice p { margin:0; } .practice .k { color:var(--good); margin-bottom:4px; }
#tip { position:fixed; }
/* Wide monitors: use the width instead of scrolling. A bigger board, the move list in a third column of its own
   (scrolling inside itself), and the reports below side by side. Laptops and phones are unchanged. */
@media (min-width:1480px) {
  .review { max-width:min(96vw, 2360px); }
  .ws { grid-template-columns:minmax(420px, min(34vw, calc(100vh - 500px), 820px)) minmax(0, 1fr); gap:22px; }
  .ctxcol { display:grid; grid-template-columns:minmax(0, 1.35fr) minmax(300px, 1fr); gap:10px 18px; align-items:start;
    grid-template-rows:auto auto auto auto 1fr; }
  .ctxcol > .ctxhead { grid-column:1 / -1; } .ctxcol > details.ctx { grid-column:1; }
  .ctxcol > details.ctx:last-child { grid-column:2; grid-row:2 / -1; }
  .ctxcol > details.ctx:last-child .movelist { max-height:max(360px, calc(100vh - 520px)); scrollbar-width:thin; }
  .report, .deep { display:grid; grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); gap:0 14px; align-items:start; }
  .report > h2, .report > .sub, .deep > h2, .deep > details.rs:first-of-type { grid-column:1 / -1; }
}
/* ultrawide: past the width the three columns were drawn for, the page scales up instead of leaving a third empty */
@media (max-width:1100px) { .ws { grid-template-columns:minmax(0, 1fr) minmax(0, 1fr); } }
@media (max-width:860px) {
  .review { padding:10px 14px 32px; }
  header.top { grid-template-columns:1fr; } .modes { width:100%; } .modes .mode { flex:1; justify-content:center; padding:8px 6px; font-size:13px; text-align:center; }
  .summary { grid-template-columns:1fr; } .stats { grid-template-columns:1fr 1fr; }
  .storybtn { display:flex; flex-direction:column; align-items:center; justify-content:center; min-height:52px; margin:0 0 14px; padding:10px; border-radius:12px;
    background:var(--accent); color:var(--accent-fg, #fff); text-decoration:none; font-weight:700; } .storybtn small { font-weight:400; opacity:.85; }
  .modes .mode.story { display:none; }
  .ws { grid-template-columns:minmax(0, 1fr); } .boardcol { position:static; min-width:0; }
  .nav button { flex:1 1 0; min-width:0; }
  .board { max-width:min(100%, 560px); margin:0 auto; }
  .ctx > summary { min-height:48px; }
  .movelist { max-height:none; } .movelist button { min-height:44px; } .cats summary { min-height:44px; }
  header.top .homelink { display:inline-flex; align-items:center; min-height:44px; }
}
@media (max-width:360px) { .nav .mv { display:none; } }
@media (max-width:860px) { .theme-toggle { position:absolute !important; top:8px; right:10px; bottom:auto !important; } }

/* ---- the three-part workspace (header tabs, board panel, selected decision, move history) ---- */


html{scroll-padding-top:20px;} 
.review{--radius:13px;width:100%;max-width:min(96vw,1900px);margin:auto;padding:22px 28px 54px;}
header.top{display:flex;align-items:center;justify-content:space-between;gap:18px;margin:0 0 18px;}
.gameheading .homelink{font-size:13px;color:var(--muted);margin-bottom:5px;}
header.top h1{font-size:clamp(24px,2.1vw,33px);letter-spacing:-.035em;line-height:1.15;font-weight:760;}
header.top h1 .vs{color:var(--muted);font-size:.7em;font-weight:500;}
.gamemeta{display:flex;align-items:center;flex-wrap:wrap;gap:8px 15px;font-size:13px;color:var(--fg2);margin-top:9px;}
.gamemeta span+span:before{content:'·';margin-right:12px;color:#74746e;}.result{color:#8ac99c;font-weight:700;}
.headeractions{display:flex;align-items:center;gap:14px;flex:none;}
.storycta{display:inline-flex;align-items:center;min-height:44px;padding:0 18px;border-radius:9px;background:var(--c-action);color:#fff;text-decoration:none;font-weight:750;font-size:14px;}.storycta:hover{filter:brightness(1.12);}
.reviewnav{display:flex;align-items:center;gap:25px;border-bottom:1px solid var(--line);margin-bottom:15px;}.reviewnav a{display:flex;align-items:center;min-height:39px;padding:0 2px 9px;color:var(--fg2);font-size:14px;font-weight:600;text-decoration:none;border-bottom:2px solid transparent;}.reviewnav a.active,.reviewnav a:hover{color:var(--accent);border-color:var(--accent);}.navnote{margin-left:auto;font-size:12px;color:var(--muted);padding-bottom:9px;}
.takeaway-panel{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);align-items:center;gap:18px;background:var(--sec);border:1px solid var(--line);border-left:3px solid var(--accent);border-radius:var(--radius);padding:15px 19px;margin-bottom:13px;}
.takeaway-copy .k{margin:0 0 3px;color:var(--accent);font-size:10.5px;}.takeaway-copy .t{margin:0 0 4px;font-size:19px;font-weight:760;letter-spacing:-.02em;}.takeaway-copy .b{margin:0;font-size:13.5px;color:var(--fg2);}.takeaway-copy .u-more>summary{font-size:12px;padding:3px 0 0;}.takeaway-copy .u-more>div{font-size:13px;}.game-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;}.game-metrics>div{border-left:1px solid var(--line);padding:3px 0 3px 16px;min-width:0;}.game-metrics b{display:block;font-size:25px;line-height:1.15;letter-spacing:-.04em;font-variant-numeric:tabular-nums;}.game-metrics span{font-size:12px;color:var(--fg2);display:block;line-height:1.35;margin-top:5px;}
.reviewtools{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:0 0 13px;}.reviewtools .dec,.reviewtools .tsr{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}.reviewtools .dec .k,.strip-label{font-size:11px;font-weight:700;color:var(--muted);letter-spacing:.04em;text-transform:uppercase;margin:0 4px 0 0;}.reviewtools .chips{margin:0;}.mchip,.tsb{min-height:34px;border-radius:8px;padding:5px 9px;font-size:12px;}.mchip.on{border:1px solid var(--accent);background:#392b1f;}.mchip small{font-size:11px;}.tsb .tbadge{width:18px;height:18px;font-size:11px;}.tsb b{font-size:14px;}
.ws{display:grid;grid-template-columns:minmax(0,min(36vw,650px,max(400px,calc(100svh - 250px)))) minmax(0,1fr) 225px;grid-template-areas:"board context moves";gap:14px;align-items:start;margin:0 0 28px;}
.boardcol{grid-area:board;position:sticky;top:12px;display:grid;gap:8px;background:var(--sec);border:1px solid var(--line);border-radius:var(--radius);padding:12px;min-width:0;}.panelheading{display:flex;justify-content:space-between;align-items:center;color:var(--muted);text-transform:uppercase;font-size:11px;font-weight:700;letter-spacing:.065em;}.jumpmoves{display:none;color:var(--accent);text-transform:none;}.pl{font-size:13px;}.boardwrap{grid-template-columns:17px minmax(0,1fr);gap:6px;}.board{border-radius:5px;box-shadow:none;max-width:none;}.evalbar{border-radius:3px;}.evalbar span{font-size:11px;}.nav{gap:5px;}.nav button{min-width:34px;height:36px;border-radius:7px;font-size:13px;}.nav .mv{font-size:12px;}.cats{border-top:1px solid var(--line);padding-top:4px;}.cats summary{font-weight:650;min-height:30px;}.overlay-presets{display:flex;gap:5px;margin:4px 0 6px;}.overlay-presets button{border:1px solid var(--line);color:var(--fg2);background:var(--card);border-radius:7px;padding:6px 10px;font:600 12px system-ui;cursor:pointer;}.overlay-presets button.on{border-color:var(--accent);color:var(--accent);background:#392b1f;}.legend{gap:3px 10px;}.cat{font-size:11.5px;min-height:28px;gap:4px;}.cat input{accent-color:var(--accent);}.cat svg{width:20px;}.hint{font-size:11px;}
.ctxcol{grid-area:context;display:flex!important;flex-direction:column;gap:10px;min-width:0;}.ctxhead{background:var(--sec);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;}.ctxhead .eyebrow{font-size:10.5px;letter-spacing:.1em;font-weight:700;color:var(--muted);margin:0 0 4px;}.ctxhead h2{font-size:26px;line-height:1.2;letter-spacing:-.025em;}.ctxhead .cw{font-size:14px;color:var(--fg2);margin:6px 0 0;font-variant-numeric:tabular-nums;}.ctxhead .cb{border-top:1px solid var(--line);padding-top:9px;margin-top:10px;gap:5px;}.ctxhead .cbr{font-size:12px;line-height:1.4;gap:5px;}.cbr span:last-child{color:var(--fg2);flex-basis:100%;padding-left:24px;}.cbr .tbadge{width:17px;height:17px;}
.ctx{border-radius:var(--radius);background:var(--card);border:1px solid var(--line);min-width:0;}.ctx>summary{padding:12px 15px;min-height:42px;font-size:14px;display:flex;justify-content:space-between;}.ctx>summary:after{content:'+';color:var(--muted);font-size:17px;font-weight:500;}.ctx[open]>summary:after{content:'−';}.ctx>div{padding:0 15px 13px;font-size:13px;}.c-think .quote{background:#1d282f;border-left:2px solid #7194a5;padding:11px 12px;font-size:14px;line-height:1.5;color:#e1e6e6;margin:0 0 10px;border-radius:0 7px 7px 0;}.c-think p{margin:7px 0;}.tag{border-radius:6px;font-size:13px;font-weight:600;background:#1b1b1a;padding:3px 7px;}.c-think p:nth-of-type(2) .tag{border-color:#42714d;color:#a8dbb0;}.c-think p:nth-of-type(3) .tag{border-color:#865331;color:#ffc08b;}
.c-coach .cl-line.why{border-color:var(--accent);color:var(--fg);font-size:14px;line-height:1.55;}.c-coach .u-more>summary{font-size:12.5px;}.c-coach .u-more>div{font-size:13px;}.cl-line.practice{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:9px 0 0;padding:0;border:none;background:none;}.cl-line.practice a{background:#e27930;color:#1a1108;text-decoration:none;border-radius:7px;padding:8px 12px;font-size:12px;font-weight:800;}.cl-line.practice .savepos{padding:7px 8px;border:1px solid var(--line);border-radius:7px;font-size:12px;color:var(--muted);opacity:.65;cursor:not-allowed;}.eline{padding:8px 10px;font-size:12.5px;background:#191918;}.eline b{display:block;line-height:1.5;overflow-wrap:anywhere;}.eline small{font-size:11px;}.c-engine>.cl-line{font-size:12px;}
.move-rail{grid-area:moves;position:sticky;top:12px;align-self:start;}.move-rail>summary{font-size:13.5px;}.move-rail>div{padding:0 9px 8px;}.move-col-head{display:grid;grid-template-columns:29px 1fr 1fr;color:var(--muted);font-size:10px;font-weight:600;text-transform:uppercase;letter-spacing:.05em;padding:4px 3px 8px;border-bottom:1px solid var(--line);}.movelist{position:relative;grid-template-columns:29px 1fr 1fr;gap:2px;max-height:max(250px,calc(100svh - 345px))!important;overflow-y:auto;scrollbar-width:thin;}.movelist .no{font-size:11px;padding:5px 3px;}.movelist button{font-size:12px;min-height:29px;padding:4px 5px;gap:4px;}.movelist button.cur{color:#f6d1aa;background:#47301f;box-shadow:inset 0 0 0 1px #c37e42;}.movelist button .tbadge{width:15px;height:15px;margin:0;font-size:10px;}.railhint{margin:0;padding:8px 12px 12px;font-size:11px;color:var(--muted);border-top:1px solid var(--line);}
.report,.deep{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 14px;background:var(--sec);border:1px solid var(--line);border-radius:var(--radius);padding:18px;margin:20px 0;scroll-margin-top:15px;align-items:start;}.report>h2,.deep>h2,.report>.sectiondesc,.deep>.sectiondesc,.deep>details.rs:first-of-type{grid-column:1/-1;}.report>h2,.deep>h2{margin:0;font-size:23px;letter-spacing:-.025em;}.sectiondesc{margin:-7px 0 4px;color:var(--fg2);font-size:13px;}.report details.rs,.deep details.rs{margin:0;}.practice:not(.cl-line){margin-top:20px;}
@media(min-width:1480px){.ctxcol>details.ctx{grid-column:auto;grid-row:auto;}.ctxcol>.ctxhead{grid-column:auto;}}
@media(max-width:1240px){.ws{grid-template-columns:minmax(0,43%) minmax(0,1fr);grid-template-areas:"board context" "moves context";}.boardcol,.move-rail{position:static;}.jumpmoves{display:block;}.movelist{max-height:330px!important;}.review{padding:18px 20px 40px;}}
@media(max-width:860px){.review{padding:14px 12px 32px;}header.top{align-items:start;flex-direction:column;gap:10px;}.headeractions{width:100%;justify-content:space-between;flex-wrap:wrap;}.gamemeta{gap:5px 10px;}.gamemeta span+span:before{margin-right:7px;}.reviewnav{gap:18px;overflow-x:auto;white-space:nowrap;}.reviewnav a{font-size:13px;}.navnote{display:none;}.takeaway-panel{grid-template-columns:1fr;padding:13px 14px;gap:10px;}.game-metrics>div{padding:4px 8px;border-left:0;border-top:1px solid var(--line);}.game-metrics b{font-size:22px;}.game-metrics span{font-size:11px;}.reviewtools{gap:8px;}.reviewtools .dec,.reviewtools .tsr{gap:5px;}.reviewtools .tsb span{display:inline-grid;}.reviewtools .tsb span:not(.tbadge){display:inline;font-size:11px;}.ws{grid-template-columns:minmax(0,1fr);grid-template-areas:"board" "context" "moves";gap:10px;}.board-panel{width:100%;max-width:620px;justify-self:center;padding:9px;}.board{max-width:none;margin:0;}.nav button{flex:0 0 36px;height:42px;}.nav .mv{display:block;}.cats{padding-bottom:0;}.cat{min-height:32px;}.report,.deep{grid-template-columns:1fr;padding:13px;}.move-rail{width:100%;}.movelist button{min-height:44px;font-size:14px;}.move-col-head{font-size:12px;}.railhint{font-size:12px;}.move-rail>summary{min-height:44px;}}
@media(max-width:360px){.nav button{flex-basis:30px;min-width:0;}.nav .mv{font-size:11px;}.reviewnav{gap:12px;}.reviewnav a{font-size:12px;}}


.review{padding-top:17px;}
header.top{margin-bottom:9px;}.gameheading .homelink{font-size:12px;margin-bottom:2px;}header.top h1{font-size:clamp(22px,1.7vw,29px);}.gamemeta{margin-top:5px;}.reviewnav{margin-bottom:10px;}.reviewnav a{min-height:34px;padding-bottom:6px;}.navnote{padding-bottom:6px;}
.reviewtools{padding-bottom:9px;}.takeaway-link{font-size:12px;color:var(--accent);font-weight:650;text-decoration:none;}.takeaway-link:hover{text-decoration:underline;}
.ws{grid-template-columns:minmax(0,min(37vw,650px,max(340px,calc(100svh - 470px)))) minmax(0,1fr) 229px;gap:12px;}
.boardcol{gap:5px;padding:10px;}.panelheading{font-size:10px;}.pl{font-size:12px;}.boardwrap{gap:5px;}.nav button{height:36px;}.cats summary{min-height:26px;}.legend{gap:0 8px;}.cat{min-height:25px;}.overlay-presets{margin:2px 0 3px;}.hint{margin:3px 0 0;}
.ctxhead{padding:13px 15px;}.ctxhead h2{font-size:26px;}.ctxhead .cb{display:flex;flex-wrap:wrap;gap:5px;margin-top:9px;padding-top:8px;}.ctxhead .cbr{background:var(--card);border:1px solid var(--line);padding:4px 7px;border-radius:6px;align-items:center;font-size:11.5px;}.ctxhead .cbr span:last-child{display:none;}.ctxhead .cbr .tbadge{width:16px;height:16px;}
.ctx>summary{padding:10px 14px;min-height:38px;}.ctx>div{padding:0 14px 10px;}.c-think .quote{font-size:13.5px;padding:9px 11px;margin-bottom:8px;}.c-think p{margin:4px 0;}.tag{padding:2px 6px;}.c-coach .cl-line.why{font-size:14px;}.c-engine>.cl-line{margin-bottom:4px;}
.railfilters{display:grid;gap:5px;margin:0 0 10px;}.railfilters .tsb{display:flex;justify-content:flex-start;min-height:30px;padding:4px 7px;font-size:11px;gap:5px;}.railfilters .tsb b{font-size:12px;}.railfilters .tsb .tbadge{width:15px;height:15px;font-size:9px;}.move-rail>div{padding:0 9px 7px;}.movelist{max-height:max(260px,calc(100svh - 400px))!important;}
.takeaway-panel{scroll-margin-top:15px;margin:0 0 20px;}
@media(max-width:1240px){.ws{grid-template-columns:minmax(0,43%) minmax(0,1fr);}.movelist{max-height:330px!important;}}
@media(max-width:860px){.review{padding-top:10px;}header.top{gap:7px;margin-bottom:6px;}.gameheading .homelink{min-height:24px;}.headeractions .storycta{min-height:37px;font-size:12px;padding:0 11px;}.reviewnav{margin-bottom:7px;gap:17px;}.reviewnav a{min-height:33px;font-size:12px;}.reviewtools{gap:5px;}.reviewtools .dec{gap:5px;}.reviewtools .dec .k{width:100%;font-size:10px;}.takeaway-link{font-size:11px;}.ws{grid-template-columns:minmax(0,1fr);}.boardcol{padding:9px;}.boardcol .nav button{height:40px;}.cat{min-height:32px;}.railfilters{display:flex;flex-wrap:wrap;}.railfilters .tsb span:not(.tbadge){display:inline;}.move-rail>summary{min-height:44px;}.takeaway-panel{margin-bottom:13px;}.game-metrics>div{padding-top:7px;}}


 .ctxcol{align-items:stretch!important;} .ctxcol > *{width:100%;min-width:0;}.c-coach .cl-line,.c-think .quote{max-width:72ch;}.overlay-presets{display:flex;margin:0;}.cats{padding-top:0;}.cats summary{min-height:30px;} .cats:not([open]){border-top:0;}.board-panel .overlay-presets:before{content:"Overlays";color:var(--muted);align-self:center;font-size:11px;font-weight:650;margin-right:4px;}.board-panel .overlay-presets button{min-height:33px;}.railfilters .tsb span:not(.tbadge){display:inline;}
@media(max-width:860px){.board-panel .overlay-presets button{min-height:40px;}.cats summary{min-height:40px;}.board-panel .overlay-presets:before{font-size:10px;}}

/* ---- the decision lab: the game's insight, the three coaching answers, the candidates side by side ---- */
.insight{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(0,1fr);gap:6px 20px;align-items:start;background:var(--sec);border:1px solid var(--line);border-left:3px solid var(--accent);border-radius:var(--radius);padding:10px 16px 8px;margin:0 0 10px;scroll-margin-top:15px;}
.insight .k{margin:0 0 2px;font-size:10.5px;}.insight .ins-main .k{color:var(--accent);}.insight h2{margin:0 0 3px;font-size:clamp(18px,1.5vw,22px);line-height:1.2;letter-spacing:-.02em;}
.insight .ib{margin:0 0 5px;font-size:13.5px;color:var(--fg2);line-height:1.45;}.insight .ih{margin:0;font-size:13px;color:var(--fg);padding-left:9px;border-left:3px solid var(--c-good);line-height:1.45;}
.ins-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;}
.im{all:unset;box-sizing:border-box;cursor:pointer;display:block;padding:8px 10px;border-radius:9px;border:1px solid var(--line);background:var(--card);min-height:44px;}
.im b{display:block;font-size:19px;font-variant-numeric:tabular-nums;line-height:1.1;}.im span{display:block;font-size:11.5px;color:var(--fg2);line-height:1.3;margin-top:3px;}
.im:hover,.im[aria-expanded=true]{border-color:var(--accent);}.im:focus-visible,.cmpr:focus-visible,.alsob:focus-visible,.playline:focus-visible{outline:2px solid var(--accent);outline-offset:2px;}
.ins-explain,.ins-foot,.insight>.u-more{grid-column:1 / -1;}.ins-explain{font-size:13px;color:var(--fg2);padding:8px 10px;border-radius:9px;background:var(--card);border:1px solid var(--line);}.ins-explain[hidden]{display:none;}.ins-explain p{margin:0 0 6px;line-height:1.45;}
.ins-foot{display:flex;flex-wrap:wrap;gap:8px 22px;align-items:flex-start;}.ins-foot .dec,.ins-foot .also{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;min-width:0;}.ins-foot .k{margin:0 2px 0 0;}
.insight .mchip{min-height:36px;padding:4px 10px;flex-direction:column;align-items:flex-start;gap:0;line-height:1.25;}.insight .mchip b{font-size:13px;}.insight .mchip small{font-size:11px;}
.mchip.t-good{border-left:3px solid var(--c-good);}.mchip.t-select{border-left:3px solid var(--c-caution);}.mchip.t-bad{border-left:3px solid var(--c-bad);}.mchip.t-opp{border-left:3px solid var(--c-opp);}.mchip.t-none{border-left:3px solid var(--c-neutral);}
.alsob{all:unset;box-sizing:border-box;font-size:12.5px;color:var(--fg2);padding:5px 9px;border-radius:8px;border:1px solid var(--line);line-height:1.3;}button.alsob{cursor:pointer;}button.alsob:hover{border-color:var(--accent);color:var(--fg);}
.insight>.u-more>summary{font-size:12.5px;}.insight .also{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;margin:8px 0;}.insight .also .k{margin:0 2px 0 0;}.insight .wl{margin:6px 0 8px;padding-left:18px;font-size:13px;color:var(--fg2);}.insight .stats{grid-template-columns:repeat(4,minmax(0,1fr));}
.clsline{margin:0;display:flex;flex-wrap:wrap;align-items:center;gap:8px;font-size:15px;}.clsline b{color:var(--fg);}.clsline .alsoc{font-size:12px;color:var(--muted);}
.coachbox{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:12px 15px;}
.cq{margin:0 0 9px;padding-left:10px;border-left:3px solid var(--line);}.cq:last-of-type{margin-bottom:0;}.cq .ck{margin:0 0 1px;font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;font-weight:700;color:var(--muted);}
.cq .ct{margin:0;font-size:14px;line-height:1.5;color:var(--fg);max-width:74ch;}.cq.ev{border-color:var(--c-neutral);}.cq.try{border-color:var(--accent);}.cq.keep{border-color:var(--c-good);}.coachbox .cl-line.practice{margin:10px 0 0;}
.cmpbox{padding:11px 14px 12px;}.cmpbox h3{margin:0 0 8px;font-size:14px;}.cmpbox h3 small{font-weight:400;color:var(--muted);font-size:12px;margin-left:6px;}
.cmp{display:grid;gap:4px;}
.cmpr{all:unset;box-sizing:border-box;cursor:pointer;display:grid;grid-template-columns:minmax(0,1.25fr) minmax(70px,1.4fr) 42px minmax(96px,auto);gap:4px 10px;align-items:center;padding:6px 8px;border-radius:8px;border:1px solid transparent;min-height:40px;}
.cmpr:hover{background:var(--s1-soft);}.cmpr.on{border-color:#9c36b5;background:color-mix(in srgb,#9c36b5 12%,transparent);}.cmpr.played{border-color:color-mix(in srgb,var(--accent) 60%,transparent);}.cmpr.played.on{border-color:#9c36b5;}
.cm{display:flex;flex-wrap:wrap;align-items:center;gap:3px 6px;min-width:0;}.cm b{font-size:15px;color:var(--fg);font-variant-numeric:tabular-nums;margin-right:2px;}
.tg{font-size:10.5px;line-height:1.3;padding:1px 6px;border-radius:999px;border:1px solid var(--line);color:var(--fg2);white-space:nowrap;}.tg.played{border-color:var(--accent);color:var(--accent);font-weight:700;}.tg.rec{border-color:color-mix(in srgb,var(--c-good) 55%,var(--line));color:var(--fg);}.tg.none{border-style:dashed;color:var(--muted);}
.cbar{position:relative;height:12px;border-radius:4px;background:color-mix(in srgb,var(--fg,#ccc) 9%,transparent);overflow:visible;}.cbar i{position:absolute;left:0;top:0;bottom:0;border-radius:4px;background:var(--c-neutral);}
.cmpr.strong .cbar i{background:var(--c-good);}.cmpr.reasonable .cbar i{background:var(--c-caution);}.cmpr.costly .cbar i{background:var(--c-bad);}.cbar u{position:absolute;top:-3px;bottom:-3px;width:2px;background:var(--fg);opacity:.55;text-decoration:none;}
.cv{font-size:14px;font-weight:700;color:var(--fg);text-align:right;font-variant-numeric:tabular-nums;}.cd{font-size:12px;color:var(--fg2);white-space:nowrap;font-variant-numeric:tabular-nums;}
.cmpnote{margin:7px 0 0;font-size:12px;color:var(--muted);line-height:1.4;}.cmpd{margin:8px 0 0;padding:8px 10px;border-radius:8px;border:1px solid #9c36b5;background:color-mix(in srgb,#9c36b5 10%,transparent);font-size:13px;color:var(--fg2);}.cmpd[hidden]{display:none;}.cmpd p{margin:0 0 6px;line-height:1.45;}.cmpd b{color:var(--fg);}
.playline{all:unset;box-sizing:border-box;cursor:pointer;font-weight:700;font-size:13px;color:var(--fg);padding:6px 10px;border-radius:8px;border:1px solid var(--line);background:var(--card);min-height:36px;display:inline-flex;align-items:center;}.playline:hover{border-color:#9c36b5;}
@media(max-width:1100px){.insight{grid-template-columns:minmax(0,1fr);}.insight .stats{grid-template-columns:repeat(2,minmax(0,1fr));}}
@media(max-width:640px){.insight{padding:10px 12px;}.im{padding:7px 8px;}.im b{font-size:17px;}.im span{font-size:11px;}.cmpr{grid-template-columns:minmax(0,1fr) 42px minmax(84px,auto);}.cmpr .cm{grid-column:1 / -1;}.cmpr .cbar{grid-column:1;}.insight .mchip,.alsob,.im,.playline{min-height:44px;}}
/* ---- the Thinking Timeline, recorded thinking as evidence, bars in parts ---- */
.tl{border-top:1px solid var(--line);padding-top:7px;margin-top:2px;min-width:0;}.tlhead{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:4px 10px;}.tlhead .k{margin:0;font-size:10.5px;}
.tllayers{display:flex;flex-wrap:wrap;gap:4px;}.tllayers button{all:unset;box-sizing:border-box;cursor:pointer;font-size:11.5px;padding:3px 8px;border-radius:999px;border:1px solid var(--line);color:var(--fg2);min-height:26px;display:inline-flex;align-items:center;}
.tllayers button.on{border-color:var(--accent);color:var(--fg);background:color-mix(in srgb,var(--accent) 14%,transparent);font-weight:700;}.tllayers button:focus-visible,.rchip:focus-visible,.segb:focus-visible{outline:2px solid var(--accent);outline-offset:2px;}
.tlbox{margin-top:5px;min-width:0;}#tl{display:block;width:100%;cursor:pointer;color:var(--fg2);touch-action:manipulation;}
.tlaxis{display:flex;justify-content:space-between;font-size:11px;color:var(--muted);font-variant-numeric:tabular-nums;}.tlaxis .tlnow{color:var(--accent);font-weight:700;}
.tlkey{margin:3px 0 0;font-size:11.5px;line-height:1.4;color:var(--muted);}
.qcards{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 8px;}.rlab i{font-style:normal;font-weight:400;letter-spacing:0;text-transform:none;margin-left:6px;}.rlab:first-child{margin-top:0!important;}.qcard{margin:0;padding:6px 11px 7px;border-radius:10px;border-left:3px solid var(--accent);background:color-mix(in srgb,var(--accent) 8%,transparent);font-size:14.5px;line-height:1.45;color:var(--fg);font-style:italic;max-width:72ch;}
.qcard .qk{display:block;font-style:normal;font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;font-weight:700;color:var(--accent);margin-bottom:2px;}.qcard .qk i{font-style:normal;font-weight:400;letter-spacing:0;text-transform:none;color:var(--muted);margin-left:6px;}
.rlab{margin:8px 0 4px!important;font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;font-weight:700;color:var(--muted);}.rchips{display:flex;flex-wrap:wrap;gap:5px;}.rnone{font-size:13px;color:var(--muted);margin:0;}
.rchip{all:unset;box-sizing:border-box;cursor:pointer;display:inline-flex;align-items:baseline;gap:6px;padding:4px 9px;border-radius:8px;border:1px solid var(--line);background:var(--card);min-height:32px;}
.rchip b{font-size:14px;color:var(--fg);font-variant-numeric:tabular-nums;}.rchip small{font-size:11px;color:var(--muted);}.rchip.cand{border-left:3px solid #15781B;}.rchip.idea{border-left:3px dashed #e8590c;}
.rchip:hover{border-color:var(--fg2);}.rchip.on{border-color:#9c36b5;background:color-mix(in srgb,#9c36b5 14%,transparent);}
.rorder{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:4px 5px;}.rorder li{display:inline-flex;align-items:baseline;gap:5px;font-size:12.5px;color:var(--fg2);padding:3px 8px 3px 4px;border-radius:999px;background:color-mix(in srgb,var(--fg,#ccc) 6%,transparent);max-width:100%;}
.rorder .rn{display:inline-grid;place-items:center;min-width:17px;height:17px;border-radius:50%;background:color-mix(in srgb,var(--fg,#ccc) 16%,transparent);font-size:10.5px;font-weight:700;color:var(--fg);align-self:center;}
.rorder b{color:var(--fg);}.rorder i{font-style:normal;color:var(--muted);font-size:11px;}.rorder small{color:var(--muted);font-size:11px;}.rorder q{font-style:italic;color:var(--fg);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:26ch;}
.rorder .ro-idea{box-shadow:inset 0 0 0 1px color-mix(in srgb,#e8590c 45%,transparent);}.rorder .ro-played{background:color-mix(in srgb,var(--accent) 18%,transparent);}.rorder .ro-played .rn{background:var(--accent);color:#fff;}.rorder .ro-more{color:var(--muted);}
.rfoot{margin:8px 0 0!important;font-size:11.5px;color:var(--muted);}
.segwrap{margin:0 0 10px;}.segt{margin:0 0 5px;font-size:13px;font-weight:700;color:var(--fg);}.segt small{font-weight:400;color:var(--muted);}
.seg{display:flex;gap:2px;height:14px;border-radius:5px;overflow:hidden;}.seg i{min-width:5px;}.segleg{display:flex;flex-wrap:wrap;gap:5px;margin-top:6px;}
.segb{all:unset;box-sizing:border-box;cursor:pointer;display:inline-flex;align-items:center;gap:7px;padding:5px 10px 5px 8px;min-height:36px;border-radius:8px;border:1px solid var(--line);background:var(--card);font-size:12.5px;color:var(--fg2);}
.segb b{font-size:15px;color:var(--fg);font-variant-numeric:tabular-nums;}.segb i{width:12px;height:12px;border-radius:3px;flex:none;}.segb:hover{border-color:var(--fg2);color:var(--fg);}
.seg i.t-good,.segb i.t-good{background:#2f9e44;}.seg i.t-quiet,.segb i.t-quiet{background:repeating-linear-gradient(135deg,#2f9e44 0 3px,transparent 3px 6px);box-shadow:inset 0 0 0 1.5px #2f9e44;}.seg i.t-opp,.segb i.t-opp{background:#9c36b5;}
.seg i.t-select,.segb i.t-select{background:#e8a400;}.seg i.t-bad,.segb i.t-bad{background:#e03131;}.seg i.t-none,.segb i.t-none{background:transparent;box-shadow:inset 0 0 0 1.5px var(--c-neutral);}
.seg i.t-s-sv,.segb i.t-s-sv{background:#20c997;}.seg i.t-s-cr,.segb i.t-s-cr{background:#fd7e14;}.seg i.t-s-gu,.segb i.t-s-gu{background:#339af0;}.seg i.t-s-hu,.segb i.t-s-hu{background:#e64980;}
.ih.hl{margin-top:6px;font-size:13px;color:var(--fg2);}.ih.hl a{color:var(--accent);font-weight:600;white-space:nowrap;}
.trainrec{margin-top:12px;padding-top:12px;border-top:1px solid color-mix(in srgb,var(--good) 30%,var(--line));}.trainrec .k{margin-bottom:4px;}.tgos{display:flex;flex-wrap:wrap;gap:7px;margin-top:9px!important;}
.tgo{display:inline-flex;align-items:center;min-height:36px;padding:6px 12px;border-radius:7px;background:#e27930;color:#1a1108;text-decoration:none;font-size:12.5px;font-weight:800;}.tgo.alt{background:none;border:1px solid var(--line);color:var(--fg);font-weight:600;}.tgo:focus-visible,.nx:focus-visible,.sims a:focus-visible,.rpctl button:focus-visible{outline:2px solid var(--accent);outline-offset:2px;}
.nextup{margin:10px 0 0;padding:9px 0 0;border-top:1px solid var(--line);display:flex;flex-wrap:wrap;gap:6px;align-items:center;}.nextup .ck{flex-basis:100%;margin:0;}
.nx{display:inline-flex;align-items:center;min-height:32px;padding:4px 10px;border-radius:7px;border:1px solid var(--line);color:var(--fg);text-decoration:none;font-size:12.5px;font-weight:600;}.nx:hover,.sims a:hover{border-color:var(--fg2);}
.simk{flex-basis:100%;margin:4px 0 0!important;font-size:12.5px;color:var(--fg2);}.sims{display:flex;flex-wrap:wrap;gap:6px;flex-basis:100%;}.sims a{display:inline-flex;align-items:baseline;gap:6px;min-height:32px;padding:5px 10px;border-radius:7px;border:1px solid var(--line);text-decoration:none;color:var(--fg);font-size:12.5px;}.sims small{color:var(--muted);font-size:11px;}
.rphead{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;}.rpctl{display:inline-flex;gap:4px;text-transform:none;letter-spacing:0;}
.rpctl button{all:unset;box-sizing:border-box;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;min-height:28px;min-width:28px;padding:2px 9px;border-radius:999px;border:1px solid var(--accent);color:var(--fg);font-size:11.5px;font-weight:700;}.rpctl button[disabled]{opacity:.35;cursor:default;}
.rorder li.later{opacity:.32;}.rorder li.now{box-shadow:inset 0 0 0 2px var(--accent);}
@media (max-width:860px){.rpctl button{min-height:40px;min-width:40px;}.nx,.sims a{min-height:40px;}.tgo{min-height:44px;}}
.segb[aria-expanded=true]{border-color:var(--accent);color:var(--fg);}.segnone{margin:5px 0 0;font-size:12px;color:var(--muted);}.segout{margin:8px 0 0;font-size:13px;color:var(--fg2);}.segout[hidden]{display:none;}.segout p{margin:0 0 6px;}
.segout .mchip{min-height:36px;padding:4px 10px;flex-direction:column;align-items:flex-start;gap:0;line-height:1.25;}.segout .mchip small{font-size:11px;}
/* phones: what this decision is comes first, then the board, then the evidence */
@media(max-width:860px){.ws{display:flex!important;flex-direction:column;gap:10px;}.ctxcol{display:contents!important;}.ctxhead{order:1;}.boardcol{order:2;}.coachbox{order:3;}.ctxcol>details.ctx:nth-of-type(1){order:4;}.cmpbox{order:5;}.ctxcol>details.ctx:nth-of-type(2){order:6;}.move-rail{order:7;}
  .ctxhead h2{font-size:21px;}.tllayers button{min-height:36px;padding:4px 10px;}.rchip{min-height:40px;}.segb{min-height:44px;}}
.review .note.thin{border-left:3px solid var(--c-caution,#e8a400);background:color-mix(in srgb,var(--c-caution,#e8a400) 10%,transparent);}.result.loss{color:#f08f86;}.result.draw,.result.unfinished{color:var(--fg2);}
.headeractions .sharebtn,.headeractions button{min-height:44px;}
.takeaway-copy .habit{margin:8px 0;}.review .note{margin:0 0 12px;}
"""

JS = """
(() => {
  const D = JSON.parse(document.getElementById('rvdata').textContent);
  const svg = document.querySelector('svg.board'), NS = 'http://www.w3.org/2000/svg';
  const st = { pos: 0, flip: !D.white, v: null, sel: null, rp: null, all: false, cats: Object.fromEntries(D.cats.map(c => [c.key, c.on])) };
  const PIECE = { p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king' };
  const sq = (s) => { const f = s.charCodeAt(0) - 97, r = +s[1] - 1; return st.flip ? [7 - f, r] : [f, 7 - r]; };
  const el = (t, a) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const esc = (s) => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  function draw(fen, arrows, last, circles) {
    svg.textContent = '';
    for (let y = 0; y < 8; y++) for (let x = 0; x < 8; x++)
      svg.append(el('rect', { x: x * 45, y: y * 45, width: 45, height: 45, fill: (x + y) % 2 ? '#b58863' : '#f0d9b5' }));
    if (last) for (const s of [last.slice(0, 2), last.slice(2, 4)]) { const [x, y] = sq(s);
      svg.append(el('rect', { x: x * 45, y: y * 45, width: 45, height: 45, fill: '#cdd26a', opacity: .55 })); }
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
  function arrowsFor(pos) {
    const out = [], add = (k, u) => { if (!st.cats[k] || !u) return; const c = cat(k); out.push({ f: u.slice(0, 2), t: u.slice(2, 4), c: c.color, d: c.dash, k }); };
    const d = D.dec[pos];
    if (d) { (st.all ? d.cands : d.cands.slice(0, 5)).forEach(c => add('cand', c[0] + c[1])); (st.all ? d.ideas : d.ideas.slice(0, 4)).forEach(c => add('idea', c[0] + c[1])); add('best', d.best); add('threat', d.threat); }
    const prev = D.dec[pos - 1];  // after your move: their best reply to it
    if (prev && prev.reply && prev.reply.uci) add('reply', prev.reply.uci);
    return out;
  }
  const pctx = (x) => Math.round(x * 100) + '%';
  const T = (s) => !D.third ? s : s.replace(/\\byou'd\\b/g, "he'd").replace(/\\bYour\\b/g, 'His').replace(/\\byour\\b/g, 'his')
    .replace(/\\bYou\\b/g, 'He').replace(/\\byou\\b/g, 'he');
  // Replay My Thinking: the recorded events of one decision, one at a time, in the order they were recorded. Only
  // what is in the recording is drawn, at an even pace (not the real timing), and nothing is filled in between.
  function rpStop() { if (st.rp && st.rp.timer) clearTimeout(st.rp.timer); st.rp = null; }
  function rpShow(i) { if (!st.rp) return; const O = D.dec[st.rp.pos].rec.order; st.rp.i = Math.max(0, Math.min(O.length - 1, i));
    if (st.rp.timer) clearTimeout(st.rp.timer); st.rp.timer = null;
    if (st.rp.auto && st.rp.i < O.length - 1) st.rp.timer = setTimeout(() => rpShow(st.rp.i + 1), 1300); else st.rp.auto = false;
    render(); }
  function rpStart() { st.v = null; st.sel = null; st.rp = { pos: st.pos, i: 0, auto: !matchMedia('(prefers-reduced-motion: reduce)').matches, timer: null }; rpShow(0);
    if (matchMedia('(max-width:860px)').matches) document.querySelector('.boardcol').scrollIntoView({ block: 'start', behavior: 'smooth' }); }
  const rpWhat = (o) => o.k === 'said' ? T('you said') + ' “' + o.text + '”' : o.k === 'played' ? T('you played ') + o.san
    : (o.k === 'idea' ? T('their ') : '') + o.san + (o.how === 'hover' ? ' (piece held over it)' : o.how === 'said' ? ' (said)' : ' (arrow)');
  function render() {
    let fen, last, arrows, circles = [];
    if (st.rp && (st.rp.pos !== st.pos || st.v || st.sel || !D.dec[st.pos])) rpStop();
    const vb = document.querySelector('.varbar .vback'); vb.textContent = st.rp ? 'End replay' : '↩ Back to the game';
    if (st.rp) {
      const d = D.dec[st.pos], O = d.rec.order, cc = cat('cand'), ci = cat('idea'); fen = D.fens[st.pos]; last = st.pos ? D.ucis[st.pos - 1] : null; arrows = [];
      O.slice(0, st.rp.i + 1).forEach(o => { const u = o.k === 'played' ? d.played : o.uci; if (!u) return; const c = o.k === 'idea' ? ci : cc;
        arrows.push(o.k === 'played' ? { f: u.slice(0, 2), t: u.slice(2, 4), c: '#9c36b5', d: '', k: 'var' } : { f: u.slice(0, 2), t: u.slice(2, 4), c: c.color, d: c.dash, k: c.key }); });
      document.querySelector('.varbar').hidden = false;
      document.querySelector('.varbar .vt').innerHTML = `<b>Replay of what was recorded</b> · ${st.rp.i + 1} of ${O.length}: ${esc(rpWhat(O[st.rp.i]))}`;
    } else if (st.v) {
      const step = st.v.line[st.v.i]; fen = step ? step.fen : D.fens[st.v.pos]; last = step ? step.uci : null;
      arrows = []; const nxt = st.v.line[st.v.i + 1];
      if (nxt) arrows.push({ f: nxt.uci.slice(0, 2), t: nxt.uci.slice(2, 4), c: '#9c36b5', d: '', k: 'var' });
      document.querySelector('.varbar').hidden = false;
      document.querySelector('.varbar .vt').innerHTML = '<b>Variation, not played:</b> ' + st.v.line.slice(0, st.v.i + 1).map(s => esc(s.san)).join(' ');
    } else {
      fen = D.fens[st.pos]; last = st.pos ? D.ucis[st.pos - 1] : null; arrows = arrowsFor(st.pos);
      if (st.sel) arrows.push({ f: st.sel.slice(0, 2), t: st.sel.slice(2, 4), c: '#9c36b5', d: '', k: 'var' });
      const d = D.dec[st.pos]; if (d && st.cats.idea) circles = d.circles;
      document.querySelector('.varbar').hidden = true;
    }
    draw(fen, arrows, last, circles);
    // What each arrow on the board is, in words, always in view (the full list is under "Customize overlays"). The
    // engine's best move and the opponent's threat are two answers to different questions about the same position,
    // not a move and its reply: said outright, because drawn together they read like a sequence.
    const KEYS = { cand: T('your candidates'), idea: T('their ideas you noted'), best: "the engine's best move in this position",
      reply: 'their best reply to the move played', threat: 'what they threaten if nothing is done about it', 'var': st.v ? 'the next move of the variation' : st.rp ? T('the move you played') : 'the move you selected' };
    const seen = [...new Set(arrows.map(a => a.k))], ak = document.getElementById('arrowkey');
    ak.hidden = !seen.length;
    ak.innerHTML = seen.map(k => { const a = arrows.find(x => x.k === k);
      return `<span><svg viewBox="0 0 28 10" aria-hidden="true"><line x1="1" y1="5" x2="27" y2="5" stroke="${a.c}" stroke-width="3" stroke-dasharray="${a.d || ''}"/></svg>${esc(KEYS[k] || k)}</span>`; }).join('')
      + (seen.includes('best') && seen.includes('threat') ? '<small class="aknote">These two are not a sequence. The best move comes first, and the threat is what would happen without it.</small>' : '');
    const w = D.wp[st.pos] ?? .5, bar = document.querySelector('.evalbar i');
    bar.style.height = ((D.white ? w : 1 - w) * 100) + '%';
    document.querySelector('.evalbar span').textContent = T('You ') + pctx(w);
    document.querySelector('.nav .mv').textContent = st.pos ? D.sans[st.pos - 1] : 'Start';
    context();
    document.querySelectorAll('[data-pos]').forEach(b => b.classList.toggle('on', +b.dataset.pos === st.pos));
    document.querySelectorAll('.movelist button').forEach(b => b.classList.toggle('cur', +b.dataset.pos === st.pos));
    tlcursor();
    const cur = document.querySelector('.movelist button.cur'), box = cur && cur.closest('.movelist');
    if (box && box.scrollHeight > box.clientHeight) { const a = cur.offsetTop - box.offsetTop;
      if (a < box.scrollTop || a + cur.offsetHeight > box.scrollTop + box.clientHeight) box.scrollTop = a - box.clientHeight / 2; }
  }
  function context() {
    const d = D.dec[st.pos], h = document.querySelector('.ctxhead');
    const coach = document.querySelector('.c-coach'), think = document.querySelector('.c-think'), eng = document.querySelector('.c-engine');
    if (!d) {
      const prev = D.dec[st.pos - 1];
      h.querySelector('.cl').textContent = st.pos ? 'After ' + D.sans[st.pos - 1] : 'The starting position';
      h.querySelector('.cw').textContent = T('Your win chance: about ') + pctx(D.wp[st.pos] ?? .5) + ' (engine estimate).';
      coach.innerHTML = prev ? (prev.reply && prev.reply.san ? `<p class='cl-line why'>Their best reply to ${esc(prev.label)} was <b>${esc(prev.reply.san)}</b>`
        + T(prev.reply.recorded ? ', and it is in your recorded thinking.' : ', not in your recorded thinking.') + '</p>' : '')
        + `<p class='cl-line'>${esc(D.sans[st.pos] || '')} ${D.sans[st.pos] ? 'was their move.' : ''}</p>`
        : "<p class='cl-line'>" + T('Not one of your reviewed moves.') + " Use the arrows, or pick a critical moment.</p>";
      think.innerHTML = "<p class='cl-line'>" + T('Recorded thinking is shown on the position before each of your moves.') + "</p>"; eng.innerHTML = '';
      h.querySelector('.cb').innerHTML = ''; document.querySelector('.c-cmp').innerHTML = "<p class='cl-line'>" + T('Candidates are compared on your own moves.') + "</p>";
      return;
    }
    const c = d.cls, TONE = { good: ['✓', 'found'], select: ['!', 'rejected'], bad: ['✕', 'notrec'], opp: ['⚑', 'threat'], none: ['?', 'unknown'] };
    const tn = c.key === 'routine' ? ['·', 'routine'] : TONE[c.tone];
    h.querySelector('.cl').textContent = T('Your move: ') + d.label;
    h.querySelector('.cb').innerHTML = `<p class='clsline t-${c.tone}'><span class='tbadge sm ${tn[1]}' aria-hidden='true'>${tn[0]}</span><b>${esc(c.label)}</b>`
      + (c.also.length ? `<span class='alsoc'>also: ${c.also.map(esc).join(' · ')}</span>` : '') + '</p>';
    h.querySelector('.cw').textContent = `Win chance ${pctx(d.wp_before)} → ${pctx(d.wp_after)} (engine estimate)` + (d.time != null ? ` · ${Math.round(d.time)} s` : '');
    // the coaching in three answers, all in view: what happened, what the recording shows, what to try
    const q = (k, t, cl) => t ? `<div class='cq ${cl || ''}'><p class='ck'>${k}</p><p class='ct'>${esc(t)}</p></div>` : '';
    const keep = ['found', 'found_only', 'threat_met'].includes(c.key);
    coach.innerHTML = q('What happened', c.what) + q(T('What your recording shows'), c.evidence, 'ev') + q(keep ? 'Keep' : T('What you could try'), c.improve, keep ? 'keep' : 'try');
    // a costly decision: practice it on the board (and come back to this move), or keep it for later
    if (d.costly && D.gid && (!D.tries || D.tries.includes(d.ply))) {
      const back = encodeURIComponent(D.back + '#pos-' + st.pos), ref = 'mine:' + D.gid + '-' + d.ply;
      coach.innerHTML += `<p class='cl-line practice'><a href="/puzzles/#${D.src}/${esc(D.gid)}-${d.ply}?back=${back}">Practice this position</a>`
        + (D.src === 'game' ? ` · <button type='button' class='savepos'>Save to training</button>` : '') + '</p>';
      const sv = coach.querySelector('.savepos');
      if (sv) sv.onclick = () => { sv.disabled = true; fetch('/api/training/save', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ref, on: true, from: location.pathname + '#pos-' + st.pos }) })
        .then(r => { sv.textContent = r.ok ? 'Saved to your training' : r.status === 401 ? 'Sign in to save' : 'Not in your training set'; }).catch(() => { sv.textContent = 'Could not save'; }); };
    }
    // where to go from here: masters on the same kind of position, and the same kind of decision in earlier games
    const md = c.key !== 'routine' && D.modes[c.key], H = D.hist && D.hist.cls[c.key], sp = D.hist && D.hist.speed ? D.hist.speed + ' ' : '';
    let next = md ? `<a class='nx' href="/puzzles/#${md[0]}/1">${T("Compare with masters' thinking")}: ${esc(md[1])}</a>` : '';
    if (md && !D.third) next += `<a class='nx' href="/training/">Practice similar positions</a>`;
    if (H) next += `<p class='simk'>${D.hist.enough && H.games >= 3 ? 'A recurring kind of decision' : D.hist.enough ? 'Seen before, not yet a pattern' : 'The same kind of decision before (too few games yet to call it a pattern)'}`
      + `: ${H.count} in ${H.games} of your ${D.hist.n} earlier ${sp}game${D.hist.n === 1 ? '' : 's'}</p><div class='sims'>`
      + H.ex.map(x => `<a href="${esc(x.href)}"><b>${esc(x.label)}</b><small>vs ${esc(x.opp)}</small></a>`).join('') + '</div>';
    else if (D.hist && ['rejected', 'not_recorded', 'resource', 'threat_seen'].includes(c.key))
      next += `<p class='simk'>${D.hist.n ? `Specific to this game so far: none of your ${D.hist.n} earlier ${sp}game${D.hist.n === 1 ? ' has' : 's have'} a decision of this kind.` : 'Specific to this game: no earlier ' + sp + 'game of yours has been reviewed.'}</p>`;
    if (next) coach.innerHTML += `<div class='nextup'><p class='ck'>From here</p>${next}</div>`;
    compare(d);
    const R = d.rec || { cands: [], ideas: [], quotes: [], order: [] }, HOWW = { arrow: 'arrow', said: 'said', hover: 'piece held over it' };
    const quotes = R.quotes.length ? R.quotes.map(q => q.text) : d.said;
    const chip = (x, cls) => `<button type='button' class='rchip ${cls}${st.sel === x.uci ? ' on' : ''}' data-uci='${x.uci}' aria-pressed='${st.sel === x.uci}' title='${x.how.map(h => HOWW[h]).join(' + ')}: show it on the board'>`
      + `<b>${esc(x.san)}</b><small>${x.how.map(h => HOWW[h]).join(' + ')}</small></button>`;
    const when = (t) => t == null ? '' : t < 0 ? 'before their move' : Math.round(t) + ' s';
    const rp = st.rp, can = R.order.length >= 3;
    const steps = R.order.slice(0, 14).map((o, i) => `<li class='ro-${o.k}${rp ? (i === rp.i ? ' now' : i > rp.i ? ' later' : '') : ''}'><span class='rn'>${o.k === 'played' ? '▶' : i + 1}</span>`
      + (o.k === 'said' ? `<q>${esc(o.text.replace(/[,.\\s]+$/, ''))}</q>` : o.k === 'played' ? `<b>${T('you played')} ${esc(o.san)}</b>`
        : `<b>${o.k === 'idea' ? T('their ') : ''}${esc(o.san)}</b>${o.how === 'hover' ? ' <i>held</i>' : o.how === 'said' ? ' <i>said</i>' : ''}`)
      + (when(o.t) ? `<small>${when(o.t)}</small>` : '') + '</li>').join('');
    think.innerHTML = (quotes.length ? `<p class='rlab'>${T('You said')} <i>transcript of your recording, as heard</i></p><div class='qcards'>` + quotes.map(q => `<blockquote class='qcard'>“${esc(q.replace(/[,.\\s]+$/, ''))}”</blockquote>`).join('') + '</div>'
        : `<p class='rnone'>${T('Nothing said at this move.')}</p>`)
      + `<p class='rlab'>${T('Candidates you recorded')}</p><div class='rchips'>${R.cands.length ? R.cands.map(x => chip(x, 'cand')).join('') : d.drawn.length ? d.drawn.map(x => `<span class='tag'>${esc(x)}</span>`).join('') : "<span class='rnone'>none recorded</span>"}</div>`
      + `<p class='rlab'>${T('Ideas you noted for your opponent')}</p><div class='rchips'>${R.ideas.length ? R.ideas.map(x => chip(x, 'idea')).join('') : d.noted.length ? d.noted.map(x => `<span class='tag'>${esc(x)}</span>`).join('') : "<span class='rnone'>none recorded</span>"}</div>`
      + (steps ? `<p class='rlab rphead'><span>In the order recorded</span>` + (!can ? '' : rp
          ? `<span class='rpctl'><button type='button' data-rp='back' aria-label='Previous recorded step'${rp.i ? '' : ' disabled'}>&#9664;</button><button type='button' data-rp='fwd' aria-label='Next recorded step'${rp.i < R.order.length - 1 ? '' : ' disabled'}>&#9654;</button><button type='button' data-rp='end'>End replay</button></span>`
          : `<span class='rpctl'><button type='button' data-rp='start'>&#9654; ${T('Replay my thinking')}</button></span>`) + `</p><ol class='rorder'>${steps}${R.order.length > 14 ? `<li class='ro-more'>+${R.order.length - 14} more</li>` : ''}</ol>` : '')
      + (d.depth ? `<p class='dline'><b>Longest line recorded:</b> ${esc(d.depth)}</p>` : '')
      + `<p class='rfoot'>Only what was recorded. What isn't here may still have been in ${T('your')} head.</p>`;
    think.querySelectorAll('[data-rp]').forEach(b => b.onclick = () => { const a = b.dataset.rp;
      if (a === 'start') rpStart(); else if (a === 'end') { rpStop(); render(); } else { st.rp.auto = false; rpShow(st.rp.i + (a === 'fwd' ? 1 : -1)); } });
    think.querySelectorAll('.rchip').forEach(b => b.onclick = () => { st.sel = st.sel === b.dataset.uci ? null : b.dataset.uci; st.v = null; render(); });
    let e = '';
    const sameAsBest = d.engine[0] && d.engine[0].line[0] && d.played_line[0] && d.engine[0].line[0].uci === d.played_line[0].uci;
    const actual = D.sans[st.pos + 1], expect = d.played_line[1];
    if (d.played_line.length && !sameAsBest) e += `<button type='button' class='eline' data-line='played'><b>${T('After your move, the engine expects:')} ${esc(d.played_line.map(s => s.san).slice(0, 5).join(' '))}</b><small>${pctx(d.wp_after)} · a variation, not the game · step through it</small></button>`;
    if (actual) e += `<p class='cl-line'>In the game: <b>${esc(actual)}</b>${expect && expect.san.replace(/\\s/g, '') !== actual.replace(/\\s/g, '') ? ` (the engine expected ${esc(expect.san)})` : expect ? ', the reply the engine expected' : ''}.</p>`;
    d.engine.forEach((c, i) => { if (c.line.length) e += `<button type='button' class='eline' data-line='${i}'><b>${i ? '' : "Engine's first choice: "}${esc(c.line.map(s => s.san).slice(0, 5).join(' '))}</b><small>${c.wp != null ? pctx(c.wp) : ''} · step through it</small></button>`; });
    if (d.threat_san) e += `<p class='cl-line threat'>${T('Their threat before your move:')} <b>${esc(d.threat_san)}</b></p>`;
    if (d.reply && d.reply.san) e += `<p class='cl-line why'>${T('Their strongest reply to your move (engine):')} <b>${esc(d.reply.san)}</b>${d.reply.recorded ? T(' (in your recorded thinking)') : ''}</p>`;
    eng.innerHTML = e || "<p class='cl-line'>No engine lines saved for this move.</p>";
    eng.querySelectorAll('.eline').forEach(b => b.onclick = () => {
      const line = b.dataset.line === 'played' ? d.played_line : d.engine[+b.dataset.line].line;
      st.v = { pos: st.pos, line, i: 0 }; render(); });
  }
  function compare(d) {
    const box = document.querySelector('.c-cmp'), rows = d.cmp || [];
    if (!rows.length) { box.innerHTML = "<p class='cl-line'>No engine comparison saved for this move.</p>"; return; }
    const top = Math.round(d.wp_before * 100), HOW = { arrow: 'arrow', said: 'said', hover: 'piece held over it' };
    const TIER = { strong: 'strong', reasonable: 'reasonable', costly: 'costly' };
    box.innerHTML = `<div class='cmp'>` + rows.map((r, i) => { const gap = Math.max(0, top - Math.round(r.wp * 100));
      const tags = (r.played ? `<span class='tg played'>${T('you played')}</span>` : '') + (r.first ? `<span class='tg'>engine's first choice</span>` : '')
        + (r.how.length ? `<span class='tg rec'>recorded: ${r.how.map(x => HOW[x] || x).join(' + ')}</span>` : `<span class='tg none'>not recorded</span>`);
      return `<button type='button' class='cmpr ${r.tier}${r.played ? ' played' : ''}${st.sel === r.uci ? ' on' : ''}' data-i='${i}' aria-pressed='${st.sel === r.uci}'>`
        + `<span class='cm'><b>${esc(r.san)}</b>${tags}</span>`
        + `<span class='cbar' aria-hidden='true'><i style='width:${Math.max(1, r.wp * 100)}%'></i><u style='left:${d.wp_before * 100}%'></u></span>`
        + `<span class='cv'>${pctx(r.wp)}</span><span class='cd'>${gap ? '−' + gap + (gap === 1 ? ' pt' : ' pts') : (r.first ? 'best' : 'equal')} · ${TIER[r.tier]}</span></button>`; }).join('') + '</div>'
      + (d.held ? `<p class='cmpnote'>${d.held} more move${d.held === 1 ? '' : 's'} where a piece was only held over a square (each losing 15 points or more) ${d.held === 1 ? 'is' : 'are'} left out.</p>` : '')
      + `<div class='cmpd' hidden></div><p class='cmpnote'>Strong means within 5 points of the engine's first choice: the engine can't reliably tell such moves apart. Select a move to see it on the board.</p>`;
    const det = box.querySelector('.cmpd');
    const show = (r) => { det.hidden = false; const rest = r.line.slice(1, 6).map(x => x.san).join(' '), actual = D.sans[st.pos + 1];
      det.innerHTML = `<p><b>${esc(r.san)}</b>: ` + (r.played
        ? (rest ? `after it the engine expects ${esc(rest)}.` : 'no engine line saved after it.') + (actual ? ` In the game: ${esc(actual)}.` : '')
        : (rest ? `the engine's line continues ${esc(rest)}.` : 'scored by the engine, with no line saved.')) + '</p>'
        + (r.line.length ? `<button type='button' class='playline'>&#9654; Play it out on the board</button>` : '');
      const pl = det.querySelector('.playline'); if (pl) pl.onclick = () => { st.v = { pos: st.pos, line: r.line, i: 0 }; render(); }; };
    box.querySelectorAll('.cmpr').forEach(b => b.onclick = () => { const r = rows[+b.dataset.i];
      st.sel = st.sel === r.uci ? null : r.uci; st.v = null; render(); });
    const on = rows.find(r => r.uci === st.sel); if (on) show(on);
  }
  // the numbers behind the game's insight: each opens what it counts, with the moves it counts
  const chipsFor = (ps) => ps.map(p => `<button type='button' class='mchip' data-pos='${p}' data-cats='cand,idea,best,reply'><b>${esc(D.dec[p].label)}</b><small>${esc(D.dec[p].cls.label)}</small></button>`).join('');
  document.querySelectorAll('.im').forEach(b => b.onclick = () => { const ex = document.querySelector('.ins-explain'), m = D.ins.metrics[+b.dataset.m], was = b.getAttribute('aria-expanded') === 'true';
    document.querySelectorAll('.im').forEach(x => x.setAttribute('aria-expanded', 'false'));
    ex.hidden = was; if (was) return; b.setAttribute('aria-expanded', 'true');
    ex.innerHTML = `<p>${esc(m.explain)}</p>` + (m.pos.length ? `<div class='chips'>${chipsFor(m.pos)}</div>` : ''); });
  document.querySelectorAll('button.alsob').forEach(b => { let n = -1; b.onclick = () => { const ps = D.ins.also[+b.dataset.also]; if (!ps.length) return; n = (n + 1) % ps.length; go(ps[n], 'cand,idea,best,reply'); }; });
  // ---- the Thinking Timeline: the whole game on one line, one layer at a time, with a marker where something happened
  const TLS = document.getElementById('tl'), decs = Object.keys(D.dec).map(Number).sort((a, b) => a - b), NPOS = D.fens.length - 1;
  const TONE_C = { good: '#2f9e44', select: '#e8a400', bad: '#e03131', opp: '#9c36b5', none: '#868e96' };
  const EVENT = ['rejected', 'found_only', 'threat_seen', 'resource', 'not_recorded', 'unknown', 'threat_met', 'time', 'costly'];
  const TLKEY = { wp: T('Your win chance (engine estimate), move by move. The dashed line is 50%.'), time: T('Seconds you spent on each reviewed move.'),
    cands: T('How many candidates you recorded at each move. Green: one of them was strong. A ring on the line: none recorded.'),
    threats: 'Their real threats. Filled: recorded and dealt with. Ring: dealt with by the move, not recorded. Diamond: not dealt with.',
    crit: 'Positions where only one move held. Green: the move played held. Red: it was costly.',
    styles: T('How each placed decision was made, in order: one lane per approach, joined to show where it changed. A square with a red edge was a costly move. A description, not a ranking: no approach is better. Moves with too little recorded are left out.'),
    cover: T('Where your thinking was recorded. Filled: a candidate or an idea of theirs. Outline: nothing recorded (not the same as no thinking).') };
  st.layer = 'wp';
  const mark = (tone, x, y, r) => tone === 'select' ? `<path d="M${x} ${y - r}L${x + r} ${y + r * .8}L${x - r} ${y + r * .8}Z" fill="${TONE_C.select}"/>`
    : tone === 'opp' ? `<path d="M${x} ${y - r}L${x + r} ${y}L${x} ${y + r}L${x - r} ${y}Z" fill="${TONE_C.opp}"/>`
    : tone === 'bad' ? `<rect x="${x - r * .8}" y="${y - r * .8}" width="${r * 1.6}" height="${r * 1.6}" rx="1.5" fill="${TONE_C.bad}"/>`
    : tone === 'none' ? `<circle cx="${x}" cy="${y}" r="${r * .8}" fill="none" stroke="${TONE_C.none}" stroke-width="2"/>`
    : `<circle cx="${x}" cy="${y}" r="${r * .85}" fill="${TONE_C.good}"/>`;
  function timeline() {
    const W = Math.max(260, Math.round(TLS.parentElement.clientWidth)), H = 104, L = 8, Rr = 8, top = 24, bot = 96;
    TLS.setAttribute('viewBox', `0 0 ${W} ${H}`); TLS.style.height = H + 'px';
    const X = (p) => L + (W - L - Rr) * (NPOS ? p / NPOS : 0), bw = Math.max(2, Math.min(9, (W - L - Rr) / Math.max(1, NPOS) * 1.5));
    let g = `<line x1="${L}" y1="${bot}" x2="${W - Rr}" y2="${bot}" stroke="currentColor" opacity=".25"/>`;
    const tip = (d, extra) => `<title>${esc(d.label)}: ${esc(d.cls.label)}${extra ? ' · ' + esc(extra) : ''}</title>`;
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
      const lane = { met: top + 12, quiet: (top + bot) / 2, open: bot - 12 };
      for (const k in lane) g += `<line x1="${L}" y1="${lane[k]}" x2="${W - Rr}" y2="${lane[k]}" stroke="currentColor" opacity=".1"/>`;
      for (const p of decs) { const d = D.dec[p], q = d.tl.q3; if (!q) continue; const x = X(p), y = lane[q];
        g += `<g>${tip(d, q === 'met' ? 'threat recorded and dealt with' : q === 'quiet' ? 'threat dealt with, not recorded' : 'threat not dealt with')}`
          + (q === 'met' ? `<circle cx="${x}" cy="${y}" r="4.5" fill="${TONE_C.good}"/>` : q === 'quiet' ? `<circle cx="${x}" cy="${y}" r="3.8" fill="none" stroke="${TONE_C.good}" stroke-width="2"/>` : mark('opp', x, y, 5.5)) + '</g>'; }
    } else if (st.layer === 'crit') {
      for (const p of decs) { const d = D.dec[p]; if (!d.tl.crit) continue;
        g += `<g>${tip(d, d.costly ? 'only one move held; the move played was costly' : 'only one move held, and it was played')}<line x1="${X(p)}" y1="${top + 14}" x2="${X(p)}" y2="${bot}" stroke="${d.costly ? TONE_C.bad : TONE_C.good}" stroke-width="2"/>${mark(d.costly ? 'bad' : 'good', X(p), top + 10, 5.5)}</g>`; }
    } else if (st.layer === 'styles' && D.styles) {
      const ks = Object.keys(D.styles), Y = {}; ks.forEach((k, i) => { Y[k] = top + 10 + (bot - top - 16) * i / (ks.length - 1);
        g += `<line x1="${L}" y1="${Y[k]}" x2="${W - Rr}" y2="${Y[k]}" stroke="currentColor" opacity=".1"/><text x="${L}" y="${Y[k] - 3}" font-size="9.5" fill="currentColor" opacity=".65">${esc(D.styles[k][0])}</text>`; });
      const placed = decs.filter(p => D.dec[p].tl.st);
      g += `<polyline fill="none" stroke="currentColor" opacity=".3" stroke-width="1" points="${placed.map(p => X(p).toFixed(1) + ',' + Y[D.dec[p].tl.st].toFixed(1)).join(' ')}"/>`;
      for (const p of placed) { const d = D.dec[p], k = d.tl.st, x = X(p), y = Y[k], col = D.styles[k][1];
        g += `<g>${tip(d, D.styles[k][0] + (d.costly ? ', costly move' : ''))}` + (d.costly ? `<rect x="${x - 4.5}" y="${y - 4.5}" width="9" height="9" fill="${col}" stroke="#e03131" stroke-width="2"/>` : `<circle cx="${x}" cy="${y}" r="4.2" fill="${col}"/>`) + '</g>'; }
    } else {
      for (const p of decs) { const d = D.dec[p], y = (top + bot) / 2 - 9;
        g += `<rect x="${X(p) - bw / 2}" y="${y}" width="${bw}" height="18" rx="2" fill="${d.tl.ev ? '#e8590c' : 'none'}" stroke="${d.tl.ev ? 'none' : TONE_C.none}" stroke-width="1.2">${tip(d, d.tl.ev ? 'thinking recorded' : 'nothing recorded')}</rect>`; }
    }
    // what happened where: one marker per decision that is more than routine (shape and colour both say which kind)
    for (const p of decs) { const d = D.dec[p]; if (!EVENT.includes(d.cls.key) || (d.cls.key === 'time' && !d.costly)) continue;
      g += `<g class="tlev">${tip(d)}${mark(d.cls.tone, X(p), 11, 6)}</g>`; }
    g += `<line id="tlcur" x1="0" y1="2" x2="0" y2="${bot}" stroke="#e8590c" stroke-width="2"/><circle id="tldot" cx="0" cy="${bot}" r="4" fill="#e8590c"/>`;
    TLS.innerHTML = g; TLS._X = X;
    document.querySelector('.tlkey').textContent = TLKEY[st.layer] + ' Gaps are moves the review did not cover (opening theory, forced moves).';
    document.querySelector('.tlend').textContent = 'move ' + Math.ceil(NPOS / 2);
    document.querySelectorAll('[data-layer]').forEach(b => { b.classList.toggle('on', b.dataset.layer === st.layer); b.setAttribute('aria-pressed', b.dataset.layer === st.layer); });
    tlcursor();
  }
  function tlcursor() { if (!TLS._X) return; const x = TLS._X(st.v ? st.v.pos : st.pos);
    for (const id of ['tlcur', 'tldot']) { const e = document.getElementById(id); if (e) { e.setAttribute(id === 'tlcur' ? 'x1' : 'cx', x); if (id === 'tlcur') e.setAttribute('x2', x); } }
    document.querySelector('.tlnow').textContent = st.pos ? D.sans[st.pos - 1] : ''; }
  TLS.addEventListener('click', (e) => { const r = TLS.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * TLS.viewBox.baseVal.width; if (!decs.length) return;
    let best = decs[0]; for (const p of decs) if (Math.abs(TLS._X(p) - x) < Math.abs(TLS._X(best) - x)) best = p; go(best); });
  document.querySelectorAll('[data-layer]').forEach(b => b.onclick = () => { st.layer = b.dataset.layer; timeline(); });
  let tlw = 0; new ResizeObserver(() => { const w = TLS.parentElement.clientWidth; if (Math.abs(w - tlw) > 4) { tlw = w; timeline(); } }).observe(TLS.parentElement);
  // a bar in parts (Thinking Report): each part lists its decisions
  document.querySelectorAll('.segb').forEach(b => b.onclick = () => { const wrap = b.closest('.segwrap'), out = wrap.querySelector('.segout'), was = b.getAttribute('aria-expanded') === 'true';
    wrap.querySelectorAll('.segb').forEach(x => x.setAttribute('aria-expanded', 'false')); out.hidden = was; if (was) return; b.setAttribute('aria-expanded', 'true');
    const ps = b.dataset.seg.split(',').map(Number).filter(p => D.dec[p]);
    out.innerHTML = `<p>${esc(b.dataset.label)}: ${ps.length} decision${ps.length === 1 ? '' : 's'}.</p><div class='chips'>${chipsFor(ps)}</div>`; });
  function go(p, cats) {
    rpStop(); st.v = null; st.sel = null; st.pos = Math.max(0, Math.min(D.fens.length - 1, p));
    if (cats) { const on = cats.split(','); D.cats.forEach(c => st.cats[c.key] = on.includes(c.key));
      document.querySelectorAll('[data-cat]').forEach(i => i.checked = st.cats[i.dataset.cat]); presets(); }
    history.replaceState(null, '', '#pos-' + st.pos); render();
  }
  function step(k) {
    // during a replay the board's own arrows (and the keyboard's) step through what was recorded; past either end leaves it
    if (st.rp) { const n = st.rp.i + k; if (n < 0 || n >= D.dec[st.rp.pos].rec.order.length) { rpStop(); render(); return; } st.rp.auto = false; rpShow(n); return; }
    if (st.v) { const n = st.v.i + k; if (n < 0) { st.v = null; render(); return; } st.v.i = Math.min(st.v.line.length - 1, n); render(); return; }
    go(st.pos + k);
  }
  document.querySelector('.vback').onclick = () => { st.v = null; rpStop(); render(); };
  document.querySelectorAll('[data-go]').forEach(b => b.onclick = () => {
    const g = b.dataset.go;
    if (g === 'flip') { st.flip = !st.flip; render(); } else if (g === 'prev') step(-1); else if (g === 'next') step(1);
    else if (g === 'first') go(0); else go(D.fens.length - 1); });
  const PRE = { recorded: ['cand', 'idea'], compare: ['cand', 'idea', 'best', 'reply'], engine: ['best', 'reply', 'threat'] };
  function presets() { const on = D.cats.filter(c => st.cats[c.key]).map(c => c.key).sort().join();
    document.querySelectorAll('[data-preset]').forEach(b => { const hit = PRE[b.dataset.preset].slice().sort().join() === on;
      b.classList.toggle('on', hit); b.setAttribute('aria-pressed', hit); }); }
  document.querySelectorAll('[data-preset]').forEach(b => b.onclick = () => { D.cats.forEach(c => st.cats[c.key] = PRE[b.dataset.preset].includes(c.key));
    document.querySelectorAll('[data-cat]').forEach(i => i.checked = st.cats[i.dataset.cat]); presets(); render(); });
  presets();
  document.querySelectorAll('.reviewnav a').forEach(a => a.addEventListener('click', () => document.querySelectorAll('.reviewnav a').forEach(x => x.classList.toggle('active', x === a))));
  document.querySelectorAll('[data-cat]').forEach(i => i.onchange = () => { st.cats[i.dataset.cat] = i.checked; presets(); render(); });
  document.querySelector('[data-all]').onchange = (e) => { st.all = e.target.checked; render(); };
  document.addEventListener('click', (e) => { const b = e.target.closest('[data-pos]'); if (!b) return;
    go(+b.dataset.pos, b.dataset.cats);
    if (matchMedia('(max-width:860px)').matches) document.querySelector('.boardcol').scrollIntoView({ block: 'start', behavior: 'smooth' }); });
  document.addEventListener('keydown', (e) => { if (/input|textarea|select/i.test(document.activeElement.tagName)) return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); } else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
    else if (e.key === 'Escape' && (st.v || st.rp)) { st.v = null; rpStop(); render(); } });
  let sx = null;  // a horizontal swipe on the board steps through the game (the buttons do the same)
  svg.addEventListener('touchstart', (e) => { sx = e.touches[0].clientX; }, { passive: true });
  svg.addEventListener('touchend', (e) => { if (sx == null) return; const dx = e.changedTouches[0].clientX - sx; sx = null;
    if (Math.abs(dx) > 40) step(dx < 0 ? 1 : -1); });
  // the move list
  const ml = document.querySelector('.c-moves'), list = document.createElement('div'); list.className = 'movelist';
  const crit = new Set(D.moments.filter(m => !m.costly).map(m => m.pos + 1));
  D.sans.forEach((s, i) => { if (i % 2 === 0) { const no = document.createElement('span'); no.className = 'no'; no.textContent = (i / 2 + 1) + '.'; list.append(no); }
    const b = document.createElement('button'); b.type = 'button'; b.dataset.pos = i + 1; b.textContent = s.replace(/^\\d+\\.+/, '');
    const d = D.dec[i]; if (d && d.costly) b.classList.add('costly'); if (crit.has(i + 1)) b.classList.add('crit');
    if (d && d.badge && d.badge !== 'routine') { const k = D.kinds[d.badge]; const t = document.createElement('span');
      t.className = 'tbadge sm ' + k[3]; t.textContent = k[0]; t.setAttribute('role', 'img'); t.setAttribute('aria-label', k[1]); t.title = k[1];
      b.append(t); b.dataset.kind = d.badge; }
    list.append(b); });
  ml.append(list);
  // the summary strip: each badge count steps through its moves on the board
  document.querySelectorAll('.tsb').forEach((btn) => { let n = -1; btn.addEventListener('click', (e) => { e.stopPropagation();
    const at = Object.keys(D.dec).map(Number).filter(p => D.dec[p].badge === btn.dataset.kind).sort((a, b) => a - b);
    if (!at.length) return; n = (n + 1) % at.length; go(at[n]);
    document.querySelectorAll('.tsb').forEach(x => x.classList.toggle('on', x === btn));
    document.getElementById('workspace').scrollIntoView({ behavior: 'smooth', block: 'start' }); }); });
  // the game chart: a click opens the nearest move
  const chart = document.querySelector('.chartbox svg.timeline');
  if (chart) chart.addEventListener('click', (e) => {
    const pts = JSON.parse(chart.nextElementSibling.textContent);
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(chart.getScreenCTM().inverse());
    let best = pts[0]; for (const q of pts) if (Math.abs(q.x - p.x) < Math.abs(best.x - p.x)) best = q;
    const i = D.sans.findIndex(s => s.replace(/\\s/g, '') === best.label.replace(/\\s/g, '')); if (i >= 0) { go(i); document.getElementById('workspace').scrollIntoView({ behavior: 'smooth' }); } });
  const m = /^#pos-(\\d+)$/.exec(location.hash);
  st.pos = m ? +m[1] : D.start; render();
})();
"""
