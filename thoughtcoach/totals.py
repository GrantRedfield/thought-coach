"""How much thinking has been recorded: arrows drawn and words said, counted from the saved reviews.

One small file per player (data/<user>/totals.json: games, arrows, words), written whenever their home page is
written. The site adds them up for the front page (handler.totals), leaving out players whose sharing switch is
off, and publishes nothing for fewer than consent.MIN_PLAYERS people. Counts only: no game, move or word is kept.
"""
from __future__ import annotations

import json
from pathlib import Path


def arrows(thinking: dict | None) -> int:
    """Arrows drawn in one game (a circle on one square is not an arrow; hovers and pick-ups are not drawn)."""
    windows = (thinking or {}).get("windows") or []
    windows = windows.values() if isinstance(windows, dict) else windows
    return sum(1 for w in windows for s in w.get("shapes") or []
               if s.get("source") == "arrow" and s.get("from") != s.get("to"))


def words(transcript: dict | list | None) -> int:
    """Words said in one game, from its transcript."""
    segments = transcript.get("segments") if isinstance(transcript, dict) else transcript
    return sum(len(str(s.get("text") or "").split()) for s in segments or [] if isinstance(s, dict))


def of_player(out: Path) -> dict:
    """{"games", "arrows", "words"} over every saved review in this folder."""
    def read(p: Path):
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        except (OSError, ValueError):
            return None

    total = {"games": 0, "arrows": 0, "words": 0}
    for gp in out.glob("*.gaps.json"):
        gid = gp.name.split(".")[0]
        total["games"] += 1
        total["arrows"] += arrows(read(out / f"{gid}.thinking.json"))
        total["words"] += words(read(out / f"{gid}.transcript.json"))
    return total
