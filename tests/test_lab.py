"""The single-game review's own reading of a decision (lab.py): strong alternatives, evidence, and one rounding rule."""
from thoughtcoach import fmt, lab

T = {"margin": 0.05, "mistake": 0.05, "time_trouble": 30.0, "threat_swing": 0.1}


def drawn(san, uci, wp, how="arrow", played=False):
    return {"move_san": san, "move_uci": uci, "wp": wp, "how": how, "legal": True, "played": played, "times_drawn": 1}


def move(**kw):
    m = {"ply": 71, "move_number": 36, "move_san": "b5", "fen": "5r2/3q3k/3p2p1/4b2p/1PP4P/3QB1P1/5P2/2R3K1 w - - 1 36",
         "wp_before": 0.901, "wp_after": 0.683, "wp_loss": 0.218, "best_move_san": "Bd4", "clock_before": 69.0, "time_spent_pgn": 11.0,
         "drawn_candidates": [drawn("b5", "b4b5", 0.683, played=True), drawn("c5", "c4c5", 0.898), drawn("Bc5", "e3c5", 0.835, how="")],
         "drawn_opponent_ideas": ["d5"], "reply": {"san": "Qg4", "uci": "d7g4", "recorded": False}, "mistake": True, "gap": "opponent_idea",
         "q3": {"status": "not_drawn", "threat_san": "Qg4", "swing": 0.268, "wp_if_ignored": 0.633},
         "q4": {"found": ["c5"], "wrongly_rejected": ["c5"]}}
    m.update(kw)
    return m


REC = {"move_uci": "b4b5", "played_line_san": "36. b5 Qg4 37. Kf1",
       "candidates": [{"move_san": "Bd4", "move_uci": "e3d4", "wp": 0.901, "line_san": "36. Bd4 Qb7"},
                      {"move_san": "c5", "move_uci": "c4c5", "wp": 0.898, "line_san": "36. c5 Rf6"}]}


def test_a_recorded_move_as_good_as_the_engines_first_choice_is_a_strong_candidate_passed_over():
    c = lab.classify(move(), REC, T, "36. b5", next_san="36...Qh3")
    assert c["key"] == "rejected" and c["label"] == "Strong candidate rejected"
    assert "not_recorded" not in c["keys"]                      # never "you didn't find a strong move"
    assert "c5 was about as strong as the engine's first choice, Bd4" in c["evidence"]
    assert "22 points" in c["what"] and "in the game they played Qh3" in c["what"]   # the engine's reply is not the game's
    assert "you may still have seen it" in c["evidence"]


def test_the_comparison_keeps_the_move_played_and_says_how_each_move_was_recorded():
    rows = lab.rows(move(), REC, T)["rows"]
    by = {r["san"]: r for r in rows}
    assert [r["san"] for r in rows] == ["Bd4", "c5", "Bc5", "b5"]
    assert by["Bd4"]["first"] and by["Bd4"]["how"] == [] and by["Bd4"]["tier"] == "strong"
    assert by["c5"]["tier"] == "strong" and by["c5"]["how"] == ["arrow"] and not by["c5"]["first"]
    assert by["Bc5"]["how"] == ["hover"] and by["Bc5"]["tier"] == "costly"
    assert by["b5"]["played"] and by["b5"]["line_san"].startswith("36. b5 Qg4")
    assert sum(r["played"] for r in rows) == 1


def test_a_costly_move_with_nothing_recorded_gets_no_diagnosis():
    m = move(move_san="f3", drawn_candidates=[], drawn_opponent_ideas=[], q4={"found": [], "wrongly_rejected": []}, clock_before=31.0,
             time_spent_pgn=1.0, wp_before=0.385, wp_after=0.107, wp_loss=0.278)
    c = lab.classify(m, {"move_uci": "f2f3", "candidates": [{"move_san": "Kf3", "move_uci": "e4f3", "wp": 0.385}]}, T, "49. f3")
    assert c["key"] == "unknown" and c["label"] == "Insufficient evidence"
    assert "can't say what you considered" in c["evidence"] and c["improve"].startswith("No diagnosis without evidence")
    assert "39% → 11%" in c["what"] and "28 points" in c["what"]


def test_a_square_circled_or_a_mark_that_is_no_move_is_not_evidence_about_the_choice():
    m = move(drawn_candidates=[{"move_san": "e3-b5", "move_uci": None, "legal": False, "wp": None, "how": ""}], drawn_opponent_ideas=[],
             key_squares=["b4"], q4={"found": [], "wrongly_rejected": []})
    assert lab.classify(m, REC, T, "36. b5")["key"] == "unknown"


