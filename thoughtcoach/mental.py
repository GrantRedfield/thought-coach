"""The mental game, on the Thinking Profile: what your games show about attention, commitment, recovery and adaptability,
and your own notes about how games felt.

Three kinds of evidence, kept apart on purpose:
  recorded   what you drew, said and played, and what it cost (this module, from the reviews)
  reported   what you told us about a game (the optional reflection before a story): the page reads it from your account
             when you open it, so it is never built into a page, shared, or pooled
  possible   a reading of the two, always worded as a possibility and followed by a question for you

Nothing here is a score, a rating or a label for a person. A finding needs enough moves and games to be shown as more
than "not enough yet" (styledeep.evidence, resampling whole games), and each says what else could explain it.

    rows(games)      every move of yours with what is known about its moment
    recovery(rows)   the moves after a costly one, by how long after, next to your other moves
    commitment(rows) the best move recorded, then another played
    attention(rows)  their idea recorded first, early in a game against later
    adapt(rows)      a low clock against time in hand
    section(games)   the block for the Thinking Profile
"""

from __future__ import annotations

import html
import json
import statistics

from . import styledeep as deep
from . import gaps

VERSION = 1  # of these definitions: change it when a threshold or a rule below changes
SLIP = 0.10  # a costly move that starts the "after" window (as noticed.SLIP)
STEPS = [(1, 1, "the next move"), (2, 2, "the second"), (3, 3, "the third"), (4, 6, "moves 4 to 6 after")]
BALANCE = (0.20, 0.80)  # the game still open: neither side close to winning
EARLY_MOVE = 20  # "early in the game" ends here
MIN_STEP = 8  # moves in a step before its rate is shown
ROUTINE = ["Recognize what happened, without a verdict", "Release the last move", "Reassess the position as it is now"]

WORD = {"insufficient": "Not enough yet", "early": "Early sign", "promising": "Promising", "well": "Well supported"}


def _e(x) -> str:
    return html.escape(str(x))


def rows(games: list[dict]) -> list[dict]:
    out = []
    for g in games:
        rep = g["report"]
        tt = (rep.get("thresholds") or {}).get("time_trouble", 30)
        since = 99
        for m in rep.get("moves", []):
            if m.get("skipped"):
                continue
            o, clock = m.get("order") or {}, m.get("clock_before")
            out.append({"game": g["id"], "costly": bool(m.get("mistake")), "loss": float(m.get("wp_loss") or 0), "since": since,
                        "pressed": clock is not None and clock < tt, "wp": m.get("wp_before"), "move": m["move_number"],
                        "ideas": o.get("ideas"), "their": gaps.their_led(o),
                        "time": m.get("own_time_s") if m.get("own_time_s") is not None else m.get("time_spent_pgn"),
                        # a good move among the candidates actually recorded (q4's "found" also counts the move played, drawn or not)
                        "found": any(c.get("engine_candidate") and c.get("legal") for c in m.get("drawn_candidates") or []),
                        "rejected": m.get("gap") == "wrongly_rejected"})
            since = 1 if (m.get("wp_loss") or 0) >= SLIP else since + 1
    return out


def _rate(rs: list[dict], key: str = "costly") -> float | None:
    return sum(bool(r[key]) for r in rs) / len(rs) if rs else None


def _games(rs: list[dict]) -> int:
    return len({r["game"] for r in rs})


def _compare(rs: list[dict], a, b, key: str = "costly") -> dict:
    """Group a against group b on one rate, with how far the difference can be trusted."""
    A, B = [r for r in rs if a(r)], [r for r in rs if b(r)]
    p = deep.lower(rs, a, b, key) if A and B else None
    return {"a": _rate(A, key), "b": _rate(B, key), "na": len(A), "nb": len(B), "ga": _games(A), "gb": _games(B),
            "p_lower": p, "evidence": deep.evidence(len(A), _games(A), len(B), _games(B), p)}


