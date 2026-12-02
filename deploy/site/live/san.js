// Plays a game's moves, as lichess writes them ("e4 e5 Nf3 Nc6 ..."), into the position after each one, so the waiting
// page can show the player their own game on a board before any engine verdict exists.
//
//   tcLine("e4 e5 Nf3")  ->  [{ ply: 0, placement: "rnbqkbnr/..." }, { ply: 1, san: "e4", white: true, from: "e2", to: "e4", placement }, ...]
//
// It trusts that the moves are legal (they come from a finished game) and only works out which piece is meant. It stops
// at the first move it cannot place and returns what it has: the page then offers the positions up to there.
(function (root) {
  const START = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR';
  const parse = (pl) => { const b = []; for (const ch of pl.replace(/\//g, '')) { if (/\d/.test(ch)) { for (let i = 0; i < +ch; i++) b.push(''); } else b.push(ch); } return b; };
  const show = (b) => { let out = ''; for (let r = 0; r < 8; r++) { let n = 0;
    for (let f = 0; f < 8; f++) { const p = b[r * 8 + f]; if (!p) n++; else { if (n) out += n; n = 0; out += p; } }
    if (n) out += n; if (r < 7) out += '/'; } return out; };
  const sq = (name) => (8 - +name[1]) * 8 + (name.charCodeAt(0) - 97);
  const name = (i) => 'abcdefgh'[i % 8] + (8 - (i >> 3));
  const isW = (p) => p === p.toUpperCase();

  function reaches(b, from, to) {   // a knight, bishop, rook, queen or king on `from` attacks `to`
    const p = b[from].toUpperCase(), fr = from >> 3, ff = from % 8, tr = to >> 3, tf = to % 8, dr = tr - fr, df = tf - ff;
    if (!dr && !df) return false;
    if (p === 'N') return Math.abs(dr * df) === 2;
    if (p === 'K') return Math.max(Math.abs(dr), Math.abs(df)) === 1;
    const straight = dr === 0 || df === 0, diag = Math.abs(dr) === Math.abs(df);
    if ((p === 'B' && !diag) || (p === 'R' && !straight) || (p === 'Q' && !diag && !straight) || !'BRQ'.includes(p)) return false;
    const sr = Math.sign(dr), sf = Math.sign(df);
    for (let r = fr + sr, f = ff + sf; r !== tr || f !== tf; r += sr, f += sf) if (b[r * 8 + f]) return false;
    return true;
  }
  function inCheck(b, white) {
    const k = b.indexOf(white ? 'K' : 'k'); if (k < 0) return false;
    for (let i = 0; i < 64; i++) { const p = b[i]; if (!p || isW(p) === white) continue;
      if (p.toUpperCase() === 'P') { if ((k >> 3) === (i >> 3) + (white ? 1 : -1) && Math.abs(k % 8 - i % 8) === 1) return true; }
      else if (reaches(b, i, k)) return true; }
    return false;
  }
  function play(b, san, white) {
    const s = san.replace(/[+#?!]/g, ''), n = b.slice();
    if (/^[O0]-[O0](-[O0])?$/.test(s)) { const r = white ? 56 : 0, long = s.length > 3, k = white ? 'K' : 'k', rook = white ? 'R' : 'r';
      if (b[r + 4] !== k) return null;
      n[r + 4] = ''; n[r + (long ? 0 : 7)] = ''; n[r + (long ? 2 : 6)] = k; n[r + (long ? 3 : 5)] = rook;
      return { b: n, from: r + 4, to: r + (long ? 2 : 6) }; }
    const m = /^([NBRQK])?([a-h])?([1-8])?x?([a-h][1-8])(?:=?([NBRQ]))?$/.exec(s); if (!m) return null;
    const to = sq(m[4]);
    if (!m[1]) {   // a pawn
      const pawn = white ? 'P' : 'p', back = white ? 8 : -8; let from;
      if (s.includes('x')) { if (!m[2]) return null; from = ((to >> 3) + (white ? 1 : -1)) * 8 + (m[2].charCodeAt(0) - 97);
        if (!b[to]) n[(from >> 3) * 8 + to % 8] = ''; }   // en passant: the pawn taken stands beside, not on the square
      else { from = to + back; if (b[from] !== pawn) from = to + 2 * back; }
      if (from < 0 || from > 63 || b[from] !== pawn) return null;
      n[from] = ''; n[to] = m[5] ? (white ? m[5] : m[5].toLowerCase()) : pawn; return { b: n, from, to };
    }
    const piece = white ? m[1] : m[1].toLowerCase();
    let from = [];
    for (let i = 0; i < 64; i++) if (b[i] === piece && (!m[2] || 'abcdefgh'[i % 8] === m[2]) && (!m[3] || String(8 - (i >> 3)) === m[3]) && reaches(b, i, to)) from.push(i);
    if (from.length > 1) from = from.filter((i) => { const t = b.slice(); t[i] = ''; t[to] = piece; return !inCheck(t, white); });   // one of them is pinned
    if (from.length !== 1) return null;
    n[from[0]] = ''; n[to] = piece; return { b: n, from: from[0], to };
  }
  root.tcLine = (moves) => {
    let b = parse(START); const out = [{ ply: 0, placement: START }];
    for (const san of String(moves || '').trim().split(/\s+/).filter(Boolean)) {
      const white = out.length % 2 === 1, r = play(b, san, white); if (!r) break;
      b = r.b; out.push({ ply: out.length, san, white, n: Math.ceil(out.length / 2), from: name(r.from), to: name(r.to), placement: show(b) });
    }
    return out;
  };
})(typeof window !== 'undefined' ? window : globalThis);
