"""What the single-game review works out for itself, from the gap report and the engine analysis: nothing here asks
an engine or a model anything.

  rows()      the candidates of one decision side by side: the engine's, the ones recorded, and the move played,
              each with its win chance, how far it is from the best, and how it was recorded
  classify()  one decision in three answers (what happened, what the recording shows, what to try), with the one
              class that says most about it
  moments()   the decisions worth opening first: chosen for what they teach, not for the size of the loss
  insight()   the one finding about the whole game the evidence supports best, with three counts behind it

What counts as a strong alternative. A candidate is STRONG when its win chance is within the report's margin of the
best move's (thresholds["margin"], 5 points by default: at this search size the engine cannot reliably tell such
moves apart, and a player gains nothing by preferring one). It is COSTLY when it gives up at least the costly-move
threshold (thresholds["mistake"]). Anything between the two is REASONABLE; with the default thresholds the two meet,
so every candidate is one or the other. The engine's first choice is marked as such, apart from being strong: a
recorded move that is strong counts as a strong candidate found whether or not it is the engine's first choice.

Evidence is kept apart from thought throughout: "not in your recorded thinking" never means "not seen", and a costly
move with nothing recorded at it gets no diagnosis.
"""

from __future__ import annotations

from .coach import FOCUS, ratio
from .fmt import pct, pts
from . import gaps

HOVER_NOISE = 0.15  # a piece only held over a square, on a move losing this much, is not shown as a candidate
LOW_CLOCK = 0.15    # "the clock ran low": under this share of the starting time (and never less than a minute)
WINNING = 0.80      # a position this good that was not won is "an advantage that slipped"


def tier(loss: float, t: dict) -> str:
    margin, mistake = t.get("margin", 0.05), t.get("mistake", 0.05)
    if loss >= mistake:
        return "costly"
    return "strong" if loss <= margin else "reasonable"


def _how(d: dict) -> list[str]:
    how = [h for h in (d.get("how") or "").split("+") if h]
    return how or ["hover"]  # in the recording with no arrow and no words: a piece held over the square


def rows(m: dict, rec: dict, t: dict) -> dict:
    """{"rows": [...], "held": n}: every candidate of this decision with a win chance, strongest first.
    held: pieces held over a square on clearly losing moves, left out of the rows (counted, not hidden)."""
    best_wp = m.get("wp_before") or 0
    drawn = {d["move_uci"]: d for d in m.get("drawn_candidates") or [] if d.get("legal") and d.get("move_uci")}
    played = rec.get("move_uci") or next((u for u, d in drawn.items() if d.get("played")), None)
    out, seen, held = [], set(), 0
    cands = rec.get("candidates") or []

    def add(san, uci, wp, line, first=False):
        d = drawn.get(uci)
        loss = round(max(0.0, best_wp - wp), 3)
        out.append({"san": san, "uci": uci, "wp": wp, "diff": loss, "tier": tier(loss, t), "first": first,
                    "played": uci == played, "how": _how(d) if d else [], "line_san": line})
        seen.add(uci)

    for i, c in enumerate(cands):
        add(c["move_san"], c["move_uci"], c["wp"], c.get("line_san") or c["move_san"], first=i == 0)
    if played and played not in seen and m.get("wp_after") is not None:
        add(m["move_san"], played, m["wp_after"], rec.get("played_line_san") or m["move_san"])
    for uci, d in drawn.items():
        if uci in seen or d.get("wp") is None:
            continue
        if _how(d) == ["hover"] and best_wp - d["wp"] >= HOVER_NOISE:
            held += 1
            continue
        add(d["move_san"], uci, d["wp"], d["move_san"])
    for r in out:
        if r["played"]:  # the played move's line is what the engine expects after it, whichever list it came from
            r["line_san"] = rec.get("played_line_san") or r["line_san"]
    out.sort(key=lambda r: (-r["wp"], not r["first"]))
    # At most seven rows: the move played and every recorded move stay; the engine's unrecorded extras go first.
    keep = out[:7]
    for r in out[7:]:
        if r["played"] or (r["how"] and r["how"] != ["hover"]):
            drop = next((x for x in reversed(keep) if not x["played"] and not x["first"] and not x["how"]), None)                 or next((x for x in reversed(keep) if not x["played"] and not x["first"] and x["how"] == ["hover"]), None)
            if drop is not None:
                keep.remove(drop)
                keep.append(r)
    keep.sort(key=lambda r: (-r["wp"], not r["first"]))
    return {"rows": keep, "held": held}


# key: (label, tone). Tones: good, select (a choice between candidates), bad, opp, none (no evidence either way).
CLASSES = {
    "found_only": ("Strong idea found", "good"),
    "found": ("Strong idea found", "good"),
    "threat_met": ("Threat recorded and addressed", "good"),
    "threat_handled": ("Threat addressed without explicit recording", "good"),
    "limited": ("Strong decision with limited recorded evidence", "none"),
    "rejected": ("Strong candidate rejected", "select"),
    "threat_seen": ("Threat recognized but not adequately addressed", "opp"),
    "resource": ("Opponent resource not recorded", "opp"),
    "not_recorded": ("Important candidate not recorded", "bad"),
    "costly": ("Costly decision", "bad"),
    "time": ("Played in time trouble", "none"),
    "unknown": ("Insufficient evidence", "none"),
    "routine": ("Routine decision", "none"),
}


def _evidence(m: dict) -> bool:
    """Is there recorded thinking about MOVES here: a candidate, or an idea for the opponent? A circled square or a
    piece picked up shows attention, but nothing a diagnosis of the choice could rest on."""
    return bool(any(d.get("legal") for d in m.get("drawn_candidates") or []) or m.get("drawn_opponent_ideas"))


