"""Source-construct coverage audit for the W1 parsers (launch-protocol G2 gap).

The E2E chain proves IR -> .ru -> IR losslessness. The launch protocol's G2
gate asks for a source-level claim: every construct a parser reads round-trips,
and every construct it ignores is a documented, enumerated exclusion rather
than a silent drop.

This module scans a MusicXML or MIDI source for construct names and classifies
each one as read, excluded (with its catalogue category), or **unclassified**.
An unclassified construct is a silent drop until someone either teaches the
parser to read it or adds it to the exclusion catalogue.
"""

from __future__ import annotations

import glob
import os

import mido

from .model import IRParseError
from .musicxml import _local, _read_root

# MusicXML elements the parser reads into the IR. Dynamic-value children and
# articulation children are read by open-vocabulary context (below), so they
# are not listed one by one here.
MUSICXML_READ = frozenset(
    {
        "score-partwise",
        "work",
        "work-title",
        "movement-title",
        "part-list",
        "score-part",
        "part-name",
        "instrument-name",
        "part",
        "measure",
        "attributes",
        "divisions",
        "key",
        "fifths",
        "mode",
        "time",
        "beats",
        "beat-type",
        "senza-misura",
        "direction",
        "direction-type",
        "dynamics",
        "other-dynamics",
        "wedge",
        "sound",
        "offset",
        "metronome",
        "note",
        "chord",
        "grace",
        "duration",
        "pitch",
        "step",
        "octave",
        "alter",
        "unpitched",
        "rest",
        "voice",
        "tie",
        "notations",
        "articulations",
        "slur",
        "fermata",
        "lyric",
        "text",
        "syllabic",
        "extend",
        "backup",
        "forward",
    }
)

# Containers whose children are read as open-vocabulary names.
MUSICXML_CONTEXT_READ = {
    "dynamics": "dynamic-text children become DynamicMarking.text",
    "articulations": "articulation children become Note.articulations",
}

# MusicXML constructs present in (or expected from) sources that the v0 IR
# deliberately ignores. Grouped so the exclusion is a documented decision and
# not an accident of the parser.
MUSICXML_EXCLUDED = {
    "page-and-engraving-layout": frozenset(
        {
            "appearance",
            "bottom-margin",
            "creator",
            "credit",
            "credit-type",
            "credit-words",
            "defaults",
            "encoding",
            "encoding-date",
            "identification",
            "instrument",
            "instrument-sound",
            "left-margin",
            "line-width",
            "lyric-font",
            "millimeters",
            "movement-number",
            "music-font",
            "note-size",
            "page-height",
            "page-layout",
            "page-margins",
            "page-width",
            "part-abbreviation",
            "part-group",
            "part-name-display",
            "print",
            "right-margin",
            "rights",
            "scaling",
            "software",
            "source",
            "staff-details",
            "staff-distance",
            "staff-layout",
            "staff-lines",
            "system-distance",
            "system-layout",
            "system-margins",
            "top-margin",
            "top-system-distance",
            "word-font",
            "work-number",
        }
    ),
    "note-and-clef-engraving": frozenset(
        {
            "accidental",
            "accidental-text",
            "actual-notes",
            "beam",
            "chromatic",
            "clef",
            "clef-octave-change",
            "diatonic",
            "display-octave",
            "display-step",
            "display-text",
            "dot",
            "line",
            "normal-notes",
            "normal-type",
            "octave-change",
            "octave-shift",
            "sign",
            "stem",
            "tenths",
            "time-modification",
            "transpose",
            "tuplet",
            "type",
        }
    ),
    "notation-marks-not-modeled": frozenset(
        {
            "bar-style",
            "barline",
            "ending",
            "group-barline",
            "group-symbol",
            "inverted-mordent",
            "ornaments",
            "repeat",
            "tied",
            "tremolo",
            "trill-mark",
            "wavy-line",
        }
    ),
    "direction-text-and-metronome": frozenset(
        {
            "beat-unit",
            "beat-unit-dot",
            "dashes",
            "per-minute",
            "rehearsal",
            "words",
        }
    ),
    "playback-metadata": frozenset(
        {
            "midi-channel",
            "midi-device",
            "midi-instrument",
            "midi-program",
            "midi-unpitched",
            "pan",
            "score-instrument",
            "supports",
            "volume",
        }
    ),
}

MUSICXML_EXCLUDED_TAGS = frozenset().union(*MUSICXML_EXCLUDED.values())

# Attributes the parser reads on <sound> elements. <sound> attributes other
# than @tempo are playback or navigation metadata the v0 IR does not model;
# they are enumerated below so an unlisted attribute surfaces as unclassified.
MUSICXML_SOUND_READ_ATTRS = frozenset({"tempo"})

MUSICXML_SOUND_EXCLUDED_ATTRS = {
    "playback-metadata": frozenset(
        {
            "damper-pedal",
            "divisions",
            "dynamics",
            "elevation",
            "pan",
            "pizzicato",
            "soft-pedal",
            "sostenuto-pedal",
            "time-only",
        }
    ),
    "playback-navigation-not-modeled": frozenset(
        {
            "coda",
            "dacapo",
            "dalsegno",
            "fine",
            "forward-repeat",
            "segno",
            "tocoda",
        }
    ),
}

