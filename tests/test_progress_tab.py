"""The Progress tab: the four questions as last-5-against-before, the style map over time, true-only milestones."""

from thoughtcoach import home, progress_tab as pt


def _game(gid, q4=(5, 10), q1=(1, 2), shown=(10, 10), through=0, threats=4, wide=0, their=0, decisions=0):
    """One rapid game: q4/q1 as (found, positions), `shown` moves with thinking of moves reviewed, `threats` real
    threats with `through` left unstopped, and `decisions` recorded decisions (`wide` with 3+ ideas, `their` with
    their idea first)."""
    moves = [{"q3": {"status": "not_drawn" if i < through else "handled", "threat_san": "Bxf7"}} for i in range(threats)]
    moves += [{"order": {"ideas": 3 if i < wide else 1, "threat_first": i < their}} for i in range(decisions)]
    summary = {"q1_found": q1[0], "q1_weaknesses": q1[1], "q2_found": 0, "q2_positions": 0,
               "q4_best_considered": q4[0], "q4_positions": q4[1], "moves_with_thoughts": shown[0], "moves_reviewed": shown[1]}
    return {"id": gid, "analysis": {}, "report": {"game": {"id": gid, "time_control": "600+0"}, "summary": summary,
                                                  "thresholds": {"time_trouble": 30}, "moves": moves}}


def _by_key(games):
    return {t["key"]: t for t in pt.question_trends(games)}


def test_a_question_improves_only_with_enough_positions_on_both_sides():
    games = [_game(f"a{i}", q4=(3, 10)) for i in range(6)] + [_game(f"b{i}", q4=(8, 10)) for i in range(5)]
    t = _by_key(games)
    assert t["q4"]["recent"] == (40, 50) and t["q4"]["before"] == (18, 60) and t["q4"]["p"] > 0.95
    assert pt.change(t["q4"]["p"], t["q4"]["limited"])[:2] == ("good", "▲ Improving")
    # q1: 5 of 10 against 6 of 12, the same rate: no change is claimed
    assert pt.change(t["q1"]["p"], t["q1"]["limited"])[1] == "± No clear change"
    # q2 never came up: nothing is claimed, and the card says what it takes
    assert t["q2"]["p"] is None
    page = pt.questions(games)
    assert "Not enough yet" in page and "80% <small>was 30%</small>" in page
    assert "40 of 50 in your last 5 games, 18 of 60 before" in page and "Almost certainly a real change" in page
    assert "considered" not in page  # evidence wording: what was recorded, never what was considered


def test_few_positions_stop_at_a_trend_and_a_drop_is_named():
    assert pt.change(0.93, limited=True)[1] == "▲ Promising trend"
    assert pt.change(0.1, limited=False)[:2] == ("bad", "▼ Recent decline")
    assert pt.change(0.1, limited=True)[0] == "caution"
    assert pt.change(None)[1] == "Not enough yet"


def test_no_trend_before_there_are_games_to_compare_with():
    games = [_game(f"a{i}") for i in range(3)]
    assert all(t["p"] is None for t in pt.question_trends(games))
    assert "A trend needs more than 5 rapid games: you have 3" in pt.questions(games)
    assert pt.questions(games[:1]) == ""


def test_milestones_only_when_true():
    quiet = [_game(f"a{i}", shown=(5, 10), through=1) for i in range(4)]
    assert pt.milestones(quiet) == []
    games = quiet[:2] + [_game(f"b{i}", shown=(19, 20)) for i in range(3)]
    texts = [m["text"] for m in pt.milestones(games)]
    assert "3 games in a row with an arrow or words on at least 9 of every 10 moves" in texts
    assert "3 games in a row with every real threat stopped" in texts
    assert "5 rapid and classical games reviewed" in texts
    assert not any("style settled" in t for t in texts)
    # one slip in the latest game ends both streaks
    texts = [m["text"] for m in pt.milestones(games + [_game("c", shown=(2, 20), through=2)])]
    assert not any("in a row" in t for t in texts)
    assert pt.milestones_html([]) == ""


def test_style_trail_marks_the_latest_game_and_a_real_shift():
    narrow = [_game(f"a{i}", decisions=20, wide=2, their=4) for i in range(6)]
    wide = [_game(f"b{i}", decisions=20, wide=15, their=4) for i in range(5)]
    page = pt.style_trail(narrow + wide)
    assert page.count("class='pmd") == 10 and page.count("pmd latest") == 1  # style.trail keeps the last 10
    assert "Lately you&#x27;ve been looking wider" in page and "no corner is better" in page
    assert ">Masters<" in page
    assert pt.style_trail(narrow[:1]) == ""
    assert "No clear shift" in pt.style_trail(narrow + narrow[:2])


def test_current_focus_leads_and_says_when_it_has_no_games_yet():
    focus = {"key": "candidates", "title": "Find a second candidate"}
    games = [_game(f"a{i}", q4=(3, 10)) for i in range(4)] + [_game(f"b{i}", q4=(8, 10)) for i in range(4)]
    stories = {g["id"]: {"focus": focus} for g in games[3:]}
    items = home.habits.compute(games, stories)
    page = home.focus_lead(items, stories["b3"])
    assert "Am I getting better at how I think?" in page and "Find a second candidate" in page
    assert "yours in 4 rapid or classical games so far" in page and "Improving" in page and "u-ev" in page
    new = home.focus_lead(items, {"focus": {"key": "q3", "title": "Ask: what does my opponent want?"}})
    assert "no rapid or classical game with it yet" in new and "Insufficient evidence" in new
    assert home.focus_lead(items, {}) == ""


def test_since_your_last_visit_carries_what_the_browser_needs():
    focus = {"key": "candidates", "title": "Find a second candidate"}
    games = [_game(f"a{i}", q4=(3, 10)) for i in range(6)] + [_game(f"b{i}", q4=(8, 10), shown=(19, 20)) for i in range(5)]
    for i, g in enumerate(games):
        g["played"] = f"2026.11.{10 + i:02d} 20:00:00"
    stories = {g["id"]: {"focus": focus} for g in games[5:]}
    items = home.habits.compute(games, stories)
    page = home.since_visit(games, [], items, stories["b4"])
    assert page.startswith("<section class='since' hidden")  # the page's script decides whether there's news to show
    assert pt.played_ms(games[0]) == 1794340800000 and "&quot;t&quot;:1794340800000" in page
    assert "&quot;k&quot;:19,&quot;n&quot;:20" in page  # moves with an arrow or words, per game
    assert "Find a second candidate" in page and "Improving" in page
    assert "What are my candidate moves?" in page and "80%, was 30%" in page and "40 of 50 in your last 5 games" in page
    assert "games in a row with an arrow or words" in page and "/training/" in page
    assert "considered" not in page


def test_since_your_last_visit_says_when_nothing_moved_and_needs_dated_games():
    games = [_game(f"a{i}") for i in range(11)]
    assert home.since_visit(games, [], [], None) == ""  # no dates: the browser couldn't tell what's new
    for i, g in enumerate(games):
        g["played"] = f"2026.11.{10 + i:02d}"
    page = home.since_visit(games, [], [], None)
    assert pt.moved(pt.question_trends(games)) is None and "Nothing moved clearly" in page
    assert "Your focus" not in page
    assert pt.played_ms({"played": "sometime"}) is None
