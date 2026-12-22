"""Tests for the source-vs-decoded comparison (launch-protocol G2 gap)."""

import mido

from muse_ir import coverage, comparison, load_midi, load_musicxml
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
    assert set(comparison.MUSICXML_ATTRIBUTE_CARRIER) == set(
        coverage.MUSICXML_READ_ATTRIBUTES
    )
    assert set(comparison.MIDI_CARRIER) == set(coverage.MIDI_READ)


def test_clean_musicxml_source_leaves_no_untraced_constructs(tmp_path):
    path = tmp_path / "clean.musicxml"
    path.write_text(SCORE)
    report = compare_source(str(path))
    assert report["format"] == "musicxml"
    assert {"f", "staccato"} <= set(report["read"])
    assert report["untraced"] == []


def test_read_musicxml_construct_not_carried_is_reported(tmp_path):
    # <offset> only traces through a direction with a carried mark; a
    # direction with only words leaves no IR field, so <offset> is untraced.
    xml = SCORE.replace(
        "<direction><direction-type><dynamics><f/></dynamics></direction-type></direction>",
        "<direction><direction-type><words>dolce</words></direction-type>"
        "<offset>1</offset></direction>",
    )
    path = tmp_path / "dropped.musicxml"
    path.write_text(xml)
    report = compare_source(str(path))
    assert "offset" in report["read"]
    assert set(report["untraced"]) == {"direction", "direction-type", "offset"}


def test_sound_non_tempo_attributes_are_documented_exclusions(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        '<sound dynamics="80"/><sound fine="yes"/><sound dacapo="yes"/></measure>',
    )
    path = tmp_path / "excluded.musicxml"
    path.write_text(xml)
    report = compare_source(str(path))
    assert report["attributes"] == [
        "sound@dacapo",
        "sound@dynamics",
        "sound@fine",
    ]
    assert report["untraced"] == []


def test_unlisted_sound_attribute_is_reported(tmp_path):
    xml = SCORE.replace(
        "</measure>", '<sound dynamics="80" mystery="1"/></measure>'
    )
    path = tmp_path / "unlisted.musicxml"
    path.write_text(xml)
    report = compare_source(str(path))
    assert report["untraced"] == ["sound@mystery"]
    assert coverage.audit_source(str(path))["unclassified_attributes"] == [
        "sound@mystery"
    ]


def test_offset_shifts_direction_mark_tick(tmp_path):
    xml = SCORE.replace(
        "<direction><direction-type><dynamics><f/></dynamics></direction-type></direction>",
        "<direction><direction-type><dynamics><f/></dynamics></direction-type>"
        "<offset>2</offset></direction>",
    )
    path = tmp_path / "offset.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    assert [d.tick for d in work.parts[0].dynamics] == [2]
    report = compare_source(str(path))
    assert report["untraced"] == []
    assert report["timing_mismatches"] == []


def test_offset_shifts_sound_tempo_mark(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        "<direction><direction-type><words>rit.</words></direction-type>"
        '<offset>1</offset><sound tempo="120"/></direction></measure>',
    )
    path = tmp_path / "offset-tempo.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # The measure's existing note ends at tick 4; <offset>1</offset> shifts
    # the tempo mark to tick 5.
    assert (5, 120000) in work.maps.tempo
    assert compare_source(str(path))["timing_mismatches"] == []


def test_backup_and_forward_shift_note_onsets(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        '<note><pitch><step>C</step><octave>5</octave></pitch>'
        "<duration>2</duration><voice>1</voice></note>"
        "<backup><duration>2</duration></backup>"
        "<forward><duration>1</duration></forward>"
        '<note><pitch><step>E</step><octave>4</octave></pitch>'
        "<duration>1</duration><voice>2</voice></note></measure>",
    )
    path = tmp_path / "timing.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # Existing note ends at 4; C5 ends at 6; <backup>2</backup> returns to
    # 4; <forward>1</forward> moves to 5 for E4.
    assert sorted(n.onset for n in work.parts[0].notes) == [0, 4, 5]
    report = compare_source(str(path))
    assert report["untraced"] == []
    assert report["timing_mismatches"] == []


