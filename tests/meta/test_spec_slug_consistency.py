"""
Meta-test: spec and audit-rule citations use registered `ID [slug]` pairs (T3).

R12 [audit-searchability]: a citation that names a unit by ordinal alone goes
stale on renumbering, and a bare section or form number cannot be grepped back
to the unit it means.

Registry: the spec and the audit criteria. Every normative unit is defined once in
docs/specification.md as `**S9 [`supersession`]**` (ordinal, then slug in
backticks), and every audit rule (R and P) once in docs/code_audit_criteria.md as
`**P2 [`verdict-integrity`] - Title.**` (the bold span goes on past the slug).
Citations everywhere else write `ID [slug]`. The slug is the identity; the ordinal
is a hint that must match the registry. An `R` or `P` label without a slug is not
a citation and is not checked.

Checks, per scanned file:
- every `ORD [slug]` names a slug in the registry, with the ordinal the registry
  gives it (a stale ordinal after a renumber fails);
- no bare `§n`, `section n` (also wrapped before the number), `Form n.n`, `FR-n`
  or `EC-n` outside the spec (the spec's own section numbers are headings, not
  citations).

Exempt from the spelled-out form only: a doc's references to its own sections
(`_OWN_SECTIONS`, by file and number) and `format.md section n`. The samples use
`§` for their own sections, so only `section n` and `Form n.n` are checked there.

Scope and plan: local_docs/archived/pass1/naming_and_spec_cleanup.md Part B and Part D (T3).
standalone/prosedag_cli.py is excluded (generated), and so is this file (canary text).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_THIS_FILE = Path(__file__).resolve()
_SPEC = _REPO_ROOT / "docs" / "specification.md"
_AUDIT = _REPO_ROOT / "docs" / "code_audit_criteria.md"
_EXCLUDED = frozenset({_REPO_ROOT / "standalone" / "prosedag_cli.py", _THIS_FILE})

_SCAN_GLOBS = (
    "prosedag/**/*.py",
    "tests/**/*.py",
    "tests/**/*.md",
    "docs/**/*.md",
    "skills/**/*.md",
    "README.md",
    "scripts/*.py",
    "samples/**/*.md",
)

# **S9 [`supersession`]**: a registry definition in the spec.
_DEFINITION = re.compile(r"\*\*([A-Z]{1,2}\d+) \[`([a-z0-9-]+)`\]\*\*")
# **P2 [`verdict-integrity`] ...**: a registry definition in the audit criteria.
_AUDIT_DEFINITION = re.compile(r"^\*\*([RP]\d+) \[`([a-z0-9-]+)`\]", re.MULTILINE)
# S9 [supersession] or S9 [`supersession`]: a citation, in the spec or anywhere else.
# The slug may wrap to the next line: after the ID's line ends (optionally closing a
# string literal), and after the next line's indent, an optional comment or quote
# marker (`#`, `>`) and an optional string opening (`"`, `r"`, `f'`, ...).
_CITATION = re.compile(
    r"\b((?:FR|EC|F|P|R|S|X)\d+)"
    r"(?: |[ \t]*[\"']?[ \t]*\n[ \t]*(?:[#>][ \t]*)?(?:[rfb]?[\"'])?)"
    r"\[`?([a-z0-9-]+)`?\]"
)
# Space between the words of a citation, or a line break as _CITATION reads one.
_GAP = r"(?:[ \t]+|[ \t]*[\"']?[ \t]*\n[ \t]*(?:[#>][ \t]*)?(?:[rfb]?[\"'])?)"
_FORM = r"\bForms? 2\.[1-6]\b"
_SPELLED = rf"\b[Ss]ections?{_GAP}(?P<section>\d+(?:\.\d+)*)"
_BARE = re.compile(rf"§|{_FORM}|\bFR-\d|\bEC-\d|{_SPELLED}")
_SAMPLE_BARE = re.compile(rf"{_FORM}|{_SPELLED}")
# The text just before `section n` that makes it a section of format.md.
_FORMAT_MD = re.compile(rf"format\.md`?,?(?:{_GAP})?\(?\Z")
# The section numbers each of these files uses for sections that are not the spec's.
_OWN_SECTIONS = {
    "docs/syntax_guide.md": frozenset({"3", "6"}),
    # The sections of the standalone script.
    "docs/extension_guide.md": frozenset({"2", "4"}),
    # A section of the authoring guide, named after its link.
    "docs/roadmap.md": frozenset({"5"}),
    "samples/argument.md": frozenset({"1", "3", "4"}),
}


@dataclass(frozen=True)
class Violation:
    line: int
    problem: str


def _definitions(spec_text: str) -> list[tuple[str, str]]:
    """(ordinal, slug) for every registry definition, in spec order."""
    return _DEFINITION.findall(spec_text)


def _violations(
    text: str, registry: dict[str, str], *, allow_bare: bool, name: str = ""
) -> list[Violation]:
    """The bad citations of `text`; `name` is its repo-relative path, which
    decides the bare forms checked and the exemptions."""
    found: list[Violation] = []
    # Over the whole text, so a wrapped citation is read; its line is the ID's line.
    for m in _CITATION.finditer(text):
        ordinal, slug = m.groups()
        lineno = text.count("\n", 0, m.start()) + 1
        if slug not in registry:
            found.append(Violation(lineno, f"unknown slug [{slug}]"))
        elif registry[slug] != ordinal:
            found.append(
                Violation(lineno, f"{ordinal} [{slug}] should be {registry[slug]} [{slug}]")
            )
    if not allow_bare:
        bare = _SAMPLE_BARE if name.startswith("samples/") else _BARE
        own = _OWN_SECTIONS.get(name, frozenset())
        for match in bare.finditer(text):
            section = match.group("section")
            if section is not None and (
                section in own or _FORMAT_MD.search(text, 0, match.start())
            ):
                continue
            lineno = text.count("\n", 0, match.start()) + 1
            found.append(Violation(lineno, f"bare citation {match.group(0)!r}: cite as ID [slug]"))
    return sorted(found, key=lambda v: v.line)


def _scanned_files() -> list[Path]:
    files = {p for pattern in _SCAN_GLOBS for p in _REPO_ROOT.glob(pattern) if p.is_file()}
    return sorted(p for p in files if p not in _EXCLUDED)


_FILES = _scanned_files()
_DEFS = _definitions(_SPEC.read_text(encoding="utf-8"))
_AUDIT_DEFS = _AUDIT_DEFINITION.findall(_AUDIT.read_text(encoding="utf-8"))
_ALL_DEFS = _DEFS + _AUDIT_DEFS
_REGISTRY = {slug: ordinal for ordinal, slug in _ALL_DEFS}


def test_discovery_is_non_empty() -> None:
    assert len(_FILES) >= 20, f"only {len(_FILES)} files scanned"
    assert _SPEC in _FILES
    for name in (
        "README.md",
        "prosedag/linter.py",
        "skills/prosedag/SKILL.md",
        "scripts/conformance_reader.py",
        "samples/argument.md",
        "tests/reference/README.md",
        "tests/test_linter.py",
    ):
        assert _REPO_ROOT / name in _FILES, f"{name} is not scanned"


def test_registry_is_well_formed() -> None:
    assert len(_DEFS) >= 30, f"only {len(_DEFS)} registry definitions in the spec"
    assert len(_AUDIT_DEFS) >= 21, f"only {len(_AUDIT_DEFS)} rule definitions in the audit criteria"
    # Across both documents: the merged registry would hide a repeated slug.
    slugs = [slug for _, slug in _ALL_DEFS]
    ordinals = [ordinal for ordinal, _ in _ALL_DEFS]
    duplicate_slugs = sorted({s for s in slugs if slugs.count(s) > 1})
    duplicate_ordinals = sorted({o for o in ordinals if ordinals.count(o) > 1})
    assert not duplicate_slugs, f"slug defined twice: {duplicate_slugs}"
    assert not duplicate_ordinals, f"ordinal defined twice: {duplicate_ordinals}"


@pytest.mark.parametrize(
    "path", _FILES, ids=lambda p: p.relative_to(_REPO_ROOT).as_posix()
)
def test_citations_match_registry(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    name = path.relative_to(_REPO_ROOT).as_posix()
    found = _violations(text, _REGISTRY, allow_bare=path == _SPEC, name=name)
    report = [f"{name}:{v.line}: {v.problem}" for v in found]
    assert not found, "\n".join(report)


# Canaries: each checker must fire on a synthetic bad input, or a silent
# checker would pass every file.


def test_canary_unknown_slug_fires() -> None:
    found = _violations("See S9 [supersesion] here.", _REGISTRY, allow_bare=False)
    assert [v.problem for v in found] == ["unknown slug [supersesion]"]


@pytest.mark.parametrize(
    "wrap", ["\n    ", "\n    # ", "\n> ", ' "\n    "'], ids=["indent", "comment", "quote", "string"]
)
def test_canary_wrapped_citation_is_checked(wrap: str) -> None:
    """A citation wrapped between the ID and the slug is checked, on the ID's line."""
    found = _violations(f"Intro.\nSee S10{wrap}[supersession] here.", _REGISTRY, allow_bare=False)
    assert [(v.line, v.problem) for v in found] == [(2, "S10 [supersession] should be S9 [supersession]")]
    assert _violations(f"Intro.\nSee S9{wrap}[supersession] here.", _REGISTRY, allow_bare=False) == []


