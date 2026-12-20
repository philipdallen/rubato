"""Tests for the source-construct coverage audit (launch-protocol G2 gap)."""

import io

import mido
import pytest

from muse_ir import IRParseError
from muse_ir import coverage
from muse_ir.coverage import (
    audit_corpus,
    audit_source,
    midi_coverage,
    midi_exclusion_reason,
    musicxml_attribute_exclusion_reason,
    musicxml_coverage,
    musicxml_exclusion_reason,
)

from conftest import CORPUS_ROOT, corpus_path

SCORE = """<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0">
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


def test_every_corpus_construct_is_classified():
    reports = audit_corpus(CORPUS_ROOT)
    assert reports
    assert {r["format"] for r in reports} == {"musicxml", "midi"}
    bad = [(r["source"], r["unclassified"]) for r in reports if r["unclassified"]]
    assert bad == [], f"unclassified constructs in corpus sources: {bad}"
    bad_attrs = [
        (r["source"], r["unclassified_attributes"])
        for r in reports
        if r["unclassified_attributes"]
    ]
    assert bad_attrs == [], f"unclassified attributes in corpus sources: {bad_attrs}"


def test_read_and_excluded_constructs_are_classified():
    report = musicxml_coverage(io.BytesIO(SCORE.encode()), origin="test")
    assert report["format"] == "musicxml"
    assert report["unclassified"] == []
    # Open-vocabulary children of <dynamics>/<articulations> count as read.
    assert {"f", "staccato"} <= set(report["constructs"])


def test_unknown_musicxml_tag_is_unclassified():
    xml = SCORE.replace("</measure>", "<mystery/></measure>")
    report = musicxml_coverage(io.BytesIO(xml.encode()), origin="test")
    assert report["unclassified"] == ["mystery"]


def test_exclusion_catalogue_has_reasons():
    assert musicxml_exclusion_reason("clef") == "note-and-clef-engraving"
    assert musicxml_exclusion_reason("print") == "page-and-engraving-layout"
    assert musicxml_exclusion_reason("mystery") is None
    assert musicxml_attribute_exclusion_reason("dynamics") == "playback-metadata"
    assert (
        musicxml_attribute_exclusion_reason("fine")
        == "playback-navigation-not-modeled"
    )
    assert musicxml_attribute_exclusion_reason("tempo") is None
    assert musicxml_attribute_exclusion_reason("mystery") is None
    assert midi_exclusion_reason("control_change") == "channel-voice-not-modeled"
    assert midi_exclusion_reason("mystery") is None


def test_sound_attributes_are_classified():
    xml = SCORE.replace(
        "</measure>",
        '<sound tempo="120" dynamics="80" fine="yes"/></measure>',
    )
    report = musicxml_coverage(io.BytesIO(xml.encode()), origin="test")
    assert report["attributes"] == ["sound@dynamics", "sound@fine", "sound@tempo"]
    assert report["unclassified_attributes"] == []


def test_unknown_sound_attribute_is_unclassified():
    xml = SCORE.replace(
        "</measure>", '<sound dynamics="80" mystery="1"/></measure>'
    )
    report = musicxml_coverage(io.BytesIO(xml.encode()), origin="test")
    assert report["unclassified"] == []
    assert report["unclassified_attributes"] == ["sound@mystery"]


def test_midi_source_audit(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("track_name", name="Flute", time=0))
    track.append(mido.MetaMessage("set_tempo", tempo=500000, time=0))
    track.append(mido.MetaMessage("time_signature", numerator=4, denominator=4, time=0))
    track.append(mido.Message("program_change", program=73, time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    path = tmp_path / "test.mid"
    mid.save(str(path))

    report = audit_source(str(path))
    assert report["format"] == "midi"
    assert report["unclassified"] == []


def test_unknown_midi_message_is_unclassified(monkeypatch):
    class FakeMessage:
        type = "mystery"

    class FakeMidi:
        tracks = [[FakeMessage()]]

    monkeypatch.setattr(coverage.mido, "MidiFile", lambda *a, **k: FakeMidi())
    report = midi_coverage("ignored.mid")
    assert report["unclassified"] == ["mystery"]


def test_unsupported_extension_fails_loudly():
    with pytest.raises(IRParseError, match="unsupported source format"):
        audit_source("corpus/bach/bwv227.1.txt")