def test_dropped_timing_effect_is_reported(tmp_path, monkeypatch):
    xml = SCORE.replace(
        "</measure>",
        '<note><pitch><step>C</step><octave>5</octave></pitch>'
        "<duration>2</duration><voice>1</voice></note>"
        "<backup><duration>2</duration></backup>"
        '<note><pitch><step>E</step><octave>4</octave></pitch>'
        "<duration>2</duration><voice>2</voice></note></measure>",
    )
    path = tmp_path / "dropped-timing.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    for note in work.parts[0].notes:
        if note.pitch == 64:
            note.onset = 6  # as if <backup> had been ignored
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert any("<backup>/<forward> note onsets differ" in m for m in report["timing_mismatches"])


def test_key_signature_values_match_source(tmp_path):
    xml = SCORE.replace(
        "<key><fifths>0</fifths><mode>major</mode></key>",
        "<key><fifths>-2</fifths><mode>minor</mode></key>",
    ).replace(
        "</measure>",
        "<attributes><key><fifths>1</fifths></key></attributes></measure>",
    )
    path = tmp_path / "keys.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # The second key has no <mode> and defaults to major at tick 4.
    assert sorted(work.maps.key) == [(0, -2, "minor"), (4, 1, "major")]
    assert compare_source(str(path))["value_mismatches"] == []


def test_wrong_key_signature_value_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "wrong-key.musicxml"
    path.write_text(SCORE)
    work = load_musicxml(str(path))
    work.maps.key = [(0, 1, "major")]
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "key signature map differs: missing [(0, 0, 'major')], "
        "extra [(0, 1, 'major')]"
    ]


