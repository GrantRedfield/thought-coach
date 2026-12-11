"""Thought Coach upload API (AWS Lambda behind an HTTP API).

Sign in (lichess OAuth with PKCE: no app registration, no lichess password ever reaches us; we
only ask lichess who you are, then give the token back):
    GET  /api/login                       -> lichess sign-in page
    GET  /api/callback                    <- lichess; sets the session cookie, -> /start
    GET  /api/me                          who is signed in, with their upload key (same-site only)
    GET  /api/home                        -> the signed-in player's own page (the front page sends them here)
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
DEAD = os.environ.get("TC_DEAD_URL", "")  # reviews given up on after two tries
ALERTS = os.environ.get("TC_ALERT_TOPIC", "")  # where problems are emailed from (the owner's address is subscribed)
MAX_FEEDBACK_PER_DAY = 150  # site-wide feedback notes a day: a flood stops there instead of filling the bucket
MAX_EVENT_PER_DAY = 50000   # one page counter a day: past that it is noise, or someone inflating it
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


# Files already fetched for the request being answered (see `warm`): the admin page reads a few hundred small files,
# and one after another that took most of its time.
_WARM: dict[tuple[str, str], dict | None] = {}


def _get_json(bucket: str, key: str) -> dict | None:
    if (bucket, key) in _WARM:
        return _WARM[(bucket, key)]
    try:
        return json.loads(s3.get_object(Bucket=bucket, Key=key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return None


def warm(wanted: list[tuple[str, str]]) -> None:
    """Fetch these (bucket, key) files together, so the reads that follow are answered from memory. A file that
    can't be fetched is simply read the ordinary way later. The caller empties _WARM when its request is done."""
    from concurrent.futures import ThreadPoolExecutor

    def one(bk: tuple[str, str]):
        try:
            return bk, _get_json(*bk), True
        except Exception:  # noqa: BLE001
            return bk, None, False

    todo = [bk for bk in dict.fromkeys(wanted) if bk not in _WARM]
    if todo:
        with ThreadPoolExecutor(max_workers=32) as pool:
            for bk, value, ok in pool.map(one, todo):
                if ok:
                    _WARM[bk] = value


def _put_json(bucket: str, key: str, body: dict, **extra) -> None:
    _WARM.pop((bucket, key), None)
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
    """A new account's own page, before its first review: the next step, what comes back, and what can be tried today."""
    n = _esc(name)
    return f"""<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Welcome · Thought Coach</title>
<meta name="robots" content="noindex"><link rel="icon" type="image/svg+xml" href="/icon.svg"><link rel="icon" href="/favicon.png">
<link rel="stylesheet" href="/site.css"><style>
main {{ max-width:1100px; }} .w h1 {{ font-size:clamp(30px, 4vw, 46px); margin:18px 0 8px; }} .w .lead {{ font-size:18px; color:var(--fg2); max-width:60ch; margin:0 0 22px; }}
.next {{ border:1.5px solid var(--accent); background:var(--card); border-radius:18px; padding:20px 22px; display:grid; gap:10px; }}
.next h2 {{ margin:0; font-size:22px; text-transform:none; letter-spacing:0; }} .next p {{ margin:0; color:var(--fg2); font-size:16px; }}
.next ol {{ margin:4px 0 4px; padding-left:22px; display:grid; gap:6px; font-size:16px; }} .row {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:6px; }}
.row .btn {{ min-height:46px; display:inline-flex; align-items:center; }}
.g3 {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(min(100%, 260px), 1fr)); gap:14px; margin:22px 0 0; }}
.g3 a {{ display:grid; gap:4px; align-content:start; padding:18px 20px; border-radius:16px; border:1px solid var(--line); background:var(--card); color:var(--fg); text-decoration:none; min-height:44px; }}
.g3 a:hover {{ border-color:var(--accent); }} .g3 small {{ color:var(--muted); font-size:12.5px; font-weight:700; letter-spacing:.05em; text-transform:uppercase; }}
.g3 b {{ font-size:18px; }} .g3 span {{ color:var(--fg2); font-size:14.5px; }} .g3 i {{ font-style:normal; color:var(--accent); font-weight:700; font-size:14.5px; margin-top:6px; }}
.after {{ margin:26px 0 0; }} .after h2 {{ font-size:18px; margin:0 0 8px; text-transform:none; letter-spacing:0; }}
.after ul {{ margin:0; padding-left:20px; display:grid; gap:6px; color:var(--fg2); font-size:15.5px; }} .after b {{ color:var(--fg); }}
.foot {{ margin:26px 0 0; font-size:14px; color:var(--muted); }}
</style></head><body><main class="w">
<nav class="top"><p class="brand"><a href="/"><span class="mark"></span>Thought Coach</a></p><span class="sp"></span>
<a class="link" href="/start">Settings</a><a class="link" href="/feedback">Help</a><a class="link" href="/api/logout">Sign out</a></nav>
<h1>Welcome, {n}</h1>
<p class="lead">Your dashboard fills in from your first reviewed game. Nothing here yet, which is expected: here is the one thing to do next.</p>
<section class="next"><h2>Play one rapid game with the extension on</h2>
<ol><li>Start a <b>10+0 or slower</b> game on lichess. Blitz is too fast to record much thinking.</li>
<li><b>Draw arrows</b> for the moves you consider and for what your opponent wants, as the ideas come up. Talk if voice is on.</li>
<li>When the game ends, the review starts by itself and opens here a few minutes later. Nothing is shown during the game.</li></ol>
<p>You don't need to record every thought. A few arrows a move is plenty for a first review.</p>
<div class="row"><a class="btn primary" href="https://lichess.org/">Play on lichess</a><a class="btn" href="/start">Check my setup</a>
<a class="btn" href="/play">How to record your thinking</a></div></section>
<div class="g3">
<a href="/puzzles/#daily"><small>Try it now · no game needed</small><b>A Master Moment</b><span>A real position from a recorded master game: draw their idea and your candidates, then compare with what the master considered.</span><i>Try today's ›</i></a>
<a href="/sample/"><small>See what you'll get</small><b>A sample review</b><span>A real game with its story, the full review and the thinking behind each move.</span><i>Open the sample ›</i></a>
<a href="/questions"><small>The idea behind it</small><b>The four questions</b><span>What strong players ask themselves, and what Thought Coach looks for in your arrows and words.</span><i>Read ›</i></a>
</div>
<section class="after"><h2>What appears as you play</h2><ul>
<li><b>After 1 game:</b> its Game Story, the full review, and positions from it to practice.</li>
<li><b>After 2 games:</b> your accuracy game by game, and whether your focus is working.</li>
<li><b>After about 5 rapid games:</b> your Thinking Profile settles, and the first patterns across games appear under Discoveries.</li>
</ul></section>
<p class="foot">Your reviews are private unless you share one. <a href="/privacy">Privacy and fair play</a></p>
<script src="/me.js" defer></script></main></body></html>"""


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
    day = time.strftime("%Y-%m-%d", time.gmtime())
    if len(_list(DATA, f"feedback/{day}/", limit=MAX_FEEDBACK_PER_DAY + 1)) >= MAX_FEEDBACK_PER_DAY:
        return reply(429, {"error": "a lot of feedback has come in today: please try again tomorrow"})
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
                       "benchmark": is_master(user), "puzzles": puzzle_sharing(user), "admin": is_admin(uid), "usage": usage_on(user)}, cors=False)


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


# ---------------------------------------------------------------- which pages a signed-in player opens
# Per account and day: how many times each kind of page was opened (the page's kind only, never its content or which
# game). On by default, with a switch on the setup page; switching it off also deletes what was kept. Deleted with
# the account. Read on the admin page to see what gets used and who comes back.
PAGES = {"home", "progress", "profile", "games", "training", "discoveries", "review", "story", "puzzles", "learn", "research",
         "start", "live", "sample", "questions", "feedback", "public", "other"}
PAGE_KIND = re.compile(r"^[a-z]{2,12}(/[a-z]{2,14})?$")


def usage_on(user: dict) -> bool:
    return user.get("usage", True) is not False


def page_view(event: dict) -> dict:
    uid = signed_in(event)
    user = uid and _get_json(DATA, f"users/{uid}.json")
    if not user or not usage_on(user):
        return reply(204, {}, cors=False)
    try:
        page = str(json.loads(_body(event) or "{}").get("page", ""))[:30]
    except (ValueError, AttributeError):
        page = ""
    if not PAGE_KIND.match(page) or page.split("/")[0] not in PAGES:
        return reply(400, {"error": "unknown page"}, cors=False)
    now = time.time()
    key = f"activity/{uid}/{time.strftime('%Y-%m-%d', time.gmtime(now))}.json"
    a = _get_json(DATA, key) or {"views": {}, "first": now}
    if sum(a["views"].values()) < 2000:  # a stuck page can't fill the file
        a["views"][page] = a["views"].get(page, 0) + 1
        a["last"] = now
        _put_json(DATA, key, a)
    return reply(204, {}, cors=False)


def set_usage(event: dict) -> dict:
    """A player switching the page counts on or off ({"on": true|false}). Off deletes what was kept."""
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
    user["usage"] = on
    _put_json(DATA, f"users/{uid}.json", user)
    if not on:
        _delete_prefix(DATA, f"activity/{uid}/")
    return reply(200, {"usage": on}, cors=False)


def activity(days: int = 30) -> dict:
    """{user: {day: {"views": {page: n}, "first": t, "last": t}}} for the last `days` days."""
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400 * (days - 1)))
    out = {}
    for o in _list(DATA, "activity/", limit=20000):
        parts = o["Key"].split("/")
        if len(parts) == 3 and parts[2][:-5] >= since:
            out.setdefault(parts[1], {})[parts[2][:-5]] = _get_json(DATA, o["Key"]) or {}
    return out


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


def home(event: dict) -> dict:
    """Where the front page sends a visitor who carries a session: their own page. A session that no longer holds is
    cleared, so the front page shows instead of sending them here again."""
    uid = signed_in(event)
    if uid and _get_json(DATA, f"users/{uid}.json"):
        return redirect(f"/u/{uid}/")
    return redirect("/", [_cookie("tc_session", "", "/", 0)])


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
    for prefix in (f"recordings/{uid}/", f"data/{uid}/", f"incoming/{uid}/", f"shares/{uid}/", f"puzzles/voice/{uid}/", f"activity/{uid}/", f"access/{uid}/"):
        _delete_prefix(DATA, prefix)
    for prefix in (f"u/{uid}/", f"status/{uid}/"):
        _delete_prefix(SITE, prefix)
    return reply(200, {"deleted": True}, cors=False, cookies=[_cookie("tc_session", "", "/", 0)])


# ---------------------------------------------------------------- uploads


def richness(recording: dict) -> int:
    shapes = sum(1 for e in recording.get("events") or [] if e.get("type") == "shape_add")
    return shapes + 1000 * len(recording.get("audio") or [])


MIN_RECORDED = 6  # moves with an arrow or words behind them before a game is reviewed (thoughtcoach/progress.py)


def too_little(recording: dict) -> str | None:
    """Why this recording can't be reviewed, when that is already certain at upload: no voice, and fewer arrows and
    circles than the moves a review needs. (With voice, the review decides once it has read what was said.)"""
    if recording.get("audio"):
        return None
    n = sum(1 for e in recording.get("events") or [] if e.get("type") == "shape_add")
    if n >= MIN_RECORDED:
        return None
    drew = "No arrows were drawn" if not n else f"Only {n} arrow{'' if n == 1 else 's'} or circle{'' if n == 1 else 's'} {'was' if n == 1 else 'were'} drawn"
    return (f"{drew} and no voice was recorded, and a thinking review needs at least {MIN_RECORDED} moves with an arrow or words "
            "behind them. For this game, lichess's own computer analysis (Stockfish) will tell you as much as Thought Coach "
            "could. Next game, draw an arrow for each move you consider, yours and theirs, and turn voice on and say your "
            "thinking out loud.")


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


