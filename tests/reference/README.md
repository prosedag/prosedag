# The ProseDAG reference parser

A second, independent reading of `docs/specification.md`, used in tests only. It was first written from the spec alone, in a sandboxed session with no access to the product's code, so that it checks the product's reading of the spec independently.

| File | What it is |
|---|---|
| `refparser.py` | The reference parser: `parse(files, packaged_config, config)`, returning `nodes`, `edges`, `refs` and `check`, or `fatal`, in the shapes of an expected block (`docs/conformance/README.md`, *Expected block*). It does no lint. |
| `refparser_harness.py` | Normal form and diff. It runs the reference over the conformance file on its own: `python tests/reference/refparser_harness.py [--rule SLUG] [--id ID -v]`. Stdlib only, apart from the parser it runs. |
| `test_reference_parser.py` | Runs in every suite run. (1) The reference reproduces the expected block of every example in `tests/conformance/spec_examples.json`. (2) The reference and the product agree on those examples, on `samples/` and on `corpus_slice.jsonl`. (3) The reference reads the three line endings alike. (4) The reference and the product agree on byte-order marks. |
| `corpus_slice.jsonl` | Inputs for (2): generated documents and some written by hand (the `fixed-*` rows). |

**When the test fails.** Decide whether it is a product bug, a spec gap or a reference error. Change the reference's reading of the spec only together with a recorded spec decision, and add that decision to the list at the end of this file. Never change the reference only to make it match the product: then it stops being an independent check. A change that keeps the reading (types, style) needs no decision.

## Readings

Where the spec was silent or unclear, the first version chose a reading. The spec has since settled those questions, and the parser follows its text. One point to know when you read the code:

- The code under S8 [scope-stack] is illustrative. Where it and the prose differ, the parser follows the prose.

## Changes since the first version

The first version was written blind, from the spec alone. A change marked "not blind" was made with sight of the project, so it is a weaker independent check. The names in brackets mark the places in `refparser.py`.

- **Style**, not blind: lint and type fixes, and `noqa: C901` on `walk_file` and `parse`. No change of reading.
- **Corrections where the spec text decides**, not blind, `[spec fix]`: a bound target's file part is checked in every mode (S22 [finding-units], EC6 [file-qualified-citation]); one `E_ORPHAN_EDGE` per distinct orphan edge, since edges are a set (the file also tells orphan edges apart, see `[orphan-edge-per-file]`); an ambiguous file-qualified citation keeps its ref as written, file included (S6 [citation-grammar], *Unbound targets*); an orphan edge whose target binds to no node gets no not-found code (EC1 [root-level-citation]); a line break inside the parenthesised part or reference label of a link or image counts for `line` (S15 [data-model]); a line feed written as a character reference does not count for `line` (S15 [data-model]); a carriage return with no line feed after it ends a line (S14 [immutable-syntax]); one U+FEFF that starts a file is removed before the file is read, and any other is content (S14 [immutable-syntax]).
- **Decided questions**, not blind, `[conformance-triage-5]` and `[conformance-triage-6]`: whitespace before the header colon, judged on the decoded text; decoded whitespace before the span; a decoded colon; frontmatter; what one finding is; which file a file part names; the header payload without HTML tags.
- **Relation classes**, blind, `[relation classes]`: `E_CYCLE` counts the causal subgraph only (S17 [causal-acyclicity]). Config errors are tool behaviour and outside the reference's scope.
- **Node metadata**, blind, `[node metadata]`: F7 [metadata-line] lines set `metadata` (S18 [metadata-grammar]).
- **Reference citation**, blind, `[ref keyword]` and `[ref opener]`: F8 [ref-citation] gives ref sites and never an edge.
- **Decoded line break**, not blind, `[decoded-line-break]`: a decided question. A line feed or carriage return that a character reference writes into a header's payload is one space (S4 [header-grammar], *Payload text*).
- **Inert inline lines**, not blind, `[inert-inline-lines]`: a line that starts inside an inert part of S6 [citation-grammar] *Inert* is no F6 or F7 line. The parser finds such a line with a probe at its start: a probe that lands in no top-level text, or changes the shape of the inline parse, shows that the line is inside a construct.
- **File-part slashes**, not blind, `[file-part-slashes]`: a file part that starts or ends with `/` names no file (EC6 [file-qualified-citation]).
- **Hash-ID trim order**, not blind, `[hash-id-trim-order]`: the digest's input is trimmed first and NFKC-normalized after, with no second trim (S1 [canonical-id], step 4).
- **Lead reach**, blind, `[lead reach]`: a thematic break closes leads and nothing else (S8 [scope-stack], *Thematic break*).
- **Item node**, blind, `[item node]`: how a list item's own declaration is found (S8 [scope-stack], list-item rule 2).
- **Leading whitespace**, not blind, `[leading-whitespace]`: a decided question. Whitespace at the start of a header's payload is stripped (S4 [header-grammar], *Whitespace*).
- **Orphan edge per file**, not blind, `[orphan-edge-per-file]`: a decided question. The same orphan edge in two files is two edges and two `E_ORPHAN_EDGE`; in one file it is one of each (S15 [data-model], *Edges are a set*; S22 [finding-units]).
- **Trailing whitespace**, not blind, `[trailing-whitespace]`: a decided question. Whitespace after the colon inside a header's `Strong` span is skipped (S4 [header-grammar], *Whitespace*).
