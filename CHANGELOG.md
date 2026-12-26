# Changelog

## 0.4.2 - 2026-12-26

This version repairs a gap in the report of `diff`, and the guide for AI agents says how to ask for the places that an edit makes wrong. The language did not change: a document gives the same nodes, edges and findings as in 0.4.1.

### Queries and guide

- `diff` names the nodes that lead to a removed or changed node only over a flow edge (a relation that the config classes `flow`). Before, it left them out without saying so, and an empty list could be read as "nothing depends on this". In `--json` they are the new key `dependents_over_flow`; `dependents` and the exit code stay as they are. A document without flow relations gives the same report, with an empty new list ([#265](https://github.com/prosedag/prosedag/issues/265)).
- The guide for AI agents has a sentence to add to a request for an edit, so that the agent looks for other places that the edit makes wrong ([Ask for the other places](docs/agentic_use.md#ask-for-the-other-places)).

### What changes for existing use

- `diff --json` has one more key, `dependents_over_flow`. The other keys and the exit code stay as they are ([#265](https://github.com/prosedag/prosedag/issues/265)).

### Known limits

- The sentence in the guide was tried on five real changes, with one session for each. That is too little to say how often it helps.

## 0.4.1 - 2026-12-24

This version corrects the skill and the annotation guide, which contradicted themselves in several places. The tool and the language did not change: a document gives the same nodes, edges and findings as in 0.4.0.

### Skill and guides

- The worked example of the annotation guide keeps every word of its input, and the guide and the skill say that annotating changes no word, also in annotated sentences ([#255](https://github.com/prosedag/prosedag/issues/255)).
- A sentence is a node when it depends on another one or another one depends on it. The old test left out exceptions and mitigations ([#256](https://github.com/prosedag/prosedag/issues/256)).
- An item that relies on the rule of its own section cites that rule and the node that holds the item ([#257](https://github.com/prosedag/prosedag/issues/257)).
- The edge goes from an exception to its rule, also when the rule names the exception. Exceptions can stay nested under their rule ([#258](https://github.com/prosedag/prosedag/issues/258)).
- A clause keeps its label in the text and its form as a paragraph or a list item ([#259](https://github.com/prosedag/prosedag/issues/259)).
- A paragraph that holds two rules is split between them, and the node of a section heading is a `Scope`, or a `Goal` when it states one ([#261](https://github.com/prosedag/prosedag/issues/261)).
- The cycle check of the guide covers nesting edges, and says not to reverse a true edge. Smaller statements now agree between the guide, its prompt and the skill ([#260](https://github.com/prosedag/prosedag/issues/260)).

### What changes for existing use

- A document that was annotated with the older skill stays valid. An agent with the new skill can annotate the same text with other nodes and edges: exceptions and mitigations are nodes, a section heading can become a `Scope`, and a paragraph with two rules can become two ([#256](https://github.com/prosedag/prosedag/issues/256), [#257](https://github.com/prosedag/prosedag/issues/257), [#261](https://github.com/prosedag/prosedag/issues/261)).

### Known limits

- The new text was tried with a few agents on two short documents. That checks the wording. It does not measure how well agents annotate.
- Agents still differ on whether a borderline sentence states a rule.

## 0.4.0 - 2026-12-24

This version shows more of what the graph does not hold. `diff` lists new text outside every node, `check` names the files without a node and suggests a name for a mistyped citation target, and the guides cover partly annotated folders and documents that you cannot edit. The language did not change: a document gives the same nodes and edges as in 0.3.1.

### Checks and queries

- `diff` lists the text outside every node that the new version has and the old one does not, new or reworded, with its file and line. In `--json` it is the new key `text_outside_nodes`. The exit code and `changed` do not count it. With such text the report no longer says `No changes.` ([#239](https://github.com/prosedag/prosedag/issues/239)).
- `check` suggests the closest declared name for a mistyped citation target: `; did you mean '@CACHE'?` at the end of the line, `suggestion` in the finding of `--json`, and the same words in the SARIF message. It does so only when one name is clearly the closest, and never when only the digits differ, as with `@REQ-12` and `@REQ-13`. The citation stays broken and the exit code stays 1 ([#240](https://github.com/prosedag/prosedag/issues/240)).
- `check` on a folder names the files that have no node, at most 10 of them, under `Files without nodes: [INFO] N`. In `--json` the new key `files_without_nodes` lists all. It is information: a plain file is allowed, and the exit code does not change ([#241](https://github.com/prosedag/prosedag/issues/241)).

### Skill and guides

- The skill explains how to annotate only a part of a workspace: what to declare in the other files, how to keep `check` passing, and when to search the text because the graph cannot know the answer. The annotation guide links to it ([#242](https://github.com/prosedag/prosedag/issues/242)).
- The extension guide shows how to use proseDAG with documents that you cannot edit: an annotated copy, or a sidecar file with a small `--parser` module, with a tested example ([#244](https://github.com/prosedag/prosedag/issues/244)).

### What changes for existing use

- `diff` can print a section where it printed `No changes.` before, and with a `--parser` other than the default one more line, which says that text outside every node was not compared ([#239](https://github.com/prosedag/prosedag/issues/239)).
- The text output of `check` on a folder has more lines when a file has no node, and the line of a broken citation can end with a suggestion. The message of such a finding in SARIF can too ([#240](https://github.com/prosedag/prosedag/issues/240), [#241](https://github.com/prosedag/prosedag/issues/241)).
- `--json` has new keys: `text_outside_nodes` in `diff`, `files_without_nodes` in `check`, and `suggestion` in some findings of `check`. The old keys keep their meaning.
- The specification no longer reserves the code `E_UNRESOLVED_TARGET`, which no version reported. A target that is not found stays `E_TARGET_NOT_FOUND` ([#240](https://github.com/prosedag/prosedag/issues/240)).

### Known limits

- `diff` does not report text outside every node that was removed, or a change of `[ref: ...]` citations only.
- `check` names files without a node, not plain sections in a file that has nodes.
- `export --format markdown` works with the default parser only, and refuses some rare layouts. It then writes nothing and names the line.
- The MCP server is tested on Linux only. A call has no time limit.
- No measurement yet shows how much the graph helps an agent or a reader.

## 0.3.1 - 2026-12-24

This version repairs rare cases. The clean Markdown export accepts more ways to write a header, `lint` reports more headers that declare no node, and the skill says more about reading and changing a graph. The language did not change: a document gives the same nodes and edges as in 0.3.0.

### Clean Markdown export

- `export --format markdown` accepts a declaration header with a tab, or `&#9;`, between its parts, and removes it as it does a space. Before, it refused the document ([#207](https://github.com/prosedag/prosedag/issues/207)).
- `export --format markdown` accepts a declaration header that wraps before its colon or between its alias tags, also in a quote or a list: the line break goes with the header, with the indentation and the `>` of the next line. Before, it refused some of these documents, and left the indentation or the line break before the colon in others ([#217](https://github.com/prosedag/prosedag/issues/217)).
- `export --format markdown` accepts a topic that starts with a citation and white space, as in `**Claim ([ref: @q] z):**`: the white space goes with the citation, line breaks too. Before, it refused the document, or left a hard line break at the start of the label ([#219](https://github.com/prosedag/prosedag/issues/219)).
- `export --format markdown` no longer leaves a line break before the colon of a label when a citation on a line of its own ends the topic: the line break goes with the citation, with the indentation or the `>` of its line ([#233](https://github.com/prosedag/prosedag/issues/233)).

### Checks, queries and guide

- `lint` reports `W_MALFORMED_HEADER` for a qualifier with no space before the topic also when the text before it holds a character reference such as `&#32;`, a tag, an image or emphasis. Before, it said nothing. A `lint --strict-lint` run that passed before can now exit 1 ([#208](https://github.com/prosedag/prosedag/issues/208)).
- `lint` also reports `W_MALFORMED_HEADER` for a qualifier with no space before the topic when a character reference such as `&#32;`, a tag or an image follows the topic. Before, it said nothing. A `lint --strict-lint` run that passed before can now exit 1 ([#223](https://github.com/prosedag/prosedag/issues/223)).
- `lint` reports `W_MALFORMED_HEADER` when a link definition such as `[Formal]: /u` turns the qualifier or an alias tag of a header into a link, so that the header declares no node, and names the definition. Before, it said nothing, or advised only a space before the topic. A `lint --strict-lint` run that passed before can now exit 1 ([#224](https://github.com/prosedag/prosedag/issues/224)).
- `show`, `ancestors` and `descendants`, and the same tools of the MCP server, name the right spelling when only the `@` of an ID or alias is missing: `node 'SLA' not found in graph; did you mean '@SLA'?`. The exit code stays 1 ([#227](https://github.com/prosedag/prosedag/issues/227)).
- The skill and the guides say what the graph cannot show and when to search the text as well, which way an edge points and how a nested node avoids a cycle, when not to annotate, and how to check that annotating kept the text. The skill lists the types, qualifiers and relations of the packaged config ([#226](https://github.com/prosedag/prosedag/issues/226)).

### What changes for existing use

- `lint --strict-lint` can now exit 1 on a document with a qualifier or alias tag that is a link, as described above ([#208](https://github.com/prosedag/prosedag/issues/208), [#223](https://github.com/prosedag/prosedag/issues/223), [#224](https://github.com/prosedag/prosedag/issues/224)).
- Some labels that `export --format markdown` writes no longer hold a line break beside a citation or before the colon, or the indentation or `>` of a second line. In very rare cases, where a backslash stands at such a line break, a document that was exported is now refused ([#217](https://github.com/prosedag/prosedag/issues/217), [#219](https://github.com/prosedag/prosedag/issues/219), [#233](https://github.com/prosedag/prosedag/issues/233)).

### Known limits

- `export --format markdown` works with the default parser only, and refuses some rare layouts. It then writes nothing and names the line.
- The MCP server is tested on Linux only. A call has no time limit.
- `diff` does not report a change of `[ref: ...]` citations only, or of text outside every node.
- No measurement yet shows how much the graph helps an agent or a reader.

## 0.3.0 - 2026-12-24

This version helps an agent or a reader to work on one node at a time: `show` gives a node with its text and links, an MCP server gives the same queries to chat apps, and `diff` now sees changed text. One rare case of the language changes, see below.

### New commands and outputs

- A new command, `show <id>`, gives one node: its text as the source lines that are its own, with line numbers, its children, its edges in and out with where each is written, and every place that cites it. It takes `--json` ([#202](https://github.com/prosedag/prosedag/issues/202)).
- A new command, `prosedag mcp ROOT`, serves `check`, `search`, `show`, `ancestors`, `descendants`, `refs` and `export` to agents over the Model Context Protocol. It only reads, refuses documents outside `ROOT`, and limits the size of each answer. It needs Python 3.11 or later and the new `mcp` extra; the single-file script does not have it ([#164](https://github.com/prosedag/prosedag/issues/164)).
- `diff` reports a node whose text changed, as the changed field `text`, without the words. A new section, "Text changed, edges not" (`text_changed_edges_not` in `--json`), lists the nodes whose edges may be out of date. The entry for `text` in `nodes_changed` has no `old` and `new`. Citations, `[edge: ...]` and `[meta: ...]` lines, HTML comments and line wraps are no change of text ([#188](https://github.com/prosedag/prosedag/issues/188)).
- Each node of `export --format json` has a `text_digest`, a short digest of its text, or `null` with a `--parser` that records none. `diff` says how many texts it could not compare ([#188](https://github.com/prosedag/prosedag/issues/188)).

### Checks and guide

- A command that runs without `--config` writes one warning on stderr when the document's folder holds a `graph_config.json` that is not used, since only the current directory is searched. It names the file and the `--config` to pass. `prosedag mcp` gives it in `warnings`. Which config applies, the results and the exit codes do not change ([#201](https://github.com/prosedag/prosedag/issues/201)).
- `lint` reports `W_HEADER_NOT_FIRST` also for a declaration after a label in a table cell when an earlier cell of the row holds words, as in `| Limits | (c) **Constraint (Limit):** five. |`. A `lint --strict-lint` run that passed before can now exit 1 ([#181](https://github.com/prosedag/prosedag/issues/181)).
- `lint`'s advice for a `[meta: ...]` or `[edge: ...]` line in a heading asks for a blank line above the quoted line in three more cases: the heading is outside the blockquote above it, the line is not the heading's first, or an HTML block or an open code fence in a deeper blockquote would take it ([#171](https://github.com/prosedag/prosedag/issues/171)).
- The skill and the agent guide give one path through the commands for reading and changing an annotated workspace, and the skill has a fix for each code that the tool reports. Some older fixes left the code in place or could lose an edge; they are corrected ([#203](https://github.com/prosedag/prosedag/issues/203)).

### Change of the language

- A line feed or carriage return that a character reference (`&#10;`, `&NewLine;`, `&#13;`) writes into a declaration header is one space, like a real line break there, so a topic always fits on one line. The ID stays the same, except for a topic with no ASCII letter or digit, whose ID is a hash of the topic. A header with such a character between its parts, as in `**Claim&#10;(A):**`, now declares a node ([#195](https://github.com/prosedag/prosedag/issues/195)).

### What changes for existing use

- Because `mcp` is now a command, a document named `mcp` that stands before any other argument is written `./mcp` ([#164](https://github.com/prosedag/prosedag/issues/164)).
- `lint --strict-lint` can now exit 1 on a document with a declaration after a label in a table cell ([#181](https://github.com/prosedag/prosedag/issues/181)).
- Each node in `export --format json` has the new key `text_digest`, and `diff` lists nodes that it did not list before, since it compares text ([#188](https://github.com/prosedag/prosedag/issues/188)).
- A command can write one more line on stderr, for a config that is not used ([#201](https://github.com/prosedag/prosedag/issues/201)).

### Known limits

- The MCP server is tested on Linux only. A call has no time limit.
- `diff` does not report a change of `[ref: ...]` citations only, or of text outside every node.
- `export --format markdown` works with the default parser only, and refuses some rare layouts, such as a header with a tab between its parts ([#207](https://github.com/prosedag/prosedag/issues/207)).
- No measurement yet shows how much the graph helps an agent or a reader.

## 0.2.0 - 2026-12-23

This version adds outputs and queries for daily work: search, comparing two versions, clean Markdown, and SARIF for code scanning. `lint` finds two more mistakes. The language did not change: a document gives the same nodes and edges as in 0.1.0.

### New commands and outputs

- A new command, `search "<words>"`, finds nodes by the words of their ID, aliases, topic and lead sentence, best match first. An exact ID or alias comes first. It takes `--type`, `--limit` and `--json` ([#162](https://github.com/prosedag/prosedag/issues/162)).
- A new command, `prosedag diff OLD NEW`, compares two files or two folders. It reports the nodes and edges that changed, who cited a removed or renamed node, which nodes have a path to a changed one, new cycles, and nodes that lost their last edge. It does not compare the text of nodes ([#161](https://github.com/prosedag/prosedag/issues/161)).
- `export --format markdown` writes a document as plain Markdown, without the proseDAG syntax; a folder needs `--out-dir`. A header becomes a bold label with its topic, or goes as a whole with `--headers drop`. The command checks its result, and writes nothing and names the line when removing the syntax would change how the rest reads ([#159](https://github.com/prosedag/prosedag/issues/159)).
- `check --format sarif` and `lint --format sarif` write the findings as SARIF 2.1.0, for GitHub code scanning and editors. `check --format json` is the same as `check --json` ([#160](https://github.com/prosedag/prosedag/issues/160)).
- `ancestors` and `descendants` take `--depth N`, `--relation NAME` (repeatable) and `--json`, which gives the place and the distance of each node and the edge that reached it. The output without these options does not change ([#163](https://github.com/prosedag/prosedag/issues/163)).

### Checks and guide

- `lint` has a new warning, `W_HEADER_NOT_FIRST`: a declaration after a label such as `(a)`, `4.2` or a task box, or in a table cell, declares no node. The message names the node that a citation beside it belongs to, and says how to write the declaration ([#155](https://github.com/prosedag/prosedag/issues/155)).
- `lint` has a new warning, `W_DUPLICATE_ALIAS`: two nodes declare the same alias, cited or not. On a folder it compares all files. `check` does not change ([#157](https://github.com/prosedag/prosedag/issues/157)).
- Every finding of `check --json` has a `file` and a `line`: the place to fix it, or `null` when it is not known. A cycle and an ambiguous alias also have `locations`, a list of `[file, line]`. The existing keys stay as they are ([#156](https://github.com/prosedag/prosedag/issues/156)).
- The annotation guide and the skill cover aliases and IDs shared by a workspace, numbered clauses and tables, exceptions to a rule, a rule for a whole section, and text that is not English. The `lint` message about a malformed alias says that its letters are ASCII letters ([#158](https://github.com/prosedag/prosedag/issues/158)).

### What changes for existing use

- `prosedag diff ...` is now always the new command. Write a document or folder named just `diff` as `./diff`.
- `lint` can report warnings on documents that had none, so `lint --strict-lint` can now exit 1 on them. Without that option the exit code is still 0.

### Known limits

- `diff` does not see that the text of a node changed when its edges did not ([#188](https://github.com/prosedag/prosedag/issues/188)). It also does not report a change of `[ref: ...]` citations only.
- `export --format markdown` works with the default parser only, and refuses some rare layouts.
- `lint` says nothing about a declaration after a label in a table cell when an earlier cell of the row holds words ([#181](https://github.com/prosedag/prosedag/issues/181)).
- No measurement yet shows how much the graph helps an agent or a reader.

## 0.1.0 - 2026-12-23

The first release. proseDAG reads structured Markdown as a directed acyclic graph.

- A bold label such as `**Claim (Topic):**` declares a node. Lists and sections under a declaration, citations with a relation and `> [edge: ...]` lines give the edges.
- `check` finds cycles, isolated nodes and dangling edges in one file or a folder of files, and exits 1 when it finds one. A loop through a relation that the config classes as `flow` is allowed.
- `ancestors`, `descendants`, `chain`, `cycles`, `edges` and `refs` query the graph.
- `lint` warns about near misses, such as a misspelled type.
- `export` writes Mermaid or JSON. `--schema` describes the command line as JSON.
- It needs Python 3.10 or later and `markdown-it-py`. It also runs as a single file, `standalone/prosedag_cli.py`.

### What may change

Before version 1.0 of the tool, a minor version may change the command line, the JSON output and the Python API. This changelog says so when it does.

The language has its own version: the specification calls itself 1.0. This changelog lists a change of the language under a heading of its own.

### Known limits

- A declaration after a clause label, such as `(a)`, or in a table cell declares no node, and `lint` says nothing. A citation that follows it can give its edge to the node above ([#155](https://github.com/prosedag/prosedag/issues/155)).
- Two nodes may declare the same alias. Nothing says so until something cites the alias ([#157](https://github.com/prosedag/prosedag/issues/157)).
- A node ID keeps only the letters `a` to `z` and the digits of a topic, in lower case. `Café Crème` becomes `caf-cr-me`. A topic with none of these gets a hash. Two topics that differ only in other characters get the same ID, and `check` rejects them.
- No measurement yet shows how much the graph helps an agent or a reader.
