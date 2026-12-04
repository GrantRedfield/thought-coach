import chess

from thoughtcoach import story

FEN = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"


def move(n, san, loss, **extra):
    return {"ply": 2 * n - 1, "move_number": n, "move_san": san, "fen": FEN, "skipped": None, "clock_before": 200,
            "wp_before": 0.5, "wp_after": 0.5 - loss, "wp_loss": loss, "mistake": loss >= 0.05,
            "best_move_san": "Bb5", "drawn_candidates": [], "q1": {"weaknesses": []}, "q3": {}, "q4": {}, **extra}


def report(moves, by_gap):
    return {"game": {"id": "game0001", "white": "me", "black": "them", "my_color": "white", "result": "0-1",
                     "time_control": "600+0"},
            "thresholds": {"time_trouble": 30},
            "summary": {"moves_with_thoughts": 2, "by_gap": by_gap, "q1_list": [], "q2_list": []},
            "moves": moves, "insights": []}


def test_story_keeps_the_standout_moments_and_picks_a_focus():
    moves = [move(3, "Bc4", 0.30, drawn_candidates=[{"move_san": "Bc4", "legal": True, "played": True}]),
             move(4, "d3", 0.01, q3={"status": "not_drawn", "threat_san": "Nd4", "swing": 0.02})]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.30}, "opponent_idea": {"wp_lost": 0.0}})
    s = story.build(r, {"moves": []}, None, None)
    kinds = [b["kind"] for b in s["beats"]]
    assert kinds == ["turning"]  # the tiny threat (2%) doesn't make the cut
    assert "Bb5 isn't in your recorded thinking" in s["beats"][0]["body"]
    assert s["focus"]["key"] == "candidates" and s["focus"]["title"] == "Find a second candidate"
    page = story.render(s)
    # intro (with the result), the turning point offered as an exercise first, the turning point, the focus
    assert page.count("class='slide'") == 4 and s["tries"] == [5]  # move 3 is ply 5
    assert "Take 30 seconds and come up with two moves for" in page and "class='skip'>Continue<" in page
    assert "Skip to the explanation" not in page  # the exercise card has no way out of the story
    assert "Your focus for the next game" in page and "https://lichess.org/game0001" in page


def test_history_can_tip_the_focus():
    moves = [move(3, "Bc4", 0.06)]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.03}, "opponent_idea": {"wp_lost": 0.02}})
    s = story.build(r, {"moves": []}, None, None, history={"share": {"q3": 0.6, "candidates": 0.0}, "note": {}})
    assert s["focus"]["key"] == "q3"


def test_a_game_decided_by_one_move_gets_a_short_story():
    moves = [move(3, "Bc4", 0.40), move(5, "d3", 0.06), move(6, "h3", 0.02, q3={"status": "spotted", "threat_san": "Nd4", "swing": 0.5})]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.46}})
    s = story.build(r, {"moves": []}, None, None)
    assert s["decided_by"] == "3. Bc4" and len(s["beats"]) <= 2
    assert "It came down to one move: 3. Bc4." in story.render(s)


def test_a_game_with_little_thinking_shown_asks_for_more_first():
    moves = [move(p, "a3", 0.0) for p in range(3, 27, 2)] + [move(27, "Bc4", 0.30)]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.30}})
    r["summary"]["moves_with_thoughts"] = 2
    s = story.build(r, {"moves": []}, None, None)
    assert s["focus"]["key"] == "input" and "only 2 of your 13 moves" in s["focus"]["why"] and "not enough recorded ideas" in s["focus"]["why"]
    assert "How to show your thinking" in story.render(s)
    r["summary"]["moves_with_thoughts"] = 6  # enough to judge: back to what cost the most
    assert story.build(r, {"moves": []}, None, None)["focus"]["key"] == "candidates"


def test_a_missed_worst_piece_move_makes_aagaard_q2_the_focus():
    m = move(21, "h3", 0.25, best_move_san="Rd1")
    m["gap"] = "missed_candidate"
    m["q2"] = {"worst": {"piece": "rook", "square": "f1", "engine_move": "Rd1", "you": None}}
    r = report([m], {"missed_candidate": {"wp_lost": 0.25}})
    f = story.build(r, {"moves": []}, None, None)["focus"]
    assert f["key"] == "q2" and "bringing your rook on f1 into the game" in f["why"]


