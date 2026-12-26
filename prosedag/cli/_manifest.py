"""Machine-readable CLI contract for prosedag.

prosedag --schema                 full manifest as JSON
prosedag --schema <command>       single command contract
python3 -m prosedag.cli.query --schema <command>   same via module path

Command names, flags and defaults must match cli.query._build_parser()
(tests/meta/test_manifest_drift.py).
"""

from typing import Any

# The version of the tool, which --version prints. pyproject.toml, the skill, the
# README install line and CHANGELOG.md state it too (tests/meta/test_packaging.py).
VERSION = "0.4.2"

_FINDING = (
    "Each finding: {code, category, message, ...detail}. category names the "
    "key that also lists it. Every finding has 'file' and 'line', the place to "
    "fix it, each null when it is not certain: a cycle, where its first edge is "
    "written; an isolated node, its declaration; an orphan or dangling edge, "
    "where it is first written; a dangling citation, its first site; an ambiguous "
    "alias, its first citation (order of the files, then line); a provenance "
    "finding, the citation. A dangling_edges finding with no line has no file. A "
    "cycle and an ambiguous alias also have 'locations', a list of [file, line]: "
    "one per edge of 'cycle' (a containment edge: the child's declaration), or one "
    "per entry of 'candidates' (its declaration)."
)

# ancestors and descendants take the same options and write the same JSON.
_RELATED_FLAGS = {
    "--depth": {
        "type": "integer",
        "default": None,
        "description": (
            "Stop after this many steps, at least 1. With --relation, only the steps "
            "over those relations count."
        ),
    },
    "--relation": {
        "type": "string",
        "default": None,
        "description": "Follow only edges with this relation. Repeatable.",
    },
    "--json": {
        "type": "boolean",
        "default": False,
        "description": "One object with each node's distance and the edge that reached it.",
    },
}


def _related_json(direction: str) -> dict:
    """The --json shape of ancestors and descendants."""
    return {
        "node": "string: the canonical ID of <node_id>",
        "direction": f"'{direction}'",
        "depth": "int, or null without --depth",
        "relations": "sorted list of the --relation names, or null without --relation",
        "total": "int",
        "nodes": (
            "[{id, type, topic, file, line, distance, via: {source, target, relation}}], "
            "sorted by distance, then id. distance is the number of edges on a shortest "
            "path. via is the last edge of such a path, the smallest by source, target "
            "and relation when there are several; source and target are as in the graph. "
            "type, topic, file and line are null when the parser records none, as for a "
            "node that is not declared."
        ),
    }


