"""What changed between two versions of a graph, and what has a path to it.

Reads two bound GraphIR values, as the CLI compiles them. No parser and no
Markdown here: a GraphIR holds no text of a node, only a digest of it
(S15 [data-model]), so a changed text is seen but not shown.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from prosedag.engine import Graph, _edge_order, build
from prosedag.ir import (
    GraphIR,
    NodeAttr,
    TextBlock,
    _declared_attrs,
    _edge_sites,
    _json_default,
    _refs,
    _relation_classes,
    _split_target,
    is_flow,
)

_Edge = tuple[str, str, str]
_Pair = tuple[str, str]  # an (old ID, new ID) pair of one node


@dataclass
class NodeChange:
    """A node in both versions with another value in some field."""

    old_id: str
    new_id: str
    fields: list[tuple[str, Any, Any]]  # (field, old value, new value)


@dataclass
class Citer:
    """A source that cites a removed or renamed node in OLD, or that cites one of
    its old names in NEW where the name names no node."""

    source: str  # as NEW names it; as OLD does when only OLD has it
    status: str  # "both", "old" or "new": the versions that have the source
    still_cited: list[str]  # names of the cited node it cites in NEW, and they name none
    cites_not_found: bool  # it cites something in NEW that names no node


@dataclass
class Dependents:
    """The nodes with a path of causal edges to one removed or changed node."""

    node_id: str
    old_graph: bool  # True for a removed node
    direct: list[tuple[str, list[str]]]  # (source, its relations to node_id)
    indirect: list[tuple[str, int, _Edge]]  # (source, steps, first edge of its path)


@dataclass
class GraphDiff:
    removed: list[str]
    added: list[str]
    renamed: list[tuple[str, str, str]]  # (old ID, new ID, "name" or "edges")
    changed: list[NodeChange]
    edges_added: list[_Edge]
    edges_removed: list[_Edge]
    edges_relation_changed: list[tuple[str, str, str, str]]  # (source, target, old, new)
    citers: dict[str, list[Citer]]  # old ID of a removed or renamed node -> its citers
    dependents: list[Dependents]
    dependents_over_flow: list[tuple[str, bool]]  # (node, True for a path in OLD), not in dependents
    new_cycles: list[list[tuple[str, str]]]
    detached: list[str]  # new IDs of the nodes that had an edge and have none
    text_only: list[str]  # new IDs: the text changed, no edge from or to the node did
    text_not_compared: list[str]  # new IDs: in both versions, with no two digests to compare
    old_attrs: dict[str, NodeAttr | None]
    new_attrs: dict[str, NodeAttr | None]

    def __bool__(self) -> bool:
        return bool(
            self.removed
            or self.added
            or self.renamed
            or self.changed
            or self.edges_added
            or self.edges_removed
            or self.edges_relation_changed
            or self.new_cycles  # a parser may class a relation anew with no edge changed
        )


@dataclass
class OutsideText:
    """A run of blocks of NEW that are in no node and that OLD does not have."""

    file: str
    line: int  # of the first line that counts in the first block
    heading: str | None
    blocks: int
    text: str  # that source line


def text_outside_nodes(
    old: Iterable[TextBlock], new: Iterable[tuple[str, Iterable[TextBlock]]]
) -> list[OutsideText]:
    """The text outside every node in NEW that OLD does not have. old holds every
    block of every file of OLD; new holds (file, its blocks in document order).

    Blocks are compared by their parts, those of the text digest (S15
    [data-model], *Text digest*). A block that OLD has anywhere, in a node or not,
    is known. One entry is a run of unknown blocks of one file, with no heading
    between them."""
    known = {block.parts for block in old}
    found: list[OutsideText] = []
    for file, blocks in new:
        run: OutsideText | None = None
        for block in blocks:
            if block.outside is None:
                continue
            if not block.outside or block.parts in known:
                run = None
            elif run is not None:
                run.blocks += 1
            else:
                run = OutsideText(file, block.line, block.heading, 1, block.source)
                found.append(run)
    return found


def _plain(value: Any) -> Any:
    """value with each set as the text the JSON export writes for it, so that no
    output depends on the hash seed (P8 [output-determinism])."""
    if isinstance(value, (set, frozenset)):
        return _json_default(value)
    if isinstance(value, dict):
        return {f"{_plain(k)}": _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _plain_attr(attr: Any) -> NodeAttr | None:
    """The fields diff reads of one attr, each through _plain."""
    if attr is None:
        return None
    meta = getattr(attr, "metadata", None)
    return NodeAttr(
        type=_plain(getattr(attr, "type", None)),
        topic=_plain(getattr(attr, "topic", None)),
        qualifier=_plain(getattr(attr, "qualifier", None)),
        aliases=sorted({f"{_plain(a)}" for a in getattr(attr, "aliases", None) or []}),
        parent_id=_plain(getattr(attr, "parent_id", None)),
        line=getattr(attr, "line", 0),
        source_file=_plain(getattr(attr, "source_file", "")),
        metadata=_plain(meta) if isinstance(meta, dict) else {},
        text_digest=_digest(attr),
    )


def _digest(attr: Any) -> str | None:
    digest = getattr(attr, "text_digest", None)
    return digest if isinstance(digest, str) else None


def _same_scheme(before: str | None, after: str | None) -> bool:
    """Whether two text digests can be compared: both set, with one version prefix."""
    if before is None or after is None:
        return False
    return before.partition(":")[0] == after.partition(":")[0]


def _relative_labels(ir: GraphIR, files: Mapping[str, str]) -> GraphIR:
    """ir with each '<file>:root' source (EC1 [root-level-citation]) named by the
    file's name in files, so that the two versions name it alike."""

    def label(source: str) -> str:
        if source in ir.nodes or not source.endswith(":root"):
            return source
        path = source[: -len(":root")]
        if path not in files:
            path = path.removeprefix("./")
        return f"{files[path]}:root" if path in files else source

    return replace(
        ir,
        edges=[(label(u), v, _plain(rel)) for u, v, rel in ir.edges],
        refs={t: [(line, label(src)) for line, src in sites] for t, sites in _refs(ir).items()},
        cross_edges=[],
        edge_sites=[(label(u), v, rel, line) for u, v, rel, line in _edge_sites(ir)],
    )


