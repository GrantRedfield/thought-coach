"""The hosted upload API (deploy/api/handler.py): sign-in sessions, per-player keys, uploads."""

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest

HANDLER = Path(__file__).resolve().parents[1] / "deploy" / "api" / "handler.py"


class NoSuchKey(Exception):
    pass


class FakeS3:
    exceptions = types.SimpleNamespace(NoSuchKey=NoSuchKey)

    def __init__(self):
        self.objects = {}

    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise NoSuchKey(Key)
        body = self.objects[(Bucket, Key)]
        return {"Body": types.SimpleNamespace(read=lambda: body)}

    def put_object(self, Bucket, Key, Body, **_):
        self.objects[(Bucket, Key)] = Body if isinstance(Body, bytes) else Body.encode()

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise NoSuchKey(Key)
        return {}

    def delete_object(self, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000):
        import datetime
        keys = [k for b, k in self.objects if b == Bucket and k.startswith(Prefix)][:MaxKeys]
        now = datetime.datetime.now()
        return {"KeyCount": len(keys), "Contents": [{"Key": k, "LastModified": now} for k in keys]}

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.objects.pop((Bucket, o["Key"]), None)

    def get_paginator(self, name):
        objects = self.objects

        class Pages:
            def paginate(self, Bucket, Prefix):
                return [{"Contents": [{"Key": k} for b, k in list(objects) if b == Bucket and k.startswith(Prefix)]}]
        return Pages()

    def generate_presigned_url(self, op, ExpiresIn, Params):
        return f"https://s3.example/{Params['Key']}"


class Recorder:
    def __init__(self):
        self.sent, self.desired = [], 0

    def send_message(self, QueueUrl, MessageBody):
        self.sent.append(json.loads(MessageBody))

    def describe_auto_scaling_groups(self, AutoScalingGroupNames):
        return {"AutoScalingGroups": [{"DesiredCapacity": self.desired}]}

    def set_desired_capacity(self, AutoScalingGroupName, DesiredCapacity, HonorCooldown):
        self.desired = DesiredCapacity


