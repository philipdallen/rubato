"""Coaching console on a static host — no Python runner, no key.

The hosted workbench (Cloudflare Worker over R2) serves `docs/` as plain
files: there is no `/api/run`, so `test_workbench_coach_console.py` cannot
cover it. This file serves `docs/` with a plain HTTP server and proves the
whole loop still works there: the page compiles the directive, scores it,
synthesises base and coached sine audio in the browser, and saves an
approval to localStorage — with no runner, no sample library and no key.

It also pins parity: the in-page engine must produce the same compiled
revision, the same conductor sentence and (within float32 tolerance) the same
WAV samples as `tools/muse_rehearse` + `tools/muse_audio` + `tools/muse_render`.

Coverage:
  1. the page loads with no /api request and the score panel works
  2. Play base renders sine audio in the browser (a real 44.1 kHz WAV)
  3. a typed comment renders base + coached audio, the difference is explained
     and the candidate really differs from the base
  4. speech fills the box and is what gets rendered; an unsupported browser
     explains itself
  5. Approve saves in this browser and survives a reload
  6. Continue coaching writes nothing and a second comment renders
  7. the samples tier says what it needs instead of failing silently
  8. an invalid comment is rejected with no request at all
  9. every control has a real hover/focus tooltip inside the viewport
 10. the in-page engine matches the Python compiler, scorer and renderer
"""

import json
import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from qa_frontend.harness import PageSession, serve_static  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DOCS = os.path.join(REPO, "docs")
PAGE = "/workbench/coach.html"
DIRECTIVE = "phrase: quieter at bar 8"
SECOND = "rebalance: bring P4 up at bar 5"
STORAGE_KEY = "rubato.coach.v1.bwv227.1"

SPEECH_STUB = """
window.SpeechRecognition = class {
  constructor() { this.onresult = null; this.onend = null; this.onerror = null; }
  start() {
    setTimeout(() => {
      const result = [{ transcript: 'phrase: quieter at bar 8' }];
      result.isFinal = true;
      this.onresult({ resultIndex: 0, results: [result] });
      if (this.onend) this.onend();
    }, 10);
  }
  stop() { if (this.onend) this.onend(); }
};
window.webkitSpeechRecognition = window.SpeechRecognition;
"""

NO_SPEECH = """
Object.defineProperty(window, 'webkitSpeechRecognition', { value: undefined, configurable: true });
Object.defineProperty(window, 'SpeechRecognition', { value: undefined, configurable: true });
"""


@pytest.fixture(scope="module")
def site():
    """docs/ over plain HTTP: no /api, no runner, nothing to fall back to."""
    with serve_static(DOCS) as served:
        yield served


@pytest.fixture(scope="module")
def session():
    with PageSession() as ps:
        yield ps


# --- helpers ---

class Opened:
    def __init__(self, ctx, page, errors, requests):
        self.ctx = ctx
        self.page = page
        self.errors = errors
        self.requests = requests

    def close(self):
        self.ctx.close()

    def api_requests(self):
        return [u for u in self.requests if "/api/" in u]


def _open(session, site, init_script=None):
    """A fresh context (so localStorage is isolated), page loaded, score up."""
    ctx = session.browser.new_context()
    page = ctx.new_page()
    errors, requests = [], []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: requests.append(r.url))
    if init_script:
        page.add_init_script(init_script)
    page.goto(site.url + PAGE, wait_until="networkidle")
    page.wait_for_function(
        "document.getElementById('score-image').naturalWidth > 0", timeout=20000)
    page.wait_for_function(
        "!document.getElementById('render-btn').disabled", timeout=20000)
    return Opened(ctx, page, errors, requests)


def _render(page, text=None):
    if text is not None:
        page.fill("#directive-input", text)
    page.click("#render-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('rendering complete')",
        timeout=120000)
    page.wait_for_function(
        "document.getElementById('coach-audio').getAttribute('src')", timeout=20000)


WAV_SIGNATURE = """async (url) => {
  const buf = new Uint8Array(await (await fetch(url)).arrayBuffer());
  const dv = new DataView(buf.buffer);
  const n = (buf.length - 44) / 2;
  let sumAbs = 0, hash = 0;
  for (let i = 0; i < buf.length; i++) hash = (Math.imul(hash, 31) + buf[i]) | 0;
  for (let i = 0; i < n; i++) sumAbs += Math.abs(dv.getInt16(44 + i * 2, true));
  const step = 997, sample = [];
  for (let i = 0; i < n; i += step) sample.push(dv.getInt16(44 + i * 2, true));
  return {
    len: buf.length,
    riff: String.fromCharCode(buf[0], buf[1], buf[2], buf[3]),
    channels: dv.getUint16(22, true),
    rate: dv.getUint32(24, true),
    bits: dv.getUint16(34, true),
    n, sumAbs, hash, sample,
  };
}"""


def _wav(page, url):
    return page.evaluate(WAV_SIGNATURE, url)


# --- 1. the page loads on a static host ---

def test_static_page_loads_with_no_runner_and_shows_the_score(site, session):
    o = _open(session, site)
    page = o.page
    assert page.evaluate("document.getElementById('score-image').naturalWidth") > 0
    assert "bach_bwv227.1.png" in page.locator("#score-image").get_attribute("src")
    caption = page.locator("#score-caption").inner_text()
    assert "279 notes" in caption and "4 parts" in caption

    mode = page.locator("#mode-note").inner_text().lower()
    assert "runs in this browser" in mode and "saves in this browser" in mode, mode
    assert "git" in mode, mode
    assert "runner" not in mode and "python" not in mode, mode
    assert "this browser" in page.locator("#commit-btn").get_attribute("data-tip")

    steps = page.evaluate(
        "Array.from(document.querySelectorAll('#flow-steps li'))"
        ".map(li => [li.dataset.step, li.textContent.trim()])")
    assert [s[0] for s in steps] == [
        "seed", "base", "write", "render", "listen", "approve", "export"], steps
    assert all(label[0].isdigit() for _, label in steps), steps
    # The page opens on step 1 done, step 2 next.
    assert page.get_attribute("#flow-steps li[data-step='seed']", "data-state") == "done"
    assert page.get_attribute("#flow-steps li[data-step='base']", "data-state") == "current"
    assert page.get_attribute("#flow-steps li[data-step='base']", "aria-current") == "step"

    assert page.locator("#render-btn").is_enabled()
    assert page.locator("#base-play-btn").is_enabled()
    assert not o.api_requests(), f"the static page called the API: {o.api_requests()}"
    assert not o.errors, o.errors
    o.close()


# --- 2. hear the base with no key ---

def test_play_base_renders_piano_audio_in_the_browser(site, session):
    o = _open(session, site)
    page = o.page
    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=60000)
    src = page.locator("#base-audio").get_attribute("src")
    assert src.startswith("blob:"), f"base audio is not a browser render: {src}"
    sig = _wav(page, src)
    assert sig["riff"] == "RIFF" and sig["len"] > 100000
    assert sig["rate"] == 44100 and sig["channels"] == 1 and sig["bits"] == 16
    status = page.locator("#coach-status").inner_text().lower()
    assert "base" in status and "piano" in status, status
    assert page.locator("#listen-tier option[value='sine']").inner_text() == "piano (built in)"
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


