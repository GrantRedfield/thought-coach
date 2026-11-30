"""The Thinking Profile's deep dive: decisions and games kept apart, uncertainty from whole games, honest small samples."""
from thoughtcoach import styledeep as sd, thinking


def _game(gid, moves, result="1-0", color="white"):
    """moves: (ideas, their idea first, went wrong)."""
    ms = [{"ply": 2 * i + 1, "move_number": i + 1, "move_san": "Nf3", "wp_before": 0.5, "wp_after": 0.5, "wp_loss": 0.12 if bad else 0.0,
           "mistake": bad, "clock_before": 300, "order": {"ideas": ideas, "threat_first": their}} for i, (ideas, their, bad) in enumerate(moves)]
    return {"id": gid, "report": {"game": {"result": result, "my_color": color}, "thresholds": {"time_trouble": 30, "margin": 0.05}, "moves": ms},
            "analysis": {"moves": []}}


def test_decisions_are_placed_by_what_was_recorded_not_by_how_they_went():
    g = _game("a", [(1, True, False), (1, True, True), (4, False, False), (4, True, True)])
    d = sd.decisions([g])
    assert [x["corner"] for x in d] == ["gu", "gu", "cr", "sv"]  # the same corner whether the move was good or bad
    assert d[2]["after_slip"] and not d[0]["after_slip"]  # the moves after a costly one are marked
    assert all(x["result"] == "won" for x in d)


def test_a_small_sample_is_insufficient_however_striking_the_numbers():
    games = [_game(f"g{i}", [(1, True, False)] * 3 + [(4, False, True)] * 3) for i in range(3)]  # 9 flawless, 9 awful, 3 games
    dec = sd.by_decision(sd.decisions(games))
    assert dec["corners"]["gu"]["rate"] == 0 and dec["corners"]["cr"]["rate"] == 1
    assert dec["corners"]["gu"]["state"] == "insufficient" and dec["best"] is None
    assert sd.evidence(100, 3, 100, 3, 0.99) == "insufficient"  # many moves from three games is still three games
    assert sd.evidence(30, 6, 30, 6, 0.6) == "early" and sd.evidence(30, 6, 30, 6, 0.9) == "promising"
    assert sd.evidence(80, 9, 80, 9, 0.97) == "well" and sd.evidence(30, 6, 30, 6, 0.97) == "promising"


def test_a_real_difference_across_enough_games_is_named_and_one_from_a_single_game_is_not():
    spread = [_game(f"g{i}", [(1, True, False)] * 4 + [(4, False, i % 2 == 0)] * 4 + [(4, False, True)] * 2) for i in range(8)]
    dec = sd.by_decision(sd.decisions(spread))
    assert dec["best"] == "gu" and dec["corners"]["gu"]["state"] in ("promising", "well") and dec["corners"]["gu"]["p"] > 0.9
    assert dec["corners"]["gu"]["ci"][1] <= dec["corners"]["cr"]["ci"][0]
    # the same counts, but every good decision in one game and every bad one in the others: resampling games shows how shaky that is
    lumpy = [_game("only", [(1, True, False)] * 32)] + [_game(f"h{i}", [(4, False, True)] * 5 + [(1, True, True)]) for i in range(7)]
    assert sd.by_decision(sd.decisions(lumpy))["corners"]["gu"]["p"] < 0.9


def test_results_by_style_need_ratings_and_say_when_there_are_too_few_games():
    games = [_game(f"g{i}", [(4, False, False)] * 8, result="1-0" if i < 2 else "0-1") for i in range(4)]
    rows = [{"id": g["id"], "outcome": "won" if i < 2 else "lost", "elo": 2000, "opp_elo": 2000, "acc": 0.8, "costly": 1} for i, g in enumerate(games)]
    t = sd.by_game(games, rows)["styles"]["cr"]
    assert (t["games"], t["won"], t["lost"], t["score"], t["expected"]) == (4, 2, 2, 0.5, 0.5) and t["state"] == "insufficient"
    assert round(sd.expected(2000, 2400), 2) == 0.09 and sd.expected(None, 2400) is None


def test_the_page_says_not_enough_rather_than_naming_a_winner():
    games = [_game(f"g{i}", [(1, True, False)] * 3 + [(4, False, True)] * 3) for i in range(3)]
    dec = sd.by_decision(sd.decisions(games))
    html = thinking.works(dec, "cr")
    assert "Not enough recorded decisions yet" in html or "No way of deciding has clearly gone better" in html
    assert "Insufficient evidence" in thinking.badge("insufficient")
