# qa_frontend — Tier 2 headless DOM tests

Playwright + headless Chromium against a local static server. The explorer
page executes for real: the work-list populates, row clicks render detail,
piano-roll images resolve, the fetch-failure fallback shows, and console
errors fail the suite.

## Setup (one-time)

```bash
pip install playwright          # now covered by tools/requirements.test.txt (#238)
python3 -m playwright install chromium
```

The unified runner handles both: `pip` deps come from
tools/requirements.test.txt, and `./tools/run_tests.sh --full` installs
Chromium for the qa_frontend suite automatically (fast tier never touches
the browser).

## Tests

```bash
cd tools/qa_frontend && python3 -m pytest   # full DOM suite, ~65s
```

Registered in `tools/run_tests.sh` as a slow-tier suite (Chromium download
is a one-time environment cost; CI caches it). Live count:
`./tools/run_tests.sh --list`.

## Coverage

- work-list populates (15 rows), per-row parts/notes meta
- row click renders detail (stats grid, pattern table, part names)
- piano-roll `<img>` resolves (naturalWidth > 0)
- back button returns to the list
- fetch failure → visible error fallback (route-aborted JSON)
- zero console errors on load
- data endpoint serves valid JSON
- shared site nav mounts on every surface, markup identical, every route
  resolves 200, and the detail-page revision jump links open their target
  (`test_workbench_nav.py`, slow tier — #304)
- every same-origin link resolves, on disk and over HTTP, plus deep-link
  behavior and boardroom content-page links (`test_site_links.py` — #310)
- every `path#fragment` link finds its anchor on the target page, resolved
  against **rendered** pages so JS-built anchors are covered
  (`test_anchor_fragments.py` — #313)
- every served page fits a six-width sweep (320/375/768/900/1024/1280) with
  the offending element named on failure (`test_mobile_widths.py` — #314)
- the coaching console's whole loop, in a real browser against the real
  runner on one origin: the score opens (piano-roll image loads, follows the
  work, falls back when a work has no image), Play base returns a real WAV,
  a typed or spoken comment renders base + coached audio with the difference
  explained and byte-different WAVs, Approve issues the commit path and
  reports what was written, Continue coaching writes nothing and keeps the
  round, every control has a hover/focus tooltip inside the viewport, the
  samples tier explains a missing sample root, and no console errors
  (`test_workbench_coach_console.py`)
- the same console on a **static host** — `docs/` over a plain HTTP server,
  so there is no `/api/run`, no sample library and no key, like the Cloudflare
  Worker that serves the hosted workbench: Play base and Render synthesise
  sine audio in the page, a typed or spoken comment comes back with the
  base/coached comparison and the change sentence, Approve saves the
  directive, revision and session log in `localStorage` and a reload keeps
  them, Continue writes nothing, the samples tier says what it needs, an
  invalid comment makes no request at all, and the page's engine is checked
  for parity against the Python compiler, scorer and renderer
  (`test_workbench_coach_hosted.py`)
- the console's first-run UX on that static host: one plain line saying
  coaching runs and saves in this browser, a seven-step ordered flow whose
  chips follow the conductor (base → write → render → listen → approve →
  export), invalid comments that name the mistake and the fix inline with no
  request, the approved state visible beside the seed picker and in the
  session log and still there after a reload, no runner or Python wording
  anywhere in the static page, no sideways scroll and no clipped control at
  420 px, and a Tab order that follows the flow with labelled Base/Coached
  players (`test_workbench_coach_hosted.py`)

Screenshots of the page before and after that UX pass, at 1280 px and 420 px,
are in `docs/workbench/screenshots/`.

## Mobile overflow: the shared helper

`tools/qa_frontend/overflow.py` holds `PAGES`, `WIDTHS`, `measure()` and
`assert_no_overflow()`. Three near-identical per-page assertions used to
exist; that fragmentation is why #309 (workbench pages overflowing) shipped —
the pages with pins were clean and nobody added a third.

Adding a surface is now one line in `PAGES`; a registry test fails if the
site grows a page that is not listed. The helper reports *which element*
overflows (skipping elements clipped by a scroll container, which cannot
widen the page), because diagnosing #309 and #314 meant enumerating offenders
by hand.