def test_builtin_piano_synth_has_harmonics_decay_and_is_deterministic(site, session):
    """The hosted synth is not a plain sine: it has harmonics, decays, and
    produces identical samples on every run (no clock, no random state)."""
    o = _open(session, site)
    res = o.page.evaluate("""() => {
      const seed = { params: { tempo: { min_bpm: 120, max_bpm: 120 }, part_gains: { P1: 1 } } };
      const work = { ppq: 480, parts: [{ id: 'P1', notes: [{ pitch: 69, onset: 0, duration: 480 }] }] };
      const a = CoachEngine.renderPiano(seed, work);
      const b = CoachEngine.renderPiano(seed, work);
      const sine = CoachEngine.renderSeed(seed, work);
      let same = a.samples.length === b.samples.length;
      for (let i = 0; same && i < a.samples.length; i++) {
        if (a.samples[i] !== b.samples[i]) same = false;
      }
      const sr = a.sample_rate;
      const t0 = Math.trunc(0.08 * sr), win = Math.trunc(0.25 * sr);
      const mag = (samples, f) => {
        let re = 0, im = 0;
        for (let i = 0; i < win; i++) {
          const w = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (win - 1));
          const x = samples[t0 + i] / 32768 * w;
          const ang = 2 * Math.PI * f * i / sr;
          re += x * Math.cos(ang);
          im -= x * Math.sin(ang);
        }
        return Math.hypot(re, im);
      };
      const rms = (samples, s, e) => {
        let sum = 0;
        for (let i = s; i < e; i++) {
          const v = samples[i] / 32768;
          sum += v * v;
        }
        return Math.sqrt(sum / (e - s));
      };
      let maxAbs = 0;
      for (let i = 0; i < a.samples.length; i++) maxAbs = Math.max(maxAbs, Math.abs(a.samples[i]));
      const h1 = mag(a.samples, 440), h2 = mag(a.samples, 880), h3 = mag(a.samples, 1320);
      const s1 = mag(sine.samples, 440), s2 = mag(sine.samples, 880);
      return {
        same, n: a.samples.length, sineN: sine.samples.length,
        duration: a.duration_sec, notes: a.notes, maxAbs,
        h2OverH1: h2 / h1, h3OverH1: h3 / h1, sineH2OverH1: s2 / s1,
        early: rms(a.samples, Math.trunc(0.02 * sr), Math.trunc(0.12 * sr)),
        late: rms(a.samples, Math.trunc(0.30 * sr), Math.trunc(0.42 * sr)),
        start: Math.max(Math.abs(a.samples[0]), Math.abs(a.samples[1])),
        end: Math.abs(a.samples[a.samples.length - 1]),
      };
    }""")
    o.close()
    assert res["same"], "renderPiano is not deterministic"
    assert res["n"] == res["sineN"] >= 44100
    assert res["duration"] == 1.0 and res["notes"] == 1
    assert res["maxAbs"] > 1000
    assert res["h2OverH1"] > 0.12, f"2nd harmonic too weak: {res}"
    assert res["h3OverH1"] > 0.05, f"3rd harmonic too weak: {res}"
    assert res["sineH2OverH1"] < 0.02, f"reference sine is not pure: {res}"
    assert res["early"] > 0.01
    assert res["late"] < res["early"] * 0.6, f"note does not decay: {res}"
    assert res["start"] < 100, f"attack begins with a click: {res}"
    assert res["end"] < 50, f"release ends with a click: {res}"
    assert not o.errors, o.errors


# --- 3. comment by text, get a rendering back ---

def test_typed_comment_renders_base_and_coached_with_a_change_summary(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)

    status = page.locator("#coach-status").inner_text().lower()
    assert "complete" in status and "differs" in status, status

    summary = page.locator("#coach-summary").inner_text()
    assert "What changed" in summary
    assert "bar 8" in summary, summary
    assert "different" in summary.lower(), "the base/coached difference is not stated"
    preview = page.locator("#coach-preview").inner_text()
    assert "coverage" in preview and "gate" in preview

    base_src = page.locator("#base-audio").get_attribute("src")
    coach_src = page.locator("#coach-audio").get_attribute("src")
    assert base_src.startswith("blob:") and coach_src.startswith("blob:")
    assert base_src != coach_src
    base, coach = _wav(page, base_src), _wav(page, coach_src)
    assert base["riff"] == "RIFF" and coach["riff"] == "RIFF"
    assert abs(base["len"] - coach["len"]) < base["len"] * 0.1, (
        "a phrase dip should stretch the render a little, not rewrite it")
    assert base["hash"] != coach["hash"], (
        "the coached WAV is byte-identical to the base — the directive is not audible")
    assert base["sample"] != coach["sample"]

    rows = page.locator("#session-log .sess-row")
    assert rows.count() == 1 and "not approved" in rows.first.inner_text()
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 4. comment by speech ---

def test_speech_transcript_fills_the_box_and_is_what_renders(site, session):
    o = _open(session, site, init_script=SPEECH_STUB)
    page = o.page
    page.click("#speak-btn")
    page.wait_for_function(
        "document.getElementById('directive-input').value.includes('quieter at bar 8')",
        timeout=15000)
    assert page.locator("#directive-input").input_value() == DIRECTIVE
    _render(page)  # render exactly what speech put in the box
    assert DIRECTIVE in page.locator("#coach-summary").inner_text()
    assert DIRECTIVE in page.locator("#session-log .sess-row").first.inner_text()
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


def test_unsupported_browser_explains_speech_and_still_types(site, session):
    o = _open(session, site, init_script=NO_SPEECH)
    page = o.page
    assert page.locator("#speak-btn").is_disabled()
    hint = page.locator("#speech-hint").inner_text().lower()
    assert "chrome" in hint and "typing" in hint, hint
    assert "speech" in page.locator("#speak-btn").get_attribute("data-tip").lower()
    page.fill("#directive-input", DIRECTIVE)
    assert page.locator("#directive-input").input_value() == DIRECTIVE
    assert not o.errors, o.errors
    o.close()


# --- 5. approve on a static host ---

def test_approve_saves_in_this_browser_and_survives_a_reload(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)
    status = page.locator("#coach-status").inner_text().lower()
    assert "this browser" in status and "not" in status and "repository" in status, status
    assert "bwv227.1.hosted.1.seed.yaml" in page.locator("#coach-status").inner_text()

    stored = page.evaluate(f"JSON.parse(localStorage.getItem({STORAGE_KEY!r}))")
    assert stored["revisions"][0]["directive"] == DIRECTIVE
    assert stored["revisions"][0]["seed"]["params"], "the compiled revision was not saved"
    assert stored["rounds"][0]["approved"] is True

    options = page.locator("#seed-select option").all_inner_texts()
    assert any("bwv227.1.hosted.1.seed.yaml" in o_ for o_ in options), options
    assert page.locator("#seed-select").input_value() == "bwv227.1.hosted.1.seed.yaml"
    assert "approved" in page.locator("#session-log .sess-row .tag").first.inner_text()

    page.reload(wait_until="networkidle")
    page.wait_for_function(
        "!document.getElementById('render-btn').disabled", timeout=20000)
    options = page.locator("#seed-select option").all_inner_texts()
    assert any("bwv227.1.hosted.1.seed.yaml" in o_ for o_ in options), options
    assert page.locator("#seed-select").input_value() == "bwv227.1.hosted.1.seed.yaml"
    assert "approved" in page.locator("#session-log .sess-row .tag").first.inner_text()
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


def test_approve_updates_the_score_caption_without_a_reload(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    assert "seed bwv227.1.seed.yaml" in page.locator("#score-caption").inner_text()

    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)

    caption = page.locator("#score-caption").inner_text()
    assert "seed bwv227.1.hosted.1.seed.yaml" in caption, caption
    assert "seed bwv227.1.seed.yaml" not in caption, caption
    assert page.input_value("#seed-select") == "bwv227.1.hosted.1.seed.yaml"
    assert "coaching bwv227.1.hosted.1.seed.yaml" in page.locator("#base-note").inner_text()
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 6. continue coaching ---

