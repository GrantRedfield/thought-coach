"""Why the engine's move was better (why.py): counted facts from the two saved lines, no engine and no AI."""

import chess

from thoughtcoach import why

START = "r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR w KQkq - 0 1"  # Qxf7# is there


def rec(best, best_line, played_uci, played_line, wp=0.9):
    return {"move_uci": played_uci, "played_line_san": played_line,
            "candidates": [{"move_san": best, "move_uci": "x", "wp": wp, "line_san": best_line}]}


def test_mate_is_said_first():
    w = why.better({"fen": START, "wp_loss": 0.4, "wp_after": 0.5}, rec("Qxf7#", "1. Qxf7#", "d2d3", "1. d3 Nf6 2. Nc3 d6"))
    assert w["best"] == "Qxf7#" and "leads to mate in the engine's line (1. Qxf7#)" in w["text"]


def test_material_is_compared_at_the_same_depth_and_a_hung_piece_is_named():
    fen = "4k3/8/8/3r4/8/2N5/8/4K3 w - - 0 1"  # Nxd5 wins a rook; Kf1 lets it take the knight
    m = {"fen": fen, "wp_loss": 0.5, "wp_after": 0.2, "reply": {"san": "Rc5", "uci": "d5c5"}}
    w = why.better(m, rec("Nxd5", "1. Nxd5 Kd7 2. Ke2 Kd6", "e1f1", "1. Kf1 Rc5 2. Kf2 Rxc3", wp=0.99))
    assert "Nxd5 wins a rook" in w["text"] and "after your move the engine's line loses a knight" in w["text"]
    assert "Nxd5 takes the rook on d5" in w["text"] and "Your move allows Rc5, which attacks the knight on c3" in w["text"]


def test_no_material_difference_is_called_positional_not_given_a_made_up_reason():
    fen = chess.STARTING_FEN
    w = why.better({"fen": fen, "wp_loss": 0.06, "wp_after": 0.47}, rec("e4", "1. e4 e5 2. Nf3 Nc6", "a2a3", "1. a3 e5 2. e3 d5", wp=0.53))
    assert "No material changes hands in either line over the next 2 moves" in w["text"] and "e4 53% and your move 47%" in w["text"]


def test_short_lines_say_nothing_about_material_and_small_losses_nothing_at_all():
    fen = chess.STARTING_FEN
    w = why.better({"fen": fen, "wp_loss": 0.06, "wp_after": 0.47}, rec("e4", "1. e4 d5", "a2a3", "1. a3 e5", wp=0.53))
    assert "material" not in w["text"] and "The engine gives e4 53% and your move 47%" in w["text"]
    assert why.better({"fen": fen, "wp_loss": 0.02, "wp_after": 0.5}, rec("e4", "1. e4 e5 2. Nf3 Nc6", "a2a3", "1. a3 e5 2. e3 d5")) is None


def test_the_exchange_and_a_trade_have_their_own_words():
    fen = "4k3/8/8/8/8/2n5/8/R3K3 b - - 0 1"
    assert why.material(fen, [chess.Move.from_uci(u) for u in ("c3a2", "a1a2")], chess.BLACK, 2) == (-3, "loses a knight")
    fen = "4k3/8/8/3b4/8/2N5/8/4K3 w - - 0 1"
    assert why.material(fen, [chess.Move.from_uci(u) for u in ("c3d5", "e8d7")], chess.WHITE, 2)[1] == "wins a bishop"