def test_canary_stale_ordinal_fires() -> None:
    found = _violations("See S10 [supersession] here.", _REGISTRY, allow_bare=False)
    assert [v.problem for v in found] == ["S10 [supersession] should be S9 [supersession]"]


@pytest.mark.parametrize("bare", ["§4.4", "(Form 2.6)", "FR-2", "EC-1"])
def test_canary_bare_citation_fires(bare: str) -> None:
    found = _violations(f"See {bare} for the rule.", _REGISTRY, allow_bare=False)
    assert len(found) == 1, found


@pytest.mark.parametrize(
    "bare",
    [
        "section 7",
        "Section 4.2",
        "sections 1 to 3",
        "section\n7.1",
        "section\n    # 7",
        "section\n> 5",
        'section "\n    "7',
        "specification.md section 7",
    ],
    ids=["plain", "dotted", "plural", "wrapped", "comment", "quote", "string", "other-file"],
)
def test_canary_spelled_out_section_fires(bare: str) -> None:
    found = _violations(f"Intro.\nSee {bare} for the rule.", _REGISTRY, allow_bare=False)
    assert [v.line for v in found] == [2], found


@pytest.mark.parametrize(
    "text",
    [
        "The next section has 7 rules.",
        "## Section\n\n1. item",
        "A crosssection 7 wide.",
        "format.md section 2",
        "docs/format.md section 5.",
        "format.md (sections 1 to 3)",
        "(`docs/format.md`, section 2)",
        "(format.md\n    section 1a)",
    ],
    ids=["no-number", "blank-line", "compound", "plain", "path", "paren", "backtick", "wrapped"],
)
def test_canary_text_that_is_no_section_citation_passes(text: str) -> None:
    assert _violations(text, _REGISTRY, allow_bare=False) == []


