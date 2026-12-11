"""The hosted review worker: takes review jobs from a queue, runs the normal pipeline, publishes the
pages, and switches its own server off when there is nothing left to do (scale to zero).

    python -m thoughtcoach worker            (on AWS: settings from the environment, below)

Environment:
    TC_QUEUE_URL      SQS queue of review jobs ({"game_id": ..., "user": <lichess id>})
    TC_DATA_BUCKET    private bucket: recordings/<user>/<id>.json in, data/<user>/<id>.* (saved reviews) out
    TC_SITE_BUCKET    bucket served at the domain, each player under u/<user>/: index.html (their games),
                      games/<id>/index.html, games/<id>/story/index.html; status/<user>/<id>.json
    TC_IDLE_MINUTES   switch off after this long with no jobs (default 10)
    TC_BACKFILL_URL   low-priority queue (re-reviews, old games uploaded in bulk): only taken from
                      when the main queue is empty, so a game you just played never waits behind them
    TC_ROLE           "warm" (the on-demand server that waits parked in the warm pool) or "burst" (a spot
                      server started for a backlog: it terminates itself when the queues are empty)
    TC_BURST_GROUP    the burst servers' group: the warm worker grows it while there is a backlog

Privacy: once a game is reviewed, its audio is removed from the stored recording; only the
transcript (text) is kept. Fair play: the upload API only queues games lichess says are over.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback
import urllib.request
from pathlib import Path

WORK = Path(os.environ.get("TC_WORK", "/data"))
SAVED = (".gaps.json", ".json", ".thinking.json", ".transcript.json", ".tags.json", ".story.json")  # kept between games


def _aws():
    import boto3

    return boto3.client("s3"), boto3.client("sqs")


def _read_status(s3, site: str, user: str, gid: str) -> dict:
    try:
        return json.loads(s3.get_object(Bucket=site, Key=f"status/{user}/{gid}.json")["Body"].read())
    except Exception:  # noqa: BLE001 - none yet
        return {}


def _status(s3, site: str, user: str, gid: str, state: str, **extra) -> None:
    """The review's status, keeping what is already there (the game facts the upload API wrote,
    what the live page has been shown)."""
    body = {**_read_status(s3, site, user, gid), "game_id": gid, "user": user, "state": state,
            "updated": time.time(), **extra}
    if state != "error":
        body.pop("error", None)  # a review that runs (again) is no longer the earlier failure
    if not extra.get("declined"):
        body.pop("declined", None)
    if state == "done":
        body.update(dashboard=f"/u/{user}/games/{gid}", story=f"/u/{user}/games/{gid}/story")
    s3.put_object(Bucket=site, Key=f"status/{user}/{gid}.json", Body=json.dumps(body).encode(),
                  ContentType="application/json", CacheControl="no-store")


def _sync_saved(s3, data: str, user: str, out: Path) -> None:
    """This player's earlier saved reviews, so the story's focus can weigh what keeps coming back."""
    out.mkdir(parents=True, exist_ok=True)
    pages = s3.get_paginator("list_objects_v2").paginate(Bucket=data, Prefix=f"data/{user}/")
    for page in pages:
        for obj in page.get("Contents", []):
            name = obj["Key"].rsplit("/", 1)[1]
            target = out / name
            if name.endswith(SAVED) and not target.exists():
                s3.download_file(data, obj["Key"], str(target))
                stamp = obj["LastModified"].timestamp()  # keep when it was reviewed: the home page sorts by it
                os.utime(target, (stamp, stamp))


def _publish(s3, data: str, site: str, user: str, gid: str, out: Path, games: Path) -> None:
    html = {"html": "text/html; charset=utf-8"}
    # no-cache: the CDN checks for a newer copy each time, so a game reviewed again shows at once.
    page = {"ContentType": html["html"], "CacheControl": "no-cache"}
    s3.upload_file(str(out / f"{gid}.html"), site, f"u/{user}/games/{gid}/index.html", ExtraArgs=page)
    s3.upload_file(str(out / f"{gid}.story.html"), site, f"u/{user}/games/{gid}/story/index.html", ExtraArgs=page)
    for suffix in SAVED:
        path = out / f"{gid}{suffix}"
        if path.exists():
            s3.upload_file(str(path), data, f"data/{user}/{gid}{suffix}")


def _save_totals(s3, data: str, user: str, out: Path) -> None:
    """How much thinking this player has recorded, for the site's running total (counts only). Written wherever the
    home page is written; a count never stops a page."""
    try:
        from . import totals

        s3.put_object(Bucket=data, Key=f"data/{user}/totals.json", Body=json.dumps(totals.of_player(out)).encode(),
                      ContentType="application/json")
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _publish_home(s3, data: str, site: str, user: str, out: Path, games: Path) -> None:
    html = {"html": "text/html; charset=utf-8"}
    # The home page: every game reviewed so far, with the patterns across them. Fetch any review another server
    # saved while this one ran first, or a game finished meanwhile would be left off the page this one writes.
    _sync_saved(s3, data, user, out)
    from .server import Reviews, list_page

    reviews = Reviews(out.parent / "recordings", out, games)
    # This server only holds the recording it just reviewed; every game with a saved review is done.
    reviews.status = {p.name.split(".")[0]: {"game_id": p.name.split(".")[0], "state": "done"}
                      for p in out.glob("*.gaps.json")}
    page = list_page(reviews, owner=user)
    s3.put_object(Bucket=site, Key=f"u/{user}/index.html", Body=page.encode("utf-8"), ContentType=html["html"],
                  CacheControl="no-cache")
    _save_totals(s3, data, user, out)


def _strip_audio(s3, data: str, user: str, gid: str, path: Path) -> None:
    recording = json.loads(path.read_text(encoding="utf-8"))
    if recording.get("audio"):
        recording["audio"] = []
        recording["audio_removed_after_review"] = True
        s3.put_object(Bucket=data, Key=f"recordings/{user}/{gid}.json",
                      Body=json.dumps(recording).encode())


def _n_moves(st: dict) -> int:
    """How many of the player's moves the review covered (a later step replaces the list with their number)."""
    m = st.get("moves")
    if isinstance(m, list) and m:
        return len(m)
    plies = m if isinstance(m, int) else (st.get("found") or {}).get("plies") or (st.get("size") or {}).get("plies") or 0
    return int(plies) // 2


