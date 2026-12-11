"""Why the engine's move was better than the move played, in plain words, from what the review already holds.

No engine work and no AI call: the two saved engine lines (after its first choice, and after the move played) are
played out on a board and compared. What comes out is a few counted facts, each true of those lines:

  the result   mate, or the material each line ends with ("wins a knight for a pawn", "loses the exchange")
  the move     what the better move does at once (check, a capture, castling, a piece it newly attacks)
  the reply    what the move played allowed (their strongest reply, and what it takes)

When no material changes hands in either line the difference is positional, and this says so, with the two win
chances, rather than inventing a reason. Everything is "in the engine's line": a line is a forecast, not the game.
"""

from __future__ import annotations

import re

import chess

MIN_LOSS = 0.05   # a move that cost this much gets an explanation (the review's own line for a costly move)
DEPTH = 8         # plies of each line compared (the same number in both, so a trade is finished in both or neither)
MIN_DEPTH = 4     # ...and at least this many, or nothing is said about material (two plies can stop mid-exchange)
SHOWN = 6         # plies of a line written out (the review has both lines to step through)
NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop", chess.ROOK: "rook", chess.QUEEN: "queen",
        chess.KING: "king"}
VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}
MOVE_NO = re.compile(r"\d+\.+\s*")


def _moves(fen: str, line: str | None, limit: int = DEPTH) -> tuple[chess.Board, list[chess.Move]]:
    """The line's moves that can be played from the position (it stops at the first one that can't be read)."""
    board, out = chess.Board(fen), []
    for san in MOVE_NO.sub(" ", line or "").split()[:limit]:
        try:
            mv = board.parse_san(san)
        except ValueError:
            break
        board.push(mv)
        out.append(mv)
    return chess.Board(fen), out


def _count(board: chess.Board, side: chess.Color) -> dict[int, int]:
    return {p: len(board.pieces(p, side)) for p in VALUE}


def _a(n: int, word: str) -> str:
    if n == 1:
        return f"{'an' if word[0] in 'aeiou' else 'a'} {word}"
    return f"{ {2: 'two', 3: 'three'}.get(n, str(n))} {word}s"


def _list(pieces: dict[int, int]) -> str:
    parts = [_a(n, NAME[p]) for p, n in sorted(pieces.items(), key=lambda x: -VALUE[x[0]]) if n > 0]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def material(fen: str, moves: list[chess.Move], me: chess.Color, plies: int) -> tuple[int, str] | None:
    """What the first `plies` moves of a line do to the material, for you: (points, words). Words: "wins a knight for
    a pawn", "loses the exchange", "keeps material level". None if the line is shorter than that."""
    if len(moves) < plies or plies < 2:
        return None
    board = chess.Board(fen)
    mine0, theirs0 = _count(board, me), _count(board, not me)
    for mv in moves[:plies]:
        board.push(mv)
    mine1, theirs1 = _count(board, me), _count(board, not me)
    # a promotion shows as a pawn gone and a piece arrived: count the net change piece by piece
    net = {p: (mine1[p] - mine0[p]) - (theirs1[p] - theirs0[p]) for p in VALUE}
    points = sum(VALUE[p] * n for p, n in net.items())
    won = {p: n for p, n in net.items() if n > 0}
    lost = {p: -n for p, n in net.items() if n < 0}
    minors = lambda d: d.get(chess.KNIGHT, 0) + d.get(chess.BISHOP, 0)  # noqa: E731
    if not won and not lost:
        return 0, "keeps material level"
    if won == {chess.ROOK: 1} and minors(lost) == 1 and len(lost) == 1:
        return points, "wins the exchange (a rook for a minor piece)"
    if lost == {chess.ROOK: 1} and minors(won) == 1 and len(won) == 1:
        return points, "loses the exchange (a rook for a minor piece)"
    if points == 0:  # a bishop for a knight, and the like
        return 0, f"trades {_list(lost)} for {_list(won)}"
    if points > 0:
        return points, f"wins {_list(won)}" + (f" for {_list(lost)}" if lost else "")
    return points, f"loses {_list(lost)}" + (f" for {_list(won)}" if won else "")


def _san_line(fen: str, moves: list[chess.Move], plies: int) -> str:
    return chess.Board(fen).variation_san(moves[:plies])


