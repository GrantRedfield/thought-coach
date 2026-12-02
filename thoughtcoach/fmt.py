"""How win probabilities are shown: as percentages (stored as 0-1 fractions everywhere else)."""
import math


def pct(x: float | None) -> str:
    """0.534 -> '53%'; below 1% one decimal ('0.4%'). Differences are percentage points."""
    if x is None:
        return "?"
    v = x * 100
    if v != 0 and abs(v) < 1:
        return f"{v:.1f}%"
    return f"{whole(x)}%"


def whole(x: float) -> int:
    """A 0-1 fraction as a whole percentage, halves rounded up: 0.385 -> 39. One rule for every page and for the
    scripts in them (JavaScript's Math.round does the same), so the same win chance never shows as 38% in one place
    and 39% in another. (Python's own round() sends halves to the even number: 38.)"""
    v = x * 100
    return int(math.copysign(math.floor(abs(v) + 0.5), v))


def pts(x: float | None) -> str:
    """A difference between two win chances, in percentage points: 0.218 -> '22 points'."""
    if x is None:
        return "?"
    n = abs(whole(x))
    return f"{n} point{'' if n == 1 else 's'}"


def pts_between(before: float, after: float) -> str:
    """The change as the reader sees it: 90% → 68% is 22 points, whatever the decimals were."""
    n = abs(whole(before) - whole(after))
    return f"{n} point{'' if n == 1 else 's'}"


def went(before: float | None, after: float | None) -> str:
    """How a win chance changed, shown as where it went: '80% → 16%' (never as a difference)."""
    return f"{pct(before)} → {pct(after)}"


def move_went(m: dict) -> str:
    """'80% → 16%' for one move (anything with wp_before / wp_after)."""
    return went(m.get("wp_before"), m.get("wp_after"))


# ---------------------------------------------------------------- accuracy
# How well a set of moves kept your winning chances, on the same scale as lichess's accuracy:
# 100% = no move gave any away. Each move's score comes from the win chance it lost (lichess's
# AccuracyPercent curve); a set's is the average of the plain and the harmonic mean of those, so one
# blunder pulls it down more than a plain average would (lichess blends the same two means with its
# own weighting, so the numbers are close to lichess's but not always identical).
ACCURACY_EXPLAIN = ("How well your moves kept your winning chances, like lichess's accuracy score. "
                    "100% = no move gave any away; one blunder pulls it down a lot.")


def move_accuracy(loss: float) -> float:
    """One move's accuracy (0-100) from the win chance it lost (0-1)."""
    a = 103.1668 * math.exp(-0.04354 * max(0.0, loss) * 100) - 3.1669 + 1  # lichess adds 1 for engine noise
    return max(0.0, min(100.0, a))


def accuracy(losses) -> float | None:
    """Accuracy (0-1) of a set of moves, from the win chance each lost."""
    accs = [move_accuracy(x) for x in losses if x is not None]
    if not accs:
        return None
    plain = sum(accs) / len(accs)
    harmonic = len(accs) / sum(1 / max(a, 1.0) for a in accs)
    return (plain + harmonic) / 2 / 100


def acc(x: float | None) -> str:
    """0.873 -> '87%'."""
    return "?" if x is None else f"{x * 100:.0f}%"


def avg_went(moves: list[dict]) -> str:
    """A set of moves as its accuracy: '87% accuracy'."""
    return f"{acc(accuracy(m.get('wp_loss') for m in moves))} accuracy"


def spct(x: float | None, minus: str = "-") -> str:
    """Signed: +3%, -28%, 0% (minus can be '&minus;' or '−' for HTML)."""
    if x is None:
        return "?"
    if round(x * 1000) == 0:
        return "0%"
    return ("+" if x > 0 else minus) + pct(abs(x))


# ---------------------------------------------------------------- light / dark
# Pages open dark (data-theme="dark" on <html>, so it holds even where scripts don't run); the
# corner button switches to light and back, remembered per browser.
# [hidden] always wins: a component styled display:grid/flex otherwise stays visible when a script hides it
# (the donation card's "Not now" did nothing because of this).
# "Practice this position" links to your own games' positions (/puzzles/#game/<game>-<ply>): a position can be left
# out of your training set after the page was made (a deeper engine check disagreed with the review). Hide those
# links rather than send you to a page that says so. Your positions come from /api/training (signed in only).
PRACTICE_GUARD = """<script>(function () {
  // Opening a game's story or review marks it as seen (in this browser): the home page then leads with training.
  try { var g = /[/]games[/]([A-Za-z0-9]{8})([/]|$)/.exec(location.pathname);
    if (g) { var s = JSON.parse(localStorage.getItem('tc-seen') || '[]'); if (s.indexOf(g[1]) < 0) { s.push(g[1]);
      localStorage.setItem('tc-seen', JSON.stringify(s.slice(-200))); } } } catch (e) {}
  var ids = null;
  function sweep() {
    if (!ids) return;
    document.querySelectorAll('a[href*="/puzzles/#game/"]').forEach(function (a) {
      var m = /#game[/]([A-Za-z0-9_-]+)/.exec(a.getAttribute('href'));
      if (m && !ids[m[1]]) { var w = a.closest('.cl-line, .end') || a; if (w.classList && w.classList.contains('end')) a.hidden = true; else w.hidden = true; }
    });
  }
  fetch('/api/training', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (t) {
    if (!t || !t.positions) return;
    ids = {}; t.positions.forEach(function (p) { ids[p.id] = 1; });
    sweep(); new MutationObserver(sweep).observe(document.documentElement, { childList: true, subtree: true });
  }).catch(function () {});
})();</script>"""

THEME_HEAD = """<style>[hidden] { display:none !important; }</style><script src="/me.js" defer></script>""" + PRACTICE_GUARD
THEME_BUTTON = ""  # (the light/dark switch is gone: the site is dark only)


# ---------------------------------------------------------------- page links
# Where the pages live: "" on your own PC (/games/<id>); the hosted service puts each player's
# pages under "/u/<lichess id>" and sets this before rendering.
SITE = {"base": ""}


def _base() -> str:
    """The base, always a site path. Git Bash on Windows rewrites an argument like "/u/alice" into "U:/alice", and
    pages built that way linked to a drive (2026-11-24): turn any "X:/..." back into "/x/..."."""
    b = SITE["base"] or ""
    if len(b) >= 3 and b[0].isalpha() and b[1:3] in (":/", ":\\"):
        b = "/" + b[0].lower() + "/" + b[3:].replace("\\", "/")
    return b.rstrip("/")


def home_url() -> str:
    return _base() + "/"


def game_url(gid: str, story: bool = False) -> str:
    return f"{_base()}/games/{gid}" + ("/story" if story else "")
