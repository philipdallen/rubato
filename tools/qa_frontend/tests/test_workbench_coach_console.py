"""Coaching console (docs/workbench/coach.html) — the whole loop, in a browser.

The source-scan tier in test_workbench_coach.py proves the affordances exist.
This file proves a conductor can use them: open a score, hear the base, comment
by typing or speaking, get a rendering back with the difference explained,
then approve it or keep coaching — against the real workbench runner serving
the real page and the real /api on one origin (mirroring the live tier there).

Coverage:
  1. score opens (piano-roll image loads, follows the work, re-labels per seed)
  2. Play base returns a real WAV through the runner (sine tier)
  3. a typed comment renders base + coached audio, the difference is explained,
     and the candidate WAV really differs from the base WAV
  4. speech: a stubbed SpeechRecognition fills the comment box and the render
     sends that directive; an unsupported browser explains itself, no errors
  5. Approve issues the commit path and reports what was written
  6. Continue coaching writes nothing, clears the box, keeps the round
  7. every control has a real hover/focus tooltip, inside the viewport
  8. no console errors anywhere, and the page is in the width sweep

The commit in (5) is intercepted: the suite must not leave files in the repo.
The real commit path is covered by the CLI tests in tools/muse_rehearse.
"""

import json
import os
import subprocess
import sys
import threading
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from qa_frontend.harness import PageSession  # noqa: E402
from qa_frontend.overflow import PAGES  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
PAGE = "/workbench/coach.html"
DIRECTIVE = "phrase: quieter at bar 8"


@pytest.fixture(scope="module")
def runner_server():
    """The real runner serving docs/ and /api from one origin."""
    sys.path.insert(0, os.path.join(REPO, "tools"))
    from muse_workbench_runner.server import DOCS_DIR, serve

    srv, url = serve(0, None, DOCS_DIR)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield url
    srv.shutdown()


@pytest.fixture(scope="module")
def session():
    with PageSession() as ps:
        yield ps


# --- helpers ---

def _open(session, url, init_script=None):
    """Open the console and wait for the score to land. Returns (page, errors)."""
    page = session.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    if init_script:
        page.add_init_script(init_script)
    page.goto(url + PAGE, wait_until="networkidle")
    page.wait_for_function(
        "document.getElementById('score-image').naturalWidth > 0", timeout=20000)
    return page, errors


def _render(page, text=None):
    """Run the primary Render coaching flow and wait for the round to land."""
    page.select_option("#listen-tier", "sine")
    if text is not None:
        page.fill("#directive-input", text)
    page.click("#render-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('rendering complete')",
        timeout=180000)
    page.wait_for_function(
        "document.getElementById('coach-audio').getAttribute('src')", timeout=20000)


def _fetch(url):
    with urllib.request.urlopen(url) as r:
        return r.read()


# --- 1. the score opens ---

def test_score_panel_opens_with_the_piano_roll(runner_server, session):
    page, errors = _open(session, runner_server)
    img = page.locator("#score-image")
    assert page.evaluate("document.getElementById('score-image').naturalWidth") > 0
    assert "bach_bwv227.1.png" in img.get_attribute("src")
    alt = img.get_attribute("alt")
    assert alt and "BWV 227" in alt and "279 notes" in alt, f"weak alt text: {alt!r}"
    caption = page.locator("#score-caption").inner_text()
    assert "279 notes" in caption and "4 parts" in caption
    assert page.locator("#score-meta").inner_text().lower().startswith("parts:")

    # A different work opens a different score, and it loads too.
    first_src = img.get_attribute("src")
    page.select_option("#work-select", "byrd/1-Kyrie.mid")
    page.wait_for_function(
        "document.getElementById('score-image').src.includes('byrd_1-Kyrie')",
        timeout=20000)
    page.wait_for_function(
        "document.getElementById('score-image').naturalWidth > 0", timeout=20000)
    assert img.get_attribute("src") != first_src
    assert "byrd" in page.locator("#score-caption").inner_text().lower()

    # Back to a seeded work: the panel re-labels per seed revision.
    page.select_option("#work-select", "bach/bwv227.1.mxl")
    page.select_option("#seed-select", "bwv227.1.v3.seed.yaml")
    assert "bwv227.1.v3.seed.yaml" in page.locator("#score-caption").inner_text()
    assert not errors, errors
    page.close()