def does(fen: str, move: chess.Move) -> str | None:
    """What a move does at once, where that can be said for certain: mate, check, castling, a capture, a promotion,
    or a more valuable or unprotected piece it newly attacks."""
    board = chess.Board(fen)
    me = board.turn
    piece = board.piece_at(move.from_square)
    if piece is None:
        return None
    taken = board.piece_at(move.to_square)
    if board.is_en_passant(move):
        taken = chess.Piece(chess.PAWN, not me)
    castles = board.is_castling(move)
    before = {sq for sq in board.attacks(move.from_square) if (p := board.piece_at(sq)) and p.color != me}
    board.push(move)
    if board.is_checkmate():
        return "is mate"
    bits = []
    if castles:
        bits.append("castles")
    if taken:
        bits.append(f"takes the {NAME[taken.piece_type]} on {chess.square_name(move.to_square)}")
    if move.promotion:
        bits.append(f"promotes to a {NAME[move.promotion]}")
    if board.is_check():
        bits.append("gives check")
    targets = []
    for sq in board.attacks(move.to_square):
        p = board.piece_at(sq)
        if not p or p.color == me or p.piece_type == chess.KING or sq in before:
            continue
        mover = board.piece_at(move.to_square)
        loose = not board.attackers(not me, sq)
        if VALUE[p.piece_type] > VALUE.get(mover.piece_type, 0) or (loose and p.piece_type != chess.PAWN):
            targets.append((VALUE[p.piece_type], f"the {NAME[p.piece_type]} on {chess.square_name(sq)}"))
    if targets:
        targets.sort(reverse=True)
        bits.append("attacks " + " and ".join(t for _, t in targets[:2]))
    if not bits:
        return None
    return bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]


def _mates(fen: str, moves: list[chess.Move]) -> int | None:
    """The ply (1-based) on which the line gives mate, if it does."""
    board = chess.Board(fen)
    for i, mv in enumerate(moves, 1):
        board.push(mv)
        if board.is_checkmate():
            return i
    return None


def better(m: dict, rec: dict) -> dict | None:
    """Why the engine's first choice beat the move played on one costly move: {"best", "text", "line"} or None (the
    move wasn't costly, was the engine's choice, or no line was saved). m: the report's move, rec: the analysis record."""
    cands = rec.get("candidates") or []
    loss = m.get("wp_loss") or 0
    if loss < MIN_LOSS or not cands or not cands[0].get("line_san") or cands[0].get("move_uci") == rec.get("move_uci"):
        return None
    fen = m["fen"]
    me = chess.Board(fen).turn
    best_san, best_wp = cands[0]["move_san"], cands[0].get("wp")
    _, best = _moves(fen, cands[0]["line_san"])
    _, mine = _moves(fen, rec.get("played_line_san"))
    if not best:
        return None
    pct = lambda x: f"{x:.0%}"  # noqa: E731
    parts = []
    # 1. the result of each line: mate, then material at the same depth
    mate_best, mate_mine = _mates(fen, best), _mates(fen, mine)
    n = min(len(best), len(mine)) // 2 * 2 if mine else len(best) // 2 * 2
    mb = material(fen, best, me, n) if n >= MIN_DEPTH else None
    mm = material(fen, mine, me, n) if mine and n >= MIN_DEPTH else None
    chances = (f"the engine gives {best_san} {pct(best_wp)} and your move {pct(m['wp_after'])}"
               if best_wp is not None and m.get("wp_after") is not None else "")
    if mate_best and mate_best % 2 == 1:
        parts.append(f"{best_san} leads to mate in the engine's line ({_san_line(fen, best, mate_best)})")
    elif mate_mine and mate_mine % 2 == 0:
        parts.append(f"Your move allows mate in the engine's line ({_san_line(fen, mine, mate_mine)}); {best_san} does not")
    elif mb and mm and mb[0] != mm[0]:
        parts.append(f"In the engine's line {best_san} {mb[1]} ({_san_line(fen, best, min(n, SHOWN))}), and after your "
                     f"move the engine's line {mm[1]} ({_san_line(fen, mine, min(n, SHOWN))})")
    elif mb and mm:
        same = "No material changes hands" if mb[0] == 0 and mm[0] == 0 and "level" in mb[1] and "level" in mm[1] else "The material comes out the same"
        parts.append(f"{same} in either line over the next {n // 2} moves, so the difference is in the position, not the "
                     f"material" + (f": {chances}" if chances else ""))
    elif mb and mb[0] > 0:
        parts.append(f"In the engine's line {best_san} {mb[1]} ({_san_line(fen, best, min(n, SHOWN))})")
    elif chances:  # lines too short to compare material: the win chances alone
        parts.append(chances[0].upper() + chances[1:])
    # 2. what the better move does at once
    d = does(fen, best[0])
    if d and not (mate_best == 1):
        parts.append(f"{best_san} {d}")
    # 3. what the move played allowed
    reply = m.get("reply") or {}
    if reply.get("uci") and mine and not (mate_mine and mate_mine % 2 == 0):
        after = chess.Board(fen)
        try:
            played = chess.Move.from_uci(rec["move_uci"])
            took = after.is_capture(played)
            after.push(played)
            back = chess.Move.from_uci(reply["uci"])
            rd = does(after.fen(), back)
        except (ValueError, KeyError, AssertionError):
            rd = None
        if rd and not (took and back.to_square == played.to_square):  # (taking back in a trade you began: nothing allowed)
            parts.append(f"Your move allows {reply['san']}, which {rd}")
    if not parts:
        return None
    return {"best": best_san, "text": ". ".join(parts) + ".", "line": _san_line(fen, best, min(len(best), 6))}