def is_bullet(tags: dict) -> bool:
    """Bullet or ultrabullet by lichess's own rule: start time plus 40 increments comes to under three minutes."""
    m = re.fullmatch(r"(\d+)\+(\d+)", tags.get("TimeControl") or "")
    return bool(m) and int(m.group(1)) + 40 * int(m.group(2)) < 180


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
    try:
        review_min = eta_model()["review_s"] / 60 if eta_model().get("fresh", 0) >= ETA_MIN else REVIEW_MIN
    except Exception:  # noqa: BLE001
        review_min = REVIEW_MIN
    eta = max(1, round(review_min * (1 + waiting / servers)))
    out = {"waiting": waiting, "reviewing": reviewing, "servers": servers, "eta_min": eta, "busy": eta >= LONG_WAIT_MIN}
    if out["busy"] and DONATE_URL:
        out["donate"] = DONATE_URL
    return out


BOOT_WARM_S, BOOT_COLD_S = 60, 160  # starting the stopped server from the warm pool / building a new one

# ---------------------------------------------------------------- how long a review will take
# Each step's time is a fixed part plus a rate times the size that drives it (plies for the engine, the game's length
# for transcribing, spoken segments for tagging, arrows for the comparison, moves for the first strike). The rates
# start from measurements and are then re-fitted from how long real reviews took (timings/, written by the worker:
# numbers only, no player or game), so the estimate follows the servers as they change.
ETA_DEFAULT = {"game": 1.0, "engine0": 0.0, "engine_k": 0.21, "voice0": 2.0, "voice_k": 0.055, "said_k": 0.2, "tag0": 10.0, "tag_k": 0.45,
               "thinking": 1.0, "report0": 2.0, "report_m": 0.11, "report_s": 0.18, "strike0": 1.3, "strike_k": 0.13, "story": 4.0,
               "boot_warm": 115.0, "boot_cold": 185.0, "review_s": 200.0, "n": 0, "fresh": 0,
               # The voice rates were first measured on a computer voice reading real transcripts (clean, evenly paced).
               # A person at a board mumbles, trails off and talks over the mouse: until enough real voiced reviews have
               # been timed, the two voice steps are padded, so the countdown ends early rather than late.
               "voice_pad": 1.3, "real_voiced": 0}
PAD_MAX = 2.0  # the most a voice step's margin can be
VOICE_PAD, VOICE_PAD_FITTED, REAL_VOICED_MIN = 1.3, 1.1, 5  # the margin before / after REAL_VOICED_MIN real voiced reviews
ETA_RANGE = {"engine_k": (0.05, 6), "voice_k": (0.01, 0.6), "said_k": (0.02, 1.5), "tag_k": (0.05, 3),
             "strike_k": (0.03, 1), "game": (0.5, 30), "story": (0.5, 60), "boot_warm": (20, 300), "boot_cold": (60, 600), "review_s": (60, 1800)}
ETA_MIN = 3  # reviews needed before a rate is taken from them
_eta_cache = {"at": 0.0, "model": None}


def _median(v: list[float]) -> float | None:
    v = sorted(v)
    return None if not v else v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2


def _fit3(rows: list[tuple[float, float, float]]) -> tuple[float, float, float] | None:
    """Least squares for t = a + b*x + c*y (the comparison step: moves and spoken segments). None if it can't be solved
    or gives a rate below zero (too few or too alike games): the caller keeps what it had."""
    n = len(rows)
    sx = sum(r[0] for r in rows); sy = sum(r[1] for r in rows); st = sum(r[2] for r in rows)
    sxx = sum(r[0] ** 2 for r in rows); syy = sum(r[1] ** 2 for r in rows); sxy = sum(r[0] * r[1] for r in rows)
    sxt = sum(r[0] * r[2] for r in rows); syt = sum(r[1] * r[2] for r in rows)
    A = [[n, sx, sy, st], [sx, sxx, sxy, sxt], [sy, sxy, syy, syt]]
    for i in range(3):
        piv = max(range(i, 3), key=lambda k: abs(A[k][i]))
        if abs(A[piv][i]) < 1e-9:
            return None
        A[i], A[piv] = A[piv], A[i]
        for k in range(3):
            if k != i:
                f = A[k][i] / A[i][i]
                A[k] = [a - f * b for a, b in zip(A[k], A[i])]
    a, b, c = (A[i][3] / A[i][i] for i in range(3))
    return (a, b, c) if b >= 0 and c >= 0 and -5 <= a <= 30 else None


def fit_eta(records: list[dict]) -> dict:
    """The model from real reviews: each rate is the typical (median) seconds per unit, so one odd review can't move it."""
    m = dict(ETA_DEFAULT)
    fresh = [r for r in records if not r.get("rereview")]

    def rate(key: str, rows: list[dict], stage: str, size, fixed: float = 0.0) -> None:
        v = []
        for r in rows:
            t, n = (r.get("stage_s") or {}).get(stage), size(r)
            if t is not None and n and t > 1:  # a step served from a saved result takes no time: not a measurement
                v.append(max(0.0, t - fixed) / n)
        if len(v) >= ETA_MIN:
            lo, hi = ETA_RANGE[key]
            m[key] = round(min(hi, max(lo, _median(v))), 4)

    def typical(key: str, v: list[float]) -> None:
        v = [x for x in v if x is not None]
        if len(v) >= ETA_MIN:
            lo, hi = ETA_RANGE[key]
            m[key] = round(min(hi, max(lo, _median(v))), 1)

    rate("engine_k", records, "engine", lambda r: r.get("plies"), m["engine0"])  # a re-review that ran the engine again counts too
    rate("voice_k", fresh, "voice", lambda r: r.get("game_s") if r.get("voice") else None, m["voice0"])
    rate("tag_k", fresh, "tagging", lambda r: r.get("said"), m["tag0"])
    def line(k0: str, k1: str, stage: str, size) -> None:
        """A fixed part and a rate together (least squares), once there are enough reviews with that step: a short game
        shows the fixed part and a long one the rate, which one rate through zero can't do."""
        pts = [(float(size(r)), (r.get("stage_s") or {}).get(stage)) for r in voiced if size(r)]
        pts = [(x, t) for x, t in pts if t is not None and t > 1]
        n = len(pts)
        if n < 5:
            return
        mx, mt = sum(x for x, _ in pts) / n, sum(t for _, t in pts) / n
        den = sum((x - mx) ** 2 for x, _ in pts)
        if den <= 0:
            return
        k = sum((x - mx) * (t - mt) for x, t in pts) / den
        c = mt - k * mx
        lo, hi = ETA_RANGE[k1]
        if lo <= k <= hi and -10 <= c <= 60:
            m[k0], m[k1] = round(max(0.0, c), 2), round(k, 4)

    # real voices only, once there are enough of them; the computer-voice test reviews until then
    real = [r for r in fresh if r.get("voice") and not r.get("synthetic") and ((r.get("stage_s") or {}).get("voice") or 0) > 1]
    voiced = real if len(real) >= REAL_VOICED_MIN else fresh
    m["real_voiced"], m["voice_pad"] = len(real), VOICE_PAD_FITTED if len(real) >= REAL_VOICED_MIN else VOICE_PAD
    line("voice0", "voice_k", "voice", lambda r: r.get("game_s") if r.get("voice") else None)
    line("tag0", "tag_k", "tagging", lambda r: r.get("said"))
    # The margin on each voice step, from how far real reviews ran past the fitted line: the step is planned at the
    # time four reviews in five finish within, not the typical one. (Planned at the typical time, half of all reviews
    # ran over, and the waiting page's countdown stood still until the step ended.)
    if len(real) >= REAL_VOICED_MIN:
        def margin(stage: str, k0: str, k1: str, size) -> float | None:
            v = sorted(r["stage_s"][stage] / (m[k0] + size(r) * m[k1]) for r in real
                       if size(r) and ((r.get("stage_s") or {}).get(stage) or 0) > 1 and m[k0] + size(r) * m[k1] > 0)
            return round(min(PAD_MAX, max(VOICE_PAD_FITTED, v[min(len(v) - 1, int(0.8 * len(v)))])), 2) if len(v) >= REAL_VOICED_MIN else None
        m["voice_pad"] = margin("voice", "voice0", "voice_k", lambda r: r.get("game_s")) or m["voice_pad"]
        m["tag_pad"] = margin("tagging", "tag0", "tag_k", lambda r: r.get("said") if r.get("game_s") else None) or m["voice_pad"]
    rep = [(float(r.get("my_moves") or 0), float(r.get("said") or 0), (r.get("stage_s") or {}).get("report")) for r in records]
    rep = [r for r in rep if r[2] is not None and r[0]]
    got = _fit3(rep) if len(rep) >= 8 else None
    if got:
        m["report0"], m["report_m"], m["report_s"] = round(max(0.0, got[0]), 2), round(min(1.5, got[1]), 4), round(min(1.5, got[2]), 4)
    rate("strike_k", records, "strike", lambda r: r.get("my_moves"), m["strike0"])
    said = [r["said"] / r["game_s"] for r in fresh if r.get("said") and r.get("game_s")]
    if len(said) >= ETA_MIN:
        m["said_k"] = round(min(ETA_RANGE["said_k"][1], max(ETA_RANGE["said_k"][0], _median(said))), 4)
    typical("game", [(r.get("stage_s") or {}).get("game") for r in records])
    typical("story", [(r.get("stage_s") or {}).get("story") for r in records])
    typical("boot_warm", [r.get("wait_s") for r in fresh if r.get("boot") == "warm"])
    typical("boot_cold", [r.get("wait_s") for r in fresh if r.get("boot") == "cold"])
    # how long a whole review takes, for the wait behind other games: real players' reviews only (test runs are
    # mostly short games without voice, and would promise a shorter queue than players will get)
    typical("review_s", [r.get("total_s") for r in fresh if not r.get("synthetic")])
    m["n"], m["fresh"] = len(records), len(fresh)
    return m


def timings(limit: int = 80) -> list[dict]:
    """The latest reviews' step times (newest last)."""
    keys = sorted(o["Key"] for o in _list(DATA, "timings/", limit=5000) if o["Key"].endswith(".json") and o["Key"].count("/") == 2)
    return [r for r in (_get_json(DATA, k) for k in keys[-limit:]) if r]


def eta_model(now: float | None = None) -> dict:
    """The fitted model: kept in memory for five minutes and in the bucket for an hour, so a page asking costs one read."""
    now = now or time.time()
    if _eta_cache["model"] and now - _eta_cache["at"] < 300:
        return _eta_cache["model"]
    saved = _get_json(DATA, "timings/model.json")
    if not saved or now - saved.get("fitted_at", 0) > 3600:
        try:
            saved = {**fit_eta(timings()), "fitted_at": now}
            _put_json(DATA, "timings/model.json", saved)
        except Exception:  # noqa: BLE001 - an estimate must never stop a review being shown
            saved = saved or dict(ETA_DEFAULT)
    _eta_cache.update(at=now, model={**ETA_DEFAULT, **saved})
    return _eta_cache["model"]