def test_work_without_an_image_shows_a_fallback_and_no_console_error(
        runner_server, session):
    """No broken image: a work with no piano roll explains itself instead."""
    page = session.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))

    def strip_roll(route):
        resp = route.fetch()
        data = resp.json()
        for work in data["works"]:
            if work["file"].endswith("bwv227.1.mxl"):
                work.pop("piano_roll", None)
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps(data))

    page.route("**/workbench/data/works.json", strip_roll)
    page.goto(runner_server + PAGE, wait_until="networkidle")
    page.locator("#score-fallback").wait_for(state="visible", timeout=20000)
    assert "No piano-roll image is available" in page.locator("#score-fallback").inner_text()
    assert not page.locator("#score-image").is_visible()
    assert "279 notes" in page.locator("#score-caption").inner_text()
    assert not errors, errors
    page.close()


# --- 2. hear the base ---

def test_play_base_returns_a_real_wav(runner_server, session):
    page, errors = _open(session, runner_server)
    runs = []
    page.on("request", lambda r: runs.append(json.loads(r.post_data))
            if "/api/run" in r.url and r.post_data else None)
    with page.expect_response(lambda r: "/data/renders/" in r.url, timeout=90000) as info:
        page.click("#base-play-btn")
    resp = info.value
    assert resp.status == 200
    assert resp.headers.get("content-type") == "audio/wav"
    body = resp.body()
    assert body[:4] == b"RIFF" and len(body) > 100000, "not a real WAV"
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('base ready')",
        timeout=90000)
    src = page.locator("#base-audio").get_attribute("src")
    assert src and "data/renders/base-" in src
    assert "base" in page.locator("#coach-status").inner_text().lower()
    assert runs and runs[-1]["name"] == "muse_rehearse.render-base"
    assert not errors, errors
    page.close()


def test_samples_tier_without_a_sample_root_explains_what_is_missing(
        runner_server, session, monkeypatch):
    """Never fail silently: the samples tier says what is missing and what to do."""
    monkeypatch.delenv("RUBATO_SAMPLE_ROOT", raising=False)
    page = session.new_page()
    page_errors, console = [], []
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    page.on("console", lambda m: console.append(m.text) if m.type == "error" else None)
    page.goto(runner_server + PAGE, wait_until="networkidle")
    page.wait_for_function(
        "document.getElementById('score-image').naturalWidth > 0", timeout=20000)
    page.select_option("#listen-tier", "samples")
    page.fill("#directive-input", DIRECTIVE)
    page.click("#listen-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('RUBATO_SAMPLE_ROOT')",
        timeout=90000)
    status = page.locator("#coach-status").inner_text()
    assert "sample" in status.lower()
    assert "sine" in status.lower(), f"no way out is offered: {status!r}"
    assert "warn" in (page.locator("#coach-status").get_attribute("class") or "")
    assert not page_errors, page_errors
    # The runner answers a failed command with HTTP 500, which Chromium logs
    # as a network error. Nothing else may be in the console.
    assert all("500" in c or "Failed to load resource" in c for c in console), console
    page.close()


# --- 3. comment by text, get a rendering back ---

