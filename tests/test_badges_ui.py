"""Thinking badges (badges.py) and the shared pieces (ui.py)."""

from thoughtcoach import badges, ui

T = {"margin": 0.05, "mistake": 0.05}


def mv(loss, found=(), rejected=(), q3=None, drawn=True, engine=("e4", "d4")):
    return {"ply": 9, "wp_loss": loss, "wp_after": 0.5 - loss, "q3": q3 or {"status": "none"},
            "q4": {"engine": list(engine), "found": list(found), "wrongly_rejected": list(rejected)},
            "drawn_candidates": [{"move_san": "e4"}] if drawn else []}


def test_a_costly_move_with_nothing_recorded_is_insufficient_evidence_not_a_miss():
    assert badges.classify(mv(0.2, drawn=False), T)["all"] == ["unknown"]


def test_best_move_not_recorded_needs_some_recording_at_that_move():
    assert badges.classify(mv(0.2), T)["primary"] == "not_recorded"


def test_several_kinds_kept_one_shown():
    b = badges.classify(mv(0.3, found=["e4"], rejected=["e4"], q3={"status": "not_drawn"}), T)
    # a strong candidate passed over leads: the choice is the lesson, the threat it left is the consequence
    assert b["all"] == ["threat", "rejected"] and b["primary"] == "rejected"


def test_a_seen_threat_still_on_the_board_counts_as_unanswered():
    q3 = {"status": "spotted", "wp_if_ignored": 0.3}
    assert "threat" in badges.classify(mv(0.25, q3=q3), T)["all"]


def test_a_good_alternative_is_not_a_rejection():
    # the engine's move was drawn and not played, but the played move was fine: no "!" (gaps only lists
    # wrongly_rejected when the move played was clearly worse)
    assert badges.classify(mv(0.01, found=["e4"]), T)["all"] == ["found"]


def test_a_forced_fine_move_is_routine():
    assert badges.classify(mv(0.0, drawn=False, engine=("Kh1",)), T)["all"] == ["routine"]


def test_ui_pieces():
    assert "2 of 5" in ui.ring(2, 5, "positions")
    assert "▼ 0.4" in ui.trend(-0.4, "", better="down") and "good" in ui.trend(-0.4, "", better="down")
    assert "Not enough evidence yet" in ui.evidence(3) and "Based on 40" in ui.evidence(40)
    assert "What happened" in ui.insight("observation", "x")
    assert ui.spark([1, None]) == "" and "<polyline" in ui.spark([1, 2, 3])
