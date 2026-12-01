"""What is typical at your rating: a few clock and conversion measures from public rated rapid games on lichess
(benchmarks.json: 100 players in each of five rating bands, pooled; no names, no games), and the same measures
counted in your own reviewed games so the two can sit side by side.

They describe what players at a rating usually do, not what is best. Rapid only: that is what the sample is.
"""

from __future__ import annotations

import html
import json
import statistics
from pathlib import Path

DATA = Path(__file__).with_name("benchmarks.json")
BANDS = [(0, 1400, "u1400", "under 1400"), (1400, 1700, "1400", "1400 to 1700"), (1700, 2000, "1700", "1700 to 2000"),
         (2000, 2300, "2000", "2000 to 2300"), (2300, 9999, "2300", "2300 and above")]
WINNING = 0.80  # "clearly winning": the engine's win chance after one of your moves
LOW_S, LOW_SHARE = 60, 0.10  # a low clock (as in noticed.py)
MIN_GAMES, MIN_CHANCES = 5, 5  # your games, and your winning positions, before a comparison is shown
# key: (what it is, how a value is written, what "more than most" means for you)
MEASURES = {
    "early_spender": ("Clock used by move 20", "pct", "you spend more of your clock early", "you keep more of your clock for later"),
    "time_trouble": ("Games that reached a low clock", "share", "you run low on time more often", "time trouble is rarer for you"),
    "left_at_end": ("Clock left at your last move", "pct", "you finish with time you could have spent on the hard moves", "you use nearly all your time"),
    "converted": ("Winning positions you won", "pct", "you close out won games more reliably", "more of your won positions slip"),
}


# Accuracy by clock remaining: the share of your starting time left when you moved, from a full clock to nearly none.
CLOCK_STEPS = [(0.75, 9.9, "75%+"), (0.50, 0.75, "50–75%"), (0.30, 0.50, "30–50%"), (0.15, 0.30, "15–30%"), (0.05, 0.15, "5–15%"),
               (-1, 0.05, "under 5%")]
SKIP_OPENING = 8  # moves left out: the opening is played from memory, fast, by everyone
MIN_STEP = 12  # your moves in a step before it gets a point


def step_of(share: float) -> int:
    share = min(9.0, max(0.0, share))  # an increment can push a clock past its start; nothing goes below zero
    return next(i for i, (lo, hi, _) in enumerate(CLOCK_STEPS) if lo <= share < hi)


def _e(x) -> str:
    return html.escape(str(x), quote=True)


_cache: dict | None = None


