"""Fair play, checked against the extension's own source: nothing is shown, fetched or sent while a game is being played."""
import re
from pathlib import Path

EXT = Path(__file__).resolve().parents[1] / "extension"


def _fn(src: str, name: str) -> str:
    """The body of a top-level function in the content script (to its closing brace at the same indent)."""
    m = re.search(rf"^  (?:async )?function {name}\(.*?^  }}", src, flags=re.S | re.M)
    assert m, name
    return m.group(0)


def test_the_page_script_never_talks_to_a_server_itself():
    src = (EXT / "content.js").read_text(encoding="utf-8")
    assert "fetch(" not in src and "XMLHttpRequest" not in src and "WebSocket(" not in src  # uploads go through the extension, after the game


def test_nothing_is_added_to_the_lichess_page_until_the_game_is_over():
    src = (EXT / "content.js").read_text(encoding="utf-8")
    # the only things ever put on the page: the "review this game?" panel and the "sent" card (both after the game) and a file download
    assert src.count("attachShadow(") == 2
    assert "attachShadow(" in _fn(src, "askPanel") and "attachShadow(" in _fn(src, "sentCard")
    # the panel is only reached from the hand-over, and the hand-over only from the "game is over" branch
    calls = [m.start() for m in re.finditer(r"askThenUpload\(", src)]
    assert len(calls) == 2  # its definition, and one call
    call = min(c for c in calls if "function askThenUpload" not in src[max(0, c - 20):c + 14])
    before = src[max(0, call - 600):call]
    assert "isGameOver(rec)" in before and "game_end" in before
    assert re.search(r"askPanel\(\)", _fn(src, "askThenUpload"))
    for word in ("eval", "best move", "bestmove", "stockfish", "hint"):
        assert word not in src.lower().replace("evaluat", ""), word  # no engine, evaluation or hint anywhere in the page script


def test_the_extension_can_only_reach_thought_coach():
    import json
    m = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    assert all(h.startswith(("https://thoughtcoach.org/", "http://127.0.0.1/", "http://localhost/")) for h in m["host_permissions"])
    assert set(m["permissions"]) <= {"storage", "unlimitedStorage", "alarms", "notifications"}


