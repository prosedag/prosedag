# proseDAG 4-Pass Annotation & Remediation Protocol

Use this protocol when converting unannotated prose into compile-ready proseDAG Markdown.

## 4-Pass Transduction Workflow

### Pass 1 — Entity Extraction & Sparsity Filter
Scan the source prose and keep only sentences that pass the **Dependency Test**:
> Annotate a sentence *if and only if* it states a goal, requirement, decision, claim, risk, mitigation, exception or the like, and it depends on another such sentence or another one depends on it.

An exception depends on its rule, and a mitigation on its risk, so both pass. Leave introductions, transitions, narrative context, and a rule with no dependency as plain Markdown prose. A header covers its whole paragraph, so when a second sentence of the paragraph passes the test on its own, put a blank line before it and give it its own header. Put a blank line also before plain text that follows a node's sentence and says nothing about it.

### Pass 2 — Symbol Registry
Assign every candidate node:
- An allowed `Type` from the active `graph_config.json`.
- A concise `Topic` (2–4 words, <30 characters) so `@type:slug` is deterministic.
- A short public alias with a document prefix (`[@AUTH-DEC-01]`, `[@AUTH-SLA]`) for root goals, nodes that more than one node cites, and cited nodes with a non-English topic.

### Pass 3 — Scope & Acyclicity Check
Before emitting Markdown:
1. Map the ScopeStack hierarchy (typed headings -> paragraph leads -> list items).
2. List every explicit edge `Source -> Target (relation)`, and every nesting edge whose child does not cite the parent, and check that no causal cycle exists (`Target -> Source` or transitive path back to `Source`). Loops through relations classed as `flow` in `relation_classes` are allowed.
3. Remember **supersession**: a child explicitly citing its structural parent (`[-> @parent (rel)]`) suppresses the implicit `parent -> child` containment edge and is **not** a 2-cycle.

### Pass 4 — Emit & Verify Deterministically
1. Preserve 100% of the source text, in annotated sentences too: add headers, citations and blank lines, and change no word. Do not split a sentence: one that states two things is one node. For documents over ~800 words, process section by section without omission shortcuts.
2. Run:
   ```bash
   prosedag <target> check --json
   prosedag <target> lint --strict-lint
   ```
3. Fix every reported finding and re-run until both commands exit `0`.
4. Compare the output of `prosedag <file> export --format markdown --headers drop` with the original (a folder needs `--out-dir <new-dir>`). If only annotations were added, they should be the same. Look at each difference: it can be an added blank line, a header kept as a bold label because the text after it would be read as another block, a backslash before a mark, or text that was changed.

## Diagnostic Fixes

One row for each code that the tool reports.

A fix that changes the config edits the config in use: the `--config` file, or `graph_config.json` in the current directory. If there is none, copy the packaged `prosedag/parsers/graph_config.json` to a new `graph_config.json` and change the copy. Under `qualifiers` and `metadata`, a type that your file lists replaces the packaged entry of that type only, so keep its entries. `types`, `relations` and `containment_defaults` replace the whole packaged list, so a list that you set must also hold each packaged entry that you still use (S11 [config-contract]).