def test_continue_coaching_writes_nothing_and_a_second_comment_renders(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    assert page.evaluate(f"localStorage.getItem({STORAGE_KEY!r})") is None

    page.click("#continue-btn")
    page.wait_for_timeout(400)
    assert page.evaluate(f"localStorage.getItem({STORAGE_KEY!r})") is None, (
        "Continue coaching wrote the approval state")
    assert page.locator("#directive-input").input_value() == ""
    assert page.evaluate("document.activeElement.id") == "directive-input"
    status = page.locator("#coach-status").inner_text().lower()
    assert "continuing" in status and "nothing written" in status
    rows = page.locator("#session-log .sess-row")
    assert rows.count() == 1 and "not approved" in rows.first.inner_text()

    _render(page, SECOND)
    assert page.locator("#session-log .sess-row").count() == 2
    assert "not approved" in page.locator("#session-log .sess-row").nth(1).inner_text()
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 7. the samples tier on a static host ---

def test_samples_tier_on_a_static_host_says_what_it_needs(site, session):
    """The hosted page only has the built-in piano synth."""
    o = _open(session, site)
    page = o.page
    page.select_option("#listen-tier", "samples")
    page.fill("#directive-input", DIRECTIVE)
    page.click("#render-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('samples tier')",
        timeout=20000)
    status = page.locator("#coach-status").inner_text().lower()
    assert "sample" in status and "piano" in status, status
    assert "not part of this page" in status, status
    assert "runner" not in status and "python" not in status, status
    assert "warn" in (page.locator("#coach-status").get_attribute("class") or "")
    assert page.locator("#session-log .sess-row").count() == 0, "nothing should have rendered"
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 8. invalid comments ---

def test_invalid_comment_is_rejected_without_any_request(site, session):
    o = _open(session, site)
    page = o.page
    before = len(o.requests)
    page.fill("#directive-input", "   ")
    page.click("#render-btn")
    assert "enter a directive first" in page.locator("#coach-status").inner_text()

    page.fill("#directive-input", "wobble: sideways")
    page.click("#render-btn")
    status = page.locator("#coach-status").inner_text()
    assert "wobble" in status and "not one of the five verbs" in status, status

    # A comment the compiler rejects (bar out of range) is also stopped in the
    # page, and the message says what to type instead.
    page.fill("#directive-input", "phrase: at bar 99")
    page.click("#render-btn")
    status = page.locator("#coach-status").inner_text()
    assert "Bar 99" in status and "past the end" in status and "Fix:" in status, status
    assert "1 to 20" in status, status
    assert len(o.requests) == before, f"an invalid comment made a request: {o.requests[before:]}"
    assert page.locator("#session-log .sess-row").count() == 0
    assert not o.errors, o.errors
    o.close()


def test_invalid_comment_names_the_mistake_and_clears_when_fixed(site, session):
    o = _open(session, site)
    page = o.page
    before = len(o.requests)

    cases = [
        ("wobble: sideways", ["“wobble”", "not one of the five verbs", "Fix:", "rebalance"]),
        ("rebalance: bring P9 up at bar 5", ["P9", "not a part", "Fix:", "P4"]),
        ("rebalance: up and phrase: quieter", ["Two verbs", "rebalance", "phrase", "Fix:"]),
    ]
    for text, wanted in cases:
        page.fill("#directive-input", text)
        page.click("#render-btn")
        error = page.locator("#directive-error")
        assert error.is_visible(), f"{text!r} did not show an inline error"
        message = error.inner_text()
        for bit in wanted:
            assert bit in message, (text, bit, message)
        assert page.get_attribute("#directive-input", "aria-invalid") == "true"
        assert page.locator("#coach-status").inner_text() == message

    assert len(o.requests) == before, f"an invalid comment made a request: {o.requests[before:]}"

    # Typing again clears the error; the box is usable immediately.
    page.fill("#directive-input", DIRECTIVE)
    assert page.locator("#directive-error").is_hidden()
    assert page.get_attribute("#directive-input", "aria-invalid") == "false"
    assert not o.errors, o.errors
    o.close()


# --- 9. tooltips ---

TOOLTIP_CONTROLS = [
    "#work-select", "#seed-select", "#era-select", "#directive-input", "#speak-btn",
    "#render-btn", "#dry-run-btn", "#score-btn", "#listen-btn", "#listen-tier",
    "#discard-btn", "#base-play-btn", "#compare-btn", "#commit-btn", "#continue-btn",
    "#base-audio", "#coach-audio", "#score-figure", "#export-btn", "#clear-btn",
    "#session-log .sess-row",
]


def test_every_control_has_a_real_tooltip_inside_the_viewport(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)

    tip = page.locator("#tooltip")
    vw, vh = page.evaluate("window.innerWidth"), page.evaluate("window.innerHeight")
    for sel in TOOLTIP_CONTROLS:
        control = page.locator(sel).first
        page.mouse.move(0, 0)
        page.wait_for_timeout(60)
        assert not tip.is_visible(), f"{sel}: the previous tooltip never hid"
        control.scroll_into_view_if_needed()
        control.hover()
        page.wait_for_timeout(120)
        assert tip.is_visible(), f"{sel}: no tooltip on hover"
        text = tip.inner_text().strip()
        assert len(text) > 20, f"{sel}: tooltip is not meaningful: {text!r}"
        assert text == (control.get_attribute("data-tip") or "").strip(), (
            f"{sel}: the visible tooltip is not this control's text: {text!r}")
        assert text.lower() != control.inner_text().strip().lower(), (
            f"{sel}: tooltip only repeats the label")
        box = tip.bounding_box()
        assert box, f"{sel}: tooltip has no bounding box"
        assert box["x"] >= 0 and box["y"] >= 0, f"{sel}: tooltip starts off-screen {box}"
        assert box["x"] + box["width"] <= vw + 0.5, f"{sel}: tooltip clipped right {box}"
        assert box["y"] + box["height"] <= vh + 0.5, f"{sel}: tooltip clipped bottom {box}"

    page.evaluate("document.body.setAttribute('tabindex', '-1'); document.body.focus();")
    focused = None
    for _ in range(20):
        page.keyboard.press("Tab")
        focused = page.evaluate(
            "(() => { const el = document.activeElement;"
            " return el ? {id: el.id, tip: el.getAttribute('data-tip')} : null; })()")
        if focused and focused.get("tip"):
            break
    assert focused and focused.get("tip"), "no keyboard-focusable control carries a tooltip"
    page.wait_for_timeout(120)
    assert tip.is_visible(), f"tooltip did not appear on keyboard focus ({focused})"
    assert tip.inner_text().strip(), "tooltip empty on keyboard focus"
    page.evaluate("document.getElementById('coach-audio').focus()")
    page.wait_for_timeout(80)
    assert tip.is_visible(), "audio focus did not show its tooltip"
    assert tip.inner_text().strip() == page.get_attribute("#coach-audio", "data-tip")
    page.keyboard.press("Escape")
    page.wait_for_timeout(60)
    assert not tip.is_visible(), "Escape did not hide the tooltip with an audio player focused"
    assert not o.errors, o.errors
    o.close()


# --- 10. parity with the Python path ---

PARITY_DIRECTIVES = [
    "rebalance: bring P4 up at bar 5",
    "rebalance: quieter celli 20%",
    "phrase: quieter at bar 8",
    "tempo_arch: wider 15%",
    "tempo_arch: settle",
    "rubato: more",
    "rubato: less 25%",
    "hold",
    "faster: bring P4 up",
    "rebalance: phrase at bar 2",
    "rebalance: bring P9 up",
    "phrase: at bar 99",
]


def _python_side():
    """Compile every parity directive, and render base + rubato, with Python."""
    sys.path.insert(0, os.path.join(REPO, "tools"))
    sys.path.insert(0, os.path.join(REPO, "tools", "ir"))
    import tempfile

    from muse_ir import load as load_work
    from muse_seed import load_seed
    from muse_rehearse import DirectiveError, parse_directive
    from muse_rehearse.rehearse import compile_directive, describe_directive
    from muse_audio.audio import render_seed

    seed = load_seed(open(os.path.join(REPO, "seeds", "bwv227.1.seed.yaml")).read(),
                     fmt="yaml")
    work = load_work(os.path.join(REPO, seed.provenance["source"]))
    out = {}
    for text in PARITY_DIRECTIVES:
        try:
            d = parse_directive(text, seed, work)
            cand = compile_directive(d, seed, "baroque", work)
            out[text] = {
                "ok": True,
                "summary": describe_directive(d, work),
                "candidate": {"params": cand.params,
                              "variation_points": cand.variation_points,
                              "assertions": cand.assertions},
            }
        except DirectiveError as e:
            out[text] = {"ok": False, "error": str(e)}

    tmp = tempfile.mkdtemp()
    wavs = {}
    rubato = compile_directive(parse_directive("rubato: more", seed, work), seed,
                               "baroque", work)
    for name, s in (("base", seed), ("rubato", rubato)):
        path = os.path.join(tmp, name + ".wav")
        duration, notes, digest, _lib = render_seed(work, s, path, tier="sine")
        with open(path, "rb") as fh:
            raw = fh.read()
        wavs[name] = {"duration_sec": duration, "notes": notes, "sha256": digest,
                      "sig": _signature(raw)}
    return out, wavs


def _signature(raw):
    """The same compact view the page reports, from WAV bytes."""
    n = (len(raw) - 44) // 2
    samples = struct.unpack("<%dh" % n, raw[44:])
    total = sum(abs(v) for v in samples)
    h = 0
    for b in raw:
        h = ((h * 31) + b) & 0xFFFFFFFF
    if h >= 2 ** 31:
        h -= 2 ** 32
    return {"len": len(raw), "n": n, "sumAbs": total, "hash": h,
            "sample": list(samples[::997])}


JS_SIDE = """async (directives) => {
  const score = await (await fetch('data/scores/bwv227.1.score.json')).json();
  const seeds = await (await fetch('data/seeds/bwv227.1.seeds.json')).json();
  const eras = await (await fetch('data/eras.json')).json();
  const seed = Object.assign({ work_id: 'bwv227.1' },
    seeds.revisions.find((r) => r.file === 'bwv227.1.seed.yaml'));
  const out = {};
  for (const text of directives) {
    try {
      const d = CoachEngine.parseDirective(text, seed, score);
      const cand = CoachEngine.compileDirective(d, seed, 'baroque', score, eras);
      out[text] = {
        ok: true,
        summary: CoachEngine.describeDirective(d, score),
        candidate: { params: cand.params, variation_points: cand.variation_points,
                     assertions: cand.assertions },
      };
    } catch (e) {
      out[text] = { ok: false, error: e.message };
    }
  }
  const rubato = CoachEngine.compileDirective(
    CoachEngine.parseDirective('rubato: more', seed, score), seed, 'baroque', score, eras);
  const wavs = {};
  for (const [name, s] of [['base', seed], ['rubato', rubato]]) {
    const r = CoachEngine.renderSeed(s, score);
    const bytes = CoachEngine.wavBytes(r.samples, r.sample_rate);
    let sumAbs = 0, hash = 0;
    for (let i = 0; i < bytes.length; i++) hash = (Math.imul(hash, 31) + bytes[i]) | 0;
    for (let i = 0; i < r.samples.length; i++) sumAbs += Math.abs(r.samples[i]);
    const sample = [];
    for (let i = 0; i < r.samples.length; i += 997) sample.push(r.samples[i]);
    wavs[name] = { duration_sec: r.duration_sec, notes: r.notes, sig:
      { len: bytes.length, n: r.samples.length, sumAbs, hash, sample } };
  }
  return { directives: out, wavs };
}"""


def test_the_page_engine_matches_the_python_compiler_scorer_and_renderer(site, session):
    o = _open(session, site)
    js = o.page.evaluate(JS_SIDE, PARITY_DIRECTIVES)
    o.close()
    py, py_wavs = _python_side()

    for text in PARITY_DIRECTIVES:
        p, j = py[text], js["directives"][text]
        assert p["ok"] == j["ok"], f"{text!r}: ok differs ({p} vs {j})"
        if p["ok"]:
            assert p["summary"] == j["summary"], f"{text!r}: summary differs"
            assert p["candidate"] == j["candidate"], f"{text!r}: compiled revision differs"
        else:
            assert p["error"] == j["error"], f"{text!r}: rejection message differs"

    for name in ("base", "rubato"):
        p, j = py_wavs[name], js["wavs"][name]
        assert p["duration_sec"] == j["duration_sec"], f"{name}: duration differs"
        assert p["notes"] == j["notes"], f"{name}: note count differs"
        assert p["sig"]["len"] == j["sig"]["len"], f"{name}: WAV length differs"
        assert p["sig"]["n"] == j["sig"]["n"]
        # float32 (numpy) vs float64 (JS) sampling: same shape, sub-LSB drift.
        assert abs(p["sig"]["sumAbs"] - j["sig"]["sumAbs"]) <= p["sig"]["n"] * 0.01, (
            f"{name}: total amplitude drifted")
        drift = max(abs(a - b) for a, b in zip(p["sig"]["sample"], j["sig"]["sample"]))
        assert drift <= 16, f"{name}: sample parity broke (max drift {drift}/32767)"


# --- 11. the ordered flow moves with the conductor ---

def test_the_flow_advances_as_the_conductor_works(site, session):
    o = _open(session, site)
    page = o.page

    def current():
        return page.evaluate(
            "(document.querySelector('#flow-steps li[aria-current=\"step\"]') || {})"
            ".dataset ? document.querySelector('#flow-steps li[aria-current=\"step\"]')"
            ".dataset.step : null")

    def state_of(step):
        return page.get_attribute(f"#flow-steps li[data-step='{step}']", "data-state")

    assert current() == "base"

    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=60000)
    assert current() == "write", "playing the base should move the flow to writing"
    assert state_of("base") == "done"

    page.fill("#directive-input", DIRECTIVE)
    assert current() == "render", "typing a comment should point at Render"

    _render(page)
    assert current() == "listen", "a finished render should point at listening"
    assert state_of("render") == "done"

    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)
    assert current() == "export", "approving should point at exporting"
    assert state_of("approve") == "done"
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 12. the saved state is visible, and honest ---

