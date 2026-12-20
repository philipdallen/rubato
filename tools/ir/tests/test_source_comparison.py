"""Tests for the source-vs-decoded comparison (launch-protocol G2 gap)."""

import mido

from muse_ir import coverage, comparison
from muse_ir.comparison import compare_corpus, compare_source

from conftest import CORPUS_ROOT

SCORE = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
  <work><work-title>Test</work-title></work>
  <part-list>
    <score-part id="P1"><part-name>Flute</part-name></score-part>
  </part-list>
  <part id="P1">
    <measure number="1">
      <attributes>
        <divisions>1</divisions>
        <key><fifths>0</fifths><mode>major</mode></key>
        <time><beats>4</beats><beat-type>4</beat-type></time>
      </attributes>
      <direction><direction-type><dynamics><f/></dynamics></direction-type></direction>
      <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration>
        <notations><articulations><staccato/></articulations></notations>
      </note>
    </measure>
  </part>
</score-partwise>
"""


def test_carrier_maps_cover_every_read_construct():
    assert set(comparison.MUSICXML_CARRIER) == set(coverage.MUSICXML_READ)
    assert set(comparison.MIDI_CARRIER) == set(coverage.MIDI_READ)


def test_clean_musicxml_source_leaves_no_untraced_constructs(tmp_path):
    path = tmp_path / "clean.musicxml"
    path.write_text(SCORE)
    report = compare_source(str(path))
    assert report["format"] == "musicxml"
    assert {"f", "staccato"} <= set(report["read"])
    assert report["untraced"] == []


def test_read_musicxml_construct_not_carried_is_reported(tmp_path):
    # Instrument name sits in its standard score-instrument position, which the
    # parser does not read, so no Instrument.name reaches the IR.
    xml = SCORE.replace(
        "<part-name>Flute</part-name></score-part>",
        "<part-name>Flute</part-name>"
        "<score-instrument id=\"P1-I1\"><instrument-name>Flute</instrument-name>"
        "</score-instrument></score-part>",
    )
    path = tmp_path / "dropped.musicxml"
    path.write_text(xml)
    report = compare_source(str(path))
    assert report["untraced"] == ["instrument-name"]


def test_dropped_midi_lyric_is_reported(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("track_name", name="Flute", time=0))
    track.append(mido.MetaMessage("set_tempo", tempo=500000, time=0))
    track.append(mido.MetaMessage("time_signature", numerator=4, denominator=4, time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    # A lyric with no following note has no note to attach to and is dropped.
    track.append(mido.MetaMessage("lyrics", text="orphan", time=0))
    path = tmp_path / "orphan.mid"
    mid.save(str(path))

    report = compare_source(str(path))
    assert report["format"] == "midi"
    assert "lyrics" in report["read"]
    assert report["untraced"] == ["lyrics"]


def test_real_corpus_comparison_scans_and_reports_known_gap():
    reports = compare_corpus(CORPUS_ROOT)
    assert reports
    assert {r["format"] for r in reports} == {"musicxml", "midi"}
    unexpected = [
        (r["source"], r["untraced"])
        for r in reports
        if set(r["untraced"]) - {"instrument-name"}
    ]
    assert unexpected == [], f"unexpected untraced read constructs: {unexpected}"
    gaps = [r for r in reports if r["untraced"]]
    assert gaps, "expected the known instrument-name gap to surface"
    assert all(r["untraced"] == ["instrument-name"] for r in gaps)
    assert {r["format"] for r in gaps} == {"musicxml"}
