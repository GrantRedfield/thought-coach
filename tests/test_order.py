"""The order arrows were drawn in (gaps.move_order) and the habits built from it (order.py)."""

from thoughtcoach import gaps, order


def shape(kind, frm, to, t, legal=True):
    return {"kind": kind, "from": frm, "to": to, "drawn_s": t, "legal": legal, "source": "arrow"}


def test_move_order_reads_the_sequence():
    window = {"shapes": [shape("candidate", "g1", "f3", 1.0), shape("opponent_idea", "d8", "h4", 2.0),
                         shape("candidate", "f1", "c4", 3.0), shape("candidate", "g1", "f3", 5.0),
                         shape("candidate", "e1", "g1", 6.0, legal=False), shape("candidate", "f1", "b5", 7.0)]}
    drawn = [{"move_uci": "g1f3", "move_san": "Nf3", "engine_candidate": False},
             {"move_uci": "f1c4", "move_san": "Bxc4", "engine_candidate": True},
             {"move_uci": "f1b5", "move_san": "Bb5", "engine_candidate": True}]
    o = gaps.move_order(window, drawn, "g1f3")
    assert o["first"] == "Nf3" and o["ideas"] == 3 and o["threat_first"] is False
    assert o["returned"] and o["first_played"] and o["forcing_drawn"] and not o["first_forcing"]
    assert o["best_rank"] == 2 and o["best_s"] == 3.0


def test_no_candidates_no_order():
    assert gaps.move_order({"shapes": [shape("opponent_idea", "d8", "h4", 1.0)]}, [], "e2e4") is None


def _m(costly, **o):
    base = {"first": "e4", "ideas": 2, "threat_first": None, "first_forcing": False, "forcing_drawn": False,
            "returned": False, "first_played": True, "best_rank": None, "best_s": None}
    return {"mistake": costly, "clock_before": 300, "order": {**base, **o}}


def test_habits_compare_costly_moves_with_and_without():
    moves = ([_m(False, threat_first=True) for _ in range(8)] + [_m(True, threat_first=False) for _ in range(6)]
             + [_m(False, threat_first=False) for _ in range(2)])
    games = [{"report": {"thresholds": {"time_trouble": 30}, "moves": moves}}]
    h = {e["key"]: e for e in order.habits(games)}
    t = h["threat"]
    assert t["share"] == (8, 16) and t["yes"] == (0, 8) and t["no"] == (6, 8) and t["p"] > 0.9
    page = order.section(games)
    assert "The order you look in" in page and "Their idea first" in page and "fewer costly moves" in page


def test_live_voice_notes_quote_words_and_skip_questions():
    from thoughtcoach import tone

    def row(i, mood, quote=None, wp=0.5):
        return {"ply": 2 * i, "move_number": i, "move_san": "e4", "mood": mood, "quote": quote, "wp_before": wp, "wp_after": wp}
    rows = [row(1, "upbeat", "I like this"), row(2, "upbeat", "this is great"), row(3, "neutral"), row(4, "neutral"),
            row(5, "worried", "is this just lost", 0.9), row(6, "worried", "this looks bad", 0.8)]
    notes = tone.live_notes({"moves": rows, "all_moves": 8, "all_talked": 6})
    heads = [n["head"] for n in notes]
    assert heads[0] == "Early on, your words sounded sure" and notes[0]["quote"] == "I like this"
    better = next(n for n in notes if n["head"] == "Better than it sounded")
    assert better["quote"] == "this looks bad"  # the question isn't used as evidence
    assert tone.live_notes({"moves": rows[:2]}) == []


def test_style_shown_only_once_established_and_compared_with_your_usual():
    from thoughtcoach import style

    def game(wide, n=12, first=0):
        ms = [{"ply": i, "clock_before": 300, "order": {"ideas": 4 if i < wide else 1, "threat_first": i < first}} for i in range(n)]
        return {"report": {"game": {"time_control": "600+0"}, "thresholds": {"time_trouble": 30}, "moves": ms}}
    few = style.profile([game(8)] * 2)
    assert few["breadth"]["label"] is None  # 2 games: not established, nothing shown
    prof = style.profile([game(8)] * 8)  # 96 decisions, two thirds wide: clearly an Explorer
    assert prof["breadth"]["label"] == "Explorer"
    c = style.compare(prof, game(2)["report"])
    b = next(x for x in c if x["axis"] == "breadth")
    assert b["how"] == "More focused than usual" and b["k"] == 2 and b["n"] == 12


def test_no_style_card_for_blitz():
    from thoughtcoach import style
    prof = {"breadth": {"label": "Explorer", "mean": 0.5}}
    rep = {"game": {"time_control": "180+0"}, "moves": [{"order": {"ideas": 1, "threat_first": None}}] * 10}
    assert style.compare(prof, rep) == []


