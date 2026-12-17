"""The GitHub Pages workbench workflow publishes from main only."""

import os

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
WORKFLOW = os.path.join(REPO, ".github", "workflows", "pages-workbench.yml")


def _body():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return fh.read()


def test_pages_workbench_only_triggers_from_main():
    body = _body()
    assert "branches: [main]" in body
    assert "coach/console-loop" not in body
    assert "workflow_dispatch:" in body


def test_pages_workbench_jobs_are_gated_to_main():
    body = _body()
    assert body.count("if: github.ref == 'refs/heads/main'") == 2


def test_pages_workbench_stages_only_the_workbench_and_data():
    body = _body()
    assert "docs/workbench" in body
    assert "docs/explorer/img" in body
    assert "docs/audio/manifest.json" in body
    assert "screenshots" in body
    assert "actions/upload-pages-artifact" in body
    assert "actions/deploy-pages" in body
