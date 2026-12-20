/*
 * Casual browser password gate for the published GitHub Pages workbench.
 *
 * This is NOT security. GitHub Pages serves every file in this site publicly:
 * anyone can read the HTML, this script, and the data pack without the password.
 * The gate only hides the page from a casual visitor's screen. It makes no
 * network request and uses no server, no /api/ call, and no secret.
 *
 * Password: <word>-<formatDate(visitor's local date)>.
 * For example, with the defaults it is rubato-2026-12-16 on 2026-12-16.
 */
(function () {
  'use strict';

  // ── Change the base word and the date format here (the one place) ─────────
  var GATE = {
    word: 'rubato',
    // Uses the visitor's local date. Change this function to change the format.
    formatDate: function (d) {
      var y = d.getFullYear();
      var m = String(d.getMonth() + 1).padStart(2, '0');
      var day = String(d.getDate()).padStart(2, '0');
      return y + '-' + m + '-' + day;
    },
  };
  // ──────────────────────────────────────────────────────────────────────────

  var STORAGE_KEY = 'rubato.gate.v1';

  function passwordFor(now) {
    return GATE.word + '-' + GATE.formatDate(now || new Date());
  }

  function endOfLocalDay(now) {
    var d = now || new Date();
    return new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1).getTime() - 1;
  }

  function readExpiry() {
    try {
      var raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return 0;
      var saved = JSON.parse(raw);
      return saved && typeof saved.expiresAt === 'number' ? saved.expiresAt : 0;
    } catch (e) {
      return 0;
    }
  }

  function isOpen(now) {
    return readExpiry() > (now || new Date()).getTime();
  }

  function remember(now) {
    try {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ expiresAt: endOfLocalDay(now) })
      );
    } catch (e) {
      /* storage unavailable: the gate still opens for this page view */
    }
  }

  function unlock() {
    document.documentElement.classList.remove('gate-locked');
    var overlay = document.getElementById('gate-overlay');
    if (overlay) overlay.remove();
  }

  function addStyles() {
    if (document.getElementById('gate-style')) return;
    var style = document.createElement('style');
    style.id = 'gate-style';
    style.textContent = [
      'html.gate-locked body { visibility: hidden; }',
      '#gate-overlay { visibility: visible; position: fixed; inset: 0; z-index: 2147483647;',
      '  display: flex; align-items: center; justify-content: center; padding: 1.5rem;',
      '  background: #0d1117; color: #c9d1d9;',
      '  font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }',
      '#gate-overlay * { visibility: visible; }',
      '#gate-overlay .gate-card { width: min(100%, 22rem); background: #161b22;',
      '  border: 1px solid #30363d; border-radius: 10px; padding: 1.25rem;',
      '  box-shadow: 0 12px 40px rgba(0,0,0,0.45); }',
      '#gate-overlay h1 { margin: 0 0 0.35rem; font-size: 1.15rem; color: #f0f6fc; }',
      '#gate-overlay p { margin: 0 0 0.9rem; font-size: 0.82rem; color: #8b949e; }',
      '#gate-overlay label { display: block; font-size: 0.78rem; color: #8b949e; margin-bottom: 0.3rem; }',
      '#gate-overlay input { width: 100%; box-sizing: border-box; padding: 0.55rem 0.65rem;',
      '  border-radius: 6px; border: 1px solid #30363d; background: #0d1117; color: #c9d1d9;',
      '  font: inherit; font-size: 0.9rem; }',
      '#gate-overlay input:focus { outline: 2px solid #58a6ff; outline-offset: 1px; }',
      '#gate-overlay button { margin-top: 0.7rem; width: 100%; padding: 0.55rem 0.8rem;',
      '  border-radius: 6px; border: 1px solid #58a6ff; background: #238636; color: #f0f6fc;',
      '  font: inherit; font-size: 0.9rem; cursor: pointer; }',
      '#gate-overlay button:hover { filter: brightness(1.1); }',
      '#gate-overlay .gate-error { margin: 0.65rem 0 0; min-height: 1.2em; font-size: 0.8rem; color: #f85149; }',
    ].join('\n');
    (document.head || document.documentElement).appendChild(style);
  }

  function buildOverlay() {
    var overlay = document.getElementById('gate-overlay');
    if (overlay) return overlay;
    overlay = document.createElement('div');
    overlay.id = 'gate-overlay';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-labelledby', 'gate-title');
    overlay.innerHTML = [
      '<form class="gate-card" id="gate-form" novalidate>',
      '  <h1 id="gate-title">Rubato workbench</h1>',
      '  <p>Enter today\'s password to open the workbench.</p>',
      '  <label for="gate-password">Password</label>',
      '  <input id="gate-password" name="password" type="password" autocomplete="current-password" autocapitalize="none" spellcheck="false">',
      '  <button type="submit">Sign in</button>',
      '  <p class="gate-error" id="gate-error" role="alert" aria-live="polite"></p>',
      '</form>',
    ].join('\n');
    document.body.appendChild(overlay);
    return overlay;
  }

  function install() {
    if (isOpen()) {
      unlock();
      return;
    }
    addStyles();
    document.documentElement.classList.add('gate-locked');
    var overlay = buildOverlay();
    var form = overlay.querySelector('#gate-form');
    var input = overlay.querySelector('#gate-password');
    var error = overlay.querySelector('#gate-error');
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var now = new Date();
      if (input.value.trim() === passwordFor(now)) {
        remember(now);
        unlock();
        return;
      }
      error.textContent = 'Wrong password. Check the password and try again.';
      input.setAttribute('aria-invalid', 'true');
      input.value = '';
      input.focus();
    });
    input.addEventListener('input', function () {
      if (error.textContent) {
        error.textContent = '';
        input.removeAttribute('aria-invalid');
      }
    });
    input.focus();
  }

  // Hide the page before the body is parsed so nothing flashes; the overlay is
  // built once the body exists. A valid stored session skips the gate entirely.
  if (isOpen()) {
    unlock();
  } else {
    document.documentElement.classList.add('gate-locked');
    addStyles();
    if (document.body) {
      install();
    } else {
      document.addEventListener('DOMContentLoaded', install);
    }
  }
})();