def test_saved_state_is_visible_beside_the_seed_and_in_the_log(site, session):
    o = _open(session, site)
    page = o.page

    assert page.locator("#seed-badge").inner_text() == "from the seed pack"
    assert "Nothing approved yet" in page.locator("#save-state").inner_text()

    _render(page, DIRECTIVE)
    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)

    badge = page.locator("#seed-badge").inner_text()
    assert "saved in this browser" in badge, badge
    saved = page.locator("#save-state").inner_text()
    assert "saved in this browser" in saved and "not in git" in saved, saved
    assert "bwv227.1.hosted.1.seed.yaml" in saved, saved

    row_tip = page.locator("#session-log .sess-row").first.get_attribute("data-tip")
    assert "saved in this browser" in row_tip, row_tip
    assert "repository" not in row_tip, row_tip

    page.reload(wait_until="networkidle")
    page.wait_for_function(
        "!document.getElementById('render-btn').disabled", timeout=20000)
    assert "saved in this browser" in page.locator("#seed-badge").inner_text()
    assert "bwv227.1.hosted.1.seed.yaml" in page.locator("#save-state").inner_text()
    assert not o.errors, o.errors
    o.close()


# --- 13. no runner wording on the static page ---

def test_static_mode_never_mentions_a_runner(site, session):
    o = _open(session, site)
    page = o.page
    text = page.evaluate("document.body.innerText").lower()
    tips = page.evaluate(
        "Array.from(document.querySelectorAll('[data-tip]'))"
        ".map(e => e.getAttribute('data-tip')).join(' ')").lower()
    labels = page.evaluate(
        "Array.from(document.querySelectorAll('[aria-label],[aria-labelledby]'))"
        ".map(e => [e.getAttribute('aria-label'), e.getAttribute('aria-labelledby')].join(' '))"
        ".join(' ')").lower()
    for where, blob in (("page text", text), ("tooltips", tips), ("labels", labels)):
        for word in ("runner", "python", "api/run"):
            assert word not in blob, f"{where} still mentions {word!r} on the static page"
    assert "not on this page" in page.locator(
        "#listen-tier option[value='samples']").inner_text()
    o.close()