def recovery(rs: list[dict]) -> dict:
    calm = [r for r in rs if not r["pressed"]]
    after, rest = (lambda r: r["since"] <= 3), (lambda r: r["since"] > 6)
    out = _compare(calm, after, rest)
    out["steps"] = []
    for lo, hi, label in STEPS:
        v = [r for r in calm if lo <= r["since"] <= hi]
        out["steps"].append({"label": label, "rate": _rate(v) if len(v) >= MIN_STEP else None, "n": len(v)})
    # the same comparison with the game still open, so a lost position (where little is left to lose) doesn't blur it
    open_ = [r for r in calm if r["wp"] is not None and BALANCE[0] <= r["wp"] <= BALANCE[1]]
    out["open"] = _compare(open_, after, rest)
    # what changed in the recorded thinking, not only in the result
    A, B = [r for r in calm if after(r)], [r for r in calm if rest(r)]
    med = lambda v: statistics.median(v) if len(v) >= MIN_STEP else None  # noqa: E731
    mean = lambda v: sum(v) / len(v) if len(v) >= MIN_STEP else None  # noqa: E731
    out["time"] = (med([r["time"] for r in A if r["time"] is not None]), med([r["time"] for r in B if r["time"] is not None]))
    out["ideas"] = (mean([r["ideas"] for r in A if r["ideas"] is not None]), mean([r["ideas"] for r in B if r["ideas"] is not None]))
    out["their"] = (mean([bool(r["their"]) for r in A if r["their"] is not None]), mean([bool(r["their"]) for r in B if r["their"] is not None]))
    back = next((s["label"] for s in out["steps"] if s["rate"] is not None and out["b"] is not None and s["rate"] <= out["b"] + 0.03), None)
    out["back_by"] = back
    return out


def commitment(rs: list[dict]) -> dict:
    found = [r for r in rs if r["found"] and not r["pressed"]]
    dropped = [r for r in found if r["rejected"]]
    return {"found": len(found), "dropped": len(dropped), "games": _games(found),
            "cost": sum(r["loss"] for r in dropped) / len(dropped) if dropped else None}


def attention(rs: list[dict]) -> dict:
    have = [r for r in rs if r["their"] is not None and not r["pressed"]]
    out = _compare(have, lambda r: r["move"] <= EARLY_MOVE, lambda r: r["move"] > EARLY_MOVE, "their")
    out["all"], out["n"] = _rate(have, "their"), len(have)
    return out


def adapt(rs: list[dict]) -> dict:
    return _compare(rs, lambda r: r["pressed"], lambda r: not r["pressed"])


def _pct(x: float | None) -> str:
    return "–" if x is None else f"{x:.0%}"


def _chip(ev: str) -> str:
    return f"<span class='mg-ev mg-{ev}'>{WORD[ev]}</span>"


def _card(kind: str, title: str, ev: str, body: str, reading: str = "", ask: str = "") -> str:
    return (f"<article class='mg-c{' mg-tall' if kind == 'Recovery' else ''}'><p class='mg-k'>{kind}{_chip(ev)}</p><h3>{_e(title)}</h3>{body}"
            + (f"<p class='mg-r'><b>Possible reading.</b> {_e(reading)}</p>" if reading else "")
            + (f"<p class='mg-q'>{_e(ask)}</p>" if ask else "") + "</article>")


def _recovery_card(r: dict) -> str:
    ev = r["evidence"]
    if r["a"] is None or r["b"] is None or r["na"] < MIN_STEP:
        return _card("Recovery", "After a costly move", "insufficient",
                     f"<p class='mg-b'>Not enough moves after a costly one yet ({r['na']} so far) to say how you play them.</p>")
    worse = r["a"] - r["b"]
    title = ("Costly moves come more often right after one" if worse >= 0.05 else
             "You play on about the same after a costly move" if worse > -0.05 else "You steady yourself after a costly move")
    steps = "".join(f"<li><span>{_e(s['label'])}</span><b>{_pct(s['rate'])}</b><small>{s['n']} moves</small></li>" for s in r["steps"])
    steps += f"<li class='base'><span>your other moves</span><b>{_pct(r['b'])}</b><small>{r['nb']} moves</small></li>"
    body = (f"<p class='mg-b'>In the three moves after one that cost {SLIP:.0%} or more, <b>{_pct(r['a'])}</b> were costly "
            f"({r['na']} moves in {r['ga']} games). On your other moves: <b>{_pct(r['b'])}</b>.</p><ul class='mg-steps'>{steps}</ul>")
    notes = []
    o = r["open"]
    if o["a"] is not None and o["na"] >= MIN_STEP and o["b"] is not None:
        notes.append(f"With the game still open (engine between {BALANCE[0]:.0%} and {BALANCE[1]:.0%}): {_pct(o['a'])} against {_pct(o['b'])}.")
    if None not in r["time"]:
        notes.append(f"Time on those moves: {r['time'][0]:.0f} s typical, against {r['time'][1]:.0f} s.")
    if None not in r["ideas"]:
        notes.append(f"Candidates recorded: {r['ideas'][0]:.1f} a move, against {r['ideas'][1]:.1f}.")
    if None not in r["their"]:
        notes.append(f"Their idea recorded first: {_pct(r['their'][0])}, against {_pct(r['their'][1])}.")
    if r["back_by"] and worse >= 0.05:
        notes.append(f"Your rate is back near its usual level by {r['back_by']}.")
    body += "<p class='mg-n'>" + " ".join(_e(n) for n in notes) + "</p>" if notes else ""
    reading = ("The position after a costly move is often harder, which alone produces more costly moves. It may also be that "
               "the last move is still on your mind." if worse >= 0.05 else "")
    ask = "What do you notice about your thinking on the move after one goes wrong?" if worse >= 0.05 else ""
    return _card("Recovery", title, ev, body, reading, ask)


