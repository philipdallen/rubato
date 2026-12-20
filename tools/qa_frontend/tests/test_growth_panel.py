"""Workbench growth panel QA (issue #204): trait trajectory rendering."""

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


def test_growth_panel_renders(server, session):
    page = _goto(server, session)
    card = page.locator(".card", has_text="Growth").first
    assert card.count() == 1, "growth panel missing"
    assert "V1" in card.inner_text().upper()


def test_growth_card_renders_once_per_work(server, session):
    """Issue #389: growth is a per-work artifact (a single iteration compare),
    so the card must render once for the work — not once under every revision.
    Four revisions of bwv227.1 must yield exactly one Growth card."""
    page = _goto(server, session)
    cards = page.locator(".card", has_text="Growth")
    assert cards.count() == 1, (
        f"expected one growth card for bwv227.1, got {cards.count()}"
    )
    # and it belongs to the first (base) revision, not the collapsed tail
    first = page.locator("details.wb-rev").first
    assert first.locator(".card", has_text="Growth").count() == 1


def test_growth_heading_names_the_compare(server, session):
    """Issue #389: the heading reflects the compare's real endpoints rather
    than a hardcoded pair. The committed artifact is the v1→v2 compare."""
    page = _goto(server, session)
    heading = page.locator(".card", has_text="Growth").first.locator("h3")
    assert heading.inner_text().strip().lower() == "growth (v1 → v2)"


def test_growth_traits_have_verdicts(server, session):
    page = _goto(server, session)
    card = page.locator(".card", has_text="Growth").first
    text = card.inner_text().lower()
    for trait in ("velocity_pstdev", "rubato_pstdev_ms", "budget_position", "tempo_curve_shape"):
        assert trait in text, f"{trait} missing from growth panel"
    # growing verdicts present (v1→v2 fixture is deliberately growing)
    assert "growing" in text


def test_growth_delta_values_shown(server, session):
    page = _goto(server, session)
    card = page.locator(".card", has_text="Growth").first
    # numeric deltas render with a sign
    assert "+8.5" in card.inner_text() or "+12" in card.inner_text()


def test_growth_panel_zero_console_errors(server, session):
    _goto(server, session)
    assert session.console_errors == [], (
        f"console errors: {session.console_errors[:3]}"
    )


def test_growth_rows_have_clear_spacing_at_320(server, session):
    """At 320 px, growth trait names and verdicts must not collide."""
    page = session.new_page()
    page.set_viewport_size({"width": 320, "height": 900})
    page.goto(server.url + "/workbench/detail.html", wait_until="networkidle")

    result = page.evaluate("""() => {
      const card = document.querySelector('.card.growth');
      if (!card) return null;
      const cr = card.getBoundingClientRect();
      return {
        overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        card: {left: cr.left, right: cr.right},
        rows: Array.from(card.querySelectorAll('.probe')).map(row => {
          const spans = row.querySelectorAll(':scope > span');
          const a = spans[0].getBoundingClientRect();
          const b = spans[1].getBoundingClientRect();
          const sameLine = b.top < a.bottom - 0.5;
          return {
            label: spans[0].textContent,
            value: spans[1].textContent,
            a: {left: a.left, right: a.right, top: a.top, bottom: a.bottom},
            b: {left: b.left, right: b.right, top: b.top, bottom: b.bottom},
            sameLine,
            gap: sameLine ? b.left - a.right : b.top - a.bottom,
          };
        }),
      };
    }""")
    page.close()

    assert result, "growth card missing"
    assert result["overflow"] <= 0, f"detail overflows at 320 px by {result['overflow']}px"
    assert result["rows"], "growth card has no rows"
    for row in result["rows"]:
        assert row["a"]["left"] >= result["card"]["left"] - 0.5, row
        assert row["b"]["right"] <= result["card"]["right"] + 0.5, row
        assert row["gap"] >= 2, f"growth row cramped at 320 px: {row}"