# --- 14. a narrow window ---

NARROW = 420


def _overflow(page):
    return page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth")


def test_narrow_window_has_no_overflow_and_keeps_the_flow(site, session):
    ctx = session.browser.new_context(viewport={"width": NARROW, "height": 900})
    page = ctx.new_page()
    errors, requests = [], []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: requests.append(r.url))
    page.goto(site.url + PAGE, wait_until="networkidle")
    page.wait_for_function(
        "!document.getElementById('render-btn').disabled", timeout=20000)

    assert _overflow(page) <= 0, "the page scrolls sideways at 420 px"

    wide = page.evaluate("""(width) => {
      const out = [];
      for (const el of document.querySelectorAll('button, select, textarea, audio, figure, table')) {
        const r = el.getBoundingClientRect();
        if (r.width && (r.right > width + 1 || r.left < -1)) {
          out.push((el.id || el.tagName) + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
        }
      }
      return out;
    }""", NARROW)
    assert not wide, f"controls spill past the 420 px viewport: {wide}"

    # The flow still works narrow: render, then the tooltip stays inside.
    _render(page, DIRECTIVE)
    assert _overflow(page) <= 0, "the page scrolls sideways after a render at 420 px"
    page.hover("#render-btn")
    page.wait_for_function("!document.getElementById('tooltip').hidden", timeout=5000)
    box = page.locator("#tooltip").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= NARROW, box

    # Approve and reload still work in the narrow window.
    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)
    assert "saved in this browser" in page.locator("#seed-badge").inner_text()
    page.reload(wait_until="networkidle")
    page.wait_for_function(
        "!document.getElementById('render-btn').disabled", timeout=20000)
    assert _overflow(page) <= 0, "the page scrolls sideways after a reload at 420 px"
    assert "saved in this browser" in page.locator("#seed-badge").inner_text()

    assert not [u for u in requests if "/api/" in u]
    assert not errors, errors
    ctx.close()


# --- 15. keyboard order follows the flow, and the players are labelled ---

def test_keyboard_order_follows_the_flow_and_players_are_labelled(site, session):
    o = _open(session, site)
    page = o.page
    page.focus("#work-select")
    order = []
    for _ in range(8):
        page.keyboard.press("Tab")
        order.append(page.evaluate(
            "document.activeElement.id || document.activeElement.tagName"))
    expected = ["seed-select", "era-select", "score-figure", "base-play-btn",
                "directive-input", "speak-btn", "render-btn", "dry-run-btn"]
    assert order[:len(expected)] == expected, order

    # Focus is visible on the controls the flow uses.
    page.focus("#render-btn")
    outline = page.evaluate(
        "getComputedStyle(document.getElementById('render-btn')).outlineStyle")
    assert outline in ("solid", "auto"), outline

    _render(page, DIRECTIVE)
    for audio_id, label in (("#base-audio", "Base"), ("#coach-audio", "Coached")):
        assert page.locator(f"{audio_id}").is_visible()
        labelledby = page.get_attribute(f"{audio_id}", "aria-labelledby")
        text = page.locator(f"#{labelledby}").inner_text()
        assert text.startswith(label), (audio_id, text)
        # The native controls are in the tab order.
        assert page.evaluate(
            f"document.querySelector('{audio_id}').tabIndex >= 0")
    assert not o.errors, o.errors
    o.close()

# --- 16. audio URL lifecycle across Listen, Render, Play both and Continue ---

def _blob_fetchable(page, url):
    return page.evaluate("""async (url) => {
      try {
        const r = await fetch(url);
        const b = await r.arrayBuffer();
        return { ok: r.ok && b.byteLength > 44, len: b.byteLength };
      } catch (e) { return { ok: false, error: String(e) }; }
    }""", url)


def test_listen_keeps_the_cached_base_audio_url_alive(site, session):
    o = _open(session, site)
    page = o.page
    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=60000)
    base_src = page.locator("#base-audio").get_attribute("src")
    assert base_src.startswith("blob:")
    assert _blob_fetchable(page, base_src)["ok"]

    # Listen twice: each click replaces the coached player but must not revoke
    # the cached base URL, which the base player and later Play both/Render use.
    page.fill("#directive-input", DIRECTIVE)
    page.click("#listen-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('render complete')",
        timeout=120000)
    page.wait_for_function(
        "document.getElementById('coach-audio').getAttribute('src')", timeout=20000)
    coach1 = page.locator("#coach-audio").get_attribute("src")
    assert coach1.startswith("blob:") and _blob_fetchable(page, coach1)["ok"]
    assert _blob_fetchable(page, base_src)["ok"], "Listen revoked the cached base audio URL"

    page.fill("#directive-input", SECOND)
    page.click("#listen-btn")
    page.wait_for_function(
        "(src) => document.getElementById('coach-audio').getAttribute('src') !== src",
        arg=coach1, timeout=120000)
    coach2 = page.locator("#coach-audio").get_attribute("src")
    assert coach2.startswith("blob:") and _blob_fetchable(page, coach2)["ok"]
    assert _blob_fetchable(page, base_src)["ok"], "repeated Listen revoked the cached base audio URL"

    # Play base again uses the cache and still loads a live blob.
    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=30000)
    assert page.locator("#base-audio").get_attribute("src") == base_src
    assert _blob_fetchable(page, base_src)["ok"]

    # Play both works with the live pair.
    page.click("#compare-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('playing base, then coached')",
        timeout=15000)

    # Render again, then Continue coaching: neither URL is revoked.
    page.fill("#directive-input", DIRECTIVE)
    page.click("#render-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('rendering complete')",
        timeout=120000)
    base_src2 = page.locator("#base-audio").get_attribute("src")
    coach3 = page.locator("#coach-audio").get_attribute("src")
    assert _blob_fetchable(page, base_src2)["ok"]
    assert _blob_fetchable(page, coach3)["ok"]
    page.click("#continue-btn")
    page.wait_for_timeout(300)
    assert _blob_fetchable(page, base_src2)["ok"], "Continue coaching revoked the base audio URL"
    assert _blob_fetchable(page, coach3)["ok"], "Continue coaching revoked the coached audio URL"
    page.click("#compare-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('playing base, then coached')",
        timeout=15000)
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 17. fidelity and determinism gates do real checks ---

def test_score_gate_reports_real_fidelity_and_determinism_failures(site, session):
    o = _open(session, site)
    res = o.page.evaluate("""async () => {
      const score = await (await fetch('data/scores/bwv227.1.score.json')).json();
      const seeds = await (await fetch('data/seeds/bwv227.1.seeds.json')).json();
      const eras = await (await fetch('data/eras.json')).json();
      const seed = Object.assign({ work_id: 'bwv227.1' },
        seeds.revisions.find((r) => r.file === 'bwv227.1.seed.yaml'));
      const clean = CoachEngine.scoreSeed(seed, score, 'baroque', eras);
      const real = CoachEngine.mockupFromWork(score);
      const missing = CoachEngine.scoreSeed(seed, score, 'baroque', eras,
        () => real.slice(1));
      const extra = CoachEngine.scoreSeed(seed, score, 'baroque', eras,
        () => real.concat([{ part: 'P1', pitch: 60, onset: 999, duration: 1 }]));
      let calls = 0;
      const unstable = CoachEngine.scoreSeed(seed, score, 'baroque', eras,
        () => (calls++ % 2 === 0 ? real : real.slice().reverse()));
      return { clean, missing, extra, unstable };
    }""")
    o.close()

    clean = res["clean"]
    assert clean["fidelity_guard"] == {
        "score_notes": 279, "missing": 0, "extra": 0, "fidelity": True}
    assert clean["determinism"] == {"stable": True, "notes": 279}
    assert clean["ok"] is True

    missing = res["missing"]
    assert missing["fidelity_guard"]["missing"] == 1
    assert missing["fidelity_guard"]["extra"] == 0
    assert missing["fidelity_guard"]["fidelity"] is False
    assert missing["ok"] is False

    extra = res["extra"]
    assert extra["fidelity_guard"]["missing"] == 0
    assert extra["fidelity_guard"]["extra"] == 1
    assert extra["fidelity_guard"]["fidelity"] is False
    assert extra["ok"] is False

    unstable = res["unstable"]
    assert unstable["fidelity_guard"]["fidelity"] is True
    assert unstable["determinism"]["stable"] is False
    assert unstable["ok"] is False


