#!/usr/bin/env python3
"""Hermetic tests for per-skill use-case inventories (RM-030).

Run: python3 skills/authoring-skills/scripts/test_use_case_inventories.py
Exit 0 = the public validator enforces the inventory contract, the durable
format guide documents it, and the repository ledger matches the sweep.

No model, no network: every fixture is a throwaway temp directory.
"""
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILLS_ROOT = os.path.dirname(os.path.dirname(HERE))
GUIDE = os.path.join(
    HERE, "..", "references", "use-case-inventory-format.md")

_SPEC = importlib.util.spec_from_file_location(
    "validate_skill", os.path.join(HERE, "validate_skill.py"))
validate_skill = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(validate_skill)

MARKER = "*(none — dated gap below)*"
COVERAGE_RE = re.compile(
    r"^(\d+) mapped use cases / (\d+) total use cases = (\d+\.\d{2})% "
    r"inventory coverage by mapping\.$", re.M)
EVAL_ID_RE = re.compile(r"\beval\s+(\d+)\b")

SKILL_MD = (
    "---\nname: {name}\ndescription: use-case inventory validation fixture skill\n"
    "---\n\n# Test\n\nSee [references/use-cases.md](references/use-cases.md).\n"
)


def _ev(eid, deferred=False):
    entry = {"id": eid, "prompt": "p", "expected_behavior": ["x"]}
    if deferred:
        entry["deferred"] = True
    return entry


def _inventory(rows, coverage=None, gaps=None, exemption=None,
               boundary="- Sibling routing lives outside this fixture."):
    """Build an inventory document from (number, use_case, eval_cell) rows."""
    mapped = sum(1 for _, _, cell in rows if EVAL_ID_RE.search(cell))
    total = len(rows)
    if coverage is None:
        coverage = (
            f"{mapped} mapped use cases / {total} total use cases = "
            f"{100 * mapped / total:.2f}% inventory coverage by mapping."
        )
    lines = [
        "# Use cases — the inventory this skill serves",
        "",
        "Resolved against this skill's own directory — not the project's. "
        "A mapping is structural, not a claim that an eval ran or passed.",
        "",
        "## Contents",
        "",
        "- The inventory (with eval mappings)",
        "- Coverage math",
        "- Known gaps (dated)",
        "- Exemption",
        "- Boundary notes",
        "",
        "## The inventory",
        "",
        "| # | Use case | Eval |",
        "|---|---|---|",
    ]
    for num, use_case, cell in rows:
        lines.append(f"| {num} | {use_case} | {cell} |")
    lines += ["", "## Coverage math", "", coverage, ""]
    if gaps is not None:
        lines += ["## Known gaps (dated)", "", gaps, ""]
    if exemption is not None:
        lines += ["## Exemption", "", exemption, ""]
    lines += ["## Boundary notes", "", boundary, ""]
    return "\n".join(lines)