COMMANDS: list[dict[str, Any]] = [
    {
        "name": "check",
        "description": (
            "Audit: node and edge counts, cycles, isolated nodes, orphan edges, "
            "ambiguous alias citations, dangling edges, provenance mismatches; "
            "in a workspace (more than one file) also dangling citations; with "
            "--strict-qualifiers also unknown qualifiers; with "
            "--strict-metadata also unknown metadata keys and invalid metadata values. Exit 0 when every "
            "category passes, 1 when any fails. When no node is declared, a "
            "warning goes to stderr and the exit code is unchanged. "
            "Use --json for machine-readable output, or --format sarif for code "
            "scanning and editors."
        ),
        "positional_args": [],
        "flags": {
            "--json": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Output as JSON instead of human-readable text; the same as "
                    "--format json. With another --format it is a usage error (exit 2)."
                ),
            },
            "--format": {
                "type": "string",
                "default": None,
                "description": (
                    "text (the default), json or sarif. sarif writes SARIF 2.1.0 with "
                    "one result for each entry of the JSON 'findings', and also for a "
                    "fatal E_DUPLICATE_NODE_ID or E_NESTING_LIMIT (exit 1, the error "
                    "still on stderr). Files are URIs relative to the current "
                    "directory, so run it from the root of the repository; a file "
                    "outside of it is an absolute 'file:' URI. Exit codes do not change."
                ),
            },
            "--strict-qualifiers": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Fail (E_UNKNOWN_QUALIFIER, exit 1) when a node uses a qualifier "
                    "not configured for its type (S12 [qualifier-policy]). A --parser "
                    "other than the default is an error (exit 1)."
                ),
            },
            "--strict-metadata": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Fail (E_UNKNOWN_METADATA_KEY or E_INVALID_METADATA_VALUE, exit 1) "
                    "when a node's metadata breaks the config's 'metadata' schema "
                    "(S19 [metadata-policy]). Without it check does not test metadata. "
                    "A --parser other than the default is an error (exit 1)."
                ),
            },
        },
        "output": {
            "default": (
                "=== Audit (N nodes, N edges) ===  (or 'Workspace Audit (N files, ...)')\\n"
                "Cycles: [PASS] 0; for one E_CYCLE finding, [FAIL] <cycle edges>; for "
                "several, [FAIL] N, then one 'a -> b -> a' line each\\n"
                "Flow cycles: [INFO] N, then one 'a -> b -> a' line each (only when the "
                "flow subgraph has a cycle; information, never a failure)\\n"
                "Orphans: [PASS/FAIL] + IDs\\n"
                "Citations: [INFO] N sites, M resolved (information, never a failure)\\n"
                "Files without nodes: [INFO] N, then one path a line, at most 10, then "
                "'... and N more (--json lists all)' (folder only, when a file declares "
                "no node; information, never a failure)\\n"
                "then, when present: Orphan edges, Ambiguous, Dangling edges, "
                "Dangling refs, Provenance, Qualifiers, Metadata"
            ),
            "sarif": (
                "With --format sarif: one SARIF 2.1.0 run. Each result has ruleId (the "
                "code), ruleIndex, level (error, warning or note for an E_, W_ or H_ "
                "code), message.text, one location with the file's URI and startLine "
                "(no region without a line, no location without a file) and, for a "
                "cycle or an ambiguous alias, relatedLocations. rules lists the codes "
                "of the results, sorted."
            ),
            "json": {
                "type": "object",
                "properties": {
                    "files": {"type": "integer", "description": "Files parsed."},
                    "nodes": {"type": "integer", "description": "Declared node count."},
                    "edges": {
                        "type": "integer",
                        "description": "Edge count: typed citations, cross-boundary and containment edges.",
                    },
                    "citations": {
                        "type": "object",
                        "description": (
                            "{sites, resolved}: citation sites (typed and untyped, as "
                            "refs lists them) and how many resolve to a declared node. "
                            "Information only: never a finding, never an exit-code "
                            "effect. 'refs --json' lists each site and its node."
                        ),
                    },
                    "files_without_nodes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "The files that declare no node, sorted, spelled as 'file' "
                            "in a finding; [] when there is none. A single document "
                            "without nodes is listed too. A file that has a node can "
                            "still have sections without one. Information only: never a "
                            "finding, never an exit-code effect."
                        ),
                    },
                    "cycles": {
                        "type": ["array", "null"],
                        "description": "null if acyclic; list of [u, v] edge pairs forming a cycle otherwise (the first E_CYCLE finding's cycle).",
                    },
                    "flow_cycles": {
                        "type": "array",
                        "description": (
                            "One witness per cyclic strongly connected component of the "
                            "flow subgraph (relations the config classes 'flow'), each a "
                            "list of [u, v] edge pairs; [] when none. Information only: "
                            "never a finding, never an exit-code effect."
                        ),
                    },
                    "orphans": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Isolated declared nodes: in-degree 0 and out-degree 0.",
                    },
                    "dangling_refs": {
                        "type": "object",
                        "description": (
                            "Citation target -> [[line, source], ...] for targets that "
                            "name no declared node. A failure only in a workspace."
                        ),
                    },
                    "dangling_edges": {
                        "type": "array",
                        "description": "[source, target, relation] with a declared source and an unresolved target.",
                    },
                    "provenance_mismatches": {
                        "type": "array",
                        "description": "[node_id, cited_file, actual_file, location] for file-qualified targets in the wrong file, or in a file that is not compiled.",
                    },
                    "orphan_edges": {
                        "type": "array",
                        "description": "[source, target, relation] for edges with no declared source node (EC1 [root-level-citation]).",
                    },
                    "ambiguous_targets": {
                        "type": "object",
                        "description": "Cited alias -> sorted IDs of the nodes that all declare it. Bound to none of them.",
                    },
                    "unknown_qualifiers": {
                        "type": "array",
                        "description": "[file, line, message]; empty unless --strict-qualifiers.",
                    },
                    "unknown_metadata_keys": {
                        "type": "array",
                        "description": "[file, line, message]; empty unless --strict-metadata.",
                    },
                    "invalid_metadata_values": {
                        "type": "array",
                        "description": "[file, line, message]; empty unless --strict-metadata.",
                    },
                    "findings": {
                        "type": "array",
                        "description": (
                            "One entry per failure, with one stable code: "
                            "E_CYCLE (cycles; one per strongly connected component "
                            "with a cycle, self-loops included; detail 'cycle': the "
                            "[u, v] edge pairs), "
                            "E_ORPHAN_NODE (orphans; one per isolated node, detail "
                            "'node'), E_ORPHAN_EDGE (orphan_edges), E_AMBIGUOUS_TARGET "
                            "(ambiguous_targets), E_TARGET_NOT_FOUND / "
                            "E_TARGET_NOT_FOUND_IN_FILE / E_FILE_NOT_FOUND "
                            "(dangling_edges, dangling_refs; for a file-qualified "
                            "target, E_FILE_NOT_FOUND when no compiled file matches "
                            "the qualifier, else _IN_FILE), E_PROVENANCE_MISMATCH "
                            "(provenance_mismatches; E_FILE_NOT_FOUND when no "
                            "compiled file matches the qualifier), E_UNKNOWN_QUALIFIER "
                            "(unknown_qualifiers), E_UNKNOWN_METADATA_KEY "
                            "(unknown_metadata_keys), E_INVALID_METADATA_VALUE "
                            "(invalid_metadata_values). Order: the cycles, isolated nodes "
                            "sorted by ID, then orphan_edges, dangling_edges, "
                            "dangling_refs, ambiguous_targets, provenance_mismatches, "
                            "unknown_qualifiers, unknown_metadata_keys, "
                            "invalid_metadata_values. " + _FINDING + " An "
                            "E_TARGET_NOT_FOUND or E_TARGET_NOT_FOUND_IN_FILE finding "
                            "has 'suggestion' only when one declared name is clearly "
                            "the closest: the target to write instead. It is a hint."
                        ),
                    },
                },
            },
        },
        "examples": [
            "prosedag doc.md check",
            "prosedag doc.md check --json",
            "prosedag docs/ check --strict-qualifiers",
            "prosedag docs/ check --strict-metadata",
        ],
    },
    {
        "name": "cycles",
        "description": (
            "Acyclicity test of the causal subgraph only. Verdict line. Exit 0 if "
            "acyclic, 1 if a causal cycle exists. Flow cycles (relations the config "
            "classes 'flow') are listed after the verdict and never fail. When no "
            "node is declared, a warning goes to stderr and the exit code is "
            "unchanged."
        ),
        "positional_args": [],
        "flags": {},
        "output": {
            "default": (
                "'DAG: yes (0 cycles)', or the same cycles as check, one per E_CYCLE "
                "finding: for one, 'DAG: NO — <cycle edges>'; for several, 'DAG: NO — <n> "
                "cycles', then one 'a -> b -> a' line each; then, when there are flow "
                "cycles, 'Flow cycles (allowed): <n>' and one 'a -> b -> a' line each"
            ),
        },
        "examples": ["prosedag doc.md cycles"],
    },
    {
        "name": "chain",
        "description": (
            "Longest path through the causal subgraph (flow edges ignored) in "
            "topological order. Among equally long paths, the one whose sequence "
            "of node IDs is lexicographically smallest. Empty when it is cyclic."
        ),
        "positional_args": [],
        "flags": {},
        "output": {
            "default": "Numbered list of nodes in path order with type and topic.",
        },
        "examples": ["prosedag doc.md chain"],
    },
    {
        "name": "edges",
        "description": (
            "All directed edges in the graph, targets canonicalised. "
            "Fastest diagnostic for missing or misattached nodes."
        ),
        "positional_args": [],
        "flags": {},
        "output": {
            "default": "Table: source --(<relation>)--> target",
        },
        "examples": ["prosedag doc.md edges"],
    },
    {
        "name": "refs",
        "description": (
            "Citation index: every [ref: target] reference and [-> target] citation, typed or untyped, with "
            "its source node and line, and the declared node its target resolves "
            "to, through the resolver check uses: a canonical ID (@type:slug, "
            "derived from the label, so no declaration line shows it), an "
            "alias, a file.md#@id target, or a bare ID declared in another file "
            "of the workspace. Use it to confirm that a citation resolves; check "
            "is authoritative on resolution. Cross-boundary blocks "
            "('> [edge: rel] -> target') are not citations: see edges."
        ),
        "positional_args": [],
        "flags": {
            "--json": {
                "type": "boolean",
                "default": False,
                "description": "One entry per citation site, with the node its target resolves to.",
            },
        },
        "output": {
            "default": (
                "target  (N citations)\\n    line L  <- source_node_id; targets "
                "keyed by the node they resolve to, at most three sites each; a "
                "target that resolves to no declared node keeps its written form "
                "and ends in '[unresolved]'; a row of a declared node ends in "
                "'[N unresolved]' when N of its sites name the wrong file or a "
                "file not compiled (refs --json gives those sites resolved null)"
            ),
            "json": {
                "type": "object",
                "properties": {
                    "sites": {"type": "integer", "description": "Citation sites."},
                    "resolved": {
                        "type": "integer",
                        "description": "Sites whose target resolves to a declared node.",
                    },
                    "citations": {
                        "type": "array",
                        "description": (
                            "One entry per site, ordered by file, line, source and "
                            "target: {file, line, source, target, resolved, declared}. "
                            "file: the file the citation is written in (null when the "
                            "parser records none); source: the citing node, or "
                            "'<file>:root' before the first declaration; target: as "
                            "written; resolved: the declared node's canonical ID, or "
                            "null when the target is unknown, an alias that more than "
                            "one node declares, or file-qualified with the wrong file "
                            "(check gives the reason); a non-null resolved means the "
                            "target exists, not that check accepts the citation (a "
                            "typed citation before the first declaration still has no "
                            "source node); declared: {file, line, type, "
                            "topic} of that node's declaration, or null."
                        ),
                    },
                },
            },
        },
        "examples": ["prosedag doc.md refs", "prosedag docs/ refs --json"],
    },
    {
        "name": "search",
        "description": (
            "Find nodes by words: BM25 over each node's ID, aliases, topic and lead "
            "sentence. A node whose ID or alias is the query (with or without '@'; a "
            "file.md#@id target too), written in the same case, comes first, then by "
            "score, ties by ID. One of the words is enough for a match. Words are "
            "compared without case, after NFKC, and split at everything that is no "
            "letter or digit; accents count. Han, Hiragana, Katakana, Thai, Lao, Khmer, "
            "Myanmar and Hangul text is also matched by pairs of characters. No "
            "stemming. Exit 0 with or without a match."
        ),
        "positional_args": [
            {
                "name": "query",
                "type": "string",
                "required": True,
                "description": (
                    "The words, quoted as one argument. A query without a letter or "
                    "digit is a usage error (exit 2)."
                ),
            },
        ],
        "flags": {
            "--type": {
                "type": "string",
                "default": None,
                "description": "Only nodes of this type (compared without case). Scores do not change.",
            },
            "--limit": {
                "type": "integer",
                "default": 10,
                "description": "Most hits to print, at least 1.",
            },
            "--json": {
                "type": "boolean",
                "default": False,
                "description": "One object with the hits and their scores.",
            },
        },
        "output": {
            "default": (
                "One line per hit, the parts two spaces apart: id  [alias, ...]  "
                "file:line  lead sentence. A part with no value is left out. "
                "'No match.' when there is none."
            ),
            "json": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The query as given."},
                    "total": {
                        "type": "integer",
                        "description": "Matching nodes, before --limit.",
                    },
                    "hits": {
                        "type": "array",
                        "description": (
                            "{id, type, topic, aliases, file, line, lead_sentence, score}, "
                            "best first. A value the parser does not record is null "
                            "(aliases: []). score is rounded to six digits and compares "
                            "hits of one query only."
                        ),
                    },
                },
            },
        },
        "examples": [
            'prosedag docs/ search "rate limit"',
            'prosedag docs/ search "rate limit" --type Constraint --limit 3 --json',
        ],
    },
    {
        "name": "show",
        "description": (
            "One node: its fields, its text, its direct edges and the citations of it. "
            "The text is the source lines that belong to the node under the scope "
            "rules, those of the blocks that its text digest reads (S15 [data-model]); "
            "a nested node's lines are not repeated, its ID is listed. "
            "Exit 1 if <node_id> does not resolve to a declared node."
        ),
        "positional_args": [
            {
                "name": "node_id",
                "type": "string",
                "required": True,
                "description": (
                    "Canonical ID, alias or file-qualified target "
                    "(file.md#@id), resolved like a citation target."
                ),
            },
        ],
        "flags": {
            "--json": {
                "type": "boolean",
                "default": False,
                "description": "One object: the node, its text, edges and citations.",
            },
        },
        "output": {
            "default": (
                "One line per fact, then each source line of the node with its line "
                "number, the children, the edges in and out with where each is "
                "written, and the citations; a section with nothing in it is left out."
            ),
            "json": {
                "node": "{id, type, topic, qualifier, aliases, metadata, file, line}",
                "text": (
                    "list of {start, end, text}: line numbers from 1, both included, "
                    "and the lines joined with line feeds; null with a --parser other "
                    "than the default, which records no text"
                ),
                "children": "IDs of the direct children, in document order",
                "edges_in": (
                    "list of {relation, node: {id, type, topic, file, line}, file, "
                    "line}, by the other node's ID, then relation: node is the source; "
                    "type is null when no such node is declared; file and line are "
                    "where the edge is first written, null for a containment edge"
                ),
                "edges_out": "as edges_in; node is the target",
                "cited_by": (
                    "the entries of refs --json whose 'resolved' is this node; a "
                    "typed citation is also an edge in edges_in"
                ),
            },
        },
        "examples": [
            "prosedag doc.md show @claim:central-thesis",
            "prosedag docs/ show @SLA --json",
        ],
    },
    {
        "name": "ancestors",
        "description": (
            "All nodes that reach <node_id> upstream (BFS on incoming edges). "
            "Without options the list holds <node_id> itself when it lies on a cycle; "
            "with --depth, --relation or --json it does not. "
            "Exit 1 if <node_id> does not resolve to a declared node, or if a --relation "
            "name is the relation of no edge."
        ),
        "positional_args": [
            {
                "name": "node_id",
                "type": "string",
                "required": True,
                "description": (
                    "Canonical ID, alias or file-qualified target "
                    "(file.md#@id), resolved like a citation target."
                ),
            },
        ],
        "flags": _RELATED_FLAGS,
        "output": {
            "default": "Sorted list of ancestor node IDs, or 'none'.",
            "json": _related_json("ancestors"),
        },
        "examples": [
            "prosedag doc.md ancestors @argument:source-orthogonality",
            "prosedag docs/ ancestors @argument:source-orthogonality --depth 2 --relation supports --json",
        ],
    },
    {
        "name": "descendants",
        "description": (
            "All nodes reachable downstream from <node_id> (BFS on outgoing edges). "
            "Without options the list holds <node_id> itself when it lies on a cycle; "
            "with --depth, --relation or --json it does not. "
            "Exit 1 if <node_id> does not resolve to a declared node, or if a --relation "
            "name is the relation of no edge."
        ),
        "positional_args": [
            {
                "name": "node_id",
                "type": "string",
                "required": True,
                "description": (
                    "Canonical ID, alias or file-qualified target "
                    "(file.md#@id), resolved like a citation target."
                ),
            },
        ],
        "flags": _RELATED_FLAGS,
        "output": {
            "default": "Sorted list of descendant node IDs, or 'none'.",
            "json": _related_json("descendants"),
        },
        "examples": [
            "prosedag doc.md descendants @claim:central-thesis",
            "prosedag docs/ descendants @claim:central-thesis --depth 2 --relation supports --json",
        ],
    },
    {
        "name": "export",
        "description": (
            "Serialise the graph in a named format. "
            "Built-ins: json, mermaid, and markdown, which writes the documents "
            "themselves without their proseDAG syntax. "
            "Third-party: entry-point name or 'pkg.module:fn'. "
            "--format markdown removes type, qualifier and alias tags, typed, untyped "
            "and [ref: ] citations, and '> [edge: ]' and '> [meta: ]' lines, as the "
            "default parser reads them; what it does not read (code, HTML comments, a "
            "malformed header or citation) stays. It never writes to an input, and every "
            "character outside what it removes stays, line endings included. A file is "
            "written to stdout; a folder needs --out-dir (else exit 2). It takes the "
            "default --parser only. It exits 1, with nothing written, when an output "
            "would be an input, lies inside the input folder or exists already, when "
            "removing the syntax would lose other text or change how the Markdown "
            "left is read, or when "
            "the result, parsed again, would still hold a node, edge, ref or metadata "
            "line; the message names the source line. A write error on a later file "
            "leaves the files written before it. "
            "Exit 1 on an unknown format, "
            "a formatter that cannot be loaded, a third-party formatter that raises an "
            "exception, or a mermaid label or relation whose str() raises."
        ),
        "positional_args": [],
        "flags": {
            "--format": {
                "type": "string",
                "default": "mermaid",
                "description": (
                    "Output format. Built-ins: json, mermaid, markdown. Or 'pkg.module:fn'."
                ),
            },
            "--headers": {
                "type": "string",
                "default": None,
                "description": (
                    "--format markdown only (else exit 2). keep, the default: a header "
                    "becomes a bold label with its topic and colon, '**Use Postgres:**'. "
                    "drop: the whole header goes; a label stays where the text after it "
                    "would otherwise become a list, quote, heading, table or other block."
                ),
            },
            "--out-dir": {
                "type": "string",
                "default": None,
                "description": (
                    "--format markdown only (else exit 2). Write one file per input "
                    "under this folder, at the input's path relative to the input "
                    "folder. There is no overwrite option. An empty name is exit 2."
                ),
            },
        },
        "output": {
            "json": (
                "GraphIR serialised as JSON (nodes, edges, attrs: each node's type, "
                "topic, ... and metadata, the F7 key -> value strings with sorted keys, and "
                "text_digest, a digest of its text or null, refs, "
                "cross_edges: the edges written as cross-boundary blocks, "
                "relation_classes: relation -> 'causal' or 'flow', keys sorted, "
                "edge_sites: [source, target, relation, line] for each written edge, "
                "repeats kept, none for a containment edge)."
            ),
            "mermaid": (
                "Mermaid graph TD block (fenced code block). A flow edge is drawn "
                "dashed (A -. \"rel\" .-> B)."
            ),
            "markdown": "The document without its proseDAG syntax; with --out-dir, files.",
            "custom": "Return value of the named formatter function.",
        },
        "examples": [
            "prosedag doc.md export --format json",
            "prosedag doc.md export --format mermaid",
            "prosedag doc.md export --format markdown",
            "prosedag ./docs export --format markdown --out-dir ./clean",
            "prosedag doc.md export --format 'my_pkg.d2:format_d2'",
        ],
    },
    {
        "name": "diff",
        "description": (
            "What changed in the graph between two versions, and which nodes have a "
            "path to it. Called as 'prosedag diff OLD NEW', with no <document> before "
            "it (write ./diff for a document named diff). OLD and NEW are two files "
            "or two directories. Compared are each node's type, qualifier, topic, "
            "aliases, parent, file, metadata and text, and the edges. The text is "
            "compared by a digest and is never shown; citations, [edge:] and [meta:] "
            "lines, HTML comments and line wraps are no change of text. Text "
            "outside every node that OLD does not have is listed apart, in "
            "text_outside_nodes. A [ref:] or untyped citation is no edge, so adding or "
            "removing one is not reported; it only counts for who cited a removed "
            "or renamed node, and check finds the broken ones. "
            "Files are compared by their path from OLD and from NEW; two "
            "single files are one document, whatever their names; lines, spaces and "
            "line wraps are no change. Renamed: a removed and an added node that "
            "share a name (an alias, or the old ID kept as an alias), or else have "
            "the same type, parent and edges (at least one edge); a pair must be "
            "unique. It is no gate: exit 0 when both versions compile, changed or not; "
            "exit 1 on an error, which names OLD or NEW; exit 2 on a usage error."
        ),
        "positional_args": [
            {
                "name": "old",
                "type": "string",
                "required": True,
                "description": "The earlier document or directory.",
            },
            {
                "name": "new",
                "type": "string",
                "required": True,
                "description": "The later document or directory.",
            },
        ],
        "flags": {
            "--config": {
                "type": "string",
                "default": None,
                "description": "The global --config, written after diff. One config reads both.",
            },
            "--parser": {
                "type": "string",
                "default": None,
                "description": "The global --parser, written after diff.",
            },
            "--json": {
                "type": "boolean",
                "default": False,
                "description": "One object with every list of the report.",
            },
        },
        "output": {
            "default": (
                "'No changes.', or a section for each non-empty list of the JSON, in "
                "its order; the nodes that cited a removed or renamed node are under "
                "that node. An entry of text_outside_nodes is its file, its line "
                "and the text of that line, cut short; with such an entry there is no 'No changes.'."
            ),
            "json": {
                "type": "object",
                "properties": {
                    "old": {"type": "string", "description": "OLD as given."},
                    "new": {"type": "string", "description": "NEW as given."},
                    "changed": {
                        "type": "boolean",
                        "description": (
                            "Whether the graph or the text of a node changed; "
                            "text_outside_nodes does not count."
                        ),
                    },
                    "nodes_removed": {
                        "type": "array",
                        "description": (
                            "A node {id, type, topic, file, line} of OLD (a value the "
                            "parser does not record is null) with cited_by: who cited "
                            "it in OLD (a citation or a written edge), and every source "
                            "in NEW that cites its ID or an alias where that names no "
                            "node. Each is a node with status ('both': in both "
                            "versions; 'old': only in OLD, with the values of OLD; "
                            "'new': only in NEW), still_cites: the ID and aliases of the "
                            "cited node that it cites in NEW where they name no node, "
                            "and cites_not_found: true when it cites anything in NEW "
                            "that names no node. A citation outside every node has the "
                            "id '<file>:root'."
                        ),
                    },
                    "nodes_added": {"type": "array", "description": "Nodes of NEW."},
                    "nodes_renamed": {
                        "type": "array",
                        "description": (
                            "{old, new, matched_by, cited_by}: two nodes, 'name' or "
                            "'edges', and cited_by as for a removed node."
                        ),
                    },
                    "nodes_changed": {
                        "type": "array",
                        "description": (
                            "A node of NEW, renamed ones included, with changes: "
                            "[{field, old, new}], field one of type, qualifier, topic, "
                            "aliases, parent, file, metadata, text, in this order. The "
                            "entry of text is {field: 'text'}, with no old and new."
                        ),
                    },
                    "edges_added": {
                        "type": "array",
                        "description": (
                            "{source, target, relation, target_found}; target_found is "
                            "false when NEW declares no such node. A renamed node has its new ID "
                            "in all three edge lists, so its rename alone adds and "
                            "removes no edge."
                        ),
                    },
                    "edges_removed": {
                        "type": "array",
                        "description": "{source, target, relation}, as for edges_added.",
                    },
                    "edges_relation_changed": {
                        "type": "array",
                        "description": "{source, target, old_relation, new_relation, target_found}.",
                    },
                    "dependents": {
                        "type": "array",
                        "description": (
                            "{node, graph, direct, indirect}: the nodes with a path to a "
                            "removed node in OLD (graph 'old') or a changed node in NEW "
                            "('new'), as for ancestors but over causal edges only. A "
                            "path says nothing about which of the two depends on the "
                            "other: that is the meaning of the relation. direct: nodes "
                            "with relations, the relations of their edges to node. "
                            "indirect: nodes with distance and via {source, target, "
                            "relation}; each is listed once, under the nearest removed "
                            "or changed node of that graph (ties by ID), and such a "
                            "node is not listed as indirect itself. Use ancestors for "
                            "all of one node."
                        ),
                    },
                    "dependents_over_flow": {
                        "type": "array",
                        "description": (
                            "Nodes with graph ('old' or 'new'), as for dependents, that "
                            "have a path to a removed or changed node of that graph, but "
                            "none over causal edges only, so dependents leaves them out. "
                            "Use ancestors of the removed or changed node for the paths."
                        ),
                    },
                    "new_cycles": {
                        "type": "array",
                        "description": (
                            "Cycles of causal edges that take a step OLD did not have, "
                            "as [source, target] pairs; one per group of nodes that "
                            "reach each other."
                        ),
                    },
                    "detached": {
                        "type": "array",
                        "description": "Nodes of NEW that have no edge and had one in OLD.",
                    },
                    "text_changed_edges_not": {
                        "type": "array",
                        "description": (
                            "Nodes of NEW, renamed ones included, whose text changed "
                            "and that are no end of an edge in edges_added, "
                            "edges_removed or edges_relation_changed: their edges may "
                            "be out of date."
                        ),
                    },
                    "text_not_compared": {
                        "type": "object",
                        "description": (
                            "{count, nodes}: the IDs in NEW of the nodes in both "
                            "versions whose text was not compared, since the parser "
                            "records no digest in one of them or both, or digests of "
                            "two schemes. It is no difference: changed stays false."
                        ),
                    },
                    "text_outside_nodes": {
                        "type": ["array", "null"],
                        "description": (
                            "{file, line, heading, blocks, text}: the text outside every "
                            "node in NEW that OLD does not have, new or reworded. OLD has "
                            "a block when it holds it anywhere, in a node or not, so "
                            "moved or rewrapped text is not listed, and removed text "
                            "never is. One entry for each run of such blocks under one "
                            "heading of one file: line and text are of the first line "
                            "that counts in its first block (text is that source line), heading "
                            "is null where there is no heading text, blocks is how many. "
                            "A block is a paragraph, table or HTML block. Front "
                            "matter, headings, code blocks, HTML comments, [edge:] and "
                            "[meta:] lines and link definitions do not count. null with a "
                            "--parser other than the default, which records none."
                        ),
                    },
                },
            },
        },
        "examples": [
            "prosedag diff old.md new.md",
            "prosedag diff old/ new/ --json",
        ],
    },
    {
        "name": "mcp",
        "description": (
            "Serve the graph queries to an agent over the Model Context Protocol, on "
            "stdin and stdout: tools check, search, show, ancestors, descendants, refs and "
            "export (json or mermaid). Called as 'prosedag mcp ROOT', with no "
            "<document> before it (write ./mcp for a document named mcp). The server "
            "only reads, and reads no document outside ROOT. It needs Python 3.11 or "
            "later and the 'mcp' extra, and is not in the standalone script: without "
            "them, or with a ROOT that is no folder, or with a bad --config, exit 1 "
            "with one line on stderr. --parser is a usage error (exit 2)."
        ),
        "positional_args": [
            {
                "name": "root",
                "type": "string",
                "required": True,
                "description": "The folder that the server reads.",
            },
        ],
        "flags": {
            "--config": {
                "type": "string",
                "default": None,
                "description": (
                    "The global --config, written after mcp. It may lie outside ROOT."
                ),
            },
        },
        "output": {
            "default": (
                "Protocol messages on stdout. Each tool answers with one JSON object: "
                "'result' is the JSON of the command with --json."
            ),
        },
        "examples": [
            "prosedag mcp docs/",
            "prosedag mcp . --config graph_config.json",
        ],
    },
    {
        "name": "lint",
        "description": (
            "Advisory near-miss scanner for the default grammar. A --parser other "
            "than the default is an error (exit 1). "
            "Codes: W_SUSPECTED_TYPO (type within edit distance 2 of a configured "
            "type that a header can declare), W_MISSING_COLON (declaration without terminal colon, also with one "
            "of '.,;!?' or a fullwidth colon or semicolon in its place, '(A).'), "
            "W_MALFORMED_HEADER (configured type and terminal colon, but the space "
            "before the topic is missing, 'Claim(A):', or the topic "
            "has unbalanced parentheses, is blank or is more than one parenthesised "
            "group, '(a) (b)', or an alias tag breaks the alias grammar, '[@REQ#3]', "
            "or what follows the topic is no run of alias tags ('[@a[b]]', '(A)[@a]', "
            "'[@a] x'), or a link reference definition makes the qualifier or an '@' tag "
            "a link, '[Q]: url', so no node is declared; without the colon, a topic of "
            "several groups is prose), "
            "W_UNSPACED_ARROW ('[->@x]' in a closed bracket that holds a valid target), "
            "W_MALFORMED_CITATION (a list item of a "
            "citation that is not a target, 'junk' in '[-> @a, junk]', which the "
            "parser drops, or a clause that holds only a relation, '(refutes)' in "
            "'[-> @a (supports); (refutes)]'; only in a bracket that holds a valid target; "
            "or an unclosed citation, an arrow that no ']' closes with a valid target "
            "after it, '[-> @a' in '[-> @a and [-> @b (supports)]', which gives no edge; "
            "the same for '[ref:' ('[ref: @a'), which gives no ref; or a malformed "
            "reference citation, a '[ref:' bracket with a valid target and a relation or "
            "a ';' anywhere in it, '[ref: @a (supports)]', which gives no ref and no edge), "
            "W_UNQUOTED_PATH_WITH_SPACES (F6 [cross-boundary-edge] "
            "path with whitespace), W_MALFORMED_EDGE (a line that gives no F6 "
            "[cross-boundary-edge] edge, a citation on it still gives its edge: in a "
            "paragraph whose nearest enclosing container is a blockquote, an '[edge:' "
            "line that is not a valid F6 [cross-boundary-edge] edge, an '[edge:' lazy "
            "continuation line, with fewer '>' than its blockquote depth, and every "
            "other non-blank line "
            "beside a valid edge line that does not start with '[meta:' and is not part of "
            "the header of the declaration that opens the paragraph; elsewhere any "
            "'[edge:' line, including one in a heading or a list item inside a blockquote), "
            "W_MALFORMED_METADATA (a line that starts with '[meta:' and gives no "
            "metadata: in a blockquote paragraph a line that is not a valid F7 "
            "[metadata-line] line, a lazy one, a valid one with no node, and, beside a valid F7 "
            "line and no valid edge line, every other line that is not an '[edge:' line "
            "nor part of the header of the declaration that opens the paragraph; "
            "elsewhere any '[meta:' line), W_DUPLICATE_METADATA_KEY (a valid F7 line "
            "whose node already has its key), W_UNKNOWN_METADATA_KEY and "
            "W_INVALID_METADATA_VALUE (a key or value the config's 'metadata' schema "
            "rejects), "
            "W_UNKNOWN_QUALIFIER "
            "(qualifier not configured for its type), W_UNKNOWN_RELATION (typed "
            "citation or F6 [cross-boundary-edge] relation that is neither in the "
            "config 'relations' nor a containment_defaults relation; not checked when "
            "a config omits 'relations'), W_EMPHASIS_HEADER (a declaration header "
            "in emphasis instead of Strong, with a configured type and a terminal "
            "colon: single asterisks, single underscores or emphasis around Strong; "
            "it declares no node), "
            "W_DUPLICATE_ALIAS (a declaration has an alias that an earlier declaration "
            "of another node has; on a directory it compares all the .md files, and "
            "on one file of a workspace it cannot see the others), "
            "W_HEADER_NOT_FIRST (a declaration header that stands after only a label "
            "on its line, such as '(a)', '4.2' or a task box, or right after the '|' of "
            "a table cell, or after only a label in a cell of a GFM table; it declares "
            "no node), "
            "W_CONTINUATION_HEADER (a declaration-shaped or heading-shaped line that "
            "continues a paragraph: indented, soft-wrapped or lazy, or after an alert "
            "marker in the same blockquote paragraph; it declares no node and opens no "
            "heading), W_MISALIGNED_INDENT (a line that starts a block indented between "
            "the marker and the content of the list item above it, or past the marker "
            "of an empty item, so the block is not in that item; columns from the line "
            "start, tab stops every 4, counted in the item's innermost blockquote), "
            "W_INDENTED_CODE_HEADER (a declaration, a heading, a typed citation, or an "
            "F6 [cross-boundary-edge] or F7 [metadata-line] line in an indented code "
            "block, which gives nothing; the one check that reads code, and fenced "
            "code is never read; like the two before it, an indentation guard that "
            "changes no graph), "
            "W_SETEXT_DECLARATION (a typed heading whose setext underline (a run of "
            "'-' or '=') is under its declaration paragraph: the paragraph became a "
            "heading, and a '-' underline is no thematic break; it changes no graph), "
            "W_SETEXT_HEADING (an untyped heading whose setext underline (a run of "
            "'-' or '=') ends the scope of at least one node: outside a list it closes "
            "an open lead or the section of a typed heading of its level or deeper, in "
            "a list item it hides the lead or list item that encloses it until the item "
            "closes; it changes no graph), "
            "H_UNTYPED_ARROW (a hint, not a warning: an arrow "
            "citation with a target in a clause with no relation, '[-> @a, @b]' or "
            "'[-> @a (supports); @b]', with no dropped list item and no relation-only "
            "clause; its message gives the replacement, '[ref: @a, @b]' or "
            "'[-> @a (supports)] [ref: @b]'; printed on every run, never counted by "
            "--strict-lint), E_FILE_NOT_FOUND (input file "
            "missing; always exit 1), E_NESTING_LIMIT (content nested 100 or more "
            "levels deep, a list item counting 2 and a blockquote 1: the parser does "
            "not read it, so graph commands reject the document; reported once per "
            "document, at the first skipped line; always exit 1). Exit 1 on an error: "
            "E_FILE_NOT_FOUND, E_NESTING_LIMIT, or an "
            "'Error:' line (among others a path or directory that cannot be read, a "
            "found path that is not a regular file, a file that is not UTF-8 text, a "
            "missing or invalid --config, a --parser other than the default); with no "
            "error, exit 0, or 1 with --strict-lint when any warning is reported."
        ),
        "positional_args": [],
        "flags": {
            "--format": {
                "type": "string",
                "default": "text",
                "description": (
                    "text (the default) or sarif. sarif writes SARIF 2.1.0 with one "
                    "result for each finding of the text, a hint as level note; see "
                    "check's --format. Exit codes do not change."
                ),
            },
            "--strict-lint": {
                "type": "boolean",
                "default": False,
                "description": (
                    "Exit 1 if any warning is reported (S5 [compiler-linter-split]). A hint "
                    "(H_ code) is not a warning: a run with only hints exits 0."
                ),
            },
        },
        "output": {
            "default": (
                "One finding per line: 'file:line [CODE] message' for a warning, "
                "'file:line [CODE] hint: message' for a hint (an H_ code). "
                "Final summary: 'N warning(s).' or '0 warnings.' with no finding; "
                "'N warning(s), M hint(s).' when there are hints. N counts E_ findings "
                "too. A missing input path prints only its E_FILE_NOT_FOUND line, "
                "with no summary."
            ),
            "sarif": "With --format sarif: one SARIF 2.1.0 run, as check --format sarif.",
        },
        "examples": [
            "prosedag doc.md lint",
            "prosedag docs/ lint --format sarif",
            "prosedag docs/ lint --strict-lint",
            "prosedag doc.md --config custom.json lint",
        ],
    },
]