def test_style_map_places_your_usual_and_this_game_in_their_corners():
    from thoughtcoach import style, story

    def game(wide, n=12, first=0):
        ms = [{"ply": i, "clock_before": 300, "order": {"ideas": 4 if i < wide else 1, "threat_first": i < first}} for i in range(n)]
        return {"report": {"game": {"time_control": "600+0"}, "thresholds": {"time_trouble": 30}, "moves": ms}}
    prof = style.profile([game(8, first=2)] * 8)  # wide, and their idea rarely first: a Creator
    sm = style.place(prof, game(8, first=10)["report"])  # this game: as wide, their idea first almost always
    assert sm["usual_style"] == "Creator" and sm["game_style"] == "Surveyor" and not sm["same"]
    html = story._style_map(sm)
    assert "This game: <b" in html and "Surveyor" in html and "more often than usual" in html
    assert html.count("class='q'") == 4 and html.count("class='si' data-s=") == 4  # every style explains itself
    assert "Their idea<br>first" in html and "More arrows drawn" in html  # both axes, in plain words
    assert style.place(None, game(8)["report"]) is None


def _style_game(wide, n=12, first=0, costly=()):
    ms = [{"ply": i, "clock_before": 300, "mistake": i in costly,
           "order": {"ideas": 4 if i < wide else 1, "threat_first": i < first}} for i in range(n)]
    return {"report": {"game": {"time_control": "600+0"}, "thresholds": {"time_trouble": 30}, "moves": ms}}


def test_talk_counts_lines_against_verdicts():
    from thoughtcoach import style
    k, n = style.talk_of({"segments": [{"text": "If he takes, I go knight d5 then rook d8. This looks better for me. Hello there everyone."}]})
    assert (k, n) == (1, 2)  # one line, one verdict; small talk isn't counted


def test_what_works_names_a_style_only_when_clearly_better():
    from thoughtcoach import style
    even = [_style_game(6, first=3, costly={0, 3, 6, 9})] * 8  # every corner goes wrong a third of the time
    w = style.what_works(even)
    assert w and w["best"] is None
    # wide decisions never go wrong, narrow ones often do: wide wins
    games = [_style_game(6, first=0, costly={6, 7, 8, 9})] * 10
    w = style.what_works(games)
    assert w["best"] == "cr" and w["tally"]["cr"] == (0, 60)


def test_style_story_shows_talk_trail_band_and_what_works():
    from thoughtcoach import style, story
    prof = style.profile([_style_game(8, first=2)] * 8)
    sm = style.place(prof, _style_game(8, first=10)["report"])
    more = {"style_talk": {"mean": 0.8, "lo": 0.74, "hi": 0.85, "n": 200, "games": 8, "label": "Calculator"},
            "style_this_talk": (14, 20), "style_trail": style.trail([_style_game(8, first=2)] * 3),
            "style_works": style.what_works([_style_game(6, first=0, costly={6, 7, 8, 9})] * 10)}
    html = story._style_map(sm, more) + story._talk_strip(more)
    assert html.count("class='pdot'") == 3 and "class='mband'" in html and ">Masters<" in html
    assert "Usually a <b>Calculator</b>" in html and "This game 70%" in html
    w = story._works_slide(more["style_works"])
    assert "You go wrong least as a" in w and "Creator" in w


def test_home_style_fingerprint_needs_a_settled_style():
    from thoughtcoach import home
    assert home.style_print([_style_game(8, first=2)] * 2) == ""  # too few games: nothing
    out = home.style_print([_style_game(8, first=2)] * 8)
    assert "Your thinking style" in out and "Explorer" in out and "masters" in out


def test_talk_class_leaves_out_questions_chat_and_narration():
    from thoughtcoach.style import talk_class
    assert talk_class("If he takes, I go knight d5, then rook d8.") == "line"
    assert talk_class("This looks better for me.") == "verdict"
    assert talk_class("Do I put it on e7, or do I put it on d6?") is None  # a question
    assert talk_class("Good old Charlie the cat.") is None  # small talk, not about the board
    assert talk_class("Our opponent responds with d4, we take on d4.") is None  # narrating moves already played
    assert talk_class("I want to keep control of g3 to stop his knight coming to g3.") is None  # one square, twice


def test_talk_strip_needs_enough_said_this_game_and_is_provisional():
    from thoughtcoach import story
    usual = {"mean": 0.8, "lo": 0.74, "hi": 0.85, "n": 200, "games": 8, "label": "Calculator"}
    assert story._talk_strip({"style_talk": usual, "style_this_talk": (4, 6)}) == ""  # too little said this game
    html = story._talk_strip({"style_talk": usual, "style_this_talk": (14, 20)})
    assert "provisional" in html and html.count("class='tend ") == 2 and html.count("class='tinfo' data-t=") == 2
    assert "<em>you, usually</em>" in html  # the Calculator end is marked as yours