def test_every_page_script_parses():
    """A reworded sentence with an apostrophe inside a quoted string once broke a whole page's script: every inline
    script on the site's pages must at least parse (checked with Node when it is installed)."""
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    site = EXT.parent / "deploy" / "site"
    code = r"""
const fs = require('fs'), path = require('path'); let bad = [];
const walk = (d) => fs.readdirSync(d, { withFileTypes: true }).forEach((e) => { const p = path.join(d, e.name);
  if (e.isDirectory()) { if (!['sample', 'example'].includes(e.name)) walk(p); }
  else if (e.name.endsWith('.html')) { const h = fs.readFileSync(p, 'utf8');
    for (const m of h.matchAll(/<script(?![^>]*src=)(?![^>]*application\/(?:ld\+)?json)[^>]*>([\s\S]*?)<\/script>/g)) { try { new Function(m[1]); } catch (err) { bad.push(p + ': ' + err.message); } } }
  else if (e.name.endsWith('.js')) { try { new Function(fs.readFileSync(p, 'utf8')); } catch (err) { bad.push(p + ': ' + err.message); } } });
walk(process.argv[1]); if (bad.length) { console.log(bad.join('\n')); process.exit(1); }
"""
    r = subprocess.run([node, "-e", code, str(site)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_audio_that_lost_its_beginning_is_mended_not_fatal():
    """A recording whose first piece was deleted has no header: the review used to fail on it. What remains is put
    behind a standard header, and the time it starts at is read from the first cluster."""
    from thoughtcoach import voice
    cluster = bytes.fromhex("1f43b675" "01ffffffffffffff" "e7" "82" "3b13") + b"\xa3\x40\xcc" + b"x" * 40
    fixed, offset = voice.repair_webm(b"\x40\xcc\x81" * 30 + cluster)
    assert fixed.startswith(bytes.fromhex("1a45dfa3")) and fixed.endswith(cluster) and offset == 0x3b13
    assert b"OpusHead" in voice.WEBM_HEAD
    assert voice.repair_webm(bytes.fromhex("1a45dfa3") + b"whole file") is None     # has its header: nothing to mend
    assert voice.repair_webm(b"not audio at all") is None                             # nothing to save


def test_a_false_game_over_cannot_delete_audio_recorded_after_it():
    src = (EXT / "content.js").read_text(encoding="utf-8")
    assert "loadedKeys.set(gameId, keys)" in src and "handed.forEach((k) => tx.objectStore('chunks').delete(k))" in src
    assert "rec.clocksStoppedSince = null;  // a move was played" in src and "CLOCKS_STOPPED_MS = 15000" in src
    bg = (EXT / "background.js").read_text(encoding="utf-8")
    assert "!have.has(a.start_t)" in bg                                               # earlier audio is carried into the next hand-over


def test_a_stray_event_is_left_out_not_fatal():
    from thoughtcoach import arrows
    game = {"format": sorted(arrows.GAME_FORMATS)[0], "events": [{"t": 1, "type": "position"}, {"t": "soon", "type": "position"},
                                                                {"t": 2, "type": "from_a_newer_extension"}, "junk", {"t": 3, "type": "shape_add"}]}
    arrows.validate(game)
    assert [e["t"] for e in game["events"]] == [1, 3]
    game["events"] = [{"t": 1, "type": "shape_add", "from": "e2", "to": "e4"}, {"t": 2, "type": "shape_add", "from": "z9", "to": "q0"},
                      {"t": 3, "type": "pick_up", "square": "h8"}]
    arrows.validate(game)
    assert [e["t"] for e in game["events"]] == [1, 3]                              # the arrow to a square off the board is dropped


def test_a_failed_review_tells_the_player_in_words():
    from thoughtcoach import worker
    from thoughtcoach.progress import Told
    assert worker.plain_error(Told("lichess has no game with this id")) == "lichess has no game with this id"
    assert "not in list" not in worker.plain_error(ValueError("'z9' is not in list"))      # a program's error, not words for a player
    msg = worker.plain_error(RuntimeError("cuda exploded at 0x7f"))
    assert "0x7f" not in msg and "something went wrong while reviewing this game" in msg and "send the game again" in msg


def test_the_page_script_plays_a_whole_game_without_a_false_game_over():
    """The extension's own page script, run against a scripted lichess page (tests/ext_harness.js): seven seconds of
    stopped clocks in mid-game and a time scramble must not end the game early. Nothing is added to the page and
    nothing is handed over until the real end, and then exactly once."""
    import json
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(EXT.parent / "tests" / "ext_harness.js"), str(EXT / "content.js")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-400:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert not got["errors"], got["errors"]
    assert got["positions_recorded"] == got["positions_shown"]                       # every position of the game was recorded
    assert got["game_over_declared"] == 1 and got["resumed"] == 0                    # once, at the real end
    assert got["added_to_page_before_the_end"] == 0 and got["handed_over_before_the_end"] == 0
    assert got["handed_over_in_all"] == 1 and got["first_hand_over_s_after_the_end"] is not None
    assert got["sending_card_before_hand_over"]  # "Sending your game…" is on the page before the recording goes: feedback at once


def test_a_game_that_never_started_is_not_asked_about_or_sent():
    """Aborted or abandoned before both sides had moved: no "Review this game?" card, nothing handed over."""
    import json
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(EXT.parent / "tests" / "ext_harness.js"), str(EXT / "content.js"), "aborted"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-400:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert not got["errors"], got["errors"]
    assert got["handed_over_in_all"] == 0 and got["asked"] == 0 and got["added_to_page"] == 0


def test_a_bullet_game_is_not_asked_about_kept_or_sent():
    """Bullet is never reviewed: at its end no card goes on the page, and nothing is handed to the extension to keep or send."""
    import json
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(EXT.parent / "tests" / "ext_harness.js"), str(EXT / "content.js"), "bullet"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-400:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert not got["errors"], got["errors"]
    assert got["game_over_declared"] == 1
    assert got["handed_over_in_all"] == 0 and got["asked"] == 0 and got["added_to_page_in_all"] == 0


def test_stepping_through_the_moves_after_the_game_does_not_ask_or_send_again():
    """After the end the board changes as the player looks back over the game: one "Review this game?", one hand-over."""
    import json
    import shutil
    import subprocess
    import pytest
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(EXT.parent / "tests" / "ext_harness.js"), str(EXT / "content.js"), "browse"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-400:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    assert not got["errors"], got["errors"]
    assert got["game_over_declared"] == 1 and got["resumed"] == 0
    assert got["handed_over_in_all"] == 1 and got["asked"] == 1


def test_sending_a_game_says_so_at_once_with_the_status_button_greyed_out():
    """Clicking "Review it" (or the automatic send) puts a card on the page straight away, before the recording is
    packed and sent; its "View review status" button can't be clicked until the game has arrived."""
    src = (EXT / "content.js").read_text(encoding="utf-8")
    up = _fn(src, "uploadGame")
    assert up.index("sentCard({ sending: true })") < up.index("withAudio(") < up.index("type: 'upload'")
    card = _fn(src, "sentCard")
    assert "Sending your game" in card and 'class="wait" disabled' in card and "View review status" in card