def timing_record(st: dict, done_at: float) -> dict:
    """How long each step of one review took, with the sizes that drive it (plies, arrows, what was said, the game's
    length). No player and no game id: only numbers, for calibrating the waiting page's estimate."""
    stage_s = dict(st.get("stage_s") or {})
    stage_s[st.get("stage") or "story"] = round(done_at - st.get("stage_at", done_at), 1)  # the last step, up to "done"
    found, size, eng = st.get("found") or {}, st.get("size") or {}, st.get("engine") or [0, 0]
    re_ = bool(st.get("rereview"))
    started, queued = st.get("started_at") or done_at, st.get("queued_at")
    return {"at": round(done_at), "rereview": re_, "stage_s": stage_s, "total_s": round(done_at - started, 1),
            "wait_s": round(started - queued, 1) if queued and not re_ and 0 <= started - queued < 6 * 3600 else None,
            "boot": st.get("boot_kind") if not re_ else None, "est_s": st.get("est_s") if not re_ else None,
            "plies": (eng[1] if eng and (eng[1] or 0) > 1 else None) or found.get("plies") or size.get("plies"), "my_moves": _n_moves(st),
            "arrows": found.get("arrows") if found.get("arrows") is not None else size.get("arrows"),
            "said": found.get("said"), "game_s": size.get("game_s"), "voice": bool(size.get("voice") or found.get("said"))}


def _timing(s3, data: str, st: dict, done_at: float) -> None:
    import uuid

    key = f"timings/{time.strftime('%Y-%m-%d', time.gmtime(done_at))}/{uuid.uuid4().hex[:10]}.json"
    s3.put_object(Bucket=data, Key=key, Body=json.dumps(timing_record(st, done_at)).encode(), ContentType="application/json")