@pytest.fixture
def api(monkeypatch):
    s3, other = FakeS3(), Recorder()
    fake_boto3 = types.ModuleType("boto3")
    fake_boto3.client = lambda name: s3 if name == "s3" else other
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    for k, v in {"TC_DATA_BUCKET": "data", "TC_SITE_BUCKET": "site", "TC_QUEUE_URL": "q", "TC_WORKER_GROUP": "g",
                 "TC_UPLOAD_KEY": "owner-secret-key-0123456789", "TC_OWNER": "LucidChess",
                 "TC_DOMAIN": "thoughtcoach.org"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.syspath_prepend(str(HANDLER.parent))  # its own modules (glicko)
    spec = importlib.util.spec_from_file_location("tc_api_handler", HANDLER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.fake_s3, mod.fake_other = s3, other
    # lichess: game AbCd1234 is over, between lucidchess and someone
    tags = {"White": "LucidChess", "Black": "someone", "WhiteElo": "2320", "BlackElo": "2326", "Result": "0-1",
            "Opening": "English Opening", "TimeControl": "600+0", "WhiteRatingDiff": "-6"}
    monkeypatch.setattr(mod, "game_on_lichess", lambda gid: {"over": True, "players": {"lucidchess", "someone"}, "tags": tags})
    return mod


def event(method, path, body=None, key=None, cookies=None, query=None):
    return {"requestContext": {"http": {"method": method}}, "rawPath": path, "body": json.dumps(body) if body else "",
            "headers": {"X-Thought-Coach-Key": key} if key else {}, "cookies": cookies or [],
            "queryStringParameters": query}


RECORDING = {"format": "thoughtcoach-arrows/2", "game_id": "AbCd1234", "events": [{"type": "shape_add"}] * 6}  # enough arrows to be reviewed


def test_session_cookie_round_trip_and_tampering(api):
    token = api.make_session("lucidchess", now=1000)
    assert api.read_session(token, now=2000) == "lucidchess"
    assert api.read_session(token.replace("lucidchess", "someone"), now=2000) is None
    assert api.read_session(token, now=1000 + 31 * 86400) is None  # expired
    assert api.read_session("garbage", now=2000) is None


def test_login_redirects_to_lichess_with_pkce(api):
    r = api.handler(event("GET", "/api/login"), None)
    assert r["statusCode"] == 302 and r["headers"]["Location"].startswith("https://lichess.org/oauth?")
    assert "code_challenge_method=S256" in r["headers"]["Location"]
    assert "redirect_uri=https%3A%2F%2Fthoughtcoach.org%2Fapi%2Fcallback" in r["headers"]["Location"]
    assert r["cookies"][0].startswith("tc_oauth=") and "HttpOnly" in r["cookies"][0]


def test_callback_rejects_wrong_state(api):
    r = api.handler(event("GET", "/api/callback", cookies=["tc_oauth=abc.verifier"], query={"code": "x", "state": "zzz"}), None)
    assert r["headers"]["Location"] == "/start?signin=failed"


def test_callback_creates_player_and_me_returns_key(api, monkeypatch):
    calls = []

    def fake_lichess(path, token=None, data=None, method=None):
        calls.append((path, method))
        return {"access_token": "t"} if path == "/api/token" and method is None else {"id": "newplayer", "username": "NewPlayer"}

    monkeypatch.setattr(api, "_lichess", fake_lichess)
    r = api.handler(event("GET", "/api/callback", cookies=["tc_oauth=st.verifier"], query={"code": "c", "state": "st"}), None)
    assert r["headers"]["Location"] == "/start"
    assert ("/api/token", "DELETE") in calls  # the lichess token is given back
    session = next(c for c in r["cookies"] if c.startswith("tc_session="))
    me = json.loads(api.handler(event("GET", "/api/me", cookies=[session.split(";")[0]]), None)["body"])
    assert me["signed_in"] and me["id"] == "newplayer" and me["home"] == "/u/newplayer/" and len(me["key"]) > 20
    assert ("site", "u/newplayer/index.html") in api.fake_s3.objects  # their games page exists at once
    assert json.loads(api.handler(event("GET", "/api/me"), None)["body"]) == {"signed_in": False}


def test_front_page_sends_a_signed_in_player_to_their_own_page(api):
    api.get_or_create_user("someplayer", "SomePlayer", None)
    mine = [f"tc_session={api.make_session('someplayer')}"]
    r = api.handler(event("GET", "/api/home", cookies=mine), None)
    assert r["statusCode"] == 302 and r["headers"]["Location"] == "/u/someplayer/" and not r.get("cookies")
    # a session that no longer holds (forged, expired, account gone) is cleared, so the front page can't send them back
    for stale in (["tc_session=lucidchess.9999999999.bad"], [f"tc_session={api.make_session('gone')}"], []):
        r = api.handler(event("GET", "/api/home", cookies=stale), None)
        assert r["headers"]["Location"] == "/" and r["cookies"][0].startswith("tc_session=;") and "Max-Age=0" in r["cookies"][0]


def test_upload_needs_a_key_and_queues_for_that_player(api):
    assert api.handler(event("POST", "/api/recordings", RECORDING), None)["statusCode"] == 401
    r = api.handler(event("POST", "/api/recordings", RECORDING, key="owner-secret-key-0123456789"), None)
    body = json.loads(r["body"])
    assert r["statusCode"] == 202 and body["story_url"] == "/u/lucidchess/games/AbCd1234/story"
    assert api.fake_other.sent == [{"game_id": "AbCd1234", "user": "lucidchess"}]
    assert ("data", "recordings/lucidchess/AbCd1234.json") in api.fake_s3.objects
    assert api.fake_other.desired == 1


def test_only_players_can_send_a_game(api):
    user = api.get_or_create_user("stranger", "Stranger")
    r = api.handler(event("POST", "/api/recordings", RECORDING, key=user["key"]), None)
    assert r["statusCode"] == 422


def test_daily_limit(api, monkeypatch):
    monkeypatch.setattr(api, "MAX_PER_DAY", 1)
    key = "owner-secret-key-0123456789"
    assert api.handler(event("POST", "/api/recordings", RECORDING, key=key), None)["statusCode"] == 202
    richer = {**RECORDING, "events": [{"type": "shape_add"}] * 7}
    assert api.handler(event("POST", "/api/recordings", richer, key=key), None)["statusCode"] == 202  # the owner: no limit
    monkeypatch.setattr(api, "OWNER", "someone-else")  # a player who isn't running the site
    mine = api.get_or_create_user("lucidchess", "LucidChess")["key"]
    richest = {**RECORDING, "events": [{"type": "shape_add"}] * 8}
    again = api.handler(event("POST", "/api/recordings", richer, key=mine), None)   # the same game, nothing new drawn in it
    assert again["statusCode"] == 202 and json.loads(again["body"])["kept"] == "earlier recording"   # not reviewed again, not counted
    assert api.handler(event("POST", "/api/recordings", richest, key=mine), None)["statusCode"] == 202
    assert api.handler(event("POST", "/api/recordings", {**RECORDING, "events": [{"type": "shape_add"}] * 9}, key=mine), None)["statusCode"] == 429


def test_delete_account_removes_everything_for_that_player(api):
    user = api.get_or_create_user("lucidchess", "LucidChess")
    api.handler(event("POST", "/api/recordings", RECORDING, key=user["key"]), None)
    api.fake_s3.put_object(Bucket="site", Key="u/lucidchess/games/AbCd1234/index.html", Body=b"x")
    api.fake_s3.put_object(Bucket="site", Key="u/someone/index.html", Body=b"x")
    cookie = "tc_session=" + api.make_session("lucidchess")
    assert api.handler(event("POST", "/api/account/delete"), None)["statusCode"] == 401
    r = api.handler(event("POST", "/api/account/delete", cookies=[cookie]), None)
    assert r["statusCode"] == 200
    left = {k for _, k in api.fake_s3.objects if k != "timings/model.json"}  # the fitted time estimate holds no player's data
    assert left == {"u/someone/index.html"}


def test_returning_player_goes_to_their_games(api, monkeypatch):
    monkeypatch.setattr(api, "_lichess", lambda path, token=None, data=None, method=None:
                        {"access_token": "t"} if path == "/api/token" else {"id": "lucidchess", "username": "LucidChess"})
    api.fake_s3.put_object(Bucket="site", Key="status/lucidchess/AbCd1234.json", Body=b"{}")
    r = api.handler(event("GET", "/api/callback", cookies=["tc_oauth=st.v"], query={"code": "c", "state": "st"}), None)
    assert r["headers"]["Location"] == "/u/lucidchess/"


def test_queued_status_has_game_facts_and_shows_as_active(api):
    r = api.handler(event("POST", "/api/recordings", RECORDING, key="owner-secret-key-0123456789"), None)
    assert json.loads(r["body"])["live_url"] == "/live?u=lucidchess&g=AbCd1234"
    status = json.loads(api.fake_s3.objects[("site", "status/lucidchess/AbCd1234.json")])
    assert status["facts"]["opp"] == "someone" and status["facts"]["color"] == "white" and status["facts"]["rating_diff"] == "-6"
    assert status["cold_start"] is True and status["boot_s"] == 185
    mine = [f"tc_session={api.make_session('lucidchess')}"]
    active = json.loads(api.handler(event("GET", "/api/u/lucidchess/active", cookies=mine), None)["body"])["active"]
    assert active[0]["game_id"] == "AbCd1234" and active[0]["facts"]["opening"] == "English Opening"
    # someone else sees nothing about a private player's games in progress
    assert json.loads(api.handler(event("GET", "/api/u/lucidchess/active"), None)["body"])["active"] == []


def test_feedback_from_a_story_card(api):
    api.fake_s3.put_object(Bucket="site", Key="u/lucidchess/games/AbCd1234/story/index.html", Body=b"x")
    body = {"owner": "lucidchess", "game_id": "AbCd1234", "reason": "wrong", "comment": "I said I'm NOT lost",
            "card": {"index": 3, "kind": "gave_up", "ply": 40, "title": "You called it lost too early", "text": "..."}}
    r = api.handler(event("POST", "/api/feedback", body), None)
    assert r["statusCode"] == 201
    saved = [k for _, k in api.fake_s3.objects if k.startswith("feedback/")]
    assert len(saved) == 1 and "lucidchess-AbCd1234" in saved[0]
    assert api.handler(event("POST", "/api/feedback", {**body, "game_id": "ZZZZ9999"}), None)["statusCode"] == 404
    assert api.handler(event("POST", "/api/feedback", {**body, "reason": "spam"}), None)["statusCode"] == 400


def test_watchdog_with_nothing_waiting(api, monkeypatch):
    class Q:
        def get_queue_attributes(self, **kw):
            return {"Attributes": {"ApproximateNumberOfMessages": "0"}}
    monkeypatch.setattr(api, "sqs", Q())
    assert api.handler({"tc": "watchdog"}, None) == {"waiting": 0}


def test_watchdog_wakes_a_worker_when_reviews_wait(api, monkeypatch):
    class Q:
        def get_queue_attributes(self, **kw):
            return {"Attributes": {"ApproximateNumberOfMessages": "2"}}
    monkeypatch.setattr(api, "sqs", Q())
    monkeypatch.setattr(api, "wake_worker", lambda: 60)
    monkeypatch.setattr(api, "grow_burst", lambda: None)
    assert api.handler({"tc": "watchdog"}, None) == {"waiting": 2, "woke": True}


def test_admin_is_for_the_owner_only(api, monkeypatch):
    assert api.handler(event("GET", "/api/admin"), None)["statusCode"] == 404  # not signed in
    stranger = "tc_session=" + api.make_session("someone")
    assert api.handler(event("GET", "/api/admin", cookies=[stranger]), None)["statusCode"] == 404
    class Q:
        def get_queue_attributes(self, **kw):
            return {"Attributes": {"ApproximateNumberOfMessages": "0", "ApproximateNumberOfMessagesNotVisible": "0"}}
    class G:
        def describe_auto_scaling_groups(self, **kw):
            return {"AutoScalingGroups": [{"Instances": [], "DesiredCapacity": 0, "MaxSize": 1}]}
    monkeypatch.setattr(api, "sqs", Q())
    monkeypatch.setattr(api, "asg", G())
    api.get_or_create_user("lucidchess", "LucidChess")
    api.fake_s3.put_object(Bucket="site", Key="status/lucidchess/AbCd1234.json",
                           Body=json.dumps({"state": "error", "error": "boom", "updated": 1}).encode())
    owner = "tc_session=" + api.make_session("lucidchess")
    r = api.handler(event("GET", "/api/admin", cookies=[owner]), None)
    assert r["statusCode"] == 200 and "AbCd1234" in r["body"] and "boom" in r["body"] and "LucidChess" in r["body"]
    assert "Needs attention" in r["body"] and "sent a game and have no finished review" in r["body"] and "Why reviews failed" in r["body"]
    assert "Got a review back" in r["body"] and "What gets recorded" in r["body"]
    # the page's files are fetched together, not one after another: the page itself reads almost nothing from storage
    import threading
    seen, real = [], api.fake_s3.get_object
    monkeypatch.setattr(api.fake_s3, "get_object", lambda Bucket, Key: (seen.append(threading.current_thread() is threading.main_thread()), real(Bucket, Key))[1])
    again = api.handler(event("GET", "/api/admin", cookies=[owner]), None)
    assert again["statusCode"] == 200 and "boom" in again["body"] and not api._WARM
    assert seen.count(False) > 60 and seen.count(True) < 15, (seen.count(False), seen.count(True))
    monkeypatch.setattr(api.fake_s3, "get_object", real)
    # the owner names another admin: that player can read the page, can't change who is an admin, and can be removed again
    api.fake_s3.put_object(Bucket="site", Key="status/lucidchess/WxYz5678.json",
                           Body=json.dumps({"state": "queued", "queued_at": __import__("time").time() - 90}).encode())
    r = api.handler(event("GET", "/api/admin", cookies=[owner]), None)
    assert "WxYz5678" in r["body"] and "waiting" in r["body"] and "Add admin" in r["body"]
    assert api.handler(event("POST", "/api/admin/admins", {"add": "Someone"}, cookies=[stranger]), None)["statusCode"] == 404
    assert json.loads(api.handler(event("POST", "/api/admin/admins", {"add": "Someone"}, cookies=[owner]), None)["body"]) == {"admins": ["someone"]}
    api.get_or_create_user("someone", "Someone")
    r = api.handler(event("GET", "/api/admin", cookies=[stranger]), None)
    assert r["statusCode"] == 200 and "Add admin" not in r["body"]
    assert json.loads(api.handler(event("GET", "/api/me", cookies=[stranger]), None)["body"])["admin"] is True
    assert api.handler(event("POST", "/api/admin/admins", {"add": "other"}, cookies=[stranger]), None)["statusCode"] == 404
    assert api.handler(event("POST", "/api/admin/admins", {"add": "not a name!"}, cookies=[owner]), None)["statusCode"] == 400
    assert json.loads(api.handler(event("POST", "/api/admin/admins", {"remove": "someone"}, cookies=[owner]), None)["body"]) == {"admins": []}
    assert api.handler(event("GET", "/api/admin", cookies=[stranger]), None)["statusCode"] == 404


def test_titled_players_count_as_masters_unless_they_opt_out(api):
    assert not api.is_master(api.get_or_create_user("plain", "Plain"))
    assert not api.is_master(api.get_or_create_user("robot", "Robot", "BOT"))
    gm = api.get_or_create_user("bigshot", "BigShot", "GM")
    assert gm["title"] == "GM" and api.is_master(gm)
    cookie = "tc_session=" + api.make_session("bigshot")
    me = json.loads(api.handler(event("GET", "/api/me", cookies=[cookie]), None)["body"])
    assert me["title"] == "GM" and me["benchmark"] is True
    r = api.handler(event("POST", "/api/benchmark", {"on": False}, cookies=[cookie]), None)
    assert r["statusCode"] == 200 and json.loads(r["body"]) == {"benchmark": False}
    assert not api.is_master(api.get_or_create_user("bigshot", "BigShot", "GM"))  # signing in again keeps the choice
    assert api.handler(event("POST", "/api/benchmark", {"on": "yes"}, cookies=[cookie]), None)["statusCode"] == 400
    assert api.handler(event("POST", "/api/benchmark", {"on": True}), None)["statusCode"] == 401


def test_page_events_are_counted_by_name_only(api):
    assert api.handler({**event("POST", "/api/event"), "body": "sample_open"}, None)["statusCode"] == 204
    assert api.handler({**event("POST", "/api/event"), "body": "anything"}, None)["statusCode"] == 400
    [(_, key)] = [k for k in api.fake_s3.objects if k[1].startswith("events/")]
    assert json.loads(api.fake_s3.objects[("data", key)]) == {"sample_open": 1}


def test_general_feedback_needs_a_reason_and_words(api):
    ok = api.handler(event("POST", "/api/feedback", {"kind": "general", "reason": "bug", "comment": "The setup page froze"}), None)
    assert ok["statusCode"] == 201
    assert api.handler(event("POST", "/api/feedback", {"kind": "general", "reason": "spam", "comment": "hello"}), None)["statusCode"] == 400
    assert api.handler(event("POST", "/api/feedback", {"kind": "general", "reason": "idea", "comment": ""}), None)["statusCode"] == 400
    [(_, key)] = [k for k in api.fake_s3.objects if k[1].startswith("feedback/")]
    rec = json.loads(api.fake_s3.objects[("data", key)])
    assert rec["reason"] == "bug" and rec["by"] == "anonymous"


# ---------------------------------------------------------------- private reviews and share links

def _page(api, path, cookies=None, query=None):
    return api.handler(event("GET", path, cookies=cookies, query=query), None)


def _seed(api):
    api.fake_s3.put_object("site", "u/lucidchess/index.html", "<p>home</p>")
    api.fake_s3.put_object("site", "u/lucidchess/games/AbCd1234/index.html", "<p>review</p>")
    api.fake_s3.put_object("site", "u/lucidchess/games/ZzZz9999/index.html", "<p>other</p>")
    api.fake_s3.put_object("site", "status/lucidchess/AbCd1234.json", json.dumps({"game_id": "AbCd1234", "state": "done", "found": {"moves": 40}}))
    api.fake_s3.put_object("data", "users/lucidchess.json", json.dumps({"id": "lucidchess", "name": "LucidChess", "key": "k"}))


def _player(api, uid, **more):
    api.fake_s3.put_object("site", f"u/{uid}/index.html", "<!doctype html><html><head><title>t</title></head><body><p>their home</p></body></html>")
    api.fake_s3.put_object("site", f"u/{uid}/games/AbCd1234/index.html", "<html><head></head><body><p>their review</p></body></html>")
    api.fake_s3.put_object("site", f"status/{uid}/AbCd1234.json", json.dumps({"game_id": "AbCd1234", "state": "done"}))
    api.fake_s3.put_object("data", f"users/{uid}.json", json.dumps({"id": uid, "name": uid.title(), "key": "k" + uid, **more}))


def test_the_person_running_the_site_can_open_a_players_pages_as_they_see_them(api):
    _seed(api)
    _player(api, "someplayer")
    owner = [f"tc_session={api.make_session('lucidchess')}"]
    r = _page(api, "/u/someplayer/games/AbCd1234/", cookies=owner)
    assert r["statusCode"] == 200 and "<p>their review</p>" in r["body"] and r["headers"]["Cache-Control"] == "private, no-store"
    # it says whose page this is, and the page can't ask for anything personal (notes, reset routine, training)
    head = r["body"].split("<body>")[0]
    assert "Admin view: Someplayer" in head and head.index("<script>") < head.index("</head>")
    for personal in ("reflections?", "routine", "training"):
        assert personal in head
    assert _page(api, "/status/someplayer/AbCd1234.json", cookies=owner)["statusCode"] == 200
    # each page opened is logged with that player's data, and goes when they delete their account
    _page(api, "/u/someplayer/", cookies=owner)
    logs = [json.loads(v) for (b, k), v in api.fake_s3.objects.items() if b == "data" and k.startswith("access/someplayer/")]
    assert [x["page"] for x in logs[0]["looks"]] == ["/games/AbCd1234/", "/"] and logs[0]["looks"][0]["by"] == "lucidchess"
    api.handler(event("POST", "/api/account/delete", cookies=[f"tc_session={api.make_session('someplayer')}"]), None)
    assert not [k for (b, k) in api.fake_s3.objects if k.startswith("access/someplayer/")]
    # the owner's own pages are served untouched
    assert _page(api, "/u/lucidchess/games/AbCd1234", cookies=owner)["body"] == "<p>review</p>"


def test_a_player_who_switched_sharing_off_is_never_opened(api):
    from thoughtcoach import consent

    _seed(api)
    _player(api, "quietplayer", puzzles=False)
    owner = [f"tc_session={api.make_session('lucidchess')}"]
    for path in ("/u/quietplayer/", "/u/quietplayer/games/AbCd1234/"):
        r = _page(api, path, cookies=owner)
        assert r["statusCode"] == 401 and "<p>their" not in r["body"] and "aren't open to you" in r["body"]
    assert _page(api, "/status/quietplayer/AbCd1234.json", cookies=owner)["statusCode"] == 401
    assert not [k for (b, k) in api.fake_s3.objects if k.startswith("access/")]
    # the same rule the research gate uses, for every setting of the switch
    for user in ({"id": "p"}, {"id": "p", "puzzles": True}, {"id": "p", "puzzles": False}):
        api.fake_s3.put_object("data", "users/p.json", json.dumps(user))
        assert api.operator_view(event("GET", "/u/p/", cookies=owner), "p") == consent.readable(user)
    # an admin the owner named, another player, and nobody at all: none of them gets in
    _player(api, "someplayer")
    api.fake_s3.put_object("data", "admins.json", json.dumps({"admins": ["helper"]}))
    for who in (["tc_session=" + api.make_session("helper")], ["tc_session=" + api.make_session("quietplayer")], None):
        assert _page(api, "/u/someplayer/", cookies=who)["statusCode"] == 401
        assert api.operator_view(event("GET", "/u/someplayer/", cookies=who), "someplayer") is None


def test_reviews_are_private_by_default(api):
    _seed(api)
    r = _page(api, "/u/lucidchess/games/AbCd1234/")
    assert r["statusCode"] == 401 and "This review is private" in r["body"] and "review" not in r["body"].split("<h1>")[0][-5:]
    assert _page(api, "/u/lucidchess/")["statusCode"] == 401
    assert _page(api, "/status/lucidchess/AbCd1234.json")["statusCode"] == 401
    # the extension still learns the state, nothing more
    s = json.loads(api.handler(event("GET", "/api/u/lucidchess/games/AbCd1234"), None)["body"])
    assert s == {"game_id": "AbCd1234", "state": "done"}


def test_the_owner_sees_their_reviews_and_others_do_not(api):
    _seed(api)
    mine = [f"tc_session={api.make_session('lucidchess')}"]
    r = _page(api, "/u/lucidchess/games/AbCd1234", cookies=mine)  # (no trailing slash: index.html)
    assert r["statusCode"] == 200 and r["body"] == "<p>review</p>" and r["headers"]["Cache-Control"] == "private, no-store"
    other = [f"tc_session={api.make_session('someone')}"]
    assert _page(api, "/u/lucidchess/games/AbCd1234/", cookies=other)["statusCode"] == 401
    assert _page(api, "/u/lucidchess/../someone/", cookies=mine)["statusCode"] in (400, 401, 404)


def test_share_links_open_one_game_and_can_be_revoked(api):
    _seed(api)
    mine = [f"tc_session={api.make_session('lucidchess')}"]
    made = json.loads(api.handler(event("POST", "/api/share", body={"game_id": "AbCd1234"}, cookies=mine), None)["body"])
    token = made["token"]
    assert made["url"] == f"/u/lucidchess/games/AbCd1234/?s={token}"
    r = _page(api, "/u/lucidchess/games/AbCd1234/", query={"s": token})
    assert r["statusCode"] == 200 and r["cookies"][0].startswith(f"tc_s_lucidchess={token};")
    # the remembered link opens the game's story too, but not other games
    remembered = [f"tc_s_lucidchess={token}"]
    api.fake_s3.put_object("site", "u/lucidchess/games/AbCd1234/story/index.html", "<p>story</p>")
    assert _page(api, "/u/lucidchess/games/AbCd1234/story/", cookies=remembered)["statusCode"] == 200
    assert _page(api, "/u/lucidchess/games/ZzZz9999/", cookies=remembered)["statusCode"] == 401
    assert _page(api, "/u/lucidchess/games/AbCd1234/", query={"s": "guessed-token-guessed-token"})["statusCode"] == 401
    # revoked: gone at once, for the address and the remembered cookie alike
    api.handler(event("POST", "/api/share/revoke", body={"token": token}, cookies=mine), None)
    assert _page(api, "/u/lucidchess/games/AbCd1234/", query={"s": token})["statusCode"] == 401
    assert _page(api, "/u/lucidchess/games/AbCd1234/", cookies=remembered)["statusCode"] == 401


def test_making_reviews_public_and_private_again(api):
    _seed(api)
    mine = [f"tc_session={api.make_session('lucidchess')}"]
    assert api.handler(event("POST", "/api/sharing", body={"visibility": "public"}), None)["statusCode"] == 401  # signed in only
    api.handler(event("POST", "/api/sharing", body={"visibility": "public"}, cookies=mine), None)
    assert _page(api, "/u/lucidchess/")["statusCode"] == 200
    info = json.loads(api.handler(event("GET", "/api/sharing", cookies=mine), None)["body"])
    assert info["visibility"] == "public"
    api.handler(event("POST", "/api/sharing", body={"visibility": "private"}, cookies=mine), None)
    assert _page(api, "/u/lucidchess/")["statusCode"] == 401


# ---------------------------------------------------------------- puzzles

PUZZLE = {"id": "AbCd1234-52", "fen": "4r1k1/8/8/8/8/8/8/1K6 b - - 0 26", "moves": [
    {"uci": "e8e1", "san": "Re1+", "wp": 0.9}, {"uci": "e8e2", "san": "Re2", "wp": 0.88}, {"uci": "g8f8", "san": "Kf8", "wp": 0.4}]}


def _with_puzzles(api, monkeypatch, lichess_rating=None, perfs=None):
    api._put_json("site", "puzzles/set/puzzles.json", {"puzzles": [PUZZLE]})
    api._puzzles["t"] = 0
    perfs = {"perfs": perfs or ({"puzzle": {"rating": lichess_rating, "rd": 80, "games": 500}} if lichess_rating else {})}
    monkeypatch.setattr(api, "_lichess", lambda path, token=None, data=None, method=None: perfs)
    return [f"tc_session={api.make_session('lucidchess')}"]


def test_glicko_moves_the_right_way():
    import glicko
    p, q = {"r": 1500, "rd": 200, "vol": 0.06}, {"r": 1500, "rd": 200, "vol": 0.06}
    win, loss = glicko.update(p, q, 1.0), glicko.update(p, q, 0.0)
    assert win["r"] > 1500 > loss["r"] and win["rd"] < 200 and abs((win["r"] - 1500) - (1500 - loss["r"])) < 0.5
    # beating a much stronger opponent is worth more than beating a weaker one
    assert glicko.update(p, {"r": 1900, "rd": 100}, 1.0)["r"] - 1500 > glicko.update(p, {"r": 1100, "rd": 100}, 1.0)["r"] - 1500
    # a day away makes the rating less certain
    assert glicko.aged({"r": 1500, "rd": 60, "vol": 0.06, "t": 0}, 30 * 86400)["rd"] > 60


def test_puzzle_attempt_is_rated_once_and_judged_on_the_server(api, monkeypatch):
    jar = _with_puzzles(api, monkeypatch)
    assert api.handler(event("POST", "/api/puzzles/attempt", {"id": PUZZLE["id"], "uci": "e8e1"}), None)["statusCode"] == 401
    r = json.loads(api.handler(event("POST", "/api/puzzles/attempt", {"id": PUZZLE["id"], "uci": "e8e2"}, cookies=jar), None)["body"])
    assert r["ok"] and r["rated"] and r["before"] == 1500 and r["rating"] > 1500 and r["puzzle_rating"] < 1500
    again = json.loads(api.handler(event("POST", "/api/puzzles/attempt", {"id": PUZZLE["id"], "uci": "g8f8"}, cookies=jar), None)["body"])
    assert not again["ok"] and not again["rated"] and again["rating"] == r["rating"]
    me = json.loads(api.handler(event("GET", "/api/puzzles/me", cookies=jar), None)["body"])
    assert me["signed_in"] and me["n"] == 1 and me["attempts"][PUZZLE["id"]]["ok"] and me["provisional"]


def test_wrong_answer_or_giving_up_is_a_loss(api, monkeypatch):
    jar = _with_puzzles(api, monkeypatch)
    r = json.loads(api.handler(event("POST", "/api/puzzles/attempt", {"id": PUZZLE["id"], "uci": None}, cookies=jar), None)["body"])
    assert not r["ok"] and r["rating"] < 1500 and r["puzzle_rating"] > 1500
    bad = api.handler(event("POST", "/api/puzzles/attempt", {"id": "nope", "uci": "e8e1"}, cookies=jar), None)
    assert bad["statusCode"] == 400
    unknown = api.handler(event("POST", "/api/puzzles/attempt", {"id": "ZzZz9999-10", "uci": "e8e1"}, cookies=jar), None)
    assert unknown["statusCode"] == 404


def test_new_player_starts_from_their_lichess_puzzle_rating(api, monkeypatch):
    jar = _with_puzzles(api, monkeypatch, lichess_rating=2400)
    me = json.loads(api.handler(event("GET", "/api/puzzles/me", cookies=jar), None)["body"])
    assert me["rating"] == 2400 and me["rd"] == 150 and me["n"] == 0


def test_sign_in_can_return_to_the_puzzles(api):
    r = api.handler(event("GET", "/api/login", query={"next": "/puzzles/"}), None)
    import base64
    assert r["cookies"][0].split(";")[0].endswith("." + base64.urlsafe_b64encode(b"/puzzles/").decode().rstrip("="))
    r2 = api.handler(event("GET", "/api/login", query={"next": "https://evil.example/"}), None)
    assert "evil" not in r2["cookies"][0]


def test_new_player_starts_from_their_slowest_lichess_rating(api, monkeypatch):
    jar = _with_puzzles(api, monkeypatch, perfs={"blitz": {"rating": 2350, "rd": 50, "games": 3000},
                                                  "rapid": {"rating": 2280, "rd": 60, "games": 400},
                                                  "classical": {"rating": 2500, "rd": 120, "games": 4, "prov": True},
                                                  "puzzle": {"rating": 2700, "rd": 70, "games": 900}})
    me = json.loads(api.handler(event("GET", "/api/puzzles/me", cookies=jar), None)["body"])
    assert me["rating"] == 2280 and me["rd"] == 150  # rapid: classical is provisional (too few games)


def test_puzzle_sharing_is_on_unless_switched_off(api, monkeypatch):
    jar = _with_puzzles(api, monkeypatch)
    api._put_json("data", "users/lucidchess.json", {"id": "lucidchess", "name": "LucidChess", "key": "k", "created": 1000.0})
    assert json.loads(api.handler(event("GET", "/api/me", cookies=jar), None)["body"])["puzzles"] == {"on": True}
    r = json.loads(api.handler(event("POST", "/api/puzzle-sharing", {"on": False}, cookies=jar), None)["body"])
    assert r["puzzles"] == {"on": False}
    assert api.handler(event("POST", "/api/puzzle-sharing", {"on": "yes"}, cookies=jar), None)["statusCode"] == 400
    assert api.handler(event("POST", "/api/puzzle-sharing", {"on": True}), None)["statusCode"] == 401


def test_puzzle_solved_out_loud_is_queued_for_the_worker_and_fetched_by_its_player(api, monkeypatch):
    import base64
    jar = _with_puzzles(api, monkeypatch)
    monkeypatch.setattr(api, "wake_worker", lambda: 45)
    audio = base64.b64encode(b"\x1aE\xdf\xa3 not really webm").decode()
    body = {"id": PUZZLE["id"], "uci": "e8e1", "arrows": ["e8e1", "bad"], "audio": audio, "mime": "audio/webm;codecs=opus"}
    assert api.handler(event("POST", "/api/puzzles/voice", body), None)["statusCode"] == 401
    r = json.loads(api.handler(event("POST", "/api/puzzles/voice", body, cookies=jar), None)["body"])
    jid = r["job"]
    assert r["wait_s"] == 45 and jid.startswith(PUZZLE["id"] + "-")
    stored = json.loads(api.fake_s3.get_object(Bucket="data", Key=f"puzzles/voice/lucidchess/{jid}.json")["Body"].read())
    assert stored["fen"] == PUZZLE["fen"] and stored["arrows"] == ["e8e1"] and stored["audio"][0]["data_base64"] == audio
    assert api.fake_other.sent[-1] == {"type": "puzzle_voice", "user": "lucidchess", "job": jid}
    q = json.loads(api.handler(event("GET", f"/api/puzzles/voice/{jid}", cookies=jar), None)["body"])
    assert q == {"state": "queued"}
    api._put_json("data", f"puzzles/voice/lucidchess/{jid}.result.json", {"state": "done", "candidates": []})
    assert json.loads(api.handler(event("GET", f"/api/puzzles/voice/{jid}", cookies=jar), None)["body"])["state"] == "done"
    bad = dict(body, mime="text/html")
    assert api.handler(event("POST", "/api/puzzles/voice", bad, cookies=jar), None)["statusCode"] == 400
    assert api.handler(event("POST", "/api/puzzles/voice", dict(body, audio="!!"), cookies=jar), None)["statusCode"] == 400


def test_a_puzzle_problem_report_is_kept_for_published_puzzles_only(api, monkeypatch):
    _with_puzzles(api, monkeypatch)
    ok = api.handler(event("POST", "/api/feedback", {"kind": "puzzle", "id": PUZZLE["id"], "reason": "two_answers", "comment": "Qh5 too"}), None)
    assert ok["statusCode"] == 201
    bad = api.handler(event("POST", "/api/feedback", {"kind": "puzzle", "id": "nope-1", "reason": "two_answers"}), None)
    assert bad["statusCode"] == 400
    assert api.handler(event("POST", "/api/feedback", {"kind": "puzzle", "id": PUZZLE["id"], "reason": "spam"}), None)["statusCode"] == 400


def test_sign_in_comes_back_to_the_puzzle(api, monkeypatch):
    import urllib.parse as up
    r = api.handler(event("GET", "/api/login", query={"next": "/puzzles/#master/8"}), None)
    cookie = r["cookies"][0].split(";")[0]
    state, verifier, back = cookie.split("=", 1)[1].split(".")
    sent = up.parse_qs(up.urlparse(r["headers"]["Location"]).query)
    assert sent["code_challenge"][0] == api.challenge(verifier)  # the verifier lichess checks is untouched
    seen = {}

    def fake_lichess(path, token=None, data=None, method=None):
        if data:
            seen["verifier"] = data["code_verifier"]
        return {"access_token": "t"} if path == "/api/token" and method is None else {"id": "puzzler", "username": "Puzzler"}

    monkeypatch.setattr(api, "_lichess", fake_lichess)
    r = api.handler(event("GET", "/api/callback", cookies=[cookie], query={"code": "c", "state": state}), None)
    assert r["headers"]["Location"] == "/puzzles/#master/8" and seen["verifier"] == verifier
    for nxt in ("/training/", "/training/#mine/2"):
        c = api.handler(event("GET", "/api/login", query={"next": nxt}), None)["cookies"][0].split(";")[0]
        st = c.split("=", 1)[1].split(".")[0]
        assert api.handler(event("GET", "/api/callback", cookies=[c], query={"code": "c", "state": st}), None)["headers"]["Location"] == nxt


def test_sign_in_never_returns_off_the_site(api, monkeypatch):
    monkeypatch.setattr(api, "_lichess", lambda path, token=None, data=None, method=None:
                        {"access_token": "t"} if path == "/api/token" and method is None else {"id": "puzzler", "username": "P"})
    for nxt in ("//evil.example/", "https://evil.example/puzzles/", "/api/logout", "/puzzles/\r\nX: y", "/puzzles/#<script>"):
        c = api.handler(event("GET", "/api/login", query={"next": nxt}), None)["cookies"][0].split(";")[0]
        st = c.split("=", 1)[1].split(".")[0]
        assert api.handler(event("GET", "/api/callback", cookies=[c], query={"code": "c", "state": st}), None)["headers"]["Location"] == "/start"
    # a hand-made cookie can't smuggle an address in either
    import base64
    bad = base64.urlsafe_b64encode(b"//evil.example/").decode().rstrip("=")
    r = api.handler(event("GET", "/api/callback", cookies=[f"tc_oauth=st.v.{bad}"], query={"code": "c", "state": "st"}), None)
    assert r["headers"]["Location"] == "/start"


def test_sign_in_from_setup_comes_back_to_setup(api, monkeypatch):
    monkeypatch.setattr(api, "_lichess", lambda path, token=None, data=None, method=None:
                        {"access_token": "t"} if path == "/api/token" and method is None else {"id": "puzzler", "username": "P"})
    for nxt, want in (("/start", "/start"), ("/start/../u/x/", "/start"), ("/", "/start"),
                      ("/u/puzzler/games/AbCd1234/", "/u/puzzler/games/AbCd1234/")):
        c = api.handler(event("GET", "/api/login", query={"next": nxt}), None)["cookies"][0].split(";")[0]
        st = c.split("=", 1)[1].split(".")[0]
        assert api.handler(event("GET", "/api/callback", cookies=[c], query={"code": "c", "state": st}), None)["headers"]["Location"] == want


def test_sign_in_comes_back_to_the_page_it_started_from_and_never_leaves_the_site(api):
    ok = ["/start", "/puzzles/#master/8", "/training/", "/u/someone/games/AbCd1234/story/", "/u/someone/#games", "/sample/",
          "/u/someone/games/AbCd1234/?t=abc#s3"]
    bad = ["/", "", "//evil.example/x", "https://evil.example/", "/api/logout", "/\evil", "/a b", "/x@y", "javascript:alert(1)", "/" + "a" * 400]
    assert all(api.RETURN_TO.match(p) for p in ok) and not any(api.RETURN_TO.match(p) for p in bad)
    import base64
    for path in ("/u/someone/games/AbCd1234/story/", "//evil.example/x"):
        r = api.handler(event("GET", "/api/login", query={"next": path}), None)
        kept = r["cookies"][0].split(";")[0].split(".")[-1]
        back = base64.urlsafe_b64decode(kept + "=" * (-len(kept) % 4)).decode() if kept else ""
        assert back == (path if path.startswith("/u/") else "")  # an off-site address is dropped, not followed
    assert "/api/login?next=" in api.PRIVATE and "location.pathname" in api.PRIVATE  # a private page signs in and returns to itself


def test_a_waiting_player_is_told_the_queue_and_when_it_is_long_what_would_shorten_it(api, monkeypatch):
    class Q:
        def __init__(self, waiting, reviewing):
            self.a = {"ApproximateNumberOfMessages": str(waiting), "ApproximateNumberOfMessagesNotVisible": str(reviewing)}

        def get_queue_attributes(self, **_):
            return {"Attributes": self.a}
    monkeypatch.setattr(api, "sqs", Q(0, 1))
    q = api.queue_info()
    assert (q["waiting"], q["servers"], q["eta_min"], q["busy"]) == (0, 1, 7, False) and "donate" not in q
    monkeypatch.setattr(api, "sqs", Q(9, 1))  # ten games: five servers at two games each
    q = api.queue_info()
    assert q["servers"] == 5 and 14 <= q["eta_min"] <= 22
    monkeypatch.setattr(api, "sqs", Q(60, 9))  # far past the ceiling of nine servers: a long wait, and the note about servers
    q = api.queue_info()
    assert q["servers"] == 9 and q["busy"] and (q.get("donate") or not api.DONATE_URL)
    assert api.PER_SERVER == 2 and api.MAX_BURST == 8


def test_extra_review_servers_start_sooner_and_go_higher():
    from thoughtcoach import worker
    assert [worker.burst_wanted(n) for n in (1, 2, 3, 4, 10, 18, 100)] == [0, 0, 1, 1, 4, 8, 8]


def test_visitors_are_counted_once_a_day_without_keeping_who(api):
    def visit(ip, ua="Firefox"):
        e = {**event("POST", "/api/event"), "body": "home"}
        e["headers"] = {"X-Forwarded-For": f"{ip}, 10.0.0.1", "User-Agent": ua}
        assert api.handler(e, None)["statusCode"] == 204
    visit("203.0.113.5"); visit("203.0.113.5"); visit("203.0.113.9"); visit("203.0.113.5", "Safari")
    [(_, key)] = [k for k in api.fake_s3.objects if k[1].startswith("visitors/")]
    stored = api.fake_s3.objects[("data", key)]
    v = json.loads(stored)
    assert v["n"] == 3 and len(v["seen"]) == 3 and b"203.0.113" not in (stored if isinstance(stored, bytes) else stored.encode())
    assert list(api.visitors(2).values()) == [3]
    # no address, no count (and the page count still works)
    assert api.handler({**event("POST", "/api/event"), "body": "home"}, None)["statusCode"] == 204
    assert json.loads(api.fake_s3.objects[("data", key)])["n"] == 3


def test_signed_in_page_use_is_counted_by_kind_and_can_be_switched_off(api):
    api.get_or_create_user("pat", "Pat")
    c = ["tc_session=" + api.make_session("pat")]
    view = lambda page, cookies=c: api.handler(event("POST", "/api/view", {"page": page}, cookies=cookies), None)["statusCode"]  # noqa: E731
    assert view("progress/skills") == 204 and view("progress/skills") == 204 and view("story") == 204
    assert view("games/AbCd1234") == 400 and view("../etc") == 400 and view("nonsense") == 400
    assert view("home", cookies=[]) == 204                       # signed out: nothing kept
    [(_, key)] = [k for k in api.fake_s3.objects if k[1].startswith("activity/")]
    assert key.startswith("activity/pat/") and json.loads(api.fake_s3.objects[("data", key)])["views"] == {"progress/skills": 2, "story": 1}
    assert list(api.activity(2)) == ["pat"]
    assert json.loads(api.handler(event("GET", "/api/me", cookies=c), None)["body"])["usage"] is True
    r = api.handler(event("POST", "/api/usage", {"on": False}, cookies=c), None)
    assert json.loads(r["body"]) == {"usage": False}
    assert not [k for k in api.fake_s3.objects if k[1].startswith("activity/")]   # off deletes what was counted
    assert view("home") == 204 and not [k for k in api.fake_s3.objects if k[1].startswith("activity/")]
    assert api.handler(event("POST", "/api/usage", {"on": "no"}, cookies=c), None)["statusCode"] == 400
    assert api.handler(event("POST", "/api/usage", {"on": True}), None)["statusCode"] == 401


def test_the_time_estimate_is_fitted_from_real_reviews_and_sized_from_the_upload(api):
    m = api.fit_eta([])
    assert m["engine_k"] == api.ETA_DEFAULT["engine_k"] and m["n"] == 0            # nothing timed yet: the starting rates
    rec = lambda **k: {"rereview": False, "voice": True, "plies": 100, "my_moves": 50, "arrows": 200, "said": 100, "game_s": 1000,  # noqa: E731
                       "total_s": 400, "wait_s": 70, "boot": "warm",
                       "stage_s": {"game": 2, "engine": 200, "voice": 102, "tagging": 110, "report": 43, "strike": 11.3, "story": 6}, **k}
    m = api.fit_eta([rec(), rec(), rec(), {**rec(), "rereview": True, "stage_s": {"engine": 0.0, "report": 43, "strike": 11.3}}])
    assert m["engine_k"] == 2.0 and m["voice_k"] == 0.1 and m["tag_k"] == 1.0 and m["strike_k"] == 0.2
    assert m["report_m"] == api.ETA_DEFAULT["report_m"]                                # too few games to fit the comparison step
    varied = [rec(my_moves=a, said=b, stage_s={"report": 5 + 0.5 * a + 0.25 * b}) for a, b in
              ((20, 0), (30, 100), (40, 50), (50, 300), (60, 10), (25, 200), (35, 150), (45, 80), (55, 20))]
    v = api.fit_eta(varied)
    assert abs(v["report0"] - 5) < 0.01 and abs(v["report_m"] - 0.5) < 0.001 and abs(v["report_s"] - 0.25) < 0.001
    assert m["boot_warm"] == 70 and m["review_s"] == 400 and m["fresh"] == 3 and m["n"] == 4   # a re-review's skipped steps aren't measurements
    wild = api.fit_eta([rec(stage_s={"engine": 99999})] * 3)
    assert wild["engine_k"] == api.ETA_RANGE["engine_k"][1]                         # one broken server can't make it absurd
    size = api.upload_size({"events": [{"type": "position", "positions_seen": 1, "t": 1000}, {"type": "shape_add", "t": 5000},
                                       {"type": "game_end", "positions_seen": 61, "t": 601000}], "audio": [{"x": 1}]})
    assert size == {"arrows": 1, "voice": True, "plies": 60, "game_s": 600}
    p = api.review_plan({"size": size, "boot_s": 60, "found": {}}, m)
    assert p["boot"] == 60 and p["engine"] == 60 * 2.0 and p["voice"] == round((m["voice0"] + 600 * 0.1) * m["voice_pad"], 1) and p["report"] == round(m["report0"] + 30 * m["report_m"] + 600 * m["said_k"] * m["report_s"], 1)
    quiet = api.review_plan({"size": {**size, "voice": False}, "found": {}}, m)
    assert quiet["voice"] == 0 and quiet["tagging"] == 0 and quiet["boot"] == 0


def test_a_finished_review_leaves_its_step_times_without_saying_whose():
    from thoughtcoach import worker
    st = {"user": "pat", "game_id": "AbCd1234", "queued_at": 100.0, "started_at": 160.0, "stage": "story", "stage_at": 395.0,
          "stage_s": {"game": 2.0, "engine": 120.0}, "engine": [80, 80], "moves": [1] * 40, "found": {"arrows": 90, "said": 30},
          "size": {"plies": 79, "game_s": 700, "voice": True}, "boot_kind": "warm", "est_s": 250, "rereview": False}
    r = worker.timing_record(st, 400.0)
    assert r["stage_s"] == {"game": 2.0, "engine": 120.0, "story": 5.0} and r["total_s"] == 240.0 and r["wait_s"] == 60.0
    assert r["plies"] == 80 and r["my_moves"] == 40 and r["arrows"] == 90 and r["boot"] == "warm" and r["est_s"] == 250
    assert "pat" not in json.dumps(r) and "AbCd1234" not in json.dumps(r)
    again = worker.timing_record({**st, "rereview": True}, 400.0)
    assert again["wait_s"] is None and again["est_s"] is None


def test_the_estimate_copes_with_a_status_that_holds_a_count_of_moves(api):
    from thoughtcoach import worker
    st = {"stage": "report", "moves": 74, "engine": [74, 74], "found": {"arrows": 67, "said": 80}, "stage_s": {}, "started_at": 0, "stage_at": 90}
    assert worker.timing_record(st, 100.0)["my_moves"] == 37
    assert api.review_plan(st, api.ETA_DEFAULT)["strike"] == round(1.3 + 37 * 0.13, 1)


def test_the_live_status_keeps_its_list_of_moves_when_the_game_reports_its_length():
    """The first step reports how many plies the game has; that must not replace the list the curve is drawn from."""
    from thoughtcoach import worker

    class S3:
        def get_object(self, **kw):
            raise KeyError
        def put_object(self, **kw):
            self.last = json.loads(kw["Body"])
    s3 = S3()
    live = worker.Live(s3, "site", "pat", "AbCd1234")
    live.update("game", {"moves": 74, "arrows": 12})
    live.update("engine", {"done": 1, "total": 74, "move": {"ply": 1, "wp": 0.5}})
    live.update("engine", {"done": 2, "total": 74, "move": {"ply": 3, "wp": 0.52}})
    assert [m["ply"] for m in live.status["moves"]] == [1, 3] and live.status["found"]["plies"] == 74 and live.status["engine"] == [2, 74]
    assert worker.timing_record(live.status, live.status["stage_at"] + 5)["plies"] == 74


def test_a_waiting_game_is_told_about_the_games_ahead_of_it(api, monkeypatch):
    class Q:
        def get_queue_attributes(self, **kw):
            return {"Attributes": {"ApproximateNumberOfMessages": "5", "ApproximateNumberOfMessagesNotVisible": "3"}}
    monkeypatch.setattr(api, "sqs", Q())
    api._queue_cache["at"] = 0
    # 8 games in all -> 4 servers; 4 ahead in the queue and 3 under way (half done on average): 5.5 reviews between 4 servers
    assert api.queue_wait({"review_s": 200.0}, now=1000.0) == round(5.5 * 200 / 4, 1)


def test_a_players_own_talk_rate_sizes_the_voice_steps(api):
    assert api.talk_rate("pat") is None
    for i, (said, secs) in enumerate(((30, 600), (50, 1000), (10, 400))):
        api.fake_s3.put_object(Bucket="site", Key=f"status/pat/Game000{i}.json",
                               Body=json.dumps({"state": "done", "found": {"said": said}, "size": {"game_s": secs}}).encode())
    assert api.talk_rate("pat") == round(90 / 2000, 4)
    m = dict(api.ETA_DEFAULT)
    quiet = api.review_plan({"size": {"plies": 60, "game_s": 1000, "voice": True, "said_k": 0.045}, "found": {}}, m)
    usual = api.review_plan({"size": {"plies": 60, "game_s": 1000, "voice": True}, "found": {}}, m)
    assert quiet["tagging"] == round((m["tag0"] + 45 * m["tag_k"]) * m["voice_pad"], 1) and quiet["tagging"] < usual["tagging"]


def test_voice_steps_carry_a_margin_until_real_voices_have_been_timed(api):
    v = lambda secs, said, **k: {"rereview": False, "voice": True, "plies": 60, "my_moves": 30, "said": said, "game_s": secs, "total_s": 200,  # noqa: E731
                                 "stage_s": {"voice": 0.05 * secs, "tagging": 10 + 0.4 * said}, **k}
    test = [v(300, 30, synthetic=True), v(600, 90, synthetic=True), v(900, 150, synthetic=True), v(1200, 240, synthetic=True), v(1500, 300, synthetic=True)]
    m = api.fit_eta(test)
    assert m["voice_pad"] == api.VOICE_PAD and m["real_voiced"] == 0 and abs(m["voice_k"] - 0.05) < 0.001
    padded = api.review_plan({"size": {"plies": 60, "game_s": 1000, "voice": True}, "found": {"said": 200}}, m)
    assert padded["voice"] == round((m["voice0"] + 1000 * m["voice_k"]) * api.VOICE_PAD, 1)       # early rather than late
    slow = [v(s, k) for s, k in ((300, 30), (600, 90), (900, 150), (1200, 240), (1500, 300))]
    for r in slow:
        r["stage_s"]["voice"] *= 2                                                             # people are slower to read than the test voice
    m2 = api.fit_eta(test + slow)
    assert m2["real_voiced"] == 5 and m2["voice_pad"] == api.VOICE_PAD_FITTED and abs(m2["voice_k"] - 0.10) < 0.001   # real voices take over


def test_published_research_numbers_match_the_one_stats_file():
    """Every page's marked figures come from deploy/site/research/stats.json: a page left behind after the file was
    regenerated (as happened on 30 November 2026) fails here, before it can be deployed."""
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "deploy"
    spec = importlib.util.spec_from_file_location("publish_stats", root / "publish_stats.py")
    ps = importlib.util.module_from_spec(spec); spec.loader.exec_module(ps)
    stats = json.loads((root / "site" / "research" / "stats.json").read_text(encoding="utf-8"))
    for page in ps.PAGES:
        text = page.read_text(encoding="utf-8")
        filled, missing = ps.fill(text, stats)
        assert filled == text, f"{page.name} is out of date: run python deploy/publish_stats.py"
        assert not missing, f"{page.name} marks figures the stats file doesn't have: {sorted(set(missing))}"
    base = root.parent / "thoughtcoach" / "master_baseline.json"
    if base.exists():   # the benchmarks the app compares players with: the same games as the published figures
        b = json.loads(base.read_text(encoding="utf-8"))
        assert (b["players"], b["games"]) == (stats["players"], stats["games"])


def test_a_job_claim_is_renewed_while_working_and_stops_when_done(monkeypatch):
    import time as _t
    from thoughtcoach import worker
    monkeypatch.setattr(worker, "CLAIM_EVERY_S", 0.05)
    calls = []

    class Q:
        def change_message_visibility(self, **kw):
            calls.append(kw)
    c = worker.Claim(Q(), "queue-url", "handle-1")
    _t.sleep(0.3)
    c.stop()
    n = len(calls)
    assert n >= 2 and calls[0] == {"QueueUrl": "queue-url", "ReceiptHandle": "handle-1", "VisibilityTimeout": worker.CLAIM_S}
    _t.sleep(0.2)
    assert len(calls) == n and worker.CLAIM_S <= 180          # no renewals after the job is done; a dead server frees it within 3 minutes


def test_problems_are_found_and_mailed_once(api, monkeypatch):
    import time as _t
    now = _t.time()
    put = lambda k, d: api.fake_s3.put_object(Bucket="site", Key=k, Body=json.dumps(d).encode())  # noqa: E731
    put("status/pat/Wait0001.json", {"state": "queued", "queued_at": now - 1500})                       # 25 minutes waiting
    put("status/pat/Fine0001.json", {"state": "queued", "queued_at": now - 60})
    put("status/pat/Old00001.json", {"state": "queued", "queued_at": now - 1500, "rereview": True})   # a re-review: nobody is waiting
    put("status/sam/Boom0001.json", {"state": "error", "error": "InvalidDataError: bad audio", "updated": now - 300})
    found = api.problems(now)
    assert "1 game(s) have waited more than 10 minutes" in found["waiting"] and "25 min" in found["waiting"]
    assert any(k.startswith("failed:InvalidDataError") for k in found) and "stuck" not in found
    sent = []

    class Sns:
        def publish(self, **kw):
            sent.append(kw)
    import sys as _s
    monkeypatch.setattr(_s.modules["boto3"], "client", lambda name: Sns())
    monkeypatch.setattr(api, "ALERTS", "arn:topic")
    assert set(api.alert(found, now)) == set(found) and "waited more than 10 minutes" in sent[0]["Message"]
    assert api.alert(found, now + 600) == [] and len(sent) == 1                                           # not again ten minutes later
    assert api.alert(found, now + 3 * 3600) and len(sent) == 2                                            # still wrong hours later: again


def test_feedback_and_counters_have_a_daily_ceiling(api, monkeypatch):
    monkeypatch.setattr(api, "MAX_FEEDBACK_PER_DAY", 2)
    send = lambda: api.handler(event("POST", "/api/feedback", {"kind": "general", "reason": "bug", "comment": "it broke"}), None)["statusCode"]  # noqa: E731
    assert [send(), send(), send()] == [201, 201, 429]
    monkeypatch.setattr(api, "MAX_EVENT_PER_DAY", 2)
    for _ in range(4):
        assert api.handler({**event("POST", "/api/event"), "body": "home"}, None)["statusCode"] == 204
    [(_, key)] = [k for k in api.fake_s3.objects if k[1].startswith("events/")]
    assert json.loads(api.fake_s3.objects[("data", key)])["home"] == 2


def test_waiting_players_are_told_when_servers_are_being_updated(api):
    import time as _t
    user = api.get_or_create_user("lucidchess", "LucidChess")
    api.handler(event("POST", "/api/recordings", RECORDING, key=user["key"]), None)
    cookie = ["tc_session=" + api.make_session("lucidchess")]
    get = lambda: json.loads(api.handler(event("GET", "/api/u/lucidchess/games/AbCd1234", cookies=cookie), None)["body"])  # noqa: E731
    assert "maintenance" not in get()
    api.fake_s3.put_object(Bucket="data", Key="maintenance.json", Body=json.dumps({"until": _t.time() + 300, "message": "Updating."}).encode())
    api._maint_cache["at"] = 0
    s = get()
    assert s["maintenance"]["message"] == "Updating." and 280 < s["maintenance"]["left_s"] <= 300
    assert s["plan"]["queue"] >= 280 and s["cold_start"] is False        # the update is counted into the time left
    api.fake_s3.put_object(Bucket="data", Key="maintenance.json", Body=json.dumps({"until": _t.time() - 5}).encode())
    api._maint_cache["at"] = 0
    assert "maintenance" not in get()                                      # an expired notice says nothing


def test_a_variant_game_is_refused_in_words(api, monkeypatch):
    assert api.other_variant({"Variant": "Crazyhouse"}) == "Crazyhouse" and api.other_variant({"Variant": "Standard"}) is None
    assert api.other_variant({}) is None and api.other_variant({"Variant": "From Position"}) is None
    tags = {"White": "LucidChess", "Black": "someone", "Result": "1-0", "Variant": "Chess960"}
    monkeypatch.setattr(api, "game_on_lichess", lambda gid: {"over": True, "players": {"lucidchess", "someone"}, "tags": tags})
    user = api.get_or_create_user("lucidchess", "LucidChess")
    r = api.handler(event("POST", "/api/recordings", RECORDING, key=user["key"]), None)
    assert r["statusCode"] == 422 and "standard chess only: this was a Chess960 game" in r["body"]


def test_a_bullet_game_is_refused_in_words(api, monkeypatch):
    assert api.is_bullet({"TimeControl": "60+0"}) and api.is_bullet({"TimeControl": "15+0"}) and api.is_bullet({"TimeControl": "120+1"})
    assert not api.is_bullet({"TimeControl": "180+0"}) and not api.is_bullet({"TimeControl": "60+3"})
    assert not api.is_bullet({"TimeControl": "-"}) and not api.is_bullet({})
    tags = {"White": "LucidChess", "Black": "someone", "Result": "1-0", "TimeControl": "60+0"}
    monkeypatch.setattr(api, "game_on_lichess", lambda gid: {"over": True, "players": {"lucidchess", "someone"}, "tags": tags})
    user = api.get_or_create_user("lucidchess", "LucidChess")
    r = api.handler(event("POST", "/api/recordings", RECORDING, key=user["key"]), None)
    assert r["statusCode"] == 422 and "does not review bullet games" in r["body"]


def test_the_players_colour_comes_from_lichess_not_from_the_recording(api):
    user = api.get_or_create_user("lucidchess", "LucidChess")                      # white in game AbCd1234 (see the fixture)
    for said in ("black", None):
        rec = {**RECORDING, "my_color": said} if said else {k: v for k, v in RECORDING.items() if k != "my_color"}
        assert api.handler(event("POST", "/api/recordings", rec, key=user["key"]), None)["statusCode"] in (200, 202)
        kept = json.loads(api.fake_s3.objects[("data", "recordings/lucidchess/AbCd1234.json")])
        assert kept["my_color"] == "white"


def test_a_move_the_player_marked_themselves_is_saved_as_their_pick(api):
    api.get_or_create_user("pat", "Pat")
    c = ["tc_session=" + api.make_session("pat")]
    post = lambda b: api.handler(event("POST", "/api/reflection", b, cookies=c), None)["statusCode"]  # noqa: E731
    got = lambda: json.loads(api.handler(event("GET", "/api/reflections", cookies=c), None)["body"])["items"]["AbCd1234"]["moment"]  # noqa: E731
    assert post({"game": "AbCd1234", "moment": {"ply": 35, "move": "18. b4", "who": "me", "picked": True, "blind": True, "why": []}}) == 200   # the pick alone is worth keeping
    assert got() == {"ply": 35, "move": "18. b4", "why": [], "note": "", "who": "me", "picked": True, "blind": True}
    # the opponent's move: its own reasons, and the player's-own reasons don't apply
    # who made the first mistake: a side and a move, or "neither" (no move)
    assert post({"game": "AbCd1234", "moment": {"ply": 12, "move": "6... h6", "who": "me", "picked": True, "first": True, "why": []}}) == 200
    assert got()["first"] is True and got()["who"] == "me"
    assert post({"game": "AbCd1234", "moment": {"ply": 0, "who": "none", "picked": True, "first": True, "why": ["rushed"]}}) == 200
    assert got() == {"ply": 0, "move": "", "why": [], "note": "", "who": "none", "picked": True, "first": True, "blind": False}
    assert post({"game": "AbCd1234", "moment": {"ply": 36, "move": "18... Qd7", "who": "opp", "picked": True, "why": ["threat", "rushed"]}}) == 200
    assert got() == {"ply": 36, "move": "18... Qd7", "why": ["threat"], "note": "", "who": "opp", "picked": True, "blind": False}
    # after a loss: where the player thinks the game turned against them (a move of their own, never also "first")
    assert post({"game": "AbCd1234", "moment": {"ply": 21, "move": "11. Bxe4", "who": "me", "picked": True, "turn": True, "why": ["rushed"]}}) == 200
    assert got() == {"ply": 21, "move": "11. Bxe4", "why": ["rushed"], "note": "", "who": "me", "picked": True, "blind": False, "turn": True}
    assert post({"game": "AbCd1234", "moment": {"ply": 22, "move": "11... h4", "who": "opp", "picked": True, "turn": True, "why": []}}) == 200
    assert "turn" not in got()
    assert api.handler(event("GET", "/api/line", cookies=[]), None)["statusCode"] == 401   # the game's moves: signed-in players only


def test_the_games_moves_come_with_the_side_the_signed_in_player_had(api, monkeypatch):
    import io
    game = {"variant": "standard", "moves": "e4 e5 Nf3", "players": {"white": {"user": {"id": "someone"}}, "black": {"user": {"id": "pat"}}}}
    monkeypatch.setattr(api.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(game).encode()))
    api.get_or_create_user("pat", "Pat"); api.get_or_create_user("sam", "Sam")
    get = lambda who: json.loads(api.handler(event("GET", "/api/line", cookies=["tc_session=" + api.make_session(who)], query={"g": "AbCd1234"}), None)["body"])  # noqa: E731
    assert get("pat") == {"moves": "e4 e5 Nf3", "color": "black", "draw": False, "lost": False}
    assert get("sam") == {"moves": "e4 e5 Nf3", "color": None, "draw": False, "lost": False}   # not their game: no side
    game["winner"] = "white"
    assert get("pat")["lost"] is True and get("sam")["lost"] is False   # a loss: the page asks where the game turned
    game["winner"] = "black"
    assert get("pat")["lost"] is False
    del game["winner"]
    game["variant"] = "chess960"
    assert get("pat") == {"moves": ""}                             # not standard chess: no board


def test_the_waiting_page_questions_are_saved_with_the_reflection(api):
    api.get_or_create_user("pat", "Pat")
    c = ["tc_session=" + api.make_session("pat")]
    post = lambda b: api.handler(event("POST", "/api/reflection", b, cookies=c), None)["statusCode"]  # noqa: E731
    assert post({"game": "AbCd1234", "moment": {"ply": 97, "move": "49. f3", "why": ["rushed", "nonsense"], "note": "saw Kf3, played f3 anyway"}}) == 200
    got = json.loads(api.handler(event("GET", "/api/reflections", cookies=c), None)["body"])["items"]["AbCd1234"]
    assert got["moment"] == {"ply": 97, "move": "49. f3", "why": ["rushed"], "note": "saw Kf3, played f3 anyway"} and got["feelings"] == []
    assert post({"game": "AbCd1234", "feelings": ["rushed"], "guess": {"what": ["time"], "note": ""}, "moment": {"ply": 97, "why": ["clock"]}}) == 200
    got = json.loads(api.handler(event("GET", "/api/reflections", cookies=c), None)["body"])["items"]["AbCd1234"]
    assert got["guess"] == {"what": ["time"], "note": ""} and got["moment"]["why"] == ["clock"] and got["feelings"] == ["rushed"]
    assert post({"game": "AbCd1234", "moment": {"ply": 97, "why": ["made up"]}, "guess": {"what": []}}) == 400   # nothing real to save


def test_a_game_with_too_little_recorded_thinking_is_refused_at_upload(api):
    """No voice and fewer arrows than the moves a review needs: refused before anything is queued or counted, with what
    to do instead (lichess's analysis) and what to do next game (arrows and voice)."""
    key = "owner-secret-key-0123456789"
    for n in (0, 1, 5):
        r = api.handler(event("POST", "/api/recordings", {**RECORDING, "events": [{"type": "shape_add"}] * n}, key=key), None)
        body = json.loads(r["body"])
        assert r["statusCode"] == 422 and body["declined"], n
        assert "Stockfish" in body["error"] and "lichess" in body["error"] and "arrow" in body["error"] and "voice" in body["error"]
    assert "No arrows were drawn" in json.loads(api.handler(event("POST", "/api/recordings", {**RECORDING, "events": []}, key=key), None)["body"])["error"]
    assert "Only 1 arrow or circle was drawn" in json.loads(api.handler(event("POST", "/api/recordings", {**RECORDING, "events": [{"type": "shape_add"}]}, key=key), None)["body"])["error"]
    assert api.fake_other.sent == [] and ("data", "recordings/lucidchess/AbCd1234.json") not in api.fake_s3.objects
    # with voice the review decides, once it has read what was said
    assert api.handler(event("POST", "/api/recordings", {**RECORDING, "events": [], "audio": ["x"]}, key=key), None)["statusCode"] == 202
    # and a game sent before keeps its review: a richer recording of it is taken
    assert api.too_little({**RECORDING, "events": [{"type": "shape_add"}] * 6}) is None


def test_the_upload_and_the_review_agree_on_how_much_is_too_little(api):
    from thoughtcoach import progress, style
    assert api.MIN_RECORDED == progress.MIN_RECORDED == style.MIN_GAME


def test_the_admin_page_lists_a_declined_game_apart_from_failures(api, monkeypatch):
    """A game with too little recorded thinking was declined, not failed: its own count and section, no failure."""
    class Q:
        def get_queue_attributes(self, **kw):
            return {"Attributes": {"ApproximateNumberOfMessages": "0", "ApproximateNumberOfMessagesNotVisible": "0"}}
    class G:
        def describe_auto_scaling_groups(self, **kw):
            return {"AutoScalingGroups": [{"Instances": [], "DesiredCapacity": 0, "MaxSize": 1}]}
    monkeypatch.setattr(api, "sqs", Q())
    monkeypatch.setattr(api, "asg", G())
    api.get_or_create_user("lucidchess", "LucidChess")
    api.fake_s3.put_object(Bucket="site", Key="status/lucidchess/AbCd1234.json", Body=json.dumps(
        {"state": "error", "declined": True, "error": "Only 4 of your moves had an arrow or words behind them. More.",
         "updated": __import__("time").time()}).encode())
    page = api.handler(event("GET", "/api/admin", cookies=["tc_session=" + api.make_session("lucidchess")]), None)["body"]
    assert "<b>1</b><span>declined</span>" in page and '<b class="zero">0</b><span>failed</span>' in page  # (red only when something failed)
    for key in ("now", "health", "growth", "players", "feedback", "games"):  # one tab per section, each a plain link to it
        assert f"data-tab='{key}'" in page and f'<section class="pane" id="{key}">' in page
    assert "Declined, last 30 days" in page and "No failed reviews in the last 30 days." in page
    assert "<tr class='declined'>" in page and "<td>declined</td>" in page


def test_the_admin_page_counts_todays_reviews_from_the_reviews_themselves(api, monkeypatch):
    """The owner has no daily limit, so no daily counter is kept for them: the column counts finished reviews."""
    import re, time
    class Q:
        def get_queue_attributes(self, **kw):
            return {"Attributes": {"ApproximateNumberOfMessages": "0", "ApproximateNumberOfMessagesNotVisible": "0"}}
    class G:
        def describe_auto_scaling_groups(self, **kw):
            return {"AutoScalingGroups": [{"Instances": [], "DesiredCapacity": 0, "MaxSize": 1}]}
    monkeypatch.setattr(api, "sqs", Q())
    monkeypatch.setattr(api, "asg", G())
    # (with visitors counted, so the line that reports them is built too: it once crashed the page)
    monkeypatch.setattr(api, "visitors", lambda days: {time.strftime("%Y-%m-%d", time.gmtime()): 7})
    api.get_or_create_user("lucidchess", "LucidChess")
    now = time.time()
    for gid, st in (("AbCd0001", {"state": "done", "finished_at": now}), ("AbCd0002", {"state": "done", "finished_at": now}),
                    ("AbCd0003", {"state": "done", "finished_at": now - 3 * 86400}),      # an earlier day
                    ("AbCd0004", {"state": "done", "finished_at": now, "rereview": True}),  # reviewed again, not a new game
                    ("AbCd0005", {"state": "running"})):
        api.fake_s3.put_object(Bucket="site", Key=f"status/lucidchess/{gid}.json", Body=json.dumps({**st, "updated": st.get("finished_at", now)}).encode())
    page = api.handler(event("GET", "/api/admin", cookies=["tc_session=" + api.make_session("lucidchess")]), None)["body"]
    row = page[page.index("/u/lucidchess/'>"):]
    cells = re.findall(r"<td[^>]*>(.*?)</td>", row[:row.index("</tr>")])
    assert cells[1:5] == ["5", "4", "", "2"], cells   # (joined,) games, reviewed, failed, reviews today


def test_the_voice_steps_are_planned_at_the_time_most_reviews_finish_within(api):
    """Half of all reviews ran past a voice step planned at its typical time, and the countdown stood still: the margin
    now comes from how far real reviews overran (four in five finish within it), within limits."""
    rows = [{"voice": True, "game_s": 600, "said": 100, "plies": 60, "my_moves": 30,
             "stage_s": {"voice": 40 * f, "tagging": 40, "engine": 12}} for f in (1, 1, 1, 1, 1, 1, 1.6, 1.6, 1.6, 1.6)]
    m = api.fit_eta(rows)
    assert 1.4 <= m["voice_pad"] <= api.PAD_MAX and m["tag_pad"] == api.VOICE_PAD_FITTED   # tagging never overran: the least margin
    st = {"size": {"voice": True, "game_s": 600}, "found": {"said": 100}}
    plan = api.review_plan(st, m)
    assert plan["voice"] >= 60 and plan["tagging"] < plan["voice"]
    assert api.fit_eta(rows[:3])["voice_pad"] == api.VOICE_PAD and "tag_pad" not in api.fit_eta(rows[:3])   # too few real reviews: the wide default
