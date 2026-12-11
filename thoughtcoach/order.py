"""The order you look in: what the timing of your arrows says, across your games.

Each reviewed move keeps the order its arrows were drawn in (gaps.move_order). Four habits come out of it, each
set against how often those moves went wrong (costly, time trouble left out):

  their idea first     how many of your passes (looks) started with what your opponent wants?
  forcing moves first  when you drew a check or capture, was it the first thing you looked at?
  coming back          did you draw a move, look at others, and come back to it?
  the good move        where did the first good move come among the moves you drew?
"""

from __future__ import annotations

import html
import statistics

from . import bayes
from . import gaps

MIN_MOVES = 8  # moves behind a habit before it's shown


def moves(games: list[dict]) -> list[dict]:
    """Reviewed moves with an order, not in time trouble."""
    out = []
    for g in games:
        rep = g["report"]
        tt = (rep.get("thresholds") or {}).get("time_trouble", 30)
        for m in rep.get("moves", []):
            if m.get("skipped") or not m.get("order"):
                continue
            if m.get("clock_before") is not None and m["clock_before"] < tt:
                continue
            out.append(m)
    return out


def _split(rows: list[dict], test) -> tuple[tuple[int, int], tuple[int, int]]:
    """(costly, n) for the moves that pass `test`, and for the rest."""
    yes = [m for m in rows if test(m)]
    no = [m for m in rows if not test(m)]
    return (sum(bool(m.get("mistake")) for m in yes), len(yes)), (sum(bool(m.get("mistake")) for m in no), len(no))


def habits(games: list[dict]) -> list[dict]:
    """One entry per habit with enough moves: share (k, n) of moves with the habit, and costly rates with and without."""
    rows = moves(games)
    out = []

    def add(key, title, rows_, test, share_word, yes_word, no_word, extra=None, share=None):
        if len(rows_) < MIN_MOVES:
            return
        (ky, ny), (kn, nn) = _split(rows_, test)
        e = {"key": key, "title": title, "share": share or (ny, len(rows_)), "share_word": share_word,
             "yes": (ky, ny), "no": (kn, nn), "yes_word": yes_word, "no_word": no_word, "p": None, "extra": extra}
        if ny and nn:
            prior = bayes.sceptic((ky + kn) / (ny + nn))
            e["p"] = bayes.prob_greater_prior(kn, nn, ky, ny, prior)  # the chance the habit goes with fewer costly moves
        out.append(e)

    # Every pass counts: each time you start drawing again after clearing the board is its own look. The share is of
    # passes; the costly-move comparison is of decisions (those where at least half the passes started with theirs).
    both = [m for m in rows if gaps.starts(m["order"]) is not None]
    add("threat", "Their idea first", both, lambda m: gaps.their_led(m["order"]),
        "of your looks started with their idea, not a move of your own", "mostly their idea first", "mostly your moves first",
        share=(sum(gaps.starts(m["order"])[0] for m in both), sum(gaps.starts(m["order"])[1] for m in both)))
    add("forcing", "Forcing moves first",
        [m for m in rows if m["order"]["forcing_drawn"]], lambda m: m["order"]["first_forcing"],
        "of the time your first arrow was the check or capture", "forcing move first", "forcing move later")
    back = [m for m in rows if m["order"]["ideas"] >= 2]
    came = [m for m in back if m["order"]["returned"]]
    kept = sum(m["order"]["first_played"] for m in came)
    add("return", "Coming back", back, lambda m: m["order"]["returned"],
        "of the time you came back to your first idea", "came back", "didn't",
        f"You played it {kept} of {len(came)} times." if came else None)
    found = [m for m in back if m["order"]["best_rank"]]
    late = [m["order"]["best_s"] for m in found if (m["order"]["best_s"] or -1) >= 0 and m["order"]["best_rank"] > 1]
    add("best", "The good move", found, lambda m: m["order"]["best_rank"] == 1,
        "of the time the good move was your first arrow", "it came first", "it came later",
        f"When it came later, it was usually {statistics.median(late):.0f} s into your own think." if len(late) >= 3 else None)
    return out


def _pct(k: int, n: int) -> str:
    return f"{k / n:.0%}" if n else "–"


def _card(e: dict) -> str:
    (k, n), (ky, ny), (kn, nn) = e["share"], e["yes"], e["no"]
    top = max([x for x in (ky / ny if ny else 0, kn / nn if nn else 0)] + [0.05])

    def bar(word, a, b, cls):
        w = (a / b / top * 100) if b else 0
        return (f"<div class='obar'><span>{html.escape(word)}</span><span class='otrk'><i class='{cls}' style='width:{max(2, w):.0f}%'>"
                f"</i></span><span class='ov'><b>{_pct(a, b)}</b> <small>{a}/{b}</small></span></div>")
    p = e["p"]
    if p is None or min(ny, nn) < 4:
        verdict = "Not enough moves to compare yet."
    elif p >= bayes.LIKELY:
        verdict = f"Goes with fewer costly moves ({bayes.verdict(p)})."
    elif p <= 1 - bayes.LIKELY:
        verdict = f"Goes with more costly moves ({bayes.verdict(1 - p)})."
    else:
        verdict = "No clear difference in costly moves yet."
    extra = f"<p class='ox'>{html.escape(e['extra'])}</p>" if e.get("extra") else ""
    return (f"<div class='ocard'><p class='ot'>{html.escape(e['title'])}</p><p class='obig'><b>{_pct(k, n)}</b> "
            f"<span>{html.escape(e['share_word'])}</span></p>{extra}<p class='olab'>Costly moves</p>"
            f"{bar(e['yes_word'], ky, ny, 'y')}{bar(e['no_word'], kn, nn, 'n')}<p class='ov2'>{html.escape(verdict)}</p></div>")


def section(games: list[dict]) -> str:
    items = habits(games)
    if not items:
        return ""
    return (f"<section class='order'><h2>The order you look in</h2><p class='cap'>From when each arrow was drawn. "
            f"Costly moves compared with and without each habit (time trouble left out).</p>"
            f"<div class='ogrid'>{''.join(_card(e) for e in items)}</div></section>")


CSS = """
.ogrid { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 250px), 1fr)); gap:12px; }
.ocard { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:14px 16px; }
.ocard .ot { margin:0 0 4px; font-size:12px; text-transform:uppercase; letter-spacing:.08em; color:var(--fg2); font-weight:700; }
.ocard .obig { margin:0 0 6px; } .ocard .obig b { font-size:26px; margin-right:6px; }
.ocard .obig span { color:var(--fg2); font-size:13.5px; }
.ocard .ox { margin:0 0 6px; font-size:13px; color:var(--fg2); }
.ocard .olab { margin:8px 0 2px; font-size:11.5px; color:var(--muted); }
.obar { display:grid; grid-template-columns:110px 1fr 74px; gap:8px; align-items:center; margin:3px 0; font-size:12.5px; }
.obar > span:first-child { color:var(--fg2); } .obar .ov { text-align:right; } .obar .ov small { color:var(--muted); }
.otrk { height:8px; border-radius:4px; background:var(--line); overflow:hidden; display:block; }
.otrk i { display:block; height:100%; border-radius:4px; background:var(--fg2); } .otrk i.y { background:var(--accent); }
.ocard .ov2 { margin:8px 0 0; font-size:13px; color:var(--fg2); }
"""