def test_typed_comment_renders_base_and_coached_audio(runner_server, session):
    page, errors = _open(session, runner_server)
    names = []
    page.on("request", lambda r: names.append(json.loads(r.post_data)["name"])
            if "/api/run" in r.url and r.post_data else None)
    _render(page, DIRECTIVE)

    assert "muse_rehearse.render-base" in names
    assert "muse_rehearse.score-dry-run" in names
    assert "muse_rehearse.render-dry-run" in names

    status = page.locator("#coach-status").inner_text().lower()
    assert "complete" in status and "differs" in status, status

    summary = page.locator("#coach-summary").inner_text()
    assert "What changed" in summary
    assert "bar 8" in summary, "the summary does not say where the change lands"
    assert "different" in summary.lower(), "the base/coached difference is not stated"

    assert page.locator("label[for=base-audio]").inner_text().startswith("Base")
    assert page.locator("label[for=coach-audio]").inner_text().startswith("Coached")
    base_src = page.locator("#base-audio").get_attribute("src")
    coach_src = page.locator("#coach-audio").get_attribute("src")
    assert base_src and coach_src and base_src != coach_src

    preview = page.locator("#coach-preview").inner_text()
    assert "coverage" in preview and "gate" in preview

    base_bytes = _fetch(runner_server + "/workbench/" + base_src)
    coach_bytes = _fetch(runner_server + "/workbench/" + coach_src)
    assert base_bytes[:4] == b"RIFF" and coach_bytes[:4] == b"RIFF"
    assert base_bytes != coach_bytes, (
        "the candidate WAV is byte-identical to the base — the directive is "
        "not audible")
    assert not errors, errors
    page.close()


def test_invalid_directive_is_rejected_client_side(runner_server, session):
    page, errors = _open(session, runner_server)
    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    page.fill("#directive-input", "   ")
    page.click("#render-btn")
    assert "enter a directive first" in page.locator("#coach-status").inner_text()

    page.fill("#directive-input", "wobble: sideways")
    page.click("#render-btn")
    status = page.locator("#coach-status").inner_text()
    assert "wobble" in status and "not one of the five verbs" in status, status
    assert not posts, f"an invalid comment still called the runner: {posts}"
    assert not errors, errors
    page.close()


# --- 4. comment by speech ---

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


def test_speech_transcript_fills_the_box_and_is_what_gets_rendered(
        runner_server, session):
    page, errors = _open(session, runner_server, init_script=SPEECH_STUB)
    page.click("#speak-btn")
    page.wait_for_function(
        "document.getElementById('directive-input').value.includes('quieter at bar 8')",
        timeout=15000)
    assert page.locator("#directive-input").input_value() == DIRECTIVE
    assert page.locator("#speak-btn").get_attribute("aria-pressed") in ("false", None)

    bodies = []
    page.on("request", lambda r: bodies.append(json.loads(r.post_data))
            if "/api/run" in r.url and r.post_data else None)
    _render(page)  # no text argument: render exactly what speech put in the box
    rendered = [b for b in bodies if b["name"] == "muse_rehearse.render-dry-run"]
    assert rendered, "the render never called the runner"
    assert DIRECTIVE in rendered[-1]["args"], (
        f"the spoken directive was not sent: {rendered[-1]['args']}")
    assert not errors, errors
    page.close()


def test_unsupported_browser_explains_speech_and_still_types(
        runner_server, session):
    page, errors = _open(session, runner_server, init_script=NO_SPEECH)
    assert page.locator("#speak-btn").is_disabled()
    hint = page.locator("#speech-hint").inner_text().lower()
    assert "chrome" in hint and "typing" in hint, f"hint does not explain itself: {hint!r}"
    assert "speech" in page.locator("#speak-btn").get_attribute("data-tip").lower()
    # typing is fully usable
    page.fill("#directive-input", DIRECTIVE)
    assert page.locator("#directive-input").input_value() == DIRECTIVE
    assert not errors, errors
    page.close()


# --- 5. approve ---

