"""GraphIR — the shared boundary between any parser and the graph engine.

Contract (nodes and edges are required; attrs, refs, cross_edges,
relation_classes, superseded and edge_sites are optional):
    nodes  — set of node identity strings
    edges  — typed directed edges (source, target, relation)
    attrs  — optional per-node data (NodeAttr), keyed by node id; a NodeAttr's
             ``metadata`` maps each key a F7 [metadata-line] line set on the node to its
             string value (S18 [metadata-grammar]), and is exported with sorted keys;
             an attr object without the attribute exports {}. ``text_digest`` is a
             digest of the node's text, or None (S15 [data-model]).
             The keys of attrs are not the node list: a node may have no entry, and
             attrs may have keys that are not in nodes (the default parser also keys
             each alias, and to_json writes those entries). Loop over nodes and look
             each ID up in attrs.
    refs   — optional citation index, parser-specific
    cross_edges — optional: the edges written as F6 [cross-boundary-edge] blocks, also in
                  edges (EC1 [root-level-citation] names a sourceless one "Cross-boundary edge")
    relation_classes — optional: relation → "causal" or "flow" (S17 [causal-acyclicity]),
                  filled by the parser from its config; a relation it does not name is
                  causal, and an IR without it has only causal edges
    superseded — optional: the containment candidates (parent, child, relation) that one
                 file's explicit edges discarded (S9 [supersession]). Another file can make
                 an alias such an edge used ambiguous, so merge() commits a candidate
                 again when no explicit edge still joins the pair, and returns this
                 field empty; merge all files in one call. bind_targets() and the
                 exports drop it
    edge_sites — optional: (source, target, relation, line) as written, one per target of an
                 F5 [typed-citation] citation and per F6 [cross-boundary-edge] line, repeats
                 kept; containment edges have none. The line is a positive int, 1-based,
                 and the file follows from the source, as for refs. merge() joins the
                 lists and bind_targets() binds the ends, keeping repeats. A parser that
                 leaves it empty still works: check then finds a location through refs

Any module that exports:

    def parse(doc_path: str, config=None) -> GraphIR: ...

is a valid parser.  Config loading is the parser's responsibility.

Binding: a parser writes edge and citation targets as written, so
aliases ('@DEC-01') and file qualifiers ('a.md#@id') are unbound in its
output. engine.build() binds every edge endpoint through build_resolver(),
the one workspace-wide resolver, so ``engine.build(parse(path))`` never
creates phantom alias nodes. validate_workspace() reports what fails to bind
and does not modify the IR; bind_targets() returns the bound copy that the
CLI's graph commands read.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Container, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path as _Path
from typing import Any, NamedTuple


@dataclass
class NodeAttr:
    """ProseDAG Node entity (S15 [data-model])."""

    type: str = ""  # semantic type: "Decision", "Claim", "Risk", …
    topic: str = ""
    lead_sentence: str = ""
    qualifier: str | None = None  # e.g., "Formal", "Empirical" — None if absent
    aliases: list[str] = field(default_factory=list)
    parent_id: str | None = None
    children_ids: list[str] = field(default_factory=list)
    line: int = 0
    source_file: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    # F7 [metadata-line] key → value, as written, first value per key (S18 [metadata-grammar])
    metadata: dict[str, str] = field(default_factory=dict)
    # A digest of the node's text, "v1:..." (S15 [data-model]); None when a parser records none
    text_digest: str | None = None


def _attr_json(attr: Any) -> dict[str, Any]:
    """One attr as to_json writes it: its fields, with metadata under sorted keys.

    An attr object that lacks one of the two attributes (a third-party parser's, or
    one built before the field existed) exports an empty metadata or a null
    text_digest and never raises. A value
    asdict cannot deep-copy, such as a generator or dict.keys() in extra, is taken
    as it is, and to_json writes it through _json_default.
    """
    try:
        data = asdict(attr)
    except (AttributeError, TypeError):  # a field is unset, or a value cannot be copied
        data = {f.name: getattr(attr, f.name) for f in fields(attr) if hasattr(attr, f.name)}
    meta = getattr(attr, "metadata", None)
    data["metadata"] = dict(sorted(meta.items())) if isinstance(meta, dict) else {}
    digest = getattr(attr, "text_digest", None)
    data["text_digest"] = digest if isinstance(digest, str) else None
    return data


def _json_default(value: object) -> str:
    """A value JSON cannot write, as to_json writes it: a set or frozenset as its
    items' reprs, sorted, in braces, so the text does not depend on the hash seed
    (P8 [output-determinism]); any other value as its str()."""
    if isinstance(value, (set, frozenset)):
        return "{" + ", ".join(sorted(repr(v) for v in value)) + "}"
    return str(value)


@dataclass
class GraphIR:
    nodes: set[str] = field(default_factory=set)  # identity
    edges: list[tuple[str, str, str]] = field(default_factory=list)  # (u, v, relation)
    attrs: dict[str, NodeAttr] = field(default_factory=dict)  # optional; keys are not the node list
    refs: dict[str, list[tuple[int, str]]] = field(
        default_factory=dict
    )  # target → [(line, src)]
    cross_edges: list[tuple[str, str, str]] = field(
        default_factory=list
    )  # F6 [cross-boundary-edge] subset of edges
    relation_classes: dict[str, str] = field(default_factory=dict)  # relation → causal | flow
    superseded: list[tuple[str, str, str]] = field(
        default_factory=list
    )  # discarded containment candidates (S9 [supersession]), read by merge()
    edge_sites: list[tuple[str, str, str, int]] = field(
        default_factory=list
    )  # (u, v, relation, line) per typed-citation target and F6 [cross-boundary-edge] line

    def to_json(self) -> str:
        # A value JSON cannot write, such as a set or a date in a NodeAttr's
        # free-form extra, is written as text (R6 [error-handling]).
        data: dict[str, Any] = {
            "nodes": sorted(self.nodes),
            "edges": self.edges,
            "attrs": {k: _attr_json(v) for k, v in self.attrs.items()},
            "refs": self.refs,
            "cross_edges": self.cross_edges,
            "relation_classes": dict(sorted(self.relation_classes.items())),
            "edge_sites": self.edge_sites,
        }
        if self.superseded:  # written only when set: a merged or bound IR has none
            data["superseded"] = self.superseded
        return json.dumps(data, indent=2, default=_json_default)

    @classmethod
    def from_json(cls, text: str) -> GraphIR:
        """Read a GraphIR from *text*, the JSON that to_json writes.

        Raises ValueError for text that is not a JSON object, or for missing or malformed
        nodes, edges, cross_edges, superseded, edge_sites or aliases
        (R7 [boundary-validation]). Other values are not checked; a malformed one may
        raise another exception. A --parser graph whose IDs, relations or aliases are of
        another type may not load back.
        """
        d = json.loads(text)
        reason = _json_shape_error(d)
        if reason is not None:
            raise ValueError(f"invalid GraphIR JSON: {reason}")
        # to_json() always writes nodes as a sorted list; an object is read by its keys
        nodes = set(d["nodes"])
        _node_fields = {f for f in NodeAttr.__dataclass_fields__}
        return cls(
            nodes=nodes,
            edges=[tuple(e) for e in d["edges"]],
            attrs={
                k: NodeAttr(**{kk: vv for kk, vv in v.items() if kk in _node_fields})
                for k, v in d.get("attrs", {}).items()
            },
            refs={k: [tuple(p) for p in v] for k, v in d.get("refs", {}).items()},
            cross_edges=[tuple(e) for e in d.get("cross_edges", [])],
            relation_classes=dict(d.get("relation_classes", {})),
            superseded=[tuple(e) for e in d.get("superseded", [])],
            edge_sites=[tuple(s) for s in d.get("edge_sites", [])],
        )


def _edges_shape_error(name: str, edges: object) -> str | None:
    """Why *edges* is not a list of (source, target, relation) edges, or None. An
    edge is a tuple or a list of three items: a str source and target and a
    hashable relation of any type."""
    if not isinstance(edges, (list, tuple)):
        return f"'{name}' is not a list"
    for i, e in enumerate(edges):
        if not (isinstance(e, (tuple, list)) and len(e) == 3):
            return f"'{name}[{i}]' is not a (source, target, relation) tuple"
        if not (isinstance(e[0], str) and isinstance(e[1], str)):
            return f"'{name}[{i}]' has a source or target that is not a str"
        try:
            hash(e[2])
        except TypeError:
            return f"'{name}[{i}]' has a relation that is not hashable"
    return None


def _is_line(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _sites_shape_error(sites: object) -> str | None:
    """Why *sites* is not a list of (source, target, relation, line) edge sites,
    or None."""
    if not isinstance(sites, (list, tuple)):
        return "'edge_sites' is not a list"
    for i, s in enumerate(sites):
        if not (isinstance(s, (tuple, list)) and len(s) == 4):
            return f"'edge_sites[{i}]' is not a (source, target, relation, line) tuple"
        reason = _edges_shape_error("edge_sites", [s[:3]])
        if reason is not None:
            return reason.replace("edge_sites[0]", f"edge_sites[{i}]")
        if not _is_line(s[3]):
            return f"'edge_sites[{i}]' has a line that is not a positive int"
    return None


def _json_shape_error(d: Any) -> str | None:
    """Why *d*, a parsed JSON value, is not one GraphIR.from_json reads, or None.
    Checked before any conversion: tuple("xyz") would make a string a valid edge."""
    if not isinstance(d, dict):
        return "the top-level value is not an object"
    for name in ("nodes", "edges"):
        if name not in d:
            return f"it has no '{name}'"
    if not isinstance(d["nodes"], (list, dict)):
        return "'nodes' is not a list"
    if not all(isinstance(n, str) for n in d["nodes"]):
        return "'nodes' holds a node ID that is not a string"
    for name in ("edges", "cross_edges", "superseded"):
        edges = d.get(name, [])
        if not isinstance(edges, list):
            return f"'{name}' is not a list"
        for i, e in enumerate(edges):
            if not _is_str_list(e) or len(e) != 3:
                return f"'{name}[{i}]' is not a list of three strings"
    sites = d.get("edge_sites", [])
    if not isinstance(sites, list):
        return "'edge_sites' is not a list"
    for i, s in enumerate(sites):
        if not (isinstance(s, list) and len(s) == 4 and _is_str_list(s[:3]) and _is_line(s[3])):
            return f"'edge_sites[{i}]' is not a list of three strings and a positive int"
    for nid, attr in d.get("attrs", {}).items():
        if not _is_str_list(attr.get("aliases", [])):
            return f"the 'aliases' of node {nid!r} is not a list of strings"
    return None


def _is_str_list(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _ir_shape_error(ir: object) -> str | None:
    """Why *ir*, a third-party parser's result, lacks the GraphIR shape the CLI
    reads, or None (R7 [boundary-validation]). The shape is checked, not the class,
    so any object with these fields will do, the standalone script's GraphIR and
    the package's alike: nodes is a set of str and edges a list of edges; attrs,
    refs and relation_classes, when set, are mappings, cross_edges and superseded
    lists of edges, and edge_sites a list of edge sites. An unset or empty optional
    field is read as empty, as the IR code reads it. The values inside attrs and refs
    are not checked."""
    if ir is None:
        return "parse() returned None"
    if not hasattr(ir, "nodes"):
        return "it has no 'nodes'"
    if not isinstance(ir.nodes, AbstractSet):
        return "'nodes' is not a set"
    if not all(isinstance(n, str) for n in ir.nodes):
        return "'nodes' holds a node ID that is not a str"
    if not hasattr(ir, "edges"):
        return "it has no 'edges'"
    reason = _edges_shape_error("edges", ir.edges)
    if reason is not None:
        return reason
    for name in ("cross_edges", "superseded"):
        value = getattr(ir, name, None)
        if value:
            reason = _edges_shape_error(name, value)
            if reason is not None:
                return reason
    sites = getattr(ir, "edge_sites", None)
    if sites:
        reason = _sites_shape_error(sites)
        if reason is not None:
            return reason
    for name in ("attrs", "refs", "relation_classes"):
        value = getattr(ir, name, None)
        if value and not isinstance(value, Mapping):
            return f"'{name}' is not a dict"
    return None


# A character str.splitlines() breaks a line at.
_LINE_SPLIT_RE = re.compile(r"[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def _one_line(message: str) -> str:
    """message with each line-splitting character as a numeric character reference, so
    the line it is written in stays one line: a suggested header that holds one still
    declares the same node, a name in a message keeps its line."""
    return _LINE_SPLIT_RE.sub(lambda m: f"&#{ord(m.group(0))};", message)


class TextBlock(NamedTuple):
    """One block of a document, for diff's text outside every node. The default
    parser makes these; they are no part of a GraphIR."""

    parts: str  # the block's parts, as the text digest writes them
    # True: in no node and no heading, so diff can report it. False: it ends a run
    # of such blocks. None: a heading in a list or quote and in no node, which does
    # neither.
    outside: bool | None
    heading: str | None  # the text of the heading above it; None where there is none
    line: int  # the first line that gives a part, from 1
    source: str  # that line, without the white space at its ends


class DuplicateNodeError(ValueError):
    """Two declarations produce the same canonical node ID (FR2 [id-collision]).

    Raised for both in-file (parser) and cross-file (``merge``) collisions. Each
    site's topic and file name are written through _one_line, so the message keeps
    its lines; nid stays raw.
    """

    def __init__(
        self, nid: str, first: NodeAttr | None, second: NodeAttr | None
    ) -> None:
        def _site(attr: NodeAttr | None) -> str:
            if attr is None:
                return "  - <unknown>"
            topic = _one_line(f"{attr.topic}")
            file = _one_line(attr.source_file or "unknown")
            return f"  - '{topic}' ({file}:{attr.line})"

        super().__init__(
            f"E_DUPLICATE_NODE_ID: Colliding ID '{nid}'\n"
            f"Generated by:\n{_site(first)}\n{_site(second)}\n"
            "Hint: Rename one topic so that the two differ in letters or digits "
            "in the part of the slug that the ID keeps (at most 64 characters, cut at "
            "a hyphen); an alias does not change a canonical ID. If the colliding "
            "ID is an alias, rename the alias."
        )
        self.nid = nid
        self.first = first
        self.second = second


def check_alias_collisions(declared: dict[str, NodeAttr | None]) -> None:
    """Raise DuplicateNodeError when an alias equals another node's canonical ID.

    ``declared`` maps each canonical ID to its own NodeAttr (never alias keys).
    An alias in canonical form stays valid while no node owns that ID (S3 [alias-resolution]).
    """
    for nid in sorted(declared):
        attr = declared[nid]
        for alias in attr.aliases if attr else []:
            if alias != nid and alias in declared:
                raise DuplicateNodeError(alias, declared[alias], attr)


def _cross_edges(ir: GraphIR) -> list[tuple[str, str, str]]:
    """ir.cross_edges, or [] for an IR object without the optional field."""
    return getattr(ir, "cross_edges", None) or []


def _superseded(ir: GraphIR) -> list[tuple[str, str, str]]:
    """ir.superseded, or [] for an IR object without the optional field."""
    return getattr(ir, "superseded", None) or []


def _edge_sites(ir: GraphIR) -> list[tuple[str, str, str, int]]:
    """ir.edge_sites, or [] for an IR object without the optional field."""
    return getattr(ir, "edge_sites", None) or []


def _attrs(ir: GraphIR) -> dict[str, NodeAttr]:
    """ir.attrs, or {} for an IR object without the optional field."""
    return getattr(ir, "attrs", None) or {}


def _relation_classes(ir: GraphIR) -> dict[str, str]:
    """ir.relation_classes, or {} for an IR object without the optional field."""
    return getattr(ir, "relation_classes", None) or {}


def is_flow(classes: dict[str, str], relation: object) -> bool:
    """True when *relation* is a str that *classes* maps to "flow".

    Anything else is causal (fail-closed), so a parser's non-string or unhashable
    relation never raises here.
    """
    return isinstance(relation, str) and classes.get(relation) == "flow"


def _refs(ir: GraphIR) -> dict[str, list[tuple[int, str]]]:
    """ir.refs, or {} for an IR object without the optional field."""
    return getattr(ir, "refs", None) or {}


def _declared_attrs(ir: GraphIR) -> dict[str, NodeAttr | None]:
    """Each declared node ID → its own NodeAttr, the first site of a collision.

    A parser may also key ir.attrs by alias (the markdown parser does). An
    alias equal to another node's ID then puts the aliasing node's attr under
    that ID; it is not that node's own, so the ID maps to None, and a
    collision never names the aliasing node twice. Sorted, so the ID that
    merge() names in a collision does not depend on the hash seed.
    """
    attrs = {nid: _attrs(ir).get(nid) for nid in sorted(ir.nodes)}

    def borrowed(nid: str, attr: NodeAttr | None) -> bool:
        return (
            attr is not None
            and nid in attr.aliases
            and any(other != nid and a == attr for other, a in attrs.items())
        )

    return {nid: None if borrowed(nid, a) else a for nid, a in attrs.items()}


def merge(irs: list[GraphIR]) -> GraphIR:
    """Merge multiple per-file GraphIRs into one workspace IR.

    Raises DuplicateNodeError on duplicate content node IDs, and on an alias
    in one file equal to a canonical ID declared in another. Edges are
    kept as written, so cross_edges stays a sub-multiset of edges;
    bind_targets() makes them a set. relation_classes are unioned; where two
    files class one relation differently, causal wins.

    A superseded candidate (S9 [supersession]) is committed again, after its
    file's edges, when no edge of the workspace joins its parent and child as
    bound over all files: an alias that another file also declares names neither.
    """
    merged = GraphIR()
    seen: dict[str, NodeAttr | None] = {}  # node_id → declaring attr
    for ir in irs:
        for nid, attr in _declared_attrs(ir).items():
            if nid in seen:
                raise DuplicateNodeError(nid, seen[nid], attr)
            seen[nid] = attr
    check_alias_collisions(seen)
    for ir in irs:
        merged.nodes |= ir.nodes
        merged.attrs.update(_attrs(ir))
        merged.edges.extend(ir.edges)
        for target, sites in _refs(ir).items():
            merged.refs.setdefault(target, []).extend(sites)
        merged.cross_edges.extend(_cross_edges(ir))
        merged.edge_sites.extend(_edge_sites(ir))
        for rel, cls in _relation_classes(ir).items():
            if merged.relation_classes.get(rel) != "causal":
                merged.relation_classes[rel] = cls  # causal wins a disagreement
    if any(_superseded(ir) for ir in irs):
        _commit_superseded(merged, irs)
    return merged


def _commit_superseded(merged: GraphIR, irs: list[GraphIR]) -> None:
    """Put into merged.edges each superseded candidate of irs whose pair no bound
    edge joins, after the edges of its own file. A restored candidate blocks its
    reverse, so two never make a 2-cycle."""
    owners = _name_owners(merged)
    resolver = _unique_owners(owners)
    joined: set[tuple[str, str]] = set()
    for edge in merged.edges:
        u, v, _ = _bound_edge(owners, resolver, edge)
        joined |= {(u, v), (v, u)}
    edges: list[tuple[str, str, str]] = []
    for ir in irs:
        edges.extend(ir.edges)
        for candidate in _superseded(ir):
            u, v, _ = _bound_edge(owners, resolver, candidate)
            if (u, v) not in joined:
                edges.append(candidate)
                joined.add((v, u))
    merged.edges = edges


@dataclass
class ValidationResult:
    dangling_cites: dict[str, list[tuple[int, str]]]
    dangling_edges: list[tuple[str, str, str]]
    # (node_id, cited_file, actual_file, location_string)
    provenance_mismatches: list[tuple[str, str, str, str]]
    # Edges whose source is not a declared node (EC1 [root-level-citation]): E_ORPHAN_EDGE
    orphan_edges: list[tuple[str, str, str]] = field(default_factory=list)
    # Cited alias → the declared nodes that all claim it: E_AMBIGUOUS_TARGET
    ambiguous_targets: dict[str, list[str]] = field(default_factory=dict)
    # The orphan_edges written as F6 [cross-boundary-edge] blocks (EC1 [root-level-citation] "Cross-boundary edge")
    orphan_cross_edges: list[tuple[str, str, str]] = field(default_factory=list)
    # For each dangling_edges entry, in its order: the distinct written targets of
    # every copy of that edge, first written first. check gives one finding per
    # distinct code among them (S22 [finding-units]).
    dangling_edge_targets: list[list[str]] = field(default_factory=list)
    # The dangling_cites sites from the sources that cite the target untyped
    # (S21 [diagnostic-reporting]: a typed citation is one finding, under dangling_edges, never a
    # second under dangling_refs). Targets with only typed sites are left out.
    untyped_dangling_cites: dict[str, list[tuple[int, str]]] = field(default_factory=dict)


def _untyped_sites(
    ir: GraphIR, dangling_cites: dict[str, list[tuple[int, str]]]
) -> dict[str, list[tuple[int, str]]]:
    """The dangling_cites sites of the sources that cite their target untyped.

    A typed citation records one refs site and one edge, with the same source
    and written target; an F6 [cross-boundary-edge] edge records an edge and no
    site. So a source has an untyped citation of a target when it has more sites
    for it than non-F6 edges to it. Edges hold no line, so when one source cites
    a target both typed and untyped, all of that source's sites are kept.
    """
    typed = Counter((v, u) for u, v, _ in ir.edges)
    typed.subtract((v, u) for u, v, _ in _cross_edges(ir))
    out: dict[str, list[tuple[int, str]]] = {}
    for target, sites in dangling_cites.items():
        per_source = Counter(src for _, src in sites)
        kept = [s for s in sites if per_source[s[1]] > typed[(target, s[1])]]
        if kept:
            out[target] = kept
    return out


def _split_target(target: str) -> tuple[str | None, str]:
    """Split 'docs/auth.md#@claim:x' into ('docs/auth.md', '@claim:x').

    Bare IDs (no '#') return (None, target).
    """
    if "#" in target:
        file_spec, node_id = target.split("#", 1)
        return file_spec.strip(), node_id.strip()
    return None, target.strip()


def _split_named(names: Container[str], target: str) -> tuple[str | None, str]:
    """_split_target, except that a declared name binds whole.

    A parser's node IDs and aliases may contain '#' ('spec#intro'): a target
    equal to one of names is never split into a file qualifier. The default
    grammar's IDs and aliases cannot contain '#', so its targets split as before.
    """
    whole = target.strip()
    if whole in names:
        return None, whole
    return _split_target(target)


def _provenance_matches(file_spec: str, source_file: str) -> bool:
    """True when source_file corresponds to file_spec (path-suffix match).

    'recipe.md' matches 'samples/recipe.md' but not 'samples/my-recipe.md'.
    A file_spec that starts or ends with '/' names no file; elsewhere its '.'
    and empty segments are dropped (EC6 [file-qualified-citation]).
    """
    if file_spec.startswith("/") or file_spec.endswith("/"):
        return False
    norm_spec = "/".join(s for s in file_spec.split("/") if s not in ("", "."))
    norm_actual = _Path(source_file).as_posix()
    return norm_actual == norm_spec or norm_actual.endswith("/" + norm_spec)


def build_resolver(ir: GraphIR) -> dict[str, str]:
    """Map each canonical ID and alias to the canonical node ID it names.

    The single workspace-wide resolver (S3 [alias-resolution], EC5 [alias-citation]): built from
    ir.nodes and each node's own NodeAttr.aliases, never from ir.attrs keys.
    An alias equal to another node's canonical ID raises DuplicateNodeError,
    as in the parser and merge(). An alias claimed by more than one
    node is ambiguous and left out, so a target that uses it binds to none
    of them (validate_workspace reports it as E_AMBIGUOUS_TARGET). A target
    equal to a key binds whole, before any '#' file-qualifier split
    (_split_named).
    """
    return _unique_owners(_name_owners(ir))


def _unique_owners(owners: dict[str, set[str]]) -> dict[str, str]:
    """The names that exactly one declared node claims → that node."""
    return {name: next(iter(ids)) for name, ids in owners.items() if len(ids) == 1}


def _name_owners(ir: GraphIR) -> dict[str, set[str]]:
    """Each canonical ID and alias → the declared nodes that claim it."""
    declared = _declared_attrs(ir)
    check_alias_collisions(declared)
    owners: dict[str, set[str]] = {nid: {nid} for nid in ir.nodes}
    for nid, attr in declared.items():
        for alias in attr.aliases if attr else []:
            owners.setdefault(alias, set()).add(nid)
    return owners


def _provenance_mismatch(
    ir: GraphIR, nid: str, file_spec: str | None, root_paths: Mapping[str, str]
) -> tuple[str, str] | None:
    """(cited_file, actual_file) when file_spec names the wrong file, else None.

    file_spec is matched against root_paths[source_file], the file's path from the
    workspace root, when root_paths has it, else against source_file itself
    (EC6 [file-qualified-citation]); actual_file is source_file as recorded.
    """
    attr = _attrs(ir).get(nid)
    actual = getattr(attr, "source_file", "")
    if not file_spec or not actual:
        return None
    if _provenance_matches(file_spec, root_paths.get(actual, actual)):
        return None
    return file_spec, actual


def resolve_target(
    ir: GraphIR, target: str, *, root_paths: Mapping[str, str] | None = None
) -> str | None:
    """The declared node a target ('@id', '@ALIAS' or 'file.md#@id') names, else None.

    Same resolution as validate_workspace, root_paths included: an unknown or
    ambiguous name, or a file qualifier that names the wrong file, resolves to
    nothing. Edge endpoints that engine.build() auto-creates are never declared.
    A declared name binds whole, before any '#' split.
    """
    return target_resolver(ir, root_paths=root_paths)(target)


def target_resolver(
    ir: GraphIR, *, root_paths: Mapping[str, str] | None = None
) -> Callable[[str], str | None]:
    """resolve_target for one IR, its name owners computed once: for many targets.

    root_paths is validate_workspace's (None: file parts match source_file as
    recorded)."""
    owners = _name_owners(ir)
    unique = _unique_owners(owners)
    paths = root_paths or {}

    def resolve(target: str) -> str | None:
        file_spec, name = _split_named(owners, target)
        nid = unique.get(name)
        if nid is None or _provenance_mismatch(ir, nid, file_spec, paths):
            return None
        return nid

    return resolve


def _bound_endpoint(owners: Container[str], resolver: dict[str, str], target: str) -> str:
    """target bound; an unbound target keeps its bare name.

    A bare name that is no declared name and still contains '#' would split
    again when bound again ('f.md#g.md#x' -> 'g.md#x' -> 'x'), so that target
    keeps its written form instead: binding is a fixed point.
    """
    name = _split_named(owners, target)[1]
    if name in resolver:
        return resolver[name]
    if "#" in name and name not in owners:
        return target.strip()
    return name


def _bound_edge(
    owners: Container[str], resolver: dict[str, str], edge: tuple[str, str, str]
) -> tuple[str, str, str]:
    """edge with its source bound (_bound_source) and its target (_bound_endpoint)."""
    u, v, rel = edge
    return _bound_source(owners, resolver, u), _bound_endpoint(owners, resolver, v), rel


def _bound_source(owners: Container[str], resolver: dict[str, str], source: str) -> str:
    """source bound when it names a declared node, else its written form, stripped.

    A source binds whole (node ID or alias), else it is cut at a '#' file
    qualifier only when what follows is a declared node ID, not an alias: the
    '<file>:root' label of 'x/a#@b.md' stays whole even if a node has the alias
    '@b.md:root' (S16 [path-provenance]). Binding is a fixed point.
    """
    whole = source.strip()
    file_spec, name = _split_named(owners, source)
    if file_spec is not None and resolver.get(name) != name:
        return whole
    return resolver.get(name, whole)


def _ref_key(owners: Container[str], resolver: dict[str, str], target: str) -> str:
    """The refs key a written citation target binds to (bind_targets' rule)."""
    return resolver.get(_split_named(owners, target)[1], target)


def ref_binder(ir: GraphIR) -> Callable[[str], str]:
    """The refs key each written citation target of ir binds to, as bind_targets
    files it: its node's canonical ID (even for a file part that names the wrong
    file), else its written form."""
    owners = _name_owners(ir)
    resolver = _unique_owners(owners)
    return lambda target: _ref_key(owners, resolver, target)


def bind_targets(ir: GraphIR) -> GraphIR:
    """A copy of ir with edge endpoints and citation targets bound.

    Each target goes through build_resolver(): a target equal to a declared
    node ID or alias binds whole; otherwise the 'file.md#'
    qualifier is dropped and an alias becomes its canonical ID. A target that
    binds to no declared node (unknown or ambiguous) keeps its bare name on an
    edge (its written form when that name still contains '#') and its
    written form as a refs key. An edge source binds when it names a declared
    node (_bound_source: after a 'file.md#' qualifier only a node ID, not an
    alias); any other source keeps its written form, never cut at a '#'.
    Bound edges are a set: each (source, target, relation) triple once, first
    occurrence first, and cross_edges likewise, so it stays a subset of edges.
    edge_sites bind their ends the same way and keep their repeats and order.
    superseded is dropped: only merge(), which takes unbound IRs, reads it.
    ir is not modified; the result is a fixed point (binding it again changes
    nothing). engine.build() calls this.
    """
    owners = _name_owners(ir)
    resolver = _unique_owners(owners)

    def bind(edges: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        return list(dict.fromkeys(_bound_edge(owners, resolver, e) for e in edges))

    refs: dict[str, list[tuple[int, str]]] = {}
    for target, sites in _refs(ir).items():
        refs.setdefault(_ref_key(owners, resolver, target), []).extend(sites)
    edge_sites = [
        (*_bound_edge(owners, resolver, (u, v, rel)), line)
        for u, v, rel, line in _edge_sites(ir)
    ]
    return GraphIR(
        nodes=set(ir.nodes),
        edges=bind(ir.edges),
        attrs=dict(_attrs(ir)),
        refs=refs,
        cross_edges=bind(_cross_edges(ir)),
        relation_classes=dict(_relation_classes(ir)),
        edge_sites=edge_sites,
    )


def _edge_provenance_mismatches(
    ir: GraphIR,
    owners: Container[str],
    resolver: dict[str, str],
    root_paths: Mapping[str, str],
) -> list[tuple[str, str, str, str]]:
    """The provenance mismatches of the edges that no refs site reports.

    A typed citation is both a refs site and an edge, and is reported once, at
    its site. An edge is reported here, at 'edge:<source>', when it is a copy
    written as an F6 [cross-boundary-edge] block (which has no refs site), or
    when its source has no refs site for its target (a parser that writes no refs).
    """
    sited = {(target, src) for target, sites in _refs(ir).items() for _, src in sites}
    cross = Counter(tuple(e) for e in _cross_edges(ir))
    found: list[tuple[str, str, str, str]] = []
    for u, v, rel in ir.edges:
        edge = (u, v, rel)
        if cross[edge] > 0:
            cross[edge] -= 1
        elif (v, u) in sited:
            continue
        file_spec, v_name = _split_named(owners, v)
        v_id = resolver.get(v_name)
        mismatch = _provenance_mismatch(ir, v_id, file_spec, root_paths) if v_id else None
        if v_id and mismatch:
            found.append((v_id, *mismatch, f"edge:{_bound_source(owners, resolver, u)}"))
    return found


def validate_workspace(
    ir: GraphIR, *, root_paths: Mapping[str, str] | None = None
) -> ValidationResult:
    """Validate the edge and citation targets of a workspace IR.

    Checks:
      dangling_cites       — refs whose target resolves to no declared node
      orphan_edges         — edges whose source is no declared node (EC1 [root-level-citation])
      ambiguous_targets    — cited aliases that more than one node declares
                             (FR2 [id-collision] E_AMBIGUOUS_TARGET); bound to none of them
      dangling_edges       — edges with a declared source whose target resolves
                             to no declared node
      provenance_mismatches — file-qualified citation/edge targets (file.md#@id)
                              that exist but live in a different file than specified;
                              one per written target

    Every target is resolved as bind_targets() and engine.build() bind it
    (build_resolver: a declared name binds whole, otherwise 'file.md#'
    prefixes stripped, aliases to canonical IDs;
    EC5 [alias-citation], EC6 [file-qualified-citation], S16 [path-provenance]). ir is not modified, so a second call, or a call on
    bind_targets() output, reports the same findings except the provenance
    mismatches binding has dropped with the file qualifiers.

    root_paths maps a source_file to the file's path from the workspace root (for
    a single document, its file name): the name a file part is matched against
    (EC6 [file-qualified-citation]). The CLI passes it (cli.query.root_relative_names),
    so its findings do not depend on how the path was typed. A library caller
    that leaves it None, or a source_file it does not map, gets the file part
    matched against source_file as recorded, which depends on how the path was
    given to parse().
    """
    paths = root_paths or {}
    owners = _name_owners(ir)
    resolver = _unique_owners(owners)
    claimants = {name: sorted(ids) for name, ids in owners.items() if len(ids) > 1}
    ambiguous_targets: dict[str, list[str]] = {}
    dangling_cites: dict[str, list[tuple[int, str]]] = {}
    dangling_edges: list[tuple[str, str, str]] = []
    orphan_edges: list[tuple[str, str, str]] = []
    provenance_mismatches: list[tuple[str, str, str, str]] = []

    # --- citations (ir.refs) ---
    for target, sites in _refs(ir).items():
        file_spec, name = _split_named(owners, target)
        nid = resolver.get(name)
        if nid is None:
            if name in claimants:
                ambiguous_targets[name] = claimants[name]
            else:
                dangling_cites[target] = sites
            continue
        mismatch = _provenance_mismatch(ir, nid, file_spec, paths)
        if mismatch:
            for ln, src in sites:
                provenance_mismatches.append((nid, *mismatch, f"{src}:{ln}"))

    # --- edges (ir.edges) ---
    provenance_mismatches.extend(_edge_provenance_mismatches(ir, owners, resolver, paths))
    # Each bound triple is one edge, classified once, as first written.
    # The triple is bind_targets()'s (_bound_edge), so both count the same edges.
    classified: set[tuple[str, str, str]] = set()
    written: dict[tuple[str, str, str], list[str]] = {}
    for u, v, rel in ir.edges:
        _, v_name = _split_named(owners, v)
        bound = _bound_edge(owners, resolver, (u, v, rel))
        # A bound source is a node ID; an unbound one is no key of resolver.
        u_id, v_id = resolver.get(bound[0]), resolver.get(v_name)

        copies = written.setdefault(bound, [])
        if v not in copies:
            copies.append(v)
        if bound in classified:
            continue
        classified.add(bound)
        # Classified by "source undeclared", never by the source's shape
        if u_id is None:
            orphan_edges.append((u, v, rel))
        elif v_name in claimants:
            ambiguous_targets[v_name] = claimants[v_name]
        elif v_id is None:
            dangling_edges.append((u, v, rel))

    # EC1 [root-level-citation]: an orphan edge any copy of which was written
    # as an F6 [cross-boundary-edge] block is a cross-boundary edge.
    cross = {_bound_edge(owners, resolver, e) for e in _cross_edges(ir)}
    orphan_cross_edges = [
        e for e in orphan_edges if _bound_edge(owners, resolver, e) in cross
    ]

    return ValidationResult(
        dangling_cites=dangling_cites,
        dangling_edges=dangling_edges,
        # A qualified target written twice at one site is one mismatch.
        provenance_mismatches=list(dict.fromkeys(provenance_mismatches)),
        orphan_edges=orphan_edges,
        ambiguous_targets=dict(sorted(ambiguous_targets.items())),
        orphan_cross_edges=orphan_cross_edges,
        dangling_edge_targets=[written[_bound_edge(owners, resolver, e)] for e in dangling_edges],
        untyped_dangling_cites=_untyped_sites(ir, dangling_cites),
    )
