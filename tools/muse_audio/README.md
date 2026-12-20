# muse_audio — workbench render bridge (issue #243)

Seed revision → mockup → WAV, closing the ear gap in the seed-iteration
loop (`docs/seed-iteration.md`). The workbench page
(`docs/workbench/detail.html`) shows seed + probes + growth diffs; this
tool produces the audio the page's per-revision players point at.

## Usage

```bash
# deterministic stand-in renders (both committed bwv227.1 revisions):
python3 tools/muse_audio/cli.py corpus/bach/bwv227.1.mxl \
    --seed seeds/bwv227.1.v1.seed.yaml --label v1
python3 tools/muse_audio/cli.py corpus/bach/bwv227.1.mxl \
    --seed seeds/bwv227.1.v2.seed.yaml --label v2

# live LLM render (real L1.3 loop, Gemini free tier):
python3 tools/muse_audio/cli.py corpus/bach/bwv227.1.mxl \
    --seed seeds/bwv227.1.v2.seed.yaml --label v2 --live
```

Then rebuild `docs/audio/manifest.json` from the rendered set via
`muse_audio.write_manifest(...)` (see cli output). The manifest is
committed (it is the page's index); WAVs stay session-local per
`docs/audio/README.md` (regenerate on demand — stand-ins reproduce
byte-for-byte; `llm-*` entries are artifacts of a moment).

## Mockup paths

- **stand-in** (default): flat-velocity notes (probe-engine/G1 stand-in
  convention) parametrized by the seed's audible parameters — the tempo
  range as an arch, `tempo_flex` variation points as raised-cosine tempo
  dips inside their regions, `part_gains` as per-part render gains, and
  `articulation.rubato_pstdev_ms` as fixed-seed Gaussian onset offsets —
  so every performance verb in the directive grammar is audible:
  `tempo_arch` and `phrase` move the tempo map, `rebalance` moves the
  balance, `rubato` moves the timing. Assertions (`hold`) are
  constraints and stay silent. Deterministic per (work, seed).
- **live** (`--live`): `muse_generate.generate_mockup` through
  `GeminiProvider(live=True)`. The schema-v1 indexed dict is converted to
  the Mockup model (`_schema_dict_to_mockup`); the work's ppq is stamped
  so L2 renders real durations (#246).

D20: WAVs only cross the boundary. Mockups never leave the pipeline.

## API

- `render_revision(work_path, seed_path, label, out_dir=..., live=False,
  provider=None) -> RenderResult`
- `render_seed(work, seed, out_path, tier="sine", sample_root=None)` —
  the in-memory path for uncommitted candidates (the coaching loop's
  ear: `muse_rehearse render-dry-run` calls it). `tier="sine"` is the
  instant envelope-at-pitch stand-in; `tier="samples"` renders through
  the muse_sample VSCO 2 CE pools (needs the sample root, via argument
  or `RUBATO_SAMPLE_ROOT`). Returns `(duration_sec, notes, sha256,
  library)`.
- `write_manifest(results, out_dir=..., published=()) -> path`
  (`published` lists WAVs actually served with the site; empty by default
  because rendered WAVs stay session-local and Pages copies only the manifest)
- `AUDIO_DIR` (docs/audio), `RenderResult` dataclass

## Dependencies

tools/ir, tools/muse_seed, tools/muse_mockup, tools/muse_render,
tools/muse_generate + tools/muse_provider (live path only). Runtime deps
per `tools/requirements.test.txt`.

## Tests

```
cd tools && python -m pytest muse_audio -q
```

Test spec: [tests/closed_20260824-233000_workbench-audio.md](../../tests/closed_20260824-233000_workbench-audio.md).