def test_a_missed_weakness_makes_aagaard_q1_the_focus():
    m = move(21, "h3", 0.25, best_move_san="Nxe6")
    m["gap"] = "missed_candidate"
    m["q1"] = {"weaknesses": [{"square": "e6", "kind": "hole", "side": "theirs", "you": None}], "found": []}
    r = report([m], {"missed_candidate": {"wp_lost": 0.25}})
    f = story.build(r, {"moves": []}, None, None)["focus"]
    assert f["key"] == "q1" and "their hole on e6" in f["why"] and "aim a candidate" in f["habit"]


def test_a_rushed_critical_move_makes_time_the_focus():
    fen = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"
    moves, records = [], []
    for n in range(3, 13):  # quiet moves: three good options each, ten seconds a move
        moves.append(move(n, "a3", 0.0, fen=fen))
        records.append({"ply": 2 * n - 1, "move_number": n, "move_san": "a3", "fen": fen, "time_spent": 10,
                        "wp_loss": 0.0, "clock_before": 300, "best_move_san": "a3", "opponent_move_san": "Nc6",
                        "candidates": [{"move_uci": "a2a3"}, {"move_uci": "h2h3"}, {"move_uci": "d2d3"}]})
    records[2]["time_spent"] = 70  # a long think where anything was fine
    m = move(13, "Bc4", 0.40, fen=fen, gap="missed_candidate")
    moves.append(m)
    records.append({"ply": 25, "move_number": 13, "move_san": "Bc4", "fen": fen, "time_spent": 4, "wp_loss": 0.40,
                    "clock_before": 300, "best_move_san": "Bb5", "opponent_move_san": "Nc6",
                    "candidates": [{"move_uci": "f1b5"}]})
    r = report(moves, {"missed_candidate": {"wp_lost": 0.40}})
    r["summary"]["moves_with_thoughts"] = 11
    s = story.build(r, {"moves": records}, None, None)
    assert s["focus"]["key"] == "sharp"
    assert "only Bb5 held, and you took 4 s" in s["focus"]["why"] and "70 s on 5. a3" in s["focus"]["why"]
    turning = next(b for b in s["beats"] if b["kind"] == "turning")
    assert "Only Bb5 held, and you took 4 s" in turning["body"]


def test_ahead_reply_and_caught():
    from thoughtcoach import ahead
    assert ahead._reply("27...Nxc3+ 28. Qxc3 Qxc3") == "Qxc3"
    assert ahead._reply("18. e4 a5 19. Nd2") == "a5"
    rec = {"ply": 54, "move_number": 27, "move_san": "Nxc3+", "wp_before": 0.8, "wp_after": 0.16, "wp_loss": 0.64,
           "time_spent": 12, "clock_before": 200, "played_line_san": "27...Nxc3+ 28. Qxc3"}
    [m] = ahead.caught({"moves": [rec]}, {"thresholds": {"time_trouble": 30}})
    assert m["reply"] == "Qxc3" and m["tactic"] and m["zone"] == "ahead"



def test_moves_in_a_card_become_buttons():
    st = {"color": "black", "plies": [{"fen": "", "label": "the start", "uci": ""}] + [
        {"fen": "", "label": f"x {i}", "uci": ""} for i in range(1, 60)]}
    st["plies"][54] = {"fen": "", "label": "27... Nxc3+", "uci": "d5c3"}
    html = story._link_moves("At 27... Nxc3+ only Nb6 held; around move 11 you said", st)
    assert "data-ply='54'>27... Nxc3+</button>" in html
    assert "data-ply='21'>move 11</button>" in html  # black: your move 11 is ply 22, the position before it 21
    assert story._link_moves("At 27... Qd2 something", st) == "At 27... Qd2 something"  # not the game's move: left alone


def test_not_horrible_is_not_judging():
    from thoughtcoach.psych import judging
    assert judging("so stupid") and not judging("it's not horrible") and not judging("it doesn't look horrible")


