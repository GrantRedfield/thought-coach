// Two things every page of the site carries.
// 1. "Report a problem": a small tab on the right edge. It opens a short form and sends what you write, with the
//    page (and the card or tab) you were on, to the same private inbox as the feedback page.
// 2. Signed in? A way back to your own Thought Coach page (/u/<you>/): in the page's navigation where there is one,
//    otherwise a small pill. Pages that already link there, and the front page (which handles it itself), are left alone.
(() => {
  if (window.tcSite) return;
  window.tcSite = true;

  // ---- 1. report a problem
  const css = document.createElement('style');
  css.textContent = `
.tc-rep { position:fixed; z-index:65; right:0; top:42%; transform:translateY(-50%) rotate(180deg); writing-mode:vertical-rl; padding:12px 7px; border:1px solid #ffffff30; border-right:0;
  border-radius:0 10px 10px 0; background:#1d1d1be8; color:#e8e7e2; font:600 12.5px system-ui, sans-serif; letter-spacing:.02em; cursor:pointer; box-shadow:-4px 6px 18px #0007; }
.tc-rep:hover, .tc-rep:focus-visible { background:#e8590c; color:#fff; outline:none; }
/* phones: the side tab sat over the page's right edge, so it becomes a small button low in the corner, clear of the bottom bar */
@media (max-width:700px) { .tc-rep { top:auto !important; bottom:calc(86px + env(safe-area-inset-bottom)) !important; right:10px !important; transform:none !important;
  writing-mode:horizontal-tb !important; width:38px; height:38px; padding:0 !important; border:1px solid #ffffff40 !important; border-radius:50% !important; font-size:0 !important;
  line-height:0 !important; overflow:hidden; opacity:.85; display:grid; place-items:center; } .tc-rep::before { content:"!"; font-size:17px; line-height:1; font-weight:800; } }
dialog.tc-repd { border:1px solid #3a3a36; border-radius:18px; background:#1b1b19; color:#f0efec; padding:0; width:min(460px, calc(100vw - 24px)); font:15px/1.45 system-ui, sans-serif; }
dialog.tc-repd::backdrop { background:#000a; } .tc-repd form { padding:20px; display:grid; gap:12px; }
.tc-repd h2 { margin:0; font-size:20px; text-transform:none; letter-spacing:0; color:#f0efec; } .tc-repd p { margin:0; color:#c3c2b7; font-size:14px; }
.tc-repd label { display:flex; gap:9px; align-items:center; min-height:34px; } .tc-repd textarea { font:inherit; min-height:110px; padding:10px 12px; border-radius:12px; border:1px solid #3a3a36;
  background:#121211; color:#f0efec; resize:vertical; } .tc-repd .row { display:flex; gap:8px; flex-wrap:wrap; }
.tc-repd button { font:inherit; font-weight:700; padding:10px 18px; border-radius:12px; border:1px solid #3a3a36; background:#ffffff10; color:#f0efec; cursor:pointer; min-height:44px; }
.tc-repd button.go { background:#e8590c; border-color:#e8590c; color:#fff; } .tc-repd .msg { min-height:20px; font-size:14px; } .tc-repd .msg.ok { color:#8ce99a; } .tc-repd .msg.err { color:#ffa8a8; }
@media (max-width:640px) { .tc-rep { padding:9px 5px; font-size:11.5px; top:34%; opacity:.9; } }
@media print { .tc-rep { display:none; } }`;
  const tab = document.createElement('button');
  tab.type = 'button'; tab.className = 'tc-rep'; tab.textContent = 'Report a problem'; tab.setAttribute('aria-haspopup', 'dialog');
  const dlg = document.createElement('dialog');
  dlg.className = 'tc-repd'; dlg.setAttribute('aria-label', 'Report a problem');
  dlg.innerHTML = `<form method="dialog"><h2>Something not right?</h2>
<p>Tell us what looks wrong, confusing or broken on this page. We also get which page you were on. Signed-in players are named; nothing else about you is kept.</p>
<label><input type="radio" name="tc-reason" value="bug" checked> Something is wrong or confusing</label>
<label><input type="radio" name="tc-reason" value="idea"> An idea or a request</label>
<label><input type="radio" name="tc-reason" value="other"> Something else</label>
<textarea maxlength="2000" aria-label="What's not right?" placeholder="What did you expect, and what did you see?"></textarea>
<p class="msg" role="status"></p>
<div class="row"><button type="button" class="go" data-send>Send</button><button type="button" data-close>Close</button></div></form>`;
  const where = () => {
    let at = location.pathname + location.hash;
    const card = document.querySelector('.slide.on');  // a story: which card is showing
    const h = card && card.querySelector('h2, h1');
    if (h) at += ' | card: ' + h.textContent.trim();
    return at.slice(0, 200);
  };
  const ready = () => {
    document.head.appendChild(css); document.body.appendChild(tab); document.body.appendChild(dlg);
    const msg = dlg.querySelector('.msg'), text = dlg.querySelector('textarea');
    tab.addEventListener('click', () => { msg.textContent = ''; msg.className = 'msg'; dlg.showModal ? dlg.showModal() : dlg.setAttribute('open', ''); text.focus(); });
    dlg.querySelector('[data-close]').addEventListener('click', () => dlg.close ? dlg.close() : dlg.removeAttribute('open'));
    dlg.querySelector('[data-send]').addEventListener('click', async () => {
      const comment = text.value.trim();
      if (comment.length < 3) { msg.className = 'msg err'; msg.textContent = 'Please write a few words.'; return; }
      try {
        const r = await fetch('/api/feedback', { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kind: 'general', reason: dlg.querySelector('input[name=tc-reason]:checked').value, comment, page: where() }) });
        if (!r.ok) throw new Error();
        msg.className = 'msg ok'; msg.textContent = 'Thanks: it has been received and will be read.'; text.value = '';
      } catch (e) { msg.className = 'msg err'; msg.textContent = "That didn't send. Please try again in a moment."; }
    });
  };
  // not on the home page (a first visit has nothing to report, and the tab sat over the film) or the feedback page itself
  if (!/^\/((feedback\/?)?(index\.html)?)$/.test(location.pathname)) (document.body ? ready() : addEventListener('DOMContentLoaded', ready));

  // ---- 2. a way back to your own page
  fetch('/api/me', { cache: 'no-store' }).then((r) => r.json()).then((me) => {
    if (!me || !me.signed_in || !me.home) return;
    const home = me.home, here = location.pathname.replace(/index\.html$/, '').replace(/\/?$/, '/');
    // signed in, the Thought Coach name in the corner leads to your own page, not the public front page
    document.querySelectorAll('.brand a, a.sbrand, a.brand, a.sb-home').forEach((b) => {
      try { if (new URL(b.href, location.href).pathname === '/') { b.href = home; b.title = 'Your Thought Coach home'; b.dataset.tcBrand = '1'; } } catch (e) {}
    });
    // which kind of page a signed-in player opens (the kind only: never which game, or anything on it). Off in Settings.
    if (me.usage !== false) {
      const PANEL = { form: 'progress' };
      const kind = () => {
        const p = location.pathname.replace(/index\.html$/, '');
        const m = /^\/u\/[^/]+\/(.*)$/.exec(p);
        if (m) {
          if (/^games\/[^/]+\/story/.test(m[1])) return 'story';
          if (/^games\/[^/]+/.test(m[1])) return 'review';
          const h = location.hash.replace(/^#/, '').split('/').map((x) => x.replace(/[^a-z]/g, '').slice(0, 14));
          const a = PANEL[h[0]] || h[0] || 'home';
          return /^(home|progress|profile|games|training|discoveries)$/.test(a) ? a + (h[1] && h[1].length > 1 ? '/' + h[1] : '') : 'home';
        }
        const top = (p.split('/')[1] || 'public').toLowerCase();
        return /^(puzzles|training|learn|research|start|live|sample|questions|feedback|public)$/.test(top) ? top : 'other';
      };
      let last = null;
      const send = () => { const k = kind(); if (k === last) return; last = k;
        fetch('/api/view', { method: 'POST', credentials: 'same-origin', keepalive: true, body: JSON.stringify({ page: k }) }).catch(() => {}); };
      send(); addEventListener('hashchange', send);
      // said once, where it will be seen: this is new, and it can be switched off
      let told = true; try { told = !!localStorage.getItem('tc-usage-note'); } catch (e) {}
      if (!told && /^\/u\//.test(location.pathname)) {
        const n = document.createElement('div');
        n.setAttribute('role', 'status');
        n.style.cssText = 'position:fixed;z-index:80;left:50%;bottom:76px;transform:translateX(-50%);width:min(92vw,620px);box-sizing:border-box;padding:12px 16px;'
          + 'border-radius:14px;background:#26221f;border:1px solid #ffffff30;color:#eee;font:14.5px/1.4 system-ui,sans-serif;box-shadow:0 10px 30px #000a;display:flex;gap:12px;align-items:center';
        n.innerHTML = '<span style="flex:1">New: while you are signed in, Thought Coach counts which kinds of page you open, to see what is useful. '
          + 'Never what is on them. <a href="/start#sharing" style="color:#ffb067">Switch it off in Settings</a>.</span>'
          + '<button type="button" style="flex:none;min-height:38px;padding:6px 16px;border-radius:10px;border:0;background:#e8590c;color:#fff;font:inherit;font-weight:700;cursor:pointer">OK</button>';
        n.querySelector('button').onclick = () => { try { localStorage.setItem('tc-usage-note', '1'); } catch (e) {} n.remove(); };
        document.body.appendChild(n);
      }
    }
    if (me.admin && !document.querySelector('a[href="/api/admin"]')) {  // admins get a way to the admin page from the app's sidebar
      const s = document.querySelector("aside.side a.slink[href='/start']");
      if (s) { const ad = s.cloneNode(true); ad.href = '/api/admin'; const t = ad.querySelector('span'); if (t) t.textContent = 'Admin'; s.parentNode.insertBefore(ad, s); }
      // and a button at the top of every page: in the public pages' bar, or in the corner of the app
      const bar = document.querySelector('nav.top'), top = document.createElement('a');
      top.href = '/api/admin'; top.textContent = 'Admin'; top.title = 'Queues, waits, players and page views';
      if (bar) {
        top.className = 'link'; top.style.cssText = 'font-weight:700;color:#fff;background:#e8590c;padding:6px 14px;border-radius:999px;text-decoration:none;white-space:nowrap';
        const before = bar.querySelector('.navcta, .sb-go, .btn'); before ? bar.insertBefore(top, before) : bar.appendChild(top);
      } else if (s && innerWidth >= 900) {
        top.style.cssText = 'position:fixed;z-index:60;top:14px;right:20px;padding:9px 18px;border-radius:999px;font:700 15px system-ui,sans-serif;'
          + 'color:#fff;background:#e8590c;text-decoration:none;box-shadow:0 4px 14px #0007';
        document.body.appendChild(top);
      }
    }
    if (location.pathname === '/') return;
    if (here === home) return;
    const same = (a) => { try { return new URL(a.href, location.href).pathname.replace(/\/?$/, '/') === home; } catch (e) { return false; } };
    if ([...document.querySelectorAll('a[href]')].some((a) => !a.dataset.tcBrand && same(a) && a.offsetParent !== null)) return;
    const a = document.createElement('a');
    a.href = home; a.textContent = 'My dashboard'; a.title = 'Open your Thought Coach dashboard';
    const nav = document.querySelector('nav.top, nav.samplebar, .tcs');
    if (nav) {
      a.className = 'link tc-mine';
      a.style.cssText = 'font-weight:700;color:#ffb067;text-decoration:none;white-space:nowrap';
      const before = nav.querySelector('.navcta, .sb-go, .btn');
      before ? nav.insertBefore(a, before) : nav.appendChild(a);
      return;
    }
    a.className = 'tc-mine';
    a.style.cssText = 'position:fixed;z-index:70;top:10px;left:50%;transform:translateX(-50%);padding:7px 14px;border-radius:999px;'
      + 'font:700 13.5px system-ui,sans-serif;color:#fff;background:#1b1b19e6;border:1px solid #ffffff38;text-decoration:none;'
      + 'box-shadow:0 6px 20px #0008;white-space:nowrap';
    document.body.appendChild(a);
  }).catch(() => {});
})();
