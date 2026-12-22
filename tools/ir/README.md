# tools/ir — W1 event-stream IR

The canonical in-memory event format every Muse tool shares, plus parsers for
MusicXML (`.xml`/`.mxl`) and MIDI (`.mid`). Design:
[docs/design/w1-event-ir.md](../../docs/design/w1-event-ir.md).
Integer ticks only — no floats.

## API

```python
from muse_ir import load  # dispatches on extension

work = load("corpus/bach/bwv227.1.mxl")
work.parts          # Part[] — one per instrument/voice (MIDI: per note-bearing track)
work.maps.tempo     # [(tick, bpm * 1000)] — full map, mid-piece changes preserved
work.maps.meter     # [(tick, numerator, denominator)]
work.maps.key       # [(tick, fifths, mode)] — multi-valued per tick (transposing parts)
work.meta           # source_format, ppq, title, warnings[]
work.note_count     # every written note element, incl. rests
work.duration_ticks()

part = work.parts[0]
part.notes          # Note[], sorted deterministically: (onset, pitch, velocity,
                    # lexicographic notations, voice, source_id)
part.dynamics       # DynamicMarking[(tick, text)] — e.g. "p", "ff"
part.hairpins       # Hairpin(kind, start_tick, end_tick) — start/end linked
part.instrument     # name?, gm_program? (MIDI sources)

note = part.notes[0]
note.pitch          # MIDI number, or None for rests (rests are first-class events)
note.onset          # int ticks
note.duration       # int ticks; 0 for grace notes
note.velocity       # 0..127 or None; velocity_inferred flag when synthesized
note.articulations  # tuple of MusicXML articulation tags, as expressed
note.notations      # frozenset: tie_start/stop, slur_start/stop, fermata,
                    # hairpin (membership), grace, chord, unpitched
```

Unpitched percussion (`<unpitched>`) parses with `pitch=None` plus the
`unpitched` flag — an event, not a rest (Beethoven 9 carries 835 of them).

## Source-construct coverage (G2 gap)

The E2E chain proves IR → `.ru` → IR losslessness. The launch protocol's G2
gate asks for a source-level claim: every construct a parser reads
round-trips, and every construct it ignores is a documented exclusion, not a
silent drop ([docs/launch-protocol.md](../../docs/launch-protocol.md) §G2 gap).

`muse_ir.coverage` scans a MusicXML or MIDI source for construct names and
the attributes of `<sound>` elements, and classifies each as read, excluded
(grouped by reason), or **unclassified**:

```python
from muse_ir.coverage import audit_corpus, audit_source

audit_source("corpus/bach/bwv227.1.mxl")   # {format, constructs, attributes,
                                           #  unclassified, unclassified_attributes}
bad = [r for r in audit_corpus() if r["unclassified"]]
bad_attrs = [r for r in audit_corpus() if r["unclassified_attributes"]]
```

The fast suite scans the whole corpus and fails if any tag, `<sound>`
attribute, or MIDI message type is neither in the parser read set nor in the
exclusion catalogue — so a new source construct cannot enter the corpus
silently. On `<sound>`, `@tempo` is read; other attributes (such as
`@dynamics`, `@fine`, `@dacapo`) are listed exclusions grouped as
`playback-metadata` or `playback-navigation-not-modeled`.

`muse_ir.comparison` decodes each source and checks that every read construct
leaves a trace in the IR; it reports read constructs and read attributes with
no carrier (presence-level slices, documented exclusions skipped):

```python
from muse_ir.comparison import compare_corpus, compare_source

compare_source("corpus/bach/bwv227.1.mxl")  # {format, read, attributes, untraced,
                                           #  timing_mismatches, value_mismatches,
                                           #  source_conflicts}
untraced = [r for r in compare_corpus() if r["untraced"]]
```

It also checks `<offset>`, `<backup>` and `<forward>` timing effects against
decoded ticks (`timing_mismatches`), key-signature, meter and tempo values
against the decoded maps (both formats), and MusicXML dynamics marks (tick
and text), hairpins (kind, start, end) and note values against each decoded
part (`value_mismatches`). MusicXML `<metronome>` marks are compared against
the authoritative `<sound tempo>` after beat-unit and dot conversion;
disagreements are logged with both values in `source_conflicts` and warned,
not failed (three such conflicts in Beethoven 9 and Schubert). On the current corpus every
read construct leaves a trace, every timing effect matches, and every key
signature, meter value, tempo value, dynamics mark, hairpin pair and note
matches. `instrument-name` is carried from its standard `<score-instrument>`
position as well as a direct `<score-part>` child.

## Fidelity contract

One `<note>` element = one `Note`. Tied notes stay separate (tie start/stop are
flags, never merged); rests, chord members, and grace notes are events. This is
what the conformance registry ([corpus/README.md](../../corpus/README.md))
pins, and what S2's lossless packing needs — S2 packs from the IR, never from
a MIDI dump.

Maps are **full maps**: mid-piece tempo/meter/key changes are preserved.
Same-tick conflicting tempo/meter values across parts resolve first-wins with
a warning in `meta.warnings` (sloppy encodings); key conflicts are legitimate
(transposing instruments) and every distinct value is kept.

Malformed input fails loudly with `IRParseError` (never partial results);
model invariants are enforced by `Work.validate()` → `IRValidationError`.

## Dependencies

- MusicXML path: Python stdlib only (`xml.etree`, `zipfile`).
- MIDI path: [`mido`](https://mido.readthedocs.io) (event vocabulary only;
  pairing/maps/parts are ours).

The issue context recommended Partitura; a direct parser landed instead
because Partitura merges tied notes (B5: 10,115 events vs the registry's
13,675). Swap recorded in the W1 commit and the design doc's event log.

## Tests

```
pip install -r tools/ir/requirements.txt
cd tools/ir && python -m pytest
```

183 tests: corpus known-answer conformance (all five works), source-construct
coverage and source-vs-decoded comparison, MusicXML/MIDI unit tests, model
invariant tests. The suite runs in ~25 s, Beethoven 9 included.