def test_score_gate_fidelity_and_determinism_match_python(site, session):
    o = _open(session, site)
    js = o.page.evaluate("""async () => {
      const score = await (await fetch('data/scores/bwv227.1.score.json')).json();
      const seeds = await (await fetch('data/seeds/bwv227.1.seeds.json')).json();
      const eras = await (await fetch('data/eras.json')).json();
      const seed = Object.assign({ work_id: 'bwv227.1' },
        seeds.revisions.find((r) => r.file === 'bwv227.1.seed.yaml'));
      const s = CoachEngine.scoreSeed(seed, score, 'baroque', eras);
      return { fidelity_guard: s.fidelity_guard, determinism: s.determinism, ok: s.ok };
    }""")
    o.close()

    sys.path.insert(0, os.path.join(REPO, "tools"))
    sys.path.insert(0, os.path.join(REPO, "tools", "ir"))
    from muse_ir import load as load_work
    from muse_seed import load_seed
    from muse_probes.probes import compute_probes

    with open(os.path.join(REPO, "seeds", "bwv227.1.seed.yaml"), encoding="utf-8") as fh:
        seed = load_seed(fh.read(), fmt="yaml")
    work = load_work(os.path.join(REPO, seed.provenance["source"]))
    report = compute_probes(seed, work, era="baroque")
    py = report.probes

    assert js["fidelity_guard"]["score_notes"] == py["fidelity_guard"]["score_notes"]
    assert js["fidelity_guard"]["missing"] == py["fidelity_guard"]["missing"]
    assert js["fidelity_guard"]["extra"] == py["fidelity_guard"]["extra"]
    assert js["fidelity_guard"]["fidelity"] == py["fidelity_guard"]["fidelity"]
    assert js["determinism"] == {
        "stable": py["determinism"]["stable"], "notes": py["determinism"]["notes"]}
    assert js["ok"] == report.ok


# --- 18. switching work or seed must not leave an old round on screen ---