def load() -> dict:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(DATA.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _cache = {}
    return _cache


def band_of(rating: float | None) -> tuple[str, str] | None:
    if not rating:
        return None
    return next(((key, label) for lo, hi, key, label in BANDS if lo <= rating < hi), None)


def game_measures(clocks: list[float], base: float, curve: list[float], won: bool) -> dict:
    """One game's values. clocks: your clock after each of your moves (seconds); curve: your win chance after each of
    your moves; won: you won. A measure that doesn't apply to the game is absent."""
    out = {}
    if base and len(clocks) >= 10:
        low = max(LOW_S, LOW_SHARE * base)
        out["time_trouble"] = float(any(c < low for c in clocks[:-1]))
        out["early_spender"] = max(0.0, 1 - clocks[min(len(clocks) - 1, 19)] / base)
        out["left_at_end"] = max(0.0, clocks[-1] / base)
    if len(curve) >= 15 and max(curve) >= WINNING:
        out["converted"] = float(won)
    return out


def yours(games: list[dict]) -> dict:
    """Your reviewed games counted the same way: per measure (value, how many games or positions it rests on)."""
    rows, ratings = [], []
    for g in games:
        rep, an = g["report"], g.get("analysis") or {}
        mine = rep["game"].get("my_color") == "white"
        ms = [m for m in an.get("moves", []) if not m.get("skipped")]
        try:
            base = float(str(rep["game"].get("time_control") or "").split("+")[0])
        except ValueError:
            base = 0.0
        clocks = [m["clock_after"] for m in ms if m.get("clock_after") is not None]
        curve = [m["wp_after"] for m in ms if m.get("wp_after") is not None]
        res = rep["game"].get("result")
        rows.append(game_measures(clocks, base, curve, res == ("1-0" if mine else "0-1")))
        elo = rep["game"].get("white_elo" if mine else "black_elo")
        if str(elo or "").isdigit():
            ratings.append(int(elo))
    out = {}
    for key in MEASURES:
        v = [r[key] for r in rows if key in r]
        if v:
            out[key] = (sum(v) / len(v), len(v), sum(v))
    out["rating"] = statistics.median(ratings) if ratings else None
    return out


def your_curve(games: list[dict]) -> list[tuple[float | None, int]]:
    """Your accuracy in each clock step (accuracy 0-1 or None, how many moves it rests on)."""
    from .fmt import accuracy

    losses = [[] for _ in CLOCK_STEPS]
    for g in games:
        rep_ = g["report"]
        try:
            base = float(str(rep_["game"].get("time_control") or "").split("+")[0])
        except ValueError:
            continue
        for m in rep_.get("moves", []):
            c = m.get("clock_before")
            if not base or m.get("skipped") or c is None or m.get("wp_loss") is None or m["move_number"] <= SKIP_OPENING:
                continue
            losses[step_of(c / base)].append(m["wp_loss"])
    return [(accuracy(v) if len(v) >= MIN_STEP else None, len(v)) for v in losses]


def clock_chart(games: list[dict]) -> str:
    """Accuracy against clock remaining: your line over the band where the middle half of players at your rating sit."""
    data = load()
    y = yours(games)
    band = band_of(y.get("rating"))
    curve = (data.get("clock_curve") or {}).get(band[0]) if band else None
    mine = your_curve(games)
    if not curve or sum(1 for a, _ in mine if a is not None) < 2:
        return ""
    W, H, L, R_, T, B = 720, 300, 78, 54, 22, 58
    lo = min([c["p25"] for c in curve if c] + [a for a, _ in mine if a is not None]) - 0.03
    lo = max(0.3, min(lo, 0.85))
    X = lambda i: L + (W - L - R_) * i / (len(CLOCK_STEPS) - 1)  # noqa: E731
    Y = lambda v: T + (H - T - B) * (1 - (min(1.0, max(lo, v)) - lo) / (1 - lo))  # noqa: E731
    have = [(i, c) for i, c in enumerate(curve) if c]
    poly = " ".join(f"{X(i):.1f},{Y(c['p75']):.1f}" for i, c in have) + " " + " ".join(f"{X(i):.1f},{Y(c['p25']):.1f}" for i, c in reversed(have))
    mid = " ".join(f"{X(i):.1f},{Y(c['mid']):.1f}" for i, c in have)
    pts = [(i, a, n) for i, (a, n) in enumerate(mine) if a is not None]
    line = " ".join(f"{X(i):.1f},{Y(a):.1f}" for i, a, _ in pts)
    grid = "".join(f"<line class='g' x1='{L}' x2='{W - R_}' y1='{Y(v):.1f}' y2='{Y(v):.1f}'/><text class='ax' x='{L - 8}' y='{Y(v) + 4:.1f}' text-anchor='end'>{v:.0%}</text>"
                   for v in (0.5, 0.6, 0.7, 0.8, 0.9, 1.0) if v >= lo)
    xs = "".join(f"<text class='ax' x='{X(i):.1f}' y='{H - B + 20}' text-anchor='middle'>{_e(label)}</text>" for i, (_, _, label) in enumerate(CLOCK_STEPS))
    dots = "".join(f"<circle class='you' cx='{X(i):.1f}' cy='{Y(a):.1f}' r='6'><title>{a:.0%} over {n} moves</title></circle>"
                   f"<text class='n' x='{X(i):.1f}' y='{Y(a) - 12:.1f}' text-anchor='middle'>{a:.0%}</text>" for i, a, n in pts)
    # a plain reading: with plenty of clock against a low one, you next to your band
    def avg(idx, of):
        v = [of(i) for i in idx if of(i) is not None]
        return sum(v) / len(v) if v else None
    m_of = lambda i: mine[i][0]  # noqa: E731
    b_of = lambda i: curve[i]["mid"] if curve[i] else None  # noqa: E731
    you_hi, you_lo, b_hi, b_lo = avg((0, 1), m_of), avg((3, 4, 5), m_of), avg((0, 1), b_of), avg((3, 4, 5), b_of)
    read = ""
    if None not in (you_hi, you_lo, b_hi, b_lo):
        mine_drop, their_drop = you_hi - you_lo, b_hi - b_lo
        if mine_drop - their_drop >= 0.04:
            read = (f"Your accuracy falls by {mine_drop * 100:.0f} points from a full clock to a low one; at your rating it "
                    f"falls by about {their_drop * 100:.0f}. The clock costs you more than most.")
        elif their_drop - mine_drop >= 0.04:
            read = (f"Your accuracy falls by {max(0, mine_drop) * 100:.0f} points as the clock runs down; at your rating it falls by "
                    f"about {their_drop * 100:.0f}. You hold up better than most with little time.")
        else:
            read = "Your accuracy follows the clock about the way it does for players at your rating."
    elif you_hi is not None and b_hi is not None:
        read = "Not enough of your moves with a low clock yet to compare how you hold up."
    low_n = sum(mine[i][1] for i in (3, 4, 5) if mine[i][0] is not None)
    if you_lo is not None and low_n < 60:
        read += f" That rests on {low_n} of your moves with a low clock, so treat it as an early sign."
    moves = sum(n for _, n in mine)
    return ("<div class='bkchart'><p class='l'>Accuracy by clock remaining</p>"
            f"<svg viewBox='0 0 {W} {H}' role='img' aria-label='Your accuracy at each level of clock remaining, next to players at your rating'>"
            f"{grid}<polygon class='band' points='{poly}'/><polyline class='mid' points='{mid}'/>"
            f"<polyline class='yl' points='{line}'/>{dots}{xs}"
            f"<text class='ax axt' x='{(L + W - R_) / 2:.0f}' y='{H - 8}' text-anchor='middle'>share of your starting time left when you moved</text></svg>"
            "<p class='axp'>Across: share of your starting time left when you moved</p>"
            "<p class='key'><span><i class='ky'></i>you</span><span><i class='kb'></i>middle half of players at your rating</span>"
            "<span><i class='km'></i>their typical</span></p>"
            f"<p class='s'>{_e(read)}</p><p class='bksrc'>From {moves} of your moves after move {SKIP_OPENING}; a point needs {MIN_STEP} moves. "
            "Later in a game the positions differ too, so part of any drop is the position and not the clock.</p></div>")


def compare(key: str, mine: tuple, band: dict) -> dict | None:
    """You against your band on one measure: where you sit, and a plain reading. None when there's too little of
    yours or no benchmark."""
    b = (band or {}).get(key)
    if not b or mine is None:
        return None
    value, n, k = mine
    if n < (MIN_CHANCES if key == "converted" else MIN_GAMES):
        return None
    lo, mid, hi = b["p25"], b["mid"], b["p75"]
    _, _, more, less = MEASURES[key]
    thin = n < 15
    if lo <= value <= hi:
        read, side = "About the same as players at your rating.", 0
    else:
        side = 1 if value > hi else -1
        lead = "More than most at your rating" if side > 0 else "Less than most at your rating"
        read = f"{lead}: {more if side > 0 else less}."
    if thin and side:
        read += f" On {n} {'positions' if key == 'converted' else 'games'}, that's too few to be sure."
    return {"value": value, "n": n, "k": k, "lo": lo, "mid": mid, "hi": hi, "side": side, "read": read}


def _fmt(key: str, x: float) -> str:
    return f"{x:.0%}"


def tile(key: str, c: dict) -> str:
    """One measure as a tile: your number, a bar with the middle half of your band and you on it, one sentence."""
    label, kind, _, _ = MEASURES[key]
    top = max(c["hi"] * 1.25, c["value"] * 1.1, 0.5 if kind == "share" else 0.6, 0.01)
    top = min(1.0, top)
    x = lambda v: max(1.0, min(99.0, v / top * 100))  # noqa: E731
    count = (f"{int(c['k'])} of {c['n']}" if key in ("time_trouble", "converted") else _fmt(key, c["value"]))
    sub = (f"{_fmt(key, c['value'])} · {c['n']} winning position{'s' * (c['n'] != 1)}" if key == "converted" else
           f"{c['n']} games" if key == "time_trouble" else f"of your starting time · {c['n']} games")
    return (f"<div class='bk'><span class='l'>{_e(label)}</span><p class='v'><b>{count}</b><span>{_e(sub)}</span></p>"
            f"<div class='bkbar' role='img' aria-label='You {_fmt(key, c['value'])}; players at your rating typically {_fmt(key, c['mid'])}'>"
            f"<i class='band' style='left:{x(c['lo']):.1f}%;width:{max(1.5, x(c['hi']) - x(c['lo'])):.1f}%'></i>"
            f"<i class='mid' style='left:{x(c['mid']):.1f}%'><span>at your rating: {_fmt(key, c['mid'])}</span></i>"
            f"<i class='you' style='left:{x(c['value']):.1f}%'><span>You</span></i></div>"
            f"<p class='s'>{_e(c['read'])}</p></div>")


def section(games: list[dict]) -> tuple[str, str]:
    """(the converting-winning-positions block, the clock tiles) for Progress; each "" when there's nothing to compare."""
    data = load()
    if not data or not games:
        return "", ""
    y = yours(games)
    band = band_of(y.get("rating"))
    if not band or band[0] not in data.get("bands", {}):
        return "", ""
    b = data["bands"][band[0]]
    made = {k: compare(k, y.get(k), b) for k in MEASURES}
    note = (f"<p class='bksrc'>Players at your rating ({_e(band[1])}): {data.get('players_per_band', 100)} players' public rated rapid "
            "games on lichess. The grey band is where the middle half of them sit. It shows what is typical, not what is best.</p>")
    conv = ""
    if made["converted"]:
        conv = ("<section class='pbench'><h2>Converting winning positions</h2><p class='cap'>Games where the engine had you clearly "
                f"winning ({WINNING:.0%} or better) at some point: how many you won.</p><div class='bkgrid one'>{tile('converted', made['converted'])}</div>{note}</section>")
    clock = "".join(tile(k, made[k]) for k in ("early_spender", "time_trouble", "left_at_end") if made[k])
    clock = (f"<div class='bkgrid'>{clock}</div>{clock_chart(games)}{note}" if clock else "")
    return conv, clock


def slipped(report: dict, analysis: dict) -> str | None:
    """For a Game Story: if you were clearly winning in this game and didn't win it, one plain line with the clock at
    that moment and how often players at your rating let one slip. None otherwise."""
    mine = report["game"].get("my_color") == "white"
    res = report["game"].get("result")
    if res not in ("1-0", "0-1", "1/2-1/2") or res == ("1-0" if mine else "0-1"):
        return None
    ms = [m for m in analysis.get("moves", []) if not m.get("skipped") and m.get("wp_after") is not None]
    top = max(ms, key=lambda m: m["wp_after"], default=None)
    if not top or top["wp_after"] < WINNING or len(ms) < 15:
        return None
    line = (f"You were clearly winning at move {top['move_number']} ({top['wp_after']:.0%}) and the game ended in a "
            f"{'draw' if res == '1/2-1/2' else 'loss'}.")
    elo = report["game"].get("white_elo" if mine else "black_elo")
    band = band_of(int(elo)) if str(elo or "").isdigit() else None
    b = (load().get("bands", {}).get(band[0]) if band else None) or {}
    if b.get("converted"):
        line += f" Players at your rating let about {1 - b['converted']['mid']:.0%} of their winning positions slip."
    c = top.get("clock_after")
    if c is not None:
        try:
            base = float(str(report["game"].get("time_control") or "").split("+")[0])
        except ValueError:
            base = 0.0
        low = base and c < max(LOW_S, LOW_SHARE * base)
        line += f" Your clock then: {int(c // 60)}:{int(c % 60):02d}" + (", so time was short." if low else ", so time wasn't the reason.")
    return line


CSS = """
.bkgrid { display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 290px), 1fr)); gap:14px; } .bkgrid.one { grid-template-columns:minmax(0, 640px); }
.bk { display:grid; gap:4px; align-content:start; padding:18px 20px; border-radius:16px; background:var(--card); border:1px solid var(--line); }
.bk .l { font-size:14px; color:var(--fg2); } .bk .v { margin:0; display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; }
.bk .v b { font-size:30px; line-height:1.05; font-variant-numeric:tabular-nums; } .bk .v span { font-size:13px; color:var(--muted); }
.bkbar { position:relative; height:12px; border-radius:6px; background:color-mix(in srgb, var(--fg) 8%, transparent); margin:26px 0 24px; }
.bkbar i { position:absolute; font-style:normal; } .bkbar .band { top:0; height:100%; border-radius:6px; background:color-mix(in srgb, var(--fg2) 42%, transparent); }
.bkbar .mid { top:-4px; width:2px; height:20px; background:var(--fg2); } .bkbar .mid span { position:absolute; top:22px; left:50%; transform:translateX(-50%); white-space:nowrap; font-size:12px; color:var(--fg2); }
.bkbar .you { top:-5px; width:22px; height:22px; margin-left:-11px; border-radius:50%; background:var(--c-action, #e8590c); box-shadow:0 0 0 3px var(--card); }
.bkbar .you span { position:absolute; top:-21px; left:50%; transform:translateX(-50%); font-size:12.5px; font-weight:800; color:var(--fg); }
.bkchart { margin:14px 0 0; padding:18px 20px; border-radius:16px; background:var(--card); border:1px solid var(--line); }
.bkchart .l { margin:0 0 6px; font-size:14px; color:var(--fg2); } .bkchart svg { display:block; width:100%; max-width:860px; height:auto; }
.bkchart .g { stroke:color-mix(in srgb, var(--fg) 10%, transparent); stroke-width:1; } .bkchart .ax { fill:var(--muted); font-size:12.5px; }
.bkchart .band { fill:color-mix(in srgb, var(--fg2) 30%, transparent); } .bkchart .mid { fill:none; stroke:var(--fg2); stroke-width:1.5; stroke-dasharray:5 4; }
.bkchart .yl { fill:none; stroke:var(--c-action, #e8590c); stroke-width:3; stroke-linejoin:round; } .bkchart .you { fill:var(--c-action, #e8590c); stroke:var(--card); stroke-width:2.5; }
.bkchart .n { fill:var(--fg); font-size:12.5px; font-weight:700; } .bkchart .axp { display:none; margin:2px 0 6px; font-size:12.5px; color:var(--muted); }
@media (max-width:640px) { .bkchart { padding:14px 10px; } .bkchart .ax, .bkchart .n { font-size:23px; } .bkchart .axt { display:none; } .bkchart .axp { display:block; }
  .bkchart .you { r:9px; stroke-width:3; } .bkchart .yl { stroke-width:4.5; } .bkchart .mid { stroke-width:2.5; } }
.bkchart .key { display:flex; flex-wrap:wrap; gap:6px 18px; margin:6px 0 8px; font-size:13px; color:var(--fg2); } .bkchart .key i { display:inline-block; vertical-align:middle; margin-right:6px; }
.bkchart .ky { width:12px; height:12px; border-radius:50%; background:var(--c-action, #e8590c); } .bkchart .kb { width:20px; height:10px; border-radius:3px; background:color-mix(in srgb, var(--fg2) 30%, transparent); }
.bkchart .km { width:20px; border-top:2px dashed var(--fg2); } .bkchart .s { margin:0; font-size:15px; }
.bk .s { margin:0; font-size:14px; color:var(--fg2); } .bksrc { margin:10px 0 0; font-size:13px; color:var(--muted); max-width:90ch; }
"""