def _words(value: Any) -> Any:
    """value with each run of whitespace in its text as one space: a change of
    spaces or line wraps alone is no change."""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, dict):
        return {k: _words(v) for k, v in value.items()}
    return value


def _field(attr: NodeAttr | None, name: str, files: Mapping[str, str]) -> Any:
    """One compared field of a node (_plain_attr), None when the parser records none."""
    value = getattr(attr, name, None)
    if name == "aliases":
        return value or []
    if name == "metadata":
        return dict(sorted((value or {}).items()))
    if name == "source_file":
        return files.get(f"{value}", f"{value}") if value else None
    return value or None


# The compared fields, in report order: (name in the report, NodeAttr field).
_FIELDS = (
    ("type", "type"),
    ("qualifier", "qualifier"),
    ("topic", "topic"),
    ("aliases", "aliases"),
    ("parent", "parent_id"),
    ("file", "source_file"),
    ("metadata", "metadata"),
)


def _unique_pairs(
    old_keys: Mapping[str, set[Any]], new_keys: Mapping[str, set[Any]]
) -> list[_Pair]:
    """The (old, new) pairs that share a key, where neither shares one with another."""

    def index(keys_of: Mapping[str, set[Any]]) -> dict[Any, list[str]]:
        holders: dict[Any, list[str]] = {}
        for nid in sorted(keys_of):
            for key in keys_of[nid]:
                holders.setdefault(key, []).append(nid)
        return holders

    def matches(keys: set[Any], holders: Mapping[Any, list[str]]) -> set[str]:
        # Two matches already say "not unique"; more would make this quadratic.
        return {n for key in keys for n in holders.get(key, [])[:2]}

    old_holders, new_holders = index(old_keys), index(new_keys)
    pairs = []
    for old_id in sorted(old_keys):
        found = matches(old_keys[old_id], new_holders)
        if len(found) == 1:
            (new_id,) = found
            if matches(new_keys[new_id], old_holders) == {old_id}:
                pairs.append((old_id, new_id))
    return pairs


