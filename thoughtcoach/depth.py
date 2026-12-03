"""How far you took your lines: the longest LEGAL line among what you recorded before a move.

Breadth counts how many candidates you recorded. Depth asks what you did with them: a candidate followed by their reply,
or by your own next move, is a line of two; and so on. Every step is played on a board, in the order it was recorded,
and counts only if it is a legal move in the position the line has reached:

  their reply      you draw or say your move, then theirs: legal for them after yours
  your next move   the piece that just moved carries on: legal for you once they have had a move

So "our move, their move, our move", drawn back and forth or said out loud, is a line of three. Several separate
candidates from the position on the board are breadth, not depth, and a marked square with no move is neither.

    of_window(window) -> {"cands": n, "followed": k, "longest": L, "line": "Rxb2 Kxb2 Re2+"} | None

What the research found (7 strong players, 7,512 decisions; depth_validate, December 2026), which sets how this is used:
  - follow-through (the share of your candidates taken a move further) is very stable for a player: one half of their
    games predicts the other at r = 0.95, and 0.84 with ten games a side;
  - across players it goes with breadth (r = 0.92): players who record more candidates also take them further, so it
    is a tendency shown next to breadth, not a second axis of the style map;
  - within the same thinking time, deeper decisions did not go wrong less often. Nothing here says deeper is better.
"""

from __future__ import annotations

import chess

CAP = 160  # lines kept while reading one decision (the newest), so a long think stays quick to read
DEEP = 3   # a line this long or longer is "deep"
# Follow-through among strong players (candidates taken further / candidates, pooled over a player's decisions, the way
# counts() does it), each player counted once: their average, and the lowest and highest of the six (recounted 3 December 2026).
CENTRE = 0.52
MASTER_RANGE = (0.39, 0.64)


def lines_of(shapes: list[dict], fen: str) -> tuple[dict[str, list[str]], int]:
    """({your candidate (uci): its longest legal line, as SAN}, how many of their ideas were recorded)."""
    try:
        root = chess.Board(fen)
    except ValueError:
        return {}, 0
    items = sorted((s for s in shapes if s.get("from") and s.get("to")), key=lambda s: s.get("drawn_s") or 0)
    lines: list[tuple[chess.Board, list[str], str | None]] = []   # (board after the line, its moves, the candidate it starts with)
    cands: dict[str, list[str]] = {}
    theirs: set[str] = set()
    for s in items:
        try:
            a, b = chess.parse_square(s["from"]), chess.parse_square(s["to"])
        except ValueError:
            continue

        def find(bb: chess.Board) -> chess.Move | None:
            return next((x for x in bb.legal_moves if x.from_square == a and x.to_square == b), None)

        extended = False
        for board, sans, key in list(lines):
            for again in (False, True):   # their reply to the line's last move, or the same piece carrying on
                bb = board.copy(stack=1)
                if again:
                    if bb.is_check() or not bb.move_stack or bb.peek().to_square != a:
                        continue
                    bb.push(chess.Move.null())
                mv = find(bb)
                if mv is None:
                    continue
                line = sans + [("… " if again else "") + bb.san(mv)]
                bb.push(mv)
                lines.append((bb, line, key))
                extended = True
                if key and len(line) > len(cands[key]):
                    cands[key] = line
                break
        mv = find(root)
        if mv is not None:   # a candidate of your own, from the position on the board
            bb = root.copy(stack=False)
            san = bb.san(mv)
            bb.push(mv)
            cands.setdefault(mv.uci(), [san])
            lines.append((bb, [san], mv.uci()))
        elif not extended and not root.is_check():
            bb = root.copy(stack=False)
            bb.push(chess.Move.null())
            mv = find(bb)
            if mv is not None:   # their idea: what they would play if it were their move
                theirs.add(mv.uci())
                san = bb.san(mv)
                bb.push(mv)
                lines.append((bb, [san], None))
        if len(lines) > CAP:
            lines = lines[-CAP:]
    return cands, len(theirs)


def of_window(window: dict | None) -> dict | None:
    """One decision: how many candidates you recorded, how many you took a move further, and your longest line."""
    if not window or not window.get("shapes") or not window.get("fen"):
        return None
    cands, _ = lines_of(window["shapes"], window["fen"])
    if not cands:
        return None
    best = max(cands.values(), key=len)
    return {"cands": len(cands), "followed": sum(len(v) >= 2 for v in cands.values()), "longest": len(best),
            "line": " ".join(best) if len(best) >= 2 else ""}


def counts(report: dict) -> tuple[int, int]:
    """(candidates taken a move further, candidates) over one game's decisions, outside time trouble."""
    tt = (report.get("thresholds") or {}).get("time_trouble", 30)
    k = n = 0
    for m in report.get("moves", []):
        d = m.get("depth")
        if not d or m.get("skipped") or (m.get("clock_before") is not None and m["clock_before"] < tt):
            continue
        k, n = k + d["followed"], n + d["cands"]
    return k, n


def words(d: dict | None) -> str:
    """A decision's depth in a sentence, for the review."""
    if not d:
        return ""
    if d["longest"] < 2:
        return ("The one candidate recorded stops at the first move." if d["cands"] == 1 else
                f"None of the {d['cands']} candidates recorded goes past the first move.")
    return (f"{d['longest']} moves: {d['line']}."
            + (f" {d['followed']} of {d['cands']} candidates taken a move further." if d["cands"] > 1 else ""))