| Code | Meaning | Remediation |
|---|---|---|
| `E_DUPLICATE_NODE_ID` | Two nodes get one ID | The words of the two topics must differ: only the `a-z0-9` part makes the ID, so make that part unique, or leave a non-Latin topic with none; an alias does not help. If the ID in the message is an alias, rename that alias. Then point each citation of the ID at the node that is meant. |
| `E_AMBIGUOUS_TARGET` | The cited alias is declared by two nodes | Rename one of the two aliases, then point every citation of the old name at the node that is meant. |
| `E_FILE_NOT_FOUND` | A file part names no compiled file, or `lint` got a path that does not exist | Run on the folder that holds both files. Write the file part as a path from that folder, or cite `@id` alone. For `lint`, correct the path. |
| `E_TARGET_NOT_FOUND` | Edge (or workspace ref) target matches no declared node | Run `prosedag <target> edges` / `refs --json` and fix the ID, alias, or `file.md#` qualifier. A `suggestion` in the finding names the closest declared target: check that it is the node you mean before you use it. |
| `E_TARGET_NOT_FOUND_IN_FILE` | Neither the named file nor any other declares the target | Find the node with `search`, and fix the ID or alias. |
| `E_PROVENANCE_MISMATCH` | The target is declared in another file than the one named | Name the file that declares it, as a path from the folder, or cite `@id` alone. |
| `E_ORPHAN_EDGE` | Typed citation or `> [edge: ...]` has no enclosing node | Put it in the text of a node, or declare a node above it with no untyped heading or `---` between them. |
| `E_CYCLE` | Causal cycle between nodes | Correct an edge that points the wrong way. If each edge is true, do not reverse one: remove the least important and tell the user, or class its relation as `flow` in `graph_config.json`. If nesting edges are part of it, as when a node cites a sibling that cites their parent, let each nested node on the cycle also cite the node that holds it: the citation replaces the nesting edge. |
| `E_ORPHAN_NODE` | Declared node has no incoming or outgoing edges | Connect it via nesting (F3) or a typed citation (F5/F6), or, if it is background prose, remove the annotation, its metadata lines and every citation of it. Do not add a sentence, or split a paragraph, only to give it a link. |
| `E_UNKNOWN_QUALIFIER` | A qualifier that the config does not list for the type (`check --strict-qualifiers`) | Use a listed one, remove `[Qualifier]`, or add it to the type's list under `qualifiers`. |
| `E_NESTING_LIMIT` | A block is inside 100 or more containers (`lint`; other commands print `Error:`) | Nest less deeply: at most 99 quotes or 49 list levels. Where a node moves out of its parent, cite it from the parent with the relation that is meant. |
| `E_UNKNOWN_METADATA_KEY` | A metadata key that the schema does not allow (`check --strict-metadata`) | Use an allowed key, remove the line, or add the key to the schema under `metadata`. |
| `E_INVALID_METADATA_VALUE` | A value that the key's schema rejects (`check --strict-metadata`) | Write a value that its `values` or `kind` accepts, or change the schema. |
| `W_SUSPECTED_TYPO` | A bold header's type is close to a configured type; no node | Correct the type. If the word is meant, add it to `types`; if the line is no declaration, remove the `**`. |
| `W_MISSING_COLON` | A header without its colon declares no node | Write `**Type [Qualifier] (Topic) [@Alias]:**`, keeping the qualifier and alias it has, with the colon in place of any other mark; if it is no declaration, remove the `**`. |
| `W_MALFORMED_HEADER` | A header with a type and a colon declares no node | Write `**Type [Qualifier] (Topic) [@Alias]:**`, keeping the qualifier and alias it has: a space before `(`, one topic that is not blank, with balanced parentheses, and an alias of ASCII letters, digits and `_ . : -`. Remove or rename a link definition (`[Qualifier]: url`) that makes the qualifier or alias a link. |
| `W_UNSPACED_ARROW` | No space after the arrow | Write `[-> @id (rel)]`: one space after the arrow, and nothing else before the target. |
| `W_MALFORMED_CITATION` | Broken bracket, relation inside `[ref: ...]`, or unclosed citation | Use `[-> @id (rel)]` for edges, with every target that is meant, and `[ref: @id]` (no relation, no `;`) for soft refs. |
| `W_UNQUOTED_PATH_WITH_SPACES` | The file path of an `[edge: ]` line holds a space, so no edge | Rename the file with `-` or `_`, or remove `file.md#` and cite the ID or alias. |
| `W_MALFORMED_EDGE` | A line gives no edge | Write `> [edge: rel] -> @id` alone on its line, indented as the text of its node, with every `>` of an outer quote. Its `>` is the innermost mark: not `> - [edge:` or `> # [edge:`. Put other prose in its own paragraph. |
| `W_UNKNOWN_QUALIFIER` | A qualifier that the config does not list for the type | As for `E_UNKNOWN_QUALIFIER`. |
| `W_MALFORMED_METADATA` | A `[meta: ]` line, or a line beside one, sets nothing | Write `> [meta: key] value` on one line below its node, indented as the node's text: a lowercase key and a value. Its `>` is the innermost mark: not `> - [meta:`. Put other prose in its own paragraph. |
| `W_DUPLICATE_METADATA_KEY` | A node sets one key twice; the first value counts | Keep one line, with the value that is meant. |
| `W_UNKNOWN_METADATA_KEY` | A metadata key that the schema does not allow | As for `E_UNKNOWN_METADATA_KEY`. |
| `W_INVALID_METADATA_VALUE` | A value that the key's schema rejects | As for `E_INVALID_METADATA_VALUE`. |
| `W_EMPHASIS_HEADER` | A header in italics or bold italics (`*...*`, `_..._`, `***...***`) instead of bold | Write it `**Type (Topic):**`, keeping any qualifier and alias. |
| `W_DUPLICATE_ALIAS` | Two nodes declare one alias (run `lint` on the folder) | Rename one of them (a prefix per document keeps documents apart), then point every citation of the name at the node that is meant. |
| `W_HEADER_NOT_FIRST` | A declaration after a label or in a table cell declares no node | Put it first (the label stays in the text, right after the colon). For a table, move the header to a sentence above it that is already there, with no heading or other declaration between them; if there is none, remove the header and leave the table as prose. |
| `W_UNKNOWN_RELATION` | A relation that is not in the config's `relations` | Use a listed relation, or add it to `relations`. |
| `W_CONTINUATION_HEADER` | A declaration or heading right after a line of text, with no blank line, is part of that paragraph | Put a blank line before it (in a quote, a line with `>`), and indent it as the block it belongs to: in a list item, to the item's text. Four or more spaces past that make it code. |
| `W_MISALIGNED_INDENT` | A block indented past a list marker but short of the item's text is not in that item | Indent it to the item's text (2 under `- `, 3 under `1. `). Move it to the marker only if it is not part of the item. |
| `W_INDENTED_CODE_HEADER` | A declaration, heading, citation, edge or metadata line indented four or more spaces past its container's text is code | Indent it as the block it belongs to (in a list item, to the item's text), or use a fenced block for real code. |
| `W_SETEXT_DECLARATION` | `---` or `===` right under a declaration line makes it a heading | Remove the underline. If the node's scope should end there, put a blank line and then `---` in its place: a list below is then no longer part of this node and can fall to an earlier one, so check its edges with `show`. |
| `W_SETEXT_HEADING` | `---` or `===` right under untyped text makes it a heading that ends a lead or a typed heading's section, or hides one in a list item | If what follows belongs to the node above, remove the underline. If a break is meant, put a blank line above `---`; if a heading is meant, write it on one line with `#` marks. |
| `H_UNTYPED_ARROW` | Older-form `[-> @target]` with no relation | Rewrite to `[ref: @target]`; if an edge is meant, give it a relation: `[-> @target (rel)]` (advisory hint; ignored by `--strict-lint`). |