MUSICXML_SOUND_EXCLUDED_ATTRS_FLAT = frozenset().union(
    *MUSICXML_SOUND_EXCLUDED_ATTRS.values()
)
MUSICXML_READ_ATTRIBUTES = frozenset(
    f"sound@{attr}" for attr in MUSICXML_SOUND_READ_ATTRS
)
MUSICXML_EXCLUDED_ATTRIBUTES = frozenset(
    f"sound@{attr}" for attr in MUSICXML_SOUND_EXCLUDED_ATTRS_FLAT
)

# MIDI message types the MIDI parser reads.
MIDI_READ = frozenset(
    {
        "note_on",
        "note_off",
        "track_name",
        "set_tempo",
        "time_signature",
        "key_signature",
        "program_change",
        "lyrics",
    }
)

# MIDI message types deliberately ignored (structural ends, metadata, channel
# controls the IR does not model). Unknown meta messages are left unclassified
# so they surface instead of disappearing.
MIDI_EXCLUDED = {
    "channel-voice-not-modeled": frozenset(
        {
            "control_change",
            "aftertouch",
            "polytouch",
            "pitchwheel",
            "channel_prefix",
            "quarter_frame",
            "songpos",
            "song_select",
            "tune_request",
            "clock",
            "start",
            "continue",
            "stop",
            "active_sensing",
            "reset",
        }
    ),
    "metadata-not-modeled": frozenset(
        {
            "end_of_track",
            "text",
            "copyright",
            "marker",
            "cue_marker",
            "device_name",
            "instrument_name",
            "midi_port",
            "sequencer_specific",
            "smpte_offset",
            "sysex",
        }
    ),
}

MIDI_EXCLUDED_TYPES = frozenset().union(*MIDI_EXCLUDED.values())

_MUSICXML_EXTS = {".xml", ".musicxml", ".mxl"}
_MIDI_EXTS = {".mid", ".midi"}
_CORPUS = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "corpus")
)


def musicxml_exclusion_reason(tag: str):
    """Catalogue category for an excluded MusicXML tag, else None."""
    for category, tags in MUSICXML_EXCLUDED.items():
        if tag in tags:
            return category
    return None


def musicxml_attribute_exclusion_reason(attr: str):
    """Catalogue category for an excluded <sound> attribute, else None."""
    for category, attrs in MUSICXML_SOUND_EXCLUDED_ATTRS.items():
        if attr in attrs:
            return category
    return None


def midi_exclusion_reason(msg_type: str):
    """Catalogue category for an excluded MIDI message type, else None."""
    for category, types in MIDI_EXCLUDED.items():
        if msg_type in types:
            return category
    return None


def musicxml_coverage(source, origin: str = None) -> dict:
    """Scan a MusicXML source (.xml/.mxl) for constructs and classify them."""
    if origin is None:
        origin = os.path.basename(getattr(source, "name", None) or str(source))
    root = _read_root(source, origin)
    present = set()
    attributes = set()
    context_read = set()
    for el in root.iter():
        tag = _local(el.tag)
        present.add(tag)
        if tag == "sound":
            attributes.update(f"sound@{attr}" for attr in el.attrib)
        if tag in MUSICXML_CONTEXT_READ:
            context_read.update(_local(child.tag) for child in el)
    classified = MUSICXML_READ | MUSICXML_EXCLUDED_TAGS | context_read
    return {
        "format": "musicxml",
        "constructs": sorted(present),
        "attributes": sorted(attributes),
        "unclassified": sorted(present - classified),
        "unclassified_attributes": sorted(
            attributes - MUSICXML_READ_ATTRIBUTES - MUSICXML_EXCLUDED_ATTRIBUTES
        ),
    }


def midi_coverage(source) -> dict:
    """Scan a MIDI source for message types and classify them."""
    if hasattr(source, "read"):
        mid = mido.MidiFile(file=source)
    else:
        mid = mido.MidiFile(source)
    present = {msg.type for track in mid.tracks for msg in track}
    classified = MIDI_READ | MIDI_EXCLUDED_TYPES
    return {
        "format": "midi",
        "constructs": sorted(present),
        "attributes": [],
        "unclassified": sorted(present - classified),
        "unclassified_attributes": [],
    }


def audit_source(path) -> dict:
    """Audit one source file, dispatching on extension like muse_ir.load."""
    ext = os.path.splitext(str(path))[1].lower()
    if ext in _MUSICXML_EXTS:
        return musicxml_coverage(path)
    if ext in _MIDI_EXTS:
        return midi_coverage(path)
    raise IRParseError(f"{path}: unsupported source format {ext!r}")


def audit_corpus(corpus_dir: str = None) -> list:
    """Audit every MusicXML and MIDI source under a corpus directory."""
    root = corpus_dir or _CORPUS
    reports = []
    for ext in ("*.xml", "*.musicxml", "*.mxl", "*.mid", "*.midi"):
        for path in sorted(glob.glob(os.path.join(root, "**", ext), recursive=True)):
            report = audit_source(path)
            report["source"] = os.path.relpath(path, root)
            reports.append(report)
    return reports
