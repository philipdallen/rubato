"""Source-vs-decoded comparison for the W1 parsers (launch-protocol G2 gap).

The coverage audit (``coverage.py``) classifies every source construct as read,
excluded, or unclassified. This module adds the next slice: decode each source
into the IR and check that every construct the classifier marks as read leaves
a trace in the decoded ``Work``. A read construct with no trace is reported as
**untraced** — a dropped construct that is neither carried, warned about in
``Work.meta.warnings``, nor a documented exclusion.

This slice is presence-level: a construct is traced when the decoded IR has at
least one field derived from it. For `<sound>` elements the check is per
attribute: `@tempo` must leave a tempo-map trace, enumerated non-tempo
attributes are documented exclusions, and any unlisted attribute is reported
as untraced. For `<offset>`, `<backup>` and `<forward>`, the check also
verifies the timing effect against decoded ticks: offsets shift direction
marks, and backups/forwards move the note and direction timeline. Key-signature
values (tick, fifths, mode) and meter values (tick, beats, beat-type) are
compared against the decoded maps for both formats. MusicXML dynamics marks
(tick, text) and hairpins (kind, start, end) are compared against each
decoded part's lists. Tempo values (tick, milli-bpm) are compared against the
decoded tempo map in both formats, with same-tick MusicXML conflicts resolved
first-wins as the parser does. MusicXML `<metronome>` marks are compared
against the authoritative `<sound tempo>` after beat-unit and dot conversion;
disagreements are logged with both values as source conflicts and warned, not
failed. Note values (onset, pitch, duration, rest flag, voice) are compared
against each decoded part in both formats. Other value-level comparison stays
open.
"""

from __future__ import annotations

from collections import Counter
from fractions import Fraction
import glob
import os

import mido

from . import coverage
from .midi import _KEY_FIFTHS, load_midi
from .model import (
    CHORD,
    FERMATA,
    GRACE,
    SLUR_START,
    SLUR_STOP,
    TIE_START,
    TIE_STOP,
    UNPITCHED,
)
from .musicxml import (
    _STEP_SEMITONES,
    _child,
    _children,
    _local,
    _read_root,
    _text,
    load_musicxml,
)

# Read MusicXML construct -> the decoded-IR feature its presence must leave.
MUSICXML_CARRIER = {
    "score-partwise": "parts",
    "work": "title",
    "work-title": "title",
    "movement-title": "title",
    "part-list": "parts",
    "score-part": "parts",
    "part-name": "part-name",
    "instrument-name": "instrument-name",
    "part": "parts",
    "measure": "notes",
    "attributes": "ppq",
    "divisions": "ppq",
    "key": "key",
    "fifths": "key",
    "mode": "key",
    "time": "meter",
    "beats": "meter",
    "beat-type": "meter",
    "senza-misura": "warning:senza-misura",
    "direction": "directions",
    "direction-type": "directions",
    "dynamics": "dynamics",
    "other-dynamics": "dynamics",
    "wedge": "hairpins",
    "sound": "tempo",
    "offset": "directions",
    "metronome": "warning:metronome",
    "note": "notes",
    "chord": "chord",
    "grace": "grace",
    "duration": "duration",
    "pitch": "pitched",
    "step": "pitched",
    "octave": "pitched",
    "alter": "pitched",
    "unpitched": "unpitched",
    "rest": "rest",
    "voice": "notes",
    "tie": "tie",
    "notations": "notations",
    "articulations": "articulations",
    "slur": "slur",
    "fermata": "fermata",
    "lyric": "lyric",
    "text": "lyric",
    "syllabic": "syllabic",
    "extend": "extend",
    "backup": "notes",
    "forward": "notes",
}

# Read MusicXML attribute (sound@<name>) -> the decoded-IR feature it leaves.
MUSICXML_ATTRIBUTE_CARRIER = {
    "sound@tempo": "tempo",
}

# Read MIDI message type -> the decoded-IR feature its presence must leave.
MIDI_CARRIER = {
    "note_on": "notes",
    "note_off": "notes",
    "track_name": "track-name",
    "set_tempo": "tempo",
    "time_signature": "meter",
    "key_signature": "key",
    "program_change": "program",
    "lyrics": "lyrics",
}