def test_fingerprint_shows_a_strip_per_established_measure_and_explains_its_words():
    from thoughtcoach import progress_tab
    games = [dict(_style_game(8, first=2), talk=(16, 20)) for _ in range(8)]  # wide, own move first, mostly lines
    html = progress_tab.fingerprint(games)
    assert html.count("class='fpr'") == 3 and "Creator who talks in lines" in html
    for word in ("Focused", "Explorer", "Your move first", "Their idea first", "Verdicts", "Lines"):
        assert f">{word}</button>" in html  # every word is a button
    assert html.count("class='fpx' data-k=") == 6 and "Explorer · you" in html  # each has its explanation; yours is marked
    assert html.count("class='fpm'") == 2  # the masters' band only where their spread is measured (not for talk yet)
    assert progress_tab.fingerprint([_style_game(8)] * 2) == ""  # too few games: nothing
    silent = progress_tab.fingerprint([_style_game(8, first=2)] * 8)
    assert silent.count("class='fpr'") == 2 and "How you talk it through" not in silent  # no voice: the talk strip stays out


def test_wide_counts_arrows_for_both_sides():
    from thoughtcoach import style
    # a new review records how many of their moves were drawn; an old one is read from the list of their ideas
    assert style.arrows({"order": {"ideas": 1, "theirs": 3}}) == 4 and style.wide({"order": {"ideas": 1, "theirs": 3}})
    old = {"order": {"ideas": 2}, "drawn_opponent_ideas": ["Ne2", "Rc1 (arrow+said)", "e2-e1", "Qd4 (said)"]}
    assert style.arrows(old) == 4          # two of mine, two legal arrows of theirs; the illegal one and the said-only one don't count
    assert not style.wide({"order": {"ideas": 3}, "drawn_opponent_ideas": []})   # three of my own moves alone is no longer wide


def test_every_pass_counts_not_only_the_first_arrow():
    on = lambda s, secs: {**s, "on_board_s": secs}  # noqa: E731
    # yours, cleared; theirs, cleared; then two of yours together (the second drawn while the first is still there)
    window = {"shapes": [on(shape("candidate", "g1", "f3", 1.0), 1.0), on(shape("opponent_idea", "d8", "h4", 3.0), 1.5),
                         on(shape("candidate", "f1", "c4", 6.0), 4.0), on(shape("candidate", "f1", "b5", 7.0), 1.0)]}
    assert [len(p) for p in gaps.passes(window)] == [1, 1, 2]
    o = gaps.move_order(window, [], "g1f3")
    assert o["threat_first"] is False and (o["their_starts"], o["passes"]) == (1, 3)
    assert gaps.starts(o) == (1, 3) and gaps.their_led(o) is False
    # an arrow never cleared before the move keeps everything after it in the same pass
    stay = {"shapes": [shape("opponent_idea", "d8", "h4", 1.0), on(shape("candidate", "g1", "f3", 2.0), 0.5), shape("candidate", "f1", "c4", 4.0)]}
    assert [len(p) for p in gaps.passes(stay)] == [3] and gaps.their_led(gaps.move_order(stay, [], "g1f3")) is True
    # a review saved before passes were counted: its first arrow counts as its one pass, until repass reads the saved arrows
    old = {"moves": [{"ply": 5, "order": {"ideas": 2, "threat_first": False}}, {"ply": 7, "order": {"ideas": 1, "threat_first": None}}]}
    assert gaps.starts(old["moves"][0]["order"]) == (0, 1) and gaps.starts(old["moves"][1]["order"]) is None
    assert gaps.repass(old, {"windows": [{"ply": 5, **window}]}) == 1 and gaps.repass(old, {"windows": [{"ply": 5, **window}]}) == 0
    assert gaps.starts(old["moves"][0]["order"]) == (1, 3)


def test_the_style_axis_is_the_share_of_passes_given_in_decisions():
    from thoughtcoach import style

    ms = [{"ply": i, "clock_before": 300, "order": {"ideas": 2, "threat_first": False, "passes": 4, "their_starts": 1}} for i in range(8)]
    assert style.counts({"moves": ms})["their_first"] == (2, 8)   # a quarter of 32 passes, over 8 decisions
    h = next(e for e in order.habits([{"report": {"moves": [{**m, "order": {**_m(False)["order"], **m["order"]}} for m in ms]}}]) if e["key"] == "threat")
    assert h["share"] == (8, 32)