def _renames(
    old: GraphIR,
    new: GraphIR,
    old_attrs: Mapping[str, NodeAttr | None],
    new_attrs: Mapping[str, NodeAttr | None],
) -> list[tuple[str, str, str]]:
    """The renamed nodes. First the pairs that share a name (an alias, or the
    old ID kept as an alias); then, of the rest, the pairs with the same type,
    parent and edges, the first renames applied. A pair must be unique."""
    removed, added = old.nodes - new.nodes, new.nodes - old.nodes

    def names(nid: str, attrs: Mapping[str, NodeAttr | None]) -> set[Any]:
        return {nid, *_field(attrs[nid], "aliases", {})}

    by_name = _unique_pairs(
        {n: names(n, old_attrs) for n in removed}, {n: names(n, new_attrs) for n in added}
    )
    mapping = dict(by_name)

    def shapes(
        ir: GraphIR,
        attrs: Mapping[str, NodeAttr | None],
        wanted: set[str],
        rename: Mapping[str, str],
    ) -> dict[str, set[Any]]:
        links: dict[str, list[tuple[str, str, str]]] = {n: [] for n in wanted}
        for u, v, rel in ir.edges:
            for near, far, way in ((u, v, "out"), (v, u, "in")):
                if near in links:
                    other = "" if far == near else rename.get(far, far)
                    links[near].append((way, other, f"{rel}"))
        out: dict[str, set[Any]] = {}
        for n, edges in links.items():
            if edges:  # without an edge, two nodes of one type prove nothing
                parent = getattr(attrs[n], "parent_id", None)
                kind = f"{getattr(attrs[n], 'type', None)}"
                out[n] = {(kind, rename.get(parent, parent) if parent else "", *sorted(edges))}
        return out

    old_shapes = shapes(old, old_attrs, removed - set(mapping), mapping)
    new_shapes = shapes(new, new_attrs, added - set(mapping.values()), {})
    # A shape that two removed or two added nodes have names none of them.
    by_edges = _unique_pairs(old_shapes, new_shapes)
    return sorted(
        [(o, n, "name") for o, n in by_name] + [(o, n, "edges") for o, n in by_edges]
    )


def _changes(
    diff_pairs: list[_Pair],
    mapping: Mapping[str, str],
    old_attrs: Mapping[str, NodeAttr | None],
    new_attrs: Mapping[str, NodeAttr | None],
    old_files: Mapping[str, str],
    new_files: Mapping[str, str],
) -> list[NodeChange]:
    changed = []
    for old_id, new_id in diff_pairs:
        fields = []
        for name, attribute in _FIELDS:
            before = _field(old_attrs[old_id], attribute, old_files)
            after = _field(new_attrs[new_id], attribute, new_files)
            same = mapping.get(before, before) if name == "parent" and before else before
            if _words(same) != _words(after):
                fields.append((name, before, after))
        was, now = _digest(old_attrs[old_id]), _digest(new_attrs[new_id])
        if _same_scheme(was, now) and was != now:
            fields.append(("text", None, None))  # a digest is no value to show
        if fields:
            changed.append(NodeChange(old_id, new_id, fields))
    return changed


def _edge_changes(
    before: list[_Edge], after: list[_Edge]
) -> tuple[list[_Edge], list[_Edge], list[tuple[str, str, str, str]]]:
    """(added, removed, new relation). Edges are a set (S15 [data-model]): two
    old edges that a rename makes equal are one. A removed and an added edge of
    one (source, target) are one edge with a new relation, paired in the order of
    the relations."""
    old = {(u, v, f"{rel}") for u, v, rel in before}
    new = {(u, v, f"{rel}") for u, v, rel in after}
    gone: dict[tuple[str, str], list[str]] = {}
    for u, v, rel in sorted(old - new):
        gone.setdefault((u, v), []).append(rel)
    added, relabelled = [], []
    for u, v, rel in sorted(new - old):
        if gone.get((u, v)):
            relabelled.append((u, v, gone[(u, v)].pop(0), rel))
        else:
            added.append((u, v, rel))
    removed = sorted((u, v, rel) for (u, v), rels in gone.items() for rel in rels)
    return added, removed, relabelled