# MusicXML <metronome> beat units -> length in quarter notes. Each
# <beat-unit-dot> multiplies the length by 3/2.
_METRONOME_BEAT_UNITS = {
    "long": Fraction(16),
    "breve": Fraction(8),
    "whole": Fraction(4),
    "half": Fraction(2),
    "quarter": Fraction(1),
    "eighth": Fraction(1, 2),
    "16th": Fraction(1, 4),
    "32nd": Fraction(1, 8),
    "64th": Fraction(1, 16),
    "128th": Fraction(1, 32),
    "256th": Fraction(1, 64),
    "512th": Fraction(1, 128),
    "1024th": Fraction(1, 256),
}


def _musicxml_features(work) -> set:
    """IR features present in a decoded MusicXML Work (presence-level trace)."""
    notes = [n for p in work.parts for n in p.notes]
    notations = set().union(*(n.notations for n in notes)) if notes else set()
    articulations = {a for n in notes for a in n.articulations}
    dynamics = [d.text for p in work.parts for d in p.dynamics]
    hairpins = [h for p in work.parts for h in p.hairpins]
    warnings = " ".join(work.meta.warnings)

    features = set()
    if work.parts:
        features.add("parts")
    if work.meta.title is not None:
        features.add("title")
    if any(p.name for p in work.parts):
        features.add("part-name")
    if any(p.instrument.name is not None for p in work.parts):
        features.add("instrument-name")
    if work.meta.ppq > 0:
        features.add("ppq")
    if work.maps.key:
        features.add("key")
    if work.maps.meter:
        features.add("meter")
    if work.maps.tempo:
        features.add("tempo")
    if dynamics:
        features.add("dynamics")
    if hairpins:
        features.add("hairpins")
    if dynamics or hairpins or "metronome" in warnings:
        features.add("directions")
    if "metronome" in warnings:
        features.add("warning:metronome")
    if "senza-misura" in warnings:
        features.add("warning:senza-misura")
    if notes:
        features.add("notes")
    if any(n.pitch is not None for n in notes):
        features.add("pitched")
    if any(n.is_rest for n in notes):
        features.add("rest")
    if UNPITCHED in notations:
        features.add("unpitched")
    if any(n.duration > 0 for n in notes):
        features.add("duration")
    if CHORD in notations:
        features.add("chord")
    if GRACE in notations:
        features.add("grace")
    if notations & {TIE_START, TIE_STOP}:
        features.add("tie")
    if notations & {SLUR_START, SLUR_STOP}:
        features.add("slur")
    if FERMATA in notations:
        features.add("fermata")
    if articulations:
        features.add("articulations")
    if notations or articulations:
        features.add("notations")
    for art in articulations:
        features.add(f"articulation:{art}")
    if any(n.lyric is not None or n.verses for n in notes):
        features.add("lyric")
    if any(
        n.syllabic is not None or any(v.syllabic is not None for v in n.verses)
        for n in notes
    ):
        features.add("syllabic")
    if any(n.extend or any(v.extend for v in n.verses) for n in notes):
        features.add("extend")
    return features


def _midi_features(work) -> set:
    """IR features present in a decoded MIDI Work (presence-level trace)."""
    notes = [n for p in work.parts for n in p.notes]
    features = set()
    if notes:
        features.add("notes")
    if work.meta.title is not None or any(p.name != p.id for p in work.parts):
        features.add("track-name")
    if work.maps.tempo:
        features.add("tempo")
    if work.maps.meter:
        features.add("meter")
    if work.maps.key:
        features.add("key")
    if any(p.instrument.gm_program is not None for p in work.parts):
        features.add("program")
    if any(n.lyric is not None for n in notes):
        features.add("lyrics")
    return features


