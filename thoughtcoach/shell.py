"""The signed-in app's frame: a sidebar on wide screens, a bottom bar on phones, and the shared look of its pages.

Five destinations, each answering one question: Home (what next?), Progress (am I deciding better?), Thinking Profile
(how do I think, and when does it work?), Games (what happened?), Training (what do I practice?). Everything else
(master moments, discoveries, learning, research, the account) is secondary and stays out of their way.
"""

from __future__ import annotations

import html

_I = lambda d: (f"<svg viewBox='0 0 24 24' width='20' height='20' fill='none' stroke='currentColor' stroke-width='1.9' "  # noqa: E731
                f"stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>{d}</svg>")
ICON = {
    "home": _I("<path d='M3 11l9-7 9 7'/><path d='M5 10v10h14V10'/>"),
    "form": _I("<path d='M4 19V5'/><path d='M4 19h16'/><path d='M7 15l4-4 3 3 5-6'/>"),
    "profile": _I("<circle cx='12' cy='12' r='9'/><path d='M12 3v18M3 12h18'/><circle cx='16' cy='15.5' r='1.6' fill='currentColor'/>"),
    "games": _I("<rect x='4' y='4' width='16' height='16' rx='2'/><path d='M4 12h16M12 4v16'/>"),
    "training": _I("<circle cx='12' cy='12' r='9'/><circle cx='12' cy='12' r='5'/><circle cx='12' cy='12' r='1.2' fill='currentColor'/>"),
    "puzzles": _I("<path d='M9 4h6v3a2 2 0 1 0 4 0h1v6h-3a2 2 0 1 0 0 4h3v3H4v-6h3a2 2 0 1 0 0-4H4V4h5'/>"),
    "discoveries": _I("<path d='M12 3l2.4 5.6L20 9.3l-4.3 3.9 1.3 5.8L12 16l-5 3 1.3-5.8L4 9.3l5.6-.7z'/>"),
    "learn": _I("<path d='M4 5h7a3 3 0 0 1 3 3v12a2 2 0 0 0-2-2H4z'/><path d='M20 5h-3a3 3 0 0 0-3 3'/><path d='M20 5v13h-4'/>"),
    "research": _I("<path d='M9 3v6l-5 9a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-5-9V3'/><path d='M8 3h8'/>"),
    "settings": _I("<circle cx='12' cy='12' r='3'/><path d='M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2'/>"),
    "help": _I("<circle cx='12' cy='12' r='9'/><path d='M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 1-1 1.7'/><circle cx='12' cy='17' r='.6' fill='currentColor'/>"),
    "share": _I("<circle cx='6' cy='12' r='2.5'/><circle cx='18' cy='6' r='2.5'/><circle cx='18' cy='18' r='2.5'/><path d='M8.2 11l7.6-4M8.2 13l7.6 4'/>"),
    "play": _I("<path d='M7 4l13 8-13 8z'/>"),
    "out": _I("<path d='M15 4h4v16h-4'/><path d='M10 8l-4 4 4 4M6 12h10'/>"),
    "more": _I("<circle cx='5' cy='12' r='1.6' fill='currentColor'/><circle cx='12' cy='12' r='1.6' fill='currentColor'/><circle cx='19' cy='12' r='1.6' fill='currentColor'/>"),
    "side": _I("<rect x='3' y='4' width='18' height='16' rx='2'/><path d='M9 4v16'/>"),
}
PRIMARY = [("home", "Home", "Home"), ("form", "Progress", "Progress"), ("profile", "Thinking Profile", "Profile"),
           ("games", "Games", "Games"), ("training", "Training", "Training")]


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _tab(key: str, label: str, cls: str = "") -> str:
    return (f"<button type='button' class='tab {cls}' data-tab='{key}' aria-selected='{'true' if key == 'home' else 'false'}'>"
            f"{ICON[key]}<span>{_e(label)}</span></button>")


def _link(href: str, icon: str, label: str, attrs: str = "") -> str:
    return f"<a class='slink' href='{_e(href)}' {attrs}>{ICON[icon]}<span>{_e(label)}</span></a>"