def _sources(ir: GraphIR) -> set[str]:
    cited = {src for sites in _refs(ir).values() for _, src in sites}
    return cited | {u for u, _, _ in ir.edges}


def _has_source(ir: GraphIR, files: Collection[str]) -> Callable[[str], bool]:
    """Whether a version has a source: a declared node, or the '<file>:root' of
    one of its files, or a source of an edge or citation that is neither."""
    others = _sources(ir)

    def has(source: str) -> bool:
        if source.endswith(":root") and source not in ir.nodes:
            return source[: -len(":root")] in files or source in others
        return source in ir.nodes or source in others

    return has


def _citers(
    old: GraphIR,
    new: GraphIR,
    old_attrs: Mapping[str, NodeAttr | None],
    targets: set[str],
    mapping: Mapping[str, str],
    old_files: Collection[str],
    new_files: Collection[str],
) -> dict[str, list[Citer]]:
    """For each of targets (removed or renamed): who cited it in old (a citation,
    or an edge that is not the containment edge from its parent), and who cites
    one of its old names in new where the name names no node."""
    cited: dict[str, set[str]] = {t: set() for t in targets}
    for target, sites in _refs(old).items():
        if target in cited:
            cited[target].update(src for _, src in sites)
    for u, v, _, _ in _edge_sites(old):  # a written edge from the parent too
        if v in cited:
            cited[v].add(u)
    for u, v, _ in old.edges:  # a parser may record no refs and no edge_sites
        if v in cited and u != getattr(old_attrs.get(v), "parent_id", None):
            cited[v].add(u)

    unfound: dict[str, set[str]] = {}  # source in new -> names it cites in vain
    citing: dict[str, set[str]] = {}  # such a name -> its sources
    written = [(src, t) for t, sites in _refs(new).items() for _, src in sites]
    for source, target in written + [(u, v) for u, v, _ in new.edges]:
        if target not in new.nodes:
            name = _split_target(target)[1] if "#" in target else target
            unfound.setdefault(source, set()).add(name)
            citing.setdefault(name, set()).add(source)

    in_old, in_new = _has_source(old, old_files), _has_source(new, new_files)
    old_name = {n: o for o, n in mapping.items()}
    out = {}
    for target, sources in cited.items():
        names = {target, *_field(old_attrs.get(target), "aliases", {})}
        status: dict[str, str] = {}
        for source in sources - {target}:
            now = mapping.get(source, source)
            status[now] = "both" if in_new(now) else "old"  # only a kept node has a new name
        for source in {s for name in names for s in citing.get(name, ())}:
            status[source] = "both" if in_old(old_name.get(source, source)) else "new"
        citers = []
        for source in sorted(status):
            missing = unfound.get(source, set())  # nothing for a source only OLD has
            citers.append(
                Citer(source, status[source], sorted(names & missing), bool(missing))
            )
        if citers:
            out[target] = citers
    return out


def _dependents(graph: Graph, targets: set[str], old_graph: bool) -> list[Dependents]:
    """The nodes with a path of causal edges to each of targets (flow edges are not
    followed, S17 [causal-acyclicity]). Each indirect node is listed once, under
    the nearest target, ties by target ID, so that the result grows with the
    graph and not with the graph times the targets."""
    causal = [e for e in graph.edges if not is_flow(graph.classes, e[2])]
    relations = {f"{rel}" for _, _, rel in causal}
    direct: dict[str, dict[str, set[str]]] = {}
    out: dict[str, list[_Edge]] = {}
    for u, v, rel in causal:
        out.setdefault(u, []).append((u, v, rel))
        if v in targets and u != v:
            direct.setdefault(v, {}).setdefault(u, set()).add(f"{rel}")

    distance = dict.fromkeys(targets, 0)
    origin = {t: t for t in targets}
    indirect: dict[str, list[tuple[str, int, _Edge]]] = {}
    for found in graph.reach(targets, upstream=True, relations=relations):
        node = found.node_id
        distance[node] = found.distance
        origin[node], _, edge = min(
            (origin[e[1]], _edge_order(e), e)
            for e in out[node]
            if distance.get(e[1]) == found.distance - 1
        )
        if found.distance > 1:
            indirect.setdefault(origin[node], []).append((node, found.distance, edge))

    return [
        Dependents(
            t,
            old_graph,
            [(u, sorted(rels)) for u, rels in sorted(direct.get(t, {}).items())],
            indirect.get(t, []),
        )
        for t in sorted(targets)
        if t in direct or t in indirect
    ]


