"""The seven sins (thoughtcoach/sins.py): each sign is a counted fact from the review, and nothing is read without it."""

from thoughtcoach import sins

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
PAWNS = "4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1"  # exd5 wins a pawn; e5 takes nothing


def make(changes=None, tc="600+0", insights=None, voice="off"):
    """A quiet 40-move game as White, 10 s a move, level throughout; `changes` overrides moves by number:
    {n: {"loss": .2, "t": 3, "clock": 20, "m": {report fields}, "r": {analysis fields}}}."""
    changes = changes or {}
    rep, ana, wp = [], [], 0.5
    for n in range(1, 41):
        c = changes.get(n, {})
        wp = c.get("before", wp)
        loss = c.get("loss", 0.0)
        ply = 2 * n - 1
        rep.append({"ply": ply, "move_number": n, "move_san": "Nf3", "fen": START, "wp_before": wp, "wp_after": wp - loss,
                    "wp_loss": loss, "best_move_san": "e4", "clock_before": c.get("clock", 600 - 10 * n),
                    "drawn_candidates": [], "drawn_opponent_ideas": [], "order": {}, "reply": {"san": "d5", "recorded": False},
                    "gap": None, "mistake": loss >= 0.05, **c.get("m", {})})
        ana.append({"ply": ply, "move_number": n, "time_spent": c.get("t", 10), "played_line_san": f"{n}. Nf3 d5",
                    "candidates": [{"move_san": "e4", "wp": wp, "line_san": f"{n}. e4 e5"},
                                   {"move_san": "d4", "wp": wp - 0.04, "line_san": f"{n}. d4 d5"}],
                    "candidates_may_be_truncated": False, **c.get("r", {})})
        wp -= loss
    return {"report": {"game": {"my_color": "white", "time_control": tc, "result": "0-1"}, "thresholds": {"time_trouble": 30},
                       "moves": rep, "voice": voice, "insights": insights or []},
            "analysis": {"moves": ana}}


def found(g):
    s = sins.game(g["report"], g["analysis"])
    return {k: v for k, v in s["found"].items() if v}, s


def test_a_quiet_game_shows_no_sin():
    f, s = found(make())
    assert f == {} and s["top"] is None and s["n"] == 0


def test_thinking_is_a_long_think_that_cost_or_a_good_first_arrow_left():
    f, s = found(make({20: {"loss": 0.12, "t": 95}}))
    assert list(f) == ["thinking"] and s["top"] == "thinking"
    assert "95 s think" in f["thinking"][0]["text"] and "your usual in this game: 10 s" in f["thinking"][0]["text"]
    assert found(make({20: {"loss": 0.12, "t": 35}}))[0] == {}                       # 35 s isn't a long think in a 10-minute game
    assert found(make({20: {"loss": 0.0, "t": 95}}))[0] == {}                        # a long think that cost nothing is no sin
    first = {"order": {"first": "e4", "ideas": 3}, "drawn_candidates": [{"move_san": "e4", "legal": True, "played": False, "loss": 0.0},
                                                                          {"move_san": "Nf3", "legal": True, "played": True, "loss": 0.12}]}
    f, _ = found(make({20: {"loss": 0.12, "m": first}}))
    assert "your first arrow was e4, a good move" in f["thinking"][0]["text"]


def test_blinking_is_the_only_move_missed_at_your_usual_speed():
    only = {"candidates": [{"move_san": "e4", "wp": 0.5, "line_san": "20. e4 e5"}]}
    f, _ = found(make({20: {"loss": 0.2, "t": 4, "r": only}}))
    assert list(f) == ["blinking"] and "only one move held the position here (e4)" in f["blinking"][0]["text"]
    assert "blinking" not in found(make({20: {"loss": 0.2, "t": 4}}))[0]             # two good moves: not a moment missed
    assert "blinking" not in found(make({20: {"loss": 0.2, "t": 40, "r": only}}))[0]  # you did slow down
    f, _ = found(make({20: {"before": 0.8, "loss": 0.3, "t": 0}}))                    # their move handed you 30%, answered at once
    assert "had just handed you a chance" in f["blinking"][0]["text"] and "came at once" in f["blinking"][0]["text"]


def test_materialism_is_material_taken_at_a_cost_where_the_best_move_took_nothing():
    grab = {"m": {"fen": PAWNS, "move_san": "exd5", "best_move_san": "e5"},
            "r": {"played_line_san": "20. exd5 Kd7", "candidates": [{"move_san": "e5", "wp": 0.5, "line_san": "20. e5 Kd7"},
                                                                     {"move_san": "Kd2", "wp": 0.47, "line_san": "20. Kd2 Kd7"}]}}
    f, _ = found(make({20: {"loss": 0.1, **grab}}))
    assert list(f) == ["materialism"] and "took material" in f["materialism"][0]["text"] and "e5, took nothing" in f["materialism"][0]["text"]
    assert found(make({20: {"loss": 0.0, **grab}}))[0] == {}                         # taking material that cost nothing is fine


def test_egoism_needs_your_ideas_on_record_and_none_of_theirs():
    mine = {"gap": "opponent_idea", "drawn_candidates": [{"move_san": "Nf3", "legal": True, "played": True, "loss": 0.1}]}
    f, _ = found(make({20: {"loss": 0.1, "m": mine}}))
    assert list(f) == ["egoism"] and "1 idea of your own in your recorded thinking and none of theirs" in f["egoism"][0]["text"]
    assert found(make({20: {"loss": 0.1, "m": {**mine, "drawn_opponent_ideas": ["d5"]}}}))[0] == {}  # you drew their idea
    assert found(make({20: {"loss": 0.1, "m": {"gap": "opponent_idea"}}}))[0] == {}   # nothing recorded: nothing to read