def _musicxml_timing_mismatches(root, work) -> list:
    """Check <offset>/<backup>/<forward> timing effects against decoded IR."""
    ppq = work.meta.ppq
    decoded_parts = {p.id: p for p in work.parts}
    mismatches = []
    for part_el in _children(root, "part"):
        pid = part_el.attrib.get("id")
        decoded = decoded_parts.get(pid)
        if decoded is None:
            continue
        divisions = None
        cursor = 0
        last_onset = 0
        onsets = []
        dynamics_ticks = []
        hairpins = []
        tempo_marks = []
        open_wedges = {}
        saw_offset = saw_backup = saw_forward = False

        def to_ticks(value):
            return value * (ppq // divisions)

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                elif tag == "direction":
                    tick = cursor
                    off = _child(el, "offset")
                    if off is not None and off.text and off.text.strip():
                        saw_offset = True
                        tick += to_ticks(int(off.text.strip()))
                    for dt in _children(el, "direction-type"):
                        for sub in dt:
                            sub_tag = _local(sub.tag)
                            if sub_tag == "dynamics":
                                dynamics_ticks.append(tick)
                            elif sub_tag == "wedge":
                                wtype = sub.attrib.get("type", "")
                                number = sub.attrib.get("number", "1")
                                if wtype in ("crescendo", "diminuendo"):
                                    open_wedges[number] = (wtype, tick)
                                elif wtype == "stop":
                                    opened = open_wedges.pop(number, None)
                                    if opened is not None:
                                        kind, start = opened
                                        hairpins.append((kind, start, tick))
                    for snd in _children(el, "sound"):
                        tempo = snd.attrib.get("tempo")
                        if tempo:
                            tempo_marks.append((tick, round(float(tempo) * 1000)))
                elif tag == "sound":
                    tempo = el.attrib.get("tempo")
                    if tempo:
                        tempo_marks.append((cursor, round(float(tempo) * 1000)))
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    onset = last_onset if is_chord else cursor
                    onsets.append(onset)
                    duration = 0
                    if not is_grace:
                        dur = _child(el, "duration")
                        if dur is not None and dur.text:
                            duration = to_ticks(int(dur.text.strip()))
                    if not is_chord:
                        last_onset = onset
                        cursor += duration
                elif tag == "backup":
                    saw_backup = True
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    saw_forward = True
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))

        for number, (kind, start) in sorted(open_wedges.items()):
            hairpins.append((kind, start, cursor))

        if saw_backup or saw_forward:
            actual_onsets = sorted(n.onset for n in decoded.notes)
            if sorted(onsets) != actual_onsets:
                mismatches.append(
                    f"{pid}: <backup>/<forward> note onsets differ: "
                    f"source {sorted(onsets)}, decoded {actual_onsets}"
                )
        if saw_backup or saw_forward or saw_offset:
            actual_dynamics = sorted(d.tick for d in decoded.dynamics)
            if sorted(dynamics_ticks) != actual_dynamics:
                mismatches.append(
                    f"{pid}: direction timing differs: source "
                    f"{sorted(dynamics_ticks)}, decoded {actual_dynamics}"
                )
            actual_hairpins = sorted(
                (h.kind, h.start_tick, h.end_tick) for h in decoded.hairpins
            )
            if sorted(hairpins) != actual_hairpins:
                mismatches.append(
                    f"{pid}: hairpin timing differs: source {sorted(hairpins)}, "
                    f"decoded {actual_hairpins}"
                )
        if saw_offset:
            decoded_tempo = set(work.maps.tempo)
            for mark in tempo_marks:
                if mark not in decoded_tempo:
                    mismatches.append(
                        f"{pid}: <offset> tempo mark {mark} missing from decoded map"
                    )
    return mismatches


def _musicxml_key_mismatches(root, work) -> list:
    """Check MusicXML key-signature values (tick, fifths, mode) against IR."""
    ppq = work.meta.ppq
    source_keys = set()
    for part_el in _children(root, "part"):
        divisions = None
        cursor = 0

        def to_ticks(value):
            return value * (ppq // divisions)

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                    key_el = _child(el, "key")
                    if key_el is not None:
                        fifths_el = _child(key_el, "fifths")
                        fifths_txt = (
                            (fifths_el.text or "").strip()
                            if fifths_el is not None
                            else ""
                        )
                        if fifths_txt:
                            mode_el = _child(key_el, "mode")
                            mode_txt = (
                                (mode_el.text or "").strip()
                                if mode_el is not None
                                else ""
                            )
                            source_keys.add(
                                (cursor, int(fifths_txt), mode_txt or "major")
                            )
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    duration = 0
                    if not is_grace:
                        dur = _child(el, "duration")
                        if dur is not None and dur.text:
                            duration = to_ticks(int(dur.text.strip()))
                    if not is_chord:
                        cursor += duration
                elif tag == "backup":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))
    decoded_keys = set(work.maps.key)
    if source_keys == decoded_keys:
        return []
    return [
        "key signature map differs: "
        f"missing {sorted(source_keys - decoded_keys)}, "
        f"extra {sorted(decoded_keys - source_keys)}"
    ]


