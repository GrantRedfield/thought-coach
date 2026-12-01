"""Thought Coach upload API (AWS Lambda behind an HTTP API).

Sign in (lichess OAuth with PKCE: no app registration, no lichess password ever reaches us; we
only ask lichess who you are, then give the token back):
    GET  /api/login                       -> lichess sign-in page
    GET  /api/callback                    <- lichess; sets the session cookie, -> /start
    GET  /api/me                          who is signed in, with their upload key (same-site only)
    GET  /api/logout
    POST /api/account/delete              delete everything stored for the signed-in player
Uploads (header X-Thought-Coach-Key = your upload key, which the extension gets from /start):
    POST /api/uploads                     {"game_id"}: a one-time signed S3 link to upload the recording to
    POST /api/recordings/<id>/uploaded    {"upload_id"}: the recording is in S3, review it
    POST /api/recordings                  a small recording in the request body (under ~6 MB)
    GET  /api/u/<user>/games/<id>         a review's status (its state only, unless you may see the review)
    GET  /health
Reviews are private: the pages under /u/<user>/ and the live status under /status/<user>/ are served from here
(not straight from the CDN) to the player signed in, to anyone with one of their share links, or to anyone at all
when the player has made their reviews public:
    GET  /u/<user>/...  /status/<user>/...    the page, or "this review is private"
    GET  /api/sharing                     your setting and your share links (signed in)
    POST /api/sharing                     {"visibility": "private" | "public"}
    POST /api/share                       {"game_id": id | null}: a new share link (one game, or all your reviews)
    POST /api/share/revoke                {"token"}: the link stops working at once
Recordings with voice are often bigger than a Lambda request can carry, so the extension uploads
them straight to S3 with the signed link (valid 15 minutes, for that one file).

Fair play: a recording is only accepted once lichess says the game is over, and only from one of
the two players. A poorer recording (fewer shapes, no audio) never replaces a richer one already
stored. Accepted games go on the review queue, and the worker is woken up if it is switched off.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import boto3

import glicko

GAME_ID = re.compile(r"^[A-Za-z0-9]{8}$")
USER_ID = re.compile(r"^[a-z0-9_-]{2,30}$")
FORMAT = "thoughtcoach-arrows/2"
LICHESS = "https://lichess.org"
SESSION_DAYS = 30
MAX_PER_DAY = 30  # reviews a player can ask for per day (each one starts a server)
s3, sqs, asg = boto3.client("s3"), boto3.client("sqs"), boto3.client("autoscaling")
DATA, SITE = os.environ["TC_DATA_BUCKET"], os.environ["TC_SITE_BUCKET"]
QUEUE, GROUP, KEY = os.environ["TC_QUEUE_URL"], os.environ["TC_WORKER_GROUP"], os.environ["TC_UPLOAD_KEY"]
BACKFILL = os.environ.get("TC_BACKFILL_URL", "")  # low priority: games that ended a while ago
BURST = os.environ.get("TC_BURST_GROUP", "")  # spot servers for a backlog
FRESH_HOURS = 6  # a game that ended this recently goes to the front
PER_SERVER, MAX_BURST = 2, 8
REVIEW_MIN = 7  # a fresh review with voice, start to finish (measured: about six minutes, plus the server waking)
LONG_WAIT_MIN = 12  # from here the waiting page says that donations pay for more servers
DONATE_URL = 'https://buy.stripe.com/7sYfZh1Qo7dIdHl65f8ww00'
OWNER = os.environ.get("TC_OWNER", "").lower()  # the old shared key uploads as this player
SECRET = hmac.new(KEY.encode(), b"thoughtcoach session cookie", hashlib.sha256).digest()
CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "content-type,x-thought-coach-key",
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS"}


def reply(code: int, body: dict, cors: bool = True, cookies: list[str] | None = None) -> dict:
    out = {"statusCode": code, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store",
                                           **(CORS if cors else {})}, "body": json.dumps(body)}
    if cookies:
        out["cookies"] = cookies
    return out


def redirect(to: str, cookies: list[str] | None = None) -> dict:
    out = {"statusCode": 302, "headers": {"Location": to, "Cache-Control": "no-store"}, "body": ""}
    if cookies:
        out["cookies"] = cookies
    return out


# ---------------------------------------------------------------- storage helpers


def _get_json(bucket: str, key: str) -> dict | None:
    try:
        return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None


def _put_json(bucket: str, key: str, body: dict, **extra) -> None:
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(body).encode(), ContentType="application/json", **extra)


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


# ---------------------------------------------------------------- players


def is_master(user: dict) -> bool:
    """A titled lichess account (any lichess title; never a bot) that hasn't opted out: its reviews count,
    pooled and anonymous, in the master benchmarks."""
    title = str(user.get("title") or "").upper()
    return bool(title) and title != "BOT" and user.get("benchmark", True) is not False


# Positions from players' reviewed games may become puzzles for others: no name attached (the position, the clock and
# the engine's answer, with a rating range; never the player's name, the game, their words or voice), unless the
# player switches it off.


def puzzle_sharing(user: dict) -> dict:
    """on: positions from their reviewed games may become puzzles (the default)."""
    return {"on": user.get("puzzles", True) is not False}


def get_or_create_user(uid: str, name: str, title: str | None = None) -> dict:
    """users/<id>.json: the player's name, lichess title and upload key; keys/<sha256>.json maps a key back."""
    title = str(title).upper() if title else None
    user = _get_json(DATA, f"users/{uid}.json")
    if user:
        if user.get("name") != name or user.get("title") != title:
            user["name"], user["title"] = name, title
            _put_json(DATA, f"users/{uid}.json", user)
        return user
    user = {"id": uid, "name": name, "title": title, "key": secrets.token_urlsafe(32), "created": time.time()}
    _put_json(DATA, f"users/{uid}.json", user)
    _put_json(DATA, f"keys/{_key_hash(user['key'])}.json", {"user": uid})
    # Their games page exists from the start, so the links on /start never lead nowhere.
    if not _exists(SITE, f"u/{uid}/index.html"):
        s3.put_object(Bucket=SITE, Key=f"u/{uid}/index.html", Body=empty_home(name).encode("utf-8"),
                      ContentType="text/html; charset=utf-8", CacheControl="no-cache")
    return user