def test_looseness_is_one_sign_for_a_run_of_slips_or_a_drift():
    f, _ = found(make({20: {"loss": 0.15}, 21: {"loss": 0.12}, 22: {"loss": 0.12}}))
    assert list(f) == ["looseness"] and len(f["looseness"]) == 1
    assert found(make({20: {"loss": 0.15}, 21: {"loss": 0.08}}))[0] == {}             # a small slip after a big one: too common to be a sign
    assert "1 move after 20. Nf3 did" in f["looseness"][0]["text"]
    f, _ = found(make({n: {"loss": 0.04} for n in (20, 21, 22, 23)}))
    assert list(f) == ["looseness"] and "no single big mistake, 4 small ones in 5 moves" in f["looseness"][0]["text"]
    assert found(make({20: {"loss": 0.15}, 30: {"loss": 0.08}}))[0] == {}             # ten moves apart: two separate mistakes


def test_perfectionism_is_long_thinks_on_even_choices_then_time_trouble():
    even = {"candidates": [{"move_san": m, "wp": 0.5, "line_san": f"10. {m} e5"} for m in ("e4", "d4", "c4")]}
    ch = {n: {"t": 60, "r": even} for n in (10, 11)}
    assert found(make(ch))[0] == {}                                                  # no time trouble later: no sin
    ch.update({n: {"clock": 15, "t": 2} for n in (38, 39, 40)})
    ch[39]["loss"] = 0.2
    f, _ = found(make(ch))
    assert "perfectionism" in f
    t = f["perfectionism"][0]["text"]
    assert "120 s went on 2 moves where three or more moves were about as good" in t and "3 of your moves were played with under 30 s left" in t
    assert "1 of them costing win chance" in t


def test_wanting_is_only_read_from_your_voice():
    lost_heart = [{"kind": "gave_up", "ply": 39, "weight": 0.9, "body": "Around move 20 you said 'it's over'. The engine still gave you a 40% chance."}]
    f, _ = found(make({20: {"before": 0.4}, 21: {"loss": 0.1}}, insights=lost_heart, voice="on"))
    assert "wanting" in f and "you said 'it's over'" in f["wanting"][0]["text"] and f["wanting"][0]["weight"] == 0.1
    f, s = found(make({20: {"before": 0.9, "loss": 0.2}}))                           # a costly move while winning, nothing said
    assert "wanting" not in f and s["voice"] is False


def test_across_games_a_sin_is_yours_only_when_it_clearly_leads():
    loose = make({20: {"loss": 0.15}, 21: {"loss": 0.12}})
    think = make({20: {"loss": 0.12, "t": 95}})
    assert sins.across([loose] * 4) is None                                          # four games are not a pattern
    a = sins.across([loose, loose, loose, think, make()])
    assert a["games"] == 5 and a["tally"]["looseness"]["games"] == 3 and a["tally"]["thinking"]["games"] == 1 and a["top"] == "looseness"
    assert "Across your 5 games, “Slips in a row”" in sins.sentence(a) and "showed in 3" in sins.sentence(a)
    tie = sins.across([loose, loose, think, think, make()])
    assert tie["top"] is None and "none of these shows clearly more often" in sins.sentence(tie)


def test_the_story_card_names_the_game_s_sin_credits_the_book_and_is_left_off_the_public_sample():
    import inspect
    from thoughtcoach import story

    g = make({20: {"loss": 0.12, "t": 95}})
    a = sins.across([g] * 5)
    page = story._sins_slide({"sins": {**sins.game(g["report"], g["analysis"]), "across": a}, "plies": [], "color": "white"})
    assert "What cost you most: <b>Overthinking</b>" in page and "5 of 5 games" in page and "To try:" in page
    assert "Jonathan Rowson" in page and "Thought Coach's own reading" in page
    assert "“Playing the result” is read only from your voice" in page               # said when the game had no voice
    import re
    assert not re.search(r"\bsins?\b", re.sub(r"<[^>]+>", " ", page).lower())         # plain language: the word is never shown
    assert not re.search(r"\bsins?\b", (sins.sentence(a) + " ".join(sins.NAME.values()) + " ".join(sins.TRY.values())).lower())
    for word in ("you missed", "you failed", "you forgot"):                         # counted, not judged
        assert word not in page.lower()
    quiet = make()
    page = story._sins_slide({"sins": {**sins.game(quiet["report"], quiet["analysis"]), "across": None}, "plies": [], "color": "white"})
    assert "None of the seven showed in this game" in page
    assert 'if story.get("sins") and not player and story["sins"].get("top")' in inspect.getsource(story.render)  # only when one showed


def test_result_words_are_about_the_result_not_a_move():
    said = lambda t: bool(sins.RESULT_TALK.search(t))  # noqa: E731
    for t in ("this is totally winning", "I'm up a pawn", "feel like it should be winning", "crushing", "he should resign"):
        assert said(t), t
    for t in ("a good square on d4", "that should be good for me too", "winning all of white's pieces", "winning material somehow",
              "that might be a beautiful move", "better for me", "it's over there"):
        assert not said(t), t


def test_a_long_think_needs_a_big_cost_and_a_tiny_clock_is_not_read():
    assert found(make({20: {"loss": 0.06, "t": 95}}))[0] == {}                       # a long think and a small cost: not a sign
    assert "thinking" in found(make({20: {"loss": 0.12, "t": 95}}))[0]
    assert sins._base("15+15") is None and sins._base("600+0") == 600