def _midi_key_mismatches(path, work) -> list:
    """Check MIDI key_signature meta values (tick, fifths, mode) against IR."""
    mid = mido.MidiFile(str(path))
    source_keys = set()
    for track in mid.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            if msg.type == "key_signature":
                fifths, mode = _KEY_FIFTHS[msg.key]
                source_keys.add((tick, fifths, mode))
    decoded_keys = set(work.maps.key)
    if source_keys == decoded_keys:
        return []
    return [
        "key signature map differs: "
        f"missing {sorted(source_keys - decoded_keys)}, "
        f"extra {sorted(decoded_keys - source_keys)}"
    ]


def _musicxml_meter_mismatches(root, work) -> list:
    """Check MusicXML time-signature values (tick, beats, beat-type) against IR."""
    ppq = work.meta.ppq
    source_meters = set()
    for part_el in _children(root, "part"):
        divisions = None
        cursor = 0

        def to_ticks(value):
            return value * (ppq // divisions)

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                    time_el = _child(el, "time")
                    if (
                        time_el is not None
                        and _child(time_el, "senza-misura") is None
                    ):
                        beats_el = _child(time_el, "beats")
                        beat_type_el = _child(time_el, "beat-type")
                        beats_txt = (
                            (beats_el.text or "").strip()
                            if beats_el is not None
                            else ""
                        )
                        beat_type_txt = (
                            (beat_type_el.text or "").strip()
                            if beat_type_el is not None
                            else ""
                        )
                        if beats_txt and beat_type_txt:
                            source_meters.add(
                                (cursor, int(beats_txt), int(beat_type_txt))
                            )
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    duration = 0
                    if not is_grace:
                        dur = _child(el, "duration")
                        if dur is not None and dur.text:
                            duration = to_ticks(int(dur.text.strip()))
                    if not is_chord:
                        cursor += duration
                elif tag == "backup":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))
    decoded_meters = set(work.maps.meter)
    if source_meters == decoded_meters:
        return []
    return [
        "meter map differs: "
        f"missing {sorted(source_meters - decoded_meters)}, "
        f"extra {sorted(decoded_meters - source_meters)}"
    ]


def _midi_meter_mismatches(path, work) -> list:
    """Check MIDI time_signature meta values (tick, numerator, denominator)."""
    mid = mido.MidiFile(str(path))
    source_meters = set()
    for track in mid.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            if msg.type == "time_signature":
                source_meters.add((tick, msg.numerator, msg.denominator))
    if not any(entry[0] == 0 for entry in source_meters):
        # The parser inserts the MIDI default 4/4 at tick 0 with a warning.
        source_meters.add((0, 4, 4))
    decoded_meters = set(work.maps.meter)
    if source_meters == decoded_meters:
        return []
    return [
        "meter map differs: "
        f"missing {sorted(source_meters - decoded_meters)}, "
        f"extra {sorted(decoded_meters - source_meters)}"
    ]


def _musicxml_dynamics_mismatches(root, work) -> list:
    """Check MusicXML dynamics marks (tick, text) against decoded parts."""
    ppq = work.meta.ppq
    decoded_parts = {p.id: p for p in work.parts}
    mismatches = []
    for part_el in _children(root, "part"):
        pid = part_el.attrib.get("id")
        decoded = decoded_parts.get(pid)
        if decoded is None:
            continue
        divisions = None
        cursor = 0
        source_marks = []

        def to_ticks(value):
            return value * (ppq // divisions)

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                elif tag == "direction":
                    tick = cursor
                    off = _child(el, "offset")
                    if off is not None and off.text and off.text.strip():
                        tick += to_ticks(int(off.text.strip()))
                    for dt in _children(el, "direction-type"):
                        for sub in dt:
                            if _local(sub.tag) == "dynamics":
                                text = "".join(
                                    (
                                        _local(d.tag)
                                        if _local(d.tag) != "other-dynamics"
                                        else (d.text or "")
                                    )
                                    for d in sub
                                )
                                source_marks.append((tick, text))
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    duration = 0
                    if not is_grace:
                        dur = _child(el, "duration")
                        if dur is not None and dur.text:
                            duration = to_ticks(int(dur.text.strip()))
                    if not is_chord:
                        cursor += duration
                elif tag == "backup":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))
        source_marks.sort()
        decoded_marks = sorted((d.tick, d.text) for d in decoded.dynamics)
        if source_marks != decoded_marks:
            missing = sorted(
                (Counter(source_marks) - Counter(decoded_marks)).elements()
            )
            extra = sorted(
                (Counter(decoded_marks) - Counter(source_marks)).elements()
            )
            mismatches.append(
                f"{pid}: dynamics differ: missing {missing}, extra {extra}"
            )
    return mismatches