def test_midi_key_signature_values_match_source(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("key_signature", key="F", time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    track.append(mido.MetaMessage("key_signature", key="D", time=0))
    path = tmp_path / "keys.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    assert sorted(work.maps.key) == [(0, -1, "major"), (480, 2, "major")]
    assert compare_source(str(path))["value_mismatches"] == []


def test_midi_wrong_key_signature_value_is_reported(tmp_path, monkeypatch):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("key_signature", key="F", time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    path = tmp_path / "wrong-key.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    work.maps.key = [(0, 0, "major")]
    monkeypatch.setattr(comparison, "load_midi", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "key signature map differs: missing [(0, -1, 'major')], "
        "extra [(0, 0, 'major')]"
    ]


def test_meter_values_match_source(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        "<attributes><time><beats>3</beats><beat-type>4</beat-type></time>"
        "</attributes></measure>",
    )
    path = tmp_path / "meters.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # The first note ends at tick 4; the new 3/4 starts there.
    assert sorted(work.maps.meter) == [(0, 4, 4), (4, 3, 4)]
    assert compare_source(str(path))["value_mismatches"] == []


def test_wrong_meter_value_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "wrong-meter.musicxml"
    path.write_text(SCORE)
    work = load_musicxml(str(path))
    work.maps.meter = [(0, 3, 4)]
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "meter map differs: missing [(0, 4, 4)], extra [(0, 3, 4)]"
    ]


def test_midi_meter_values_match_source(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("time_signature", numerator=4, denominator=4, time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    track.append(mido.MetaMessage("time_signature", numerator=3, denominator=4, time=0))
    path = tmp_path / "meters.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    assert sorted(work.maps.meter) == [(0, 4, 4), (480, 3, 4)]
    assert compare_source(str(path))["value_mismatches"] == []


def test_midi_wrong_meter_value_is_reported(tmp_path, monkeypatch):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("time_signature", numerator=3, denominator=4, time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    path = tmp_path / "wrong-meter.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    work.maps.meter = [(0, 4, 4)]
    monkeypatch.setattr(comparison, "load_midi", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "meter map differs: missing [(0, 3, 4)], extra [(0, 4, 4)]"
    ]


def test_dynamics_marks_match_source(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        "<direction><direction-type><dynamics><sf/><f/></dynamics>"
        "</direction-type><offset>1</offset></direction>"
        "<direction><direction-type><dynamics>"
        "<other-dynamics>sempre p</other-dynamics></dynamics>"
        "</direction-type></direction></measure>",
    )
    path = tmp_path / "dynamics.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # The note ends at tick 4; <offset>1</offset> places the first mark at
    # tick 5, and the second mark follows at tick 4.
    assert sorted((d.tick, d.text) for d in work.parts[0].dynamics) == [
        (0, "f"),
        (4, "sempre p"),
        (5, "sff"),
    ]
    assert compare_source(str(path))["value_mismatches"] == []


def test_wrong_dynamics_text_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "wrong-dynamics.musicxml"
    path.write_text(SCORE)
    work = load_musicxml(str(path))
    work.parts[0].dynamics[0].text = "p"
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "P1: dynamics differ: missing [(0, 'f')], extra [(0, 'p')]"
    ]


def test_tempo_values_match_source(tmp_path):
    xml = SCORE.replace(
        "<direction><direction-type><dynamics><f/></dynamics></direction-type></direction>",
        '<direction><direction-type><dynamics><f/></dynamics></direction-type>'
        '<sound tempo="90"/></direction>',
    ).replace(
        "</measure>",
        "<direction><direction-type><words>rit.</words></direction-type>"
        '<offset>1</offset><sound tempo="72.5"/></direction></measure>',
    )
    path = tmp_path / "tempo.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # The note ends at tick 4; <offset>1</offset> places the rit. at tick 5.
    assert sorted(work.maps.tempo) == [(0, 90000), (5, 72500)]
    assert compare_source(str(path))["value_mismatches"] == []


def test_wrong_tempo_value_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "wrong-tempo.musicxml"
    path.write_text(SCORE.replace("</measure>", '<sound tempo="90"/></measure>'))
    work = load_musicxml(str(path))
    work.maps.tempo = [(4, 80000)]
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "tempo map differs: missing [(4, 90000)], extra [(4, 80000)]"
    ]


def test_dropped_tempo_mark_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "dropped-tempo.musicxml"
    path.write_text(SCORE.replace("</measure>", '<sound tempo="90"/></measure>'))
    work = load_musicxml(str(path))
    work.maps.tempo = []
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "tempo map differs: missing [(4, 90000)], extra []"
    ]


def test_conflicting_tempo_resolves_first_wins(tmp_path, monkeypatch):
    # Two single-note parts each carry a different tempo at tick 0; the first
    # part's value wins and the second is warned.
    xml = SCORE.replace(
        "<direction><direction-type><dynamics><f/></dynamics></direction-type></direction>",
        '<direction><direction-type><dynamics><f/></dynamics></direction-type>'
        '<sound tempo="90"/></direction>',
    ).replace(
        "</score-partwise>",
        "<part id=\"P2\">"
        "<measure number=\"1\">"
        "<attributes><divisions>1</divisions></attributes>"
        '<direction><sound tempo="60"/></direction>'
        "<note><pitch><step>G</step><octave>4</octave></pitch>"
        "<duration>4</duration></note>"
        "</measure>"
        "</part>"
        "</score-partwise>",
    )
    path = tmp_path / "conflict-tempo.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    assert work.maps.tempo == [(0, 90000)]
    assert any("conflicting tempo at tick 0" in w for w in work.meta.warnings)
    assert compare_source(str(path))["value_mismatches"] == []
    work.maps.tempo = [(0, 60000)]  # as if last-wins
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "tempo map differs: missing [(0, 90000)], extra [(0, 60000)]"
    ]


def test_metronome_tempo_matches_sound_tempo(tmp_path):
    xml = SCORE.replace(
        "<direction><direction-type><dynamics><f/></dynamics></direction-type></direction>",
        "<direction><direction-type><metronome><beat-unit>quarter</beat-unit>"
        "<per-minute>90</per-minute></metronome></direction-type>"
        '<sound tempo="90"/></direction>',
    ).replace(
        "</measure>",
        "<direction><direction-type><metronome><beat-unit>half</beat-unit>"
        "<beat-unit-dot/><per-minute>60</per-minute></metronome>"
        "</direction-type>"
        '<sound tempo="180"/></direction></measure>',
    )
    path = tmp_path / "metronome.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # Dotted half at 60 = three quarters per beat -> 180 quarter-bpm.
    assert sorted(work.maps.tempo) == [(0, 90000), (4, 180000)]
    report = compare_source(str(path))
    assert report["value_mismatches"] == []
    assert report["source_conflicts"] == []


def test_metronome_conflict_is_logged_and_keeps_sound_tempo(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        "<direction><direction-type><metronome><beat-unit>quarter</beat-unit>"
        "<per-minute>116</per-minute></metronome></direction-type>"
        '<sound tempo="384"/></direction></measure>',
    )
    path = tmp_path / "metronome-conflict.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    assert work.maps.tempo == [(4, 384000)]
    assert any("metronome mark(s) present" in w for w in work.meta.warnings)
    report = compare_source(str(path))
    assert report["value_mismatches"] == []
    assert report["source_conflicts"] == [
        "P1: metronome tempo conflict at tick 4: metronome quarter=116 "
        "(116000 milli-bpm), kept <sound tempo> 384000 milli-bpm"
    ]


def test_metronome_without_sound_tempo_is_logged(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        "<direction><direction-type><metronome><beat-unit>quarter</beat-unit>"
        "<per-minute>100</per-minute></metronome></direction-type>"
        "</direction></measure>",
    )
    path = tmp_path / "metronome-orphan.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    assert work.maps.tempo == []
    report = compare_source(str(path))
    assert report["value_mismatches"] == []
    assert report["source_conflicts"] == [
        "P1: metronome tempo conflict at tick 4: metronome quarter=100 "
        "(100000 milli-bpm), no <sound tempo> at that tick"
    ]


def test_midi_tempo_values_match_source(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=500000, time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    track.append(mido.MetaMessage("set_tempo", tempo=250000, time=0))
    path = tmp_path / "tempo.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    assert sorted(work.maps.tempo) == [(0, 120000), (480, 240000)]
    assert compare_source(str(path))["value_mismatches"] == []


def test_midi_wrong_tempo_value_is_reported(tmp_path, monkeypatch):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=500000, time=0))
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    path = tmp_path / "wrong-tempo.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    work.maps.tempo = [(0, 100000)]
    monkeypatch.setattr(comparison, "load_midi", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "tempo map differs: missing [(0, 120000)], extra [(0, 100000)]"
    ]


