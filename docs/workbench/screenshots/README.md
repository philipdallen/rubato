# Coaching console screenshots

Before and after pictures of `docs/workbench/coach.html` on a static host — no
runner, no key — taken with Playwright against a plain HTTP server over `docs/`.

| File | Width | What it shows |
|---|---|---|
| `before-desktop-1280.png` | 1280 px | the console before the UX pass: no ordered flow, no saved-state badge, runner wording on a page with no runner |
| `before-narrow-420.png` | 420 px | the same page at 420 px |
| `after-desktop-1280.png` | 1280 px | the console after: the browser-only line, the seven-step flow, step headings, the seed badge, the inline error box, the approved state beside the seed and in the log |
| `after-narrow-420.png` | 420 px | the same page at 420 px, single column, no sideways scroll |

Both "after" pictures are taken after one full round — play the base, render
`phrase: quieter at bar 8`, approve — so the saved state, the session log and
the decision note are all in the frame.

To reproduce, serve `docs/` over plain HTTP, open `/workbench/coach.html`, play
the base, render that comment, approve, and screenshot at the two widths. The
tests in `tools/qa_frontend/tests/test_workbench_coach_hosted.py` cover the same
states; these files are for reading, not for assertions.