def _musicxml_hairpin_mismatches(root, work) -> list:
    """Check MusicXML wedge hairpins (kind, start, end) against decoded parts."""
    ppq = work.meta.ppq
    decoded_parts = {p.id: p for p in work.parts}
    mismatches = []
    for part_el in _children(root, "part"):
        pid = part_el.attrib.get("id")
        decoded = decoded_parts.get(pid)
        if decoded is None:
            continue
        divisions = None
        cursor = 0
        source_hairpins = []
        open_wedges = {}

        def to_ticks(value):
            return value * (ppq // divisions)

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                elif tag == "direction":
                    tick = cursor
                    off = _child(el, "offset")
                    if off is not None and off.text and off.text.strip():
                        tick += to_ticks(int(off.text.strip()))
                    for dt in _children(el, "direction-type"):
                        for sub in dt:
                            if _local(sub.tag) == "wedge":
                                wtype = sub.attrib.get("type", "")
                                number = sub.attrib.get("number", "1")
                                if wtype in ("crescendo", "diminuendo"):
                                    open_wedges[number] = (wtype, tick)
                                elif wtype == "stop":
                                    opened = open_wedges.pop(number, None)
                                    if opened is not None:
                                        kind, start = opened
                                        source_hairpins.append((kind, start, tick))
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    duration = 0
                    if not is_grace:
                        dur = _child(el, "duration")
                        if dur is not None and dur.text:
                            duration = to_ticks(int(dur.text.strip()))
                    if not is_chord:
                        cursor += duration
                elif tag == "backup":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))
        for number, (kind, start) in sorted(open_wedges.items()):
            source_hairpins.append((kind, start, cursor))
        source_hairpins.sort()
        decoded_hairpins = sorted(
            (h.kind, h.start_tick, h.end_tick) for h in decoded.hairpins
        )
        if source_hairpins != decoded_hairpins:
            missing = sorted(
                (Counter(source_hairpins) - Counter(decoded_hairpins)).elements()
            )
            extra = sorted(
                (Counter(decoded_hairpins) - Counter(source_hairpins)).elements()
            )
            mismatches.append(
                f"{pid}: hairpins differ: missing {missing}, extra {extra}"
            )
    return mismatches


def _musicxml_tempo_mismatches(root, work) -> list:
    """Check MusicXML tempo values (tick, milli-bpm) against the IR tempo map."""
    ppq = work.meta.ppq
    source_tempo = {}

    def add_tempo(tick, milli_bpm):
        # Same-tick conflicts resolve first-wins, as _MapsAccumulator does.
        if tick not in source_tempo:
            source_tempo[tick] = milli_bpm

    for part_el in _children(root, "part"):
        divisions = None
        cursor = 0

        def to_ticks(value):
            return value * (ppq // divisions)

        def read_sound(snd, tick):
            tempo = snd.attrib.get("tempo")
            if tempo:
                add_tempo(tick, round(float(tempo) * 1000))

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                elif tag == "direction":
                    tick = cursor
                    off = _child(el, "offset")
                    if off is not None and off.text and off.text.strip():
                        tick += to_ticks(int(off.text.strip()))
                    for snd in _children(el, "sound"):
                        read_sound(snd, tick)
                elif tag == "sound":
                    read_sound(el, cursor)
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    duration = 0
                    if not is_grace:
                        dur = _child(el, "duration")
                        if dur is not None and dur.text:
                            duration = to_ticks(int(dur.text.strip()))
                    if not is_chord:
                        cursor += duration
                elif tag == "backup":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))
    source_marks = sorted(source_tempo.items())
    decoded_marks = sorted(work.maps.tempo)
    if source_marks == decoded_marks:
        return []
    missing = sorted((Counter(source_marks) - Counter(decoded_marks)).elements())
    extra = sorted((Counter(decoded_marks) - Counter(source_marks)).elements())
    return [f"tempo map differs: missing {missing}, extra {extra}"]


