# Roadmap

This page says what is planned for proseDAG, in which order, and what stays out. It gives no dates. The [issues of prosedag-experiments](https://github.com/prosedag/prosedag-experiments/issues) show the planned studies, and the [changelog](../CHANGELOG.md) lists what is done.

## What does not change

- **The Markdown files are the source of truth.** Every output is derived from them. No command changes them.
- **One engine, thin outputs.** Every command and every export uses the same parser and the same graph. An output only writes down what they found. It does not read the document again with rules of its own.
- **Few dependencies.** The core needs Python and `markdown-it-py`. It runs as a package or as one file.
- **Same input, same output.** A command gives the same result on every run. The core calls no AI model and needs no network.

## Is it useful?

That is not shown yet. proseDAG can check that a graph is sound. No measurement shows so far that the graph helps a person or an agent to find mistakes, or to answer questions, better than plain text and a search do. The experiments below are there to measure this. Four early experiments on a build from before v0.1.0 are [archived](https://github.com/prosedag/prosedag-experiments/tree/main/archive/pre-alpha-record). They do not settle it: the only one with a pass mark set beforehand showed no gain, and the others are exploratory.

## Later: experiments

When the commands exist, measure whether the graph helps people and agents. The work is in two separate repositories: [prosedag-experiments](https://github.com/prosedag/prosedag-experiments) for the studies and [prosedag-datasets](https://github.com/prosedag/prosedag-datasets) for the documents. These rules hold before the first run:

- The right answers come from real events, such as files that were changed together in real pull requests, or from people who have not seen the graph. They are never computed from the graph under test.
- One comparison uses plain text with search. Another uses the same setup with the edges of the graph switched off.
- Models, prompts, questions and the pass mark are fixed and committed before the run. Raw outputs are kept, and every setup runs several times.
- Results that show no benefit are published too.

## What stays out

| Request | Why not | What to do instead |
|---|---|---|
| A graphical editor | It would take most of the maintenance work. | Export Mermaid or JSON, and let another tool draw it. |
| Calls to an AI model in the core | The result would change from run to run and need a network. | Let the agent run outside and call proseDAG. |
| A database or a sync service | Git already gives history, review and sharing for Markdown files. | Keep the documents in Git. |

A language server, editor extensions and more graph formats are welcome as separate packages. A package can add an export format without a change here: see the [extension guide](extension_guide.md).