def test_canary_format_md_exempts_only_its_own_section() -> None:
    found = _violations("format.md section 2 and section 7.", _REGISTRY, allow_bare=False)
    assert [v.problem for v in found] == ["bare citation 'section 7': cite as ID [slug]"]


@pytest.mark.parametrize("name", sorted(_OWN_SECTIONS))
def test_canary_own_sections_are_exempt_and_others_fire(name: str) -> None:
    own = sorted(_OWN_SECTIONS[name])
    text = " ".join(f"See section {number}." for number in own)
    assert _violations(text, _REGISTRY, allow_bare=False, name=name) == []
    # The same text in any other file, and another number in this one, are citations.
    assert len(_violations(text, _REGISTRY, allow_bare=False, name="docs/x.md")) == len(own)
    for other in ("7", "7.1", f"{own[0]}.2"):
        assert len(_violations(f"See section {other}.", _REGISTRY, allow_bare=False, name=name)) == 1


@pytest.mark.parametrize("name", sorted(_OWN_SECTIONS))
def test_own_section_exemptions_are_used(name: str) -> None:
    """A number no reference uses any more is a hole: remove it."""
    text = (_REPO_ROOT / name).read_text(encoding="utf-8")
    used = {m.group("section") for m in re.finditer(_SPELLED, text)}
    assert _OWN_SECTIONS[name] <= used, f"unused exemption(s): {_OWN_SECTIONS[name] - used}"


def test_canary_samples_check_spelled_out_and_form_only() -> None:
    def problems(text: str) -> int:
        return len(_violations(text, _REGISTRY, allow_bare=False, name="samples/x.md"))

    assert problems("§1 Scope, FR-2 and EC-1.") == 0
    assert problems("See section 7.") == 1
    assert problems("The (Form 2.6) line.") == 1


@pytest.mark.parametrize(
    "name", ["prosedag/x.py", "tests/x.py", "docs/x.md", "scripts/x.py", "skills/x.md", "README.md"]
)
def test_canary_section_sign_and_spelled_out_fire_outside_samples(name: str) -> None:
    assert len(_violations("§7 and section 7.", _REGISTRY, allow_bare=False, name=name)) == 2


def test_canary_bare_citation_allowed_in_spec() -> None:
    assert _violations("Section 4 and §4.4 heading.", _REGISTRY, allow_bare=True) == []


def test_canary_valid_citations_pass() -> None:
    text = "Per S9 [supersession], F5 [typed-citation] and FR2 [id-collision] hold."
    assert _violations(text, _REGISTRY, allow_bare=False) == []


def test_canary_audit_rule_citations() -> None:
    def problems(text: str) -> list[str]:
        return [v.problem for v in _violations(text, _REGISTRY, allow_bare=False)]

    assert problems("P2 [gate-soundness]") == ["unknown slug [gate-soundness]"]
    assert problems("R2 [control-flow]") == ["R2 [control-flow] should be R1 [control-flow]"]
    assert problems("R12 [audit-searchability] and P2 [`verdict-integrity`], case P1.") == []


def test_canary_definition_parses() -> None:
    spec = "### 4.4 **S9 [`supersession`]** The Explicit Supersession Rule\n**Decision (X):** y"
    assert _definitions(spec) == [("S9", "supersession")]
