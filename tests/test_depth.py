"""Depth of lines: only legal lines count, a reply or the same piece carrying on extends one, separate candidates don't."""
from thoughtcoach import depth, style

START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"


def _s(frm, to, t, kind="candidate", source="arrow"):
    return {"from": frm, "to": to, "drawn_s": t, "kind": kind, "source": source}


def test_our_move_their_move_our_move_is_a_line_of_three():
    d = depth.of_window({"fen": START, "shapes": [_s("e2", "e4", 1), _s("e7", "e5", 2, "opponent_idea"), _s("g1", "f3", 3)]})
    assert d["longest"] == 3 and d["line"] == "e4 e5 Nf3" and d["followed"] == 1
    # Nf3 is also a candidate from the position on the board: two candidates, one of them taken further
    assert d["cands"] == 2


def test_separate_candidates_are_breadth_not_depth():
    d = depth.of_window({"fen": START, "shapes": [_s("e2", "e4", 1), _s("d2", "d4", 2), _s("c2", "c4", 3)]})
    assert d["cands"] == 3 and d["longest"] == 1 and d["followed"] == 0 and d["line"] == ""
    assert depth.words(d) == "None of the 3 candidates recorded goes past the first move."


def test_the_same_piece_carrying_on_extends_the_line_and_an_illegal_follow_up_does_not():
    d = depth.of_window({"fen": START, "shapes": [_s("g1", "f3", 1), _s("f3", "g5", 2, "route")]})
    assert d["longest"] == 2 and d["line"] == "Nf3 … Ng5"
    bad = depth.of_window({"fen": START, "shapes": [_s("g1", "f3", 1), _s("f3", "f7", 2, "route")]})   # a knight can't go f3 to f7
    assert bad["longest"] == 1 and bad["followed"] == 0


def test_spoken_moves_count_the_same_as_arrows_and_a_circle_is_not_a_move():
    d = depth.of_window({"fen": START, "shapes": [_s("e2", "e4", 1, source="voice"), _s("c7", "c5", 2, "opponent_idea", "voice"),
                                                    {"from": "d5", "to": None, "drawn_s": 3, "kind": "key_square", "source": "arrow"}]})
    assert d["longest"] == 2 and d["line"] == "e4 c5"
    assert depth.of_window({"fen": START, "shapes": [{"from": "d5", "to": None, "drawn_s": 1, "kind": "key_square"}]}) is None
    assert depth.of_window(None) is None and depth.of_window({"fen": START, "shapes": []}) is None


def _game(gid, ds, clock=600):
    return {"id": gid, "report": {"thresholds": {"time_trouble": 30}, "moves": [
        {"ply": i, "move_number": i, "clock_before": clock, "depth": d, "order": {"ideas": 2, "threat_first": False}} for i, d in enumerate(ds)]}}


def test_follow_through_pools_candidates_and_leaves_out_time_trouble():
    g = _game("a", [{"cands": 3, "followed": 2, "longest": 3, "line": "x"}, {"cands": 1, "followed": 0, "longest": 1, "line": ""}, None])
    assert depth.counts(g["report"]) == (2, 4)
    assert depth.counts(_game("b", [{"cands": 3, "followed": 2, "longest": 3, "line": "x"}], clock=5)["report"]) == (0, 0)


def test_follow_through_is_a_tendency_beside_the_map_never_an_axis_of_it():
    games = [_game(f"g{i}", [{"cands": 4, "followed": 3, "longest": 3, "line": "x"}] * 12) for i in range(6)]
    prof = style.profile(games)
    assert "follow" in prof and prof["follow"]["label"] == "Calculating" and prof["follow"]["n"] == 288
    assert "follow" not in style.AXES and "follow" not in style.CENTRE   # the four styles stay on breadth and whose idea comes first
    assert "follow" not in style.profile([_game("old", [None, None])])   # games reviewed before depth existed: no strip, no guess
    assert depth.MASTER_RANGE[0] < depth.CENTRE < depth.MASTER_RANGE[1]


def _timed(gid, secs):
    return {"id": gid, "report": {"thresholds": {"time_trouble": 30}, "moves": [
        {"ply": i, "move_number": i, "clock_before": 600, "own_time_s": t, "order": {"ideas": 3, "threat_first": False}} for i, t in enumerate(secs)]}}


def _deep(gid, followed, cands=4, n=12, secs=20):
    return {"id": gid, "report": {"thresholds": {"time_trouble": 30}, "moves": [
        {"ply": i, "move_number": i, "clock_before": 600, "own_time_s": secs, "order": {"ideas": 3, "threat_first": False},
         "depth": {"cands": cands, "followed": followed, "longest": 3 if followed else 1, "line": "x" if followed else ""}} for i in range(n)]}}


