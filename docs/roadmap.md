# Roadmap

This page says what is planned for proseDAG, in which order, and what stays out. It gives no dates. The [tracking issue](https://github.com/prosedag/prosedag/issues/166) shows the current state, and the [changelog](../CHANGELOG.md) lists what is done.

## What does not change

- **The Markdown files are the source of truth.** Every output is derived from them. No command changes them.
- **One engine, thin outputs.** Every command and every export uses the same parser and the same graph. An output only writes down what they found. It does not read the document again with rules of its own.
- **Few dependencies.** The core needs Python and `markdown-it-py`. It runs as a package or as one file.
- **Same input, same output.** A command gives the same result on every run. The core calls no AI model and needs no network.

## Is it useful?

That is not shown yet. proseDAG can check that a graph is sound. No measurement shows so far that the graph helps a person or an agent to find mistakes, or to answer questions, better than plain text and a search do. The steps below make the tool complete enough to measure this. The experiments come after them.

## Then: agents without a shell

- **MCP server** ([#164](https://github.com/prosedag/prosedag/issues/164)). Lets chat apps and assistants that cannot run a command query a workspace. It only reads, and it holds no graph logic of its own, so its answers are those of the command line. It comes after the search and query options, so that the tools it offers are stable.

## Later: experiments

When the commands exist, measure whether the graph helps people and agents. These rules hold before the first run:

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
