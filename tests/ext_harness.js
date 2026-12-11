// Runs the extension's page script (extension/content.js) against a scripted stand-in for a lichess game page, on a
// clock this file controls, and prints what the script did as JSON.
//
//   node tests/ext_harness.js <path to content.js>
//
// The game it plays: an ordinary opening; seven seconds with both clocks stopped in mid-game; more moves; then a time
// scramble where the running clock blinks off between quick moves; then the real end. In a real player's game the
// stopped stretch and the scramble made an earlier version declare "game over" ten times, send the recording early
// and delete voice audio. What must be true: "game over" once, at the end; nothing added to the page before it; the
// recording handed over once.
const fs = require('fs'), vm = require('vm');
const src = fs.readFileSync(process.argv[2], 'utf8');
const SETUP = process.argv[3] === 'bullet' ? '1+0 • Rated • Bullet' : '10+0 • Rated • Rapid';   // 'bullet': the same game, as a bullet game

let now = 1_800_000_000_000;
const timers = []; let tid = 0;
const state = { placement: null, running: null, over: false, playing: true };
const sent = [], added = [], stored = {};

const piecesOf = (placement) => { const out = [], names = { p: 'pawn', n: 'knight', b: 'bishop', r: 'rook', q: 'queen', k: 'king' };
  placement.split('/').forEach((row, r) => { let f = 0; for (const ch of row) { if (/\d/.test(ch)) { f += +ch; continue; }
    const cls = [ch === ch.toUpperCase() ? 'white' : 'black', names[ch.toLowerCase()]];
    out.push({ classList: { contains: (c) => cls.includes(c) }, style: { transform: `translate(${f * 60}px, ${r * 60}px)` } }); f += 1; } });
  return out; };
const board = { offsetWidth: 480, offsetHeight: 480, querySelector: () => null, querySelectorAll: (s) => (s === 'piece' && state.placement ? piecesOf(state.placement) : []),
  getBoundingClientRect: () => ({ left: 0, top: 0, right: 480, bottom: 480, width: 480, height: 480 }), addEventListener() {} };
const wrap = { offsetWidth: 480, isConnected: true, classList: { contains: () => false }, querySelector: (s) => (s === 'cg-board' ? board : null),
  querySelectorAll: () => [], addEventListener() {} };
const el = (extra = {}) => ({ textContent: '', innerText: '', style: {}, classList: { contains: () => false, add() {}, remove() {} }, getAttribute: () => null,
  setAttribute() {}, addEventListener() {}, querySelector: () => el(), querySelectorAll: () => [], append() {}, appendChild() {}, remove() {}, focus() {}, click() {},
  parentElement: { hidden: false }, ...extra });
const document = {
  body: { append: (e) => added.push({ id: e.id, at: now }), appendChild: (e) => added.push({ id: e.id || e.tagName, at: now }), addEventListener() {} },
  head: { appendChild() {} }, addEventListener() {}, visibilityState: 'visible',
  getElementById: () => null,
  createElement: (tag) => el({ tagName: tag, id: '', attachShadow: () => el({ innerHTML: '' }) }),
  querySelector: (s) => {
    if (s === 'link[rel="canonical"]') return el({ getAttribute: () => 'https://lichess.org/SimGame1' });
    if (s === 'meta[property="og:url"]') return null;
    if (s === 'main.round, .round__app, .rclock') return el();
    if (s === '.rclock-bottom') return el({ classList: { contains: (c) => c === 'rclock-white' } });
    if (s === '.rclock.running') return state.running ? el({ classList: { contains: (c) => c === 'rclock-' + state.running } }) : null;
    if (s === '.rcontrols button.resign, .rcontrols button.abort') return state.playing ? el() : null;
    if (s === '.result-wrap, .follow-up, button.rematch') return state.over ? el() : null;
    if (s === '.game__meta .setup') return el({ textContent: SETUP });
    if (s === 'main') return el({ textContent: SETUP });
    return null; },
  querySelectorAll: (s) => (s === 'main .cg-wrap' ? [wrap] : []),
};
class FakeDate extends Date { constructor(...a) { super(...(a.length ? a : [now])); } static now() { return now; } }
const chrome = {
  runtime: { getManifest: () => ({ version: 'harness' }), getURL: (p) => p, onMessage: { addListener() {} },
    sendMessage: async (m) => { sent.push({ type: m.type, at: now, events: m.recording ? m.recording.events.length : undefined });
      return m.type === 'should_ask' ? { ask: false } : m.type === 'upload' || m.type === 'hold' ? { saved: false } : {}; } },
  storage: { local: { get: async () => ({}), set: async (o) => { Object.assign(stored, o); }, remove: async () => {} },
    sync: { get: async (d) => ({ ...d, voice_enabled: false }) }, session: { get: async (d) => d, set: async () => {} }, onChanged: { addListener() {} } },
};
const sandbox = { document, chrome, console, Date: FakeDate, JSON, Math, Map, Set, Promise, Object, Array, String, Number, RegExp, Error, Blob: class {}, URL,
  location: { pathname: '/SimGame1abcd', href: 'https://lichess.org/SimGame1abcd' }, navigator: {},
  MutationObserver: class { observe() {} disconnect() {} }, requestAnimationFrame: (f) => { f(); return 0; },
  setInterval: (f, ms) => { timers.push({ id: ++tid, f, ms, next: now + ms, every: true }); return tid; },
  setTimeout: (f, ms) => { timers.push({ id: ++tid, f, ms, next: now + (ms || 0), every: false }); return tid; },
  clearInterval: (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); },
  clearTimeout: (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); },
  addEventListener() {}, removeEventListener() {} };