def _exists(bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except Exception:  # noqa: BLE001 - missing (404) or not allowed: treat as absent
        return False


def empty_home(name: str) -> str:
    n = _esc(name)
    return f"""<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Thought Coach</title>
<link rel="stylesheet" href="/site.css"></head><body><main class="narrow">
<p class="brand"><a href="/">Thought Coach</a></p><h1>{n}'s games</h1>
<p class="lead">No reviews yet. Play a game on lichess with the extension on: the review shows up here
a few minutes after the game ends.</p>
<p><a class="btn primary" href="https://lichess.org/">Play on lichess</a> <a class="btn" href="/start">Setup</a>
<a class="btn" href="/api/logout">Sign out</a></p></main></body></html>"""


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")


def user_for_key(key: str) -> str | None:
    if not key:
        return None
    if OWNER and hmac.compare_digest(key, KEY):
        return OWNER
    found = _get_json(DATA, f"keys/{_key_hash(key)}.json")
    return found["user"] if found else None


# ---------------------------------------------------------------- sessions (signed cookie)


def _sign(value: str) -> str:
    return base64.urlsafe_b64encode(hmac.new(SECRET, value.encode(), hashlib.sha256).digest()).decode().rstrip("=")


def make_session(uid: str, now: float | None = None) -> str:
    value = f"{uid}.{int((now or time.time()) + SESSION_DAYS * 86400)}"
    return f"{value}.{_sign(value)}"


def read_session(token: str, now: float | None = None) -> str | None:
    try:
        uid, expires, sig = token.rsplit(".", 2)
    except ValueError:
        return None
    if not hmac.compare_digest(sig, _sign(f"{uid}.{expires}")) or not expires.isdigit():
        return None
    if int(expires) < (now or time.time()) or not USER_ID.match(uid):
        return None
    return uid


def cookies(event: dict) -> dict:
    jar = {}
    for c in event.get("cookies") or []:
        name, _, value = c.partition("=")
        jar[name.strip()] = value.strip()
    return jar


def _cookie(name: str, value: str, path: str, max_age: int) -> str:
    return f"{name}={value}; Path={path}; Max-Age={max_age}; Secure; HttpOnly; SameSite=Lax"


# On a story card: what the player says about it. Kept as a claim to check, never as ground truth:
# "unrecorded" (they considered it but didn't draw or say it) and "misread" are the ones that test the coaching.
FEEDBACK_REASONS = {"accurate", "helpful", "unrecorded", "misread", "wrong", "confusing", "other"}
GENERAL_REASONS = {"bug", "idea", "beta", "other"}  # the site-wide feedback form
PUZZLE_REASONS = {"wrong_answer", "two_answers", "unclear", "bad_engine", "misleading", "bad_quote", "bad_arrow",
                  "difficulty", "technical", "good", "other"}  # a puzzle, drill or one of your own positions
PLAYER = re.compile(r"^[a-z0-9_-]{2,30}$")


def feedback(event: dict) -> dict:
    """'This doesn't make sense' from a story card: kept privately (data bucket, feedback/<day>/) so
    we can fix what confuses people. Anyone who can open a story can send one; signed-in players
    are named, others are 'anonymous'. Only for story pages that exist."""
    raw = _body(event)
    if len(raw) > 8000:
        return reply(413, {"error": "too long"})
    try:
        f = json.loads(raw)
        if isinstance(f, dict) and f.get("kind") == "general":
            return general_feedback(event, f)
        if isinstance(f, dict) and f.get("kind") == "puzzle":
            return puzzle_feedback(event, f)
        owner, gid, reason = str(f.get("owner", "")).lower(), str(f.get("game_id", "")), f.get("reason")
        if not PLAYER.match(owner) or not GAME_ID.match(gid) or reason not in FEEDBACK_REASONS:
            raise ValueError
    except (ValueError, json.JSONDecodeError, AttributeError):
        return reply(400, {"error": "bad report"})
    try:
        s3.head_object(Bucket=SITE, Key=f"u/{owner}/games/{gid}/story/index.html")
    except Exception:  # noqa: BLE001
        return reply(404, {"error": "no such story"})
    card = f.get("card") if isinstance(f.get("card"), dict) else {}
    record = {
        "at": time.time(), "kind": "card", "verified": False, "owner": owner, "game_id": gid, "reason": reason,
        "comment": str(f.get("comment") or "")[:1000], "by": signed_in(event) or "anonymous",
        "card": {"index": card.get("index") if isinstance(card.get("index"), int) else None,
                 "kind": str(card.get("kind") or "")[:40], "ply": card.get("ply") if isinstance(card.get("ply"), int) else None,
                 "title": str(card.get("title") or "")[:200], "text": str(card.get("text") or "")[:1500]},
    }
    _put_json(DATA, f"feedback/{time.strftime('%Y-%m-%d', time.gmtime())}/{owner}-{gid}-{uuid.uuid4().hex[:8]}.json", record)
    return reply(201, {"ok": True})


def puzzle_feedback(event: dict, f: dict) -> dict:
    """'The answer is wrong' (or 'a great one') about a published puzzle or drill: kept privately to check the set."""
    pid, reason, uid = str(f.get("id") or ""), f.get("reason"), signed_in(event)
    if reason not in PUZZLE_REASONS:
        return reply(400, {"error": "bad report"})
    engine = None
    if pid.startswith(("mine:", "sample:")):  # one of your own positions (only yours), or the sample game's
        ex = _exercise(uid or "", pid)[0] if (uid or pid.startswith("sample:")) else None
        if not ex:
            return reply(400, {"error": "bad report"})
        engine = ex.get("engine")  # which engine and settings scored it (never the position's private thinking)
    elif pid not in puzzle_ids():
        return reply(400, {"error": "bad report"})
    else:
        engine = {"set": _site_json(PUZZLE_SET).get("version") or _site_json(PUZZLE_SET).get("built")}
    record = {"at": time.time(), "kind": "puzzle", "id": pid, "reason": reason, "comment": str(f.get("comment") or "")[:1000],
              "by": uid or "anonymous", "engine": engine, "uci": f.get("uci") if isinstance(f.get("uci"), str) else None}
    _put_json(DATA, f"feedback/{time.strftime('%Y-%m-%d', time.gmtime())}/puzzle-{pid.replace(':', '_')}-{uuid.uuid4().hex[:8]}.json", record)
    return reply(201, {"ok": True})


def general_feedback(event: dict, f: dict) -> dict:
    """A bug, an idea or a beta-tester sign-up from /feedback. Signed-in players are named; nothing else
    about the sender is kept (no email, no IP)."""
    reason, comment = f.get("reason"), str(f.get("comment") or "").strip()
    if reason not in GENERAL_REASONS or not (3 <= len(comment) <= 2000):
        return reply(400, {"error": "say what it's about, in a few words"})
    record = {"at": time.time(), "kind": "general", "reason": reason, "comment": comment,
              "page": str(f.get("page") or "")[:200], "by": signed_in(event) or "anonymous"}
    _put_json(DATA, f"feedback/{time.strftime('%Y-%m-%d', time.gmtime())}/general-{uuid.uuid4().hex[:12]}.json", record)
    return reply(201, {"ok": True})


def signed_in(event: dict) -> str | None:
    return read_session(cookies(event).get("tc_session", ""))


# ---------------------------------------------------------------- lichess sign-in (OAuth, PKCE)


def _origin(event: dict) -> str:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    host = headers.get("x-forwarded-host") or headers.get("host", "")
    return f"https://{os.environ.get('TC_DOMAIN') or host}"


def challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


# Sign-in comes back to the page it started from, with the place on it (#master/8, #games, ...): any page of this
# site (one leading slash, plain characters, never the API), so the link can't send anyone off the site. The front
# page isn't a place to come back to: from there, and from anything else, a player goes to their games page, or to
# setup when they're new.
RETURN_TO = re.compile(r"^/(?!/|api/)(?!.*\.\.)[A-Za-z0-9/_.-]{1,160}(\?[A-Za-z0-9=&_.-]{0,120})?(#[A-Za-z0-9/_:.?=&-]{0,120})?$")


def login(event: dict) -> dict:
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(48)
    back = (event.get("queryStringParameters") or {}).get("next") or ""
    # the way back rides in the cookie beside the PKCE verifier, never in it (lichess checks the verifier exactly)
    back = base64.urlsafe_b64encode(back.encode()).decode().rstrip("=") if RETURN_TO.match(back) else ""
    origin = _origin(event)
    query = urllib.parse.urlencode({
        "response_type": "code", "client_id": origin.split("//", 1)[1], "redirect_uri": f"{origin}/api/callback",
        "code_challenge_method": "S256", "code_challenge": challenge(verifier), "state": state})
    return redirect(f"{LICHESS}/oauth?{query}", [_cookie("tc_oauth", f"{state}.{verifier}.{back}", "/api", 600)])


def _back(raw: str) -> str:
    try:
        back = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return ""
    return back if RETURN_TO.match(back) else ""


def _lichess(path: str, token: str | None = None, data: dict | None = None, method: str | None = None) -> dict:
    headers = {"Accept": "application/json", "User-Agent": "thoughtcoach"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(f"{LICHESS}{path}", data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def callback(event: dict) -> dict:
    q = event.get("queryStringParameters") or {}
    state, _, verifier = cookies(event).get("tc_oauth", "").partition(".")
    verifier, _, back = verifier.partition(".")
    back = _back(back)
    clear = _cookie("tc_oauth", "", "/api", 0)
    if q.get("error"):
        return redirect("/start?signin=cancelled", [clear])
    if not state or not hmac.compare_digest(state, q.get("state", "")) or not q.get("code"):
        return redirect("/start?signin=failed", [clear])
    origin = _origin(event)
    try:
        token = _lichess("/api/token", data={
            "grant_type": "authorization_code", "code": q["code"], "code_verifier": verifier,
            "redirect_uri": f"{origin}/api/callback", "client_id": origin.split("//", 1)[1]})["access_token"]
        account = _lichess("/api/account", token=token)
        try:
            _lichess("/api/token", token=token, method="DELETE")  # we only needed to know who you are
        except (urllib.error.URLError, OSError):
            pass
    except (urllib.error.URLError, OSError, KeyError, ValueError):
        return redirect("/start?signin=failed", [clear])
    uid, name = str(account.get("id", "")).lower(), str(account.get("username", ""))
    if not USER_ID.match(uid):
        return redirect("/start?signin=failed", [clear])
    get_or_create_user(uid, name or uid, account.get("title"))  # lichess title: GM, IM, ... (public)
    # Players with reviews go straight to their games (latest story up front); new ones to setup.
    has_games = s3.list_objects_v2(Bucket=SITE, Prefix=f"status/{uid}/", MaxKeys=1).get("KeyCount", 0) > 0
    return redirect(back or (f"/u/{uid}/" if has_games else "/start"),
                    [clear, _cookie("tc_session", make_session(uid), "/", SESSION_DAYS * 86400)])


def me(event: dict) -> dict:
    uid = signed_in(event)
    user = uid and _get_json(DATA, f"users/{uid}.json")
    if not user:
        return reply(200, {"signed_in": False}, cors=False)
    titled = bool(user.get("title")) and str(user.get("title")).upper() != "BOT"
    return reply(200, {"signed_in": True, "id": user["id"], "name": user["name"], "key": user["key"],
                       "home": f"/u/{user['id']}/", "title": user.get("title") if titled else None,
                       "benchmark": is_master(user), "puzzles": puzzle_sharing(user)}, cors=False)


def set_puzzle_sharing(event: dict) -> dict:
    """{"on": true|false}: whether positions from their games may become puzzles."""
    uid = signed_in(event)
    user = uid and _get_json(DATA, f"users/{uid}.json")
    if not user:
        return reply(401, {"error": "not signed in"}, cors=False)
    try:
        on = json.loads(_body(event) or "{}").get("on")
    except (ValueError, AttributeError):
        on = None
    if not isinstance(on, bool):
        return reply(400, {"error": "say on: true or false"}, cors=False)
    user["puzzles"] = on
    _put_json(DATA, f"users/{uid}.json", user)
    return reply(200, {"puzzles": puzzle_sharing(user)}, cors=False)


def set_benchmark(event: dict) -> dict:
    """A titled player switching their games in or out of the master benchmarks ({"on": true|false})."""
    uid = signed_in(event)
    user = uid and _get_json(DATA, f"users/{uid}.json")
    if not user:
        return reply(401, {"error": "not signed in"}, cors=False)
    try:
        on = json.loads(_body(event) or "{}").get("on")
    except (ValueError, AttributeError):
        on = None
    if not isinstance(on, bool):
        return reply(400, {"error": "say on: true or false"}, cors=False)
    user["benchmark"] = on
    _put_json(DATA, f"users/{uid}.json", user)
    return reply(200, {"benchmark": is_master(user)}, cors=False)


def logout(event: dict) -> dict:
    return redirect("/", [_cookie("tc_session", "", "/", 0)])


def _delete_prefix(bucket: str, prefix: str) -> None:
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            s3.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})


def delete_account(event: dict) -> dict:
    """Everything stored for the signed-in player: account, key, recordings, reviews, pages.
    (POST with the session cookie, which browsers only send from thoughtcoach.org itself.)"""
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "not signed in"}, cors=False)
    user = _get_json(DATA, f"users/{uid}.json")
    if user:
        s3.delete_object(Bucket=DATA, Key=f"keys/{_key_hash(user['key'])}.json")
    for key in (f"users/{uid}.json", f"usage/{uid}.json", f"puzzles/players/{uid}.json"):
        s3.delete_object(Bucket=DATA, Key=key)
    for prefix in (f"recordings/{uid}/", f"data/{uid}/", f"incoming/{uid}/", f"shares/{uid}/", f"puzzles/voice/{uid}/"):
        _delete_prefix(DATA, prefix)
    for prefix in (f"u/{uid}/", f"status/{uid}/"):
        _delete_prefix(SITE, prefix)
    return reply(200, {"deleted": True}, cors=False, cookies=[_cookie("tc_session", "", "/", 0)])


# ---------------------------------------------------------------- uploads


def richness(recording: dict) -> int:
    shapes = sum(1 for e in recording.get("events") or [] if e.get("type") == "shape_add")
    return shapes + 1000 * len(recording.get("audio") or [])


