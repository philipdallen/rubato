"""render-base: the uncoached seed, the playback a candidate is heard against.

The coaching loop needs two ears, not one: the seed as it stands (base) and
the seed with the comment compiled in (candidate). Before render-base the
base had no CLI path, so the page could only ever play the candidate.
"""

import json
import os
import sys
import wave

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "ir"))

from muse_rehearse import cli  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SEED = os.path.join(REPO, "seeds", "bwv227.1.seed.yaml")


def _render(args, capsys):
    rc = cli.main(args)
    out, err = capsys.readouterr()
    return rc, out, err


def test_render_base_writes_a_playable_wav(tmp_path, capsys):
    rc, out, _ = _render(["render-base", SEED, "--out-dir", str(tmp_path)],
                         capsys)
    assert rc == 0
    payload = json.loads(out)
    assert payload["kind"] == "base"
    assert payload["tier"] == "sine"
    wav_path = tmp_path / os.path.basename(payload["wav"])
    assert wav_path.is_file()
    with wave.open(str(wav_path)) as wf:
        assert wf.getframerate() == 44100
        assert wf.getnframes() > 0
    assert payload["notes"] == 279
    assert payload["duration_sec"] > 30.0


def test_render_base_is_deterministic(tmp_path, capsys):
    rc, out, _ = _render(["render-base", SEED, "--out-dir", str(tmp_path)],
                         capsys)
    assert rc == 0
    first = json.loads(out)
    rc, out, _ = _render(["render-base", SEED, "--out-dir", str(tmp_path)],
                         capsys)
    assert rc == 0
    second = json.loads(out)
    assert first["wav"] == second["wav"], "base filename is not content-addressed"
    assert first["sha256"] == second["sha256"], "base render is not deterministic"


def test_render_base_differs_from_the_candidate(tmp_path, capsys):
    """An audible directive must sound different from the base it forked."""
    rc, out, _ = _render(["render-base", SEED, "--out-dir", str(tmp_path)],
                         capsys)
    assert rc == 0
    base = json.loads(out)
    rc, out, _ = _render(["render-dry-run", SEED, "phrase: quieter at bar 8",
                          "--out-dir", str(tmp_path)], capsys)
    assert rc == 0
    cand = json.loads(out)
    assert base["kind"] == "base" and cand["kind"] == "candidate"
    assert base["wav"] != cand["wav"]
    assert base["sha256"] != cand["sha256"], (
        "the candidate WAV is byte-identical to the base — the directive is "
        "not audible")
    with open(tmp_path / os.path.basename(base["wav"]), "rb") as fh:
        base_bytes = fh.read()
    with open(tmp_path / os.path.basename(cand["wav"]), "rb") as fh:
        cand_bytes = fh.read()
    assert base_bytes != cand_bytes


def test_render_base_samples_tier_without_root_is_a_clear_error(tmp_path, capsys):
    """The samples tier fails loudly when the sample root is absent."""
    env = os.environ.pop("RUBATO_SAMPLE_ROOT", None)
    try:
        rc, _, err = _render(["render-base", SEED, "--tier", "samples",
                              "--out-dir", str(tmp_path)], capsys)
    finally:
        if env is not None:
            os.environ["RUBATO_SAMPLE_ROOT"] = env
    assert rc == 1
    assert "sample root" in err.lower()


def test_render_base_writes_nothing_outside_the_render_dir(tmp_path, capsys):
    seeds_before = {
        os.path.join(root, f): os.path.getmtime(os.path.join(root, f))
        for root, _d, files in os.walk(os.path.join(REPO, "seeds"))
        for f in files
    }
    rc, _, _ = _render(["render-base", SEED, "--out-dir", str(tmp_path)],
                       capsys)
    assert rc == 0
    seeds_after = {
        os.path.join(root, f): os.path.getmtime(os.path.join(root, f))
        for root, _d, files in os.walk(os.path.join(REPO, "seeds"))
        for f in files
    }
    assert seeds_after == seeds_before, "render-base touched the seed tree"


def test_render_base_is_allowlisted_in_the_runner():
    from muse_workbench_runner.runner import COMMANDS

    assert "muse_rehearse.render-base" in COMMANDS
    with open(os.path.join(REPO, "workbench.config.json")) as fh:
        config = json.load(fh)
    assert "muse_rehearse.render-base" in config["allowlist"]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