def review_plan(st: dict, m: dict) -> dict:
    """Expected seconds for each step of this review, from what is known about it so far (more is known as it runs)."""
    found, size, eng = st.get("found") or {}, st.get("size") or {}, st.get("engine") or [0, 0]
    mv = st.get("moves")
    n_mv = len(mv) if isinstance(mv, list) else 0  # the player's analysed moves so far
    plies = ((eng[1] if eng and (eng[1] or 0) > 1 else None) or found.get("plies") or size.get("plies")
             or (mv if isinstance(mv, int) else 0) or 2 * n_mv or 80)
    mine = n_mv if st.get("stage") not in (None, "game", "engine") and n_mv else plies / 2
    voiced = bool(size.get("voice") or (found.get("audio_chunks") or 0) > 0 or (found.get("said") or 0) > 0)
    game_s = size.get("game_s") or mine * 25
    # how much was said isn't known until the audio is read: until then, this player's own usual rate (from their
    # earlier reviews) if there is one, else everyone's
    said = found.get("said") or game_s * (size.get("said_k") or m["said_k"])
    pad = m.get("voice_pad", VOICE_PAD)  # a margin on the voice steps (see ETA_DEFAULT)
    out = {"boot": float(st.get("boot_s") or 0), "game": m["game"], "engine": m["engine0"] + plies * m["engine_k"],
           "voice": (m["voice0"] + game_s * m["voice_k"]) * pad if voiced else 0.0,
           "tagging": (m["tag0"] + said * m["tag_k"]) * m.get("tag_pad", pad) if voiced else 0.0,
           "thinking": m["thinking"], "report": m["report0"] + mine * m["report_m"] + (said * m["report_s"] if voiced else 0), "strike": m["strike0"] + mine * m["strike_k"],
           "story": m["story"]}
    return {k: round(v, 1) for k, v in out.items()}


# While the review servers are being updated (a release parks them for a few minutes) or looked after, players who are
# waiting are told so. The release script writes maintenance.json ({"until": time, "message": text}) and removes it;
# deploy/worker/maintenance.sh does the same by hand for anything longer.
MAINTENANCE_TEXT = "The review servers are being updated right now."
_maint_cache = {"at": 0.0, "v": None}


def maintenance(now: float | None = None) -> dict | None:
    """{"until", "message", "left_s"} while a maintenance notice is in force, else None (read at most every 20 s)."""
    now = now or time.time()
    if now - _maint_cache["at"] > 20:
        _maint_cache.update(at=now, v=_get_json(DATA, "maintenance.json"))
    m = _maint_cache["v"]
    if not m or not isinstance(m.get("until"), (int, float)) or m["until"] <= now:
        return None
    return {"until": m["until"], "message": str(m.get("message") or MAINTENANCE_TEXT)[:240], "left_s": round(m["until"] - now)}


_queue_cache = {"at": 0.0, "v": (0, 0)}