def _make_skill(name, evals, inventory, link=True):
    root = tempfile.mkdtemp(prefix="uc-inv-")
    d = os.path.join(root, name)
    os.makedirs(os.path.join(d, "evals"))
    os.makedirs(os.path.join(d, "references"))
    skill_text = SKILL_MD.format(name=name)
    if not link:
        skill_text = skill_text.replace(
            "See [references/use-cases.md](references/use-cases.md).", "No link.")
    with open(os.path.join(d, "SKILL.md"), "w", encoding="utf-8") as fh:
        fh.write(skill_text)
    with open(os.path.join(d, "evals", "evals.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"evals": evals}, fh)
    if inventory is not None:
        with open(os.path.join(d, "references", "use-cases.md"), "w",
                  encoding="utf-8") as fh:
            fh.write(inventory)
    return root, d


def _errors(name, evals, inventory, link=True):
    root, d = _make_skill(name, evals, inventory, link)
    try:
        errors, _warnings = validate_skill.validate(d)
        return errors
    finally:
        shutil.rmtree(root)


def test_mapped_rows_and_multiple_evals_compute_coverage():
    inv = _inventory([
        (1, "A case covered by two evals", "eval 1; eval 2"),
        (2, "A case covered by one eval", "eval 3"),
    ])
    errors = _errors("acme", [_ev(1), _ev(2), _ev(3)], inv)
    assert errors == [], errors


def test_exact_eighty_percent_passes():
    inv = _inventory(
        [(1, "mapped a", "eval 1"), (2, "mapped b", "eval 2"),
         (3, "mapped c", "eval 3"), (4, "mapped d", "eval 4"),
         (5, "unmapped e", MARKER)],
        gaps="- 2026-12-31 — use case 5: no current eval covers this behavior.",
    )
    errors = _errors("acme", [_ev(1), _ev(2), _ev(3), _ev(4)], inv)
    assert errors == [], errors


def test_unknown_eval_id_fails():
    inv = _inventory([(1, "mapped", "eval 1"), (2, "missing", "eval 99")])
    errors = _errors("acme", [_ev(1)], inv)
    assert any("99" in e and "unknown eval" in e for e in errors), errors


def test_non_sequential_row_fails():
    inv = _inventory([(1, "mapped a", "eval 1"), (3, "mapped b", "eval 2")])
    errors = _errors("acme", [_ev(1), _ev(2)], inv)
    assert any("sequential" in e.lower() for e in errors), errors


def test_coverage_statement_mismatch_fails():
    inv = _inventory(
        [(1, "mapped a", "eval 1"), (2, "mapped b", "eval 2")],
        coverage="2 mapped use cases / 2 total use cases = 50.00% "
                 "inventory coverage by mapping.",
    )
    errors = _errors("acme", [_ev(1), _ev(2)], inv)
    assert any("coverage" in e.lower() for e in errors), errors


def test_unmapped_row_requires_dated_gap():
    inv = _inventory([
        (1, "mapped", "eval 1"),
        (2, "unmapped", MARKER),
    ])
    errors = _errors("acme", [_ev(1)], inv)
    assert any("dated" in e.lower() or "known gaps" in e.lower()
               for e in errors), errors
    inv_undated = _inventory(
        [(1, "mapped", "eval 1"), (2, "unmapped", MARKER)],
        gaps="- use case 2: no date on this gap.",
    )
    errors = _errors("acme", [_ev(1)], inv_undated)
    assert any("dated" in e.lower() or "known gaps" in e.lower()
               for e in errors), errors


def test_boundary_notes_required():
    inv = _inventory([(1, "mapped", "eval 1")], boundary="   ")
    errors = _errors("acme", [_ev(1)], inv)
    assert any("boundary notes" in e.lower() for e in errors), errors
    inv_missing = _inventory([(1, "mapped", "eval 1")])
    inv_missing = inv_missing.split("## Boundary notes")[0]
    errors = _errors("acme", [_ev(1)], inv_missing)
    assert any("boundary notes" in e.lower() for e in errors), errors


def test_below_eighty_without_exemption_fails():
    inv = _inventory(
        [(1, "mapped a", "eval 1"), (2, "mapped b", "eval 2"),
         (3, "unmapped c", MARKER)],
        gaps="- 2026-12-31 — use case 3: no current eval covers this behavior.",
    )
    errors = _errors("acme", [_ev(1), _ev(2)], inv)
    assert any("exemption" in e.lower() for e in errors), errors


def test_valid_exemption_passes():
    exemption = (
        "- Date: 2026-12-31\n"
        "- Use cases: 3\n"
        "- Reason: the live workflow is outside this inventory-only sweep.\n"
        "- Review: 2027-03-01"
    )
    inv = _inventory(
        [(1, "mapped a", "eval 1"), (2, "mapped b", "eval 2"),
         (3, "unmapped c", MARKER)],
        gaps="- 2026-12-31 — use case 3: no current eval covers this behavior.",
        exemption=exemption,
    )
    errors = _errors("acme", [_ev(1), _ev(2)], inv)
    assert errors == [], errors


def test_exemption_must_cover_exact_unmapped_rows():
    exemption = (
        "- Date: 2026-12-31\n"
        "- Use cases: 2\n"
        "- Reason: the live workflow is outside this inventory-only sweep.\n"
        "- Review: 2027-03-01"
    )
    inv = _inventory(
        [(1, "mapped", "eval 1"), (2, "unmapped a", MARKER),
         (3, "unmapped b", MARKER)],
        gaps=("- 2026-12-31 — use case 2: no eval.\n"
              "- 2026-12-31 — use case 3: no eval."),
        exemption=exemption,
    )
    errors = _errors("acme", [_ev(1)], inv)
    assert any("use cases" in e.lower() for e in errors), errors


def test_exemption_does_not_waive_other_errors():
    exemption = (
        "- Date: 2026-12-31\n"
        "- Use cases: 3\n"
        "- Reason: the live workflow is outside this inventory-only sweep.\n"
        "- Review: 2027-03-01"
    )
    inv = _inventory(
        [(1, "mapped a", "eval 1"), (2, "bad mapping", "eval 99"),
         (3, "unmapped c", MARKER)],
        gaps="- 2026-12-31 — use case 3: no current eval covers this behavior.",
        exemption=exemption,
    )
    errors = _errors("acme", [_ev(1)], inv)
    assert any("99" in e and "unknown eval" in e for e in errors), errors


def test_stale_exemption_fails():
    exemption = (
        "- Date: 2026-12-31\n"
        "- Use cases: 1\n"
        "- Reason: stale waiver left behind after coverage improved.\n"
        "- Review: 2027-03-01"
    )
    inv = _inventory([(1, "mapped", "eval 1")], exemption=exemption)
    errors = _errors("acme", [_ev(1)], inv)
    assert any("exemption" in e.lower() for e in errors), errors


def test_deferred_mapping_requires_label():
    inv = _inventory([(1, "deferred case", "eval 1")])
    errors = _errors("acme", [_ev(1, deferred=True)], inv)
    assert any("deferred" in e.lower() for e in errors), errors
    inv_labeled = _inventory([(1, "deferred case", "eval 1 (deferred)")])
    errors = _errors("acme", [_ev(1, deferred=True)], inv_labeled)
    assert errors == [], errors


def test_missing_inventory_and_link_fail():
    inv = _inventory([(1, "mapped", "eval 1")])
    errors = _errors("acme", [_ev(1)], inv, link=False)
    assert any("use-cases.md" in e for e in errors), errors
    errors = _errors("acme", [_ev(1)], None)
    assert any("use-cases.md" in e for e in errors), errors


def test_format_guide_documents_contract():
    assert os.path.isfile(GUIDE), f"format guide missing: {GUIDE}"
    text = open(GUIDE, encoding="utf-8").read()
    for needle in (
        "| # | Use case | Eval |",
        "inventory coverage by mapping",
        "M * 5 >= N * 4",
        "deferred",
        "## Known gaps (dated)",
        "## Exemption",
        "## Boundary notes",
        "*(none — dated gap below)*",
        "validate_skill.py",
        "80%",
    ):
        assert needle in text, f"format guide missing {needle!r}"


EXPECTED_COVERAGE = {
    "auditing-accessibility": (4, 4),
    "auditing-supply-chain": (5, 5),
    "authoring-skills": (3, 3),
    "capturing-ui-evidence": (3, 3),
    "correcting-ui": (6, 6),
    "debugging-test-failures": (5, 5),
    "deploying-to-azure-swa": (3, 3),
    "deploying-with-supabase": (3, 3),
    "designing-architecture": (4, 4),
    "designing-cicd": (3, 3),
    "facilitating-product-vision": (5, 5),
    "handling-security-incidents": (5, 5),
    "implementing-features": (10, 10),
    "managing-github-issues": (2, 3),
    "modeling-threats": (6, 7),
    "observing-runs": (2, 3),
    "optimizing-model-routing": (3, 3),
    "refining-issue-acceptance": (4, 4),
    "releasing-a-version": (3, 3),
    "reviewing-code": (5, 5),
    "reviewing-security": (8, 8),
    "securing-ci": (3, 3),
    "sourcing-external-skills": (7, 7),
    "triaging-requirements": (3, 3),
    "validating-against-official-docs": (3, 3),
    "validating-ui": (2, 2),
    "writing-e2e-tests": (4, 4),
    "writing-integration-tests": (4, 4),
    "writing-unit-tests": (4, 4),
}


def test_repository_inventory_ledger():
    skills = sorted(
        d for d in os.listdir(SKILLS_ROOT)
        if os.path.isdir(os.path.join(SKILLS_ROOT, d)))
    assert len(skills) == 29, len(skills)
    assert sorted(EXPECTED_COVERAGE) == skills, sorted(EXPECTED_COVERAGE)
    exemptions = []
    for name in skills:
        skill_dir = os.path.join(SKILLS_ROOT, name)
        inv_path = os.path.join(skill_dir, "references", "use-cases.md")
        skill_md = os.path.join(skill_dir, "SKILL.md")
        assert os.path.isfile(inv_path), f"missing inventory: {name}"
        assert "(references/use-cases.md)" in open(
            skill_md, encoding="utf-8").read(), f"missing link: {name}"
        errors, _warnings = validate_skill.validate(skill_dir)
        assert errors == [], (name, errors)
        text = open(inv_path, encoding="utf-8").read()
        match = COVERAGE_RE.search(text)
        assert match, f"canonical coverage sentence missing: {name}"
        mapped, total = int(match.group(1)), int(match.group(2))
        assert (mapped, total) == EXPECTED_COVERAGE[name], (
            name, (mapped, total), EXPECTED_COVERAGE[name])
        assert f"{100 * mapped / total:.2f}" == match.group(3), name
        if re.search(r"^## Exemption$", text, re.M):
            exemptions.append(name)
    assert sorted(exemptions) == ["managing-github-issues", "observing-runs"], (
        exemptions)
    at_or_above = [
        name for name, (mapped, total) in EXPECTED_COVERAGE.items()
        if mapped * 5 >= total * 4
    ]
    assert len(at_or_above) == 27, at_or_above


def main():
    tests = [
        test_mapped_rows_and_multiple_evals_compute_coverage,
        test_exact_eighty_percent_passes,
        test_unknown_eval_id_fails,
        test_non_sequential_row_fails,
        test_coverage_statement_mismatch_fails,
        test_unmapped_row_requires_dated_gap,
        test_boundary_notes_required,
        test_below_eighty_without_exemption_fails,
        test_valid_exemption_passes,
        test_exemption_must_cover_exact_unmapped_rows,
        test_exemption_does_not_waive_other_errors,
        test_stale_exemption_fails,
        test_deferred_mapping_requires_label,
        test_missing_inventory_and_link_fail,
        test_format_guide_documents_contract,
        test_repository_inventory_ledger,
    ]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {t.__name__}: {e}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
