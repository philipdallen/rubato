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
as untraced. Value-level comparison (every source value matched against its
decoded value) stays open.
"""

from __future__ import annotations

import glob
import os

from . import coverage
from .midi import load_midi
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
from .musicxml import _local, _read_root, load_musicxml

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
        features = _musicxml_features(load_musicxml(path))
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
    else:
        read = set(audit["constructs"]) & coverage.MIDI_READ
        features = _midi_features(load_midi(path))
        for tag in read:
            if MIDI_CARRIER.get(tag) not in features:
                untraced.add(tag)
    return {
        "format": fmt,
        "read": sorted(read),
        "attributes": attributes,
        "untraced": sorted(untraced),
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
