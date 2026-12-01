"""The mental game: reflections stay private and optional, guidance fades only on evidence, and the wording observes."""
import json
import re
from pathlib import Path

from tests.test_api import api, event  # noqa: F401  (the fixture)
from thoughtcoach import coach, mental, story

ROOT = Path(__file__).resolve().parents[1]


def _cookie(api, uid="lucidchess"):  # noqa: F811
    return [f"tc_session={api.make_session(uid)}"]


def _call(api, method, path, body=None, uid="lucidchess"):  # noqa: F811
    r = api.handler(event(method, path, body, cookies=_cookie(api, uid)), None)
    return r["statusCode"], json.loads(r["body"])


def test_reflection_saved_changed_and_deleted_only_by_its_owner(api):  # noqa: F811
    assert json.loads(api.handler(event("GET", "/api/reflections"), None)["body"]) == {"signed_in": False}
    assert api.handler(event("POST", "/api/reflection", {"game": "AbCd1234", "feelings": ["calm"]}), None)["statusCode"] == 401
    code, r = _call(api, "POST", "/api/reflection", {"game": "AbCd1234", "feelings": ["calm", "rushed", "made-up"], "note": " second-guessing "})
    assert code == 200 and r["item"]["feelings"] == ["calm", "rushed"] and r["item"]["note"] == "second-guessing"
    assert _call(api, "GET", "/api/reflections")[1]["items"]["AbCd1234"]["note"] == "second-guessing"
    assert _call(api, "GET", "/api/reflections", uid="someone")[1]["items"] == {}  # another player sees none of it
    assert _call(api, "POST", "/api/reflection", {"game": "AbCd1234"})[0] == 400  # nothing to save
    assert _call(api, "POST", "/api/reflection", {"game": "../x", "note": "hi"})[0] == 400
    assert _call(api, "POST", "/api/reflection", {"game": "AbCd1234", "delete": True})[0] == 200
    assert _call(api, "GET", "/api/reflections")[1]["items"] == {}


def test_reset_routine_is_the_players_own_and_can_be_cleared(api):  # noqa: F811
    assert _call(api, "GET", "/api/reflections")[1]["routine"] is None
    code, r = _call(api, "POST", "/api/routine", {"steps": ["Breathe", "", "Look again", 7] + ["x"] * 9})
    assert code == 200 and r["routine"][:2] == ["Breathe", "Look again"] and len(r["routine"]) == 5
    assert _call(api, "POST", "/api/routine", {"steps": []})[0] == 400
    assert _call(api, "POST", "/api/routine", {"clear": True})[1]["routine"] is None


def test_reflections_live_under_the_players_data_so_deleting_the_account_deletes_them():
    src = (ROOT / "deploy/api/handler.py").read_text(encoding="utf-8")
    assert "data/{uid}/notes/reflections.json" in src and 'f"data/{uid}/"' in src


def _attempts(mode, n, ok=True, did=True, guide=0):
    return [{"ref": f"pz:{i}", "mode": mode, "ok": ok, "did": did, "guide": guide} for i in range(n)]


def test_guidance_fades_only_when_solved_and_done_unasked(api):  # noqa: F811
    g = api.guidance
    assert g({"attempts": []}) == {"threats": 0, "cands": 0}
    assert g({"attempts": _attempts("threats", 5)})["threats"] == 0  # not enough yet
    assert g({"attempts": _attempts("threats", 6)}) == {"threats": 1, "cands": 0}
    up = _attempts("threats", 6)
    # solving without marking their idea is not the skill holding: it stays at the open question, then steps back
    assert g({"attempts": up + _attempts("threats", 5, did=False, guide=1)})["threats"] == 1
    assert g({"attempts": up + _attempts("threats", 6, did=False, guide=1)})["threats"] == 0
    assert g({"attempts": up + _attempts("threats", 6, guide=1)})["threats"] == 2
    assert g({"attempts": up + _attempts("threats", 6, guide=1) + _attempts("threats", 6, ok=False, guide=2)})["threats"] == 1
    assert g({"attempts": _attempts("threats", 6, ok=False)})["threats"] == 0


