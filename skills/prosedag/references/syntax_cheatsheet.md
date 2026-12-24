# proseDAG Syntax Cheatsheet

Compact reference for authoring valid proseDAG Markdown (CommonMark AST-based).

## The 8 Syntactic Forms

| Form | Name | Pattern | Effect |
|---|---|---|---|
| **F1 [node-declaration]** | Node declaration | `**Type (Topic):** Body...`<br>`**Type (Topic) [@Alias]:** Body...` | Declares `@type:topic-slug` (+ optional alias). |
| **F2 [qualified-declaration]** | Qualified declaration | `**Type [Qualifier] (Topic):** Body...` | Declares `@type:topic-slug` with `qualifier`. |
| **F3 [containment-edge]** | Containment edge | Nested list / section lead scope | Emits `parent -> child (default_rel)`. |
| **F4 [untyped-citation]** | Untyped citation *(older form)* | `[-> @target]` | Ref entry only, no edge. Prefer F8 (`lint` hints `H_UNTYPED_ARROW`). |
| **F5 [typed-citation]** | Typed citation | `[-> @target (rel)]` | Emits `enclosing_node -> @target (rel)`. |
| **F6 [cross-boundary-edge]** | Cross-boundary edge | `> [edge: rel] -> [file#]@target` | Emits `active_node -> target (rel)`. |
| **F7 [metadata-line]** | Metadata line | `> [meta: key] value` | Attaches `key: value` to active node; no edge/ref. |
| **F8 [ref-citation]** | Reference citation *(preferred)* | `[ref: @target]` or `[ref: @a, @b]` | Ref entry only, no edge. No relation or `;` allowed. |

Both ASCII `->` and Unicode `→` work in F4–F6.

## Header Invariants

- The opening `**` must be the **first non-whitespace token** of the paragraph, list item, or heading. After a label (`(a)`, `4.2`, a task box) or in a table cell it declares no node (`W_HEADER_NOT_FIRST`, which misses labels with a word, such as `Article 5.`, and some table cells). For a table's rule, put the header on a sentence above the table that is already there, with no heading or other declaration between them; if there is none, the table stays prose.
- An alias is ASCII only and shared by the whole workspace, so prefix it per document (`[@AUTH-SLA]`).
- A colon `:` must end the bold span (`**Type (Topic):**`) or immediately follow it (`**Type (Topic)**:`).
- Bracket disambiguation: `[Qualifier]` precedes `(Topic)` and never starts with `@`; `[@Alias]` follows `(Topic)` and always starts with `@`.
- Balanced nested parentheses and inline code spans are allowed inside topics: `**Decision (`mmap` Cache (LRU)):**`.

## Citations & Cross-Boundary Edges

- **Shared relation:** `[-> @a, @b (supports)]` emits two edges with `supports`.
- **Mixed relations:** `[-> @a (supports); @b (threatens)]` separates clauses with `;`.
- **Cross-file targets:** `specs/auth.md#@requirement:mfa` (target filenames cannot contain whitespace).
- **Explicit supersession:** If a child node explicitly cites its structural parent (e.g., `[-> @parent (threatens)]`), the implicit containment edge `parent -> child` is automatically suppressed—no 2-cycle is created.

## ScopeStack Rules

1. **Untyped headings sever scope:** `# Heading` closes prior paragraph and list-item scopes (and same/deeper typed headings at top level). Never place a `> [edge: ...]` block after an untyped heading unless a new node is declared under it or a typed heading of a higher level still encloses it (otherwise `E_ORPHAN_EDGE`).
2. **Paragraph lead persistence:** A paragraph node sets the active section lead; subsequent lists attach to it until a new top-level heading or paragraph node replaces it, or a thematic break outside a list (such as `---` after a blank line) ends it. A `---` right under the declaration line makes it a heading instead (`W_SETEXT_DECLARATION`); right under untyped text it makes an untyped heading, which `lint` reports when it ends a scope (`W_SETEXT_HEADING`).
3. **Loose list items:** A node declared in a second paragraph of a list item attaches to that list item's node, not the section heading.
4. **Containment relation:** Structural containment edges are always stored `parent -> child (relation)`. The relation is the `containment_defaults` rule that matches the (parent type, child type) pair, most specific first (exact pair, then `Parent`/`*`, then `*`/`Child`, then `*`/`*`; the first listed wins among rules of the same priority; S13 [containment-precedence]), else `contains`; the child type alone does not decide it. With the packaged config, a Risk under a Decision gets `threatened_by`, a Risk under a Goal gets `contains`.

## Canonical IDs

- Format: `@<slugify(Type)>:<slugify-capped(Topic, 64)>` (NFKC, lowercased, non-`[a-z0-9]` runs collapsed to `-`).
- Only the `a-z0-9` part of a topic makes the ID. When a topic has any, that part must be unique in the workspace (`E_DUPLICATE_NODE_ID`; an alias does not help). A topic with none gets a hash ID (`u-...`).
- Topics >64 chars truncate at a hyphen boundary >=32 if present, else at 64. Keep topics **2–4 words (<30 chars)** to avoid truncation ambiguity.
- Moving or renaming a file never changes canonical IDs.

## Configuration (`graph_config.json`)

Allowed top-level keys:
- `types`: recognized node types.
- `qualifiers`: allowed qualifiers per type (F2).
- `relations`: allowed edge relations checked by `lint`.
- `relation_classes`: `"causal"` (default) or `"flow"`; `cycles`/`chain` check causal edges only.
- `containment_defaults`: default relation for F3 containment edges.
- `metadata`: optional per-type (or `"*"`) schema for F7 keys (`{}`, `{"values": [...]}`, or `{"kind": "string|integer|number|boolean|date"}`).

The packaged config (`prosedag/parsers/graph_config.json`) has these lists:

- Allowed Node Types:
  Goal, Claim, Decision, Risk, Constraint, Evidence, Requirement, Sub-question, Argument, Scope, Closure, Mitigation, Invariant

- Allowed Qualifiers (per type; put no qualifier on any other type, which lint will not catch):
  Sub-question: Empirical, Formal, Conceptual, Derivable, Design
  Requirement: Derivable, Functional, Non-Functional

- Allowed Edge Relations:
  supports, refutes, depends_on, implements, mitigates, threatens, satisfies, resolves, qualifies, contains, constrains, defended_by, supported_by, realized_by, threatened_by, constrained_by, mitigated_by, probed_by, implemented_by, qualified_by

For your own, set `types` and `relations`: each replaces the whole packaged list, and the other keys can be left out.

## Isolation Guarantees

- Code fences, indented code blocks, inline backticks, HTML comments, and YAML frontmatter are inert—they emit no nodes, edges, or refs, while line numbers stay 1:1 with the file on disk.
- Alert callouts (`> [!NOTE]`): only the marker line is inert. The rest of the alert is an ordinary blockquote: a citation in it gives its edge and ref, and a declaration after a blank `>` line declares a node. A declaration on the line right after the marker declares nothing and draws `W_CONTINUATION_HEADER`.
