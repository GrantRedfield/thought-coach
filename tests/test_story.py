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
    # the headline says the habit itself, and the card opens on what happened at this move
    assert card["title"] == "Right after a costly move, you make more costly moves"
    assert card["body"].startswith("4. d3 cost 12% of your win chance.")
    f2 = {"split": "clock", "bucket": "more", "key": "shown", "mine": 0.40, "base": 0.62, "n": 55, "masters": 0.6, "masters_all": 0.62, "worse": True, "text": "x"}
    s2 = story.build(r, {"moves": []}, None, None, history={"share": {}, "note": {}, "split_moments": [{"ply": 7, "finding": f2}]})
    c2 = next(b for b in s2["beats"] if b["kind"] == "pattern")
    assert c2["title"] == "With time in hand, you record less of your thinking" and c2["body"].startswith("Nothing was drawn or said for 4. d3.")
    assert "40% with time in hand (55 moves) against 62% across all your moves. Masters: 60% in the same situation against 62% overall." in c2["body"]
    assert "stayed at 56%" in story._evline("56% → 56%") and "went from 58% to 44%" in story._evline("58% → 44%")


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


def test_a_card_whose_win_chance_fell_names_the_move_the_green_arrow_shows():
    import chess

    from thoughtcoach import story

    fen = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
    best = [chess.G1, chess.F3, story.GREEN]
    card = {"fen": fen, "arrows": [[chess.F1, chess.C4, story.DARK_BLUE], best]}
    assert "<b>The engine's best</b> was Nf3" in story._best_line(card, "2. Bc4 took 56 seconds.")
    assert story._best_line(card, "Only Nf3 held.") == ""   # the card's words already name it
    marked = {"fen": fen, "arrows": [[chess.G1, chess.F3, story.GREEN_DRAWN]]}
    assert "already marked</b>: Nf3" in story._best_line(marked, "")
    assert story._best_line({"fen": fen, "arrows": [[chess.G8, chess.F6, story.GREEN]]}, "") == ""   # not the mover's piece


def test_a_pattern_card_is_about_move_quality_and_says_how_sure_it_is():
    from thoughtcoach import splits
    moves = [move(3, "Bc4", 0.30), move(4, "d3", 0.12)]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.42}})
    f = {"split": "clock", "bucket": "more", "key": "quality", "worse": True, "k": 12, "n": 60, "rest_k": 40, "rest_n": 480,
         "mine": 0.20, "base": 0.083, "p": 0.004, "clear": True, "quick": (10, 12, 0.60)}
    s = story.build(r, {"moves": []}, None, None, history={"share": {}, "note": {}, "split_moments": [{"ply": 7, "finding": f}]})
    card = next(b for b in s["beats"] if b["kind"] == "pattern")
    assert card["title"] == "With time in hand, your moves cost more"
    assert card["body"].startswith("4. d3 cost 12% of your win chance.")
    assert "12 of your 60 moves with time in hand cost 10% or more of your win chance (20%)" in card["body"]
    assert "For your other moves it is 40 of 480 (8%). That is a clear difference." in card["body"]
    # most moves are faster than the average move, so the costly ones are compared with the other moves there
    assert "10 were played faster than your average move (83%, against 60% of your other moves there): they were the quick ones" in card["body"]
    # the test behind "unlikely to be chance": the same rates on few moves are not enough, on many they are
    assert splits._two_rates_p(2, 10, 8, 80) > 0.05 > splits._two_rates_p(20, 100, 80, 800)
    assert {"critical", "threat"} <= splits.QUALITY_SKIP   # harder positions by definition, not situations


def test_the_focus_suggests_talking_or_arrows_when_one_was_barely_used():
    """Enough was recorded to judge the game, but one way of showing the thinking was hardly used: the focus keeps its
    finding and adds one sentence. Talking is only suggested with voice on."""
    moves = [move(p, "a3", 0.0) for p in range(3, 27, 2)] + [move(27, "Bc4", 0.30)]
    r = report(moves, {"missed_candidate": {"wp_lost": 0.30}})
    r["summary"]["moves_with_thoughts"] = 8
    arrow, word = {"kind": "candidate", "source": "arrow"}, {"kind": "candidate", "source": "voice", "utterance": "knight f3"}
    drew = {"windows": [{"ply": 2 * n - 1, "shapes": [arrow]} for n in range(3, 19, 2)]}          # arrows on 8 of 13 moves, no words
    r["voice"] = "on"
    f = story.build(r, {"moves": []}, drew, None)["focus"]
    assert f["key"] == "candidates" and "Voice was on" in f["habit"] and "only 0 of your 13 moves" in f["habit"]
    r["voice"] = "off"
    f = story.build(r, {"moves": []}, drew, None)["focus"]
    assert "record_tip" not in f and "Voice" not in f["habit"]                             # voice off: talking isn't suggested
    spoke = {"windows": [{"ply": 2 * n - 1, "shapes": [word] + ([arrow] if n == 3 else [])} for n in range(3, 19, 2)]}
    r["voice"] = "on"
    f = story.build(r, {"moves": []}, spoke, None)["focus"]
    assert "Arrows were drawn on only 1 of your 13 moves" in f["habit"]
    r["summary"]["moves_with_thoughts"], r["voice"] = 2, "off"                             # too little in all, voice off: arrows only
    f = story.build(r, {"moves": []}, None, None)["focus"]
    assert f["key"] == "input" and "sentence" not in f["habit"] and "arrow" in f["habit"]


