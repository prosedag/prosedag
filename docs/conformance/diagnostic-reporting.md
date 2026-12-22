# S21 [`diagnostic-reporting`] - Diagnostic reporting

Conformance examples for S21 [`diagnostic-reporting`] in the [ProseDAG specification](../specification.md). The spec shows the plain case, `diagnostic-reporting-1`; this file holds the others, from `diagnostic-reporting-2`. Each example is an input, an optional config and the output a conforming implementation produces; [README.md](README.md) explains the format.

A citation of the citing node itself is a cycle of one, reported as `E_CYCLE`; the node has an edge, so it is not isolated (S21 [diagnostic-reporting]).

```markdown
**Claim (A):** a [-> @claim:a (supports)].
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1}
  },
  "edges": [["@claim:a", "@claim:a", "supports"]],
  "refs": {
    "@claim:a": [[1, "@claim:a"]]
  },
  "check": ["E_CYCLE"]
}
```
