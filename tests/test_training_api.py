"""The personal training API (deploy/api/handler.py): your own positions only, grading, spaced review, the plan,
anonymous puzzle counts and the owner's puzzle review."""

import json
import time

from test_api import PUZZLE, _with_puzzles, api, event  # noqa: F401 - api is a fixture

MINE = {"id": "AbCd1234-31", "game": "AbCd1234", "ply": 31, "kind": "threat", "skill": "q3", "mode": "threats",
        "fen": PUZZLE["fen"], "moves": PUZZLE["moves"], "engine": {"name": "Stockfish 19", "nodes": 300000, "version": 1}}
OTHER = {**MINE, "id": "AbCd1234-41", "ply": 41}
WEAK = [{"key": "q3", "name": "Recognizing your opponent's threats", "mode": "threats", "label": "real threats left unstopped",
         "bad": 6, "n": 50, "games": 6, "games_with": 4, "rate": 0.12, "reference": 0.05, "recent": [3, 20],
         "strength": "solid", "examples": ["AbCd1234-31"], "more_is_better": False, "score": 2.0},
        {"key": "q2", "name": "Improving your least active piece", "mode": "piece", "label": "least active pieces",
         "bad": 9, "n": 19, "games": 5, "games_with": 4, "rate": 0.47, "reference": 0.3, "recent": [2, 6],
         "strength": "moderate", "examples": [], "more_is_better": True, "score": 1.5}]


def _training(api, monkeypatch, positions=(MINE, OTHER)):
    cookie = _with_puzzles(api, monkeypatch)
    api._put_json("data", "data/lucidchess/training/positions.json", {
        "positions": list(positions), "weaknesses": WEAK, "focus": {"key": "q3", "title": "Ask what they want"},
        "skills": [{"id": f"g{i}", "date": f"2026.11.{10 + i:02d}", "rates": {"q3": [1, 10]}} for i in range(8)]})
    return cookie


def post(api, path, body, cookies=None):
    r = api.handler(event("POST", path, body, cookies=cookies), None)
    return r["statusCode"], (json.loads(r["body"]) if r["body"] else None)


def test_training_needs_sign_in_and_shows_only_your_own(api, monkeypatch):
    mine = _training(api, monkeypatch)
    assert json.loads(api.handler(event("GET", "/api/training"), None)["body"]) == {"signed_in": False}
    r = json.loads(api.handler(event("GET", "/api/training", cookies=mine), None)["body"])
    assert [p["id"] for p in r["positions"]] == ["AbCd1234-31", "AbCd1234-41"] and r["plan"]["focus"]["key"] == "q3"
    other = [f"tc_session={api.make_session('someone')}"]
    r = json.loads(api.handler(event("GET", "/api/training", cookies=other), None)["body"])
    assert r["positions"] == []  # someone else never gets these positions
    assert post(api, "/api/training/attempt", {"ref": "mine:AbCd1234-31", "uci": "e8e1"}, other)[0] == 404
    assert post(api, "/api/training/attempt", {"ref": "mine:AbCd1234-31", "uci": "e8e1"})[0] == 401
    assert post(api, "/api/training/attempt", {"ref": "../x", "uci": "e8e1"}, mine)[0] == 404


def test_an_attempt_is_graded_on_the_engine_scores_and_a_miss_comes_back(api, monkeypatch):
    mine = _training(api, monkeypatch)
    _, r = post(api, "/api/training/attempt", {"ref": "mine:AbCd1234-31", "uci": "e8e2", "arrows": ["g8f8", "x"]}, mine)
    assert r["ok"] and r["grade"] == "excellent" and r["review"] is None  # 0.02 from the best: right first time
    _, r = post(api, "/api/training/attempt", {"ref": "mine:AbCd1234-41", "uci": "g8f8"}, mine)
    assert not r["ok"] and r["grade"] == "mistake" and r["loss"] == 0.5 and r["review"]["box"] == 1
    state = api._get_json("data", "data/lucidchess/training/state.json")
    assert state["attempts"][0]["arrows"] == ["g8f8"] and state["attempts"][1]["skill"] == "q3"
    # due in two days: served as the other position of the same kind (the idea, not the position)
    later = api.due(state, api._get_json("data", "data/lucidchess/training/positions.json"), time.time() + 2 * 86400)
    assert later[0]["ref"] == "mine:AbCd1234-41" and later[0]["serve"] == "mine:AbCd1234-31"
    _, r = post(api, "/api/training/attempt", {"ref": "mine:AbCd1234-31", "uci": "a1a2"}, mine)
    assert r["grade"] is None and not r["ok"]  # a move the engine didn't score is no answer


