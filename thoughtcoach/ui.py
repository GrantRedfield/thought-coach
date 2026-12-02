"""The shared pieces every page builds from, so no page invents its own (redesign phase 1).

Colour has one meaning everywhere (never "green because the number is high"):

  action   orange   the next thing to do, and training completed
  good     green    a supported improvement or a good outcome
  caution  amber    a missed opportunity or something to look at
  bad      red      a meaningful negative outcome
  opp      purple   the opponent's resources
  neutral  grey     routine, or not enough evidence to say

Every coloured thing also carries a symbol or words, so colour is never the only signal.

Pieces: ring (objective progress only, e.g. 2 of 5 positions done), metric (a big figure with an optional trend
badge), trend (the badge alone), spark (a minimal line), evidence (how much the figure rests on), insight (an
observation, interpretation or recommendation, labelled as which), button, disclose (a "Why?" that opens in place).
"""

from __future__ import annotations

import html

TONES = ("action", "good", "caution", "bad", "opp", "neutral")
# evidence: below MIN_LIMITED observations a figure isn't shown as a finding; below MIN_STRONG it's "limited"
MIN_LIMITED, MIN_STRONG = 8, 30


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def ring(done: int, total: int, label: str, tone: str = "action", size: int = 120) -> str:
    """Progress that is objectively measurable (exercises done, moves reviewed), never a judgement score."""
    p = 0 if not total else max(0, min(100, round(done / total * 100)))
    return (f"<div class='u-ring {tone}' style='--p:{p}; --s:{size}px' role='img' aria-label='{_e(label)}: {done} of {total}'>"
            f"<span><b>{done}<small>/{total}</small></b><i>{_e(label)}</i></span></div>")


def trend(delta: float | None, unit: str = " pts", better: str = "up", note: str = "") -> str:
    """A change badge: ▲/▼ plus the size, green when the change is the good direction for this measure, red when
    it isn't, grey for none. `better`: "up" or "down" (fewer costly moves is better)."""
    if delta is None:
        return ""
    if abs(delta) < 1e-9:
        tone, arrow = "neutral", "±"
    else:
        good = (delta > 0) == (better == "up")
        tone, arrow = ("good" if good else "bad"), ("▲" if delta > 0 else "▼")
    size = f"{abs(delta):g}"
    return f"<span class='u-trend {tone}'>{arrow} {size}{_e(unit)}{f' <small>{_e(note)}</small>' if note else ''}</span>"


def metric(value: str, label: str, trend_html: str = "", sub: str = "", big: bool = False) -> str:
    return (f"<div class='u-metric{' big' if big else ''}'><span class='l'>{_e(label)}</span>"
            f"<span class='v'>{_e(value)}</span>{trend_html}{f'<span class=s>{_e(sub)}</span>' if sub else ''}</div>")


def spark(values: list[float | None], tone: str = "neutral", w: int = 160, h: int = 40, label: str = "") -> str:
    pts = [(i, v) for i, v in enumerate(values) if v is not None]
    if len(pts) < 2:
        return ""
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    span = (hi - lo) or 1
    n = len(values) - 1 or 1
    xy = [(i / n * (w - 6) + 3, h - 4 - (v - lo) / span * (h - 8)) for i, v in pts]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    x, y = xy[-1]
    area = f"{xy[0][0]:.1f},{h} {poly} {x:.1f},{h}"
    return (f"<svg class='u-spark {tone}' viewBox='0 0 {w} {h}' preserveAspectRatio='none' role='img' aria-label='{_e(label or 'trend')}'>"
            f"<polygon class='a' points='{area}'/><polyline points='{poly}'/></svg>")


def evidence(n: int, what: str = "positions", coverage: float | None = None) -> str:
    """How much a figure rests on: strong (30+), limited (8+), or insufficient (and then say so, don't show a finding)."""
    level = "strong" if n >= MIN_STRONG else "limited" if n >= MIN_LIMITED else "insufficient"
    words = {"strong": "Based on", "limited": "Limited evidence:", "insufficient": "Not enough evidence yet:"}[level]
    cov = f" · {coverage:.0%} of moves with recorded thinking" if coverage is not None else ""
    bars = "".join(f"<i class='{'on' if k < {'strong': 3, 'limited': 2, 'insufficient': 1}[level] else ''}'></i>" for k in range(3))
    return f"<p class='u-ev {level}'><span class='bars' aria-hidden='true'>{bars}</span>{words} {n} {_e(what)}{cov}</p>"