def _game(gid, losses, clock=600):
    moves = [{"ply": 2 * i + 1, "move_number": i + 1, "move_san": "e4", "wp_loss": x, "mistake": x >= 0.05, "wp_before": 0.5,
              "clock_before": clock, "order": {"ideas": 2, "threat_first": i % 2 == 0}, "q4": {"found": True},
              "gap": "wrongly_rejected" if x >= 0.2 else None} for i, x in enumerate(losses)]
    return {"id": gid, "report": {"moves": moves, "thresholds": {"time_trouble": 30}, "game": {}}}


def test_recovery_counts_the_moves_after_a_costly_one_and_needs_enough_of_them():
    few = mental.recovery(mental.rows([_game("g1", [0, 0.2, 0.06, 0, 0, 0, 0, 0, 0, 0])]))
    assert few["na"] == 3 and few["evidence"] == "insufficient"
    assert "Not enough" in mental._recovery_card(few)
    games = [_game(f"g{i}", [0, 0, 0.2, 0.06, 0.06, 0, 0, 0, 0, 0, 0, 0, 0, 0.12, 0.07, 0, 0, 0, 0, 0, 0, 0, 0, 0]) for i in range(8)]
    r = mental.recovery(mental.rows(games))
    assert r["a"] > r["b"] and r["steps"][0]["rate"] == 1.0 and r["steps"][0]["n"] == 16
    card = mental._recovery_card(r)
    assert "Possible reading" in card and "tilt" not in card.lower()


def test_time_trouble_moves_are_left_out_of_recovery():
    assert mental.recovery(mental.rows([_game("g1", [0.2, 0.2, 0.2, 0.2], clock=5)]))["na"] == 0


def test_mental_game_section_has_no_score_and_keeps_reported_apart():
    page = mental.section([_game(f"g{i}", [0, 0.2, 0.06, 0, 0, 0, 0, 0, 0, 0, 0, 0]) for i in range(6)])
    low = page.lower()
    for banned in ("mental toughness", "tilt", "score:", "/100"):
        assert banned not in low
    assert "Private to you" in page and "never a score" in page and "/api/reflections" in page


BANNED = re.compile(r"\b(you failed|you panicked|panick?ed|impulsive(ly)?|careless|lazy|you must|you need to|completely overlooked|"
                    r"you overlooked|your fault|sloppy)\b", re.I)


def test_coaching_text_observes_and_never_scolds():
    for name in ("story", "coach", "psych", "noticed", "insights", "mental", "home", "thinking", "training", "practice", "habits", "splits"):
        src = (ROOT / "thoughtcoach" / f"{name}.py").read_text(encoding="utf-8")
        hits = [m.group(0) for m in BANNED.finditer(src)]
        assert not hits, (name, hits)
    for key, (title, _, habit) in story.FOCUS.items():
        assert "every move" not in habit.lower(), key  # the position decides how much to look, not a fixed rule
    assert all("each move" not in v[1].lower() or k == "record" for k, v in coach.FOCUS.items())


def test_the_reflection_dialog_is_only_on_the_players_own_story():
    js = story.REFLECT_JS
    assert "How did the game feel?" in js and "Continue to Game Story" in js and "Optional and private." in js
    assert "Skip" not in js and "aria-modal" not in js  # an invitation inside the opening card, never a dialog in the way
    assert "tc-reflect-seen:" in js and "at > 0" in js and "age < 4" in js  # once, on the first look at a new game
    assert "(!v.feelings.length && !v.note)" in js  # nothing chosen: nothing is stored
    assert "{'' if player else REFLECT_JS}" in (ROOT / "thoughtcoach/story.py").read_text(encoding="utf-8")


def test_learn_page_credits_without_claiming_endorsement():
    page = (ROOT / "deploy/site/learn/index.html").read_text(encoding="utf-8")
    for who in ("Jacob Aagaard", "W. Timothy Gallwey", "Josh Waitzkin"):
        assert who in page
    assert "not affiliated with Thought Coach and have not endorsed it" in " ".join(page.split())