def _musicxml_metronome_conflicts(root, work) -> list:
    """Check MusicXML <metronome> tempo marks against <sound tempo>.

    <sound tempo> stays authoritative for the decoded tempo map. Each metronome
    mark is converted to quarter-note milli-bpm (beat unit times 3/2 per dot)
    and compared with the first-wins <sound tempo> at the same tick. A
    disagreement is logged with both values as a source conflict, not a value
    mismatch.
    """
    ppq = work.meta.ppq
    source_tempo = {}
    metronome_marks = []

    def add_tempo(tick, milli_bpm):
        if tick not in source_tempo:
            source_tempo[tick] = milli_bpm

    for part_el in _children(root, "part"):
        pid = part_el.attrib.get("id")
        divisions = None
        cursor = 0

        def to_ticks(value):
            return value * (ppq // divisions)

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                elif tag == "direction":
                    tick = cursor
                    off = _child(el, "offset")
                    if off is not None and off.text and off.text.strip():
                        tick += to_ticks(int(off.text.strip()))
                    for snd in _children(el, "sound"):
                        tempo = snd.attrib.get("tempo")
                        if tempo:
                            add_tempo(tick, round(float(tempo) * 1000))
                    for dt in _children(el, "direction-type"):
                        for sub in dt:
                            if _local(sub.tag) == "metronome":
                                beat_unit = _text(sub, "beat-unit")
                                per_minute = _text(sub, "per-minute")
                                dots = len(_children(sub, "beat-unit-dot"))
                                metronome_marks.append(
                                    (pid, tick, beat_unit, per_minute, dots)
                                )
                elif tag == "sound":
                    tempo = el.attrib.get("tempo")
                    if tempo:
                        add_tempo(cursor, round(float(tempo) * 1000))
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    duration = 0
                    if not is_grace:
                        dur = _child(el, "duration")
                        if dur is not None and dur.text:
                            duration = to_ticks(int(dur.text.strip()))
                    if not is_chord:
                        cursor += duration
                elif tag == "backup":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))

    conflicts = []
    for pid, tick, beat_unit, per_minute, dots in metronome_marks:
        unit = _METRONOME_BEAT_UNITS.get(beat_unit)
        rate = None
        if unit is not None and per_minute:
            try:
                rate = Fraction(per_minute)
            except ValueError:
                rate = None
        if rate is None:
            conflicts.append(
                f"{pid}: metronome tempo conflict at tick {tick}: unreadable "
                f"beat-unit {beat_unit!r}, per-minute {per_minute!r}"
            )
            continue
        metronome_mb = round(rate * unit * Fraction(3, 2) ** dots * 1000)
        sound_mb = source_tempo.get(tick)
        if sound_mb is None:
            conflicts.append(
                f"{pid}: metronome tempo conflict at tick {tick}: "
                f"metronome {beat_unit}={per_minute} ({metronome_mb} milli-bpm), "
                f"no <sound tempo> at that tick"
            )
        elif metronome_mb != sound_mb:
            conflicts.append(
                f"{pid}: metronome tempo conflict at tick {tick}: "
                f"metronome {beat_unit}={per_minute} ({metronome_mb} milli-bpm), "
                f"kept <sound tempo> {sound_mb} milli-bpm"
            )
    return sorted(conflicts)