def insight(kind: str, title: str, body: str = "", tone: str = "neutral", action: str = "") -> str:
    """kind: "observation" (what the recording and engine show), "interpretation" (what it likely means) or
    "recommendation" (what to do): labelled, so the three are never confused."""
    label = {"observation": "What happened", "interpretation": "What it suggests", "recommendation": "What to practice"}[kind]
    return (f"<div class='u-insight {tone}'><p class='k'>{label}</p><p class='t'>{_e(title)}</p>"
            f"{f'<p class=b>{_e(body)}</p>' if body else ''}{action}</div>")


def button(text: str, href: str, primary: bool = False) -> str:
    return f"<a class='u-btn{' go' if primary else ''}' href='{_e(href)}'>{_e(text)}</a>"


def disclose(summary: str, body_html: str, open_: bool = False) -> str:
    """Progressive disclosure: "Why?", "Show evidence", "How is this calculated?", "How reliable is this?"."""
    return f"<details class='u-more'{' open' if open_ else ''}><summary>{_e(summary)}</summary><div>{body_html}</div></details>"


CSS = """
:root { --c-action:#e8590c; --c-good:#2f9e44; --c-caution:#e8a400; --c-bad:#e03131; --c-opp:#9c36b5; --c-neutral:#868e96; }
.u-ring { --p:0; --s:120px; width:var(--s); aspect-ratio:1; border-radius:50%; display:grid; place-items:center; flex:none;
  background:radial-gradient(closest-side, var(--card, #1b1b19) 79%, transparent 80% 100%),
             conic-gradient(var(--tone) calc(var(--p) * 1%), color-mix(in srgb, var(--fg, #ddd) 12%, transparent) 0); }
.u-ring span { text-align:center; line-height:1; } .u-ring b { display:block; font-size:calc(var(--s) * .26); font-weight:800; }
.u-ring b small { font-size:.5em; color:var(--fg2, #aaa); font-weight:700; } .u-ring i { font-style:normal; font-size:11.5px; color:var(--fg2, #aaa); }
.u-ring, .u-trend, .u-spark, .u-insight { --tone:var(--c-neutral); }
.action { --tone:var(--c-action); } .good { --tone:var(--c-good); } .caution { --tone:var(--c-caution); }
.bad { --tone:var(--c-bad); } .opp { --tone:var(--c-opp); } .neutral { --tone:var(--c-neutral); }
.u-trend { display:inline-flex; gap:4px; align-items:baseline; font-size:12.5px; font-weight:700; padding:2px 8px; border-radius:999px;
  color:var(--tone); background:color-mix(in srgb, var(--tone) 15%, transparent); font-variant-numeric:tabular-nums; }
.u-trend small { font-weight:500; color:var(--fg2, #aaa); }
.u-metric { display:grid; gap:2px; } .u-metric .l { font-size:12.5px; color:var(--fg2, #aaa); }
.u-metric .v { font-size:26px; font-weight:800; line-height:1.1; font-variant-numeric:tabular-nums; }
.u-metric.big .v { font-size:clamp(40px, 6vw, 60px); letter-spacing:-.02em; } .u-metric .s { font-size:12.5px; color:var(--muted, #888); }
.u-spark { width:100%; height:40px; display:block; } .u-spark polyline { fill:none; stroke:var(--tone); stroke-width:2.2;
  vector-effect:non-scaling-stroke; stroke-linejoin:round; stroke-linecap:round; } .u-spark .a { fill:var(--tone); opacity:.14; }
.u-ev { display:flex; gap:8px; align-items:center; margin:6px 0 0; font-size:12.5px; color:var(--fg2, #aaa); }
.u-ev .bars { display:inline-flex; gap:2px; align-items:flex-end; } .u-ev .bars i { width:4px; border-radius:1px; background:color-mix(in srgb, var(--fg, #ddd) 20%, transparent); }
.u-ev .bars i:nth-child(1) { height:6px; } .u-ev .bars i:nth-child(2) { height:9px; } .u-ev .bars i:nth-child(3) { height:12px; }
.u-ev .bars i.on { background:var(--fg2, #aaa); } .u-ev.insufficient { color:var(--muted, #888); }
.u-insight { border-radius:14px; padding:14px 16px; background:color-mix(in srgb, var(--tone) 10%, var(--card, #1b1b19));
  border:1px solid color-mix(in srgb, var(--tone) 35%, transparent); display:grid; gap:4px; }
.u-insight .k { margin:0; font-size:11.5px; text-transform:uppercase; letter-spacing:.08em; color:var(--fg2, #aaa); font-weight:700; }
.u-insight .t { margin:0; font-size:17px; font-weight:700; } .u-insight .b { margin:0; color:var(--fg2, #aaa); font-size:14.5px; }
.u-btn { display:inline-flex; align-items:center; justify-content:center; gap:8px; padding:10px 18px; border-radius:12px; font-weight:700;
  text-decoration:none; font-size:15px; color:var(--fg, #eee); background:color-mix(in srgb, var(--fg, #eee) 6%, transparent);
  border:1px solid var(--line, #333); min-height:44px; box-sizing:border-box; }
.u-btn.go { background:var(--c-action); border-color:var(--c-action); color:#fff; } .u-btn:focus-visible { outline:2px solid #ffc078; outline-offset:2px; }
.u-more > summary { cursor:pointer; color:var(--accent, #f59331); font-weight:600; font-size:14px; padding:6px 0; list-style:none; }
.u-more > summary::-webkit-details-marker { display:none; } .u-more > summary::after { content:" ›"; }
.u-more[open] > summary::after { content:" ⌄"; } .u-more > div { padding:4px 0 8px; color:var(--fg2, #aaa); font-size:14.5px; }
"""