def frame(main: str, owner: str | None, share_button: str = "", guide: str = "/questions") -> str:
    """The page body around `main` (the destinations' panels)."""
    primary = "".join(_tab(k, label) for k, label, _ in PRIMARY)
    second = (_link("/puzzles/", "puzzles", "Master Moments") + _tab("discoveries", "Discoveries", "sub")
              + _link("/learn", "learn", "Learn") + _link("/research", "research", "Research"))
    account = ((f"<p class='swho' title='Signed in'>{_e(owner)}</p>" + _link("/start", "settings", "Settings")
                + (f"<span class='sshare'>{share_button}</span>" if share_button else "")
                + _link("/feedback", "help", "Help and feedback") + _link("/api/logout", "out", "Sign out")) if owner else
               _link(guide, "learn", "The four questions"))
    side = (f"<aside class='side' aria-label='Thought Coach'><div class='shead'><a class='sbrand' href='/'><img src='/icon.svg' alt='' width='26' height='26'>"
            f"<span>Thought Coach</span></a><button type='button' class='sfold' aria-label='Collapse the sidebar' title='Collapse the sidebar'>{ICON['side']}</button></div>"
            f"<nav class='snav' role='tablist' aria-label='Main'>{primary}</nav>"
            f"<a class='splay' href='https://lichess.org/'>{ICON['play']}<span>Play on Lichess</span></a>"
            f"<nav class='snav second' aria-label='More'>{second}</nav><div class='sfoot'>{account}</div></aside>")
    bottom = ("<nav class='bbar' role='tablist' aria-label='Main'>" + "".join(_tab(k, short) for k, _, short in PRIMARY) + "</nav>")
    menu = (f"<details class='mmenu'><summary aria-label='More'>{ICON['more']}</summary><div class='mm'>"
            f"<a href='https://lichess.org/'>Play on Lichess</a><a href='/puzzles/'>Master Moments</a>"
            f"<button type='button' data-open-tab='discoveries'>Discoveries</button><a href='{_e(guide)}'>Learn</a><a href='/research'>Research</a>"
            + ("<button type='button' data-share-proxy>Sharing</button>" if owner and share_button else "")
            + (f"<a href='/start'>Settings</a><a href='/feedback'>Help and feedback</a><a href='/api/logout'>Sign out ({_e(owner)})</a>" if owner else "")
            + "</div></details>")
    top = (f"<header class='mtop'><a class='sbrand' href='/'><img src='/icon.svg' alt='' width='24' height='24'><span>Thought Coach</span></a>"
           f"<span class='sp'></span>{menu}</header>")
    return f"<div class='app'>{side}<div class='main'>{top}{main}</div></div>{bottom}"


