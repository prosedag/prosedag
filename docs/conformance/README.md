# Conformance examples

Executable examples of the [ProseDAG specification](../specification.md), one file per rule, named by the rule's slug. The spec shows at least one example per rule, the plain case first; these files hold the rest. `tests/meta/test_spec_conformance.py` runs every example against the package and the amalgam, and `scripts/build_conformance.py` writes them all, with the packaged config, to `tests/conformance/spec_examples.json` for other implementations.

## Format

This part describes the whole format of the examples, those in the spec and those in this folder. `scripts/conformance_reader.py` reads it.

### Example groups

An example is a group of fenced blocks with only blank lines between them:

1. One or more input fences, info string `markdown`. A single fence with no attribute is a single document, named `example.md`. With `file=<path>` on each fence, the example is a directory of those files (the spec's workspace mode needs more than one). A group cannot mix the two forms or name a file twice. A path is relative, uses `/`, ends in `.md` and has no space and no `..` part.
2. Optionally, one `json config` fence: a JSON object, a config as S11 [`config-contract`] describes, merged with the packaged config `prosedag/parsers/graph_config.json`, which applies alone when there is no config fence.
3. One `json expected` fence: the *expected block* below.

Every fence of a group starts in the first column. A `json config` or `json expected` fence that is indented, in a list or in a blockquote is an error, since it would never run. The reader reports a group that breaks a rule of this format, with one exception: when the info string of the `json expected` fence is misspelled (`json Expected`, `jsonc expected`), it can leave the example out without an error. The line above each group says what it tests.

### Expected block

The expected block is a JSON object: what a conforming implementation produces. The spec's *Conformance* paragraph and *Reading an expected block* say what its values mean. No other keys are allowed than these:

| Key | Value | When left out |
| :--- | :--- | :--- |
| `nodes` | object: canonical ID to node | required |
| `edges` | list of `[source, target, relation]`; the source is a string or `null` | `[]` |
| `refs` | object: target to list of sites `[line, source]`; the source is a string or `null` | `{}` |
| `check` | list of code strings | `[]` |
| `lint` | list of code strings | `[]` |
| `fatal` | the code of a fatal error, a non-empty string | no fatal error |

A block with `fatal` holds no other key, and so needs no `nodes`.

A node is an object with these fields and no others:

| Field | Value | When left out |
| :--- | :--- | :--- |
| `type` | string | required |
| `topic` | string | required |
| `line` | integer | required |
| `qualifier` | string or `null` | `null` |
| `aliases` | list of strings | `[]` |
| `parent` | string or `null` | `null` |
| `metadata` | object: string to string | `{}` |

The order of `edges`, `check`, `lint` and of the sites of a target does not matter, but each item counts as often as it is listed. The order of `aliases` matters.

### Example files

The spec holds at least one example of each rule, under a heading that names the rule, as in S9 [`supersession`]. This folder holds the rest, in one file per rule, `<slug>.md`. Each such file has at least one heading that names a rule, every rule named in its headings is a rule of the spec, and each of its examples stands under the heading of the file's own rule. `README.md` holds no example.

### IDs

An example's ID is `<slug>-<n>`, where `<slug>` is its rule's and `n` counts the examples of that rule from 1: the spec's first, then those of `<slug>.md`, each in the order written.

### Conformance file

`tests/conformance/spec_examples.json` holds every example, for implementations in any language. Run `python scripts/build_conformance.py` to write it, or with `--verify` to check that it is current. Its top-level keys are:

- `format_version`: the version of this file's layout, an integer.
- `optional_keys`: the keys of `expected` that an implementation may leave out of its conformance claim: `["lint"]`.
- `packaged_config`: the content of the packaged config.
- `examples`: the list of examples.

Each example has these keys:

- `id`: as above.
- `rule`: the rule's ordinal and slug, such as `S9 supersession`.
- `source`: the path of the file that holds the example, from the repository root.
- `line`: the line of its first fence in that file, counted from 1.
- `files`: each input file's path, mapped to its text. A single document is `example.md`.
- `config`: the object of the `json config` fence, or `null` when there is none, in which case `packaged_config` applies.
- `expected`: the expected block with every default filled in, and `edges`, `check`, `lint` and each target's sites sorted; for a fatal error, only `fatal`.

## Files, in spec order

Each entry counts the examples in the file, besides the one in the spec.

- [F1 [`node-declaration`] - Node Declaration](node-declaration.md) (5 more examples)
- [F2 [`qualified-declaration`] - Qualified Node Declaration](qualified-declaration.md) (4 more examples)
- [F3 [`containment-edge`] - Containment Edge](containment-edge.md) (3 more examples)
- [F4 [`untyped-citation`] - Untyped Citation](untyped-citation.md) (4 more examples)
- [F5 [`typed-citation`] - Typed Citation](typed-citation.md) (5 more examples)
- [F6 [`cross-boundary-edge`] - Cross-Boundary Edge](cross-boundary-edge.md) (3 more examples)
- [F7 [`metadata-line`] - Metadata Line](metadata-line.md) (3 more examples)
- [F8 [`ref-citation`] - Reference Citation](ref-citation.md) (16 more examples)
- [S1 [`canonical-id`] - Canonical ID Construction](canonical-id.md) (12 more examples)
- [S2 [`id-invariance`] - Invariance Guarantees](id-invariance.md) (3 more examples)
- [S3 [`alias-resolution`] - Aliases](alias-resolution.md) (11 more examples)
- [S4 [`header-grammar`] - Node Declaration Header Grammar (Forms F1 [node-declaration] & F2 [qualified-declaration])](header-grammar.md) (54 more examples)
- [S5 [`compiler-linter-split`] - Compiler vs. Linter Decoupling](compiler-linter-split.md) (76 more examples)
- [S6 [`citation-grammar`] - Compound Citation Grammar (Forms F4 [untyped-citation], F5 [typed-citation] & F8 [ref-citation])](citation-grammar.md) (109 more examples)
- [S7 [`edge-block-grammar`] - Cross-Boundary Edge Grammar (F6 [cross-boundary-edge])](edge-block-grammar.md) (43 more examples)
- [S18 [`metadata-grammar`] - Node Metadata Grammar (F7 [metadata-line])](metadata-grammar.md) (23 more examples)
- [S8 [`scope-stack`] - Architecture](scope-stack.md) (57 more examples)
- [S9 [`supersession`] - The Explicit Supersession Rule](supersession.md) (8 more examples)
- [S10 [`hierarchy-dag-separation`] - Structural Hierarchy vs. Causal DAG Separation](hierarchy-dag-separation.md) (4 more examples)
- [S20 [`indentation-guards`] - Indentation Guards (lint)](indentation-guards.md) (53 more examples)
- [S11 [`config-contract`] - Configuration Contract](config-contract.md) (9 more examples)
- [S12 [`qualifier-policy`] - Qualifier Validation Policy](qualifier-policy.md) (4 more examples)
- [S13 [`containment-precedence`] - Precedence Rules for Containment Defaults](containment-precedence.md) (6 more examples)
- [S14 [`immutable-syntax`] - Immutable Syntax Invariants (Non-Configurable)](immutable-syntax.md) (6 more examples)
- [S19 [`metadata-policy`] - Metadata Validation Policy](metadata-policy.md) (11 more examples)
- [S15 [`data-model`] - Data Types](data-model.md) (19 more examples)
- [S16 [`path-provenance`] - File Paths as Provenance, Not Identity](path-provenance.md) (2 more examples)
- [S17 [`causal-acyclicity`] - Causal Acyclicity](causal-acyclicity.md) (10 more examples)
- [FR1 [`false-positive-parse`] - False positive parse](false-positive-parse.md) (4 more examples)
- [FR2 [`id-collision`] - ID collision](id-collision.md) (6 more examples)
- [FR3 [`cross-file-resolution`] - Cross-file resolution failure](cross-file-resolution.md) (6 more examples)
- [FR4 [`invisible-breakage`] - Invisible breakage](invisible-breakage.md) (3 more examples)
- [FR5 [`markdown-pattern-collision`] - Markdown pattern collision](markdown-pattern-collision.md) (2 more examples)
- [FR6 [`code-fence-isolation`] - Code fence contamination](code-fence-isolation.md) (24 more examples)
- [S21 [`diagnostic-reporting`] - Diagnostic reporting](diagnostic-reporting.md) (1 more example)
- [S22 [`finding-units`] - What one finding is](finding-units.md) (1 more example)
- [EC1 [`root-level-citation`] - Root-Level Citations](root-level-citation.md) (10 more examples)
- [EC2 [`nested-typed-citation`] - Nested Typed Citations](nested-typed-citation.md) (17 more examples)
- [EC3 [`multi-target-citation`] - Multi-Target and Mixed-Relation Citations](multi-target-citation.md) (5 more examples)
- [EC4 [`same-slug-different-type`] - Same Slug, Different Types](same-slug-different-type.md) (2 more examples)
- [EC5 [`alias-citation`] - Citation to an Alias Code](alias-citation.md) (4 more examples)
- [EC6 [`file-qualified-citation`] - File-Qualified Citation](file-qualified-citation.md) (13 more examples)
- [EC7 [`alert-in-blockquote`] - GFM Alert Inside Blockquote](alert-in-blockquote.md) (4 more examples)
- [X1 [`single-document-example`] - Single-Document Technical Argument (`storage.md`)](single-document-example.md) (1 more example)
- [X2 [`workspace-example`] - Multi-File Cross-Reference Workspace](workspace-example.md) (2 more examples)