def test_depth_has_its_own_strip_and_stays_out_of_the_name():
    from thoughtcoach import thinking
    deep = [_deep(f"d{i}", 3) for i in range(6)]       # 75% of candidates taken further
    flat = [_deep(f"s{i}", 1) for i in range(6)]       # 25%
    pd, pf = style.profile(deep), style.profile(flat)
    assert pd["follow"]["label"] == "Calculating" and pf["follow"]["label"] == "Intuitive"
    st = thinking.name_of(pd)
    assert thinking.full_name(pd, st) == st[0] == thinking.full_name(pf, st)   # the name is the style: depth would repeat breadth
    page = thinking.naming(pd)
    assert "Where your name comes from" in page and "kept out of the name" in page and f"The {st[0]}</b>" in page
    assert "on your fingerprint, not in your name" in page and "Calculating" in page
    # games reviewed before depth existed: the row says so, and the name is unchanged
    old = thinking.naming(style.profile([_timed(f"o{i}", [3, 40] * 20) for i in range(6)]))
    assert "your games are still being read for this" in old


def test_tempo_is_its_own_strip_in_speed_words_and_never_names_the_style():
    fast = [_timed(f"f{i}", [3] * 14 + [40] * 2) for i in range(6)]
    slow = [_timed(f"s{i}", [3] * 1 + [40] * 15) for i in range(6)]
    assert style.profile(fast)["tempo"]["label"] == "Quick" and style.profile(slow)["tempo"]["label"] == "Deliberate"
    assert style.modifier(style.profile(fast)) is None   # fast is not the same as intuitive: the word comes from depth
    assert style.tempo_counts(_timed("x", [3, 40])["report"]) == (1, 2)
    assert "tempo" not in style.AXES and "follow" not in style.AXES


def test_your_and_their_are_marked_and_your_opponent_counts_as_them():
    from thoughtcoach import thinking
    out = thinking.who("You check what your opponent wants first, then draw several candidates of your own. Their idea, then yours.")
    assert "<b class='w-them'>your opponent</b>" in out and "<b class='w-me'>your own</b>" in out
    assert "<b class='w-them'>Their</b>" in out and "<b class='w-me'>yours</b>" in out
    lead = thinking.who("Your first arrows are your own ideas, then your moves.")   # a plain 'Your' says nothing about whose idea it is
    assert lead.startswith("Your first") and "<b class='w-me'>your own</b>" in lead and "<b class='w-me'>your</b> moves" in lead
    assert "w-me" not in thinking.who("you're there") and "w-them" not in thinking.who("there they are")   # only the words that say whose idea it is


def test_plans_or_moves_counts_arrows_and_words_apart():
    from thoughtcoach import style
    shape = lambda kind, src: {"kind": kind, "source": src}  # noqa: E731
    th = {"windows": [{"shapes": [shape("key_square", "voice"), shape("candidate", "voice"), shape("route", "arrow"),
                                  shape("candidate", "arrow"), shape("opponent_idea", "arrow"), {"kind": None, "source": "arrow"}]}]}
    assert style.plans_of(th) == {"a": [1, 3], "v": [1, 2]}
    assert style.plans_profile([{"plans": style.plans_of(th)}]) is None   # one game is not a habit
    # arrows at the masters' arrow figure and words at their spoken figure read as the middle, not as "strategic because you talk"
    g = {"plans": {"a": [34, 100], "v": [52, 100]}}
    p = style.plans_profile([g] * 6)
    assert p["basis"] == "both" and abs(p["mean"] - p["centre"]) < 0.02 and p["label"] is None
    only = style.plans_profile([{"plans": {"a": [10, 100], "v": [0, 0]}}] * 6)
    assert only["basis"] == "arrow" and only["label"] == "Moves"


def test_early_findings_come_from_arrows_alone():
    from thoughtcoach.__main__ import early_findings
    arrow = lambda kind, san=None: {"kind": kind, "source": "arrow", "move_san": san}  # noqa: E731
    thinking = {"windows": [
        {"ply": 1, "move_number": 1, "move_san": "e4", "shapes": [arrow("candidate", "e4"), arrow("candidate", "d4"), arrow("candidate", "c4"),
                                                                     {**arrow("opponent_idea"), "from": "e7", "to": "e5", "legal": True}]},  # 3 of mine + 1 of theirs = wide
        {"ply": 3, "move_number": 2, "move_san": "Nf3", "shapes": [arrow("candidate", "Nc3"), {"kind": "candidate", "source": "voice", "move_san": "Nf3"}]},
        {"ply": 5, "move_number": 3, "move_san": "Bc4", "shapes": []}]}
    analysis = {"moves": [{"ply": 1, "move_san": "e4", "best_move_san": "e4", "wp_loss": 0.0}, {"ply": 3, "move_san": "Nf3", "best_move_san": "Nc3", "wp_loss": 0.09},
                          {"ply": 5, "move_san": "Bc4", "best_move_san": "Bb5", "wp_loss": 0.01}]}
    e = early_findings(thinking, analysis)
    assert e["moves"] == 3 and e["decisions"] == 2 and e["drew_best"] == 2 and e["their"] == 1 and e["wide"] == 1
    assert e["busiest"] == {"move": "1. e4", "arrows": 4} and e["dropped"] == {"move": "2. Nf3", "best": "Nc3", "loss": 0.09}
