"""Clock-aware findings: a one-game incident is not a pattern, a low clock is named as the cause, and blunders are
read against how much time was left."""
from thoughtcoach import noticed


def _game(gid, moves, tc="600+0"):
    """moves: (move number, clock before, seconds spent, recorded?, costly?)"""
    ms = [{"ply": 2 * n - 1, "move_number": n, "move_san": "Nf3", "clock_before": clock, "own_time_s": spent, "mistake": bad,
           "drawn_candidates": [{"move_san": "Nf3", "legal": True}] if rec else [], "drawn_opponent_ideas": []}
          for n, clock, spent, rec, bad in moves]
    return {"id": gid, "report": {"game": {"time_control": tc}, "thresholds": {"time_trouble": 30}, "moves": ms}}


def test_unrecorded_late_moves_from_one_game_are_not_a_pattern():
    early = [(n, 500, 10, True, False) for n in range(1, 31)]
    games = [_game(f"g{i}", early) for i in range(6)] + [_game("one", early + [(n, 40, 3, False, False) for n in range(31, 41)])]
    assert noticed.quiet_phase(games) is None  # every unrecorded late move is from one game


def test_when_the_clock_explains_it_nothing_is_said_and_the_recording_comes_after_your_play():
    early = [(n, 500, 10, True, False) for n in range(1, 31)]
    late = [(n, 45, 3, False, False) for n in range(31, 36)]  # 45 s of 600: a low clock, above the 30 s cut-off
    assert noticed.quiet_phase([_game(f"g{i}", early + late) for i in range(5)]) is None  # the clock, not the late game
    slow = [(n, 400, 3, False, False) for n in range(31, 36)]  # the same with plenty of time: it's the late game
    games = [_game(f"g{i}", early + slow) for i in range(5)]
    f = noticed.quiet_phase(games)
    assert f and "late game" in f["title"] and "low clock are left out" in f["body"] and "This is not the clock" in f["detail"]
    fs = noticed.findings(games + [_game(f"h{i}", [(n, 500, 10, True, False) for n in range(1, 31)]) for i in range(3)])
    assert not fs or fs[-1]["key"] == "quiet_phase" or all(x["key"] != "quiet_phase" for x in fs)


def test_costly_moves_with_a_low_clock_and_with_time_in_hand():
    calm = [(n, 500, 10, True, n % 10 == 0) for n in range(1, 31)]
    rushed = [(n, 20, 2, False, n % 2 == 0) for n in range(31, 41)]
    f = noticed.low_clock([_game(f"g{i}", calm + rushed) for i in range(4)])
    assert f and f["title"] == "Your costly moves cluster when the clock runs low" and "4 of your 4 games" in f["detail"]
    assert noticed.low_clock([_game("a", calm + rushed)] + [_game(f"g{i}", calm) for i in range(4)]) is None  # one game only
    quick = [(n, 500, 2 if n % 2 else 30, True, bool(n % 2) and n % 4 == 1) for n in range(9, 49)]
    f = noticed.time_in_hand([_game(f"g{i}", quick) for i in range(4)])
    assert f and f["title"] == "With time on the clock, your quick moves go wrong more often"
