"""The Progress tab: the four questions as last-5-against-before, the style map over time, true-only milestones."""

from thoughtcoach import home, progress_tab as pt


def _game(gid, q4=(5, 10), q1=(1, 2), shown=(10, 10), through=0, threats=4, wide=0, their=0, decisions=0):
    """One rapid game: q4/q1 as (found, positions), `shown` moves with thinking of moves reviewed, `threats` real
    threats with `through` left unstopped, and `decisions` recorded decisions (`wide` with 3+ ideas, `their` with
    their idea first)."""
    moves = [{"q3": {"status": "not_drawn" if i < through else "handled", "threat_san": "Bxf7"}} for i in range(threats)]
    moves += [{"order": {"ideas": 4 if i < wide else 1, "threat_first": i < their}} for i in range(decisions)]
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
    assert "Not enough yet" in page and "<p class='pqv'><b>80%</b>" in page and "<p class='pqd'>Previously 30% · +50 points</p>" in page
    assert "40 of 50 in your last 5 games, 18 of 60 in the games before" in page and "The evidence for a real change is strong" in page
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
    assert ">Masters<" in page and "where masters sit<" not in page  # always written in the middle of its box
    assert pt.style_trail(narrow[:1]) == ""
    assert "No clear shift" in pt.style_trail(narrow + narrow[:2])


def test_current_focus_leads_and_says_when_it_has_no_games_yet():
    focus = {"key": "candidates", "title": "Find a second candidate"}
    games = [_game(f"a{i}", q4=(3, 10)) for i in range(4)] + [_game(f"b{i}", q4=(8, 10)) for i in range(4)]
    stories = {g["id"]: {"focus": focus} for g in games[3:]}
    items = home.habits.compute(games, stories)
    page = home.focus_lead(items, stories["b3"])
    assert "Is your focus working?" in page and "Find a second candidate" in page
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
    assert "games in a row with an arrow or words" in page and "data-open-tab='form'" in page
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


# ---------------------------------------------------------------- something we noticed (noticed.py)


def _nmove(n, mistake=False, loss=0.0, cands=(), opp=(), order=None, wp=0.5, reply=None, t=10.0):
    return {"move_number": n, "mistake": mistake, "wp_loss": loss, "wp_before": wp, "own_time_s": t, "best_move_san": "e4",
            "drawn_candidates": [{"move_san": s, "legal": True, "how": how, "engine_candidate": good} for s, how, good in cands],
            "drawn_opponent_ideas": list(opp), "order": order, "reply": reply}


def _ngame(gid, moves):
    return {"id": gid, "analysis": {}, "report": {"game": {"id": gid, "time_control": "600+0"}, "summary": {},
                                                  "thresholds": {"time_trouble": 30}, "moves": moves}}


def test_noticed_one_slip_brings_another_only_when_the_counts_carry_it():
    from thoughtcoach import noticed
    # after each 12% slip the next three moves go wrong; elsewhere almost never
    moves = []
    for i in range(10):
        moves += [_nmove(4 * i + 1, True, 0.12)] + [_nmove(4 * i + 2 + j, j < 2, 0.06 if j < 2 else 0) for j in range(3)]
    moves += [_nmove(100 + i) for i in range(60)]
    f = noticed.after_slip([_ngame("a", moves)])
    assert f and f["title"] == "One slip tends to bring another" and "a real difference" in f["body"]
    assert f["tone"] == "caution" and f["n"] >= 8
    calm = [_nmove(i, i % 5 == 0, 0.06 if i % 5 == 0 else 0) for i in range(60)]
    assert noticed.after_slip([_ngame("b", calm)]) is None  # no slips of 10%: nothing to compare
    assert noticed.findings([_ngame("b", calm)]) == []