def _midi_tempo_mismatches(path, work) -> list:
    """Check MIDI set_tempo values (tick, milli-bpm) against the IR map."""
    mid = mido.MidiFile(str(path))
    source_tempo = {}
    for track in mid.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            if msg.type == "set_tempo":
                milli_bpm = round(60_000_000_000 / msg.tempo)
                if tick not in source_tempo:
                    source_tempo[tick] = milli_bpm
    if 0 not in source_tempo:
        # The parser inserts the MIDI default 120 bpm at tick 0 with a warning.
        source_tempo[0] = 120_000
    source_marks = sorted(source_tempo.items())
    decoded_marks = sorted(work.maps.tempo)
    if source_marks == decoded_marks:
        return []
    missing = sorted((Counter(source_marks) - Counter(decoded_marks)).elements())
    extra = sorted((Counter(decoded_marks) - Counter(source_marks)).elements())
    return [f"tempo map differs: missing {missing}, extra {extra}"]


def _sorted_note_sample(counter: Counter, limit: int = 5) -> list:
    items = sorted(
        counter.elements(),
        key=lambda t: (t[0], -1 if t[1] is None else t[1], t[2:]),
    )
    return items[:limit]


def _compare_note_counters(label, source_notes, decoded_notes, mismatches):
    """Compare note multisets so a dropped duplicate of an identical note is
    still reported (a set comparison would hide it)."""
    source = Counter(source_notes)
    decoded = Counter(decoded_notes)
    missing = source - decoded
    extra = decoded - source
    if missing or extra:
        mismatches.append(
            f"{label}: notes differ: missing {sum(missing.values())} "
            f"{_sorted_note_sample(missing)}, extra {sum(extra.values())} "
            f"{_sorted_note_sample(extra)}"
        )