def test_midi_missing_tempo_uses_default_without_mismatch(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    path = tmp_path / "default-tempo.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    assert work.maps.tempo == [(0, 120000)]
    assert compare_source(str(path))["value_mismatches"] == []


def test_dropped_dynamics_mark_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "dropped-dynamics.musicxml"
    path.write_text(SCORE)
    work = load_musicxml(str(path))
    work.parts[0].dynamics = []
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "P1: dynamics differ: missing [(0, 'f')], extra []"
    ]


def test_hairpin_values_match_source(tmp_path):
    xml = SCORE.replace(
        "<note>",
        '<direction><direction-type><wedge type="crescendo"/></direction-type>'
        "</direction><note>",
    ).replace(
        "</measure>",
        '<direction><direction-type><wedge type="stop"/></direction-type>'
        "</direction></measure>",
    )
    path = tmp_path / "hairpins.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # The crescendo opens at tick 0; the stop follows the note at tick 4.
    assert [
        (h.kind, h.start_tick, h.end_tick) for h in work.parts[0].hairpins
    ] == [("crescendo", 0, 4)]
    assert compare_source(str(path))["value_mismatches"] == []


def test_wrong_hairpin_end_is_reported(tmp_path, monkeypatch):
    xml = SCORE.replace(
        "<note>",
        '<direction><direction-type><wedge type="diminuendo"/></direction-type>'
        "</direction><note>",
    ).replace(
        "</measure>",
        '<direction><direction-type><wedge type="stop"/></direction-type>'
        "</direction></measure>",
    )
    path = tmp_path / "wrong-hairpin.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    work.parts[0].hairpins[0].end_tick = 5
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "P1: hairpins differ: missing [('diminuendo', 0, 4)], "
        "extra [('diminuendo', 0, 5)]"
    ]


