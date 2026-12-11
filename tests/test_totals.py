"""The running total on the front page: arrows drawn and words said, as plain counts."""
import json

from thoughtcoach import totals

from test_api import api, event  # noqa: F401


def test_a_games_arrows_and_words_are_counted(tmp_path):
    thinking = {"windows": [{"shapes": [
        {"kind": "candidate", "source": "arrow", "from": "e2", "to": "e4"},
        {"kind": "key_square", "source": "arrow", "from": "d5", "to": "d5"},   # a circle is not an arrow
        {"kind": "candidate", "source": "hover", "from": "g1", "to": "f3"},    # looked at, not drawn
        {"kind": "threat", "source": "arrow", "from": "d8", "to": "h4"}]}]}
    transcript = {"segments": [{"text": " maybe knight f3 "}, {"text": "or e4"}, {"text": ""}]}
    assert totals.arrows(thinking) == 2 and totals.words(transcript) == 5
    assert totals.arrows(None) == 0 and totals.words(None) == 0
    for gid in ("aaaaaaaa", "bbbbbbbb"):
        (tmp_path / f"{gid}.gaps.json").write_text("{}", encoding="utf-8")
        (tmp_path / f"{gid}.thinking.json").write_text(json.dumps(thinking), encoding="utf-8")
    (tmp_path / "aaaaaaaa.transcript.json").write_text(json.dumps(transcript), encoding="utf-8")
    assert totals.of_player(tmp_path) == {"games": 2, "arrows": 4, "words": 5}


def _put(api, key, body):
    api.fake_s3.put_object(Bucket="data", Key=key, Body=json.dumps(body).encode())


def _get(api, now=None):
    return json.loads(api.totals(now)["body"]) if now else json.loads(api.handler(event("GET", "/api/totals"), None)["body"])


def test_the_site_total_adds_players_and_masters_and_leaves_out_the_switched_off(api):
    _put(api, api.MASTER_TOTALS_KEY, {"people": 9, "games": 100, "arrows": 1000, "words": 50000})
    for name, n in (("alice", 3), ("bob", 5)):
        api.get_or_create_user(name, name)
        _put(api, f"data/{name}/totals.json", {"games": n, "arrows": n * 10, "words": n * 100})
    user = json.loads(api.fake_s3.get_object(Bucket="data", Key="users/bob.json")["Body"].read())
    _put(api, "users/bob.json", {**user, "puzzles": False})   # bob switched sharing off
    api.get_or_create_user("carol", "carol")                   # signed in, no game yet: not one of the people
    assert _get(api) == {"ok": True, "games": 103, "arrows": 1030, "words": 50300}
    assert "key" not in api.handler(event("GET", "/api/totals"), None)["body"]


def test_no_total_for_fewer_than_ten_people(api):
    _put(api, api.MASTER_TOTALS_KEY, {"people": 8, "games": 100, "arrows": 1000, "words": 50000})
    api.get_or_create_user("alice", "alice")
    _put(api, "data/alice/totals.json", {"games": 3, "arrows": 30, "words": 300})
    assert _get(api) == {"ok": False}


def test_the_total_is_added_up_at_most_once_an_hour(api):
    _put(api, api.MASTER_TOTALS_KEY, {"people": 10, "games": 100, "arrows": 1000, "words": 50000})
    assert _get(api, 1_000_000)["games"] == 100
    _put(api, api.MASTER_TOTALS_KEY, {"people": 10, "games": 200, "arrows": 1000, "words": 50000})
    assert _get(api, 1_000_000 + 600)["games"] == 100
    assert _get(api, 1_000_000 + api.TOTALS_FRESH_S + 1)["games"] == 200


def test_the_count_is_saved_wherever_the_home_page_is_written():
    """Both the fresh-review path and the pages rebuild write the home page; each must save the player's counts."""
    import inspect

    from thoughtcoach import worker

    assert "_save_totals(" in inspect.getsource(worker._publish_home)
    assert "_save_totals(" in inspect.getsource(worker.pages_one)