def test_switching_to_a_score_only_work_clears_the_previous_round(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    assert page.locator("#coach-summary").is_visible()
    assert page.locator("#players").is_visible()
    assert page.locator("#decision").is_visible()

    page.select_option("#work-select", "byrd/1-Kyrie.mid")
    page.wait_for_function(
        "document.getElementById('score-caption').textContent.includes('1-Kyrie')",
        timeout=10000)
    assert page.locator("#coach-summary").is_hidden()
    assert page.locator("#players").is_hidden()
    assert page.locator("#decision").is_hidden()
    assert page.locator("#render-btn").is_disabled()
    assert page.locator("#base-play-btn").is_disabled()
    assert page.locator("#seed-select").input_value() == ""
    assert page.get_attribute("#seed-badge", "class") == "tag"
    assert page.locator("#seed-badge").inner_text() == "no seed revision"
    assert page.evaluate(
        "(document.querySelector('#flow-steps li[aria-current=\"step\"]') || {})"
        ".dataset ? document.querySelector('#flow-steps li[aria-current=\"step\"]')"
        ".dataset.step : null") == "seed"
    status = page.locator("#coach-status").inner_text()
    assert "no seed revisions" in status and "still readable" in status, status
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


def test_switching_seed_clears_the_old_round_and_updates_the_badge(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)
    assert page.locator("#seed-badge").inner_text() == "saved in this browser"
    assert page.locator("#coach-summary").is_visible()

    page.select_option("#seed-select", "bwv227.1.v3.seed.yaml")
    page.wait_for_timeout(100)
    caption = page.locator("#score-caption").inner_text()
    assert "seed bwv227.1.v3.seed.yaml" in caption, caption
    assert "coaching bwv227.1.v3.seed.yaml" in page.locator("#base-note").inner_text()
    assert page.locator("#seed-badge").inner_text() == "from the seed pack"
    assert page.locator("#coach-summary").is_hidden()
    assert page.locator("#players").is_hidden()
    assert page.locator("#decision").is_hidden()
    assert page.locator("#session-log .sess-row").count() == 1
    assert page.evaluate(
        "(document.querySelector('#flow-steps li[aria-current=\"step\"]') || {})"
        ".dataset ? document.querySelector('#flow-steps li[aria-current=\"step\"]')"
        ".dataset.step : null") == "base"
    assert "seed revision changed" in page.locator("#coach-status").inner_text()
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 19. secondary actions must not leave the old decision actionable ---

def test_listen_after_a_render_hides_the_stale_decision_and_summary(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    page.fill("#directive-input", SECOND)
    page.click("#listen-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('render complete')",
        timeout=120000)
    assert page.locator("#coach-summary").is_hidden()
    assert page.locator("#decision").is_hidden()
    assert page.locator("#coach-preview").inner_text().strip() == ""
    rows = page.locator("#session-log .sess-row")
    assert rows.count() == 2 and "listen" in rows.nth(1).inner_text()
    assert page.evaluate(
        "(document.querySelector('#flow-steps li[aria-current=\"step\"]') || {})"
        ".dataset ? document.querySelector('#flow-steps li[aria-current=\"step\"]')"
        ".dataset.step : null") == "listen"
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


def test_dry_run_and_score_after_a_render_hide_the_stale_decision(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    page.fill("#directive-input", SECOND)
    page.click("#dry-run-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('dry run complete')",
        timeout=20000)
    assert page.locator("#decision").is_hidden()
    assert page.locator("#coach-summary").is_hidden()
    preview = page.locator("#coach-preview").inner_text()
    assert "params" in preview and "P4" in preview, preview[:200]

    page.fill("#directive-input", SECOND)
    page.click("#score-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('score complete')",
        timeout=20000)
    assert page.locator("#decision").is_hidden()
    assert SECOND in page.locator("#coach-summary").inner_text()
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 20. clear session stays cleared and keeps the saved approval ---

def test_clear_session_stays_cleared_after_reload_and_keeps_the_approval(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)
    assert page.locator("#session-log .sess-row").count() == 1

    page.click("#clear-btn")
    page.wait_for_timeout(150)
    assert page.locator("#session-log .sess-row").count() == 0
    assert page.locator("#decision").is_hidden()
    status = page.locator("#coach-status").inner_text()
    assert "session log cleared" in status and "approved seed revisions stay saved" in status, status
    stored = page.evaluate(f"JSON.parse(localStorage.getItem({STORAGE_KEY!r}))")
    assert stored["rounds"] == []
    assert len(stored["revisions"]) == 1

    page.reload(wait_until="networkidle")
    page.wait_for_function(
        "!document.getElementById('render-btn').disabled", timeout=20000)
    assert page.locator("#session-log .sess-row").count() == 0
    assert page.input_value("#seed-select") == "bwv227.1.hosted.1.seed.yaml"
    assert page.locator("#seed-badge").inner_text() == "saved in this browser"
    save_state = page.locator("#save-state").inner_text()
    assert "Approved: bwv227.1.hosted.1.seed.yaml" in save_state, save_state
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()


# --- 21. long comments, validation after a round, rapid clicks, mid-render switching ---

def test_long_comment_is_bounded_and_wraps_without_overflow(site, session):
    ctx = session.browser.new_context(viewport={"width": 320, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(site.url + PAGE, wait_until="networkidle")
    page.wait_for_function(
        "!document.getElementById('render-btn').disabled", timeout=20000)
    assert page.get_attribute("#directive-input", "maxlength") == "500"

    # A long but valid unbroken token must wrap inside the cards at 320 px.
    text = "phrase: " + ("a" * 460) + " at bar 8"
    assert len(text) <= 500
    _render(page, text)
    assert _overflow(page) <= 0, "a long comment scrolls the page sideways at 320 px"
    assert page.evaluate(
        "(() => { const e = document.getElementById('coach-summary');"
        " return e.scrollWidth <= e.clientWidth + 1; })()"
    ), "the change summary overflows its card"

    # A comment over the limit is rejected with a clear fix, even when set
    # past the textarea's maxlength programmatically.
    over = "phrase: " + ("a" * 520) + " at bar 8"
    page.evaluate(
        "(t) => { const i = document.getElementById('directive-input');"
        " i.value = t; i.dispatchEvent(new Event('input', {bubbles: true})); }", over)
    page.click("#render-btn")
    page.wait_for_function(
        "!document.getElementById('directive-error').hidden", timeout=5000)
    msg = page.locator("#directive-error").inner_text()
    assert "too long" in msg and "limit is 500" in msg and "Fix:" in msg, msg
    assert page.locator("#decision").is_hidden()
    assert page.locator("#coach-summary").is_hidden()
    assert _overflow(page) <= 0
    assert not errors, errors
    ctx.close()


def test_validation_error_after_a_render_clears_the_old_decision(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    assert page.locator("#decision").is_visible()

    page.fill("#directive-input", " \n\t ")
    page.click("#render-btn")
    page.wait_for_function(
        "!document.getElementById('directive-error').hidden", timeout=5000)
    assert "enter a directive first" in page.locator("#directive-error").inner_text()
    assert page.locator("#decision").is_hidden(), (
        "a validation error left the old Approve panel actionable")
    assert page.locator("#coach-summary").is_hidden()
    assert page.locator("#players").is_hidden()
    assert not page.locator("#coach-audio").get_attribute("src")
    assert not o.errors, o.errors
    o.close()


def test_rapid_double_clicks_log_one_round(site, session):
    o = _open(session, site)
    page = o.page
    page.fill("#directive-input", DIRECTIVE)
    page.evaluate("""() => {
      const b = document.getElementById('listen-btn');
      b.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 1}));
      b.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 2}));
    }""")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('render complete')",
        timeout=120000)
    page.wait_for_timeout(450)
    rows = page.locator("#session-log .sess-row")
    assert rows.count() == 1, f"double-click Listen logged {rows.count()} rounds"

    for btn, marker in (("#dry-run-btn", "dry run complete"),
                        ("#score-btn", "score complete")):
        page.evaluate("""(sel) => {
          const b = document.querySelector(sel);
          b.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 1}));
          b.dispatchEvent(new MouseEvent('click', {bubbles: true, detail: 2}));
        }""", btn)
        page.wait_for_function(
            "(t) => document.getElementById('coach-status').textContent.includes(t)",
            arg=marker, timeout=20000)
        page.wait_for_timeout(450)
    assert rows.count() == 3, f"rapid repeats duplicated secondary rounds: {rows.count()}"
    assert not o.errors, o.errors
    o.close()


SLOW_HASH = """
(() => {
  const orig = crypto.subtle.digest.bind(crypto.subtle);
  crypto.subtle.digest = async (alg, data) => {
    await new Promise((r) => setTimeout(r, 500));
    return orig(alg, data);
  };
})();
"""


def test_pickers_are_locked_while_a_render_is_pending(site, session):
    o = _open(session, site, init_script=SLOW_HASH)
    page = o.page
    page.fill("#directive-input", DIRECTIVE)
    page.click("#render-btn")
    page.wait_for_timeout(80)
    for sel in ("#work-select", "#seed-select", "#era-select", "#listen-tier",
                "#export-btn", "#clear-btn"):
        assert page.locator(sel).is_disabled(), f"{sel} stayed editable during a render"

    # Even a synthetic change event while busy must not change the round's base.
    page.evaluate("""() => {
      const s = document.getElementById('seed-select');
      const old = s.value;
      s.value = 'bwv227.1.v3.seed.yaml';
      s.dispatchEvent(new Event('change', {bubbles: true}));
      s.value = old;
    }""")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('rendering complete')",
        timeout=120000)
    page.wait_for_timeout(100)
    for sel in ("#work-select", "#seed-select", "#era-select", "#listen-tier",
                "#export-btn", "#clear-btn"):
        assert page.locator(sel).is_enabled(), f"{sel} did not unlock after the render"
    assert "seed bwv227.1.seed.yaml" in page.locator("#score-caption").inner_text()
    assert page.locator("#session-log .sess-row").count() == 1
    assert not o.errors, o.errors
    o.close()


# --- 22. audio players, playback exclusivity and play errors ---

def test_play_base_hides_empty_coach_player_and_audio_playback_is_exclusive(site, session):
    o = _open(session, site)
    page = o.page
    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=60000)
    assert page.locator("#base-player").is_visible()
    assert page.locator("#coach-player").is_hidden(), "an empty Coached player is shown"
    assert page.locator("#coach-audio").is_hidden()
    page.wait_for_function(
        "!document.getElementById('base-audio').paused", timeout=5000)
    assert page.evaluate("document.getElementById('coach-audio').paused")

    _render(page, DIRECTIVE)
    assert page.locator("#base-player").is_visible()
    assert page.locator("#coach-player").is_visible()
    page.wait_for_function(
        "!document.getElementById('coach-audio').paused", timeout=5000)
    assert page.evaluate("document.getElementById('base-audio').paused"), (
        "Render leaves base and coached playing at the same time")

    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=30000)
    page.wait_for_function(
        "!document.getElementById('base-audio').paused", timeout=5000)
    assert page.evaluate("document.getElementById('coach-audio').paused")

    page.fill("#directive-input", SECOND)
    page.click("#listen-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('render complete')",
        timeout=120000)
    page.wait_for_function(
        "!document.getElementById('coach-audio').paused", timeout=5000)
    assert page.evaluate("document.getElementById('base-audio').paused"), (
        "Listen starts while the base player is still playing")
    assert not o.errors, o.errors
    o.close()


REJECT_PLAY = """
HTMLMediaElement.prototype.play = function () {
  return Promise.reject(new DOMException('blocked', 'NotAllowedError'));
};
"""


def test_blocked_playback_and_media_errors_are_reported(site, session):
    o = _open(session, site, init_script=REJECT_PLAY)
    page = o.page
    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('blocked automatic playback')",
        timeout=60000)
    assert "warn" in (page.locator("#coach-status").get_attribute("class") or "")
    o.close()

    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    page.evaluate("document.getElementById('coach-audio').dispatchEvent(new Event('error'))")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('could not load')",
        timeout=5000)
    assert "warn" in (page.locator("#coach-status").get_attribute("class") or "")
    assert not o.errors, o.errors
    o.close()


# --- 23. focus after Approve, and the old pair after approving ---

def test_approve_moves_focus_to_export_and_play_base_clears_the_old_pair(site, session):
    o = _open(session, site)
    page = o.page
    _render(page, DIRECTIVE)
    page.focus("#commit-btn")
    page.keyboard.press("Enter")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)
    assert page.evaluate("document.activeElement.id") == "export-btn", (
        "keyboard focus is lost after Approve")
    assert page.locator("#coach-summary").is_visible()

    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=30000)
    assert page.locator("#coach-summary").is_hidden()
    assert page.locator("#decision").is_hidden()
    assert page.locator("#base-player").is_visible()
    assert page.locator("#coach-player").is_hidden()
    assert page.locator("#coach-audio").get_attribute("src") is None
    assert page.locator("#session-log .sess-row").count() == 1
    assert "approved" in page.locator("#session-log .sess-row").inner_text()
    assert page.input_value("#seed-select") == "bwv227.1.hosted.1.seed.yaml"
    assert not o.errors, o.errors
    o.close()


# --- 24. unsupported speech stays disabled after another action ---