def test_approve_issues_the_commit_and_reports_what_was_written(
        runner_server, session):
    page, errors = _open(session, runner_server)
    _render(page, DIRECTIVE)

    commits = []

    def fake_commit(route):
        payload = json.loads(route.request.post_data)
        commits.append(payload)
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "ok": True, "name": payload["name"], "rc": 0,
                "stdout": ("directive: seeds/bwv227.1.directives/"
                           "phrase-quieter-at-bar-8.directive.txt\n"
                           "revision:  seeds/bwv227.1.v7.seed.yaml\n"),
                "stderr": "",
            }))

    # Only the commit is intercepted; the render above already went through
    # the real runner, so this asserts the page's commit contract, while
    # tools/muse_rehearse covers the real CLI write.
    page.route("**/api/run", fake_commit)
    page.click("#commit-btn")
    page.wait_for_function(
        "document.getElementById('coach-status').textContent.includes('approved')",
        timeout=20000)

    assert commits and commits[0]["name"] == "muse_rehearse.commit"
    assert commits[0]["args"][0] == "seeds/bwv227.1.seed.yaml"
    assert DIRECTIVE in commits[0]["args"]

    status = page.locator("#coach-status").inner_text()
    assert "seeds/bwv227.1.v7.seed.yaml" in status
    assert "approved" in page.locator("#session-log .sess-row .tag").first.inner_text()
    options = page.locator("#seed-select option").all_inner_texts()
    assert any("bwv227.1.v7.seed.yaml" in o for o in options), options
    assert not errors, errors
    page.close()


# --- 6. continue coaching ---

def test_continue_coaching_writes_nothing_and_keeps_the_round(
        runner_server, session):
    page, errors = _open(session, runner_server)
    _render(page, DIRECTIVE)

    posts = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    page.click("#continue-btn")
    page.wait_for_timeout(400)
    assert not posts, f"Continue coaching issued a request: {posts}"

    assert page.locator("#directive-input").input_value() == ""
    assert page.evaluate("document.activeElement.id") == "directive-input"
    status = page.locator("#coach-status").inner_text().lower()
    assert "continuing" in status and "nothing written" in status

    rows = page.locator("#session-log .sess-row")
    assert rows.count() == 1
    assert "not approved" in rows.first.inner_text()

    # A second comment renders without reloading, and the first round stays.
    _render(page, "rebalance: bring P4 up at bar 5")
    assert page.locator("#session-log .sess-row").count() == 2
    assert "not approved" in page.locator("#session-log .sess-row").nth(0).inner_text()
    assert "not approved" in page.locator("#session-log .sess-row").nth(1).inner_text()
    assert not errors, errors
    page.close()


# --- 7. tooltips ---

TOOLTIP_CONTROLS = [
    "#work-select", "#seed-select", "#era-select", "#directive-input", "#speak-btn",
    "#render-btn", "#dry-run-btn", "#score-btn", "#listen-btn", "#listen-tier",
    "#discard-btn", "#base-play-btn", "#compare-btn", "#commit-btn", "#continue-btn",
    "#base-audio", "#coach-audio", "#score-figure", "#export-btn", "#clear-btn",
    "#session-log .sess-row",
]


def test_every_control_has_a_real_tooltip_inside_the_viewport(
        runner_server, session):
    page, errors = _open(session, runner_server)
    _render(page, DIRECTIVE)  # commit/continue/audio/session-row exist after a round

    tip = page.locator("#tooltip")
    vw = page.evaluate("window.innerWidth")
    vh = page.evaluate("window.innerHeight")
    for sel in TOOLTIP_CONTROLS:
        control = page.locator(sel).first
        # Move the pointer off the page first, so a stale tip from the
        # previous control cannot be mistaken for this one's.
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

    # Keyboard focus must show the tip too, not only the mouse.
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
    assert not errors, errors
    page.close()


# --- 8. guards ---

def test_coach_page_is_in_the_width_sweep():
    assert PAGE in PAGES, (
        "docs/workbench/coach.html is served but not in overflow.PAGES — it "
        "would ship without a mobile-width pin")


def test_the_suite_left_no_files_in_the_repo():
    """Renders are gitignored; a commit would not be. Nothing may linger."""
    out = subprocess.run(
        ["git", "status", "--porcelain", "--", "seeds", "docs/workbench/data"],
        cwd=REPO, capture_output=True, text=True)
    assert out.stdout.strip() == "", (
        "the coaching suite left files in the repo:\n" + out.stdout)