def test_noticed_said_against_drawn_and_wording():
    from thoughtcoach import noticed
    moves = [_nmove(i, cands=[("Nf3", "arrow+said", True), ("Qh5", "arrow", False), ("Bc4", "arrow", i % 5 == 0)]) for i in range(40)]
    f = noticed.said_drawn([_ngame("a", moves)])
    assert f["title"] == "The ideas you say out loud are your better ones" and "40 of 40 (100%)" in f["body"]
    for g in noticed.findings([_ngame("a", moves)], speech=True):
        assert "considered" not in g["title"] + g["body"] + g["detail"]


def test_noticed_confounded_directions_are_never_claimed():
    from thoughtcoach import noticed
    # moves with something recorded go wrong more (they're the hard ones): not a finding
    moves = [_nmove(i, mistake=i % 2 == 0, loss=0.06, cands=[("Nf3", "arrow", True)]) for i in range(40)]
    moves += [_nmove(100 + i) for i in range(40)]
    assert noticed.quiet_cost([_ngame("a", moves)]) is None
    # the other way round is one
    moves = [_nmove(i, mistake=i % 2 == 0, loss=0.06) for i in range(40)]
    moves += [_nmove(100 + i, cands=[("Nf3", "arrow", True)]) for i in range(40)]
    assert noticed.quiet_cost([_ngame("a", moves)])["title"] == "Moves with nothing recorded go wrong more often"


def test_noticed_speech_findings_stay_off_until_checked():
    from thoughtcoach import noticed
    tone = [{"mood": "worried", "wp_before": 0.8, "costly": False, "tt": False, "phrases": [], "quote": "this is bad"}] * 30
    tone += [{"mood": "upbeat", "wp_before": 0.8, "costly": False, "tt": False, "phrases": [], "quote": "nice"}] * 30
    g = _ngame("a", [])
    g["report"]["tone"] = {"moves": tone}
    assert noticed.SPEECH is False and noticed.findings([g]) == []
    [f] = noticed.findings([g], speech=True)
    assert f["key"] == "outlook" and f["title"] == "You tend to sound worse than your position is"


def test_noticed_card_and_list():
    from thoughtcoach import noticed
    assert noticed.card([]) == "" and noticed.section([]) == ""
    f = noticed._finding("after_slip", "One slip tends to bring another", "Body.", 39, "moves after a slip", 0.98, "caution", "Why.")
    card, sec = noticed.card([f, f]), noticed.section([f])
    assert card.startswith("<section class='noticed' hidden") and card.count("class='ntc'") == 2 and "All 2 findings" in card
    assert "What happened" in card and "u-ev" in card  # labelled as an observation, with what it rests on
    assert "What we&#x27;ve noticed" in sec or "What we've noticed" in sec
    assert "<summary>One slip tends to bring another</summary>" in sec and "Why." in sec


def test_thin_games_are_placed_together_on_the_style_map():
    """A game with too few recorded decisions joins the ones after it until there are enough for one dot; thin games
    left at the end join the last dot, so the latest dot is never out of date; a full game stays a dot of its own."""
    from thoughtcoach import style

    thin = [_game(f"t{i}", decisions=2, wide=1, their=1) for i in range(7)]     # 2 decisions each: 3 games to a dot
    full = _game("f0", decisions=20, wide=15, their=4)
    trail = style.trail(thin[:3] + [full] + thin[3:])
    assert [t["ids"] for t in trail] == [["t0", "t1", "t2"], ["f0"], ["t3", "t4", "t5", "t6"]]
    assert trail[0]["id"] == "t2" and trail[0]["games"] == 3 and trail[0]["breadth"] == 0.5 and trail[1]["games"] == 1
    assert style.trail(thin[:2]) == []                                         # never enough: no dot
    assert style.trail([_game("none"), full])[0]["ids"] == ["f0"]              # nothing recorded: in no dot
    page = pt.style_trail(thin[:3] + [full] + thin[3:])
    assert page.count("class='pmd") == 3 and "Your latest 4 games" in page and "3 games together" in page
    assert "A dot can be several games" in page and "recorded decisions in 8 games" in page
    assert "A dot can be several games" not in pt.style_trail([full, full])