class Live:
    """Publishes a running review's progress for the live page: the stage, and what each stage has
    found so far (the win-chance curve move by move, the arrows, what was said)."""

    EVERY = 2.5  # seconds between writes (a stage change writes at once)

    def __init__(self, s3, site: str, user: str, gid: str):
        self.s3, self.site, self.user, self.gid = s3, site, user, gid
        prev = _read_status(s3, site, user, gid)
        # reviewed before (a rollout re-reviewing old games): not "your game is being reviewed right now"
        rereview = bool(prev.get("rereview") or prev.get("finished_at") or prev.get("state") == "done")
        self.status = {**prev, "game_id": gid, "user": user, "state": "running", "rereview": rereview,
                       "started_at": time.time(), "stage": "game", "found": {}, "moves": [], "engine": None,
                       "stage_at": time.time(), "stage_s": {}}  # when this step began, and how long each earlier one took
        self.last = 0.0
        self._write()

    def update(self, stage: str, data: dict) -> None:
        changed = stage != self.status["stage"]
        if changed:  # how long the step just finished really took: the live page's countdown is calibrated from these
            now = time.time()
            self.status.setdefault("stage_s", {})[self.status["stage"]] = round(now - self.status.get("stage_at", now), 1)
            self.status["stage_at"] = now
        self.status["stage"] = stage
        # "moves" is the list of analysed moves (the curve). The first step also reports how many plies the game has
        # under the same name: that used to replace the list with a number, every later move then failed to be added,
        # and the live page had no curve and no findings for the whole of a first review.
        if "moves" in data:
            v = data.pop("moves")
            if isinstance(v, list):
                self.status["moves"] = v
            else:
                data["plies"] = v
        if "move" in data:
            if not isinstance(self.status.get("moves"), list):
                self.status["moves"] = []
            self.status["moves"].append(data.pop("move"))
        if "done" in data:
            self.status["engine"] = [data.pop("done"), data.pop("total", None)]
        self.status["found"].update(data)
        if changed or time.time() - self.last >= self.EVERY:
            self._write()

    def _write(self) -> None:
        self.last = time.time()
        self.status["updated"] = self.last
        self.s3.put_object(Bucket=self.site, Key=f"status/{self.user}/{self.gid}.json",
                           Body=json.dumps(self.status).encode(), ContentType="application/json",
                           CacheControl="no-store")


USER = re.compile(r"^[a-z0-9_-]{2,30}$")  # a lichess id (lowercase username)