def game_on_lichess(gid: str) -> dict | None:
    """{"over": bool, "players": {white id, black id}} from lichess's public export; None if unreachable."""
    req = urllib.request.Request(f"{LICHESS}/game/export/{gid}?moves=false&tags=true",
                                 headers={"Accept": "application/x-chess-pgn", "User-Agent": "thoughtcoach"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            pgn = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return {"over": False, "players": set(), "missing": True} if err.code == 404 else None
    except OSError:
        return None
    m = re.search(r'\[Result "([^"]+)"\]', pgn)
    abandoned = re.search(r'\[Termination "(Abandoned|Aborted)"\]', pgn)
    if abandoned and (not m or m.group(1) == "*"):
        raise ValueError("lichess says this game was abandoned: there is nothing to review")
    players = {p.lower() for p in re.findall(r'\[(?:White|Black) "([^"]+)"\]', pgn)}
    tags = dict(re.findall(r'\[(\w+) "([^"]*)"\]', pgn))
    return {"over": bool(m) and m.group(1) != "*", "players": players, "tags": tags}


def game_facts(tags: dict, user: str) -> dict:
    """Who played whom, for the live page while the review runs."""
    white = tags.get("White", "").lower() == user
    me, opp = ("White", "Black") if white else ("Black", "White")
    return {"color": "white" if white else "black", "me": tags.get(me), "opp": tags.get(opp),
            "my_elo": tags.get(f"{me}Elo"), "opp_elo": tags.get(f"{opp}Elo"), "result": tags.get("Result"),
            "opening": tags.get("Opening"), "tc": tags.get("TimeControl"), "date": tags.get("UTCDate"),
            "rating_diff": tags.get(f"{me}RatingDiff")}


def status(user: str, gid: str) -> dict | None:
    return _get_json(SITE, f"status/{user}/{gid}.json")


def active(user: str) -> list[dict]:
    """This player's reviews queued or running now (the newest few statuses)."""
    objs = s3.list_objects_v2(Bucket=SITE, Prefix=f"status/{user}/").get("Contents", [])
    found = []
    for o in sorted(objs, key=lambda o: o["LastModified"], reverse=True)[:5]:
        s = _get_json(SITE, o["Key"]) or {}
        if s.get("rereview"):  # an old game reviewed again (new code): not the game you just played
            continue
        if s.get("state") in ("queued", "running") and time.time() - (s.get("updated") or s.get("queued_at") or 0) < 3600:
            found.append({"game_id": s["game_id"], "state": s["state"], "facts": s.get("facts") or {}})
    return found


def queue_info() -> dict:
    """How busy the reviewers are, for someone waiting: games waiting and being reviewed, servers at work, and about
    how long a game joining now would take. An estimate: the queue is roughly first in, first out."""
    waiting = reviewing = 0
    try:
        a = sqs.get_queue_attributes(QueueUrl=QUEUE, AttributeNames=[
            "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
        waiting, reviewing = int(a["ApproximateNumberOfMessages"]), int(a["ApproximateNumberOfMessagesNotVisible"])
    except Exception:  # noqa: BLE001 - the queue can't be read: say nothing rather than guess
        return {}
    servers = max(1, min(1 + MAX_BURST, -(-(waiting + reviewing) // PER_SERVER)))
    eta = round(REVIEW_MIN * (1 + waiting / servers))
    out = {"waiting": waiting, "reviewing": reviewing, "servers": servers, "eta_min": eta, "busy": eta >= LONG_WAIT_MIN}
    if out["busy"] and DONATE_URL:
        out["donate"] = DONATE_URL
    return out


BOOT_WARM_S, BOOT_COLD_S = 60, 160  # starting the stopped server from the warm pool / building a new one


def wake_worker() -> int:
    """Start the worker if it is switched off. Returns the expected seconds until it is working
    (0 if it is already running), for the live page's time estimate."""
    group = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[GROUP])["AutoScalingGroups"][0]
    if group["DesiredCapacity"] > 0:
        return 0
    try:
        pool = asg.describe_warm_pool(AutoScalingGroupName=GROUP).get("Instances", [])
        warm = any(i.get("LifecycleState") == "Warmed:Stopped" for i in pool)
    except Exception:  # noqa: BLE001 - no warm pool: a new server
        warm = False
    asg.set_desired_capacity(AutoScalingGroupName=GROUP, DesiredCapacity=1, HonorCooldown=False)
    return BOOT_WARM_S if warm else BOOT_COLD_S


def fresh(rec: dict) -> bool:
    """Did the game end in the last FRESH_HOURS (the extension's end time)? Bulk uploads of old games
    and re-reviews don't: they go to the backfill queue, behind every game just played."""
    when = rec.get("ended_at") or rec.get("started_at")
    if not when:
        return True
    try:
        if isinstance(when, (int, float)):
            t = when / 1000 if when > 1e11 else when
        else:
            t = time.mktime(time.strptime(str(when)[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except (ValueError, OverflowError):
        return True
    return time.time() - t < FRESH_HOURS * 3600


def grow_burst() -> None:
    """With a backlog, start spot servers as well: one more per PER_SERVER games waiting."""
    if not BURST:
        return
    depth = 0
    for q in (QUEUE, BACKFILL):
        if q:
            a = sqs.get_queue_attributes(QueueUrl=q, AttributeNames=[
                "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
            depth += int(a["ApproximateNumberOfMessages"]) + int(a["ApproximateNumberOfMessagesNotVisible"])
    want = max(0, min(MAX_BURST, -(-depth // PER_SERVER) - 1))
    now = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[BURST])["AutoScalingGroups"][0]["DesiredCapacity"]
    if want > now:
        asg.set_desired_capacity(AutoScalingGroupName=BURST, DesiredCapacity=want, HonorCooldown=False)


def _body(event: dict) -> str:
    raw = event.get("body") or ""
    return base64.b64decode(raw).decode("utf-8") if event.get("isBase64Encoded") else raw


def uploader(event: dict) -> str | None:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    return user_for_key(headers.get("x-thought-coach-key", ""))


def _check_game(gid: str, user: str, facts: dict | None = None) -> dict | None:
    """None if lichess says the game is over and this player played it; otherwise the reply to send.
    `facts` (if given) is filled with the game's facts."""
    try:
        game = game_on_lichess(gid)
    except ValueError as err:
        return reply(400, {"error": str(err)})
    if game is None:
        return reply(502, {"error": "could not check the game on lichess"})
    if game.get("missing"):
        return reply(400, {"error": "lichess has no game with that id"})
    if not game["over"]:
        return reply(409, {"error": "lichess says this game is still in progress; try again when it is over"})
    if user not in game["players"]:
        return reply(403, {"error": "you can only send your own games (you are not a player in this one)"})
    if facts is not None:
        facts.update(game_facts(game.get("tags") or {}, user))
    return None


def signed_upload(event: dict, user: str) -> dict:
    try:
        gid = str(json.loads(_body(event)).get("game_id", ""))
    except json.JSONDecodeError:
        gid = ""
    if not GAME_ID.match(gid):
        return reply(400, {"error": "bad game id"})
    refused = _check_game(gid, user)
    if refused:
        return refused
    upload_id = uuid.uuid4().hex
    url = s3.generate_presigned_url("put_object", ExpiresIn=900, Params={
        "Bucket": DATA, "Key": f"incoming/{user}/{gid}/{upload_id}.json", "ContentType": "application/json"})
    return reply(200, {"game_id": gid, "upload_id": upload_id, "put_url": url})


def uploaded(event: dict, user: str, gid: str) -> dict:
    try:
        upload_id = str(json.loads(_body(event)).get("upload_id", ""))
    except json.JSONDecodeError:
        upload_id = ""
    if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
        return reply(400, {"error": "bad upload id"})
    key = f"incoming/{user}/{gid}/{upload_id}.json"
    try:
        raw = s3.get_object(Bucket=DATA, Key=key)["Body"].read().decode("utf-8")
    except s3.exceptions.NoSuchKey:
        return reply(400, {"error": "nothing was uploaded with that link"})
    s3.delete_object(Bucket=DATA, Key=key)
    return accept(raw, user, gid, checked=True)


def _count_today(user: str) -> bool:
    """Count this review against the player's daily limit; False once it is reached."""
    key, day = f"usage/{user}.json", time.strftime("%Y-%m-%d", time.gmtime())
    usage = _get_json(DATA, key) or {}
    n = usage.get(day, 0)
    if n >= MAX_PER_DAY:
        return False
    _put_json(DATA, key, {day: n + 1})
    return True


def accept(raw: str, user: str, expected: str | None, checked: bool) -> dict:
    try:
        rec = json.loads(raw)
        if not isinstance(rec, dict) or rec.get("format") != FORMAT:
            raise ValueError(f"not a Thought Coach recording (format {FORMAT})")
        gid = str(rec.get("game_id", ""))
        if not GAME_ID.match(gid):
            raise ValueError("bad game id")
        if not isinstance(rec.get("events"), list):
            raise ValueError("recording has no events")
        if expected and gid != expected:
            raise ValueError("the uploaded recording is for a different game")
    except (ValueError, json.JSONDecodeError) as err:
        return reply(400, {"error": str(err)})
    facts: dict = {}
    refused = _check_game(gid, user, facts) if not checked else None
    if refused:
        return refused
    if checked:
        try:
            game = game_on_lichess(gid)
            facts = game_facts(game.get("tags") or {}, user) if game else {}
        except ValueError:
            facts = {}

    key = f"recordings/{user}/{gid}.json"
    old = _get_json(DATA, key)
    urls = {"status_url": f"/api/u/{user}/games/{gid}", "dashboard_url": f"/u/{user}/games/{gid}",
            "story_url": f"/u/{user}/games/{gid}/story", "home_url": f"/u/{user}/",
            "live_url": f"/live?u={user}&g={gid}"}
    if old is not None and richness(rec) < richness(old):
        return reply(202, {**(status(user, gid) or {"game_id": gid, "state": "done"}), **urls,
                           "kept": "earlier recording"})
    if user != OWNER and not _count_today(user):  # the person running the site has no daily limit
        return reply(429, {"error": f"that's {MAX_PER_DAY} reviews today: the rest wait until tomorrow (UTC)"})
    s3.put_object(Bucket=DATA, Key=key, Body=json.dumps(rec).encode())
    queue = QUEUE if fresh(rec) or not BACKFILL else BACKFILL
    sqs.send_message(QueueUrl=queue, MessageBody=json.dumps({"game_id": gid, "user": user}))
    boot_s = wake_worker()
    try:
        grow_burst()
    except Exception:  # noqa: BLE001 - extra servers are a nicety; the warm one is on its way
        pass
    events = rec.get("events") or []
    _put_json(SITE, f"status/{user}/{gid}.json", {
        "game_id": gid, "user": user, "state": "queued", "queued_at": time.time(), "cold_start": boot_s > 0, "boot_s": boot_s,
        "facts": facts, "found": {"arrows": sum(1 for e in events if e.get("type") == "shape_add"),
                                  "pickups": sum(1 for e in events if e.get("type") == "pick_up"),
                                  "audio_chunks": len(rec.get("audio") or [])}}, CacheControl="no-store")
    return reply(202, {"game_id": gid, "state": "queued", **urls})


# ---------------------------------------------------------------- reviews: private unless shared

PAGE = re.compile(r"^/(u|status)/([a-z0-9_-]{2,30})(/.*)?$")
SHARE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
SHARE_DAYS = 365  # how long a share link's cookie lasts in the visitor's browser (revoking the link ends it at once)
TYPES = {".html": "text/html; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}


def visibility(uid: str) -> str:
    """A player's reviews are private unless they made them public."""
    return "public" if (_get_json(DATA, f"users/{uid}.json") or {}).get("visibility") == "public" else "private"


def share(uid: str, token: str | None) -> dict | None:
    if not token or not SHARE_TOKEN.match(token):
        return None
    return _get_json(DATA, f"shares/{uid}/{token}.json")


def _page_game(kind: str, rest: str) -> str | None:
    m = re.match(r"^/games/([A-Za-z0-9]{8})(/|$)", rest) if kind == "u" else re.match(r"^/([A-Za-z0-9]{8})\.json$", rest)
    return m.group(1) if m else None


def may_view(event: dict, uid: str, gid: str | None) -> tuple[bool, str | None]:
    """(allowed, share token that came in the address and should be remembered in a cookie)."""
    if signed_in(event) == uid or visibility(uid) == "public":
        return True, None
    q = event.get("queryStringParameters") or {}
    for token, from_query in ((q.get("s"), True), (cookies(event).get(f"tc_s_{uid}"), False)):
        sh = share(uid, token)
        if sh and sh.get("user") == uid and sh.get("game") in (None, gid):
            return True, token if from_query else None
    return False, None


PRIVATE = """<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Private review · Thought Coach</title>
<link rel="stylesheet" href="/site.css"></head><body><main class="narrow"><nav class="top"><p class="brand"><a href="/">
<span class="mark"></span>Thought Coach</a></p></nav><h1>This review is private</h1>
<p class="lead">Thought Coach reviews are private to the player who recorded them. If it's yours, sign in to see it.
If someone wanted to show it to you, ask them for a share link.</p>
<p><a class="btn primary" id="signin" href="/start">Sign in</a> <a class="btn" href="/sample/">See a sample review</a></p></main>
<script>document.getElementById('signin').href = '/api/login?next=' + encodeURIComponent(location.pathname + location.hash);</script></body></html>"""


def serve_page(event: dict, path: str) -> dict:
    """A review page or live status, from the site bucket, to someone allowed to see it."""
    m = PAGE.match(path)
    if not m:
        return reply(404, {"error": "not found"})
    kind, uid, rest = m.group(1), m.group(2), m.group(3) or "/"
    if ".." in rest:
        return reply(400, {"error": "bad path"})
    gid = _page_game(kind, rest)
    ok, remember = may_view(event, uid, gid)
    if not ok:
        if kind == "status":
            return reply(403, {"error": "private"}, cors=False)
        return {"statusCode": 403, "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "private, no-store",
                                               "X-Robots-Tag": "noindex"}, "body": PRIVATE}
    key = f"{kind}/{uid}{rest}"
    if key.endswith("/"):
        key += "index.html"
    elif "." not in key.rsplit("/", 1)[-1]:
        key += "/index.html"
    try:
        obj = s3.get_object(Bucket=SITE, Key=key)
    except Exception:  # noqa: BLE001 - missing page
        return {"statusCode": 404, "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "private, no-store"},
                "body": "<!doctype html><p>No such page. <a href='/'>Thought Coach</a></p>"}
    ext = "." + key.rsplit(".", 1)[-1]
    out = {"statusCode": 200, "body": obj["Body"].read().decode("utf-8", errors="replace"),
           "headers": {"Content-Type": TYPES.get(ext, "application/octet-stream"), "Cache-Control": "private, no-store",
                       "X-Robots-Tag": "noindex"}}
    if remember:
        out["cookies"] = [_cookie(f"tc_s_{uid}", remember, "/", SHARE_DAYS * 86400)]
    return out


def sharing(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    links = []
    for o in _list(DATA, f"shares/{uid}/"):
        sh = _get_json(DATA, o["Key"]) or {}
        token = o["Key"].rsplit("/", 1)[-1][:-5]
        where = f"/u/{uid}/games/{sh['game']}/" if sh.get("game") else f"/u/{uid}/"
        links.append({"token": token, "game": sh.get("game"), "created": sh.get("created"), "url": f"{where}?s={token}"})
    return reply(200, {"visibility": visibility(uid), "shares": sorted(links, key=lambda x: -(x["created"] or 0))}, cors=False)


def set_sharing(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        want = json.loads(_body(event) or "{}").get("visibility")
    except ValueError:
        want = None
    if want not in ("private", "public"):
        return reply(400, {"error": "visibility is private or public"}, cors=False)
    user = _get_json(DATA, f"users/{uid}.json") or {"id": uid}
    user["visibility"] = want
    _put_json(DATA, f"users/{uid}.json", user)
    return reply(200, {"visibility": want}, cors=False)


def new_share(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        gid = json.loads(_body(event) or "{}").get("game_id")
    except ValueError:
        gid = None
    if gid is not None and not GAME_ID.match(str(gid)):
        return reply(400, {"error": "bad game id"}, cors=False)
    token = secrets.token_urlsafe(18)
    _put_json(DATA, f"shares/{uid}/{token}.json", {"user": uid, "game": gid, "created": time.time()})
    where = f"/u/{uid}/games/{gid}/" if gid else f"/u/{uid}/"
    return reply(200, {"token": token, "url": f"{where}?s={token}"}, cors=False)


def revoke_share(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        token = json.loads(_body(event) or "{}").get("token")
    except ValueError:
        token = None
    if not token or not SHARE_TOKEN.match(token):
        return reply(400, {"error": "bad token"}, cors=False)
    s3.delete_object(Bucket=DATA, Key=f"shares/{uid}/{token}.json")
    return reply(200, {"revoked": token}, cors=False)


# ---------------------------------------------------------------- puzzles: a Glicko-2 rating for signed-in players

PUZZLE_SET = "puzzles/set/puzzles.json"  # in the site bucket, next to the page
PUZZLE_ID = re.compile(r"^[A-Za-z0-9]{8,12}-\d{1,3}$")
SOLVED = 0.03  # an answer within this much win chance of the best move counts as solved
_puzzles: dict = {"t": 0.0, "by_id": {}}


def puzzle_set() -> dict:
    """The published puzzles by id (re-read at most once a minute)."""
    if time.time() - _puzzles["t"] > 60:
        data = _get_json(SITE, PUZZLE_SET) or {}
        _puzzles["by_id"] = {p["id"]: p for p in data.get("puzzles") or []}
        _puzzles["drills"] = {d["id"] for d in data.get("drills") or [] if isinstance(d, dict) and d.get("id")}
        _puzzles["t"] = time.time()
    return _puzzles["by_id"]


def puzzle_ids() -> set:
    """Every published puzzle and drill id."""
    return set(puzzle_set()) | _puzzles.get("drills", set())


def judge(puzzle: dict, uci: str | None) -> bool:
    best = puzzle["moves"][0]
    m = next((x for x in puzzle["moves"] if x["uci"] == uci), None) if uci else None
    return bool(m) and best["wp"] - m["wp"] <= SOLVED


def _lichess_start(uid: str) -> dict | None:
    """Where a new player's puzzle rating starts: their lichess rating at the slowest speed they play enough
    (these are positions from classical and rapid games), a little less certain than lichess has it, since it
    is a different pool. Players with no such rating start from their lichess puzzle rating, then at 1500."""
    try:
        perfs = _lichess(f"/api/user/{uid}").get("perfs") or {}
    except (urllib.error.URLError, OSError, ValueError):
        return None
    for speed in ("classical", "rapid", "blitz", "puzzle"):
        perf = perfs.get(speed) or {}
        if perf.get("rating") and (perf.get("games") or 0) >= 10 and not perf.get("prov"):
            return {"r": float(perf["rating"]), "rd": max(150.0, float(perf.get("rd") or 0)), "vol": 0.06, "from": f"lichess {speed}"}
    return None


def puzzle_player(uid: str) -> dict:
    p = _get_json(DATA, f"puzzles/players/{uid}.json")
    if p:
        return p
    return {**(_lichess_start(uid) or {**glicko.START, "from": "new"}), "n": 0, "attempts": {}}


def _rating_out(p: dict) -> dict:
    now = glicko.aged(p, time.time())
    return {"rating": round(now["r"]), "rd": round(now["rd"]), "provisional": now["rd"] > 110, "n": p.get("n", 0),
            "from": p.get("from")}


def puzzles_me(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(200, {"signed_in": False}, cors=False)
    p = puzzle_player(uid)
    return reply(200, {"signed_in": True, "id": uid, **_rating_out(p),
                       "attempts": {k: {"ok": v["ok"], "uci": v.get("uci")} for k, v in p.get("attempts", {}).items()}}, cors=False)


def puzzle_attempt(event: dict) -> dict:
    """{"id", "uci" (null: gave up)}. The first try at a puzzle is rated, for the player and the puzzle."""
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    pid, uci = body.get("id"), body.get("uci")
    if not isinstance(pid, str) or not PUZZLE_ID.match(pid) or (uci is not None and not re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", str(uci))):
        return reply(400, {"error": "bad attempt"}, cors=False)
    puzzle = puzzle_set().get(pid)
    if not puzzle:
        return reply(404, {"error": "unknown puzzle"}, cors=False)
    ok = judge(puzzle, uci)
    player = puzzle_player(uid)
    if pid in player.get("attempts", {}):
        return reply(200, {"ok": ok, "rated": False, **_rating_out(player)}, cors=False)
    now = time.time()
    rated = _get_json(DATA, f"puzzles/ratings/{pid}.json") or {**glicko.START, "n": 0, "solved": 0}
    me_now, pz_now = glicko.aged(player, now), glicko.aged(rated, now)
    me_new, pz_new = glicko.update(me_now, pz_now, 1.0 if ok else 0.0), glicko.update(pz_now, me_now, 0.0 if ok else 1.0)
    before = round(me_now["r"])
    player.update(me_new, t=now, n=player.get("n", 0) + 1)
    arrows = [x for x in body.get("arrows") or [] if isinstance(x, str) and re.fullmatch(r"[a-h][1-8][a-h][1-8]", x)][:40]
    player.setdefault("attempts", {})[pid] = {"ok": ok, "uci": uci, "t": round(now), "before": before, "after": round(me_new["r"]),
                                              "arrows": arrows}
    rated.update(pz_new, t=now, n=rated.get("n", 0) + 1, solved=rated.get("solved", 0) + (1 if ok else 0))
    _put_json(DATA, f"puzzles/players/{uid}.json", player)
    _put_json(DATA, f"puzzles/ratings/{pid}.json", rated)
    return reply(200, {"ok": ok, "rated": True, "before": before, **_rating_out(player),
                       "puzzle_rating": round(pz_new["r"]), "puzzle_attempts": rated["n"]}, cors=False)


# ---------------------------------------------------------------- puzzles solved out loud

VOICE_JOB = re.compile(r"^[A-Za-z0-9-]{8,40}$")
VOICE_MAX_B64 = 4_000_000  # about 3 MB of audio: several minutes of speech
VOICE_PER_DAY = 100
VOICE_MIME = re.compile(r"^audio/(webm|ogg|mp4|aac|x-m4a)(;[ =a-z0-9.,\"-]*)?$")


def _count_voice_today(uid: str) -> bool:
    key, day = f"usage/{uid}.voice.json", time.strftime("%Y-%m-%d", time.gmtime())
    usage = _get_json(DATA, key) or {}
    if usage.get(day, 0) >= VOICE_PER_DAY:
        return False
    _put_json(DATA, key, {day: usage.get(day, 0) + 1})
    return True


def puzzle_voice(event: dict) -> dict:
    """{"id", "uci", "arrows", "audio" (base64), "mime"}: what the player said while solving, for the worker to
    turn into moves. Returns the job id to ask about, and roughly how long until a worker is listening."""
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    pid, uci, audio, mime = body.get("id"), body.get("uci"), body.get("audio"), str(body.get("mime") or "audio/webm")
    if not isinstance(pid, str) or not PUZZLE_ID.match(pid) or not isinstance(audio, str) or not audio \
            or len(audio) > VOICE_MAX_B64 or not VOICE_MIME.match(mime) \
            or (uci is not None and not re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", str(uci))):
        return reply(400, {"error": "bad recording"}, cors=False)
    try:
        base64.b64decode(audio, validate=True)
    except ValueError:
        return reply(400, {"error": "bad recording"}, cors=False)
    puzzle = puzzle_set().get(pid)
    if not puzzle:
        return reply(404, {"error": "unknown puzzle"}, cors=False)
    if not _count_voice_today(uid):
        return reply(429, {"error": "that's enough out loud for today"}, cors=False)
    arrows = [x for x in body.get("arrows") or [] if isinstance(x, str) and re.fullmatch(r"[a-h][1-8][a-h][1-8]", x)][:40]
    jid = f"{pid}-{secrets.token_hex(4)}"
    _put_json(DATA, f"puzzles/voice/{uid}/{jid}.json", {
        "id": jid, "user": uid, "puzzle": pid, "fen": puzzle["fen"], "uci": uci, "arrows": arrows, "created": time.time(),
        "audio": [{"start_t": 0, "mime": mime, "data_base64": audio}]})
    sqs.send_message(QueueUrl=QUEUE, MessageBody=json.dumps({"type": "puzzle_voice", "user": uid, "job": jid}))
    try:
        wait = wake_worker()
    except Exception:  # noqa: BLE001 - the queue still has it
        wait = None
    return reply(200, {"job": jid, "wait_s": wait}, cors=False)


def puzzle_voice_result(event: dict, jid: str) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    if not VOICE_JOB.match(jid):
        return reply(400, {"error": "bad job"}, cors=False)
    r = _get_json(DATA, f"puzzles/voice/{uid}/{jid}.result.json")
    return reply(200, r if r else {"state": "queued"}, cors=False)


# ---------------------------------------------------------------- personal training (signed in, your own data only)
#
#   GET  /api/training              your positions, patterns, history, saved and due positions, today's focus, and
#                                   how the skills you've practiced went in your games since (never anyone else's)
#   POST /api/training/attempt      {"ref", "uci", "ok", "arrows", "note", "secs", "mode"}: one finished exercise
#   POST /api/training/save         {"ref", "on"}: keep a position for later, or stop keeping it
# A ref names the exercise: mine:<game>-<ply> (your game), pz:<id> (a master puzzle), dr:<id> (a drill),
# sample:<id> (the public sample game). Your positions and attempts live under data/<you>/training/, which only
# your own signed-in requests read; deleting your account deletes them with the rest of data/<you>/.

TRAIN_REF = re.compile(r"^(mine|pz|dr|sample):([A-Za-z0-9_-]{4,40})$")
SR_DAYS = (1, 3, 7, 21, 60)  # days until a missed idea comes back, box by box
MAX_ATTEMPTS = 3000
GRADES = ((0.02, "excellent"), (0.05, "strong"), (0.10, "playable"), (0.20, "inaccuracy"))  # else "mistake"
SOLVED_MINE = 0.05  # your own position: within this much of the best move counts as solved
PRACTICE_WINDOW = 14 * 86400
SAMPLE_SET = "sample/practice.json"
_site_cache: dict = {}


def _site_json(key: str, ttl: float = 60) -> dict:
    hit = _site_cache.get(key)
    if not hit or time.time() - hit[0] > ttl:
        hit = (time.time(), _get_json(SITE, key) or {})
        _site_cache[key] = hit
    return hit[1]


def grade(moves: list[dict], uci: str | None) -> tuple[str | None, float | None]:
    """'excellent' .. 'mistake' and the win chance it gives away against the best move (None: not a scored move)."""
    if not moves or not uci:
        return None, None
    m = next((x for x in moves if x.get("uci") == uci), None)
    if not m:
        return None, None
    loss = max(0.0, round(moves[0]["wp"] - m["wp"], 3))
    return next((g for limit, g in GRADES if loss <= limit), "mistake"), loss


def _train_data(uid: str) -> dict:
    return _get_json(DATA, f"data/{uid}/training/positions.json") or {}


def _train_state(uid: str) -> dict:
    s = _get_json(DATA, f"data/{uid}/training/state.json") or {}
    s.setdefault("attempts", [])
    s.setdefault("saved", {})
    s.setdefault("sr", {})
    return s


def _exercise(uid: str, ref: str) -> tuple[dict | None, dict]:
    """(the exercise, facts about it) for a ref, or (None, {}) when there is no such exercise for this player."""
    m = TRAIN_REF.match(ref or "")
    if not m:
        return None, {}
    kind, key = m.groups()
    if kind == "mine":
        p = next((x for x in _train_data(uid).get("positions", []) if x.get("id") == key), None)
        return p, ({"skill": p.get("skill"), "mode": p.get("mode"), "kind": p.get("kind")} if p else {})
    if kind == "pz":
        p = puzzle_set().get(key)
        return p, ({"mode": "master", "kind": "puzzle"} if p else {})
    if kind == "dr":
        puzzle_set()
        if key not in _puzzles.get("drills", set()):
            return None, {}
        d = next((x for x in _site_json(PUZZLE_SET).get("drills", []) if x.get("id") == key), {"id": key})
        mode = "weak" if d.get("kind") == "weakness" else "piece"
        return d, {"mode": mode, "skill": {"weak": "q1", "piece": "q2"}[mode], "kind": "drill"}
    p = next((x for x in _site_json(SAMPLE_SET).get("positions", []) if x.get("id") == key), None)
    return p, ({"skill": p.get("skill"), "mode": p.get("mode"), "kind": p.get("kind")} if p else {})


MODE_SKILL = {"threats": "q3", "cands": "candidates", "weak": "q1", "piece": "q2", "master": None, "mixed": None}


def sr_update(state: dict, ref: str, ok: bool, skill: str | None, now: float) -> dict | None:
    """Spaced repetition by idea, not by position: a miss comes back after a day, then 3, 7, 21 and 60 days while
    you keep getting it; when it comes back you may get another position that trains the same thing."""
    cur = state["sr"].get(ref)
    if ok and not cur:
        return None  # right the first time: nothing to come back to
    box = 1 if not ok else min((cur or {}).get("box", 1) + 1, len(SR_DAYS) + 1)
    if box > len(SR_DAYS):
        state["sr"].pop(ref, None)  # remembered through the longest gap: done
        return None
    state["sr"][ref] = {"box": box, "due": now + SR_DAYS[box - 1] * 86400, "skill": skill, "t": now}
    return state["sr"][ref]


def due(state: dict, data: dict, now: float) -> list[dict]:
    """The ideas due today, each with the position to serve: one you haven't tried lately that trains the same
    thing (a different position of the same kind from your games), else the same one again."""
    recent = {a["ref"] for a in state["attempts"] if now - a.get("t", 0) < 7 * 86400}
    mine = data.get("positions", [])
    out = []
    for ref, e in sorted(state["sr"].items(), key=lambda x: x[1].get("due", 0)):
        if e.get("due", 0) > now:
            continue
        serve, why = ref, "the same position again"
        if ref.startswith("mine:"):
            this = next((p for p in mine if "mine:" + p["id"] == ref), None)
            same = [p for p in mine if this and p["kind"] == this["kind"] and p["id"] != this["id"]]
            other = next((p for p in same if "mine:" + p["id"] not in recent), same[0] if same else None)
            if other:
                serve, why = "mine:" + other["id"], "another position from your games that trains the same idea"
        out.append({"ref": ref, "serve": serve, "why": why, "box": e.get("box"), "skill": e.get("skill")})
    return out


def _date(x) -> str:
    """'2026.11.16' / '2026-11-16T..' / a timestamp -> '2026-11-16'."""
    if isinstance(x, (int, float)):
        return time.strftime("%Y-%m-%d", time.gmtime(x))
    return str(x or "")[:10].replace(".", "-")


def transfer(data: dict, state: dict) -> list[dict]:
    """For each skill you've practiced: the games before your first exercise on it against the games since.
    Descriptive only: practice and games are compared, never claimed to have caused a change."""
    first: dict[str, float] = {}
    count: dict[str, int] = {}
    for a in state["attempts"]:
        k = a.get("skill") or MODE_SKILL.get(a.get("mode") or "")
        if k:
            first[k] = min(first.get(k, a["t"]), a["t"])
            count[k] = count.get(k, 0) + 1
    names = {w["key"]: w for w in data.get("weaknesses", [])}
    out = []
    for k, t0 in first.items():
        day = _date(t0)
        before = [g["rates"][k] for g in data.get("skills", []) if k in g.get("rates", {}) and _date(g.get("date")) < day]
        since = [g["rates"][k] for g in data.get("skills", []) if k in g.get("rates", {}) and _date(g.get("date")) >= day]
        w = names.get(k, {})
        out.append({"skill": k, "name": w.get("name") or k, "label": w.get("label"), "more_is_better": w.get("more_is_better"),
                    "exercises": count[k], "since_day": day,
                    "before": [sum(a for a, _ in before), sum(b for _, b in before), len(before)],
                    "since": [sum(a for a, _ in since), sum(b for _, b in since), len(since)],
                    "enough": len(before) >= 3 and len(since) >= 3})
    return sorted(out, key=lambda x: -x["exercises"])


def plan(data: dict, state: dict, now: float) -> dict:
    """What to work on next, and why, from your games and your practice. Each weakness's score (how often against
    a strong-player reference, what it costs, how recent, how much evidence) is adjusted by your practice: a skill
    you've practiced a lot lately and are solving well steps back; one you keep missing in exercises moves up."""
    ws = data.get("weaknesses") or []
    if not ws:
        return {"focus": None, "reasons": [], "ranked": []}
    recent = [a for a in state["attempts"] if now - a.get("t", 0) < PRACTICE_WINDOW]
    have = {}
    for p in data.get("positions", []):
        have[p["skill"]] = have.get(p["skill"], 0) + 1
    ranked = []
    for w in ws:
        mine = [a for a in recent if (a.get("skill") or MODE_SKILL.get(a.get("mode") or "")) == w["key"]]
        ok = sum(1 for a in mine if a.get("ok"))
        adj, notes = 1.0, []
        if len(mine) >= 3 and ok / len(mine) >= 0.8:
            adj *= 0.7
            notes.append(f"You've solved {ok} of your last {len(mine)} exercises on it.")
        elif len(mine) >= 3 and ok / len(mine) < 0.5:
            adj *= 1.2
            notes.append(f"It's still hard in exercises: {ok} of {len(mine)} solved in the last two weeks.")
        if len(mine) >= 15:
            adj *= 0.8
            notes.append("You've practiced it a lot lately; mixing in another skill helps.")
        ranked.append({**{k: w[k] for k in ("key", "name", "mode", "label", "bad", "n", "games", "games_with", "rate",
                                             "reference", "recent", "strength", "examples", "more_is_better")},
                       "score": round(w["score"] * adj, 3), "practiced": len(mine), "solved": ok, "notes": notes,
                       "positions": have.get(w["key"], 0)})
    ranked.sort(key=lambda r: -r["score"])
    f = ranked[0]
    what = f"{f['label']}: {f['bad']} of {f['n']}" if not f["more_is_better"] else f"{f['label']}: {f['n'] - f['bad']} of {f['n']}"
    what = what[:1].upper() + what[1:]
    reasons = [f"{what} across {f['games']} games ({f['rate']:.0%} went wrong)."]
    if f.get("reference") is not None:
        reasons.append(f"For reference, strong players go wrong here about {f['reference']:.0%} of the time.")
    rk, rn = f["recent"]
    if rn:
        reasons.append(f"Still happening: it went wrong in {rk} of {rn} chances in your last few games.")
    reasons.append({"solid": "Plenty of evidence.", "moderate": "Some evidence: worth checking as more games come in.",
                    "early": "An early signal: it rests on few positions, so treat it as a guess."}[f["strength"]])
    reasons += f["notes"]
    return {"focus": f, "reasons": reasons, "ranked": ranked}


# Guidance fades as a skill holds ("numbers to leave numbers"): an exercise mode starts with its instruction and a gate
# (level 0), then asks only "what matters most here?" (1), then nothing (2). Moving up takes solving AND doing the thing
# unasked (their idea marked, two candidates drawn): fewer arrows alone never counts as having learned it.
FADE_MODES = ("threats", "cands")
FADE_N, FADE_UP, FADE_DID, FADE_DOWN = 6, 5, 4, 2  # the last 6 at a level: 5 solved (and 4 done unasked) to move up; 2 or fewer to step back


def guidance(state: dict) -> dict:
    out = {}
    for mode in FADE_MODES:
        level, win = 0, []
        for a in state["attempts"]:
            if a.get("mode") != mode or not str(a.get("ref") or "").startswith(("pz:", "mine:")) or int(a.get("guide") or 0) != level:
                continue
            win = (win + [a])[-FADE_N:]
            if len(win) < FADE_N:
                continue
            ok, did = sum(bool(x.get("ok")) for x in win), sum(bool(x.get("did")) for x in win)
            if level < 2 and ok >= FADE_UP and (level == 0 or did >= FADE_DID):
                level, win = level + 1, []
            elif level > 0 and (ok <= FADE_DOWN or did <= 1):
                level, win = level - 1, []
        out[mode] = level
    return out


def training_get(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(200, {"signed_in": False}, cors=False)
    data, state, now = _train_data(uid), _train_state(uid), time.time()
    return reply(200, {
        "signed_in": True, "id": uid, "positions": data.get("positions", []), "weaknesses": data.get("weaknesses", []),
        "skills": data.get("skills", []), "focus": data.get("focus"), "latest": data.get("latest"),
        "updated": data.get("updated"), "games": len(data.get("skills", [])),
        "attempts": state["attempts"][-500:], "saved": state["saved"], "due": due(state, data, now),
        "plan": plan(data, state, now), "transfer": transfer(data, state), "guidance": guidance(state)}, cors=False)


def training_attempt(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    ref, uci = str(body.get("ref") or ""), body.get("uci")
    if uci is not None and not re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", str(uci)):
        return reply(400, {"error": "bad attempt"}, cors=False)
    ex, facts = _exercise(uid, ref)
    if not ex:
        return reply(404, {"error": "unknown exercise"}, cors=False)
    g, loss = grade(ex.get("moves") or [], uci)
    if ref.startswith("dr:"):
        ok = bool(body.get("ok"))
    elif ref.startswith("pz:"):
        ok = loss is not None and loss <= SOLVED
    else:
        ok = loss is not None and loss <= SOLVED_MINE
    arrows = [x for x in body.get("arrows") or [] if isinstance(x, str) and re.fullmatch(r"[a-h][1-8][a-h][1-8]", x)][:40]
    circles = [x for x in body.get("circles") or [] if isinstance(x, str) and re.fullmatch(r"[a-h][1-8]", x)][:20]
    secs = body.get("secs")
    now = time.time()
    rec = {"ref": ref, "t": round(now), "uci": uci, "ok": ok, "grade": g, "loss": loss, "arrows": arrows, "circles": circles,
           "note": str(body.get("note") or "")[:500], "secs": round(secs) if isinstance(secs, (int, float)) and 0 <= secs < 86400 else None,
           "mode": str(body.get("mode") or facts.get("mode") or "")[:12], "skill": facts.get("skill"), "kind": facts.get("kind")}
    if body.get("guide") in (0, 1, 2):
        rec["guide"] = body["guide"]
    if isinstance(body.get("did"), bool):
        rec["did"] = body["did"]
    was = guidance(_train_state(uid)) if rec["mode"] in FADE_MODES else None
    state = _train_state(uid)
    before = [a for a in state["attempts"] if a["ref"] == ref]
    state["attempts"] = (state["attempts"] + [rec])[-MAX_ATTEMPTS:]
    sr = sr_update(state, ref, ok, rec["skill"] or MODE_SKILL.get(rec["mode"]), now)
    _put_json(DATA, f"data/{uid}/training/state.json", state)
    return reply(200, {"ok": ok, "grade": g, "loss": loss, "earlier": before[-5:], "review": sr,
                       "guidance": guidance(state), "guidance_was": was}, cors=False)


def training_save(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    ref = str(body.get("ref") or "")
    if not _exercise(uid, ref)[0]:
        return reply(404, {"error": "unknown exercise"}, cors=False)
    state = _train_state(uid)
    if body.get("on", True):
        state["saved"][ref] = {"t": round(time.time()), "from": str(body.get("from") or "")[:200]}
    else:
        state["saved"].pop(ref, None)
    _put_json(DATA, f"data/{uid}/training/state.json", state)
    return reply(200, {"saved": ref in state["saved"]}, cors=False)


# ---------------------------------------------------------------- reflections (what the player says about a game) and their reset routine
# Private, optional, and the player's own words: kept in one file under their data (so deleting the account deletes it),
# apart from anything recorded or inferred, never pooled into research and never put on a shared card.
#   GET  /api/reflections        {"items": {game: {"feelings", "note", "t"}}, "routine": [steps] | null}
#   POST /api/reflection         {"game", "feelings": [...], "note"} to save or change one; {"game", "delete": true} to remove it
#   POST /api/routine            {"steps": [...]} to set a personal reset routine; {"clear": true} to remove it
FEELINGS = ["focused", "calm", "confident", "uncertain", "rushed", "overthinking", "frustrated", "distracted", "tired", "other"]
MAX_REFLECTIONS = 2000


def _reflections(uid: str) -> dict:
    d = _get_json(DATA, f"data/{uid}/notes/reflections.json") or {}
    d.setdefault("items", {})
    d.setdefault("routine", None)
    return d


def reflections_get(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(200, {"signed_in": False}, cors=False)
    d = _reflections(uid)
    return reply(200, {"signed_in": True, "id": uid, "items": d["items"], "routine": d["routine"], "feelings": FEELINGS}, cors=False)


def reflection_set(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    gid = str(body.get("game") or "")
    if not re.fullmatch(r"[A-Za-z0-9]{8}", gid):
        return reply(400, {"error": "bad game"}, cors=False)
    d = _reflections(uid)
    if body.get("delete"):
        d["items"].pop(gid, None)
    else:
        feelings = [f for f in FEELINGS if f in (body.get("feelings") or [])]
        note = str(body.get("note") or "").strip()[:1000]
        if not feelings and not note:
            return reply(400, {"error": "nothing to save"}, cors=False)
        if gid not in d["items"] and len(d["items"]) >= MAX_REFLECTIONS:
            return reply(400, {"error": "too many reflections"}, cors=False)
        d["items"][gid] = {"feelings": feelings, "note": note, "t": round(time.time())}
    _put_json(DATA, f"data/{uid}/notes/reflections.json", d)
    return reply(200, {"ok": True, "item": d["items"].get(gid)}, cors=False)


def routine_set(event: dict) -> dict:
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    d = _reflections(uid)
    if body.get("clear"):
        d["routine"] = None
    else:
        steps = [str(x).strip()[:80] for x in (body.get("steps") or []) if isinstance(x, str) and str(x).strip()][:5]
        if not steps:
            return reply(400, {"error": "no steps"}, cors=False)
        d["routine"] = steps
    _put_json(DATA, f"data/{uid}/notes/reflections.json", d)
    return reply(200, {"ok": True, "routine": d["routine"]}, cors=False)


# ---------------------------------------------------------------- puzzle quality (anonymous counts, the owner's review)

SEEN = {"open", "answer", "reveal", "check"}
CALIBRATED = 15  # rated tries before a puzzle shows its rating as its difficulty


def puzzle_seen(event: dict) -> dict:
    """{"id", "ev": open|answer|reveal|check, "uci"}: one anonymous daily count per published puzzle (no cookie, no
    id, no IP), to see which puzzles people abandon and which wrong answers they choose."""
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    pid, ev, uci = str(body.get("id") or ""), body.get("ev"), body.get("uci")
    if ev not in SEEN or pid not in puzzle_ids() or (uci is not None and not re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", str(uci))):
        return reply(400, {"error": "bad count"})
    key = f"puzzles/stats/{time.strftime('%Y-%m-%d', time.gmtime())}.json"
    stats = _get_json(DATA, key) or {}
    s = stats.setdefault(pid, {})
    s[ev] = s.get(ev, 0) + 1
    if ev == "answer" and uci:
        s.setdefault("ucis", {})[uci] = s.get("ucis", {}).get(uci, 0) + 1
        if pid in puzzle_set() and judge(puzzle_set()[pid], uci):
            s["answer_ok"] = s.get("answer_ok", 0) + 1
    if ev == "check" and body.get("ok") is True:
        s["check_ok"] = s.get("check_ok", 0) + 1
    _put_json(DATA, key, stats)
    return reply(204, {})


_status_cache: dict = {"t": 0.0, "body": {}}


def puzzle_status(event: dict) -> dict:
    """Public: the puzzles withdrawn after review, and each puzzle's rating once enough people have tried it (its
    measured difficulty; none is shown before that)."""
    if time.time() - _status_cache["t"] > 300:
        review = _get_json(DATA, "puzzles/review.json") or {}
        ratings = {}
        for o in _list(DATA, "puzzles/ratings/"):
            pid = o["Key"].rsplit("/", 1)[1][:-5]
            r = _get_json(DATA, o["Key"]) or {}
            if r.get("n", 0) >= CALIBRATED:
                ratings[pid] = [round(r["r"]), r["n"]]
        _status_cache.update(t=time.time(), body={"withdrawn": sorted(k for k, v in review.items() if v.get("verdict") == "withdraw"),
                                                  "ratings": ratings})
    return reply(200, _status_cache["body"])


def puzzle_review(event: dict) -> dict:
    """The owner's verdict on a puzzle after reading its reports: ok (keep), withdraw (hide it), or restore."""
    if not OWNER or signed_in(event) != OWNER:
        return reply(404, {"error": "not found"})
    try:
        body = json.loads(_body(event) or "{}")
    except ValueError:
        body = {}
    pid, verdict = str(body.get("id") or ""), body.get("verdict")
    if pid not in puzzle_ids() or verdict not in ("ok", "withdraw", "restore"):
        return reply(400, {"error": "bad verdict"})
    review = _get_json(DATA, "puzzles/review.json") or {}
    review[pid] = {"verdict": verdict, "note": str(body.get("note") or "")[:500], "t": time.time()}
    _put_json(DATA, "puzzles/review.json", review)
    _status_cache["t"] = 0.0
    return reply(200, {"ok": True})


def quality(days: int = 30) -> dict:
    """Per published puzzle, from the last `days` days of anonymous counts, the rated tries, the reports and the
    owner's verdicts: what the admin page shows to keep the set honest."""
    per: dict[str, dict] = {}
    for i in range(days):
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400 * i))
        for pid, s in (_get_json(DATA, f"puzzles/stats/{day}.json") or {}).items():
            q = per.setdefault(pid, {"open": 0, "answer": 0, "reveal": 0, "check": 0, "ucis": {}})
            for k in SEEN | {"answer_ok", "check_ok"}:
                q[k] = q.get(k, 0) + s.get(k, 0)
            for u, n in (s.get("ucis") or {}).items():
                q["ucis"][u] = q["ucis"].get(u, 0) + n
    return per


# ---------------------------------------------------------------- routes


def _list(bucket: str, prefix: str, limit: int = 2000) -> list[dict]:
    out = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        out += page.get("Contents", [])
        if len(out) >= limit:
            break
    return out


EVENTS = {"home", "sample_open", "sample_story", "sample_review", "sample_end", "get_started", "start_page",
          "store_click", "profile_view", "practice_open", "practice_reveal", "daily_puzzle",
          # past the setup page: the extension seen on it, a player's own story opened and read to the end
          "ext_installed", "story_open", "story_end",
          # where a home-page visit came from, in broad buckets only (never the address itself)
          "src_direct", "src_search", "src_lichess", "src_reddit", "src_youtube", "src_social", "src_other"}


def count_event(event: dict) -> dict:
    """An anonymous page event ('sample_open'): one daily counter per name, kept in the data bucket.
    No cookie, no user id, no IP, no page content: just how many times each step happened that day,
    to see where people stop between the home page and their first review."""
    name = _body(event)[:40].strip()
    if name not in EVENTS:
        return reply(400, {"error": "unknown event"})
    key = f"events/{time.strftime('%Y-%m-%d', time.gmtime())}.json"
    counts = _get_json(DATA, key) or {}
    counts[name] = counts.get(name, 0) + 1  # (a rare lost count under load is fine for this)
    _put_json(DATA, key, counts)
    return reply(204, {})


def funnel(days: int = 14) -> list[tuple[str, dict]]:
    """[(day, counts)] for the last `days` days, newest first: the page events plus, from what's
    stored, sign-ups and finished reviews that day."""
    out = []
    for i in range(days):
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400 * i))
        out.append((day, _get_json(DATA, f"events/{day}.json") or {}))
    return out


def admin(event: dict) -> dict:
    """Everything at a glance, for the owner only (anyone else gets 'not found'): players, every
    game submitted and its review, the 'doesn't make sense' reports, and the queues and servers."""
    import html as H

    if not OWNER or signed_in(event) != OWNER:
        return reply(404, {"error": "not found"})
    esc = lambda x: H.escape(str(x if x is not None else ""))  # noqa: E731
    when = lambda t: time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)) if t else ""  # noqa: E731
    day = time.strftime("%Y-%m-%d", time.gmtime())

    users = []
    for o in _list(DATA, "users/"):
        u = _get_json(DATA, o["Key"]) or {}
        users.append(u)
    games = []
    for o in _list(SITE, "status/"):
        parts = o["Key"].split("/")
        if len(parts) != 3 or not parts[2].endswith(".json"):
            continue
        st = _get_json(SITE, o["Key"]) or {}
        st.setdefault("user", parts[1])
        st.setdefault("game_id", parts[2][:-5])
        st["_t"] = st.get("updated") or st.get("finished_at") or st.get("queued_at") or o["LastModified"].timestamp()
        games.append(st)
    games.sort(key=lambda g: -g["_t"])
    reports = []
    for o in sorted(_list(DATA, "feedback/"), key=lambda o: o["LastModified"], reverse=True)[:40]:
        reports.append(_get_json(DATA, o["Key"]) or {})

    per = {}
    for g in games:
        p = per.setdefault(g["user"], {"games": 0, "done": 0, "failed": 0, "last": 0})
        p["games"] += 1
        p["done"] += g.get("state") == "done"
        p["failed"] += g.get("state") == "error"
        p["last"] = max(p["last"], g["_t"])
    rows_u = "".join(
        f"<tr><td><a href='/u/{esc(u.get('id'))}/'>{esc(u.get('name') or u.get('id'))}</a></td>"
        f"<td>{when(u.get('created'))}</td><td>{per.get(u.get('id'), {}).get('games', 0)}</td>"
        f"<td>{per.get(u.get('id'), {}).get('done', 0)}</td><td class='bad'>{per.get(u.get('id'), {}).get('failed', 0) or ''}</td>"
        f"<td>{(_get_json(DATA, f'usage/{u.get(chr(105) + chr(100))}.json') or {}).get(day, 0)}</td>"
        f"<td>{when(per.get(u.get('id'), {}).get('last'))}</td></tr>"
        for u in sorted(users, key=lambda u: -per.get(u.get("id"), {}).get("last", 0)))
    rows_g = "".join(
        f"<tr class='{esc(g.get('state'))}'><td>{when(g['_t'])}</td><td>{esc(g['user'])}</td>"
        f"<td><a href='https://lichess.org/{esc(g['game_id'])}' target='_blank' rel='noopener'>{esc(g['game_id'])}</a></td>"
        f"<td>{esc((g.get('facts') or {}).get('opp'))}</td><td>{esc((g.get('facts') or {}).get('result'))}</td>"
        f"<td>{esc(g.get('state'))}{(' · ' + esc(g.get('stage'))) if g.get('state') == 'running' and g.get('stage') else ''}</td>"
        f"<td>" + (f"<a href='/u/{esc(g['user'])}/games/{esc(g['game_id'])}/story'>story</a> · "
                   f"<a href='/u/{esc(g['user'])}/games/{esc(g['game_id'])}/'>review</a>" if g.get('state') == 'done' else "") +
        f"</td><td class='err'>{esc((g.get('error') or '')[:140]) if g.get('state') == 'error' else ''}</td></tr>"
        for g in games[:500])
    rows_f = "".join(
        f"<tr><td>{when(r.get('at'))}</td><td>{esc(r.get('by'))}</td>"
        + (f"<td>{esc(r.get('page')) or 'site'}</td>" if r.get("kind") == "general" else
           f"<td><a href='/u/{esc(r.get('owner'))}/games/{esc(r.get('game_id'))}/story'>{esc(r.get('owner'))}/{esc(r.get('game_id'))}</a></td>")
        + f"<td>{esc((r.get('card') or {}).get('title'))}</td><td>{esc(r.get('reason'))}</td><td>{esc(r.get('comment'))}</td></tr>"
        for r in reports) or "<tr><td colspan='6'>No reports yet.</td></tr>"

    def depth(q: str) -> str:
        if not q:
            return "-"
        a = sqs.get_queue_attributes(QueueUrl=q, AttributeNames=[
            "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
        return f"{a['ApproximateNumberOfMessages']} waiting, {a['ApproximateNumberOfMessagesNotVisible']} being reviewed"

    def servers(group: str) -> str:
        if not group:
            return "-"
        g = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[group])["AutoScalingGroups"][0]
        return f"{len(g['Instances'])} running (wanted {g['DesiredCapacity']}, at most {g['MaxSize']})"

    done = sum(g.get("state") == "done" for g in games)
    failed = sum(g.get("state") == "error" for g in games)
    # The way in, day by day: anonymous page events, then sign-ups and first finished reviews (the
    # number that matters: a player who got their own review back).
    first_done = {}
    for g in games:
        if g.get("state") == "done":
            first_done[g["user"]] = min(first_done.get(g["user"], g["_t"]), g["_t"])
    ymd = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))  # noqa: E731
    # Coming back: of the players whose first review is at least 7 (30) days old, how many had another
    # review 7 (30) or more days later; and how many have more than one review at all.
    done_t = {}
    for g in games:
        if g.get("state") == "done":
            done_t.setdefault(g["user"], []).append(g["_t"])
    now = time.time()

    def back(days: int) -> str:
        old = [ts for ts in done_t.values() if now - min(ts) >= days * 86400]
        came = sum(1 for ts in old if max(ts) - min(ts) >= days * 86400)
        return f"{came} of {len(old)}" if old else "-"

    repeat = sum(1 for ts in done_t.values() if len(ts) > 1)
    said = {}
    for r in reports:
        if r.get("kind") != "general":
            said[r.get("reason")] = said.get(r.get("reason"), 0) + 1
    said_txt = " · ".join(f"{k}: {v}" for k, v in sorted(said.items(), key=lambda x: -x[1])) or "none yet"
    cols = ["home", "sample_open", "sample_story", "sample_review", "sample_end", "get_started", "start_page", "store_click", "ext_installed"]
    srcs = ["search", "lichess", "reddit", "youtube", "social", "other", "direct"]
    rows_e = "".join(
        f"<tr><td>{d}</td>" + "".join(f"<td>{c.get(k, '') or ''}</td>" for k in cols)
        + f"<td>{sum(1 for u in users if u.get('created') and ymd(u['created']) == d) or ''}</td>"
        + f"<td><b>{sum(1 for t in first_done.values() if ymd(t) == d) or ''}</b></td><td>{c.get('profile_view', '') or ''}</td>"
        + f"<td>{c.get('story_open', '') or ''}</td><td>{c.get('story_end', '') or ''}</td><td>{c.get('daily_puzzle', '') or ''}</td>"
        + f"<td>{' · '.join(f'{k} {c[chr(115) + chr(114) + chr(99) + chr(95) + k]}' for k in srcs if c.get('src_' + k))}</td></tr>"
        for d, c in funnel())
    pz_rows = puzzle_quality_rows(esc)
    page = f"""<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Admin · Thought Coach</title>
<link rel="icon" href="/favicon.png"><link rel="stylesheet" href="/site.css"><style>
main {{ max-width:1500px; }} h2 {{ margin:28px 0 8px; }} .k {{ display:flex; gap:12px; flex-wrap:wrap; }}
.k div {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:10px 14px; }}
.k b {{ display:block; font-size:22px; }} .k span {{ color:var(--fg2); font-size:13px; }}
table {{ width:100%; border-collapse:collapse; font-size:13.5px; }} th, td {{ text-align:left; padding:6px 8px;
  border-bottom:1px solid var(--line); vertical-align:top; }} th {{ color:var(--muted); font-weight:600; }}
.scroll {{ overflow-x:auto; }} tr.error td {{ background:#e0313114; }} tr.running td, tr.queued td {{ background:#3987e514; }}
.bad, .err {{ color:#ff8787; }} .err {{ font-family:ui-monospace, Consolas, monospace; font-size:12px; }}
</style></head><body><main>
<nav class="top"><p class="brand"><a href="/"><span class="mark"></span>Thought Coach</a></p><span class="sp"></span>
<a class="link" href="/u/{esc(OWNER)}/">Your games</a></nav>
<h1>Admin</h1><p class="muted">Only you can see this page. Times are UTC.</p>
<div class="k"><div><b>{len(users)}</b><span>players</span></div><div><b>{len(games)}</b><span>games submitted</span></div>
<div><b>{done}</b><span>reviewed</span></div><div><b class="bad">{failed}</b><span>failed</span></div>
<div><b>{len(reports)}</b><span>reports</span></div></div>
<h2>Right now</h2><p>Fresh games: {depth(QUEUE)} · Backlog: {depth(BACKFILL)}<br>
Warm server: {servers(GROUP)} · Spot servers: {servers(BURST)}</p>
<h2>The way in, last 14 days</h2><p class="muted">Anonymous page counts (no cookies or ids), then sign-ups and
first finished reviews from the stored accounts. A first finished review is the number that matters.</p>
<div class="scroll"><table><tr><th>Day</th><th>Home</th><th>Sample opened</th><th>Sample story</th><th>Sample review</th>
<th>Sample to the end</th><th>Get started</th><th>Setup page</th><th>Store click</th><th>Extension seen</th><th>Sign-ups</th><th>First review</th>
<th>Own home page</th><th>Own story opened</th><th>Story finished</th><th>Daily puzzle</th><th>Where home visits came from</th></tr>{rows_e}</table></div>
<p>Players with a finished review: {len(done_t)} · more than one review: {repeat} · back after 7 days: {back(7)} ·
back after 30 days: {back(30)}</p>
<p>What players said about story cards (latest 40; claims to check, not ground truth): {esc(said_txt)}</p>
<h2>Players</h2><div class="scroll"><table><tr><th>Player</th><th>Joined</th><th>Games</th><th>Reviewed</th><th>Failed</th>
<th>Reviews today</th><th>Last activity</th></tr>{rows_u}</table></div>
<h2>"Doesn't make sense?" reports</h2><div class="scroll"><table><tr><th>When</th><th>From</th><th>Game</th><th>Card</th>
<th>Reason</th><th>Comment</th></tr>{rows_f}</table></div>
<h2>Puzzle quality, last 30 days</h2><p class="muted">Anonymous counts (opened, answered, shown the answer) and
rated tries by signed-in players. "Left" is opened but never answered or shown. A report is a claim to check, not proof
the answer is wrong: read the position, then keep it or withdraw it (withdrawn puzzles disappear from the page).</p>
{pz_rows}
<h2>Games, newest first</h2><div class="scroll"><table><tr><th>Updated</th><th>Player</th><th>Game</th><th>Opponent</th>
<th>Result</th><th>State</th><th>Open</th><th>Error</th></tr>{rows_g}</table></div>
</main></body></html>"""
    return {"statusCode": 200, "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                                           "X-Robots-Tag": "noindex"}, "body": page}


def puzzle_quality_rows(esc) -> str:
    """The admin page's puzzle table: completion, abandonment, the wrong answers people choose, measured difficulty,
    reports and the owner's verdicts, plus totals by kind and how often reports were upheld."""
    data = _site_json(PUZZLE_SET)
    items = [(p, "puzzle") for p in data.get("puzzles") or []] + [(d, d.get("kind") or "drill") for d in data.get("drills") or []]
    q = quality()
    review = _get_json(DATA, "puzzles/review.json") or {}
    reports: dict[str, list] = {}
    for o in _list(DATA, "feedback/"):
        if "/puzzle-" in o["Key"]:
            r = _get_json(DATA, o["Key"]) or {}
            reports.setdefault(r.get("id"), []).append(r)
    rated = {o["Key"].rsplit("/", 1)[1][:-5]: _get_json(DATA, o["Key"]) or {} for o in _list(DATA, "puzzles/ratings/")}
    rows, kinds = [], {}
    for x, kind in items:
        pid = x.get("id")
        c = q.get(pid, {})
        opened, answered = c.get("open", 0), c.get("answer", 0) + c.get("check", 0)
        left = max(0, opened - answered - c.get("reveal", 0))
        ok = c.get("answer_ok", 0) + c.get("check_ok", 0)
        k = kinds.setdefault(kind, [0, 0, 0])
        k[0], k[1], k[2] = k[0] + opened, k[1] + answered, k[2] + ok
        r = rated.get(pid, {})
        sans = {m["uci"]: m["san"] for m in x.get("moves") or []}
        wrong = sorted(((n, u) for u, n in (c.get("ucis") or {}).items() if not (kind == "puzzle" and judge(x, u))), reverse=True)[:3]
        reps = reports.get(pid, [])
        said = {}
        for rp in reps:
            said[rp.get("reason")] = said.get(rp.get("reason"), 0) + 1
        v = review.get(pid, {})
        buttons = "".join(f"<button type='button' class='btn' data-pz='{esc(pid)}' data-v='{a}'>{t}</button>"
                          for a, t in (("ok", "Keep"), ("withdraw", "Withdraw"), ("restore", "Restore")) if a != v.get("verdict"))
        rows.append((len(reps) + (left / opened if opened else 0), f"<tr><td>{esc(pid)}<br><small>{esc(kind)}</small></td>"
                     f"<td>{opened}</td><td>{answered}{f' · {ok} right' if answered else ''}</td>"
                     f"<td>{f'{left / opened:.0%}' if opened else ''}</td>"
                     f"<td>{esc(', '.join(f'{sans.get(u, u)} ×{n}' for n, u in wrong))}</td>"
                     f"<td>{(str(round(r['r'])) + (' (measured)' if r.get('n', 0) >= CALIBRATED else ' (too few tries)') + ' · ' + str(r.get('solved', 0)) + ' of ' + str(r.get('n', 0)) + ' solved') if r.get('n') else ''}</td>"
                     f"<td>{esc(' · '.join(f'{k2}: {n}' for k2, n in said.items()))}</td>"
                     f"<td>{esc(v.get('verdict') or '')}<br>{buttons}</td></tr>"))
    rows.sort(key=lambda t: -t[0])
    checked = [pid for pid in reports if pid in review]
    upheld = sum(1 for pid in checked if review[pid].get("verdict") == "withdraw")
    by_kind = " · ".join(f"{k}: {a} opened, {b} answered, {c} right" for k, (a, b, c) in kinds.items())
    return (f"<p>{esc(by_kind)}</p><p>Reported puzzles you've reviewed: {len(checked)} · withdrawn after review: {upheld}"
            f"{f' ({upheld / len(checked):.0%} of reports upheld)' if checked else ''}.</p>"
            "<div class='scroll'><table><tr><th>Puzzle</th><th>Opened</th><th>Answered</th><th>Left</th><th>Common wrong answers</th>"
            "<th>Difficulty (rating)</th><th>Reports</th><th>Your verdict</th></tr>"
            + "".join(r for _, r in rows[:150]) + "</table></div>"
            "<script>document.querySelectorAll('[data-pz]').forEach(b=>b.onclick=()=>fetch('/api/admin/puzzle',{method:'POST',"
            "headers:{'Content-Type':'application/json'},body:JSON.stringify({id:b.dataset.pz,verdict:b.dataset.v})})"
            ".then(r=>{b.textContent=r.ok?'Saved':'Failed';b.disabled=true}))</script>")


def watchdog() -> dict:
    """Every few minutes (a schedule): reviews waiting with no worker running get one. A worker that
    stops mid-review (a spot server taken back, a crash) leaves its game to come back to the queue
    later, when nothing else would wake a server for it."""
    waiting = 0
    for q in (QUEUE, BACKFILL):
        if q:
            a = sqs.get_queue_attributes(QueueUrl=q, AttributeNames=["ApproximateNumberOfMessages"])["Attributes"]
            waiting += int(a["ApproximateNumberOfMessages"])
    if not waiting:
        return {"waiting": 0}
    boot = wake_worker()
    try:
        grow_burst()
    except Exception:  # noqa: BLE001
        pass
    return {"waiting": waiting, "woke": boot > 0}


def handler(event: dict, context) -> dict:
    if event.get("tc") == "watchdog":  # the schedule, not a web request
        return watchdog()
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    if method == "OPTIONS":
        return reply(204, {})
    if path == "/health":
        return reply(200, {"ok": True, "app": "thoughtcoach"})
    if method == "GET":
        if path == "/api/login":
            return login(event)
        if path == "/api/callback":
            return callback(event)
        if path == "/api/admin":
            return admin(event)
        if path == "/api/me":
            return me(event)
        if path == "/api/logout":
            return logout(event)
        if path == "/api/sharing":
            return sharing(event)
        if path == "/api/puzzles/me":
            return puzzles_me(event)
        if path == "/api/puzzles/status":
            return puzzle_status(event)
        if path == "/api/training":
            return training_get(event)
        if path == "/api/reflections":
            return reflections_get(event)
        m = re.fullmatch(r"/api/puzzles/voice/([A-Za-z0-9-]{8,40})", path)
        if m:
            return puzzle_voice_result(event, m.group(1))
        if PAGE.match(path):
            return serve_page(event, path)
        m = re.fullmatch(r"/api/u/([a-z0-9_-]{2,30})/active", path)
        if m:
            mine = active(m.group(1)) if may_view(event, m.group(1), None)[0] else []
            return reply(200, {"active": mine, "queue": queue_info() if mine else {}})
        m = re.fullmatch(r"/api/u/([a-z0-9_-]{2,30})/games/([A-Za-z0-9]{8})", path)
        if m:
            s = status(m.group(1), m.group(2))
            if not s:
                return reply(404, {"error": "unknown game"})
            if not may_view(event, m.group(1), m.group(2))[0]:  # the extension only needs to know when it's done
                s = {k: s[k] for k in ("game_id", "state", "error", "story", "dashboard", "updated") if k in s}
            return reply(200, s)
        m = re.fullmatch(r"/api/games/([A-Za-z0-9]{8})", path)  # extensions before 0.8 (the owner's games)
        if m and OWNER:
            s = status(OWNER, m.group(1))
            return reply(200, s) if s else reply(404, {"error": "unknown game"})
        return reply(404, {"error": "not found"})
    if method != "POST":
        return reply(405, {"error": "method not allowed"})
    if path == "/api/account/delete":
        return delete_account(event)
    if path == "/api/feedback":
        return feedback(event)
    if path == "/api/event":
        return count_event(event)
    if path == "/api/benchmark":
        return set_benchmark(event)
    if path == "/api/puzzle-sharing":
        return set_puzzle_sharing(event)
    if path == "/api/sharing":
        return set_sharing(event)
    if path == "/api/share":
        return new_share(event)
    if path == "/api/share/revoke":
        return revoke_share(event)
    if path == "/api/training/attempt":
        return training_attempt(event)
    if path == "/api/reflection":
        return reflection_set(event)
    if path == "/api/routine":
        return routine_set(event)
    if path == "/api/training/save":
        return training_save(event)
    if path == "/api/puzzles/seen":
        return puzzle_seen(event)
    if path == "/api/admin/puzzle":
        return puzzle_review(event)
    if path == "/api/puzzles/attempt":
        return puzzle_attempt(event)
    if path == "/api/puzzles/voice":
        return puzzle_voice(event)
    user = uploader(event)
    if not user:
        return reply(401, {"error": "not connected: sign in at thoughtcoach.org/start to connect the extension"})
    if path == "/api/uploads":
        return signed_upload(event, user)
    m = re.fullmatch(r"/api/recordings/([A-Za-z0-9]{8})/uploaded", path)
    if m:
        return uploaded(event, user, m.group(1))
    if path == "/api/recordings":
        return accept(_body(event), user, None, checked=False)
    return reply(404, {"error": "not found"})