sandbox.window = sandbox; sandbox.globalThis = sandbox; sandbox.self = sandbox;

const flush = () => new Promise((r) => setImmediate(r));
async function advance(ms) {   // move the clock on in 100 ms steps, running whatever falls due
  const end = now + ms;
  while (now < end) {
    now = Math.min(end, now + 100);
    for (const t of [...timers]) { if (t.next <= now && timers.includes(t)) { if (t.every) t.next += t.ms; else timers.splice(timers.indexOf(t), 1); try { t.f(); } catch (e) { errors.push(String(e)); } } }
    await flush();
  }
}
const errors = [];
const placements = Array.from({ length: 14 }, (_, i) => { const row = [...'8']; const f = i % 7 + 1;   // a rook wandering: every position differs from the last
  return `4k3/8/8/8/8/8/${i < 7 ? f + 'R' + (7 - f || '') : '8'}/${i < 7 ? '4K3' : (i % 7 ? i % 7 : '') + 'R' + (2 - 0) + 'K' + (7 - (i % 7) - 3 > 0 ? 7 - (i % 7) - 3 : '')}`; })
  .filter((p) => p.split('/').every((r) => [...r].reduce((a, c) => a + (/\d/.test(c) ? +c : 1), 0) === 8));

(async () => {
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: 'content.js' });
  await flush(); await flush();
  if (process.argv[3] === 'aborted') {   // white plays one move, black never does, and lichess ends the game
    state.placement = 'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR'; await advance(2000);
    state.placement = 'rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR'; state.running = 'black'; await advance(3000);
    state.over = true; state.playing = false; state.running = null;
    await advance(30000);
    console.log(JSON.stringify({ handed_over_in_all: sent.filter((m) => m.type === 'upload' || m.type === 'hold').length,
      asked: sent.filter((m) => m.type === 'should_ask').length, added_to_page: added.length, errors: errors.slice(0, 3) }));
    return;
  }
  let n = 0;
  const move = async (gap, blink = 0) => {
    if (blink) { state.running = null; await advance(blink); }
    state.placement = placements[n % placements.length]; state.running = n % 2 ? 'black' : 'white'; n += 1;
    await advance(gap);
  };
  state.placement = placements[placements.length - 1]; state.running = 'white'; await advance(2000);
  for (let i = 0; i < 14; i++) await move(1500);          // an ordinary opening
  state.running = null; await advance(7000);              // both clocks stopped for 7 s in mid-game
  for (let i = 0; i < 12; i++) await move(1500);
  for (let i = 0; i < 26; i++) await move(500, 350);      // a time scramble: quick moves, the clock blinking between them
  const beforeEnd = { added: added.length, uploads: sent.filter((m) => m.type === 'upload' || m.type === 'hold').length };
  state.over = true; state.playing = false; state.running = null; const endAt = now;
  await advance(30000);                                   // the real end, and half a minute after it
  if (process.argv[3] === 'browse') { for (let i = 0; i < 8; i++) { state.placement = placements[i % placements.length]; await advance(1500); } await advance(30000); }   // then stepping back through the moves
  const rec = Object.entries(stored).filter(([k]) => k.startsWith('game:')).map(([, v]) => (typeof v === 'string' ? JSON.parse(v) : v))[0] || { events: [] };
  const count = (t) => rec.events.filter((e) => e.type === t).length;
  console.log(JSON.stringify({ positions_shown: n + 1, positions_recorded: count('position'), game_over_declared: count('game_end'), resumed: count('resume'),
    added_to_page_before_the_end: beforeEnd.added, handed_over_before_the_end: beforeEnd.uploads,
    handed_over_in_all: sent.filter((m) => m.type === 'upload' || m.type === 'hold').length,
    asked: sent.filter((m) => m.type === 'should_ask').length, added_to_page_in_all: added.length,
    sending_card_before_hand_over: (() => { const c = added.find((a) => a.id === 'thoughtcoach-sent'), u = sent.find((m) => m.type === 'upload'); return !!(c && u && c.at <= u.at); })(),
    first_hand_over_s_after_the_end: (() => { const u = sent.find((m) => (m.type === 'upload' || m.type === 'hold') && m.at >= endAt); return u ? (u.at - endAt) / 1000 : null; })(),
    distinct_placements: placements.length, errors: errors.slice(0, 3) }));
})();