def review_one(s3, data: str, site: str, user: str, gid: str, reanalyse: bool = False) -> None:
    from . import fmt, progress
    from .__main__ import build_parser, cmd_review

    if not USER.match(user):
        raise ValueError(f"bad user id {user!r}")
    home = WORK / user  # each player's reviews apart: their patterns are theirs alone
    rec_dir, out, games = home / "recordings", home / "out", WORK / "games"
    for d in (rec_dir, out, games):
        d.mkdir(parents=True, exist_ok=True)
    live = Live(s3, site, user, gid)
    if not (games / f"{gid}.pgn").exists():
        try:  # the game's record kept from an earlier review: a re-review then doesn't depend on lichess answering
            s3.download_file(data, f"data/{user}/pgn/{gid}.pgn", str(games / f"{gid}.pgn"))
        except Exception:  # noqa: BLE001 - not kept yet: the review asks lichess
            (games / f"{gid}.pgn").unlink(missing_ok=True)
    path = rec_dir / f"{gid}.json"
    s3.download_file(data, f"recordings/{user}/{gid}.json", str(path))
    _sync_saved(s3, data, user, out)
    if json.loads(path.read_text(encoding="utf-8")).get("audio"):
        (out / f"{gid}.transcript.json").unlink(missing_ok=True)  # new audio: transcribe it again
    fmt.SITE["base"] = f"/u/{user}"
    args = build_parser().parse_args(["review", str(path), "--out", str(out), "--games", str(games)] + (["--reanalyse"] if reanalyse else []))
    progress.HOOK = live.update
    try:
        cmd_review(args)
    except progress.Declined:
        _strip_audio(s3, data, user, gid, path)  # not reviewed: the voice isn't kept either
        raise
    finally:
        progress.HOOK = None
    _publish(s3, data, site, user, gid, out, games)
    _strip_audio(s3, data, user, gid, path)
    # The review is ready the moment its own pages are up. The dashboard across every game takes longer the more games
    # a player has (most of a minute at 500), so it is rebuilt after the player has been told, not before.
    done_at = time.time()
    _status(s3, site, user, gid, "done", finished_at=done_at, **first_insight(out, gid))
    for attempt in (1, 2):
        try:
            _publish_home(s3, data, site, user, out, games)
            break
        except Exception:  # noqa: BLE001 - the review itself is safe; the next review or page rebuild writes the dashboard
            traceback.print_exc()
    try:  # keep the game record with the review, so a later page rebuild needn't ask lichess for it
        s3.upload_file(str(games / f"{gid}.pgn"), data, f"data/{user}/pgn/{gid}.pgn")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    try:  # the training positions are extra: a failure here mustn't lose the review
        training_one(s3, data, user, out, games, only={gid})
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    try:  # what the waiting page's time estimate is calibrated from
        _timing(s3, data, live.status, done_at)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _pgn(s3, data: str, user: str, gid: str, games: Path) -> Path:
    """The game's record: this server's copy, else the one kept with the player's data, else lichess (and then kept, so
    the next rebuild doesn't ask lichess again)."""
    from .__main__ import fetch_pgn

    path, key = games / f"{gid}.pgn", f"data/{user}/pgn/{gid}.pgn"
    if not path.exists():
        try:
            s3.download_file(data, key, str(path))
        except Exception:  # noqa: BLE001 - not kept yet
            path.unlink(missing_ok=True)
    had = path.exists()
    path = fetch_pgn(gid, games)
    if not had:
        try:
            s3.upload_file(str(path), data, key)
        except Exception:  # noqa: BLE001 - a copy for next time, nothing more
            traceback.print_exc()
    return path


def restrike(report: dict, analysis: dict, game, engine, wp_model: str = "lichess") -> bool:
    """Find the first strike again when the saved one was found under older rules (strike.RULES): the one thing a page
    rebuild measures again, because the old rules called things strikes that weren't (an even trade, a check in a game
    already won). True if the report was changed."""
    import chess

    from . import strike

    if (report.get("strike") or {}).get("rules") == strike.RULES:
        return False
    me = chess.WHITE if (analysis.get("game") or {}).get("my_color") == "white" else chess.BLACK
    new = strike.find(game, analysis, me, strike.threats(engine, game, analysis, me, wp_model))
    new["rules"] = strike.RULES
    brk = strike.first_break(game, analysis, me)
    if brk and not (new.get("side") and brk["ply"] <= new["ply"] <= brk["end"]):
        new["break"] = brk  # as in a fresh review: a break that runs straight into the strike adds nothing
    report["strike"] = new
    return True