def test_voice_off_is_mentioned_gently():
    moves = [move(3, "Bc4", 0.30, drawn_candidates=[{"move_san": "Bc4", "legal": True, "played": True}])]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.30}})
    assert "Voice was off" not in story.render(story.build(r, {"moves": []}, None, None))
    r["voice"] = "off"
    page = story.render(story.build(r, {"moves": []}, None, None))
    assert page.count("Voice was off") == 1 and "Switch it on" in page


def test_a_cross_game_pattern_points_at_its_move():
    moves = [move(3, "Bc4", 0.30), move(4, "d3", 0.12)]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.42}})
    f = {"split": "after_slip", "bucket": "after", "key": "costly", "mine": 0.21, "base": 0.11, "worse": True,
         "text": "The 3 moves after a costly one: moves that cost 10%+, 21% here against 11% across all your moves (34 moves here). Masters: 8% here against 4% overall."}
    s = story.build(r, {"moves": []}, None, None, history={"share": {}, "note": {}, "split_moments": [{"ply": 7, "finding": f}]})
    card = next(b for b in s["beats"] if b["kind"] == "pattern")
    assert card["ply"] == 7 and "4. d3 came right after a costly move" in card["body"]
    assert "Masters: 8% here against 4% overall" in card["body"] and "let the last move go" in card["body"]


def test_new_split_patterns_have_a_context_sentence():
    from thoughtcoach import story, splits
    for split, (_, buckets, _) in splits.SPLITS.items():
        assert split in ("mood", "situation", "after_slip", "their_move", "critical", "opponent", "session", "phase",
                         "clock", "colour", "think_len", "threat"), split  # a new split needs a sentence in story.patterns


def test_one_exercise_card_per_position_even_when_two_moments_share_a_move():
    moves = [move(3, "Bc4", 0.30, drawn_candidates=[{"move_san": "Bc4", "legal": True, "played": True}])]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.30}})
    s = story.build(r, {"moves": []}, None, None)
    s["beats"].append({**s["beats"][0], "kind": "worry_held", "title": "another moment on the same move"})
    page = story.render(s)
    assert page.count("What would you play here?") == 1


def test_a_card_titled_only_by_its_move_gets_a_coaching_headline():
    b = {"title": "14... Nc7", "body": "Your win chance went from 40% to 8%."}
    head, body = story._headline(b, {"all": ["threat", "rejected"], "rejected": ["Bd7"], "threat": "Bd4", "played": "Nc7"})
    assert head == "You found the idea, then played something else"
    assert body.startswith("Bd7, a strong move, was in your recorded thinking, and you played Nc7.")
    assert story._headline({"title": "Feeling good", "body": "x"}, {"all": ["threat"]}) == ("Feeling good", "x")
    h, _ = story._headline(b, {"all": ["unknown"], "played": "Nc7"})
    assert h == "A costly move, with nothing recorded"


def test_first_sentence_never_splits_at_a_move_number():
    assert story._split_first("You predicted 14... Qd7 and 15... f5. More here.") == ("You predicted 14... Qd7 and 15... f5.", "More here.")
    assert story._split_first("At 22. Qc1, Qg5 was drawn. Masters keep it.")[1] == "Masters keep it."
    assert story._split_first("You played Ne1. Your win chance fell.") == ("You played Ne1.", "Your win chance fell.")


def test_voice_knows_whose_game_a_sentence_is_about():
    from thoughtcoach import psych, tone
    assert tone.score("he is losing", "white")[0] == 1 and not psych.defeated("he is just losing here", "white")
    assert tone.score("it's too late for him", "white")[0] == 1
    assert psych.defeated("I'm just losing", "white") and tone.score("I'm losing", "white")[0] == -1
    assert psych.defeated("black is winning", "white") and not psych.defeated("black is winning", "black")
    assert tone.score("white is losing", "black")[0] == 1 and tone.score("white is losing", "white")[0] == -1