def queue_wait(m: dict, now: float | None = None) -> float:
    """Seconds a game that is still waiting can expect before a server takes it, when servers are already running:
    the games ahead of it, each taking a typical review, shared between the servers at work. (Read at most every
    ten seconds: the waiting page asks often.)"""
    now = now or time.time()
    if now - _queue_cache["at"] > 10:
        try:
            a = sqs.get_queue_attributes(QueueUrl=QUEUE, AttributeNames=[
                "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
            _queue_cache.update(at=now, v=(int(a["ApproximateNumberOfMessages"]), int(a["ApproximateNumberOfMessagesNotVisible"])))
        except Exception:  # noqa: BLE001
            _queue_cache.update(at=now, v=(0, 0))
    waiting, reviewing = _queue_cache["v"]
    servers = max(1, min(1 + MAX_BURST, -(-(waiting + reviewing) // PER_SERVER)))
    ahead = max(0, waiting - 1) + 0.5 * min(reviewing, servers)  # a review under way is, on average, half done
    return round(ahead * m["review_s"] / servers, 1)


def talk_rate(user: str, last: int = 6) -> float | None:
    """Spoken segments per second of game in this player's latest reviews with voice (None without two of them).
    Some players say a sentence a move and some talk all game: the tagging step's time follows it."""
    objs = s3.list_objects_v2(Bucket=SITE, Prefix=f"status/{user}/").get("Contents", [])
    said = secs = n = 0
    for o in sorted(objs, key=lambda o: o["LastModified"], reverse=True)[:last * 2]:
        st = _get_json(SITE, o["Key"]) or {}
        k, g = (st.get("found") or {}).get("said"), (st.get("size") or {}).get("game_s")
        if st.get("state") == "done" and k and g:
            said, secs, n = said + k, secs + g, n + 1
            if n >= last:
                break
    return round(min(1.5, max(0.01, said / secs)), 4) if n >= 2 and secs else None


def upload_size(rec: dict) -> dict:
    """What a recording says about how long its review will take, known the moment it is sent in."""
    events = rec.get("events") or []
    seen = max((e.get("positions_seen") or 0 for e in events if isinstance(e, dict)), default=0) or rec.get("positions_seen") or 0
    ts = [e["t"] for e in events if isinstance(e, dict) and isinstance(e.get("t"), (int, float))]
    game_s = (max(ts) - min(ts)) / 1000 if len(ts) > 1 else 0
    out = {"arrows": sum(1 for e in events if e.get("type") == "shape_add"), "voice": bool(rec.get("audio"))}
    if seen > 1:
        out["plies"] = int(seen) - 1
    if 0 < game_s < 6 * 3600:
        out["game_s"] = round(game_s)
    return out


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


STANDARD = {"", "standard", "from position"}  # (from a set position: the usual rules, another start)


def _a(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def other_variant(tags: dict) -> str | None:
    """The variant's name when a game isn't standard chess (Chess960, Crazyhouse, Atomic...), else None."""
    v = str(tags.get("Variant") or "").strip()
    return None if v.lower() in STANDARD else v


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
        return reply(422, {"error": "you can only send your own games (you are not a player in this one)"})
    variant = other_variant(game.get("tags") or {})
    if variant:  # the engine and the coaching are for standard chess: say so instead of reviewing it wrongly
        return reply(422, {"error": f"Thought Coach reviews standard chess only: this was {_a(variant)} {variant} game"})
    if is_bullet(game.get("tags") or {}):
        return reply(422, {"error": "Thought Coach does not review bullet games: there is no time in them to record your thinking"})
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

    # Which side the player had is lichess's to say (the players' names in the game record), not the recording's: a
    # recording that says the wrong colour, or none, would have the opponent's moves reviewed as the player's.
    if facts.get("color") in ("white", "black") and rec.get("my_color") != facts["color"]:
        rec["my_color"] = facts["color"]
    key = f"recordings/{user}/{gid}.json"
    old = _get_json(DATA, key)
    urls = {"status_url": f"/api/u/{user}/games/{gid}", "dashboard_url": f"/u/{user}/games/{gid}",
            "story_url": f"/u/{user}/games/{gid}/story", "home_url": f"/u/{user}/",
            "live_url": f"/live?u={user}&g={gid}"}
    if old is not None and richness(rec) < richness(old):
        return reply(202, {**(status(user, gid) or {"game_id": gid, "state": "done"}), **urls,
                           "kept": "earlier recording"})
    # The same game sent again with nothing new drawn in it (an extension that took stepping through the finished game
    # for the game going on, and sent it at every step): its review stands, or carries on, and nothing is queued. A
    # review that failed can still be sent again, and so can a recording with more in it (the game really did go on).
    if old is not None:
        shapes = lambda r: sum(1 for e in r.get("events") or [] if e.get("type") == "shape_add")  # noqa: E731
        st_now = status(user, gid) or {}
        if st_now.get("state") in ("done", "queued", "running") and shapes(rec) <= shapes(old):
            return reply(202, {**st_now, **urls, "kept": "earlier recording"})
    thin = too_little(rec) if old is None else None  # a game sent before keeps its review
    if thin:  # nothing is queued or counted against the day's limit; the extension keeps the recording two weeks
        try:  # how often, for the admin page (a count, not who)
            k = f"events/{time.strftime('%Y-%m-%d', time.gmtime())}.json"
            c = _get_json(DATA, k) or {}
            c["too_little"] = c.get("too_little", 0) + 1
            _put_json(DATA, k, c)
        except Exception:  # noqa: BLE001
            pass
        return reply(422, {"error": thin, "declined": True})
    if user != OWNER and not _count_today(user):  # the person running the site has no daily limit
        try:  # how often the limit is reached, for the admin page (a count, not who)
            k = f"events/{time.strftime('%Y-%m-%d', time.gmtime())}.json"
            c = _get_json(DATA, k) or {}
            c["limit_hit"] = c.get("limit_hit", 0) + 1
            _put_json(DATA, k, c)
        except Exception:  # noqa: BLE001
            pass
        return reply(429, {"error": f"that's {MAX_PER_DAY} reviews today: the rest wait until tomorrow (UTC)"})
    s3.put_object(Bucket=DATA, Key=key, Body=json.dumps(rec).encode())
    queue = QUEUE if fresh(rec) or not BACKFILL else BACKFILL
    sqs.send_message(QueueUrl=queue, MessageBody=json.dumps({"game_id": gid, "user": user}))
    boot_s = wake_worker()
    boot_kind = {BOOT_WARM_S: "warm", BOOT_COLD_S: "cold"}.get(boot_s)
    model = eta_model()
    if boot_kind:  # how long a server really takes to start, from the last ones that did
        boot_s = round(model[f"boot_{boot_kind}"])
    try:
        grow_burst()
    except Exception:  # noqa: BLE001 - extra servers are a nicety; the warm one is on its way
        pass
    events = rec.get("events") or []
    size = upload_size(rec)
    if size.get("voice"):
        try:
            rate = talk_rate(user)
            if rate is not None:
                size["said_k"] = rate
        except Exception:  # noqa: BLE001 - an estimate must never stop an upload
            pass
    first = {"size": size, "boot_s": boot_s, "found": {}}
    _put_json(SITE, f"status/{user}/{gid}.json", {
        "game_id": gid, "user": user, "state": "queued", "queued_at": time.time(), "cold_start": boot_s > 0, "boot_s": boot_s,
        "boot_kind": boot_kind, "size": size, "ext": str(rec.get("script_version") or "")[:20], "est_s": round(sum(review_plan(first, model).values())),  # the first number the player is shown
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


# "This is private: sign in, or ask for a share link." 401, not 403: the site's CDN turns every 403 into its "that page
# isn't here" page (a missing file in the bucket comes back as 403), and would replace this answer with it.
PRIVATE_STATUS = 401


def operator_view(event: dict, uid: str) -> bool | None:
    """The person who runs Thought Coach opening another player's pages (privacy page, "Who can see your reviews").
    True: allowed, that player's sharing switch is on. False: it is the owner asking, and the switch is off.
    None: not the owner, or their own pages. The same rule as thoughtcoach.consent.readable. The owner only: admins
    they name see the admin page, never a player's reviews."""
    if not OWNER or uid == OWNER or signed_in(event) != OWNER:
        return None
    user = _get_json(DATA, f"users/{uid}.json")
    return bool(user) and user.get("puzzles", True) is not False


# What the owner's browser gets on top of a player's page: a bar saying whose page this is, and a guard so the page
# asks for nothing personal. The player's notes, reset routine and training live behind these addresses and are never
# read this way; without the guard the page would fill in the owner's own, or save the owner's notes to it.
VIEWING = """<script>(() => { const f = window.fetch;
  window.fetch = (u, o) => /^\\/api\\/(reflections?|routine|training|view|share|sharing|puzzle-sharing|usage)(\\/|$|\\?)/.test(String((u && u.url) || u))
    ? Promise.resolve(new Response('{"error":"not shown to the admin"}', { status: 401, headers: { 'Content-Type': 'application/json' } })) : f(u, o);
  addEventListener('DOMContentLoaded', () => { const b = document.createElement('div');
    b.style.cssText = 'position:fixed;z-index:9999;left:50%;bottom:10px;transform:translateX(-50%);max-width:calc(100vw - 24px);padding:8px 16px;border-radius:999px;'
      + 'background:#7048e8;color:#fff;font:600 13.5px system-ui,sans-serif;box-shadow:0 6px 20px #000a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis';
    const full = 'Admin view: __NAME__\\'s page as they see it, without their notes and training &middot; <a href="/api/admin#players" style="color:#fff">Back to admin</a>';
    b.innerHTML = full; b.style.cursor = 'pointer';
    // after a moment it shrinks to a small label so it covers nothing on a phone; a tap opens it again
    const small = () => { b.textContent = 'Admin view'; b.dataset.small = '1'; b.style.opacity = '.85'; b.style.fontSize = '12px'; b.style.padding = '5px 12px'; };
    b.addEventListener('click', e => { if (e.target.tagName === 'A') return;
      if (b.dataset.small) { b.innerHTML = full; delete b.dataset.small; b.style.opacity = '1'; b.style.fontSize = ''; b.style.padding = '8px 16px'; setTimeout(small, 6000); } else small(); });
    setTimeout(small, 4000);
    document.body.appendChild(b); }); })();</script>"""
SWITCHED_OFF = """<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Not open to the admin · Thought Coach</title>
<link rel="stylesheet" href="/site.css"></head><body><main class="narrow"><h1>This player's pages aren't open to you</h1>
<p class="lead">They switched off "Let my games be used for puzzles and pooled research", which is also the switch for
Thought Coach reading their reviews. Nothing of theirs was opened.</p>
<p><a class="btn primary" href="/api/admin#players">Back to admin</a></p></main></body></html>"""


def log_look(uid: str, path: str) -> None:
    """Each page of another player's the owner opens, kept with that player's data (and deleted with their account)."""
    try:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        key = f"access/{uid}/{day}.json"
        log = _get_json(DATA, key) or {"looks": []}
        log["looks"] = (log["looks"] + [{"at": time.time(), "by": OWNER, "page": path[:120]}])[-500:]
        _put_json(DATA, key, log)
    except Exception:  # noqa: BLE001 - the log must never break a page
        pass


def may_view(event: dict, uid: str, gid: str | None) -> tuple[bool, str | None]:
    """(allowed, share token that came in the address and should be remembered in a cookie)."""
    if signed_in(event) == uid or visibility(uid) == "public" or operator_view(event, uid):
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
    viewing = operator_view(event, uid)  # the owner on another player's page
    if not ok:
        if kind == "status":
            return reply(PRIVATE_STATUS, {"error": "private"}, cors=False)
        return {"statusCode": PRIVATE_STATUS, "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "private, no-store",
                                               "X-Robots-Tag": "noindex"}, "body": SWITCHED_OFF if viewing is False else PRIVATE}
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
    body = obj["Body"].read().decode("utf-8", errors="replace")
    if viewing is not None and kind == "u" and ext == ".html":  # (also when the player made their pages public)
        import html as H

        name = H.escape((_get_json(DATA, f"users/{uid}.json") or {}).get("name") or uid).replace("\\", "").replace("'", "")
        guard = VIEWING.replace("__NAME__", name)
        at = re.search(r"<head[^>]*>", body)
        body = body[:at.end()] + guard + body[at.end():] if at else guard + body
        log_look(uid, rest)
    out = {"statusCode": 200, "body": body,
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
# A ref names the exercise: mine:<game>-<ply> (your game), pz:<id> (a master moment), dr:<id> (a drill),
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
MOMENT_WHY = ["missed", "misjudged", "rushed", "clock", "shaken", "plan", "unsure"]       # what was going on at the costliest move
THEIR_WHY = ["hung", "threat", "passive", "greedy", "clock", "unsure"]                  # what the player thinks went wrong in the opponent's move
GAME_WHAT = ["opening", "tactic", "time", "drift", "endgame", "opponent", "unsure"]       # what the player thinks decided the game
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
        # Two more answers the waiting page asks for, each optional: what was going on at the move the engine marks as
        # the costliest (asked before the review explains it), and what the player thinks decided the game.
        m, g = body.get("moment"), body.get("guess")
        moment = guess = None
        if isinstance(m, dict):
            # "picked": the player chose this move themselves on the waiting page's board, before any engine verdict
            # (their own, or the opponent's if they don't think they went wrong); "blind" says the engine's findings were
            # still out of sight when they did. Without "picked", the move is the one the
            # engine marked as costliest and the player was only asked about it.
            # "first": the question was who made the first mistake of the game, and on which move; "none" is the answer
            # "neither side" (offered when the game was drawn), which has no move.
            picked = bool(m.get("picked"))
            none = picked and m.get("who") == "none"
            who = "none" if none else "opp" if m.get("who") == "opp" else "me"
            why = [w for w in (THEIR_WHY if who == "opp" else MOMENT_WHY) if w in (m.get("why") or [])]
            mnote = str(m.get("note") or "").strip()[:1000]
            if none:
                moment = {"ply": 0, "move": "", "why": [], "note": mnote, "who": "none", "picked": True, "first": True, "blind": bool(m.get("blind"))}
            elif (why or mnote or picked) and isinstance(m.get("ply"), int) and 0 < m["ply"] < 1000:
                moment = {"ply": m["ply"], "move": str(m.get("move") or "")[:20], "why": why, "note": mnote,
                          **({"who": who, "picked": True, "blind": bool(m.get("blind"))} if picked else {}),
                          **({"first": True} if picked and m.get("first") else {}),
                          # "turn": asked after a loss, the question was where the player thinks the game turned against them
                          **({"turn": True} if picked and who == "me" and m.get("turn") and not m.get("first") else {})}
        if isinstance(g, dict):
            what = [w for w in GAME_WHAT if w in (g.get("what") or [])]
            gnote = str(g.get("note") or "").strip()[:1000]
            if what or gnote:
                guess = {"what": what, "note": gnote}
        if not feelings and not note and not moment and not guess:
            return reply(400, {"error": "nothing to save"}, cors=False)
        if gid not in d["items"] and len(d["items"]) >= MAX_REFLECTIONS:
            return reply(400, {"error": "too many reflections"}, cors=False)
        d["items"][gid] = {"feelings": feelings, "note": note, "t": round(time.time()),
                           **({"moment": moment} if moment else {}), **({"guess": guess} if guess else {})}
    _put_json(DATA, f"data/{uid}/notes/reflections.json", d)
    return reply(200, {"ok": True, "item": d["items"].get(gid)}, cors=False)


def game_line(event: dict) -> dict:
    """The moves of one finished lichess game, as lichess writes them ("e4 e5 Nf3 ..."), for the waiting page's board:
    the player marks the move where they think the game turned before the engine has said anything. Signed-in players
    only, so this is not an open door to lichess for anyone else."""
    uid = signed_in(event)
    if not uid:
        return reply(401, {"error": "sign in first"}, cors=False)
    gid = str((event.get("queryStringParameters") or {}).get("g") or "")
    if not re.fullmatch(r"[A-Za-z0-9]{8}", gid):
        return reply(400, {"error": "bad game"}, cors=False)
    req = urllib.request.Request(f"{LICHESS}/game/export/{gid}?moves=true&tags=false&clocks=false&evals=false&opening=false",
                                 headers={"Accept": "application/json", "User-Agent": "thoughtcoach"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            game = json.loads(r.read())
    except (OSError, ValueError):
        return reply(200, {"moves": ""}, cors=False)  # the page then asks its question without a board
    if (game.get("variant") or "standard") != "standard" or game.get("initialFen"):
        return reply(200, {"moves": ""}, cors=False)
    # Which side the signed-in player had, from lichess's own record: the board is drawn from their side and "your
    # move" means theirs. (A review's status doesn't always say: a re-review's has no game facts at all.)
    ids = {c: str((((game.get("players") or {}).get(c) or {}).get("user") or {}).get("id") or "").lower() for c in ("white", "black")}
    color = next((c for c, i in ids.items() if i and i == uid), None)
    # A drawn game (no winner, and it was played out): the page then offers "neither side" as an answer too.
    draw = not game.get("winner") and game.get("status") not in (None, "created", "started", "aborted", "noStart", "unknownFinish")
    # The signed-in player lost: the page then asks where they think the game turned, not who erred first.
    lost = bool(color and game.get("winner") in ("white", "black") and game["winner"] != color)
    return reply(200, {"moves": str(game.get("moves") or "")[:6000], "color": color, "draw": bool(draw), "lost": lost}, cors=False)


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


def count_visitor(event: dict) -> None:
    """How many different visitors a day, without knowing who. The address and browser name are scrambled with a random
    key made new each day; only that one-day code is kept, and only until the next day starts, when the key and the
    codes are thrown away and just the number stays. So a visitor can't be followed from one day to the next, and no
    address is ever stored. No cookie is set."""
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    ip = (headers.get("x-forwarded-for", "").split(",")[0].strip()
          or ((event.get("requestContext") or {}).get("http") or {}).get("sourceIp") or "")
    if not ip:
        return
    now = time.time()
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    key = f"visitors/{day}.json"
    v = _get_json(DATA, key)
    if not v or "salt" not in v:
        v = {"salt": secrets.token_hex(16), "seen": [], "n": 0}
        before = f"visitors/{time.strftime('%Y-%m-%d', time.gmtime(now - 86400))}.json"
        old = _get_json(DATA, before)
        if old and ("salt" in old or "seen" in old):  # yesterday is over: keep its number, drop the key and the codes
            _put_json(DATA, before, {"n": old.get("n", 0)})
    code = hmac.new(bytes.fromhex(v["salt"]), f"{ip}|{headers.get('user-agent', '')}".encode(), hashlib.sha256).hexdigest()[:16]
    if code in v["seen"] or len(v["seen"]) >= 50000:
        return
    v["seen"].append(code)
    v["n"] = len(v["seen"])
    _put_json(DATA, key, v)


def visitors(days: int = 30) -> dict:
    """{day: how many different visitors} for the last `days` days."""
    out = {}
    for i in range(days):
        day = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400 * i))
        v = _get_json(DATA, f"visitors/{day}.json")
        if v:
            out[day] = v.get("n", 0)
    return out


def count_event(event: dict) -> dict:
    """An anonymous page event ('sample_open'): one daily counter per name, kept in the data bucket.
    No cookie, no user id, no stored address, no page content: just how many times each step happened that day,
    to see where people stop between the home page and their first review; and how many different visitors that day
    (count_visitor)."""
    name = _body(event)[:40].strip()
    if name not in EVENTS:
        return reply(400, {"error": "unknown event"})
    try:
        count_visitor(event)
    except Exception:  # noqa: BLE001 - a visitor count must never break the page count
        pass
    key = f"events/{time.strftime('%Y-%m-%d', time.gmtime())}.json"
    counts = _get_json(DATA, key) or {}
    if counts.get(name, 0) >= MAX_EVENT_PER_DAY:
        return reply(204, {})  # a counter can't be run up without end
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


def admins() -> list[str]:
    """Players the owner has let see the admin page (lichess names, lower case). The owner is always one."""
    return [a for a in (_get_json(DATA, "admins.json") or {}).get("admins", []) if isinstance(a, str) and PLAYER.match(a)]


def is_admin(uid: str | None) -> bool:
    return bool(uid and OWNER and (uid == OWNER or uid in admins()))


def set_admins(event: dict) -> dict:
    """The owner adds or removes an admin. Admins can read the admin page; only the owner can change who they are."""
    if not OWNER or signed_in(event) != OWNER:
        return reply(404, {"error": "not found"}, cors=False)
    try:
        f = json.loads(_body(event) or "{}")
    except ValueError:
        return reply(400, {"error": "bad request"}, cors=False)
    name = str(f.get("add") or f.get("remove") or "").strip().lower()
    if not PLAYER.match(name) or name == OWNER:
        return reply(400, {"error": "that isn't a lichess name"}, cors=False)
    now = [a for a in admins() if a != name]
    if f.get("add"):
        if len(now) >= 20:
            return reply(400, {"error": "too many admins"}, cors=False)
        now.append(name)
    _put_json(DATA, "admins.json", {"admins": now, "updated": time.time()})
    return reply(200, {"admins": now}, cors=False)


TOTALS_KEY, MASTER_TOTALS_KEY = "totals/site.json", "totals/masters.json"
TOTALS_FRESH_S = 3600
MIN_PEOPLE = 10   # the privacy page: no figure is published for a group of fewer than 10 players


def totals(now: float | None = None) -> dict:
    """GET /api/totals, for the front page: arrows drawn and words said in every reviewed game, as plain counts.
    Players whose sharing switch is off are left out, the masters' recorded games are added (one file of counts, written
    when the master games are counted), and nothing is given for fewer than MIN_PEOPLE people. Added up at most once an
    hour: the sum is kept in the data bucket."""
    now = now or time.time()
    public = {"Content-Type": "application/json", "Cache-Control": "public, max-age=600", **CORS}
    kept = _get_json(DATA, TOTALS_KEY)
    if not kept or now - (kept.get("at") or 0) > TOTALS_FRESH_S:
        num = lambda d, k: max(0, int((d or {}).get(k) or 0))  # noqa: E731
        masters = _get_json(DATA, MASTER_TOTALS_KEY) or {}
        kept = {"at": round(now), "people": num(masters, "people"), "games": num(masters, "games"),
                "arrows": num(masters, "arrows"), "words": num(masters, "words")}
        for o in _list(DATA, "users/"):
            user = _get_json(DATA, o["Key"]) or {}
            if not user.get("id") or user.get("puzzles", True) is False:
                continue  # switched off: left out of every pooled figure
            mine = _get_json(DATA, f"data/{user['id']}/totals.json")
            if mine and num(mine, "games"):
                kept["people"] += 1
                for k in ("games", "arrows", "words"):
                    kept[k] += num(mine, k)
        _put_json(DATA, TOTALS_KEY, kept)
    if kept.get("people", 0) < MIN_PEOPLE:
        return {"statusCode": 200, "headers": public, "body": json.dumps({"ok": False})}
    return {"statusCode": 200, "headers": public,
            "body": json.dumps({"ok": True, **{k: kept[k] for k in ("games", "arrows", "words")}})}


# The admin page's look and its small script (tabs, finding a row, showing games by state). Without the script every
# section is shown one under the other, as the page used to be.
ADMIN_CSS = """
main { max-width:1500px; } h2 { margin:26px 0 8px; font-size:19px; } h3 { margin:20px 0 6px; font-size:15px; color:var(--fg2); }
.pane > h2:first-child { margin-top:6px; }
.ahead { display:flex; align-items:flex-end; justify-content:space-between; gap:16px; flex-wrap:wrap; margin:8px 0 4px; }
.ahead h1 { margin:0 0 2px; } .ahead p { margin:0; font-size:13px; }
.refresh { display:inline-flex; align-items:center; min-height:40px; padding:0 16px; border-radius:10px; background:var(--c-action, #e8590c);
  color:#fff; font-weight:700; text-decoration:none; }
.k { display:grid; grid-template-columns:repeat(auto-fit, minmax(140px, 1fr)); gap:10px; margin:14px 0; }
.k a { display:block; background:var(--card); border:1px solid var(--line); border-radius:12px; padding:10px 14px; text-decoration:none; color:inherit; }
.k a:hover, .k a:focus-visible { border-color:var(--c-action, #e8590c); }
.k b { display:block; font-size:24px; line-height:1.15; } .k span { color:var(--fg2); font-size:12.5px; } .k b.zero { color:var(--fg2); }
.tabs { position:sticky; top:0; z-index:5; display:flex; gap:6px; overflow-x:auto; padding:8px 0; margin:6px 0 14px; background:var(--bg);
  border-bottom:1px solid var(--line); scrollbar-width:thin; }
.tabs a { flex:none; display:inline-flex; align-items:center; gap:7px; min-height:40px; padding:0 14px; border-radius:999px; border:1px solid var(--line);
  background:var(--card); color:var(--fg2); font-weight:600; font-size:14px; text-decoration:none; white-space:nowrap; }
.tabs a:hover { color:var(--fg); } .tabs a[aria-selected='true'] { background:var(--c-action, #e8590c); border-color:transparent; color:#fff; }
.tabs i { font-style:normal; font-size:12px; font-weight:700; padding:1px 7px; border-radius:999px; background:#ffffff1f; color:inherit; }
.tabs i.bad { background:#e03131; color:#fff; }
.js .pane { display:none; } .js .pane.on { display:block; }
.tiles { display:grid; grid-template-columns:repeat(auto-fit, minmax(190px, 1fr)); gap:10px; margin:8px 0 12px; }
.tiles div { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:10px 14px; }
.tiles span { display:block; color:var(--fg2); font-size:12.5px; margin-bottom:2px; } .tiles b { font-size:15.5px; font-weight:650; }
.tiles small { display:block; color:var(--muted); font-weight:400; font-size:12px; } .tiles div.bad { border-color:#e03131; background:#e0313112; }
table { width:100%; border-collapse:collapse; font-size:13.5px; } th, td { text-align:left; padding:7px 9px;
  border-bottom:1px solid var(--line); vertical-align:top; } th { color:var(--muted); font-weight:600; font-size:12.5px; background:var(--card);
  position:sticky; top:0; z-index:1; } tr:hover td { background:#ffffff0a; }
table.num td:not(:first-child), table.num th:not(:first-child) { text-align:right; font-variant-numeric:tabular-nums; }
table.num td:first-child { white-space:nowrap; } table.pin td:last-child, table.pin th:last-child, table.num td.barcell { text-align:left; }
table.pin td:first-child, table.pin th:first-child { position:sticky; left:0; background:var(--card); z-index:2; white-space:nowrap; }
.scroll { overflow:auto; border:1px solid var(--line); border-radius:12px; background:var(--card); } .scroll.tall { max-height:70vh; }
.scroll table tr:last-child td { border-bottom:0; }
tr.error td { background:#e0313114; } tr.running td, tr.queued td { background:#3987e514; } tr.declined td { color:var(--fg2); }
.bad, .err { color:#ff8787; } .err { font-family:ui-monospace, Consolas, monospace; font-size:12px; overflow-wrap:anywhere; }
.barcell { width:34%; min-width:120px; } .barcell i { display:block; height:10px; min-width:2px; border-radius:5px; background:var(--c-action, #e8590c); }
.att { border:1px solid var(--line); border-radius:14px; padding:4px 18px 12px; margin:14px 0; background:var(--card); }
.att.bad { border-color:#e03131; background:#e0313112; } .att h2 { margin:12px 0 6px; } .att ul { margin:0; padding-left:20px; display:grid; gap:6px; }
.how { margin:4px 0 10px; font-size:13px; color:var(--fg2); } .how summary { cursor:pointer; color:var(--fg2); min-height:28px; display:inline-flex; align-items:center; }
.how p { margin:6px 0 0; max-width:900px; line-height:1.5; }
.find { display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin:8px 0 10px; }
.find input { flex:1 1 240px; max-width:380px; min-height:40px; padding:6px 12px; border-radius:10px; border:1.5px solid var(--line); background:var(--bg); color:var(--fg); font:inherit; }
.find .count { color:var(--muted); font-size:13px; }
.chips { display:inline-flex; gap:6px; flex-wrap:wrap; } .chips button { min-height:36px; padding:0 12px; border-radius:999px; border:1px solid var(--line);
  background:var(--card); color:var(--fg2); font:inherit; font-size:13px; font-weight:600; cursor:pointer; }
.chips button[aria-pressed='true'] { background:var(--fg); color:var(--bg); border-color:transparent; }
.adm { display:inline-flex; gap:8px; align-items:center; padding:4px 10px; border:1px solid var(--line); border-radius:999px; margin:0 6px 6px 0; }
.adm button { background:none; border:0; color:var(--fg2); text-decoration:underline; cursor:pointer; font:inherit; font-size:13px; padding:0; }
#adm input { min-height:38px; padding:6px 10px; border-radius:10px; border:1.5px solid var(--line); background:var(--bg); color:var(--fg); font:inherit; }
#adm button { min-height:38px; padding:6px 14px; border-radius:10px; border:0; background:var(--c-action, #e8590c); color:#fff; font:inherit; font-weight:700; cursor:pointer; }
@media (max-width:640px) { .k { grid-template-columns:repeat(3, 1fr); gap:6px; } .k a { padding:8px 10px; } .k b { font-size:19px; } .k span { font-size:11.5px; } }
"""
ADMIN_JS = """(() => {
  const panes = [...document.querySelectorAll('.pane')], tabs = [...document.querySelectorAll('[data-tab]')];
  if (!panes.length) return;
  document.documentElement.classList.add('js');
  const show = (id, jump) => {
    const pane = panes.find(p => p.id === id) || panes[0];
    panes.forEach(p => p.classList.toggle('on', p === pane));
    tabs.forEach(t => t.setAttribute('aria-selected', t.dataset.tab === pane.id ? 'true' : 'false'));
    if (jump) document.querySelector('.tabs').scrollIntoView({ block: 'start' });
  };
  const fromHash = jump => show((location.hash || '').slice(1) || 'now', jump);
  addEventListener('hashchange', () => fromHash(true));
  fromHash(false);
  // find a row, and show games by state
  panes.forEach(pane => {
    const box = pane.querySelector('[data-find]'), count = pane.querySelector('.count'), chips = [...pane.querySelectorAll('[data-state]')];
    if (!box) return;
    const rows = [...pane.querySelectorAll('table tr')].slice(1);
    let states = [];
    const apply = () => {
      const q = box.value.trim().toLowerCase();
      let n = 0;
      rows.forEach(r => {
        const ok = (!q || r.textContent.toLowerCase().includes(q)) && (!states.length || states.some(s => r.classList.contains(s)));
        r.hidden = !ok; n += ok;
      });
      if (count) count.textContent = n === rows.length ? rows.length + ' shown' : n + ' of ' + rows.length + ' shown';
    };
    box.addEventListener('input', apply);
    chips.forEach(c => c.addEventListener('click', () => {
      states = c.dataset.state ? c.dataset.state.split(' ') : [];
      chips.forEach(x => x.setAttribute('aria-pressed', x === c ? 'true' : 'false'));
      apply();
    }));
    apply();
  });
})();"""


def admin(event: dict) -> dict:
    """The admin page, with everything it reads fetched together first (it was slow: a few hundred files, one by one)."""
    if not is_admin(signed_in(event)):
        return reply(404, {"error": "not found"})
    try:
        days = [time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400 * i)) for i in range(31)]
        want = [(DATA, f"{kind}/{d}.json") for d in days for kind in ("events", "visitors", "puzzles/stats")]
        want += [(DATA, "admins.json"), (DATA, "puzzles/review.json"), (DATA, "timings/model.json")]
        for prefix in ("users/", "feedback/", "activity/", "usage/", "puzzles/ratings/"):
            want += [(DATA, o["Key"]) for o in _list(DATA, prefix, limit=20000) if o["Key"].endswith(".json")]
        want += [(DATA, k) for k in sorted(o["Key"] for o in _list(DATA, "timings/", limit=5000)
                                           if o["Key"].endswith(".json") and o["Key"].count("/") == 2)[-80:]]
        want += [(SITE, o["Key"]) for o in _list(SITE, "status/", limit=20000) if o["Key"].endswith(".json")]
        warm(want)
    except Exception:  # noqa: BLE001 - slower, never broken
        pass
    try:
        return _admin(event)
    finally:
        _WARM.clear()


def _admin(event: dict) -> dict:
    """Everything at a glance, for the owner and the admins they name (anyone else gets 'not found'): players, every
    game submitted and its review, the 'doesn't make sense' reports, and the queues and servers."""
    import html as H

    viewer = signed_in(event)
    if not is_admin(viewer):
        return reply(404, {"error": "not found"})
    esc = lambda x: H.escape(str(x if x is not None else ""))  # noqa: E731
    when = lambda t: time.strftime("%Y-%m-%d %H:%M", time.gmtime(t - 6 * 3600)) if t else ""  # noqa: E731  (US Central, shown as CST)
    cst_day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t - 6 * 3600))  # noqa: E731
    today = cst_day(time.time())
    day = time.strftime("%Y-%m-%d", time.gmtime())   # visitors are counted by UTC day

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
        p = per.setdefault(g["user"], {"games": 0, "done": 0, "failed": 0, "last": 0, "today": 0})
        p["games"] += 1
        # Reviews finished today (US Central), counted from the reviews themselves. This column used to read the
        # daily-limit counter, which is never kept for the person running the site (they have no limit) and turns
        # over at midnight UTC, so the owner always read 0.
        if g.get("state") == "done" and not g.get("rereview") and cst_day(g.get("finished_at") or g["_t"]) == today:
            p["today"] += 1
        p["done"] += g.get("state") == "done"
        p["failed"] += (g.get("state") == "error" and not g.get("declined"))
        p["last"] = max(p["last"], g["_t"])
    act = activity(30)
    week = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400 * 6))

    def used(uid: str) -> str:
        a = act.get(uid) or {}
        if not a:
            return "<td></td><td></td><td></td><td></td>"
        tot = {}
        for d, v in a.items():
            if d >= week:
                for k, n in (v.get("views") or {}).items():
                    tot[k.split("/")[0]] = tot.get(k.split("/")[0], 0) + n
        top = " · ".join(f"{esc(k)} {n}" for k, n in sorted(tot.items(), key=lambda x: -x[1])[:4])
        return (f"<td>{sum(1 for d in a if d >= week)} / {len(a)}</td><td>{sum(tot.values()) or ''}</td>"
                f"<td>{when(max((v.get('last') or 0) for v in a.values()))}</td><td>{top}</td>")

    feat = {}
    for uid, a in act.items():
        for d, v in a.items():
            for k, n in (v.get("views") or {}).items():
                f = feat.setdefault(k, {"w": set(), "m": set(), "n": 0})
                f["m"].add(uid)
                f["n"] += n
                if d >= week:
                    f["w"].add(uid)
    rows_feat = "".join(f"<tr><td>{esc(k)}</td><td>{len(f['w'])}</td><td>{len(f['m'])}</td><td>{f['n']}</td></tr>"
                        for k, f in sorted(feat.items(), key=lambda x: (-len(x[1]["m"]), -x[1]["n"]))) or "<tr><td colspan='4'>Nothing counted yet.</td></tr>"
    off = sum(1 for u in users if not usage_on(u))
    # Opening a player's pages: the owner only, and only players whose sharing switch is on (operator_view).
    owner_here = bool(OWNER) and viewer == OWNER
    can_open = {u.get("id") for u in users if u.get("id") == viewer or (owner_here and u.get("puzzles", True) is not False)}
    rows_u = "".join(
        f"<tr><td>" + (f"<a href='/u/{esc(u.get('id'))}/'>{esc(u.get('name') or u.get('id'))}</a>" if u.get("id") in can_open
                       else f"{esc(u.get('name') or u.get('id'))}" + (" <span class='muted'>· sharing off</span>" if owner_here else "")) + "</td>"
        f"<td>{when(u.get('created'))}</td><td>{per.get(u.get('id'), {}).get('games', 0)}</td>"
        f"<td>{per.get(u.get('id'), {}).get('done', 0)}</td><td class='bad'>{per.get(u.get('id'), {}).get('failed', 0) or ''}</td>"
        f"<td>{per.get(u.get('id'), {}).get('today', 0)}</td>"
        f"<td>{when(per.get(u.get('id'), {}).get('last'))}</td>{used(u.get('id'))}</tr>"
        for u in sorted(users, key=lambda u: -per.get(u.get("id"), {}).get("last", 0)))
    rows_g = "".join(
        f"<tr class='{esc(('declined' if g.get('state') == 'error' and g.get('declined') else g.get('state')))}'><td>{when(g['_t'])}</td><td>{esc(g['user'])}</td>"
        f"<td><a href='https://lichess.org/{esc(g['game_id'])}' target='_blank' rel='noopener'>{esc(g['game_id'])}</a></td>"
        f"<td>{esc((g.get('facts') or {}).get('opp'))}</td><td>{esc((g.get('facts') or {}).get('result'))}</td>"
        f"<td>{esc(('declined' if g.get('state') == 'error' and g.get('declined') else g.get('state')))}{(' · ' + esc(g.get('stage'))) if g.get('state') == 'running' and g.get('stage') else ''}</td>"
        f"<td>" + (f"<a href='/u/{esc(g['user'])}/games/{esc(g['game_id'])}/story'>story</a> · "
                   f"<a href='/u/{esc(g['user'])}/games/{esc(g['game_id'])}/'>review</a>" if g.get('state') == 'done' and g['user'] in can_open else "") +
        f"</td><td class='{'muted' if g.get('declined') else 'err'}'>{esc((g.get('error') or '')[:140]) if g.get('state') == 'error' else ''}</td></tr>"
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
    failed = sum((g.get("state") == "error" and not g.get("declined")) for g in games)
    # In the queue now: games waiting or being reviewed (a status left "running" for hours is a review that died, shown apart)
    now_t = time.time()
    span = lambda s: f"{int(s // 3600)} h {int(s % 3600 // 60)} min" if s >= 3600 else f"{int(s // 60)} min {int(s % 60)} s"  # noqa: E731
    live = [g for g in games if g.get("state") in ("queued", "running")]
    rows_q = "".join(
        f"<tr class='{'error' if now_t - g['_t'] > 3600 else esc(g.get('state'))}'><td>{esc(g['user'])}</td>"
        f"<td><a href='https://lichess.org/{esc(g['game_id'])}' target='_blank' rel='noopener'>{esc(g['game_id'])}</a></td>"
        f"<td>{esc((g.get('facts') or {}).get('opp'))}</td>"
        f"<td>{'being reviewed' if g.get('state') == 'running' else 'waiting'}{(' · ' + esc(g.get('stage'))) if g.get('stage') else ''}</td>"
        f"<td>{when(g.get('queued_at'))}</td><td>{span(now_t - g['queued_at']) if g.get('queued_at') else ''}</td>"
        f"<td>{span(now_t - g['_t'])} ago{' · looks stuck' if now_t - g['_t'] > 3600 else ''}</td></tr>"
        for g in sorted(live, key=lambda g: g.get("queued_at") or g["_t"])) or "<tr><td colspan='7'>Nothing is waiting or being reviewed.</td></tr>"
    day_ago = sum(1 for g in games if g.get("state") == "done" and now_t - g["_t"] < 86400)
    active_day = len({g["user"] for g in games if now_t - g["_t"] < 86400})
    # Is it working: how long a player waits for a review, how often one fails, and who is using the site.
    def mid(v: list[float], q: float = 0.5) -> str:
        return span(sorted(v)[min(len(v) - 1, int(len(v) * q))]) if v else "-"

    def health(days: float) -> str:
        recent = [g for g in games if now_t - g["_t"] < days * 86400]
        fin = [g for g in recent if g.get("state") == "done" and g.get("finished_at")]
        # a first review only: a re-review keeps its old queue time, so its wait would be meaningless
        waits = [g["finished_at"] - g["queued_at"] for g in fin if g.get("queued_at") and not g.get("rereview") and 0 < g["finished_at"] - g["queued_at"] < 6 * 3600]
        starts = [g["started_at"] - g["queued_at"] for g in fin if g.get("queued_at") and g.get("started_at") and not g.get("rereview") and 0 < g["started_at"] - g["queued_at"] < 6 * 3600]
        took = [g["finished_at"] - g["started_at"] for g in fin if g.get("started_at") and 0 < g["finished_at"] - g["started_at"] < 6 * 3600]
        bad = sum((g.get("state") == "error" and not g.get("declined")) for g in recent)
        rate = f"{bad / (bad + len(fin)):.0%}" if bad + len(fin) else "-"
        avg = span(sum(waits) / len(waits)) if waits else "-"
        return (f"<td>{len(fin)}</td><td>{len(waits)}</td><td><b>{avg}</b></td><td>{mid(waits)}</td><td>{mid(waits, 0.9)}</td>"
                f"<td>{mid(starts)}</td><td>{mid(took)}</td><td class='{'bad' if bad else ''}'>{bad}</td><td>{rate}</td>"
                f"<td>{len({g['user'] for g in recent})}</td>"
                f"<td>{sum(1 for u in users if u.get('created') and now_t - u['created'] < days * 86400)}</td>")

    rows_h = "".join(f"<tr><td>{label}</td>{health(d)}</tr>" for label, d in (("Last 24 hours", 1), ("Last 7 days", 7), ("Last 30 days", 30), ("All time", 36500)))
    stuck = sum(1 for g in live if now_t - g["_t"] > 3600)
    oldest = max((now_t - (g.get("queued_at") or g["_t"]) for g in live if now_t - g["_t"] <= 3600), default=0)
    last_done = max((g["_t"] for g in games if g.get("state") == "done"), default=0)
    views = funnel(30)
    uniq = visitors(30)
    uniq_days = sorted(uniq, reverse=True)
    uniq_txt = (f"Different visitors today (UTC day): <b>{uniq.get(day, 0)}</b> · average a day over the last "
                f"{min(7, len(uniq_days))} counted: <b>{sum(uniq[d] for d in uniq_days[:7]) / min(7, len(uniq_days)):.0f}</b> · busiest day: "
                f"<b>{max(uniq.values())}</b>" if uniq else "Different visitors a day: counting starts with the first visit after this release.")
    seen = lambda k, d: sum(c.get(k, 0) for _, c in views[:d])  # noqa: E731
    rows_v = "".join(f"<tr><td>{label}</td><td>{seen(k, 1)}</td><td>{seen(k, 7)}</td><td>{seen(k, 30)}</td></tr>" for label, k in (
        ("Home page", "home"), ("Sample opened", "sample_open"), ("Setup page", "start_page"), ("Store click", "store_click"),
        ("A player's own dashboard", "profile_view"), ("A player's own story opened", "story_open"), ("Story read to the end", "story_end"),
        ("Master Moments opened", "practice_open"), ("Daily puzzle", "daily_puzzle")))
    by_day = {}
    for g in games:
        d = by_day.setdefault(time.strftime("%Y-%m-%d", time.gmtime(g["_t"])), {"done": 0, "failed": 0, "who": set()})
        d["done"] += g.get("state") == "done"
        d["failed"] += (g.get("state") == "error" and not g.get("declined"))
        d["who"].add(g["user"])
    # ---- what needs attention, first
    def count(q: str) -> tuple[int, int]:
        if not q:
            return 0, 0
        try:
            a = sqs.get_queue_attributes(QueueUrl=q, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
            return int(a.get("ApproximateNumberOfMessages", 0)), int(a.get("ApproximateNumberOfMessagesNotVisible", 0))
        except Exception:  # noqa: BLE001
            return 0, 0

    def running(group: str) -> int:
        try:
            return len(asg.describe_auto_scaling_groups(AutoScalingGroupNames=[group])["AutoScalingGroups"][0]["Instances"]) if group else 0
        except Exception:  # noqa: BLE001
            return 0

    fresh_w, fresh_f = count(QUEUE)
    dead_n = sum(count(DEAD))
    up = running(GROUP) + running(BURST)
    slow = [g for g in live if not g.get("rereview") and g.get("queued_at") and now_t - g["queued_at"] > 600 and now_t - g["_t"] <= 3600]
    failed_day = [g for g in games if g.get("state") == "error" and not g.get("declined") and now_t - g["_t"] < 86400]
    never = [u for u in users if u.get("id") not in per and u.get("created") and now_t - u["created"] > 86400]
    no_review = [u for u in users if per.get(u.get("id"), {}).get("games") and not per[u.get("id")]["done"]]
    alerts = []
    if fresh_w + fresh_f and not up:
        alerts.append(f"<b>{fresh_w + fresh_f} game(s) in the queue and no server running.</b> One should start within five minutes by itself; if not, a release may have stopped it.")
    if slow:
        alerts.append(f"<b>{len(slow)} game(s) have waited more than 10 minutes</b> (longest: {span(max(now_t - g['queued_at'] for g in slow))}).")
    if stuck:
        alerts.append(f"<b>{stuck} review(s) look stuck</b>: no update for over an hour.")
    if dead_n:
        alerts.append(f"<b>{dead_n} review(s) were given up on</b> after two tries (the failed-reviews queue). They need a look and a retry.")
    if failed_day:
        alerts.append(f"<b>{len(failed_day)} review(s) failed in the last 24 hours</b>: " + "; ".join(sorted({esc((g.get('error') or 'unknown').split(':')[0]) for g in failed_day})) + ".")
    if no_review:
        alerts.append(f"<b>{len(no_review)} player(s) sent a game and have no finished review</b>: " + ", ".join(esc(u.get("name") or u.get("id")) for u in no_review[:8]) + ".")
    attention = ("<div class='att bad'><h2>Needs attention</h2><ul>" + "".join(f"<li>{a}</li>" for a in alerts) + "</ul></div>" if alerts
                 else "<div class='att'><h2>Needs attention</h2><p>Nothing right now: no game waiting long, nothing stuck, no failures in the last 24 hours.</p></div>")

    # ---- from signing in to coming back
    n_acc = len(users)
    sent = sum(1 for u in users if per.get(u.get("id"), {}).get("games"))
    got = sum(1 for u in users if per.get(u.get("id"), {}).get("done"))
    two = sum(1 for u in users if per.get(u.get("id"), {}).get("done", 0) >= 2)
    five = sum(1 for u in users if per.get(u.get("id"), {}).get("done", 0) >= 5)
    share = lambda a, b: f"{a / b:.0%}" if b else "-"  # noqa: E731
    rows_act = "".join(f"<tr><td>{label}</td><td>{n}</td><td>{share(n, n_acc)}</td><td>{share(n, prev)}</td>"
                       f"<td class='barcell'><i style='width:{(n / n_acc if n_acc else 0):.0%}'></i></td></tr>" for label, n, prev in (
        ("Signed in", n_acc, n_acc), ("Sent in a game", sent, n_acc), ("Got a review back", got, sent), ("Two or more reviews", two, got), ("Five or more reviews", five, two)))
    never_txt = (", ".join(f"{esc(u.get('name') or u.get('id'))} (joined {when(u.get('created'))[:10]})" for u in sorted(never, key=lambda u: -u["created"])[:30])
                 or "none")

    # ---- how much thinking gets recorded, and why reviews fail
    month = [g for g in games if g.get("state") == "done" and now_t - g["_t"] < 30 * 86400]
    arrows_n = sorted((g.get("found") or {}).get("arrows") or 0 for g in month)
    voiced_n = sum(1 for g in month if ((g.get("found") or {}).get("said") or 0) > 0)
    thin_n = sum(1 for g in month if (g.get("insight") or {}).get("thin"))
    none_n = sum(1 for a in arrows_n if a == 0)
    rec_txt = (f"Of {len(month)} games reviewed in the last 30 days: a typical game has <b>{arrows_n[len(arrows_n) // 2]}</b> arrows; "
               f"<b>{share(voiced_n, len(month))}</b> had spoken thinking; <b>{thin_n}</b> had too little recorded to judge the thinking; "
               f"<b>{none_n}</b> had no arrows at all." if month else "No reviews in the last 30 days.")
    why = {}
    for g in games:
        if g.get("state") == "error" and not g.get("declined") and now_t - g["_t"] < 30 * 86400:
            k = (g.get("error") or "unknown").split(":")[0][:60]
            w = why.setdefault(k, {"n": 0, "who": set(), "last": 0, "eg": (g.get("error") or "")[:160]})
            w["n"] += 1
            w["who"].add(g["user"])
            w["last"] = max(w["last"], g["_t"])
    rows_why = "".join(f"<tr><td>{esc(k)}</td><td>{w['n']}</td><td>{len(w['who'])}</td><td>{when(w['last'])}</td><td class='err'>{esc(w['eg'])}</td></tr>"
                       for k, w in sorted(why.items(), key=lambda x: -x[1]["n"])) or "<tr><td colspan='5'>No failed reviews in the last 30 days.</td></tr>"
    # Declined is not failed: the review worked, and told the player too little thinking was recorded to review.
    declined = [g for g in games if g.get("state") == "error" and g.get("declined")]
    rows_declined = "".join(f"<tr><td>{when(g['_t'])}</td><td>{esc(g['user'])}</td><td>{esc(g['game_id'])}</td><td class='muted'>{esc((g.get('error') or '').split('. ')[0][:200])}</td></tr>"
                            for g in declined if now_t - g["_t"] < 30 * 86400) or "<tr><td colspan='4'>No games declined in the last 30 days.</td></tr>"
    exts = {}
    for g in games:
        if g.get("ext") and g.get("queued_at") and now_t - g["queued_at"] < 30 * 86400:
            e = exts.setdefault(g["ext"], {"n": 0, "who": set()})
            e["n"] += 1
            e["who"].add(g["user"])
    ext_txt = (" · ".join(f"{esc(k)}: {len(e['who'])} player(s), {e['n']} game(s)" for k, e in sorted(exts.items(), reverse=True))
               or "recorded from the next game sent in")
    limit_txt = f"{seen('limit_hit', 1)} today, {seen('limit_hit', 7)} in 7 days, {seen('limit_hit', 30)} in 30 days"
    est = [(r["est_s"], (r.get("wait_s") or 0) + r["total_s"]) for r in timings(60) if r.get("est_s") and r.get("total_s") and not r.get("rereview")]
    errs = sorted(abs(a - e) for e, a in est)
    mdl = eta_model()
    est_txt = ((f"Over the last {len(est)} first reviews the first estimate shown was typically <b>{span(errs[len(errs) // 2])}</b> from the real "
                f"time (worst: {span(errs[-1])}); <b>{sum(1 for x in errs if x <= 30)}</b> of {len(est)} were within 30 seconds. ")
               if est else "No first review has been timed since the estimate started being recorded. ")
    est_txt += (f"The voice steps carry a {mdl.get('voice_pad', VOICE_PAD) - 1:.0%} safety margin ({mdl.get('real_voiced', 0)} real voiced reviews timed so far; "
                f"the margin drops to {VOICE_PAD_FITTED - 1:.0%} at {REAL_VOICED_MIN}). ")
    est_txt += (f"The rates are fitted from {mdl.get('n', 0)} timed reviews ({mdl.get('fresh', 0)} of them first reviews): a first review typically "
                f"takes {span(mdl['review_s'])}; a server starts in about {span(mdl['boot_warm'])} from the warm pool, {span(mdl['boot_cold'])} new.")
    note_now = maintenance()
    maint_txt = (f"<b class='bad'>A maintenance notice is showing to waiting players</b> for another {span(note_now['left_s'])}: “{esc(note_now['message'])}”"
                 if note_now else "No maintenance notice is showing.")
    team = admins()
    team_html = ("<h2>Admins</h2><p class='muted'>Admins can open this page: players' names, their games and states, reports and counts. "
                 "They can't open anyone's private review, change who is an admin, or keep or withdraw puzzles.</p><p>"
                 + (" ".join(f"<span class='adm'>{esc(a)} <button type='button' data-rm='{esc(a)}' aria-label='Remove {esc(a)}'>remove</button></span>" for a in team)
                    or "No other admins yet.")
                 + "</p><form id='adm'><input name='n' placeholder='lichess name' maxlength='30' aria-label='Lichess name to add as an admin'>"
                 "<button>Add admin</button> <span id='admmsg' class='muted'></span></form>"
                 "<script>(()=>{const m=document.getElementById('admmsg'),go=b=>fetch('/api/admin/admins',{method:'POST',credentials:'same-origin',"
                 "headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}).then(r=>r.json().then(d=>{if(r.ok)location.reload();else m.textContent=d.error||'That did not save.';}))"
                 ".catch(()=>{m.textContent='That did not save.';});"
                 "document.getElementById('adm').onsubmit=e=>{e.preventDefault();const v=e.target.n.value.trim();if(v)go({add:v});};"
                 "document.querySelectorAll('[data-rm]').forEach(b=>b.onclick=()=>go({remove:b.dataset.rm}));})();</script>"
                 if viewer == OWNER else "")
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
        + f"<td>{uniq.get(d, '') or ''}</td><td>{by_day.get(d, {}).get('done', '') or ''}</td><td class='bad'>{by_day.get(d, {}).get('failed', '') or ''}</td>"
        + f"<td>{len(by_day.get(d, {}).get('who', ())) or ''}</td>"
        + f"<td>{' · '.join(f'{k} {c[chr(115) + chr(114) + chr(99) + chr(95) + k]}' for k in srcs if c.get('src_' + k))}</td></tr>"
        for d, c in funnel())
    pz_rows = puzzle_quality_rows(esc)
    live_n, fb_n = len(live), len(reports)
    tab = lambda key, label, n=None, bad=False: (  # noqa: E731
        f"<a role='tab' href='#{key}' data-tab='{key}'>{label}"
        + (f"<i class='{'bad' if bad else ''}'>{n}</i>" if n else "") + "</a>")
    tabs = (tab("now", "Right now", live_n) + tab("health", "Health", len(failed_day), bad=True) + tab("growth", "Growth")
            + tab("players", "Players", len(users)) + tab("feedback", "Feedback", fb_n) + tab("games", "Games", len(games))
            + (tab("settings", "Admins") if team_html else ""))
    tile = lambda label, value, bad=False: f"<div class='{'bad' if bad else ''}'><span>{label}</span><b>{value}</b></div>"  # noqa: E731
    now_tiles = (tile("Fresh games", depth(QUEUE)) + tile("Backlog", depth(BACKFILL)) + tile("Warm server", servers(GROUP))
                 + tile("Spot servers", servers(BURST)) + tile("Longest current wait", span(oldest) if oldest else "none")
                 + tile("Looks stuck (no update for an hour)", stuck, bad=bool(stuck))
                 + tile("Last review finished", (f"{when(last_done)} CST <small>{span(now_t - last_done)} ago</small>" if last_done else "none yet")))
    page = f"""<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Admin · Thought Coach</title>
<link rel="icon" href="/favicon.png"><link rel="stylesheet" href="/site.css"><style>{ADMIN_CSS}</style></head><body><main>
<nav class="top"><p class="brand"><a href="/"><span class="mark"></span>Thought Coach</a></p><span class="sp"></span>
<a class="link" href="/u/{esc(viewer)}/">My dashboard</a></nav>
<header class="ahead"><div><h1>Admin</h1><p class="muted">Loaded {when(now_t)} CST · only admins can see this page · times are US Central (CST), day-by-day tables count UTC days</p></div>
<a class="refresh" href="/api/admin">Refresh</a></header>
{attention}
<div class="k"><a href="#players"><b>{len(users)}</b><span>players</span></a><a href="#games"><b>{len(games)}</b><span>games submitted</span></a>
<a href="#games"><b>{done}</b><span>reviewed</span></a><a href="#health"><b class="{'bad' if failed else 'zero'}">{failed}</b><span>failed</span></a><a href="#health"><b>{len(declined)}</b><span>declined</span></a>
<a href="#feedback"><b>{len(reports)}</b><span>reports</span></a><a href="#now"><b>{len(live)}</b><span>in the queue now</span></a>
<a href="#health"><b>{day_ago}</b><span>reviewed in the last 24 h</span></a><a href="#players"><b>{active_day}</b><span>players active in the last 24 h</span></a></div>
<div class="tabs" role="tablist" aria-label="Sections">{tabs}</div>

<section class="pane" id="now"><h2>Right now</h2>
<div class="tiles">{now_tiles}</div>
<p>{maint_txt}</p>
<h3>In the queue</h3>
<div class="scroll"><table><tr><th>Player</th><th>Game</th><th>Opponent</th><th>State</th><th>Sent in</th><th>Waiting for</th>
<th>Last update</th></tr>{rows_q}</table></div>
</section>

<section class="pane" id="health"><h2>Is it working</h2>
<details class="how"><summary>How this is counted</summary><p>The wait is from a game being sent in to its review being ready, for first reviews only
(a re-review after a release keeps its old queue time). "Reviews finished" and "review took" include re-reviews.</p></details>
<div class="scroll"><table class="num"><tr><th></th><th>Reviews finished</th><th>First reviews timed</th><th>Average wait</th><th>Typical wait</th>
<th>Slowest 1 in 10</th><th>Typical time to start</th><th>Typical review took</th><th>Failed</th><th>Failure rate</th>
<th>Accounts with a game</th><th>New accounts</th></tr>{rows_h}</table></div>
<h2>The time estimate</h2><p>{est_txt}</p>
<h2>What gets recorded</h2><p>{rec_txt}</p>
<p>Extension versions sending games (30 days): {ext_txt}<br>Daily review limit reached: {limit_txt}<br>
Reviews given up on after two tries (waiting in the failed-reviews queue): <b class="{'bad' if dead_n else ''}">{dead_n}</b></p>
<h2>Why reviews failed, last 30 days</h2>
<div class="scroll"><table><tr><th>Reason</th><th>Reviews</th><th>Players</th><th>Latest</th><th>Example</th></tr>{rows_why}</table></div>
<h2>Declined, last 30 days</h2>
<details class="how"><summary>What declined means</summary><p>Not failures: the review ran, and told the player the game had too little
recorded thinking to review (fewer than 6 moves with an arrow or words, and no more than 6 arrows in all). Games refused at upload
for the same reason are not stored and are not listed.</p></details>
<div class="scroll"><table><tr><th>When</th><th>Player</th><th>Game</th><th>What the player was told</th></tr>{rows_declined}</table></div>
</section>

<section class="pane" id="growth"><h2>From signing in to coming back</h2>
<div class="scroll"><table class="num" style="max-width:860px"><tr><th>Step</th><th>Accounts</th><th>Of everyone</th><th>Of the step before</th><th></th></tr>{rows_act}</table></div>
<p>Players with a finished review: <b>{len(done_t)}</b> · more than one review: <b>{repeat}</b> · back after 7 days: <b>{back(7)}</b> ·
back after 30 days: <b>{back(30)}</b></p>
<details class="how"><summary>Signed in more than a day ago and never sent a game ({len(never)})</summary><p>{never_txt}</p></details>
<h2>Visitors and page views</h2><p>{uniq_txt}</p>
<details class="how"><summary>How visitors are counted</summary><p>Visitors are counted per day without a cookie: a one-day scrambled code per visitor, thrown away when the day ends,
so a week's figure is visitor-days, not different people. A visitor is anyone who opened a counted page (home, sample, setup,
a dashboard, a story, Master Moments). The table below counts pages opened, not people. Unique accounts are under Health.</p></details>
<div class="scroll"><table class="num" style="max-width:640px"><tr><th>Page</th><th>Today (UTC)</th><th>Last 7 days</th><th>Last 30 days</th></tr>{rows_v}</table></div>
<h2>The way in, last 14 days</h2><p class="muted">Anonymous page counts (no cookies or ids), then sign-ups and
first finished reviews from the stored accounts. A first finished review is the number that matters.</p>
<div class="scroll"><table class="num pin"><tr><th>Day</th><th>Home</th><th>Sample opened</th><th>Sample story</th><th>Sample review</th>
<th>Sample to the end</th><th>Get started</th><th>Setup page</th><th>Store click</th><th>Extension seen</th><th>Sign-ups</th><th>First review</th>
<th>Own home page</th><th>Own story opened</th><th>Story finished</th><th>Daily puzzle</th><th>Different visitors</th><th>Reviews finished</th><th>Failed</th>
<th>Accounts with a game</th><th>Where home visits came from</th></tr>{rows_e}</table></div>
<h2>What signed-in players use</h2>
<details class="how"><summary>How this is counted</summary><p>Counted per account from the pages they open while signed in (the kind of page
only). {off} of {len(users)} accounts have switched this off and aren't counted. "progress/skills" is a view inside a page. Days are UTC days.</p></details>
<div class="scroll"><table class="num" style="max-width:720px"><tr><th>Page or view</th><th>Accounts, last 7 days</th><th>Accounts, last 30 days</th>
<th>Times opened, 30 days</th></tr>{rows_feat}</table></div>
</section>

<section class="pane" id="players"><h2>Players</h2>
<details class="how"><summary>What can be opened from here</summary><p>The owner can open a player's dashboard, reviews and stories as that player sees them
(a name here, or "story" and "review" under Games), unless they switched sharing off. Their notes, reset routine and training are never shown,
and each page opened is logged with the player's data.</p></details>
<p class="find"><input type="search" data-find placeholder="Find a player" aria-label="Find a player"><span class="count" aria-live="polite"></span></p>
<div class="scroll tall"><table><tr><th>Player</th><th>Joined</th><th>Games</th><th>Reviewed</th><th>Failed</th>
<th>Reviews today</th><th>Last game activity</th><th>Days on the site (7 / 30)</th><th>Pages opened (7 days)</th><th>Last seen</th>
<th>Most opened (7 days)</th></tr>{rows_u}</table></div>
</section>

<section class="pane" id="feedback"><h2>"Doesn't make sense?" reports</h2>
<p>What players said about story cards (latest 40; claims to check, not ground truth): {esc(said_txt)}</p>
<div class="scroll"><table><tr><th>When</th><th>From</th><th>Game</th><th>Card</th>
<th>Reason</th><th>Comment</th></tr>{rows_f}</table></div>
<h2>Puzzle quality, last 30 days</h2>
<details class="how"><summary>How to read this</summary><p>Anonymous counts (opened, answered, shown the answer) and
rated tries by signed-in players. "Left" is opened but never answered or shown. A report is a claim to check, not proof
the answer is wrong: read the position, then keep it or withdraw it (withdrawn puzzles disappear from the page).</p></details>
{pz_rows}
</section>

<section class="pane" id="games"><h2>Games, newest first</h2>
<p class="find"><input type="search" data-find placeholder="Find a player, game or opponent" aria-label="Find a game">
<span class="chips" role="group" aria-label="Show games by state"><button type="button" data-state="" aria-pressed="true">All</button><button type="button" data-state="done" aria-pressed="false">Done</button><button type="button" data-state="queued running" aria-pressed="false">In progress</button><button type="button" data-state="error" aria-pressed="false">Failed</button><button type="button" data-state="declined" aria-pressed="false">Declined</button></span>
<span class="count" aria-live="polite"></span></p>
<div class="scroll tall"><table><tr><th>Updated</th><th>Player</th><th>Game</th><th>Opponent</th>
<th>Result</th><th>State</th><th>Open</th><th>Error</th></tr>{rows_g}</table></div>
</section>

{f'<section class="pane" id="settings">{team_html}</section>' if team_html else ''}
<script>{ADMIN_JS}</script>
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


def problems(now: float | None = None) -> dict:
    """What needs a person, found cheaply (run every five minutes): {key: sentence}. A game someone just played that
    has waited ten minutes; a review with no sign of life for twenty; a review that failed; one given up on; and
    feedback that hasn't been mailed yet. Only statuses touched in the last three hours are opened."""
    now = now or time.time()
    out, waited, quiet, failed = {}, [], [], []
    for o in _list(SITE, "status/", limit=20000):
        changed = o["LastModified"].timestamp() if o.get("LastModified") else now
        if now - changed > 3 * 3600 or o["Key"].count("/") != 2:
            continue
        st = _get_json(SITE, o["Key"]) or {}
        t = st.get("updated") or st.get("queued_at") or changed
        if st.get("state") == "queued" and not st.get("rereview") and st.get("queued_at") and now - st["queued_at"] > 600:
            waited.append(now - st["queued_at"])
        elif st.get("state") == "running" and not st.get("rereview") and now - t > 1200:
            quiet.append(now - t)
        elif st.get("state") == "error" and not st.get("declined") and now - t < 3 * 3600:
            failed.append((st.get("error") or "unknown").split(":")[0][:60])
    if waited:
        out["waiting"] = f"{len(waited)} game(s) have waited more than 10 minutes for a review to start (longest: {int(max(waited) // 60)} min)."
    if quiet:
        out["stuck"] = f"{len(quiet)} review(s) have shown no progress for over 20 minutes."
    if failed:
        out["failed:" + ",".join(sorted(set(failed)))] = f"{len(failed)} review(s) failed in the last 3 hours: {', '.join(sorted(set(failed)))}."
    if DEAD:
        try:
            a = sqs.get_queue_attributes(QueueUrl=DEAD, AttributeNames=["ApproximateNumberOfMessages"])["Attributes"]
            if int(a["ApproximateNumberOfMessages"]):
                out["dead"] = f"{a['ApproximateNumberOfMessages']} review(s) were given up on after repeated tries."
        except Exception:  # noqa: BLE001
            pass
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    notes = [o for o in _list(DATA, f"feedback/{day}/", limit=500)]
    if notes:
        out[f"feedback:{day}:{len(notes)}"] = f"{len(notes)} feedback note(s) today (latest on the admin page)."
    return out


def alert(found: dict, now: float | None = None) -> list[str]:
    """Email what is new: each problem at most once every two hours while it lasts. Returns what was sent."""
    if not ALERTS or not found:
        return []
    now = now or time.time()
    told = _get_json(DATA, "alerts/told.json") or {}
    fresh = {k: v for k, v in found.items() if now - told.get(k, 0) > 2 * 3600}
    if not fresh:
        return []
    import boto3

    body = ("Thought Coach needs a look:\n\n" + "\n".join(f"- {v}" for v in fresh.values())
            + f"\n\nAdmin page: https://{os.environ.get('TC_DOMAIN') or 'thoughtcoach.org'}/api/admin\n")
    boto3.client("sns").publish(TopicArn=ALERTS, Subject="Thought Coach: needs attention", Message=body)
    keep = {k: t for k, t in told.items() if now - t < 2 * 86400}
    _put_json(DATA, "alerts/told.json", {**keep, **{k: now for k in fresh}})
    return list(fresh)


def watchdog() -> dict:
    try:
        alert(problems())
    except Exception:  # noqa: BLE001 - telling someone must never stop the queue being looked after
        pass
    return _watchdog()


def _watchdog() -> dict:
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
        if path == "/api/totals":
            return totals()
        if path == "/api/home":
            return home(event)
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
        if path == "/api/line":
            return game_line(event)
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
                s = {k: s[k] for k in ("game_id", "state", "error", "declined", "story", "dashboard", "updated") if k in s}
            elif s.get("state") in ("queued", "running"):
                try:
                    s["plan"] = review_plan(s, eta_model())  # expected seconds per step, for the waiting page's countdown
                    if s.get("state") == "queued" and not s.get("cold_start"):
                        s["plan"]["queue"] = queue_wait(eta_model())  # servers are up but busy: the games ahead
                    note = maintenance()
                    if note:  # servers being updated: say so, and count the rest of it (and a server starting) into the wait
                        s["maintenance"] = note
                        if s.get("state") == "queued":
                            s["plan"]["queue"] = max(s["plan"].get("queue", 0), note["left_s"] + eta_model()["boot_warm"])
                            s["cold_start"] = False  # the wait is the update, shown as one step
                except Exception:  # noqa: BLE001
                    pass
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
    if path == "/api/view":
        return page_view(event)
    if path == "/api/usage":
        return set_usage(event)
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
    if path == "/api/admin/admins":
        return set_admins(event)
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