def test_dropped_hairpin_is_reported(tmp_path, monkeypatch):
    xml = SCORE.replace(
        "<note>",
        '<direction><direction-type><wedge type="crescendo"/></direction-type>'
        "</direction><note>",
    ).replace(
        "</measure>",
        '<direction><direction-type><wedge type="stop"/></direction-type>'
        "</direction></measure>",
    )
    path = tmp_path / "dropped-hairpin.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    work.parts[0].hairpins = []
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "P1: hairpins differ: missing [('crescendo', 0, 4)], extra []"
    ]


def test_midi_missing_time_signature_uses_default_without_mismatch(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    path = tmp_path / "default-meter.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    assert work.maps.meter == [(0, 4, 4)]
    assert compare_source(str(path))["value_mismatches"] == []


def test_note_values_match_source(tmp_path):
    xml = SCORE.replace(
        "</measure>",
        "<note><rest/><duration>2</duration><voice>2</voice></note>"
        "<note><pitch><step>E</step><octave>4</octave></pitch>"
        "<duration>2</duration><chord/><voice>1</voice></note>"
        "<note><grace/><pitch><step>G</step><octave>4</octave></pitch>"
        "<voice>1</voice></note>"
        "<note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch>"
        "<duration>2</duration><voice>1</voice></note></measure>",
    )
    path = tmp_path / "notes.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # Existing C4 spans ticks 0..4; the rest 4..6 in voice 2; the chord E4
    # sits at the rest's onset (4) without moving the cursor; the grace G4
    # is a zero-duration event at 6; F#4 spans 6..8.
    assert sorted(
        (
            (n.onset, n.pitch, n.duration, n.is_rest, n.voice)
            for n in work.parts[0].notes
        ),
        key=lambda t: (t[0], -1 if t[1] is None else t[1], t[2:]),
    ) == [
        (0, 60, 4, False, 1),
        (4, None, 2, True, 2),
        (4, 64, 2, False, 1),
        (6, 66, 2, False, 1),
        (6, 67, 0, False, 1),
    ]
    assert compare_source(str(path))["value_mismatches"] == []


def test_wrong_note_pitch_is_reported(tmp_path, monkeypatch):
    path = tmp_path / "wrong-pitch.musicxml"
    path.write_text(SCORE)
    work = load_musicxml(str(path))
    work.parts[0].notes[0].pitch = 62  # as if <alter> had been misread
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "P1: notes differ: missing 1 [(0, 60, 4, False, 1)], "
        "extra 1 [(0, 62, 4, False, 1)]"
    ]


def test_wrong_chord_onset_rule_is_reported(tmp_path, monkeypatch):
    xml = SCORE.replace(
        "</measure>",
        "<note><pitch><step>E</step><octave>4</octave></pitch>"
        "<duration>2</duration><chord/><voice>1</voice></note></measure>",
    )
    path = tmp_path / "wrong-chord.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    for note in work.parts[0].notes:
        if note.pitch == 64:
            note.onset = 6  # as if <chord/> advanced the cursor to 4+2
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "P1: notes differ: missing 1 [(0, 64, 2, False, 1)], "
        "extra 1 [(6, 64, 2, False, 1)]"
    ]


def test_dropped_duplicate_note_is_reported(tmp_path, monkeypatch):
    xml = SCORE.replace(
        "</measure>",
        "<note><pitch><step>C</step><octave>4</octave></pitch>"
        "<duration>4</duration><chord/><voice>1</voice></note></measure>",
    )
    path = tmp_path / "duplicate-note.musicxml"
    path.write_text(xml)
    work = load_musicxml(str(path))
    # Two identical C4 notes exist at tick 0/voice 1. Drop one: the multiset
    # check catches the count loss, where a set comparison would see no change.
    notes = work.parts[0].notes
    del notes[next(i for i, n in enumerate(notes) if n.pitch == 60 and n.onset == 0)]
    monkeypatch.setattr(comparison, "load_musicxml", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "P1: notes differ: missing 1 [(0, 60, 4, False, 1)], extra 0 []"
    ]