CSS = """
/* ---- the frame */
body { padding:0 !important; } .app { display:grid; grid-template-columns:232px minmax(0, 1fr); min-height:100vh; }
.app.narrow { grid-template-columns:68px minmax(0, 1fr); }
/* the content area is fluid: it grows with the window (and when the sidebar folds) up to 1560px, with 24-48px margins */
.main { padding:22px clamp(20px, 2.2vw, 40px) 56px; min-width:0; } .main > .wrap, .main .panel { max-width:min(1720px, 100%); margin:0 auto; }
:root[data-theme='dark'] { --muted:#a3a299; }
.side { background:var(--side, #171716); position:sticky; top:0; align-self:start; height:100vh; display:flex; flex-direction:column; gap:6px; padding:16px 12px;
  border-right:1px solid var(--line); background:color-mix(in srgb, var(--card) 70%, var(--bg)); overflow-y:auto; box-sizing:border-box; }
.shead { display:flex; align-items:center; justify-content:space-between; gap:6px; margin:0 0 12px; }
.sbrand { display:flex; align-items:center; gap:10px; font-weight:800; font-size:16.5px; color:var(--fg); text-decoration:none; white-space:nowrap; }
.sfold { all:unset; cursor:pointer; color:var(--muted); padding:6px; border-radius:8px; display:grid; } .sfold:hover { color:var(--fg); background:color-mix(in srgb, var(--fg) 8%, transparent); }
.sfold:focus-visible, .side .tab:focus-visible, .slink:focus-visible, .bbar .tab:focus-visible { outline:2px solid #ffc078; outline-offset:2px; }
.snav { display:grid; gap:2px; } .snav.second { margin-top:14px; padding-top:12px; border-top:1px solid var(--line); }
.side .tab, .slink { all:unset; box-sizing:border-box; display:flex; align-items:center; gap:12px; padding:10px 12px; border-radius:10px; cursor:pointer;
  font-size:15px; font-weight:600; color:var(--fg2); min-height:44px; width:100%; white-space:nowrap; text-decoration:none; }
.side .tab svg, .slink svg { flex:none; } .side .tab:hover, .slink:hover { color:var(--fg); background:color-mix(in srgb, var(--fg) 7%, transparent); }
.side .tab[aria-selected='true'] { color:var(--fg); background:color-mix(in srgb, var(--c-action) 20%, transparent); box-shadow:inset 3px 0 0 var(--c-action); }
.side .tab.sub, .snav.second .slink { font-size:14px; font-weight:500; min-height:40px; padding:8px 12px; }
.splay { display:flex; align-items:center; justify-content:center; gap:8px; margin:12px 0 0; padding:11px 12px; border-radius:12px; font-weight:800; font-size:14.5px;
  color:#fff; background:var(--c-action); text-decoration:none; white-space:nowrap; min-height:44px; box-sizing:border-box; } .splay svg { width:15px; height:15px; fill:currentColor; }
.sfoot { margin-top:auto; padding-top:12px; border-top:1px solid var(--line); display:grid; gap:2px; }
.sfoot .slink { font-size:13.5px; font-weight:500; min-height:38px; padding:7px 12px; } .swho { margin:0 0 2px; padding:0 12px; font-size:12.5px; color:var(--muted); overflow:hidden; text-overflow:ellipsis; }
.sshare .share-btn { all:unset; box-sizing:border-box; display:flex; align-items:center; gap:12px; padding:7px 12px; border-radius:10px; cursor:pointer; font-size:13.5px;
  font-weight:500; color:var(--fg2); min-height:38px; width:100%; } .sshare .share-btn[hidden] { display:none; } .sshare .share-btn:hover { color:var(--fg); background:color-mix(in srgb, var(--fg) 7%, transparent); }
.sshare .share-btn svg { width:20px; height:20px; fill:none; stroke:currentColor; stroke-width:1.9; flex:none; }
.app.narrow .side { padding:16px 8px; } .app.narrow .side .tab span, .app.narrow .slink > span, .app.narrow .sbrand span, .app.narrow .splay span,
.app.narrow .swho, .app.narrow .sshare .share-btn span { display:none; } .app.narrow .sshare .share-btn { justify-content:center; padding:7px 0; } .app.narrow .shead { flex-direction:column; } .app.narrow .side .tab, .app.narrow .slink { justify-content:center; padding:10px 0; }
.mtop, .bbar { display:none; }
/* ---- phones and small tablets: a top strip, a bottom bar, one thing at a time */
@media (max-width:999px) {
  .app, .app.narrow { display:block; } .side { display:none; } .main { padding:10px 14px calc(84px + env(safe-area-inset-bottom)); }
  .mtop { display:flex; align-items:center; gap:10px; margin:0 0 12px; min-height:44px; } .mtop .sp { flex:1; }
  .mmenu { position:relative; } .mmenu > summary { list-style:none; cursor:pointer; padding:10px; border-radius:10px; color:var(--fg2); display:grid; }
  .mmenu > summary::-webkit-details-marker { display:none; } .mmenu[open] > summary { background:color-mix(in srgb, var(--fg) 9%, transparent); color:var(--fg); }
  .mm { position:absolute; right:0; top:48px; z-index:30; min-width:230px; display:grid; padding:6px; border-radius:14px; background:var(--card); border:1px solid var(--line); box-shadow:0 16px 40px #000a; }
  .mm a, .mm button { all:unset; box-sizing:border-box; padding:12px 14px; border-radius:9px; font-size:15px; color:var(--fg); cursor:pointer; min-height:44px; display:flex; align-items:center; }
  .mm a:hover, .mm button:hover { background:color-mix(in srgb, var(--fg) 8%, transparent); }
  .bbar { position:fixed; left:0; right:0; bottom:0; z-index:25; display:grid; grid-template-columns:repeat(5, 1fr); padding:4px 4px calc(4px + env(safe-area-inset-bottom));
    background:color-mix(in srgb, var(--card) 94%, transparent); backdrop-filter:blur(10px); border-top:1px solid var(--line); }
  .bbar .tab { all:unset; box-sizing:border-box; display:grid; justify-items:center; gap:2px; padding:7px 2px 5px; min-height:54px; cursor:pointer; color:var(--muted);
    font-size:11px; font-weight:600; border-radius:10px; } .bbar .tab[aria-selected='true'] { color:var(--c-action); }
  .bbar .tab svg { width:22px; height:22px; }
}
/* ---- the shared look: headings that lead, cards that group, labels you can read */
.ph { margin:0 0 4px; font-size:clamp(26px, 3.4vw, 36px); line-height:1.1; letter-spacing:-.015em; } .ps { margin:0 0 20px; color:var(--fg2); font-size:16px; max-width:68ch; }
/* cards keep their own height and line up along the top: no card is padded out to match its neighbour */
.cards { display:grid; gap:16px; grid-template-columns:repeat(auto-fit, minmax(min(100%, 340px), 1fr)); margin:18px 0 0; align-items:stretch; }
.card[data-card-go] { cursor:pointer; transition:border-color .15s; } .card[data-card-go]:hover, .card[data-card-go]:focus-visible { border-color:var(--line2, #505050); outline:none; }
.card { display:block; background:var(--card); border:1px solid var(--line); border-radius:18px; padding:18px 20px; color:var(--fg); text-decoration:none; min-width:0; }
a.card:hover { border-color:var(--fg2); } .card .k { margin:0 0 6px; font-size:13px; font-weight:600; color:var(--fg2); }
.card h3 { margin:0 0 6px; font-size:clamp(19px, 2vw, 22px); line-height:1.25; } .card .b { margin:0 0 10px; color:var(--fg2); font-size:15px; line-height:1.45; }
.card span.go { font-weight:700; font-size:14.5px; color:var(--c-action); } .card span.go::after { content:" ›"; }
.card .act { margin:8px 0 0; font-size:15px; } .card .links { display:flex; flex-wrap:wrap; gap:6px 16px; margin:10px 0 0; font-size:14.5px; font-weight:600; }
.card .links a, .card .links button { all:unset; cursor:pointer; color:var(--accent); }
@media (max-width:640px) { .card .links a, .card .links button { display:inline-flex; align-items:center; min-height:40px; }
  details.fold > summary, details.pcard > summary { min-height:40px; display:flex; align-items:center; } .fpw { min-height:40px; }
  .panel details:not(.fold):not(.pcard) > summary { padding-top:9px; padding-bottom:9px; } a.pplay { display:inline-flex; align-items:center; min-height:40px; }
  .mtop .sbrand { min-height:40px; display:inline-flex; align-items:center; } } .card .links a:hover, .card .links button:hover { text-decoration:underline; }
.vs { display:grid; gap:8px; margin:10px 0 8px; } .vs .r { display:grid; grid-template-columns:minmax(0, 1fr) auto; gap:4px 10px; align-items:center; }
.vs .l { font-size:13.5px; color:var(--fg2); } .vs .v { font-weight:800; font-size:17px; font-variant-numeric:tabular-nums; } .vs .v small { font-weight:500; font-size:12px; color:var(--muted); margin-left:6px; }
.vs .t { grid-column:1 / -1; height:10px; border-radius:5px; background:color-mix(in srgb, var(--fg) 8%, transparent); overflow:hidden; } .vs .t i { display:block; height:100%; border-radius:5px; background:var(--c-neutral); }
.vs .t i.hi { background:var(--c-caution); } .vs .t i.good { background:var(--c-good); }
.panel > .pempty:first-child { margin-top:0; }
/* ---- big screens: the same content, given room and a size you can read from a desk chair */
@media (min-width:1200px) {
  .cards.lead3 { grid-template-columns:minmax(0, 1.15fr) minmax(0, 1fr) minmax(0, 1fr); align-items:stretch; }
  .card { padding:18px 20px; border-radius:16px; } .card .k { font-size:13px; margin-bottom:6px; } .card h3 { font-size:clamp(19px, 1.25vw, 22px); margin-bottom:6px; }
  .card .b { font-size:15px; } .card .act { font-size:15.5px; } .card .links { font-size:15px; } .card .fine { font-size:13.5px !important; } .card span.go { font-size:15px; }
  .vs { gap:8px; margin:10px 0 8px; } .vs .l { font-size:14.5px; } .vs .v { font-size:20px; } .vs .v small { font-size:13px; } .vs .t { height:10px; border-radius:5px; }
  .u-ev { font-size:13px; } .ps { font-size:16px; margin-bottom:14px; } .ph { font-size:clamp(30px, 2vw, 36px); }
  .u-btn { font-size:15.5px; } .side .tab, .slink { font-size:15.5px; }
}
@media (min-width:1700px) { .main { padding-top:26px; } .cards { gap:16px; } }
/* Bigger monitors show more, at the same size: no automatic zoom (the browser's own zoom is the reader's to set). */
.app { min-height:100vh; }
"""

JS = """
(() => {
  // The sidebar folds to icons: by choice (remembered), and by default on narrower desktop screens.
  const app = document.querySelector('.app'), btn = document.querySelector('.sfold');
  if (!app || !btn) return;
  let saved = null; try { saved = localStorage.getItem('tc-side'); } catch (e) {}
  const set = (narrow) => { app.classList.toggle('narrow', narrow); btn.setAttribute('aria-pressed', String(narrow)); };
  set(saved === null ? innerWidth < 1240 : saved === '1');
  btn.addEventListener('click', () => { const n = !app.classList.contains('narrow'); set(n); try { localStorage.setItem('tc-side', n ? '1' : '0'); } catch (e) {} });
})();
"""
