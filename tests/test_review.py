"""The coaching summary (coach.py) and the review page (review.py)."""

import io
import json
import re

import chess.pgn

from thoughtcoach import coach, review


def _move(ply, san, uci, fen, wp_before, wp_after, *, gap=None, drawn=(), rejected=(), reply=None, q3=None):
    loss = round(max(0.0, wp_before - wp_after), 3)
    return {"ply": ply, "move_number": (ply + 1) // 2, "move_san": san, "fen": fen, "wp_before": wp_before, "wp_after": wp_after,
            "wp_loss": loss, "mistake": loss >= 0.05, "gap": gap if loss >= 0.05 else None, "best_move_san": "Nc3",
            "drawn_candidates": [{"move_san": s, "move_uci": u, "legal": True} for s, u in drawn],
            "drawn_opponent_ideas": [], "key_squares": [], "q3": q3 or {"status": "none"},
            "q4": {"found": [s for s, _ in drawn], "wrongly_rejected": list(rejected)}, "reply": reply, "clock_before": 300}


def _game():
    g = chess.pgn.read_game(io.StringIO("1. e4 e5 2. Nf3 Nc6 3. Bc4 Nf6 *"))
    b = g.board(); fens = []
    for mv in g.mainline_moves():
        fens.append(b.fen()); b.push(mv)
    return g, fens


def _report():
    g, fens = _game()
    moves = [
        _move(3, "Nf3", "g1f3", fens[2], 0.55, 0.40, gap="wrongly_rejected", drawn=[("Nc3", "b1c3"), ("Nf3", "g1f3")],
              rejected=["Nc3"], reply={"san": "Nc6", "uci": "b8c6", "recorded": True}),
        _move(5, "Bc4", "f1c4", fens[4], 0.45, 0.30, gap="wrongly_rejected", drawn=[("Nc3", "b1c3")],
              rejected=["Nc3"], reply={"san": "Nf6", "uci": "g8f6", "recorded": True}),
    ]
    report = {"game": {"id": "AbCd1234", "white": "Me", "black": "Them", "my_color": "white", "result": "0-1", "time_control": "600+0"},
              "thresholds": {"time_trouble": 30}, "moves": moves,
              "summary": {"moves_reviewed": 2, "moves_with_thoughts": 2, "q4_best_considered": 2, "q4_positions": 2,
                          "q3_real_threats": 0, "q3_spotted": 0, "q3_handled": 0, "by_gap": {}}}
    analysis = {"moves": [{"ply": m["ply"], "move_number": m["move_number"], "move_san": m["move_san"], "move_uci": u, "fen": m["fen"],
                           "candidates": [{"move_san": "Nc3", "move_uci": "b1c3", "wp": m["wp_before"], "line_san": "Nc3 Nf6"}],
                           "played_line_san": f"{m['move_san']} {m['reply']['san']}"}
                          for m, u in zip(moves, ("g1f3", "f1c4"))]}
    return report, analysis, g


def test_the_focus_comes_from_the_analysis_not_from_a_template():
    report, analysis, _ = _report()
    s = coach.summary(report, {})
    assert s["focus"]["key"] == "test_reply"
    assert "In both of your costly decisions" in s["focus"]["why"] and "(Nc6, Nf6)" in s["focus"]["why"]
    # a small sample shows the count and says so, not a percentage
    best = next(x for x in s["stats"] if x["label"].startswith("Best move"))
    assert best["value"] == "2 of 2" and best["small"]
    # no threats this game: "none", not a 0% that would read as poor play
    rec = next(x for x in s["stats"] if "recorded thinking" in x["label"])
    assert rec["value"] == "none this game"


def test_recorded_and_answered_are_separate():
    report, _, _ = _report()
    for m in report["moves"]:  # two real threats, not recorded; one move held, the other was costly
        m["q3"] = {"status": "not_drawn", "threat_san": "Qh4"}
    report["summary"].update(q3_real_threats=2, q3_spotted=0)
    report["moves"][0]["wp_after"] = 0.55; report["moves"][0]["mistake"] = False
    s = coach.summary(report, {})
    vals = {x["label"]: x["value"] for x in s["stats"]}
    assert vals["Their threats in your recorded thinking"] == "0 of 2" and vals["Your move held against their threat"] == "1 of 2"


def test_time_controls_read_like_lichess():
    assert coach.human_tc("600+0") == "10+0 rapid" and coach.human_tc("180+2") == "3+2 blitz" and coach.human_tc("1800+30") == "30+30 classical"


