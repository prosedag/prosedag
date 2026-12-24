# Rules for changing proseDAG

proseDAG is a Python command-line tool that reads structured Markdown as a directed acyclic graph and checks it.

## Setup

- Use Python 3.10 or later, in a virtual environment. Run `pip install -e ".[dev]"` from the root of the repo.
- If a second checkout or worktree uses the same environment, set `PYTHONPATH` to its root. The editable install points at the first checkout, so Python can import the wrong code.

## Checks

Run all of these from the root of the repo before you open a pull request. CI runs the same commands.

```bash
ruff check .
mypy
python -m pytest tests/ -q -n auto
python scripts/build_amalgam.py --verify
python scripts/build_conformance.py --verify
```

## Order of truth

- Trust the [specification](docs/specification.md) first, then the tests, then the code, then the other docs.
- Start a change of language behaviour in the specification. Add a row to its [decision history](docs/specification.md#appendix-decision-history), with a new short key that names the change.

## Generated files

Never edit these files by hand. Change the source, then run the command.

- `standalone/prosedag_cli.py` is built from `prosedag/`: run `python scripts/build_amalgam.py`.
- `tests/conformance/spec_examples.json` is built from the examples in the specification and in `docs/conformance/`: run `python scripts/build_conformance.py`.

## Tests

- Add a regression test for each fix. Run it without the fix and see it fail.
- Test language behaviour with a [conformance example](docs/conformance/README.md). Use a unit test only for what an example cannot check, such as the text and line of a message, command output and internals.
- A second parser in `tests/reference/` runs every example too. If it disagrees with an example, read [its rules](tests/reference/README.md) before you change it.
- Parametrize similar cases.
- Record a known bug that you do not fix as a strict xfail test in `tests/test_known_bugs.py`. A fix deletes that test.

## Code comments and docs

- Cite a rule of the specification by its ID with the slug, as in `S9 [supersession]`.
- Write in plain English. Do not cite an ID, a path or a decision that a reader of this repo cannot look up.

## Pull requests

- Make one fix in each pull request. Write `Fixes #N` with the issue number.
- Say what changes for users.
- A change that users can notice adds a line under *Unreleased* in `CHANGELOG.md`.
- Show that the test fails without the fix.

## Where to look

- [Architecture](docs/architecture.md): the layers of the code, how they connect, and output formats.
- [Testing](docs/testing.md): how to run and list the tests.
- [Extension guide](docs/extension_guide.md): how to write a parser, and the single-file script.
- [Code audit criteria](docs/code_audit_criteria.md): the rules that a review applies.
- [The proseDAG skill](skills/prosedag/SKILL.md): how to use the tool, not how to change it.
- [Experiments](https://github.com/prosedag/prosedag-experiments) and [datasets](https://github.com/prosedag/prosedag-datasets): separate repositories. Read the [guide for experiments](https://github.com/prosedag/prosedag-experiments/blob/main/AGENTS.md) before you plan a study.