def _musicxml_note_mismatches(root, work) -> list:
    """Check MusicXML note values (onset, pitch, duration, rest, voice)."""
    ppq = work.meta.ppq
    decoded_parts = {p.id: p for p in work.parts}
    mismatches = []
    for part_el in _children(root, "part"):
        pid = part_el.attrib.get("id")
        decoded = decoded_parts.get(pid)
        if decoded is None:
            continue
        divisions = None
        cursor = 0
        last_onset = 0
        source_notes = []

        def to_ticks(value):
            return value * (ppq // divisions)

        for measure in _children(part_el, "measure"):
            for el in measure:
                tag = _local(el.tag)
                if tag == "attributes":
                    div_el = _child(el, "divisions")
                    if div_el is not None and div_el.text:
                        divisions = int(div_el.text.strip())
                elif tag == "note":
                    is_chord = _child(el, "chord") is not None
                    is_grace = _child(el, "grace") is not None
                    onset = last_onset if is_chord else cursor
                    if is_grace:
                        duration = 0
                    else:
                        dur = _child(el, "duration")
                        duration = (
                            to_ticks(int(dur.text.strip()))
                            if dur is not None and (dur.text or "").strip()
                            else 0
                        )
                    pitch_el = _child(el, "pitch")
                    unpitched = (
                        pitch_el is None and _child(el, "unpitched") is not None
                    )
                    if pitch_el is not None:
                        step = _text(pitch_el, "step")
                        octave = _text(pitch_el, "octave")
                        alter_txt = _text(pitch_el, "alter")
                        alter = int(float(alter_txt)) if alter_txt else 0
                        pitch = (
                            (int(octave) + 1) * 12
                            + _STEP_SEMITONES[step]
                            + alter
                        )
                    else:
                        pitch = None
                    voice_txt = _text(el, "voice")
                    voice = int(voice_txt) if voice_txt else 1
                    source_notes.append(
                        (
                            onset,
                            pitch,
                            duration,
                            pitch is None and not unpitched,
                            voice,
                        )
                    )
                    if not is_chord:
                        last_onset = onset
                        cursor += duration
                elif tag == "backup":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor -= to_ticks(int(dur.text.strip()))
                elif tag == "forward":
                    dur = _child(el, "duration")
                    if dur is not None and dur.text:
                        cursor += to_ticks(int(dur.text.strip()))
        decoded_notes = [
            (n.onset, n.pitch, n.duration, n.is_rest, n.voice)
            for n in decoded.notes
        ]
        _compare_note_counters(pid, source_notes, decoded_notes, mismatches)
    return mismatches


def _midi_note_mismatches(path, work) -> list:
    """Check MIDI note values (onset, pitch, duration) against decoded parts."""
    mid = mido.MidiFile(str(path))
    decoded_parts = {p.id: p for p in work.parts}
    mismatches = []
    for track_index, track in enumerate(mid.tracks):
        tick = 0
        open_notes = {}
        source_notes = []
        for msg in track:
            tick += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                open_notes.setdefault((msg.channel, msg.note), []).append(tick)
            elif msg.type == "note_off" or (
                msg.type == "note_on" and msg.velocity == 0
            ):
                queue = open_notes.get((msg.channel, msg.note))
                if not queue:
                    continue
                onset = queue.pop(0)
                if tick - onset <= 0:
                    continue
                source_notes.append((onset, msg.note, tick - onset))
        if not source_notes:
            continue
        pid = f"track{track_index}"
        decoded = decoded_parts.get(pid)
        if decoded is None:
            continue
        decoded_notes = [(n.onset, n.pitch, n.duration) for n in decoded.notes]
        _compare_note_counters(pid, source_notes, decoded_notes, mismatches)
    return mismatches


def compare_source(path) -> dict:
    """Compare read source constructs against the decoded IR for one file."""
    audit = coverage.audit_source(path)  # reuse the coverage classifier
    fmt = audit["format"]
    untraced = set()
    attributes = []
    if fmt == "musicxml":
        root = _read_root(path, os.path.basename(str(path)))
        context = {}
        sound_attrs = set()
        for el in root.iter():
            parent = _local(el.tag)
            if parent in coverage.MUSICXML_CONTEXT_READ:
                for child in el:
                    context[_local(child.tag)] = parent
            elif parent == "sound":
                sound_attrs.update(f"sound@{attr}" for attr in el.attrib)
        attributes = sorted(sound_attrs)
        read = (set(audit["constructs"]) & coverage.MUSICXML_READ) | set(context)
        attr_read = sound_attrs & coverage.MUSICXML_READ_ATTRIBUTES
        work = load_musicxml(path)
        features = _musicxml_features(work)
        for tag in read:
            if tag in coverage.MUSICXML_READ:
                if tag == "sound":
                    # <sound> carries only @tempo, checked as sound@tempo below.
                    continue
                if MUSICXML_CARRIER.get(tag) not in features:
                    untraced.add(tag)
            elif context[tag] == "articulations":
                if f"articulation:{tag}" not in features:
                    untraced.add(tag)
            elif "dynamics" not in features:
                untraced.add(tag)
        for attr in attr_read:
            if MUSICXML_ATTRIBUTE_CARRIER.get(attr) not in features:
                untraced.add(attr)
        for attr in audit["unclassified_attributes"]:
            untraced.add(attr)
        timing_mismatches = _musicxml_timing_mismatches(root, work)
        value_mismatches = (
            _musicxml_key_mismatches(root, work)
            + _musicxml_meter_mismatches(root, work)
            + _musicxml_dynamics_mismatches(root, work)
            + _musicxml_hairpin_mismatches(root, work)
            + _musicxml_tempo_mismatches(root, work)
            + _musicxml_note_mismatches(root, work)
        )
        source_conflicts = _musicxml_metronome_conflicts(root, work)
    else:
        read = set(audit["constructs"]) & coverage.MIDI_READ
        work = load_midi(path)
        features = _midi_features(work)
        timing_mismatches = []
        value_mismatches = (
            _midi_key_mismatches(path, work)
            + _midi_meter_mismatches(path, work)
            + _midi_tempo_mismatches(path, work)
            + _midi_note_mismatches(path, work)
        )
        source_conflicts = []
        for tag in read:
            if MIDI_CARRIER.get(tag) not in features:
                untraced.add(tag)
    return {
        "format": fmt,
        "read": sorted(read),
        "attributes": attributes,
        "untraced": sorted(untraced),
        "timing_mismatches": timing_mismatches,
        "value_mismatches": value_mismatches,
        "source_conflicts": source_conflicts,
    }


def compare_corpus(corpus_dir: str = None) -> list:
    """Compare every MusicXML and MIDI source under a corpus directory."""
    root = corpus_dir or coverage._CORPUS
    reports = []
    for ext in ("*.xml", "*.musicxml", "*.mxl", "*.mid", "*.midi"):
        for path in sorted(glob.glob(os.path.join(root, "**", ext), recursive=True)):
            report = compare_source(path)
            report["source"] = os.path.relpath(path, root)
            reports.append(report)
    return reports