def test_one_board_and_every_position_in_the_page():
    report, analysis, game = _report()
    page = review.render(report, analysis, None, game=game)
    assert page.count("<svg class=\"board\"") == 1  # one board for the whole page
    data = json.loads(re.search(r'<script type="application/json" id="rvdata">(.*?)</script>', page, re.S).group(1))
    assert len(data["fens"]) == 7 and data["sans"][2] == "2.Nf3"
    d = data["dec"]["2"]  # the position before 2. Nf3
    assert d["best"] == "b1c3" and d["reply"]["san"] == "Nc6" and d["played_line"][0]["san"] == "2.Nf3"
    assert d["cls"]["head"] and "coach" not in d   # one headline per decision; the old line-by-line coaching is gone
    assert "data-xpos='" in page  # the decisions that mattered open their position
    assert ">Insights</button>" in page and ">Explore</button>" in page and "Story</a>" in page and "10+0 rapid" in page
    assert page.count("data-v=\"") == 3 and page.count("data-v=\"review\"") == 1   # three views, one page


def test_no_recorded_thinking_means_no_claim_about_it():
    report, _, _ = _report()
    report["summary"]["moves_with_thoughts"] = 0
    f = coach.summary(report, {})["focus"]
    assert f["key"] == "record" and "can only say which moves were costly, not why" in f["why"]


def test_someone_elses_game_is_in_the_third_person():
    assert coach.third("You drew Nf3, and the move you chose didn't answer it. Your moves held; you were right.") == \
        "He drew Nf3, and the move he chose didn't answer it. His moves held; he was right."
    report, analysis, game = _report()
    page = review.render(report, analysis, None, game=game, player="IM Some Player")
    assert "Story</a>" in page and ">Insights</button>" in page and "Your focus" not in page and "Back to your home page" not in page
    assert '"third":true' in page


def test_a_game_with_little_recorded_thinking_says_so_at_the_top():
    report, analysis, game = _report()
    report["summary"]["moves_reviewed"], report["summary"]["moves_with_thoughts"] = 24, 3
    page = review.render(report, analysis, None, game=game)
    assert "Only 3 of your 24 reviewed moves had an arrow or words behind them" in page and "How to show your thinking" in page
    report["summary"]["moves_with_thoughts"] = 0
    assert "Almost no arrows or words came through this game" in review.render(report, analysis, None, game=game)
    report["summary"]["moves_with_thoughts"] = 20
    assert "note thin'" not in review.render(report, analysis, None, game=game)   # enough was recorded: no notice
    report["summary"]["moves_with_thoughts"] = 0
    assert "note thin'" not in review.render(report, analysis, None, game=game, player="IM Some Player")   # never on someone else's shared review


def test_other_games_appear_only_on_your_own_review_and_only_when_given():
    report, analysis, game = _report()
    alone = review.render(report, analysis, None, game=game)
    assert "id='g-history'" not in alone and "Across your games" not in alone          # no earlier games handed over: nothing said about them
    first = review.render(report, analysis, None, game=game, earlier=[])
    assert "id='g-history'" in first and "This describes this game only" in first      # a first game is never called a pattern
    assert "What to train next" in first and "id='g-styles'" in first
    shared = review.render(report, analysis, None, game=game, player="IM Some Player", earlier=[])
    assert "id='g-history'" not in shared and "href='/training/'>Your training" not in shared and "href='/training/'>Your training" in first               # someone else's page: not the reader's history or training


def test_the_move_list_can_show_what_was_said_and_drawn_under_each_move():
    """Notes: a switch in the move list, and each note built only from what the recording holds for that move."""
    report, analysis, g = _report()
    thinking = {"windows": [{"ply": 3, "shapes": [
        {"kind": "candidate", "from": "b1", "to": "c3", "legal": True, "move_san": "Nc3", "source": "voice", "utterance": "knight c3 looks natural", "drawn_s": 1},
        {"kind": "opponent_idea", "from": "b8", "to": "c6", "legal": True, "move_san": "Nc6", "source": "arrow", "drawn_s": 2}]}]}
    page = review.render(report, analysis, thinking, game=g)
    assert 'id="mnotes"' in page and "function noteOf(d)" in page
    data = json.loads(re.search(r'<script type="application/json" id="rvdata">(.*?)</script>', page, re.S).group(1))
    rec = data["dec"]["2"]["rec"]
    assert [q["text"] for q in rec["quotes"]] == ["knight c3 looks natural"]
    assert [c["san"] for c in rec["cands"]] == ["Nc3"] and [c["san"] for c in rec["ideas"]] == ["Nc6"]