def test_speak_stays_disabled_after_a_render_when_speech_is_unsupported(site, session):
    o = _open(session, site, init_script=NO_SPEECH)
    page = o.page
    assert page.locator("#speak-btn").is_disabled()
    _render(page, DIRECTIVE)
    assert page.locator("#speak-btn").is_disabled(), (
        "the unsupported Speak button was re-enabled after a render")
    assert page.get_attribute("#speak-btn", "aria-disabled") == "true"
    assert not o.errors, o.errors
    o.close()


# --- 25. latency budget for the hosted page's own browser work ---

def test_coach_render_and_first_audio_stay_within_the_latency_budget(site, session):
    """Clear limits on the browser-side work that sets the response time.

    Limits (headless Chromium against the local static host):
      * renderPiano (the hosted synth) median under 200 ms, worst under 300 ms
        (one 46 s take)
      * localScore under 50 ms (compile + two probe passes)
      * Listen click to status under 1000 ms
      * Listen click to first audio under 1500 ms
    A per-note sort or a second full synthesis trips these limits.
    """
    o = _open(session, site)
    page = o.page
    timing = page.evaluate("""() => {
      const seed = state.seedObj, work = state.score;
      const runs = [];
      for (let i = 0; i < 3; i++) {
        const a = performance.now();
        CoachEngine.renderPiano(seed, work);
        runs.push(performance.now() - a);
      }
      runs.sort((a, b) => a - b);
      const a = performance.now();
      localScore(seed, 'phrase: quieter at bar 8', 'baroque');
      return { render_median: runs[1], render_max: runs[2],
               score_ms: performance.now() - a };
    }""")
    assert timing["render_median"] < 200, (
        f"renderSeed median {timing['render_median']:.0f} ms exceeds 200 ms")
    assert timing["render_max"] < 300, (
        f"renderSeed worst {timing['render_max']:.0f} ms exceeds 300 ms")
    assert timing["score_ms"] < 50, (
        f"localScore {timing['score_ms']:.0f} ms exceeds 50 ms")

    page.fill("#directive-input", DIRECTIVE)
    page.evaluate("""() => {
      window.__lat = { click: null, playing: null, status: null };
      document.addEventListener('click', e => {
        if (e.target && e.target.id === 'listen-btn') {
          window.__lat.click = performance.now();
        }
      }, { capture: true, once: true });
      const audio = document.getElementById('coach-audio');
      audio.addEventListener('playing', () => {
        if (window.__lat.playing === null) window.__lat.playing = performance.now();
      });
      const status = document.getElementById('coach-status');
      new MutationObserver(() => {
        if (window.__lat.status === null
            && status.textContent.includes('render complete')) {
          window.__lat.status = performance.now();
        }
      }).observe(status, { childList: true, subtree: true, characterData: true });
    }""")
    page.click("#listen-btn")
    page.wait_for_function(
        "window.__lat.playing !== null", timeout=15000)
    lat = page.evaluate("window.__lat")
    status_ms = lat["status"] - lat["click"]
    playing_ms = lat["playing"] - lat["click"]
    assert status_ms < 1000, f"Listen took {status_ms:.0f} ms to finish rendering"
    assert playing_ms < 1500, f"Listen took {playing_ms:.0f} ms until first audio"
    assert not o.errors, o.errors
    o.close()


def test_coach_load_and_seed_switch_do_not_refetch_the_work_pack(site, session):
    """Initial load under 1.5 s; switching seed revision makes no data request."""
    ctx = session.browser.new_context()
    page = ctx.new_page()
    requests = []
    page.on("request", lambda r: requests.append(r.url))
    page.add_init_script("""(() => {
      window.__usableAt = null;
      const tick = () => {
        const b = document.getElementById('render-btn');
        const img = document.getElementById('score-image');
        const ws = document.getElementById('work-select');
        if (window.__usableAt === null && b && !b.disabled && img
            && img.naturalWidth > 0 && ws && ws.options.length > 0) {
          window.__usableAt = performance.now();
          return;
        }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    })();""")
    page.goto(site.url + PAGE, wait_until="domcontentloaded")
    page.wait_for_function("window.__usableAt !== null", timeout=20000)
    load_ms = page.evaluate("window.__usableAt")
    assert load_ms < 1500, f"Coach took {load_ms:.0f} ms to become usable"

    directives = [u for u in requests if u.endswith("/bwv227.1.directives.json")]
    assert len(directives) == 1, f"initial load fetched directives {len(directives)} times"
    before = len(requests)
    page.select_option("#seed-select", "bwv227.1.v2.seed.yaml")
    page.wait_for_timeout(250)
    assert len(requests) == before, (
        f"switching seed revision refetched: {requests[before:]}")
    ctx.close()


# --- 26. base prewarm and the single-pass piano synth ---

def test_base_audio_is_prewarmed_and_piano_render_stays_fast(site, session):
    """The page warms the base take after load, so the first Play base or
    Render does not pay for two syntheses; renderPiano stays cheap.

    Guards:
      * the base cache fills with no click
      * Play base uses the warmed render (0 extra renderPiano calls)
      * Render after prewarm synthesises only the coached take (1 call)
      * renderPiano median <= renderSeed median * 1.6 + 5 ms: dropping the
        single-pass/folded-decay path (about 2.3x renderSeed before) fails.
    """
    o = _open(session, site)
    page = o.page
    page.wait_for_function("state.baseCache.size > 0", timeout=30000)
    res = page.evaluate("""() => {
      const seed = state.seedObj, work = state.score;
      const median = (fn) => {
        const runs = [];
        for (let i = 0; i < 3; i++) {
          const a = performance.now();
          fn();
          runs.push(performance.now() - a);
        }
        runs.sort((a, b) => a - b);
        return runs[1];
      };
      CoachEngine.renderPiano(seed, work);
      CoachEngine.renderSeed(seed, work);
      const piano = median(() => CoachEngine.renderPiano(seed, work));
      const seedMs = median(() => CoachEngine.renderSeed(seed, work));
      const orig = CoachEngine.renderPiano;
      window.__pianoCalls = 0;
      CoachEngine.renderPiano = function (...args) {
        window.__pianoCalls++;
        return orig.apply(this, args);
      };
      return { piano, seed: seedMs };
    }""")
    assert res["piano"] <= res["seed"] * 1.6 + 5, (
        f"renderPiano {res['piano']:.1f} ms is too slow against renderSeed "
        f"{res['seed']:.1f} ms (single-pass synth regressed)")

    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=30000)
    assert page.evaluate("window.__pianoCalls") == 0, (
        "Play base re-synthesised audio that should already be warmed")

    page.fill("#directive-input", DIRECTIVE)
    page.click("#render-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('rendering complete')",
        timeout=120000)
    assert page.evaluate("window.__pianoCalls") == 1, (
        "Render synthesised the base again instead of using the warmed base")
    assert not o.errors, o.errors
    o.close()


# --- 27. Play both after Discard then Listen restores the cached base ---

def test_play_both_after_discard_then_listen_uses_cached_base(site, session):
    """Discard clears both players. Listen then restores the coach audio;
    the cached base must come back too, so Play both has the full pair
    instead of claiming there is nothing to compare."""
    o = _open(session, site)
    page = o.page
    page.click("#base-play-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=60000)
    page.click("#discard-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('discarded')",
        timeout=10000)
    page.fill("#directive-input", DIRECTIVE)
    page.click("#listen-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('render complete')",
        timeout=120000)
    page.wait_for_function(
        "document.getElementById('coach-audio').getAttribute('src')", timeout=20000)
    page.click("#compare-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('playing base, then coached')",
        timeout=15000)
    base_src = page.locator("#base-audio").get_attribute("src")
    assert base_src and base_src.startswith("blob:"), (
        f"Play both did not reattach the cached base player: {base_src!r}")
    assert not o.api_requests(), o.api_requests()
    assert not o.errors, o.errors
    o.close()
