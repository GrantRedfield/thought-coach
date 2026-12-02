"""Thinking badges: what the recording shows about one decision, in six kinds, the same on every page.

A badge describes the recorded evidence, never thoughts that weren't recorded: "best move not recorded", not "you
never saw it". A move keeps every kind that applies (all); one is shown in compact places (primary).

  found        ✓  a strong move was among your recorded ideas and you played a strong move
  rejected     !  you recorded a strong candidate, then played a clearly worse move
  not_recorded ✕  a costly move, and none of the strong moves is in what you recorded at it
  threat       ⚑  their real threat was left unanswered by the move you played (recorded or not)
  routine      ·  nothing notable: a fine move, or a forced one
  unknown      ?  a costly move with nothing recorded at it: no evidence to say why

"Strong" = within the engine's margin of the best move (gaps.py). Costly = losing at least the mistake threshold.
"""

from __future__ import annotations

# key: (symbol, short label, one-line meaning, css class)
KINDS = {
    "threat": ("⚑", "Threat left unanswered", "Their strongest idea was still on the board after your move.", "threat"),
    "rejected": ("!", "Strong candidate rejected", "You recorded a strong move, then played a clearly worse one.", "rejected"),
    "not_recorded": ("✕", "Best move not recorded", "A costly move, and no strong move is in your recorded thinking here.",
                     "notrec"),
    "unknown": ("?", "Insufficient evidence", "A costly move with nothing recorded at it, so there's no evidence of why.",
                "unknown"),
    "found": ("✓", "Strong idea found", "A strong move was among your recorded ideas, and you played a strong move.", "found"),
    "routine": ("·", "Routine decision", "Nothing notable recorded here: a fine move, or a forced one.", "routine"),
}
# Which kind is shown when several apply: the one that says most about the decision. A strong candidate passed over
# comes before the threat the move left (the choice is the lesson); and a costly move with nothing recorded at it is
# "insufficient evidence" before anything else, because no diagnosis can rest on it.
ORDER = ["rejected", "unknown", "threat", "not_recorded", "found", "routine"]


def _evidence(m: dict) -> bool:
    return bool(m.get("drawn_candidates") or m.get("drawn_opponent_ideas") or m.get("key_squares")
                or m.get("picked_up") or m.get("worst_pieces"))


def classify(m: dict, thresholds: dict | None = None) -> dict:
    """{"all": [kinds], "primary": kind} for one reviewed move of the report."""
    t = thresholds or {}
    margin, mistake = t.get("margin", 0.05), t.get("mistake", 0.05)
    loss = m.get("wp_loss") or 0
    q3, q4 = m.get("q3") or {}, m.get("q4") or {}
    out = []
    st = q3.get("status")
    if st == "not_drawn" or (st == "spotted" and q3.get("wp_if_ignored") is not None
                             and (m.get("wp_after") or 0) <= q3["wp_if_ignored"] + margin):
        out.append("threat")
    if q4.get("wrongly_rejected"):
        out.append("rejected")
    costly = loss >= mistake
    if costly and not _evidence(m):
        out.append("unknown")
    elif costly and not q4.get("found"):
        out.append("not_recorded")
    if q4.get("found") and loss <= margin and _evidence(m):
        out.append("found")
    if not out:  # a fine move, or a forced one (one move: nothing to choose between)
        out.append("routine")
    return {"all": out, "primary": min(out, key=ORDER.index)}


def of_report(report: dict) -> dict[int, dict]:
    """Badges for every reviewed move of a report, by ply (computed if an older report hasn't stored them)."""
    t = report.get("thresholds") or {}
    out = {}
    for m in report.get("moves", []):
        if m.get("skipped"):
            continue
        b = m.get("badges") or classify(m, t)
        # (the stored list of kinds stands; which one leads follows the order above, also for older reports)
        out[m["ply"]] = {"all": b["all"], "primary": min(b["all"], key=ORDER.index) if b.get("all") else b["primary"]}
    return out


def counts(report: dict) -> dict[str, int]:
    c = {k: 0 for k in ORDER}
    for b in of_report(report).values():
        c[b["primary"]] += 1
    return c


def chip(kind: str, small: bool = False) -> str:
    """The badge itself: symbol in a coloured square, its label as the accessible name and tooltip."""
    sym, label, meaning, cls = KINDS[kind]
    return (f"<span class='tbadge {cls}{' sm' if small else ''}' role='img' aria-label='{label}' title='{label}: {meaning}'>"
            f"{sym}</span>")


CSS = """
.tbadge { display:inline-grid; place-items:center; width:22px; height:22px; border-radius:7px; flex:none;
  font:800 12.5px/1 system-ui, -apple-system, "Segoe UI", sans-serif; color:#fff; vertical-align:middle; }
.tbadge.sm { width:18px; height:18px; font-size:11px; border-radius:5px; }
.tbadge.found { background:#2f9e44; } .tbadge.rejected { background:#e8a400; color:#1b1500; } .tbadge.notrec { background:#e03131; }
.tbadge.threat { background:#9c36b5; } .tbadge.routine { background:color-mix(in srgb, var(--fg, #ccc) 16%, transparent); color:var(--fg2, #aaa); }
.tbadge.unknown { background:transparent; color:var(--fg2, #aaa); box-shadow:inset 0 0 0 1.5px var(--muted, #888); }
"""
