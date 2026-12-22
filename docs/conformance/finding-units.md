# S22 [`finding-units`] - What one finding is

Conformance examples for S22 [`finding-units`] in the [ProseDAG specification](../specification.md). The spec shows the plain case, `finding-units-1`; this file holds the others, from `finding-units-2`. Each example is an input, an optional config and the output a conforming implementation produces; [README.md](README.md) explains the format.

One edge written with and without a missing file part is one edge and two findings, one per code (S22 [finding-units]; EC6 [file-qualified-citation], item 1).

```markdown
**Claim (A):** a [-> other.md#@claim:ghost (supports)] [-> @claim:ghost (supports)].
```

```json expected
{
  "nodes": {
    "@claim:a": {"type": "Claim", "topic": "A", "line": 1}
  },
  "edges": [["@claim:a", "@claim:ghost", "supports"]],
  "refs": {
    "other.md#@claim:ghost": [[1, "@claim:a"]],
    "@claim:ghost": [[1, "@claim:a"]]
  },
  "check": ["E_FILE_NOT_FOUND", "E_TARGET_NOT_FOUND"]
}
```