def pages_one(s3, data: str, site: str, user: str) -> int:
    """Rebuild every page of one player from their saved reviews: each game's review and story, then their home page.
    For releases that change how things are shown. Nothing is measured again: the engine analysis, the recorded thinking
    and the report are read as they were saved (the engine is only asked for the short lines on a review's key moments).
    Returns how many games were rebuilt."""
    import chess

    from . import fmt
    from .__main__ import Engine, build_parser, engine_settings, find_stockfish, read_pgn, render_dashboard, write, write_story
    from .review import earlier_games

    if not USER.match(user):
        raise ValueError(f"bad user id {user!r}")
    home = WORK / user
    out, games = home / "out", WORK / "games"
    for d in (home / "recordings", out, games):
        d.mkdir(parents=True, exist_ok=True)
    _sync_saved(s3, data, user, out)
    fmt.SITE["base"] = f"/u/{user}"
    args = build_parser().parse_args(["review", "-", "--out", str(out), "--games", str(games)])
    read = lambda p: json.loads(p.read_text(encoding="utf-8")) if p.exists() else None  # noqa: E731
    page = {"ContentType": "text/html; charset=utf-8", "CacheControl": "no-cache"}
    done = 0
    # oldest first, as they were reviewed: each story's focus looks back at the games before it
    reports = sorted(out.glob("*.gaps.json"), key=lambda p: p.stat().st_mtime)
    from .gaps import repass

    for gp in reports:  # every pass counted in each saved review (gaps.repass), before any page compares one game with the others
        try:
            report = read(gp)
            if report and repass(report, read(gp.with_name(gp.name.replace(".gaps.json", ".thinking.json")))):
                stamp = gp.stat().st_mtime
                write(gp, json.dumps(report, indent=2))
                os.utime(gp, (stamp, stamp))  # (the home page sorts by when a game was reviewed)
                s3.upload_file(str(gp), data, f"data/{user}/{gp.name}")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    with Engine(find_stockfish(args.stockfish), engine_settings(args)) as engine:
        for gp in reports:
            gid = gp.name.split(".")[0]
            try:
                report, analysis, thinking = read(gp), read(out / f"{gid}.json"), read(out / f"{gid}.thinking.json")
                if not report or not analysis:
                    continue
                game = read_pgn(_pgn(s3, data, user, gid, games))
                stamp = gp.stat().st_mtime   # the home page sorts by when a game was reviewed: rebuilding isn't reviewing
                if restrike(report, analysis, game, engine, args.wp_model):  # a first strike found under older rules
                    write(gp, json.dumps(report, indent=2))
                    s3.upload_file(str(gp), data, f"data/{user}/{gid}.gaps.json")

                def line_for(fen: str, uci: str) -> str:
                    board = chess.Board(fen)
                    info = engine.analyse(board, root_moves=[chess.Move.from_uci(uci)])[0]
                    return board.variation_san(info.get("pv", [])[:4])

                write(out / f"{gid}.html", render_dashboard(report, analysis, thinking, args.critical, line_for, game=game,
                                                             earlier=earlier_games(out, games, gid)))
                write(out / f"{gid}.story.html", write_story(report, analysis, thinking, game, out, games))
                os.utime(gp, (stamp, stamp))
                s3.upload_file(str(out / f"{gid}.html"), site, f"u/{user}/games/{gid}/index.html", ExtraArgs=page)
                s3.upload_file(str(out / f"{gid}.story.html"), site, f"u/{user}/games/{gid}/story/index.html", ExtraArgs=page)
                s3.upload_file(str(out / f"{gid}.story.json"), data, f"data/{user}/{gid}.story.json")
                done += 1
            except Exception:  # noqa: BLE001 - one game that won't rebuild mustn't stop the rest
                traceback.print_exc()
    from .server import Reviews, list_page

    reviews = Reviews(home / "recordings", out, games)
    reviews.status = {p.name.split(".")[0]: {"game_id": p.name.split(".")[0], "state": "done"} for p in out.glob("*.gaps.json")}
    s3.put_object(Bucket=site, Key=f"u/{user}/index.html", Body=list_page(reviews, owner=user).encode("utf-8"),
                  ContentType=page["ContentType"], CacheControl="no-cache")
    _save_totals(s3, data, user, out)
    return done


INSIGHT_KINDS = ("turning", "threat", "dropped", "candidates", "piece", "weak")  # the story's key-moment cards, best first