def test_midi_note_values_match_source(tmp_path):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_on", note=64, velocity=90, time=240))
    track.append(mido.Message("note_off", note=60, velocity=0, time=240))
    track.append(mido.Message("note_off", note=64, velocity=0, time=0))
    path = tmp_path / "notes.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    assert sorted((n.onset, n.pitch, n.duration) for n in work.parts[0].notes) == [
        (0, 60, 480),
        (240, 64, 240),
    ]
    assert compare_source(str(path))["value_mismatches"] == []


def test_midi_wrong_note_duration_is_reported(tmp_path, monkeypatch):
    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.Message("note_on", note=60, velocity=80, time=0))
    track.append(mido.Message("note_off", note=60, velocity=0, time=480))
    path = tmp_path / "wrong-duration.mid"
    mid.save(str(path))
    work = load_midi(str(path))
    work.parts[0].notes[0].duration = 240
    monkeypatch.setattr(comparison, "load_midi", lambda p: work)
    report = compare_source(str(path))
    assert report["value_mismatches"] == [
        "track0: notes differ: missing 1 [(0, 60, 480)], "
        "extra 1 [(0, 60, 240)]"
    ]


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
    timing_bad = [
        (r["source"], r["timing_mismatches"])
        for r in reports
        if r["timing_mismatches"]
    ]
    value_bad = [
        (r["source"], r["value_mismatches"])
        for r in reports
        if r["value_mismatches"]
    ]
    conflicts = {
        r["source"]: r["source_conflicts"]
        for r in reports
        if r["source_conflicts"]
    }
    # Also confirm the corpus has non-tempo <sound> attributes that the audit
    # treats as documented exclusions rather than silent drops.
    audit = {r["source"]: r for r in coverage.audit_corpus(CORPUS_ROOT)}
    assert audit["beethoven/beethoven-sym5-mov1.xml"]["unclassified_attributes"] == []
    assert audit["schubert/death-and-the-maiden.mxl"]["unclassified_attributes"] == []
    assert "sound@dynamics" in audit["beethoven/beethoven-sym5-mov1.xml"]["attributes"]
    assert "sound@fine" in audit["schubert/death-and-the-maiden.mxl"]["attributes"]
    assert bad == [], f"untraced read constructs: {bad}"
    assert timing_bad == [], f"timing mismatches: {timing_bad}"
    assert value_bad == [], f"value mismatches: {value_bad}"
    # Metronome/<sound tempo> disagreements warn, not fail: both values are
    # logged as source conflicts (three known conflicts in Beethoven 9 and
    # Schubert).
    assert conflicts == {
        "beethoven/beethoven-sym9.xml": [
            "P1: metronome tempo conflict at tick 145032: metronome quarter=84 "
            "(126000 milli-bpm), kept <sound tempo> 198000 milli-bpm",
            "P1: metronome tempo conflict at tick 56712: metronome quarter=116 "
            "(116000 milli-bpm), kept <sound tempo> 384000 milli-bpm",
        ],
        "schubert/death-and-the-maiden.mxl": [
            "P1: metronome tempo conflict at tick 156240: metronome quarter=120 "
            "(120000 milli-bpm), kept <sound tempo> 144000 milli-bpm"
        ],
    }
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
    beethoven5_attrs = set(by_source["beethoven/beethoven-sym5-mov1.xml"]["attributes"])
    assert {"sound@dynamics", "sound@tempo"} <= beethoven5_attrs
    schubert_attrs = set(by_source["schubert/death-and-the-maiden.mxl"]["attributes"])
    assert {"sound@dacapo", "sound@dynamics", "sound@fine"} <= schubert_attrs
