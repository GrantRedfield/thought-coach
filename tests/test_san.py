"""The waiting page's board: its own small script (deploy/site/live/san.js) plays a game's moves into positions. It is
checked here against the chess library, move for move, over random games (which reach under-promotions, en passant,
castling both ways, pinned pieces that settle which knight or rook is meant)."""
import json
import random
import shutil
import subprocess
from pathlib import Path

import chess
import pytest

ROOT = Path(__file__).resolve().parent.parent
RUN = """require(process.argv[1]); const cases = JSON.parse(require('fs').readFileSync(0, 'utf8')); let bad = 0;
for (const c of cases) { const l = globalThis.tcLine(c.moves); if (l.length !== c.pl.length || l.some((x, i) => x.placement !== c.pl[i])) bad++; }
console.log(JSON.stringify({ games: cases.length, bad }));"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node to run the page's script")
def test_the_waiting_page_plays_a_game_into_the_same_positions_as_the_chess_library():
    rng, cases = random.Random(7), []
    for _ in range(120):
        b, sans, pls = chess.Board(), [], [chess.Board().board_fen()]
        while not b.is_game_over() and len(sans) < 200:
            m = rng.choice(list(b.legal_moves))
            sans.append(b.san(m))
            b.push(m)
            pls.append(b.board_fen())
        cases.append({"moves": " ".join(sans), "pl": pls})
    out = subprocess.run(["node", "-e", RUN, str(ROOT / "deploy" / "site" / "live" / "san.js")], input=json.dumps(cases),
                         capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == {"games": 120, "bad": 0}