def _commit_card(c: dict) -> str:
    if c["found"] < MIN_STEP:
        return _card("Confidence and commitment", "Playing the good move you found", "insufficient",
                     f"<p class='mg-b'>Needs more decisions where a good move was in your recorded thinking ({c['found']} so far).</p>")
    ev = "early" if c["found"] < 30 or c["games"] < 6 else "promising"
    share = c["dropped"] / c["found"]
    title = "You usually play the good move you find" if share < 0.15 else "A good move found, then another played"
    body = (f"<p class='mg-b'>A good move was among your recorded candidates on <b>{c['found']}</b> decisions "
            f"({c['games']} games). You played a different one on <b>{c['dropped']}</b> of them ({share:.0%})"
            + (f", at a typical cost of {c['cost']:.0%} win chance." if c["cost"] else ".") + "</p>")
    reading = ("A concrete reason you saw and didn't record, a second idea that looked better, or doubt about the first "
               "without a refutation: the recording can't tell these apart." if c["dropped"] else "")
    ask = "On those moves, what made you unsure about your first candidate?" if share >= 0.15 else ""
    return _card("Confidence and commitment", title, ev, body, reading, ask)


def _attention_card(a: dict) -> str:
    if a["n"] < MIN_STEP or a["a"] is None or a["b"] is None:
        return _card("Attention", "Their idea, through the game", "insufficient",
                     "<p class='mg-b'>Needs more recorded decisions early and late in your games.</p>")
    drop = a["a"] - a["b"]
    title = ("Their idea gets less of your attention later in the game" if drop >= 0.08 else
             "Their idea gets more of your attention later in the game" if drop <= -0.08 else
             "Your attention to their idea holds through the game")
    body = (f"<p class='mg-b'>Most of your looks started with their idea on <b>{_pct(a['a'])}</b> of decisions up to move {EARLY_MOVE} "
            f"({a['na']}), and on <b>{_pct(a['b'])}</b> after it ({a['nb']}).</p>")
    reading = "Later positions are often more forcing or shorter on time, so there is less room to record it." if drop >= 0.08 else ""
    ask = "Where in a game do you stop asking what they want?" if drop >= 0.08 else ""
    return _card("Attention", title, a["evidence"], body, reading, ask)


def _adapt_card(a: dict) -> str:
    if a["a"] is None or a["na"] < MIN_STEP:
        return _card("Adaptability", "With little time left", "insufficient",
                     f"<p class='mg-b'>Few of your moves were played in time trouble ({a['na']}), so there is nothing to compare yet.</p>"
                     "<p class='mg-n'>How your accuracy follows the clock, next to players at your rating, is on Progress.</p>")
    worse = a["a"] - a["b"]
    title = ("Time trouble costs you" if worse >= 0.08 else "You hold up with little time" if worse <= 0.03 else "A low clock makes some difference")
    body = (f"<p class='mg-b'>In time trouble, <b>{_pct(a['a'])}</b> of your moves were costly ({a['na']} moves in {a['ga']} games); "
            f"with time in hand, <b>{_pct(a['b'])}</b>.</p><p class='mg-n'>How your accuracy follows the clock, next to players at your "
            "rating, is on Progress.</p>")
    return _card("Adaptability", title, a["evidence"], body,
                 "Everyone plays worse with seconds left; how much worse is what differs." if worse >= 0.08 else "")