GLOBAL_FLAGS: dict[str, dict[str, Any]] = {
    "--config": {
        "type": "string",
        "default": None,
        "description": (
            "Config file path passed to the parser's load_config(). "
            "Defaults to searching for graph_config.json in the working directory. "
            "A path that is not a file is an error (exit 1) for every parser and "
            "command; with the default parser a file that does not parse, whose "
            "top level is not an object, or with a known key of the wrong type is "
            "also an error. It never falls back to the defaults. With the default "
            "parser a config file's unknown key, invalid type or relation name, or "
            "qualifiers or containment parent or child that is no configured type "
            "is one warning on stderr; the exit code does not change."
        ),
    },
    "--parser": {
        "type": "string",
        "default": "prosedag.parsers.markdown_parser",
        "description": (
            "Importable module exporting parse(doc_path, config=None) -> GraphIR. "
            "export --format markdown takes only the default. "
            "lint and check's strict flags accept only the default."
        ),
    },
    "--schema": {
        "type": "boolean",
        "default": False,
        "description": (
            "Print this manifest as JSON and exit. "
            "Optionally pass a command name to get one entry: prosedag --schema check."
        ),
    },
    "--version": {
        "type": "boolean",
        "default": False,
        "description": (
            "Print 'prosedag <version>' and exit 0; no document or command is needed. "
            "It stands before the command."
        ),
    },
}

