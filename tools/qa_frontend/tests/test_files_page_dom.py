"""W-B7 readonly file viewer: tree navigation + safe <pre> render."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from qa_frontend.harness import PageSession, serve_static  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DOCS = os.path.join(REPO, "docs")


@pytest.fixture(scope="module")
def site():
    with serve_static(DOCS) as srv:
        yield srv


def page(url):
    sess = PageSession()
    pg = sess.new_page()
    pg.goto(url)
    return sess, pg


def test_tree_renders_listing(site):
    sess, pg = page(f"{site.url}/index.html")
    pg.wait_for_selector("#tree ul")
    uls = pg.evaluate("document.querySelectorAll('ul').length")
    sess.close()
    assert uls > 0


def test_click_renders_safe(site):
    sess, pg = page(f"{site.url}/workbench/files.html")
    # wait for listing fetch+render
    pg.wait_for_selector("ul")
    pg.evaluate("document.querySelectorAll('li .file')[0].click()")
    # async view; wait for the pre to render
    pg.wait_for_selector("main pre")
    text = pg.evaluate("document.querySelectorAll('main pre')[0].textContent")
    sess.close()
    assert "DOCTYPE html" in text or "Muse seed" in text


def test_tree_lists_all_five_workbench_pages(site):
    """files.html lists every served workbench page, including index.html,
    and leaves the data files out."""
    sess, pg = page(f"{site.url}/workbench/files.html")
    pg.wait_for_selector("#tree .file")
    names = pg.evaluate(
        "[...document.querySelectorAll('#tree .file')].map(e => e.textContent.trim())"
    )
    sess.close()
    assert set(names) == {"index.html", "detail.html", "coach.html",
                          "files.html", "terminal.html"}, names
    assert len(names) == 5, names
    assert not any(n.startswith("data") or n.endswith(".json") for n in names), names


def test_file_view_aria_label_keeps_the_full_filename(site):
    sess, pg = page(f"{site.url}/workbench/files.html")
    pg.wait_for_selector("#tree .file")
    first = pg.locator("#tree .file").first
    path = first.get_attribute("data-path")
    expected = path[2:] if path.startswith("./") else path
    first.click()
    pg.wait_for_selector("main pre")
    label = pg.get_attribute("main pre", "aria-label")
    sess.close()
    assert label == expected, f"aria-label dropped part of the path: {label!r}"
