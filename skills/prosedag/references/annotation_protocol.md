# proseDAG 4-Pass Annotation & Remediation Protocol

Use this protocol when converting unannotated prose into compile-ready proseDAG Markdown.

## 4-Pass Transduction Workflow

### Pass 1 — Entity Extraction & Sparsity Filter
Scan the source prose and keep only sentences that pass the **Downstream Invalidation Test**:
> Annotate a sentence *if and only if* removing it would semantically invalidate or topologically disconnect a downstream requirement, decision, claim, risk, or mitigation.

Leave introductions, transitions, and narrative context as plain Markdown prose.

### Pass 2 — Symbol Registry
Assign every candidate node:
- An allowed `Type` from the active `graph_config.json`.
- A concise `Topic` (2–4 words, <30 characters) so `@type:slug` is deterministic.
- A short public alias with a document prefix (`[@AUTH-DEC-01]`, `[@AUTH-SLA]`) for root goals or hub nodes cited more than once.

### Pass 3 — Scope & Acyclicity Check
Before emitting Markdown:
1. Map the ScopeStack hierarchy (typed headings -> paragraph leads -> list items).
2. List every explicit edge `Source -> Target (relation)` and check that no causal cycle exists (`Target -> Source` or transitive path back to `Source`). Loops through relations classed as `flow` in `relation_classes` are allowed.
3. Remember **supersession**: a child explicitly citing its structural parent (`[-> @parent (rel)]`) suppresses the implicit `parent -> child` containment edge and is **not** a 2-cycle.

### Pass 4 — Emit & Verify Deterministically
1. Preserve 100% of non-annotated prose, headings, and code fences. For documents over ~800 words, process section by section without omission shortcuts.
2. Run:
   ```bash
   prosedag <target> check --json
   prosedag <target> lint --strict-lint
   ```
3. Fix every reported finding and re-run until both commands exit `0`.

## Common Diagnostic Fixes

| Code | Meaning | Remediation |
|---|---|---|
| `E_CYCLE` | Causal cycle between nodes | Reverse, remove, or reclassify a flow relation in `graph_config.json`. |
| `E_ORPHAN_NODE` | Declared node has no incoming or outgoing edges | Connect it via nesting (F3) or a typed citation (F5/F6), or remove the annotation if it is background prose. |
| `E_ORPHAN_EDGE` | Typed citation or `> [edge: ...]` has no enclosing node | Declare a node before it (beware untyped headings severing scope). |
| `E_TARGET_NOT_FOUND` | Edge (or workspace ref) target matches no declared node | Run `prosedag <target> edges` / `refs --json` and fix the ID, alias, or `file.md#` qualifier. |
| `E_DUPLICATE_NODE_ID` | Two topics give one ID | Only the `a-z0-9` part of a topic makes the ID: make that part unique, or leave a non-Latin topic with none; an alias does not help. |
| `W_DUPLICATE_ALIAS` | Two nodes declare one alias (run `lint` on the folder) | Give each document its own prefix, and fix the citations. |
| `W_HEADER_NOT_FIRST` | A declaration after a label or in a table cell declares no node | Put it first (label after the colon); declare a table's rule above it. |
| `W_EMPHASIS_HEADER` | Single-asterisk `*Type (Topic):*` instead of bold `**...**` | Change to double asterisks `**Type (Topic):**`. |
| `W_CONTINUATION_HEADER` | A declaration or heading right after a line of text, with no blank line, is part of that paragraph | Put a blank line before it. |
| `W_MISALIGNED_INDENT` | A block indented past a list marker but short of the item's text is not in that item | Indent it to the item's text (2 under `- `, 3 under `1. `), or to the marker to end the item. |
| `W_INDENTED_CODE_HEADER` | A declaration, heading, citation, edge or metadata line indented four or more spaces past its container's text is code | Remove the extra indentation, or use a fenced block for real code. |
| `W_SETEXT_DECLARATION` | `---` or `===` right under a declaration line makes it a heading | Put a blank line above `---` to end the lead, or remove the underline. |
| `W_SETEXT_HEADING` | `---` or `===` right under untyped text makes it a heading that ends a lead or a typed heading's section, or hides one in a list item | Put a blank line above and write `---` for a thematic break, or write the heading on one line with `#` marks. |
| `W_MALFORMED_CITATION` | Broken bracket, relation inside `[ref: ...]`, or unclosed citation | Use `[-> @id (rel)]` for edges and `[ref: @id]` (no relation, no `;`) for soft refs. |
| `H_UNTYPED_ARROW` | Older-form `[-> @target]` with no relation | Rewrite to `[ref: @target]` (advisory hint; ignored by `--strict-lint`). |