NOTES = [
    "Bootstrap: 'prosedag --schema' prints this manifest. 'prosedag --schema <command>' prints one entry.",
    "Usage: 'prosedag <document> [--config PATH] [--parser MODULE] <command> [command arguments]'. <document>, a Markdown file or a directory of them, is required except with --schema, --version or --help, and for diff and mcp, which are called as 'prosedag diff OLD NEW' and 'prosedag mcp ROOT'.",
    "Node IDs use the format @type:slug (e.g. @argument:source-orthogonality). Aliases [@ALIAS] and file.md#@id targets resolve to that ID through one workspace-wide resolver.",
    "The 'nodes' field in check --json counts declared nodes only; edge endpoints that resolve to no declared node are not counted.",
    "Exit codes: 0 = success; 1 = a check / cycles failure, lint --strict-lint warnings, or an error (missing input path, a path or directory that cannot be read, a found path that is not a regular file, a file that is not UTF-8 text, a document with content nested 100 or more levels deep, missing or invalid --config, parser import failure, a --parser result that is not a GraphIR, lint with a --parser other than the default, check --strict-qualifiers or --strict-metadata with a --parser other than the default, export --format markdown with another parser, a refused output or a result it cannot make safely, an ancestors or descendants --relation that no edge has, diff of one file and one directory, unknown or unloadable export format, a third-party formatter that raises, a mermaid label or relation that cannot be written, node not found); 2 = usage error (argparse: no command, unknown argument, missing node ID; check --json with a --format other than json; export --format markdown of a folder without --out-dir, or --headers or --out-dir with another format or an empty folder name; or --schema followed by a word when no command name is given); 120 = stdout was closed before all output was written (for example by 'head'); the command's own exit code is lost.",
    "Fatal, exit 1, message prefixed with the code: E_DUPLICATE_NODE_ID (two declarations produce one canonical ID, or an alias equals another node's canonical ID).",
    "Single-file variant: standalone/prosedag_cli.py — same parser and engine, no package install required.",
]