def section(games: list[dict]) -> str:
    rs = rows(games)
    if not rs:
        return ""
    per = {}
    for g in games:
        ms = [m for m in g["report"].get("moves", []) if not m.get("skipped")]
        if ms:
            per[g["id"]] = {"n": len(ms), "c": sum(bool(m.get("mistake")) for m in ms)}
    data = json.dumps({"games": per, "routine": ROUTINE}, separators=(",", ":")).replace("</", "<\\/")
    return ("<section class='tp-sec mg' id='mental-game'>"
            f"<div class='mg-grid'>{_recovery_card(recovery(rs))}{_commit_card(commitment(rs))}{_attention_card(attention(rs))}"
            f"{_adapt_card(adapt(rs))}"
            "<article class='mg-c' id='mg-reflect'><p class='mg-k'>Reflection<span class='mg-ev'>Private to you</span></p>"
            "<h3>How your games felt</h3><div class='mg-live'><p class='mg-b'>Before a story you can note how the game felt. "
            "Those notes appear here, and only for you.</p></div></article>"
            "<article class='mg-c' id='mg-routine'><p class='mg-k'>Reset routine<span class='mg-ev'>Optional</span></p>"
            "<h3>After a move goes wrong</h3><p class='mg-b'>A short routine of your own to practice in training and carry into "
            "games yourself. Thought Coach never shows it, or anything else, while you play.</p><div class='mg-rt'></div></article></div>"
            f"<script type='application/json' id='mg-data'>{data}</script><script>{JS}</script>"
            f"<p class='mg-src'>Each card is an observation with a possible reading, never a score or a label, and its badge says "
            f"how far it can be trusted. Silence in a recording isn't read as anything. Definitions, version {VERSION}: a costly move loses 5% win chance or more; \"after a costly move\" "
            f"starts at one losing {SLIP:.0%} or more; time trouble is left out except where it is the subject. Differences are "
            "checked by resampling whole games. A link between two things here is not a cause.</p></section>")


CSS = """
/* One grid, every cell filled: the long card (recovery) runs down the side, the others sit beside it in rows of equal height. */
.mg-grid { display:grid; grid-template-columns:1fr; gap:14px; }
@media (min-width:860px) { .mg-grid { grid-template-columns:repeat(2, minmax(0, 1fr)); } .mg-tall { grid-row:span 2; } #mg-reflect { grid-column:1 / -1; order:2; } }
@media (min-width:1500px) { #mg-reflect { order:0; } }
@media (min-width:1500px) { .mg-grid { grid-template-columns:minmax(0, 1.3fr) repeat(3, minmax(0, 1fr)); } #mg-reflect { grid-column:span 2; } }
.mg-c { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:16px 18px; display:grid; gap:8px; align-content:start; min-width:0; }
.mg-c h3 { margin:0; font-size:19px; line-height:1.25; } .mg-c p { margin:0; }
.mg-k { display:flex; flex-wrap:wrap; gap:8px; align-items:center; justify-content:space-between; font-size:12.5px; font-weight:700; letter-spacing:.05em; text-transform:uppercase; color:var(--muted); }
.mg-ev { padding:3px 10px; border-radius:999px; border:1px solid var(--line); font-size:12px; letter-spacing:0; text-transform:none; color:var(--fg2); white-space:nowrap; }
.mg-well { border-color:#2f9e44; color:#8ce99a; } .mg-promising { border-color:#74b816; color:#c0eb75; } .mg-early { border-color:#e8a400; color:#ffd43b; }
.mg-b { font-size:15.5px; color:var(--fg2); } .mg-b b { color:var(--fg); } .mg-n { font-size:13.5px; color:var(--muted); }
.mg-r { font-size:14px; color:var(--fg2); padding:10px 12px; border-radius:10px; border:1px solid var(--line); } .mg-r b { color:var(--fg); }
.mg-q { font-size:15px; font-style:italic; color:var(--fg); }
.mg-steps { list-style:none; margin:2px 0; padding:0; display:grid; gap:4px; }
.mg-steps li { display:grid; grid-template-columns:1fr auto 84px; gap:10px; align-items:baseline; font-size:14.5px; color:var(--fg2); padding:3px 0; border-bottom:1px solid var(--line); }
.mg-steps li b { color:var(--fg); font-variant-numeric:tabular-nums; } .mg-steps li small { color:var(--muted); text-align:right; } .mg-steps .base { border-bottom:0; color:var(--muted); }
.mg-src { margin:12px 0 0; font-size:13px; color:var(--muted); max-width:100ch; }
.mg-list { list-style:none; margin:0; padding:0; display:grid; grid-template-columns:repeat(auto-fill, minmax(min(100%, 260px), 1fr)); gap:8px; max-height:230px; overflow:auto; }
.mg-list li { padding:10px 12px; border-radius:10px; border:1px solid var(--line); font-size:14.5px; color:var(--fg2); display:grid; gap:4px; }
.mg-list .f { display:flex; flex-wrap:wrap; gap:6px; } .mg-list .f span { padding:2px 9px; border-radius:999px; background:color-mix(in srgb, var(--fg) 10%, transparent); font-size:12.5px; color:var(--fg); }
.mg-list .a { display:flex; flex-wrap:wrap; gap:4px 14px; font-size:13px; } .mg-list .a a, .mg-list .a button, .mg-rt button.lk { color:var(--fg2); background:none; border:0; padding:0; font:inherit; font-size:13px; text-decoration:underline; cursor:pointer; min-height:28px; }
.mg-rt ol { margin:0 0 10px; padding-left:22px; display:grid; gap:6px; font-size:15.5px; color:var(--fg); }
.mg-rt input { width:100%; box-sizing:border-box; min-height:42px; margin:0 0 6px; padding:8px 10px; border-radius:10px; border:1.5px solid var(--line); background:var(--bg); color:var(--fg); font:inherit; font-size:15px; }
.mg-rt .row { display:flex; flex-wrap:wrap; gap:8px 14px; align-items:center; } .mg-rt .save { min-height:42px; padding:8px 16px; border-radius:10px; border:0; background:var(--c-action, #e8590c); color:#fff; font:inherit; font-weight:700; cursor:pointer; }
"""