def first_insight(out: Path, gid: str) -> dict:
    """For the review-ready page: whether this is the player's first review, and the one moment and focus to lead
    with (from the story just written). Kept in the private status file, so only the player sees it."""
    try:
        story = json.loads((out / f"{gid}.story.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    first = sum(1 for _ in out.glob("*.story.json")) <= 1
    beats = [b for b in story.get("beats") or [] if b.get("kind") in INSIGHT_KINDS]
    beats.sort(key=lambda b: INSIGHT_KINDS.index(b["kind"]))
    focus = story.get("focus") or {}
    moment = beats[0] if beats else None
    return {"first": first, "insight": {
        "moment": {k: moment.get(k) for k in ("kind", "ply", "eyebrow", "title", "body")} if moment else None,
        "focus": {k: focus.get(k) for k in ("key", "title", "habit", "why")},
        "thin": focus.get("key") == "input",  # too little recorded thinking to judge: say so, don't invent a weakness
    }}


def training_one(s3, data: str, user: str, out: Path | None = None, games: Path | None = None,
                 only: set[str] | None = None, site: str | None = None) -> None:
    """The player's training positions (training.py), kept privately at data/<user>/training/positions.json.
    `only`: the games to pick positions from again (None: every game, e.g. after a change to the picking)."""
    from . import profile, training
    from .engine import find_stockfish

    if not USER.match(user):
        raise ValueError(f"bad user id {user!r}")
    home = WORK / user
    out, games = out or home / "out", games or WORK / "games"
    out.mkdir(parents=True, exist_ok=True)
    games.mkdir(parents=True, exist_ok=True)
    _sync_saved(s3, data, user, out)
    loaded = [g for g in profile.load(out, games) if profile.serious(g)]
    read = lambda name: json.loads((out / name).read_text(encoding="utf-8")) if (out / name).exists() else None  # noqa: E731
    stories = {g["id"]: read(f"{g['id']}.story.json") for g in loaded}
    thinking = {g["id"]: read(f"{g['id']}.thinking.json") for g in loaded}
    key = f"data/{user}/training/positions.json"
    try:
        old = json.loads(s3.get_object(Bucket=data, Key=key)["Body"].read())
    except Exception:  # noqa: BLE001 - none yet
        old = None
    result = training.export(loaded, {k: v for k, v in stories.items() if v}, {k: v for k, v in thinking.items() if v},
                             find_stockfish(None), old, only)
    result["updated"] = time.time()
    s3.put_object(Bucket=data, Key=key, Body=json.dumps(result, separators=(",", ":")).encode(), ContentType="application/json")
    if site:  # the home page again, so its practice links and training entry are current without a new review
        from . import fmt
        from .server import Reviews, list_page

        fmt.SITE["base"] = f"/u/{user}"
        reviews = Reviews(out.parent / "recordings", out, games)
        reviews.status = {q.name.split(".")[0]: {"game_id": q.name.split(".")[0], "state": "done"} for q in out.glob("*.gaps.json")}
        s3.put_object(Bucket=site, Key=f"u/{user}/index.html", Body=list_page(reviews, owner=user).encode("utf-8"),
                      ContentType="text/html; charset=utf-8", CacheControl="no-cache")


PUZZLE_JOB = re.compile(r"^[A-Za-z0-9-]{8,40}$")


def puzzle_voice_one(s3, data: str, user: str, jid: str) -> None:
    """A recorded puzzle solve: what was said, as moves on the puzzle's board. The upload (with the audio) is
    deleted whatever happens; the result (text and moves) is kept for the player's page to fetch."""
    from .puzzle_voice import process

    if not USER.match(user) or not PUZZLE_JOB.match(jid):
        raise ValueError(f"bad puzzle job {user!r} {jid!r}")
    key = f"puzzles/voice/{user}/{jid}"
    try:
        job = json.loads(s3.get_object(Bucket=data, Key=f"{key}.json")["Body"].read())
        try:
            result = {"state": "done", **process(job)}
        except Exception as err:  # noqa: BLE001 - the page shows the arrows' comparison anyway
            traceback.print_exc()
            result = {"state": "error", "error": f"{type(err).__name__}: {err}"}
        result.update(puzzle=job.get("puzzle"), finished=time.time())
        s3.put_object(Bucket=data, Key=f"{key}.result.json", Body=json.dumps(result).encode(), ContentType="application/json")
    finally:
        s3.delete_object(Bucket=data, Key=f"{key}.json")  # the audio: never kept


PER_SERVER = 2  # queued games per server before another one is worth starting
MAX_BURST = 8


def _depth(sqs, *queues) -> int:
    """Games waiting or being reviewed, across the queues."""
    total = 0
    for q in queues:
        if q:
            a = sqs.get_queue_attributes(QueueUrl=q, AttributeNames=[
                "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
            total += int(a["ApproximateNumberOfMessages"]) + int(a["ApproximateNumberOfMessagesNotVisible"])
    return total


def burst_wanted(depth: int) -> int:
    """Spot servers worth adding for this many games: one server per PER_SERVER, the warm one first."""
    return max(0, min(MAX_BURST, -(-depth // PER_SERVER) - 1))


def _grow_burst(sqs, queues) -> None:
    """While there is a backlog, make sure enough burst servers are on their way (never shrinks:
    burst servers switch themselves off when the queues are empty)."""
    group = os.environ.get("TC_BURST_GROUP")
    if not group:
        return
    import boto3

    try:
        want = burst_wanted(_depth(sqs, *queues))
        asg = boto3.client("autoscaling")
        now = asg.describe_auto_scaling_groups(AutoScalingGroupNames=[group])["AutoScalingGroups"][0]["DesiredCapacity"]
        if want > now:
            asg.set_desired_capacity(AutoScalingGroupName=group, DesiredCapacity=want, HonorCooldown=False)
            print(f"backlog: {want} burst server(s)", file=sys.stderr)
    except Exception as err:  # noqa: BLE001 - scaling is a nicety; reviewing goes on
        print(f"burst scaling skipped: {err}", file=sys.stderr)


def _instance_id() -> str:
    token = urllib.request.urlopen(urllib.request.Request(
        "http://169.254.169.254/latest/api/token", method="PUT",
        headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}), timeout=2).read().decode()
    return urllib.request.urlopen(urllib.request.Request(
        "http://169.254.169.254/latest/meta-data/instance-id",
        headers={"X-aws-ec2-metadata-token": token}), timeout=2).read().decode()


def _switch_off() -> None:
    """Scale the worker group to 0. With the warm pool this server goes back to it, stopped, with the
    image and models still on its disk (the next review starts it in under a minute). Without a group
    name (an older launch setup), leave the group the old way: terminate this server."""
    import boto3

    group = os.environ.get("TC_WORKER_GROUP")
    asg = boto3.client("autoscaling")
    if os.environ.get("TC_ROLE") == "burst":  # a spot server: gone for good, and one fewer wanted
        asg.terminate_instance_in_auto_scaling_group(InstanceId=_instance_id(), ShouldDecrementDesiredCapacity=True)
        return
    if group:
        asg.set_desired_capacity(AutoScalingGroupName=group, DesiredCapacity=0, HonorCooldown=False)
        return
    asg.terminate_instance_in_auto_scaling_group(InstanceId=_instance_id(), ShouldDecrementDesiredCapacity=True)


# A job is claimed for a short time and the claim renewed while the work goes on. A server that dies mid-review stops
# renewing, and the game is back in the queue within CLAIM_S seconds, for the next server. (The claim used to be 30
# minutes flat: a player whose review was interrupted waited all of it.)
CLAIM_S, CLAIM_EVERY_S = 150, 45


def plain_error(err: Exception) -> str:
    """What the player is told when a review can't be finished: what went wrong in words, not a program's error name.
    A message written for players (a ValueError raised with one) is passed on as it is."""
    from .progress import Told

    if isinstance(err, Told) and str(err):
        return str(err)[:500]
    name = type(err).__name__
    known = {"MemoryError": "the review ran out of memory on this game", "TimeoutError": "a step of the review took too long",
             "KeyError": "the recording is missing something the review needs", "JSONDecodeError": "the recording couldn't be read"}
    return f"{known.get(name, 'something went wrong while reviewing this game')} ({name}). It has been logged; you can send the game again."


class Claim:
    def __init__(self, sqs, queue: str, handle: str):
        import threading

        self._stop = threading.Event()

        def renew() -> None:
            while not self._stop.wait(CLAIM_EVERY_S):
                try:
                    sqs.change_message_visibility(QueueUrl=queue, ReceiptHandle=handle, VisibilityTimeout=CLAIM_S)
                except Exception:  # noqa: BLE001 - a missed renewal only means the job may be done twice
                    traceback.print_exc()

        self._thread = threading.Thread(target=renew, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def run() -> int:
    queue, data, site = os.environ["TC_QUEUE_URL"], os.environ["TC_DATA_BUCKET"], os.environ["TC_SITE_BUCKET"]
    idle_limit = float(os.environ.get("TC_IDLE_MINUTES", "10")) * 60
    s3, sqs = _aws()
    last_job = time.time()
    print("Thought Coach worker: waiting for games", file=sys.stderr)
    backfill = os.environ.get("TC_BACKFILL_URL")
    warm = os.environ.get("TC_ROLE", "warm") == "warm"
    while True:
        # Fresh games first: the backfill queue only when the main one has nothing.
        source = queue
        got = sqs.receive_message(QueueUrl=queue, MaxNumberOfMessages=1, WaitTimeSeconds=5 if backfill else 20,
                                  VisibilityTimeout=CLAIM_S).get("Messages", [])
        if not got and backfill:
            source = backfill
            got = sqs.receive_message(QueueUrl=backfill, MaxNumberOfMessages=1, WaitTimeSeconds=15,
                                      VisibilityTimeout=CLAIM_S).get("Messages", [])
        if got and warm:
            _grow_burst(sqs, (queue, backfill))
        if not got:
            if time.time() - last_job > idle_limit:
                print("idle: switching off", file=sys.stderr)
                _switch_off()
                return 0
            continue
        msg = got[0]
        beat = Claim(sqs, source, msg["ReceiptHandle"])  # keeps the job ours while we work; lets go soon if this server dies
        job = json.loads(msg["Body"])
        if job.get("type") == "puzzle_voice":  # a puzzle solved out loud: seconds, not a review
            print(f"puzzle voice {job.get('job')} for {job.get('user')}", file=sys.stderr)
            try:
                puzzle_voice_one(s3, data, job.get("user", ""), job.get("job", ""))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            beat.stop()
            sqs.delete_message(QueueUrl=source, ReceiptHandle=msg["ReceiptHandle"])
            last_job = time.time()
            continue
        if job.get("type") == "pages":  # a release that changed how pages look: rebuild this player's from their saved reviews
            t0 = time.time()
            try:
                n = pages_one(s3, data, site, job.get("user", ""))
                print(f"pages for {job.get('user')}: {n} games in {time.time() - t0:.0f} s", file=sys.stderr)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            beat.stop()
            sqs.delete_message(QueueUrl=source, ReceiptHandle=msg["ReceiptHandle"])
            last_job = time.time()
            continue
        if job.get("type") == "training":  # positions to practice, picked again from the saved reviews
            print(f"training positions for {job.get('user')}", file=sys.stderr)
            try:
                training_one(s3, data, job.get("user", ""), only=None if job.get("all") else set(), site=site)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            beat.stop()
            sqs.delete_message(QueueUrl=source, ReceiptHandle=msg["ReceiptHandle"])
            last_job = time.time()
            continue
        gid, user = job["game_id"], job.get("user", "")
        print(f"reviewing {gid} for {user}", file=sys.stderr)
        try:
            review_one(s3, data, site, user, gid, reanalyse=bool(job.get("calibrate")))  # calibrate: time the engine again
        except Exception as err:  # report on the game; the job is not retried forever
            from .progress import Declined
            declined = isinstance(err, Declined)  # too little recorded thinking: the player is told, nothing failed
            if declined:
                print(f"{gid}: not reviewed ({err})", file=sys.stderr)
            else:
                traceback.print_exc()
            if USER.match(user):
                _status(s3, site, user, gid, "error", error=plain_error(err), **({"declined": True} if declined else {}))
        beat.stop()
        sqs.delete_message(QueueUrl=source, ReceiptHandle=msg["ReceiptHandle"])
        last_job = time.time()
