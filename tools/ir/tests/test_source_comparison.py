"""Tests for the source-vs-decoded comparison (launch-protocol G2 gap)."""

import mido

from muse_ir import coverage, comparison, load_musicxml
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
    # <sound> without a tempo attribute is classified read, but only its tempo
    # attribute is carried into the IR, so it leaves no trace.
    xml = SCORE.replace("</measure>", '<sound dynamics="80"/></measure>')
    path = tmp_path / "dropped.musicxml"
    path.write_text(xml)
    report = compare_source(str(path))
    assert "sound" in report["read"]
    assert report["untraced"] == ["sound"]


def test_instrument_name_is_carried_in_standard_and_direct_positions(tmp_path):
    direct = (
        "<part-name>Flute</part-name>"
        "<instrument-name>Flute</instrument-name></score-part>"
    )
    standard = (
        "<part-name>Flute</part-name>"
        "<score-instrument id=\"P1-I1\"><instrument-name>Flute</instrument-name>"
        "</score-instrument></score-part>"
    )
    for label, replacement in (("standard", standard), ("direct", direct)):
        path = tmp_path / f"{label}.musicxml"
        path.write_text(
            SCORE.replace("<part-name>Flute</part-name></score-part>", replacement)
        )
        work = load_musicxml(str(path))
        assert work.parts[0].instrument.name == "Flute"
        assert compare_source(str(path))["untraced"] == []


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


def test_real_corpus_comparison_finds_no_untraced_constructs():
    reports = compare_corpus(CORPUS_ROOT)
    assert reports
    assert {r["format"] for r in reports} == {"musicxml", "midi"}
    bad = [(r["source"], r["untraced"]) for r in reports if r["untraced"]]
    assert bad == [], f"untraced read constructs: {bad}"
    by_source = {r["source"]: r for r in reports}
    for source in (
        "bach/bwv227.1.mxl",
        "bach/bwv227.3.mxl",
        "beethoven/beethoven-sym5-mov1.xml",
        "beethoven/beethoven-sym9.xml",
        "schubert/death-and-the-maiden.mxl",
    ):
        assert "instrument-name" in by_source[source]["read"]
        assert by_source[source]["untraced"] == []