def test_master_puzzles_and_drills_go_in_the_history_too(api, monkeypatch):
    mine = _training(api, monkeypatch)
    api._put_json("site", "puzzles/set/puzzles.json", {"puzzles": [PUZZLE], "drills": [{"id": "AbCd1234-60-w", "kind": "weakness"}]})
    api._puzzles["t"] = 0
    _, r = post(api, "/api/training/attempt", {"ref": "pz:" + PUZZLE["id"], "uci": "e8e2"}, mine)
    assert r["ok"] and r["grade"] == "excellent"
    _, r = post(api, "/api/training/attempt", {"ref": "dr:AbCd1234-60-w", "ok": False}, mine)
    assert r["ok"] is False and r["review"]["skill"] == "q1"


def test_review_boxes_grow_until_remembered(api):
    st = {"sr": {}, "attempts": []}
    assert api.sr_update(st, "pz:x", True, None, 0) is None  # right first time
    e = api.sr_update(st, "pz:x", False, None, 0)
    assert e["box"] == 1 and e["due"] == 86400
    boxes = [api.sr_update(st, "pz:x", True, None, 0) for _ in range(5)]
    assert [b["box"] if b else None for b in boxes] == [2, 3, 4, 5, None] and "pz:x" not in st["sr"]


def test_saving_a_position_and_the_plan_reacts_to_practice(api, monkeypatch):
    mine = _training(api, monkeypatch)
    assert post(api, "/api/training/save", {"ref": "mine:AbCd1234-31"}, mine)[1]["saved"]
    assert post(api, "/api/training/save", {"ref": "mine:nope-1"}, mine)[0] == 404
    for _ in range(4):
        post(api, "/api/training/attempt", {"ref": "mine:AbCd1234-31", "uci": "e8e1"}, mine)
    r = json.loads(api.handler(event("GET", "/api/training", cookies=mine), None)["body"])
    assert "mine:AbCd1234-31" in r["saved"]
    # solving the focus skill reliably lets the next one through, with the reason given
    assert r["plan"]["focus"]["key"] == "q2"
    assert any("solved 4 of your last 4" in n for n in r["plan"]["ranked"][1]["notes"])
    t = r["transfer"][0]
    assert t["skill"] == "q3" and t["exercises"] == 4 and t["before"][2] == 8 and t["since"][2] == 0 and not t["enough"]


def test_puzzle_counts_are_anonymous_and_only_for_published_puzzles(api, monkeypatch):
    _with_puzzles(api, monkeypatch)
    for ev, uci in (("open", None), ("answer", "g8f8"), ("answer", "e8e1"), ("open", None)):
        assert post(api, "/api/puzzles/seen", {"id": PUZZLE["id"], "ev": ev, "uci": uci})[0] == 204
    assert post(api, "/api/puzzles/seen", {"id": "nope-1", "ev": "open"})[0] == 400
    q = api.quality(1)[PUZZLE["id"]]
    assert q["open"] == 2 and q["answer"] == 2 and q["answer_ok"] == 1 and q["ucis"] == {"g8f8": 1, "e8e1": 1}


def test_only_the_owner_withdraws_a_puzzle_and_the_page_is_told(api, monkeypatch):
    _with_puzzles(api, monkeypatch)
    stranger = [f"tc_session={api.make_session('someone')}"]
    assert post(api, "/api/admin/puzzle", {"id": PUZZLE["id"], "verdict": "withdraw"}, stranger)[0] == 404
    owner = [f"tc_session={api.make_session('lucidchess')}"]
    assert post(api, "/api/admin/puzzle", {"id": PUZZLE["id"], "verdict": "withdraw"}, owner)[0] == 200
    s = json.loads(api.handler(event("GET", "/api/puzzles/status"), None)["body"])
    assert s["withdrawn"] == [PUZZLE["id"]] and s["ratings"] == {}


def test_a_report_on_your_own_position_needs_it_to_be_yours(api, monkeypatch):
    mine = _training(api, monkeypatch)
    assert post(api, "/api/feedback", {"kind": "puzzle", "id": "mine:AbCd1234-31", "reason": "bad_engine"}, mine)[0] == 201
    rec = next(json.loads(v) for (b, k), v in api.fake_s3.objects.items() if "/puzzle-mine_" in k)
    assert rec["engine"]["name"] == "Stockfish 19" and "fen" not in rec
    other = [f"tc_session={api.make_session('someone')}"]
    assert post(api, "/api/feedback", {"kind": "puzzle", "id": "mine:AbCd1234-31", "reason": "bad_engine"}, other)[0] == 400


def test_deleting_your_account_deletes_your_training(api, monkeypatch):
    mine = _training(api, monkeypatch)
    post(api, "/api/training/attempt", {"ref": "mine:AbCd1234-31", "uci": "e8e1"}, mine)
    api._put_json("data", "users/lucidchess.json", {"id": "lucidchess", "key": "k" * 20})
    api.handler(event("POST", "/api/account/delete", cookies=mine), None)
    assert not [k for (b, k) in api.fake_s3.objects if k.startswith("data/lucidchess/")]