# ---------------------------------------------------------------- secondary navigation
# A page's own views, under its heading: links (so each view has an address, and Back and Forward work), one selected.
# The sidebar picks the destination; this picks the view inside it. The page script shows the parts marked for the view.


def subnav(panel: str, views: list[tuple[str, str]], label: str) -> str:
    """views: (key, label); the first is the default. A view keyed "all" shows every part."""
    if len(views) < 2:
        return ""
    links = "".join(f"<a class='sn-t' role='tab' href='#{panel}/{k}' data-sub='{k}' aria-selected='{'true' if i == 0 else 'false'}'>{html.escape(t)}</a>"
                    for i, (k, t) in enumerate(views))
    return f"<nav class='subnav' data-subnav='{panel}' role='tablist' aria-label='{html.escape(label, quote=True)}'>{links}</nav>"


def subview(key: str, body: str, first: bool = False) -> str:
    """One view's content. It adds no box of its own: its sections lay out as if they sat directly in the page."""
    return f"<div class='subv' data-sv='{key}'{'' if first else ' hidden'}>{body}</div>" if body else ""


SUBNAV_CSS = """
.subnav { position:sticky; top:0; z-index:20; display:flex; gap:8px; overflow-x:auto; scrollbar-width:none; margin:0 0 18px; padding:10px 0;
  background:var(--bg); border-bottom:1px solid var(--line); grid-column:1 / -1; }
.subnav::-webkit-scrollbar { display:none; }
.sn-t { flex:none; display:inline-flex; align-items:center; min-height:44px; box-sizing:border-box; padding:0 20px; font-size:16px; font-weight:700;
  color:var(--fg); text-decoration:none; white-space:nowrap; border-radius:999px; border:1.5px solid var(--line2, #505050);
  background:var(--card); transition:background .12s, border-color .12s; }
.sn-t:hover { border-color:var(--accent, #f59331); background:color-mix(in srgb, var(--accent, #f59331) 14%, var(--card)); }
.sn-t[aria-selected='true'] { color:#fff; background:var(--c-action, #e8590c); border-color:var(--c-action, #e8590c);
  box-shadow:0 2px 12px color-mix(in srgb, var(--c-action, #e8590c) 45%, transparent); }
.sn-t:focus-visible { outline:2px solid var(--fg); outline-offset:2px; }
.sn-t small { font-weight:700; color:var(--fg2); margin-left:8px; font-size:13px; }
.sn-t[aria-selected='true'] small { color:#fff; opacity:.85; }
.subv { display:contents; } [data-sv][hidden] { display:none !important; }
.sv-next { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 240px), 1fr)); gap:12px; }
.sv-next a { display:grid; gap:2px; padding:12px 16px; border-radius:14px; border:1px solid var(--line); background:var(--card); color:var(--fg); text-decoration:none; }
.sv-next a:hover { border-color:var(--line2, #505050); } .sv-next b { font-size:15.5px; } .sv-next span { font-size:13.5px; color:var(--fg2); }
.sv-next i { font-style:normal; color:var(--c-action, #e8590c); font-weight:700; font-size:13.5px; margin-top:4px; }
@media (max-width:640px) { .subnav { gap:6px; } .sn-t { padding:0 14px; font-size:15px; } }
"""


CSS += SUBNAV_CSS
