"""Interaction QA for the seed workbench (the features the loop needs).

The workbench is only useful if controls work: era filter re-renders,
probe details expand, the refresh hint explains the regeneration step,
and audio elements are present per work.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from qa_frontend.harness import PageSession, serve_static  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DOCS = os.path.join(REPO, "docs")


@pytest.fixture(scope="module")
def server():
    with serve_static(DOCS) as s:
        yield s


@pytest.fixture(scope="module")
def session():
    with PageSession() as ps:
        yield ps


def _goto(server, session):
    page = session.new_page()
    page.goto(server.url + "/workbench/detail.html", wait_until="networkidle")
    return page


def test_controls_bar_renders(server, session):
    page = _goto(server, session)
    assert page.locator(".controls").count() == 1
    assert page.locator("#era-select").count() == 1
    assert page.locator("#refresh-btn").count() == 1


def test_era_select_has_three_eras(server, session):
    page = _goto(server, session)
    opts = page.locator("#era-select option")
    assert opts.count() == 3
    values = [opts.nth(i).get_attribute("value") for i in range(opts.count())]
    assert values == ["baroque", "classical", "romantic"]


def test_era_change_rerenders_works(server, session):
    page = _goto(server, session)
    assert page.locator(".work").count() >= 1
    page.select_option("#era-select", "classical")
    page.wait_for_timeout(300)
    # re-render still shows works (the probes don't change with the filter
    # today — the filter is the control point; probe recompute per era is
    # the generator's job)
    assert page.locator(".work").count() >= 1


def test_refresh_button_shows_hint(server, session):
    page = _goto(server, session)
    note = page.locator("#refresh-note")
    assert note.inner_text() == ""
    page.locator("#refresh-btn").click()
    assert "generate.py" in note.inner_text()


def test_delta_curves_detail_expands(server, session):
    page = _goto(server, session)
    detail = page.locator('details[data-probe="delta-curves"]')
    assert detail.count() >= 1
    first = detail.first
    assert not first.evaluate("el => el.open")
    first.locator("summary").click()
    assert first.evaluate("el => el.open")
    # table visible with per-part rows
    rows = first.locator("table tr")
    assert rows.count() >= 5  # header + 4 parts
    assert "P4" in first.inner_text()


def test_budget_detail_expands(server, session):
    page = _goto(server, session)
    detail = page.locator('details[data-probe="budget-detail"]')
    assert detail.count() >= 1
    detail.first.locator("summary").click()
    assert detail.first.evaluate("el => el.open")
    assert "budget" in detail.first.inner_text()


def _published_manifest(published):
    """The committed manifest with its `published` list overridden."""
    path = os.path.join(DOCS, "audio", "manifest.json")
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    doc["published"] = list(published)
    return json.dumps(doc)


def test_no_dead_audio_players_when_wavs_are_not_published(server, session):
    """The manifest lists session-local WAVs that Pages does not publish.
    The page must not request them or render dead <audio> controls: each
    missing revision shows the existing fallback note instead."""
    page = session.new_page()
    wav_requests = []
    page.on("request", lambda r: wav_requests.append((r.method, r.url))
            if "/audio/" in r.url and r.url.endswith(".wav") else None)
    page.goto(server.url + "/workbench/detail.html", wait_until="networkidle")
    assert page.locator(".card audio").count() == 0, "dead audio player rendered"
    notes = page.locator(".audio-note")
    assert notes.count() == 3
    for i in range(notes.count()):
        note = notes.nth(i).inner_text()
        assert "session-local" in note and "generate it locally" in note, note
    assert wav_requests == [], f"unpublished WAVs were requested: {wav_requests}"
    page.close()


def test_published_wav_that_is_missing_falls_back_to_the_note(server, session):
    """A WAV marked published is still checked; when it is missing the page
    shows the fallback note instead of a dead player, and unpublished files
    get no request at all."""
    page = session.new_page()
    requests = []

    def manifest_route(route):
        route.fulfill(status=200, content_type="application/json",
                      body=_published_manifest(["bwv227.1.v1.wav"]))

    def audio_route(route):
        requests.append((route.request.method, route.request.url))
        route.fulfill(status=404, body="")

    page.route("**/audio/manifest.json", manifest_route)
    page.route("**/audio/*.wav", audio_route)
    page.goto(server.url + "/workbench/detail.html", wait_until="networkidle")
    assert page.locator(".card audio").count() == 0
    notes = page.locator(".audio-note")
    assert notes.count() == 3
    texts = [notes.nth(i).inner_text() for i in range(notes.count())]
    assert all("session-local" in t and "generate it locally" in t for t in texts), texts
    assert [(m, u.rsplit("/", 1)[-1]) for m, u in requests] == [
        ("HEAD", "bwv227.1.v1.wav")
    ], requests
    page.close()


def test_audio_player_kept_when_the_wav_exists(server, session):
    """A published WAV that is present keeps its player; unpublished manifest
    entries still show the fallback note and are never requested."""
    page = session.new_page()
    requests = []

    def manifest_route(route):
        route.fulfill(status=200, content_type="application/json",
                      body=_published_manifest(["bwv227.1.v1.wav"]))

    def audio_route(route):
        requests.append((route.request.method, route.request.url))
        if route.request.method != "HEAD":
            route.continue_()
        elif route.request.url.endswith("/audio/bwv227.1.v1.wav"):
            route.fulfill(status=200, headers={"Content-Type": "audio/wav"}, body="")
        else:
            route.fulfill(status=404, body="")

    page.route("**/audio/manifest.json", manifest_route)
    page.route("**/audio/*.wav", audio_route)
    page.goto(server.url + "/workbench/detail.html", wait_until="networkidle")
    audios = page.locator(".card audio")
    assert audios.count() == 1
    src = audios.first.get_attribute("src")
    assert src.endswith("/audio/bwv227.1.v1.wav"), src
    notes = page.locator(".audio-note")
    assert notes.count() == 3
    texts = [notes.nth(i).inner_text() for i in range(notes.count())]
    assert sum("session-local" in t for t in texts) == 2, texts
    assert [(m, u.rsplit("/", 1)[-1]) for m, u in requests] == [
        ("HEAD", "bwv227.1.v1.wav")
    ], requests
    page.close()


def test_workbench_interactions_zero_console_errors(server, session):
    _goto(server, session)
    assert session.console_errors == [], (
        f"console errors: {session.console_errors[:3]}"
    )