def test_one_rounding_rule_for_pages_and_scripts():
    assert fmt.whole(0.385) == 39 and fmt.pct(0.385) == "39%"   # as JavaScript's Math.round: never 38% in one place, 39% in another
    assert fmt.whole(0.285) == 28                               # 28.499999999999996: also what Math.round gives
    assert fmt.pts(0.218) == "22 points" and fmt.pts(0.01) == "1 point"
    assert fmt.pts_between(0.901, 0.683) == "22 points"


# ---------------------------------------------------------------- across games, styles within a game, training focus

def game(gid, moves, tc="600+0", date="2026.11.01"):
    report = {"game": {"id": gid, "my_color": "white", "white": "me", "black": f"opp-{gid}", "time_control": tc, "date": date, "result": "1-0"},
              "thresholds": T, "summary": {}, "moves": moves}
    return {"id": gid, "report": report, "analysis": {"moves": [dict(REC, ply=m["ply"]) for m in moves]}}


def test_speeds_follow_lichess():
    assert [lab.speed(t) for t in ("60+0", "180+0", "300+3", "600+0", "1800+20", None)] == ["bullet", "blitz", "blitz", "rapid", "classical", None]


def test_a_few_earlier_games_never_make_a_pattern():
    this = game("now", [move()])
    cl = lab.classes_of(this["report"], this["analysis"])
    assert cl[71]["key"] == "rejected"                                         # the page's own reading, from the saved files alone
    few = lab.history(this["report"], cl, [game(f"g{i}", [move()]) for i in range(lab.MIN_HISTORY - 1)])
    assert not few["enough"] and len(few["lines"]) == 1 and "this game only" in few["lines"][0][1]
    assert not any("ecurring" in t for _, t in few["lines"])
    assert few["classes"]["rejected"]["examples"]                              # the earlier decisions are still there to open


def test_recurring_needs_enough_games_at_the_same_speed():
    this = game("now", [move()])
    cl = lab.classes_of(this["report"], this["analysis"])
    earlier = [game(f"r{i}", [move()], date=f"2026.10.{i + 10}") for i in range(5)] + [game(f"b{i}", [move()], tc="180+0") for i in range(9)]
    h = lab.history(this["report"], cl, earlier)
    assert h["speed"] == "rapid" and h["n"] == 5 and h["enough"]               # the blitz games are not set beside a rapid game
    line = dict(h["lines"])["rejected"]
    assert line.startswith("Recurring:") and "5 of your 5 earlier rapid games" in line and "1 more time here" in line
    ex = h["classes"]["rejected"]["examples"]
    assert len({e["gid"] for e in ex}) == 3 and ex[0]["gid"] == "r4"           # different games, the latest first
    once = lab.history(this["report"], cl, [game("r0", [move()])] + [game(f"q{i}", [move(mistake=False, wp_after=0.9, wp_loss=0.0, gap=None, q4={"found": ["c5"]})])
                                                                    for i in range(5)])
    assert dict(once["lines"])["rejected"].startswith("Seen before, not yet a pattern")


def placed(ply, ideas, their, **kw):
    return move(ply=ply, move_number=(ply + 1) // 2, order={"ideas": ideas, "threat_first": their}, **kw)


def test_styles_describe_a_game_and_never_rank_it():
    thin = lab.styles(game("g", [placed(41, 3, True), placed(43, 1, False)])["report"])
    assert not thin["enough"] and "From 6" in thin["lines"][0]
    ms = [placed(41 + 2 * i, 3 if i % 2 else 1, i < 3, mistake=i == 5, clock_before=400 - 60 * i) for i in range(7)] + [move(ply=61, move_number=31)]
    s = lab.styles(game("g", ms)["report"])
    assert s["enough"] and s["n"] == 7 and 61 not in s["per"]                  # a move with too little recorded is in no style
    assert sum(len(v["plies"]) for v in s["by"].values()) == 7 and s["per"][41] == "gu" and s["per"][43] == "sv"
    text = " ".join(s["lines"])
    assert "7 of your 8 reviewed moves" in text and "too few decisions to say a style worked better or worse" in text
    assert not any(w in text.lower() for w in ("best style", "should", "your style is"))


def test_the_practice_follows_the_finding():
    rep = game("g", [move(), move(ply=73, wp_loss=0.4)])["report"]
    t = lab.training({"key": "selection", "plies": [71, 73]}, rep, {})
    assert t["mode"] == "cands" and "comparing the ones you have" in t["why"] and t["plies"] == [73, 71]   # the costliest first
    assert lab.training({"key": "record", "plies": []}, rep, {})["mode"] is None                             # nothing recorded: no puzzle kind is claimed
    assert set(lab.TRAIN) >= {"clock", "selection", "conversion", "resource", "widen", "record", "threats", "candidates", "keep"}