def test_a_stuck_piece_you_soon_freed_is_not_called_a_miss():
    """Not drawing a piece at one move, then bringing it out two moves later, is not "your knight was stuck"."""
    import chess
    from thoughtcoach import story
    b = chess.Board()
    seq, moves = ["Nf3", "d5", "g3", "Nf6", "Bg2", "e6", "O-O", "Be7"], []
    for i, san in enumerate(seq):
        if i % 2 == 0:
            moves.append({"ply": i + 1, "move_number": i // 2 + 1, "move_san": san, "fen": b.fen(), "wp_loss": 0.0, "q2": {}})
        b.push_san(san)
    moves[1]["q2"] = {"worst": {"engine_move": "Bg2"}}
    rep = {"game": {"my_color": "white"}, "thresholds": {"mistake": 0.05, "time_trouble": 30, "margin": 0.05, "threat_swing": 0.1},
           "moves": moves, "summary": {"q2_list": [
        {"move": 2, "square": "f1", "piece": "bishop", "activity": 0.0, "engine_line": "2. g3 Nf6 3. Bg2", "you": None}]}}
    beats = story.worst_piece(story.Ctx(rep, {"moves": []}, None, None))
    assert [x["kind"] for x in beats] == ["worst_freed"] and "3. Bg2, the square the engine had in mind" in beats[0]["body"]
    assert "no squares" in beats[0]["body"] and "Question 3, least active piece" in beats[0]["eyebrow"]
    moves[2]["wp_loss"] = 0.2  # moving it at a cost is not bringing it to life
    assert [x["kind"] for x in story.worst_piece(story.Ctx(rep, {"moves": []}, None, None))] == ["worst"]


def test_moments_after_a_lost_game_was_already_lost_are_left_out():
    from types import SimpleNamespace
    mv = lambda ply, wp: {"ply": ply, "wp_before": wp}  # noqa: E731
    c = SimpleNamespace(report={"game": {"result": "1-0", "my_color": "black"}}, moves=[mv(20, .5), mv(30, .24), mv(40, .45), mv(46, .25), mv(50, .12), mv(54, .3)])
    assert story.lost_from(c) == 46                      # the dip at ply 30 recovered; from 46 it never came back
    beats = [{"ply": 40, "kind": "turning", "score": 1}, {"ply": 46, "kind": "insight", "score": 1}, {"ply": 50, "kind": "clock", "score": 1}]
    assert [b["ply"] for b in story.live_beats(c, beats)] == [40, 50]   # how it was lost (the clock) stays; the rest from 46 on goes
    assert story.live_beats(c, beats[1:2]) == beats[1:2]                 # nothing else to tell: the story keeps what it has
    c.report["game"]["result"] = "0-1"                                   # a win is never treated this way
    assert story.lost_from(c) is None and story.live_beats(c, beats) == beats


def test_a_strong_move_the_player_found_is_green_and_the_engines_other_choice_is_not():
    """Ng4 and Qg7 were equally good; he drew Ng4 and played Be6. The card must not paint only Qg7 as the answer."""
    fen = "2b1r1k1/2p1q3/1p1p2P1/r3n2Q/p3P3/2P5/P1B3PN/3R1RK1 b - - 0 34"
    cands = [{"move_san": s, "legal": True, "played": s == "Be6"} for s in ("Ng4", "Nf3+", "Be6")]

    def turning(q4):
        m = {**move(34, "Be6", 0.24, fen=fen, best_move_san="Qg7", drawn_candidates=cands, q4=q4), "ply": 68}
        r = report([m], {"wrongly_rejected": {"wp_lost": 0.24}})
        r["game"]["my_color"] = "black"
        beat = next(b for b in story.build(r, {"moves": []}, None, None)["beats"] if b["kind"] == "turning")
        return {(chess.square_name(a), chess.square_name(b)): col for a, b, col in beat["arrows"]}, story._key(beat)

    arrows, key = turning({"wrongly_rejected": ["Ng4"]})
    assert arrows[("e5", "g4")] == story.GREEN_DRAWN and arrows[("e7", "g7")] == story.SLATE
    assert arrows[("c8", "e6")] == story.DARK_BLUE and arrows[("e5", "f3")] == story.BLUE
    assert "strong move you found" in key and "engine&#x27;s first choice" in key and "engine&#x27;s best" not in key
    arrows, key = turning({})  # nothing strong among his own moves: the engine's best is the green one, as before
    assert arrows[("e7", "g7")] == story.GREEN and arrows[("e5", "g4")] == story.BLUE and "engine&#x27;s best" in key