JS = r"""
(() => {
  const D = JSON.parse(document.getElementById('mg-data').textContent), box = document.querySelector('#mg-reflect .mg-live'), rt = document.querySelector('#mg-routine .mg-rt');
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const THEIR = { hung: 'left something hanging', threat: 'missed my threat', passive: 'too passive', greedy: "took what they shouldn't have", clock: 'low on time', unsure: 'not sure' };
  const WHY = { missed: "didn't see their idea", misjudged: 'saw it, judged it wrong', rushed: 'moved too fast', clock: 'low on time', shaken: 'still on an earlier move', plan: 'fixed on my own plan', unsure: 'not sure' };
  const WHAT = { opening: 'the opening', tactic: 'a missed tactic', time: 'the clock', drift: 'a slow drift', endgame: 'the endgame', opponent: 'my opponent played well', unsure: 'not sure' };
  const LABEL = { tired: 'mentally tired' }, post = (path, body) => fetch(path, { method: 'POST', credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then(r => r.json());
  let S = null;
  function routine(edit) {
    const steps = S.routine || D.routine, own = !!S.routine;
    if (edit) {
      rt.innerHTML = [0, 1, 2, 3, 4].map(i => `<input maxlength="80" aria-label="Step ${i + 1}" placeholder="${i < 3 ? 'Step ' + (i + 1) : 'Optional step'}" value="${esc(steps[i] || '')}">`).join('')
        + '<div class="row"><button type="button" class="save">Save my routine</button><button type="button" class="lk cancel">Cancel</button></div>';
      rt.querySelector('.cancel').onclick = () => routine(false);
      rt.querySelector('.save').onclick = () => { const v = [...rt.querySelectorAll('input')].map(i => i.value.trim()).filter(Boolean);
        (v.length ? post('/api/routine', { steps: v }) : post('/api/routine', { clear: true })).then(d => { S.routine = d.routine || null; routine(false); }).catch(() => {}); };
      return;
    }
    rt.innerHTML = `<ol>${steps.map(s => `<li>${esc(s)}</li>`).join('')}</ol><div class="row"><button type="button" class="lk edit">${own ? 'Change it' : 'Make it your own'}</button>`
      + (own ? '<button type="button" class="lk clear">Back to the example</button>' : '<span style="font-size:13px;color:var(--muted)">An example to start from.</span>') + '</div>';
    rt.querySelector('.edit').onclick = () => routine(true);
    const c = rt.querySelector('.clear'); if (c) c.onclick = () => post('/api/routine', { clear: true }).then(() => { S.routine = null; routine(false); }).catch(() => {});
  }
  function notes() {
    const items = Object.entries(S.items || {}).sort((a, b) => b[1].t - a[1].t);
    if (!items.length) { box.innerHTML = '<p class="mg-b">No notes yet. Before your next story you can say how the game felt: a few taps, or skip it. Those notes appear here, and only for you.</p>'; return; }
    const count = {}; items.forEach(([, it]) => (it.feelings || []).forEach(f => count[f] = (count[f] || 0) + 1));
    const top = Object.entries(count).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([f, n]) => `${esc(LABEL[f] || f)} (${n})`).join(', ');
    // a feeling you reported against how those games went: shown only with five games on each side, and never as a cause
    let link = '';
    const best = Object.entries(count).sort((a, b) => b[1] - a[1]).find(([f]) => f !== 'other');
    if (best) {
      const f = best[0], yes = [0, 0, 0], no = [0, 0, 0];
      items.forEach(([g, it]) => { const x = D.games[g]; if (!x) return; const t = (it.feelings || []).includes(f) ? yes : no; t[0] += x.c; t[1] += x.n; t[2]++; });
      link = yes[2] >= 5 && no[2] >= 5
        ? `<p class="mg-n">Games you marked ${esc(LABEL[f] || f)}: ${Math.round(100 * yes[0] / yes[1])}% of moves costly (${yes[2]} games). Your other noted games: ${Math.round(100 * no[0] / no[1])}% (${no[2]}). The two go together here; that doesn't say which came first.</p>`
        : `<p class="mg-n">Whether a feeling goes with how you played needs five noted games on each side (${esc(LABEL[f] || f)}: ${yes[2]}, others: ${no[2]}).</p>`;
    }
    box.innerHTML = `<p class="mg-b">${items.length} ${items.length === 1 ? 'game' : 'games'} noted${top ? '. Most often: ' + top : ''}.</p>${link}<ul class="mg-list">`
      + items.map(([g, it]) => `<li data-g="${esc(g)}"><div class="f">${(it.feelings || []).map(f => `<span>${esc(LABEL[f] || f)}</span>`).join('')}</div>`
        + (it.note ? `<div>${esc(it.note)}</div>` : '')
        + (it.moment && it.moment.who === 'none' ? `<div><b>First mistake:</b> you thought neither side made one${it.moment.note ? '. ' + esc(it.moment.note) : ''}</div>` : it.moment ? `<div><b>${esc(it.moment.move || 'Costliest move')}${it.moment.picked ? (it.moment.first ? (it.moment.who === 'opp' ? " (your pick for the first mistake: your opponent's)" : ' (your pick for the first mistake: yours)') : it.moment.who === 'opp' ? ' (where you thought your opponent went wrong)' : ' (where you thought you went wrong)') : ''}:</b> ${esc((it.moment.why || []).map(w => (it.moment.who === 'opp' ? THEIR : WHY)[w] || w).join(', '))}${it.moment.note ? ((it.moment.why || []).length ? '. ' : '') + esc(it.moment.note) : ''}</div>` : '')
        + (it.guess ? `<div><b>What you thought decided it:</b> ${esc((it.guess.what || []).map(w => WHAT[w] || w).join(', '))}${it.guess.note ? ((it.guess.what || []).length ? '. ' : '') + esc(it.guess.note) : ''}</div>` : '') + `<div class="a"><span>${new Date(it.t * 1000).toLocaleDateString()}</span><a href="games/${esc(g)}/story/?reflect=1">Change</a><a href="games/${esc(g)}/story/">The story</a><button type="button" class="del">Delete</button></div></li>`).join('') + '</ul>';
    box.querySelectorAll('.del').forEach(b => b.onclick = () => { const g = b.closest('li').dataset.g;
      post('/api/reflection', { game: g, delete: true }).then(() => { delete S.items[g]; notes(); }).catch(() => {}); });
  }
  fetch('/api/reflections', { credentials: 'same-origin' }).then(r => r.json()).then(d => {
    const who = (/^\/u\/([^/]+)\//.exec(location.pathname) || [])[1];
    if (!d.signed_in || d.id !== decodeURIComponent(who || '').toLowerCase()) { rt.innerHTML = `<ol>${D.routine.map(s => `<li>${esc(s)}</li>`).join('')}</ol>`; return; }
    S = d; notes(); routine(false);
  }).catch(() => { rt.innerHTML = `<ol>${D.routine.map(s => `<li>${esc(s)}</li>`).join('')}</ol>`; });
})();
"""