def test_swindled_games_say_where_the_win_went_and_what_they_share():
    """A game you were clearly winning and didn't win: the move that gave it back, how fast it was played and what the
    clocks said; and with three such games, what they have in common. Counts only."""
    from thoughtcoach import swindled

    def game(back_at, spent, clock=200.0, opp=400.0):
        ms = []
        for n in range(1, 46):
            wp = 0.5 if n < 10 else 0.9
            loss = 0.6 if n == back_at else 0.0
            before = wp if n <= back_at else 0.3
            ms.append({"ply": 2 * n - 1, "move_number": n, "move_san": "Qh5", "wp_before": before, "wp_after": before - loss, "wp_loss": loss,
                       "time_spent": spent if n == back_at else 12, "clock_before": clock, "opp_clock": opp})
        return {"analysis": {"moves": ms}, "report": {"game": {"result": "0-1", "my_color": "white"}}}

    g = game(27, 3)
    gb = swindled.giveback(g["analysis"], g["report"]["game"])
    assert gb["move_number"] == 27 and gb["time"] == 3 and gb["usual"] == 12 and gb["peak"] == 0.9
    won = game(27, 3); won["report"]["game"]["result"] = "1-0"
    assert swindled.giveback(won["analysis"], won["report"]["game"]) is None        # a win is not a swindle against you
    assert swindled.across([g, game(35, 2)]) is None                                # two games are not a pattern
    s = swindled.across([g, game(35, 2), game(40, 30, clock=500.0), won])
    assert (s["n"], s["games"], s["fast"], s["timed"], s["behind"], s["from"], s["to"]) == (3, 4, 2, 3, 2, 27, 40)
    text = swindled.sentence(s)
    assert "In 3 of your 4 games" in text and "quicker than your usual in 2 of 3" in text and "less time than your opponent in 2 of 3" in text
    assert "between moves 27 and 40" in text


def test_a_card_after_what_would_you_play_shows_the_best_move():
    """The question is "what would you play here?": the next card's board has the engine's best move on it (and the
    move played), even when the card is about something else, such as their threat."""
    import inspect
    from thoughtcoach import story
    src = inspect.getsource(story.build)
    assert "_arrow(board, best, GREEN)" in src and "tries[:MAX_TRIES]" in src
    assert '"try_best"' in src and "try_best" in inspect.getsource(story.render)   # and in words, where a board can't show it


def test_a_threat_your_move_removed_is_not_called_left_on_the_board():
    """Their rook threatened to take yours; you took their rook. That threat is gone, whatever the move cost."""
    from thoughtcoach.story import threat_gone
    fen = "8/p3k1pp/1p2P3/1P2KP2/P1Rr4/2p3P1/2n4P/8 w - - 0 50"
    assert threat_gone({"fen": fen, "move_san": "Rxd4", "q3": {"threat_san": "Rxc4"}}) is True
    assert threat_gone({"fen": fen, "move_san": "h3", "q3": {"threat_san": "Rxc4"}}) is False     # the rook can still be taken
    assert threat_gone({"fen": fen, "move_san": "Rxc3", "q3": {"threat_san": "Rxc4"}}) is True    # the rook has moved away
    assert threat_gone({"fen": fen, "move_san": "h3", "q3": {}}) is False


def test_a_won_game_says_what_worked_and_keeps_real_mistakes_as_the_focus():
    """A win: what went right is counted and kept. With no real mistake it IS the focus ("Keep doing this"); with one,
    the mistake stays the focus and what worked is said beside it. A loss is unchanged."""
    from thoughtcoach import story

    def ctx(result, losses):
        ms = [{"ply": 2 * n - 1, "move_number": n, "move_san": "Nf3", "fen": chess.STARTING_FEN, "wp_before": 0.6, "wp_after": 0.6 - losses.get(n, 0),
               "wp_loss": losses.get(n, 0), "mistake": losses.get(n, 0) >= 0.05, "gap": "missed_candidate" if losses.get(n) else None,
               "clock_before": 300, "drawn_candidates": [], "q1": {}, "q3": {}, "q4": {}} for n in range(1, 21)]
        r = {"game": {"my_color": "white", "result": result, "id": "g"}, "thresholds": {"time_trouble": 30, "mistake": 0.05}, "moves": ms,
             "summary": {"by_gap": {"missed_candidate": {"wp_lost": sum(losses.values())}}, "q3_real_threats": 10, "q3_handled": 9,
                         "moves_with_thoughts": 20}, "insights": [], "voice": "off"}
        return story.Ctx(r, {"moves": []}, None, None)

    f = story.focus(ctx("1-0", {}))
    assert f["key"] == "keep" and f["title"] == "Keep doing this: you dealt with their threats" and f["tag"] == "What worked"
    assert "You answered 9 of their 10 real threats" in f["why"] and f["habit"].startswith("Keep asking what your opponent wants")
    f = story.focus(ctx("1-0", {12: 0.2}))
    assert f["key"] != "keep" and f["worked"]["title"] == "You dealt with their threats"   # the mistake is the focus, the strength is kept
    f = story.focus(ctx("1-0", {12: 0.04}))
    assert f["key"] == "keep"                                                               # a small slip isn't a true mistake
    f = story.focus(ctx("0-1", {}))
    assert f["key"] != "keep" and "worked" not in f                                         # a loss: as before
    src = __import__("inspect").getsource(story.render)
    assert "What worked, keep it:" in src
