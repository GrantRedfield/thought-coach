"""Personal training positions (thoughtcoach/training.py): picked by the thinking habit, checked against a second
look by the engine, and ranked so one bad game can't decide the focus."""

from thoughtcoach import training

FEN = "r2q1rk1/pp2bppp/n1p1pnb1/8/2PPp1P1/P1N1B2P/1PQ1NP2/2KR1B1R b - - 0 11"


def mv(ply=22, **kw):
    return {"fen": FEN, "move_san": "Rc8", "move_number": ply // 2, "ply": ply, "wp_loss": 0.2, "wp_before": 0.5, "wp_after": 0.3,
            "best_move_san": "b5", "clock_before": 200, "drawn_candidates": [], "drawn_opponent_ideas": [], **kw}


def game(gid, moves, date="2026.11.20"):
    return {"id": gid, "played": date, "analysis": {"moves": []},
            "report": {"game": {"my_color": "black", "time_control": "600+0", "date": date, "white": "them", "black": "me"},
                       "thresholds": {"time_trouble": 30}, "moves": moves, "summary": {}}}


def test_positions_are_picked_by_habit_not_by_size():
    g = game("a", [mv(22, q3={"status": "not_drawn", "threat_san": "Nf4", "swing": 0.2}),
                   mv(24, q3={"status": "spotted", "threat_san": "Nf4", "swing": 0.2}),
                   mv(26, gap="wrongly_rejected", wp_loss=0.08),
                   mv(28, gap="missed_candidate", wp_loss=0.4),
                   mv(30, wp_loss=0.03, gap="missed_candidate"),            # too small to practise
                   mv(32, gap="missed_candidate", clock_before=10)])        # time trouble: no time to think
    ps = training.select(g)
    assert [p["kind"] for p in ps] == ["threat_seen", "threat", "dropped", "candidates"]
    assert ps[1]["threat"]["san"] == "Nf4" and ps[1]["threat"]["gain"] == 0.2 and len(ps[1]["threat"]["uci"]) == 4
    assert ps[0]["mode"] == "threats" and ps[2]["skill"] == "trust" and "What does White want" in ps[1]["q"]


def test_a_story_moment_is_always_offered():
    g = game("a", [mv(40, wp_loss=0.09)])  # no habit found, but the story shows it
    ps = training.select(g, story={"beats": [{"ply": 40, "kind": "turning"}]})
    assert [(p["ply"], p["story"], p["kind"]) for p in ps] == [(40, True, "candidates")]


def scored(**kw):
    p = {"kind": "candidates", "move_uci": "c8c7", "best": "b5", "wp_before": 0.5,
         "moves": [{"uci": "b7b5", "san": "b5", "wp": 0.52}, {"uci": "a7a5", "san": "a5", "wp": 0.5}, {"uci": "c8c7", "san": "Rc7", "wp": 0.3}]}
    p.update(kw)
    return p


def test_validation_drops_what_a_second_look_disagrees_with():
    assert training.validate(scored()) == (True, "ok")
    assert not training.validate(scored(wp_before=0.75))[0]  # the evaluation moved a lot between searches
    assert not training.validate(scored(move_uci="a7a5"))[0]  # the move played isn't a mistake after all
    bad_best = scored(moves=[{"uci": "a7a5", "san": "a5", "wp": 0.6}, {"uci": "b7b5", "san": "b5", "wp": 0.45},
                             {"uci": "c8c7", "san": "Rc7", "wp": 0.3}], wp_before=0.58)
    assert training.validate(bad_best) == (False, "the review's best move doesn't hold up on a second look")
    assert not training.validate(scored(kind="threat"))[0]  # a threat exercise needs a threat


def test_one_bad_game_cannot_top_the_list():
    def threats(k, n):
        return [mv(2 * i + 2, q3={"status": "not_drawn" if i < k else "handled", "threat_san": "Nf4", "swing": 0.2}) for i in range(n)]
    one_bad = game("x", threats(5, 5))
    steady = [game(f"g{i}", threats(1, 5), f"2026.11.{10 + i}") for i in range(6)]
    ws = training.weaknesses(steady + [one_bad], [])
    q3 = next(w for w in ws if w["key"] == "q3")
    assert q3["games_with"] == 7 and q3["bad"] == 11 and q3["n"] == 35 and q3["strength"] == "solid"
    alone = training.weaknesses([one_bad], [])
    w = next(w for w in alone if w["key"] == "q3")
    assert w["strength"] == "early" and w["games_with"] == 1
    assert w["score"] < q3["score"]  # all five in one game counts for less than a habit across seven


def test_export_reuses_the_engine_scores_and_reports_what_it_left_out():
    g = game("a", [mv(22, gap="missed_candidate"), mv(24, gap="missed_candidate", wp_before=0.9)])
    fresh = training.select(g)
    played = fresh[0]["move_uci"]  # Rc8 in this position, as the review has it
    moves = [{"uci": "b7b5", "san": "b5", "wp": 0.52}, {"uci": "a7a5", "san": "a5", "wp": 0.5}, {"uci": played, "san": "Rc8", "wp": 0.3}]
    old = {"positions": [{"id": "a-22", "moves": moves, "their_moves": {}, "engine": {"name": "sf"}, "kind": "stale"},
                         {"id": "a-24", "moves": moves, "their_moves": {}, "engine": {"name": "sf"}}]}
    out = training.export([g], {}, {}, None, old)  # no engine needed: both were scored before
    assert [(p["id"], p["kind"]) for p in out["positions"]] == [("a-22", "candidates")]  # picked again, scores reused
    assert out["dropped"] == [{"id": "a-24", "why": "the evaluation is unstable between searches"}]


def test_first_review_leads_with_one_moment_and_the_focus(tmp_path):
    import json
    from thoughtcoach.worker import first_insight
    story = {"focus": {"key": "candidates", "title": "Checks first", "habit": "Run through checks.", "why": "At 29. b5 ..."},
             "beats": [{"kind": "insight", "ply": 10, "eyebrow": "e", "title": "You read the plan", "body": "b"},
                       {"kind": "turning", "ply": 57, "eyebrow": "The turning point", "title": "29. b5", "body": "42% to 2%."}]}
    (tmp_path / "g1.story.json").write_text(json.dumps(story), encoding="utf-8")
    out = first_insight(tmp_path, "g1")
    assert out["first"] and out["insight"]["moment"]["ply"] == 57 and out["insight"]["focus"]["title"] == "Checks first"
    assert not out["insight"]["thin"]
    (tmp_path / "g0.story.json").write_text(json.dumps(story), encoding="utf-8")
    assert first_insight(tmp_path, "g1")["first"] is False  # a second review: no introduction
    story["focus"]["key"] = "input"  # too little recorded thinking: say so rather than judge
    (tmp_path / "g1.story.json").write_text(json.dumps(story), encoding="utf-8")
    assert first_insight(tmp_path, "g1")["insight"]["thin"] is True
    assert first_insight(tmp_path, "missing") == {}


def test_page_links_never_point_at_a_drive():
    from thoughtcoach import fmt
    try:
        for base in ("U:/lucidchess", "u:/lucidchess", "U:\lucidchess", "/u/lucidchess"):
            fmt.SITE["base"] = base
            assert fmt.home_url() == "/u/lucidchess/" and fmt.game_url("g1", story=True) == "/u/lucidchess/games/g1/story"
        fmt.SITE["base"] = ""
        assert fmt.home_url() == "/" and fmt.game_url("g1") == "/games/g1"
    finally:
        fmt.SITE["base"] = ""