def _list(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def classify(m: dict, rec: dict, t: dict, label: str, crit: dict | None = None, next_san: str | None = None,
             table: dict | None = None) -> dict:
    """{"key", "label", "tone", "what", "evidence", "improve", "also": [labels]} for one reviewed move.
    next_san: the move the opponent actually played next (the engine's expected reply is often a different one)."""
    table = table or rows(m, rec, t)
    rws = table["rows"]
    loss, costly = m.get("wp_loss") or 0, bool(m.get("mistake"))
    tt = t.get("time_trouble", 30)
    clock = m.get("clock_before")
    in_tt = clock is not None and clock < tt
    ev = _evidence(m)
    q3, q4 = m.get("q3") or {}, m.get("q4") or {}
    reply = m.get("reply") or {}
    recorded = [r for r in rws if r["how"]]
    strong_passed = [r for r in recorded if r["tier"] == "strong" and not r["played"]]
    first = next((r for r in rws if r["first"]), None)
    real = q3.get("status") in ("spotted", "handled", "not_drawn")
    held = real and (q3["status"] == "handled" or not costly)
    crit_ok = bool(crit and crit.get("critical") and not crit.get("obvious"))

    keys = []
    if costly:
        if in_tt:
            keys.append("time")
        if not ev:
            keys.append("unknown")
        if strong_passed and ev:
            keys.append("rejected")
        if q3.get("status") == "spotted" and not held:
            keys.append("threat_seen")
        if ev and reply.get("san") and not reply.get("recorded") and (m.get("gap") == "opponent_idea" or strong_passed):
            keys.append("resource")
        if ev and not strong_passed and not q4.get("found"):
            keys.append("not_recorded")
        if not keys:
            keys.append("costly")
    else:
        if crit_ok and loss < 0.02:
            keys.append("found_only" if ev else "limited")
        if q3.get("status") == "spotted" and held:
            keys.append("threat_met")
        if q4.get("found") and ev and "found_only" not in keys:
            keys.append("found")
        if q3.get("status") == "handled":
            keys.append("threat_handled")
        if not keys:
            keys.append("routine")
    key = keys[0]

    went = f"{pct(m['wp_before'])} → {pct(m['wp_after'])}"
    # what happened
    if costly:
        what = f"{label} cost {pts(loss)} of win chance ({went})."
        if reply.get("san"):
            actual = (next_san or "").split(".")[-1].strip()
            what += (f" The engine's answer to it is {reply['san']}"
                     + (f"; in the game they played {actual}." if actual and actual != reply["san"] else ", which they played."
                        if actual else "."))
    elif key in ("found_only", "limited"):
        what = f"Only one move held here, {(crit or {}).get('best') or m['move_san']}, and you played it ({went})."
    else:
        what = f"{label} held your position ({went})."
        if real and held:
            what += f" Their threat was {q3['threat_san']}, and your move dealt with it."

    # what the recorded evidence shows
    def show(r):
        return f"{r['san']} ({pct(r['wp'])}" + (", played" if r["played"] else "") + ")"

    if not ev:
        evidence = "No candidate move or idea of theirs was recorded at this move, so the review can't say what you considered."
        if m.get("time_spent_pgn") is not None and clock is not None:
            evidence += f" It took {m['time_spent_pgn']:.0f} s, with {clock:.0f} s on your clock."
    else:
        parts = []
        if recorded:
            parts.append(f"You recorded {_list([show(r) for r in recorded[:4]])}.")
        elif m.get("drawn_candidates"):
            parts.append("The arrows and words at this move don't resolve to a move the review could score.")
        else:
            parts.append("No candidate move is in your recorded thinking here.")
        if strong_passed and costly and first:
            r = strong_passed[0]
            parts.append(f"{r['san']} is the engine's first choice." if r["first"] else
                         f"{r['san']} was about as strong as the engine's first choice, {first['san']} ({pct(r['wp'])} against {pct(first['wp'])}).")
        elif costly and first and not first["how"] and not strong_passed:
            parts.append(f"No strong move is among them: the engine's first choice was {first['san']} ({pct(first['wp'])}).")
        if costly and reply.get("san"):
            parts.append(f"Their reply {reply['san']} is in your recorded thinking." if reply.get("recorded") else
                         f"Their reply {reply['san']} isn't in your recorded thinking (you may still have seen it).")
        elif real and not costly:
            parts.append(f"Their threat {q3['threat_san']} is in your recorded thinking." if q3["status"] == "spotted" else
                         f"Their threat {q3['threat_san']} isn't in your recorded thinking: the review can't tell whether you saw it "
                         "or the move happened to cover it.")
        # (as moves only: "Rf7 (arrow+said)" is Rf7, and an arrow that is no legal move, "d8-g5", is left out)
        ideas = [x.split(" (")[0] for x in m.get("drawn_opponent_ideas") or [] if "-" not in x.split(" (")[0] or x.startswith("O-O")]
        if ideas and len(parts) < 3:
            parts.append(f"You noted for them: {', '.join(ideas[:3])}.")
        evidence = " ".join(parts)

    # what to try
    improve = {
        "time": FOCUS["clock"][1],
        "unknown": "No diagnosis without evidence. An arrow for each move you weigh here would let the review compare them.",
        "rejected": ("Finding candidates wasn't the difficulty here: choosing between them was. Before you choose, take each "
                     "candidate one move further and ask what their strongest reply is"
                     + (f" (here, {reply['san']})." if reply.get("san") and not reply.get("recorded") else ".")),
        "threat_seen": "You had their idea. Before playing, check that the move you chose really stops it.",
        "resource": "Before committing, name their most forcing reply to the move you are about to play.",
        "not_recorded": FOCUS["widen"][1],
        "costly": FOCUS["test_reply"][1],
        "found_only": "Worth keeping: you found the one move that held, with your thinking on the board.",
        "found": "Worth keeping: a strong move was among your candidates, and you played a strong move.",
        "threat_met": "Worth keeping: you named their threat, then played a move that dealt with it.",
        "threat_handled": "Naming their threat before you move would turn this from a result into a habit you can rely on.",
        "limited": "A strong decision. Recording a candidate or two here would show how you found it.",
        "routine": "",
    }[key]
    return {"key": key, "label": CLASSES[key][0], "tone": CLASSES[key][1], "what": what, "evidence": evidence,
            "improve": improve, "also": [CLASSES[k][0] for k in keys[1:3] if CLASSES[k][0] != CLASSES[key][0]], "keys": keys}


BASE = {"rejected": 6, "threat_seen": 5, "found_only": 4.5, "resource": 4, "not_recorded": 3.5, "threat_met": 3, "costly": 2.5,
        "limited": 2, "unknown": 1.5, "found": 1, "time": 1, "threat_handled": 0.5, "routine": 0}
POSITIVE = ("found_only", "found", "threat_met", "limited")


def richness(m: dict) -> float:
    """How much there is to look at: scoreable candidates, their ideas, and words (capped: more is not better)."""
    cands = sum(1 for d in m.get("drawn_candidates") or [] if d.get("legal") and d.get("how"))
    said = any("said" in (d.get("how") or "") for d in m.get("drawn_candidates") or [])
    return min(3.0, 0.6 * cands + 0.4 * len(m.get("drawn_opponent_ideas") or []) + (0.6 if said else 0))


def score(m: dict, rec: dict, cls: dict) -> float:
    """What a decision is worth as a lesson. The class comes first, then how much thinking there is to learn from,
    then the size of the swing; a strong decision in a sharp position (the best move well clear of the next) counts
    for more than one where anything worked."""
    s = BASE[cls["key"]] + richness(m) + min(3.0, 10 * (m.get("wp_loss") or 0))
    if cls["key"] in POSITIVE:
        wps = sorted((c["wp"] for c in rec.get("candidates") or []), reverse=True)
        if len(wps) == 1 or (len(wps) > 1 and wps[0] - wps[1] >= 0.05):
            s += 1.5
        s += min(1.0, (m.get("time_spent_pgn") or 0) / 60)
    return round(s, 2)


def moments(report: dict, analysis: dict, classes: dict[int, dict], n: int = 4) -> list[dict]:
    """[{"ply", "key", "label", "tone", "score", "first"}], in game order; first marks the one the page opens on.
    The strongest lessons, with one decision that went well among them whenever the game has one."""
    recs = {r["ply"]: r for r in analysis.get("moves", []) if r.get("ply") is not None}
    scored = []
    for m in report["moves"]:
        c = classes.get(m["ply"])
        if not c or c["key"] in ("routine", "threat_handled"):
            continue
        scored.append({"ply": m["ply"], "key": c["key"], "label": c["label"], "tone": c["tone"],
                       "score": score(m, recs.get(m["ply"]) or {}, c)})
    scored.sort(key=lambda x: -x["score"])
    chosen = [x for x in scored if x["key"] not in POSITIVE][: max(1, n - 1)]
    good = [x for x in scored if x["key"] in POSITIVE and x["score"] >= 3]
    chosen += good[: n - len(chosen)]
    chosen += [x for x in scored if x not in chosen][: n - len(chosen)]
    if chosen:
        top = max(chosen, key=lambda x: x["score"])
        for x in chosen:
            x["first"] = x is top
    return sorted(chosen, key=lambda x: x["ply"])


def _base_seconds(tc) -> float | None:
    try:
        return float(str(tc).split("+")[0])
    except (TypeError, ValueError):
        return None


def insight(report: dict, analysis: dict, classes: dict[int, dict]) -> dict:
    """{"key", "title", "body", "metrics": [{"value", "label", "explain", "plies"}] (three), "habit": (title, text),
    "also": [{"text", "plies"}]}: the finding with the most behind it leads; the others that hold are listed after."""
    g, s, t = report["game"], report["summary"], report.get("thresholds") or {}
    white = g["my_color"] == "white"
    moves = [m for m in report["moves"] if not m.get("skipped")]
    lab = lambda m: f"{m['move_number']}{'.' if white else '...'} {m['move_san']}"  # noqa: E731
    costly = [m for m in moves if m.get("mistake")]
    res = g.get("result")
    won = res in ("1-0", "0-1") and (res == "1-0") == white
    found = []  # (score, dict)

    def metric(value, label, explain, ms=()):
        return {"value": value, "label": label, "explain": explain, "plies": [m["ply"] for m in ms][:12]}

    # their threats: what was recorded, what the move did, what is unknown
    real = [m for m in moves if (m.get("q3") or {}).get("status") in ("spotted", "handled", "not_drawn")]
    met = [m for m in real if m["q3"]["status"] == "spotted" and not m.get("mistake")]
    quiet = [m for m in real if m["q3"]["status"] != "spotted" and (m["q3"]["status"] == "handled" or not m.get("mistake"))]
    open_ = [m for m in real if m not in met and m not in quiet]
    dealt = len(met) + len(quiet)
    m_threat = metric(ratio(dealt, len(real)), "threats your moves dealt with",
                      f"Of {len(real)} real threats (worth 10 points or more), your move dealt with {dealt}: {len(met)} "
                      f"with the threat in your recorded thinking, {len(quiet)} without. For those {len(quiet)} the review "
                      "can't tell whether you saw the threat or the move happened to cover it. Shown: the ones left open.", open_)

    # strong candidates: found, and then chosen or not
    with_c = [m for m in moves if any(d.get("legal") for d in m.get("drawn_candidates") or [])]
    strong = [m for m in with_c if (m.get("q4") or {}).get("found")]
    passed = [m for m in moves if "rejected" in (classes.get(m["ply"]) or {}).get("keys", [])
              and "time" not in classes[m["ply"]]["keys"]]
    m_strong = metric(ratio(len(strong), len(with_c)), "positions with a strong move among your candidates",
                      "Positions where you recorded at least one candidate, and one of them (or the move you played) was within "
                      "5 points of the engine's first choice. A strong alternative counts: it need not be the engine's exact move.",
                      [m for m in with_c if m not in strong])

    # the clock
    base = _base_seconds(g.get("time_control"))
    if base:
        low = max(60.0, LOW_CLOCK * base)
        timed = [m for m in moves if m.get("clock_before") is not None]
        early, late = [m for m in timed if m["clock_before"] >= low], [m for m in timed if m["clock_before"] < low]
        ce, cl = [m for m in early if m.get("mistake")], [m for m in late if m.get("mistake")]
        if len(early) >= 5 and len(late) >= 5 and len(cl) >= 2 and len(cl) / len(late) - len(ce) / len(early) >= 0.25:
            rec_l = [m for m in late if _evidence(m)]
            found.append((3 + 5 * (len(cl) / len(late) - len(ce) / len(early)) + len(cl) / max(1, len(costly)), {
                "key": "clock", "title": "Your decisions held until the clock ran low",
                "body": f"With more than {low:.0f} seconds left, {len(ce)} of your {len(early)} reviewed moves "
                        f"{'was' if len(ce) == 1 else 'were'} costly. Under {low:.0f} seconds, {len(cl)} of {len(late)} were.",
                "metrics": [metric(f"{len(ce)} of {len(early)}", f"costly with over {low:.0f} s left",
                                   f"Reviewed moves played with at least {low:.0f} s on your clock that gave up 5 points or more.", ce),
                            metric(f"{len(cl)} of {len(late)}", f"costly under {low:.0f} s",
                                   f"Reviewed moves played with less than {low:.0f} s on your clock that gave up 5 points or more. "
                                   "One game can't say whether this is a habit.", cl),
                            metric(f"{len(rec_l)} of {len(late)}", f"moves under {low:.0f} s with recorded thinking",
                                   "How many of those late moves have an arrow or words behind them. Fewer recordings means less "
                                   "evidence, not less thinking.", [m for m in late if m not in rec_l])],
                "habit": FOCUS["clock"], "plies": [m["ply"] for m in cl]}))

    # a strong candidate in hand, and a weaker move played
    if passed:
        lost = sum(m["wp_loss"] for m in passed)
        one = len(passed) == 1
        found.append((1 + 1.5 * len(passed) + 8 * lost, {
            "key": "selection",
            "title": (f"You had a strong move in hand at {lab(passed[0])}, and played a weaker one" if one
                      else "You found strong candidates, then chose weaker moves"),
            "body": ("The strong candidate is in your recorded thinking there. What went wrong was the choice between "
                     "candidates, not finding them." + (" This is one decision: it describes this game, not a habit." if one else "")),
            "metrics": [metric(f"{len(passed)} of {len(costly)}", "costly moves with a strong candidate recorded",
                               "Costly moves where a move within 5 points of the engine's first choice is in your recorded "
                               "thinking, and a different move was played.", passed),
                        m_strong,
                        metric(pts(lost), "of win chance given up on those moves",
                               "The win chance lost on the moves where a strong recorded candidate was passed over.", passed)],
            "habit": FOCUS["test_reply"], "plies": [m["ply"] for m in passed]}))

    # an advantage that slipped
    peak = max(moves, key=lambda m: m["wp_before"], default=None)
    after = [m for m in moves if peak and m["ply"] >= peak["ply"]]
    ca = [m for m in after if m.get("mistake")]
    if peak and peak["wp_before"] >= WINNING and not won and res in ("1-0", "0-1", "1/2-1/2") and len(after) >= 3:
        found.append((3 + 10 * (peak["wp_before"] - WINNING), {
            "key": "conversion", "title": "You built a winning position, and it slipped",
            "body": f"At {lab(peak)} the engine had you at {pct(peak['wp_before'])}. From there, {len(ca)} of your "
                    f"{len(after)} reviewed moves were costly.",
            "metrics": [metric(pct(peak["wp_before"]), f"your best position (move {peak['move_number']})",
                               "The engine's estimate of your win chance at its highest, before your move.", [peak]),
                        metric(f"{len(ca)} of {len(after)}", "costly moves from there on",
                               "Reviewed moves from your best position to the end that gave up 5 points or more.", ca),
                        m_threat],
            "habit": FOCUS["their_idea"], "plies": [m["ply"] for m in ca]}))

    # their idea not recorded, and it was the answer
    unrec = [m for m in costly if (classes.get(m["ply"]) or {}).get("key") == "resource"]
    if len(unrec) >= 2:
        found.append((1 + 1.5 * len(unrec) + 4 * sum(m["wp_loss"] for m in unrec), {
            "key": "resource", "title": "Their strongest reply wasn't in your recorded thinking when it mattered",
            "body": f"At {_list([lab(m) for m in unrec[:3]])} the reply that punished your move isn't among the ideas you "
                    "recorded for them. You may have seen it; the move you played didn't answer it.",
            "metrics": [metric(f"{len(unrec)} of {len(costly)}", "costly moves answered by an unrecorded reply",
                               "Costly moves where their best reply isn't in your arrows or words.", unrec), m_threat, m_strong],
            "habit": FOCUS["their_idea"], "plies": [m["ply"] for m in unrec]}))

    # the best move never among the candidates
    narrow = [m for m in costly if (classes.get(m["ply"]) or {}).get("key") == "not_recorded"]
    if len(narrow) >= 2:
        found.append((1 + 1.5 * len(narrow) + 4 * sum(m["wp_loss"] for m in narrow), {
            "key": "widen", "title": "The strong move wasn't among your recorded candidates when it mattered",
            "body": f"At {_list([lab(m) for m in narrow[:3]])} no move within 5 points of the engine's first choice is in "
                    "your recorded thinking.",
            "metrics": [metric(f"{len(narrow)} of {len(costly)}", "costly moves with no strong candidate recorded",
                               "Costly moves where you recorded something, and no strong move is in it.", narrow), m_strong, m_threat],
            "habit": FOCUS["widen"], "plies": [m["ply"] for m in narrow]}))

    # nothing recorded
    n_th, n_mv = s.get("moves_with_thoughts", 0), len(moves)
    if n_mv and n_th < 0.3 * n_mv:
        found.append((9 if not n_th else 6, {
            "key": "record", "title": "Too little was recorded to coach the thinking in this game",
            "body": f"{n_th} of your {n_mv} reviewed moves have an arrow or words behind them, so the review can say which "
                    "moves were costly but not why.",
            "metrics": [metric(f"{n_th} of {n_mv}", "moves with recorded thinking", "Reviewed moves with at least one arrow, circle or word.",
                               [m for m in moves if not _evidence(m)]),
                        metric(f"{len(costly)} of {n_mv}", "costly moves", "Reviewed moves that gave up 5 points or more.", costly),
                        m_threat],
            "habit": FOCUS["record"], "plies": [m["ply"] for m in costly]}))

    # what went well
    aware = [m for m in moves if m.get("drawn_opponent_ideas")]
    m_aware = metric(ratio(len(aware), len(with_c)) if with_c else "none this game", "positions where you noted an idea of theirs",
                     "Positions where you recorded a candidate and also drew or said a move for your opponent.", aware)
    if real and len(real) >= 5 and dealt / len(real) >= 0.75:
        found.append((2 + dealt / len(real) + (1.5 if not costly else 0), {
            "key": "threats", "title": "Your moves dealt with most of what your opponent threatened",
            "body": f"{dealt} of their {len(real)} real threats were dealt with by the move you played"
                    + (f"; {len(met)} of those {'is' if len(met) == 1 else 'are'} in your recorded thinking." if met else "."),
            "metrics": [m_threat, metric(f"{len(met)} of {len(real)}", "threats in your recorded thinking",
                                         "Real threats you drew or said before your move. Not recording one doesn't mean you missed it.", met),
                        m_strong],
            "habit": FOCUS["keep"], "plies": [m["ply"] for m in open_]}))
    if with_c and len(with_c) >= 8 and len(strong) / len(with_c) >= 0.75 and not costly:
        found.append((3.5, {
            "key": "candidates", "title": "A strong move was among your candidates almost every time",
            "body": f"In {len(strong)} of the {len(with_c)} positions where you recorded candidates, one of them was strong.",
            "metrics": [m_strong, m_threat, m_aware], "habit": FOCUS["keep"], "plies": []}))
    if not found:
        found.append((0, {
            "key": "keep", "title": "No costly decisions with time to think" if not costly else "A game without one clear pattern",
            "body": ("Nothing here gave up 5 points or more." if not costly else
                     f"{len(costly)} of your {n_mv} reviewed moves were costly, for different reasons: see each in its place."),
            "metrics": [m_strong, m_threat, m_aware], "habit": FOCUS["keep" if not costly else "test_reply"],
            "plies": [m["ply"] for m in costly]}))
    found.sort(key=lambda x: -x[0])
    lead = dict(found[0][1])
    lead["also"] = [{"text": f["title"], "plies": f["plies"], "key": f["key"]} for _, f in found[1:4]]
    return lead


# ---------------------------------------------------------------- across games, styles within a game, training focus

MIN_HISTORY = 5     # earlier comparable games before anything is said about "your games" (fewer: this game only)
RECURRING = 3       # ...and a kind of decision is called recurring only when it showed in this many of them
SPEEDS = (("bullet", 180), ("blitz", 480), ("rapid", 1500), ("classical", 10 ** 9))  # lichess: base + 40 x increment
HIST_CLASSES = ("rejected", "not_recorded", "resource", "threat_seen", "found_only")   # the kinds worth looking back for
PLACED_MIN = 6      # decisions placed in a style before a game's styles are described at all (style.MIN_GAME)
STYLE_ORDER = ("sv", "cr", "gu", "hu")


def speed(tc) -> str | None:
    """bullet, blitz, rapid or classical, the way lichess draws the lines; None when the time control isn't known."""
    try:
        base, _, inc = str(tc).partition("+")
        est = float(base) + 40 * float(inc or 0)
    except (TypeError, ValueError):
        return None
    return next(name for name, top in SPEEDS if est < top)


def classes_of(report: dict, analysis: dict) -> dict[int, dict]:
    """ply -> class for every reviewed move of one game: the same reading the game's own review page shows."""
    from . import timing

    t = report.get("thresholds") or {}
    white = report["game"]["my_color"] == "white"
    recs = {r["ply"]: r for r in analysis.get("moves", []) if r.get("ply") is not None}
    crit = {p["ply"]: p for p in timing.positions(analysis, report)} if analysis.get("moves") else {}
    out = {}
    for m in report.get("moves", []):
        if not m.get("fen"):
            continue
        rec = recs.get(m["ply"]) or {}
        label = f"{m['move_number']}{'.' if white else '...'} {m['move_san']}"
        nxt = (recs.get(m["ply"] + 2) or {}).get("opponent_move_san")
        out[m["ply"]] = classify(m, rec, t, label, crit.get(m["ply"]), nxt, rows(m, rec, t))
    return out


def _threats(report: dict) -> tuple[int, int]:
    """(dealt with by the move played, real threats) in one game."""
    real = [m for m in report.get("moves", []) if (m.get("q3") or {}).get("status") in ("spotted", "handled", "not_drawn")]
    return sum(1 for m in real if m["q3"]["status"] == "handled" or not m.get("mistake")), len(real)


def _strong(report: dict) -> tuple[int, int]:
    """(decisions with a strong move among the recorded candidates, decisions with a candidate recorded)."""
    with_c = [m for m in report.get("moves", []) if any(d.get("legal") for d in m.get("drawn_candidates") or [])]
    return sum(1 for m in with_c if (m.get("q4") or {}).get("found")), len(with_c)


def _spread(ex: list[dict], n: int = 3) -> list[dict]:
    """Up to n examples from different games where there are that many: the latest games first, and from each game the
    decision that cost most."""
    ex = sorted(ex, key=lambda e: (e["date"], e["loss"]), reverse=True)
    first, rest, seen = [], [], set()
    for e in ex:
        (rest if e["gid"] in seen else first).append(e)
        seen.add(e["gid"])
    return (first + rest)[:n]


def history(report: dict, classes: dict[int, dict], earlier: list[dict] | None) -> dict:
    """This game set beside the player's earlier games at the same speed (`earlier`: [{"id", "report", "analysis"}],
    oldest first, none of them this game).

    {"speed", "n" (comparable earlier games), "enough", "classes": {key: {"games", "count", "here", "examples"}},
     "threats"/"strong": {"here": (k, n), "before": (k, n), "range": (lo, hi) | None, "where": above|below|within|None},
     "lines": [sentences for the page]}

    Nothing is called recurring, better or worse from this game alone or from a handful: under MIN_HISTORY comparable
    games every line says it describes this game only."""
    sp = speed(report["game"].get("time_control"))
    comp = [g for g in earlier or [] if sp and speed(g["report"]["game"].get("time_control")) == sp]
    n = len(comp)
    out = {"speed": sp, "n": n, "enough": n >= MIN_HISTORY, "classes": {}, "lines": []}
    name = f"{sp} game" if sp else "game"
    per = []
    for g in comp:
        try:
            per.append((g, classes_of(g["report"], g.get("analysis") or {})))
        except Exception:  # noqa: BLE001 - an old saved review in a shape this can't read: left out, not fatal
            continue
    for key in HIST_CLASSES:
        ex, games = [], 0
        for g, cl in per:
            hit = sorted(p for p, c in cl.items() if c["key"] == key)
            games += bool(hit)
            gg = g["report"]["game"]
            white = gg["my_color"] == "white"
            by = {m["ply"]: m for m in g["report"]["moves"]}
            for p in hit:
                m = by[p]
                ex.append({"gid": g["id"], "ply": p, "label": f"{m['move_number']}{'.' if white else '...'} {m['move_san']}",
                           "opp": gg["black"] if white else gg["white"], "date": gg.get("date") or "", "loss": m.get("wp_loss") or 0})
        here = sum(1 for c in classes.values() if c["key"] == key)
        out["classes"][key] = {"games": games, "count": len(ex), "here": here,
                               # the most recent games first, and within a game the decision that cost most
                               "examples": _spread(ex)}
    for field, fn in (("threats", _threats), ("strong", _strong)):
        hk, hn = fn(report)
        rates = [(k / n_) for k, n_ in (fn(g["report"]) for g in comp) if n_ >= 5]
        bk, bn = (sum(x) for x in zip(*[fn(g["report"]) for g in comp])) if comp else (0, 0)
        rng = (min(rates), max(rates)) if len(rates) >= MIN_HISTORY else None
        where = None
        if rng and hn >= 10:
            r = hk / hn
            where = "above" if r > rng[1] else "below" if r < rng[0] else "within"
        out[field] = {"here": (hk, hn), "before": (bk, bn), "range": rng, "where": where}
    if not out["enough"]:
        out["lines"].append(("note", f"This describes this game only: {n if n else 'no'} earlier {name}{'s' * (n != 1)} of yours "
                                     f"{'has' if n == 1 else 'have'} been reviewed, and patterns across games are named from {MIN_HISTORY}."))
        return out
    WHAT = {"rejected": "a strong recorded candidate was passed over", "not_recorded": "the strong move was not among the recorded candidates on a costly move",
            "resource": "their strongest reply was not in the recorded thinking on a costly move",
            "threat_seen": "a threat was recorded and the move played did not deal with it"}
    for key, what in WHAT.items():
        c = out["classes"][key]
        if not c["here"]:
            continue
        if c["games"] >= RECURRING:
            out["lines"].append((key, f"Recurring: {what} in {c['games']} of your {n} earlier {name}s ({c['count']} decision{'s' * (c['count'] != 1)}), "
                                      f"and {c['here']} more time{'s' * (c['here'] != 1)} here."))
        elif c["games"]:
            out["lines"].append((key, f"Seen before, not yet a pattern: {what} in {c['games']} of your {n} earlier {name}s, and {c['here']} time{'s' * (c['here'] != 1)} here."))
        else:
            out["lines"].append((key, f"New in this game: {what} here, and in none of your {n} earlier {name}s."))
    for field, text in (("threats", "Their threats your moves dealt with"), ("strong", "A strong move among your recorded candidates")):
        f = out[field]
        (hk, hn), (bk, bn) = f["here"], f["before"]
        if not hn or not bn:
            continue
        line = f"{text}: {ratio(hk, hn)} here; {ratio(bk, bn)} over your {n} earlier {name}s"
        if f["range"]:
            line += f", game by game from {pct(f['range'][0])} to {pct(f['range'][1])}"
        line += {"above": ". This game is above that range.", "below": ". This game is below that range.",
                 "within": ". This game is inside that range."}.get(f["where"], ". Too few here to place this game against them.")
        out["lines"].append((field, line))
    return out


def styles(report: dict) -> dict:
    """How each recorded decision of one game was made, in the Thinking Profile's four corners (style.CORNER_OF: three or
    more candidates is wide; their idea before your own move is "their idea first"). A decision is placed only when
    both were recorded, and never from how the move turned out.

    {"n", "enough", "per": {ply: corner}, "by": {corner: {"plies", "costly", "low"}}, "phases": [(name, {corner: n})],
     "switches", "clock": {"high"/"low": {"n", "wide", "their"}} | None, "low_s", "lines": [...]}

    One game is described, never judged: counts by style, with no claim that one worked better."""
    from . import splits, style

    g, t = report["game"], report.get("thresholds") or {}
    base = _base_seconds(g.get("time_control"))
    low = max(60.0, LOW_CLOCK * base) if base else float(t.get("time_trouble", 30))
    per, by, seq = {}, {k: {"plies": [], "costly": [], "low": []} for k in STYLE_ORDER}, []
    phases = {"opening": {}, "middle": {}, "endgame": {}}
    clock = {"high": {"n": 0, "wide": 0, "their": 0}, "low": {"n": 0, "wide": 0, "their": 0}}
    for m in report.get("moves", []):
        o = m.get("order")
        if not o or m.get("skipped") or gaps.their_led(o) is None:
            continue
        wide, their = style.wide(m), gaps.their_led(o)
        k = style.CORNER_OF[(wide, their)]
        per[m["ply"]] = k
        seq.append(k)
        by[k]["plies"].append(m["ply"])
        if m.get("mistake"):
            by[k]["costly"].append(m["ply"])
        ph = ("opening" if (m.get("move_number") or 99) <= 12 else "endgame" if m.get("fen") and splits._material(m["fen"]) <= splits.ENDGAME else "middle")
        phases[ph][k] = phases[ph].get(k, 0) + 1
        c = m.get("clock_before")
        if c is not None:
            side = clock["low" if c < low else "high"]
            side["n"] += 1
            side["wide"] += wide
            side["their"] += their
            if c < low:
                by[k]["low"].append(m["ply"])
    n = len(per)
    name = {v[1]: v[0] for v in style.STYLES.values()}
    out = {"n": n, "enough": n >= PLACED_MIN, "per": per, "by": by, "names": name, "low_s": low,
           "phases": [(p, phases[p]) for p in ("opening", "middle", "endgame")],
           "switches": sum(1 for a, b in zip(seq, seq[1:]) if a != b), "clock": clock, "lines": []}
    reviewed = sum(1 for m in report.get("moves", []) if not m.get("skipped"))
    if not out["enough"]:
        out["lines"].append(f"{n if n else 'None'} of your {reviewed} reviewed moves had enough recorded to place "
                            f"(a candidate and the order it came in). From {PLACED_MIN} the game's styles are described.")
        return out
    out["lines"].append(f"{n} of your {reviewed} reviewed moves had enough recorded to place. The rest are not counted as any style.")
    PH = {"opening": "Opening (to move 12)", "middle": "Middlegame", "endgame": "Endgame"}
    for p, c in out["phases"]:
        tot = sum(c.values())
        if tot >= 3:
            out["lines"].append(f"{PH[p]}: " + ", ".join(f"{name[k]} {c[k]}" for k in STYLE_ORDER if c.get(k)) + f" (of {tot} placed).")
    sw = out["switches"]
    out["lines"].append(f"Between one placed decision and the next, your approach changed {sw} of {n - 1} times.")
    hi, lo = clock["high"], clock["low"]
    mins = f"{low / 60:.0f} min" if low >= 120 else f"{low:.0f} s"
    if hi["n"] >= 3 and lo["n"] >= 3:
        out["lines"].append(f"With more than {mins} on your clock: four or more arrows on {ratio(hi['wide'], hi['n'])}, their idea first on {ratio(hi['their'], hi['n'])}. "
                            f"With less: {ratio(lo['wide'], lo['n'])} and {ratio(lo['their'], lo['n'])}.")
    elif hi["n"] + lo["n"]:
        few = "No placed decision" if not lo["n"] else f"Only {lo['n']} placed decision{'s' * (lo['n'] != 1)}"
        out["lines"].append(f"{few} came with less than {mins} on your clock: too few to set against the rest.")
    cost = [f"{name[k]} {len(by[k]['costly'])} of {len(by[k]['plies'])}" for k in STYLE_ORDER if by[k]["plies"]]
    out["lines"].append("Costly moves by style: " + ", ".join(cost) + ". One game is too few decisions to say a style worked better or worse: "
                        "your Thinking Profile compares them across games.")
    return out


# insight key -> (what to train, the Master Moments mode that trains it, why this and not something else)
TRAIN = {
    "selection": ("Choosing between your candidates", "cands",
                  "You found strong moves and then played something else, so finding more candidates isn't the gap: comparing the ones you have is."),
    "widen": ("Finding one more candidate", "cands", "On the costly moves the strong move wasn't among the candidates you recorded."),
    "candidates": ("Candidate moves", "cands", "Your candidates were the strong part of this game: keep the habit sharp."),
    "resource": ("Your opponent's strongest reply", "threats", "The costly moves here ran into a reply that wasn't in your recorded thinking."),
    "threats": ("Your opponent's resources", "threats", "Your moves dealt with most of their threats: keep checking what they want first."),
    "conversion": ("Their counterplay when you are winning", "threats",
                   "A winning position slipped: when ahead, the question that matters most is what your opponent still has."),
    "clock": ("Critical positions, decided in good time", "master",
              "Your decisions held with time on the clock and slipped without it: practice reaching a decision on the positions that need one."),
    "record": ("Showing your thinking", None, "Too little was recorded for the review to recommend a kind of position."),
    "keep": ("Critical positions", "master", "No single gap stood out in this game."),
}
MODE_NAME = {"cands": "Candidate Moves", "threats": "Opponent's Resources", "master": "Think Like a Master", "piece": "Piece Improvement",
             "weak": "Positional Weaknesses"}
CLASS_MODE = {"rejected": "cands", "not_recorded": "cands", "found_only": "cands", "found": "cands", "resource": "threats",
              "threat_seen": "threats", "threat_met": "threats", "threat_handled": "threats"}


def training(ins: dict, report: dict, classes: dict[int, dict]) -> dict:
    """The practice this game points to: {"title", "why", "mode", "mode_name", "plies"}. `plies`: this game's own costly
    decisions behind the finding (the positions to practise first), most costly first, at most three."""
    title, mode, why = TRAIN.get(ins.get("key"), TRAIN["keep"])
    costly = {m["ply"]: m.get("wp_loss") or 0 for m in report.get("moves", []) if m.get("mistake")}
    plies = [p for p in ins.get("plies") or [] if p in costly] or [p for p in costly if CLASS_MODE.get(classes.get(p, {}).get("key")) == mode]
    plies = sorted(dict.fromkeys(plies), key=lambda p: -costly[p])[:3]
    return {"title": title, "why": why, "mode": mode, "mode_name": MODE_NAME.get(mode), "plies": plies}


# ---------------------------------------------------------------- the short form the review leads with

# One sentence per class, true of every decision in it: the page's headline for the decision. The longer answers
# (what happened, what the recording shows) open on request; nothing here says more than the class itself does.
HEADLINE = {
    "found_only": "Only one move held here, and you recorded it and played it.",
    "found": "You recorded a strong move and played a move that held.",
    "threat_met": "You recorded their threat, and your move dealt with it.",
    "threat_handled": "Your move dealt with their threat. The threat itself isn't in the recording.",
    "limited": "Only one move held and you played it, with little recorded behind it.",
    "rejected": "You found a strong move but chose a weaker one.",
    "threat_seen": "You recorded their threat, and the move you played didn't deal with it.",
    "resource": "A costly move: their strongest reply isn't in your recorded thinking.",
    "not_recorded": "A costly move: the strong move isn't among your recorded candidates.",
    "costly": "A costly move, with nothing in the recording that explains it.",
    "time": "Played in time trouble: not counted against your thinking.",
    "unknown": "A costly move with nothing recorded, so the review can't read your thinking here.",
    "routine": "A routine move that held.",
}


def brief(text: str, limit: int = 42) -> tuple[str, str]:
    """(the part shown by default, the rest): whole sentences up to `limit` words, always at least the first."""
    import re

    parts = [p for p in re.split(r"(?<=[.!?])\s+(?=[A-Z(])", (text or "").strip()) if p]
    lead, n = [], 0
    for p in parts:
        w = len(p.split())
        if lead and n + w > limit:
            break
        lead.append(p)
        n += w
    return " ".join(lead), " ".join(parts[len(lead):])


def clock_split(report: dict) -> dict:
    """Costly moves with time on the clock and with little: {"low_s", "hi": (costly, n, plies), "lo": (costly, n, plies)}.
    The same line the game's insight draws (LOW_CLOCK of the starting time, never under a minute)."""
    base = _base_seconds(report["game"].get("time_control"))
    low = max(60.0, LOW_CLOCK * base) if base else float((report.get("thresholds") or {}).get("time_trouble", 30))
    hi, lo = [], []
    for m in report.get("moves", []):
        if m.get("skipped") or m.get("clock_before") is None:
            continue
        (lo if m["clock_before"] < low else hi).append(m)
    cost = lambda ms: [m["ply"] for m in ms if m.get("mistake")]  # noqa: E731
    return {"low_s": low, "hi": (len(cost(hi)), len(hi), cost(hi)), "lo": (len(cost(lo)), len(lo), cost(lo))}


# ---------------------------------------------------------------- one definition per count, used by every view
THREAT_STATES = (("rec_met", "Recorded, and your move dealt with it"), ("rec_open", "Recorded, but your move didn't deal with it"),
                 ("quiet", "Dealt with by your move, not recorded"), ("open", "Not recorded, and not dealt with"))
CAND_STATES = (("strong_played", "Strong move recorded, strong move played"), ("strong_passed", "Strong move recorded, weaker move played"),
               ("no_strong", "Candidates recorded, none of them strong"), ("none", "No candidate recorded"))


def threat_state(m: dict) -> str | None:
    """Where one of your moves stands against a real threat: None when there was none. Two separate facts: whether the
    threat is in the recording (arrows or words), and whether the move you played dealt with it (the engine's
    reading: it stopped the threat, or it did not cost you)."""
    q = (m.get("q3") or {}).get("status")
    if q == "spotted":
        return "rec_open" if m.get("mistake") else "rec_met"
    if q == "handled":
        return "quiet"
    if q == "not_drawn":
        return "open" if m.get("mistake") else "quiet"
    return None


def cand_state(m: dict) -> str:
    """Finding a strong move and choosing one, kept apart. Strong: within the margin of the engine's first choice. A move
    that is itself one of the strong recorded candidates counts as strong played, even at the edge of the margin."""
    if not any(d.get("legal") for d in m.get("drawn_candidates") or []):
        return "none"
    found = (m.get("q4") or {}).get("found") or []
    if not found:
        return "no_strong"
    return "strong_played" if m.get("move_san") in found or not m.get("mistake") else "strong_passed"