def _over_flow(graph: Graph, targets: set[str], old_graph: bool) -> list[tuple[str, bool]]:
    """The nodes that have a path to one of targets, but none of causal edges only:
    those that _dependents leaves out."""
    causal = {f"{rel}" for _, _, rel in graph.edges if not is_flow(graph.classes, rel)}
    if all(f"{rel}" in causal for _, _, rel in graph.edges):
        return []
    listed = {r.node_id for r in graph.reach(targets, upstream=True, relations=causal)}
    found = {r.node_id for r in graph.reach(targets, upstream=True)}
    return [(n, old_graph) for n in sorted(found - listed)]


def compare(
    old: GraphIR,
    new: GraphIR,
    *,
    old_files: Mapping[str, str],
    new_files: Mapping[str, str],
) -> GraphDiff:
    """What changed from old to new, both bound (bind_targets). old_files and
    new_files map each source_file to the name by which the two versions' files
    are compared, such as its path from the folder compared."""
    old, new = _relative_labels(old, old_files), _relative_labels(new, new_files)
    old_attrs = {n: _plain_attr(a) for n, a in _declared_attrs(old).items()}
    new_attrs = {n: _plain_attr(a) for n, a in _declared_attrs(new).items()}
    renamed = _renames(old, new, old_attrs, new_attrs)
    mapping = {o: n for o, n, _ in renamed}
    removed = sorted(old.nodes - new.nodes - set(mapping))
    added = sorted(new.nodes - old.nodes - set(mapping.values()))
    pairs = [(o, n) for o, n, _ in renamed] + [(n, n) for n in old.nodes & new.nodes]
    pairs.sort(key=lambda p: (p[1], p[0]))
    changed = _changes(pairs, mapping, old_attrs, new_attrs, old_files, new_files)

    # The old edges with each renamed node under its new ID.
    carried = [(mapping.get(u, u), mapping.get(v, v), rel) for u, v, rel in old.edges]
    edges_added, edges_removed, relabelled = _edge_changes(carried, new.edges)

    old_graph, new_graph = build(old), build(new)
    gone, altered = set(removed), {c.new_id for c in changed}
    old_classes = _relation_classes(old)
    known = {
        (mapping.get(u, u), mapping.get(v, v))
        for u, v, rel in old.edges
        if not is_flow(old_classes, rel)
    }
    detached = sorted(
        n
        for o, n in pairs
        if (old_graph.in_degree(o) or old_graph.out_degree(o))
        and not (new_graph.in_degree(n) or new_graph.out_degree(n))
    )
    edge_changes = [*edges_added, *edges_removed, *relabelled]
    relinked = {end for change in edge_changes for end in change[:2]}
    return GraphDiff(
        removed=removed,
        added=added,
        renamed=renamed,
        changed=changed,
        edges_added=edges_added,
        edges_removed=edges_removed,
        edges_relation_changed=relabelled,
        citers=_citers(
            old,
            new,
            old_attrs,
            set(removed) | set(mapping),
            mapping,
            set(old_files.values()),
            set(new_files.values()),
        ),
        dependents=_dependents(old_graph, gone, True) + _dependents(new_graph, altered, False),
        dependents_over_flow=_over_flow(old_graph, gone, True)
        + _over_flow(new_graph, altered, False),
        new_cycles=new_graph.cycles_outside(known),
        detached=detached,
        text_only=[
            c.new_id
            for c in changed
            if c.new_id not in relinked and any(f == "text" for f, _, _ in c.fields)
        ],
        text_not_compared=[
            n for o, n in pairs if not _same_scheme(_digest(old_attrs[o]), _digest(new_attrs[n]))
        ],
        old_attrs=old_attrs,
        new_attrs=new_attrs,
    )
