#!/usr/bin/env python3
"""Validate per-skill use-case inventories (RM-030).

Mechanical authority for the inventory contract documented in
skills/authoring-skills/references/use-case-inventory-format.md. Imported by
validate_skill.py so direct validation, pre-commit, and CI cannot drift.

``validate_inventory(skill_dir)`` returns a list of error strings (empty when
the skill's ``references/use-cases.md`` and its SKILL.md link satisfy the
contract).
"""
import datetime
import json
import os
import re

MARKER = "*(none — dated gap below)*"
HEADER_RE = re.compile(r"^\|\s*#\s*\|\s*Use case\s*\|\s*Eval\s*\|\s*$")
SEPARATOR_RE = re.compile(
    r"^\|\s*:?-{3,}:?\s*\|\s*:?-{3,}:?\s*\|\s*:?-{3,}:?\s*\|\s*$")
LINK_RE = re.compile(r"\]\(references/use-cases\.md\)")
EVAL_ID_RE = re.compile(r"\beval\s+(\d+)\b")
COVERAGE_RE = re.compile(
    r"(\d+) mapped use cases / (\d+) total use cases = (\d+\.\d{2})% "
    r"inventory coverage by mapping\.")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
USE_CASE_LIST_RE = re.compile(
    r"\buse cases?\s+(\d+(?:(?:\s*,\s*|\s+and\s+|\s*/\s*)\d+)*)", re.I)


def _sections(text):
    sections = {}
    current = None
    buf = []
    for line in text.splitlines():
        match = re.match(r"^##\s+(.*?)\s*$", line)
        if match:
            if current is not None:
                sections[current] = "\n".join(buf)
            current = match.group(1)
            buf = []
        elif current is not None:
            buf.append(line)
    if current is not None:
        sections[current] = "\n".join(buf)
    return sections


def _parse_table(text, errors):
    lines = text.splitlines()
    header_idx = None
    for idx, line in enumerate(lines):
        if HEADER_RE.match(line):
            header_idx = idx
            break
    if header_idx is None:
        errors.append(
            "use-cases.md: inventory table header missing (expected "
            "'| # | Use case | Eval |')")
        return []
    if header_idx + 1 >= len(lines) or not SEPARATOR_RE.match(
            lines[header_idx + 1]):
        errors.append("use-cases.md: inventory table separator row missing or "
                      "malformed (expected '|---|---|---|')")
        return []
    rows = []
    idx = header_idx + 2
    while idx < len(lines) and lines[idx].strip().startswith("|"):
        line = lines[idx].strip()
        idx += 1
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) != 3:
            errors.append(
                f"use-cases.md: malformed table row (expected 3 columns): "
                f"{line}")
            continue
        num_text, use_case, eval_cell = cells
        if not re.fullmatch(r"\d+", num_text):
            errors.append(
                f"use-cases.md: table row number is not an integer: {num_text!r}")
            continue
        if not use_case:
            errors.append(f"use-cases.md: row {num_text} has empty use-case text")
        if not eval_cell:
            errors.append(f"use-cases.md: row {num_text} has an empty Eval cell")
            continue
        rows.append((int(num_text), use_case, eval_cell))
    if not rows:
        errors.append("use-cases.md: inventory table has no use-case rows")
    return rows


def _load_evals(skill_dir, errors):
    path = os.path.join(skill_dir, "evals", "evals.json")
    if not os.path.isfile(path):
        errors.append("use-cases.md: cannot check eval IDs — "
                      "evals/evals.json missing")
        return None
    try:
        data = json.load(open(path, encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        errors.append(f"use-cases.md: cannot read evals/evals.json: {exc}")
        return None
    return {str(e.get("id")): e for e in data.get("evals", [])}


def _parse_gap_bullets(section_text):
    bullets = []
    current = None
    for line in section_text.splitlines():
        if re.match(r"^\s*-\s+", line):
            if current is not None:
                bullets.append("\n".join(current))
            current = [line]
        elif current is not None and line.strip():
            current.append(line)
    if current is not None:
        bullets.append("\n".join(current))
    dated_rows = set()
    for bullet in bullets:
        match = re.match(r"^\s*-\s+(\d{4}-\d{2}-\d{2})\b", bullet)
        if not match or not ISO_DATE_RE.match(match.group(1)):
            continue
        try:
            datetime.date.fromisoformat(match.group(1))
        except ValueError:
            continue
        for group in USE_CASE_LIST_RE.findall(bullet):
            for num in re.findall(r"\d+", group):
                dated_rows.add(int(num))
    return dated_rows


def _validate_exemption(section_text, unmapped, errors):
    fields = {}
    current = None
    for line in section_text.splitlines():
        match = re.match(
            r"^\s*-\s*(Date|Use cases|Reason|Review)\s*:\s*(.*)$", line)
        if match:
            current = match.group(1)
            fields[current] = match.group(2).strip()
        elif current is not None and line.strip():
            fields[current] = (fields[current] + " " + line.strip()).strip()

    for key in ("Date", "Use cases", "Reason", "Review"):
        if key not in fields or not fields[key]:
            errors.append(f"use-cases.md: Exemption missing non-empty '{key}'")

    dates = {}
    for key in ("Date", "Review"):
        value = fields.get(key, "")
        if value:
            if not ISO_DATE_RE.match(value):
                errors.append(
                    f"use-cases.md: Exemption '{key}' is not an ISO date: {value!r}")
            else:
                try:
                    dates[key] = datetime.date.fromisoformat(value)
                except ValueError:
                    errors.append(
                        f"use-cases.md: Exemption '{key}' is not a valid date: "
                        f"{value!r}")
    if "Date" in dates and "Review" in dates and dates["Review"] < dates["Date"]:
        errors.append(
            "use-cases.md: Exemption 'Review' date is earlier than 'Date'")

    listed = fields.get("Use cases", "")
    if listed:
        nums = sorted(int(n) for n in re.findall(r"\d+", listed))
        expected = sorted(unmapped)
        if nums != expected:
            errors.append(
                "use-cases.md: Exemption 'Use cases' must list exactly the "
                f"unmapped row numbers {expected}, got {nums}")


def validate_inventory(skill_dir):
    """Return inventory-contract errors for one skill directory."""
    errors = []
    skill_md = os.path.join(skill_dir, "SKILL.md")
    if os.path.isfile(skill_md):
        skill_text = open(skill_md, encoding="utf-8").read()
        if not LINK_RE.search(skill_text):
            errors.append(
                "SKILL.md missing a Markdown link to references/use-cases.md")

    inv_path = os.path.join(skill_dir, "references", "use-cases.md")
    if not os.path.isfile(inv_path):
        errors.append(
            "references/use-cases.md missing (library rule: every skill "
            "carries a use-case inventory)")
        return errors

    text = open(inv_path, encoding="utf-8").read()
    sections = _sections(text)

    rows = _parse_table(text, errors)
    expected_num = 1
    for num, _use_case, _eval_cell in rows:
        if num != expected_num:
            errors.append(
                "use-cases.md: row numbers must be sequential starting at 1 "
                f"(expected {expected_num}, got {num})")
        expected_num = num + 1

    evals_by_id = _load_evals(skill_dir, errors)

    mapped_rows, unmapped_rows = [], []
    for num, _use_case, eval_cell in rows:
        ids = [int(m) for m in EVAL_ID_RE.findall(eval_cell)]
        if not ids:
            if eval_cell.strip() != MARKER:
                errors.append(
                    f"use-cases.md: row {num} is unmapped — its Eval cell "
                    f"must be the exact marker {MARKER!r}")
            unmapped_rows.append(num)
            continue
        mapped_rows.append(num)
        if evals_by_id is None:
            continue
        deferred = False
        for eval_id in ids:
            entry = evals_by_id.get(str(eval_id))
            if entry is None:
                errors.append(
                    f"use-cases.md: row {num} references unknown eval ID "
                    f"{eval_id} (not in evals/evals.json)")
                continue
            if entry.get("deferred") is True:
                deferred = True
        if deferred and "deferred" not in eval_cell.lower():
            errors.append(
                f"use-cases.md: row {num} maps a deferred eval without the "
                "'deferred' label")

    total = len(rows)
    mapped = len(mapped_rows)

    matches = COVERAGE_RE.findall(text)
    if len(matches) != 1:
        errors.append(
            "use-cases.md: coverage statement must appear exactly once in "
            "the form 'M mapped use cases / N total use cases = P% "
            "inventory coverage by mapping.'")
    else:
        m_text, n_text, p_text = matches[0]
        m_val, n_val = int(m_text), int(n_text)
        if total and (m_val != mapped or n_val != total):
            errors.append(
                f"use-cases.md: coverage statement says {m_val}/{n_val} but "
                f"the table has {mapped}/{total}")
        if total:
            expected_p = f"{100 * mapped / total:.2f}"
            if p_text != expected_p:
                errors.append(
                    f"use-cases.md: coverage statement percentage {p_text}% "
                    f"does not match {mapped}/{total} = {expected_p}%")

    if unmapped_rows:
        gaps_section = sections.get("Known gaps (dated)")
        if gaps_section is None:
            errors.append(
                "use-cases.md: unmapped row(s) "
                f"{unmapped_rows} require a '## Known gaps (dated)' section")
        else:
            dated_rows = _parse_gap_bullets(gaps_section)
            for num in unmapped_rows:
                if num not in dated_rows:
                    errors.append(
                        f"use-cases.md: unmapped row {num} requires a dated "
                        "bullet under '## Known gaps (dated)' naming "
                        f"'use case {num}'")

    boundary = sections.get("Boundary notes")
    if boundary is None or not boundary.strip():
        errors.append(
            "use-cases.md: '## Boundary notes' section is required and must "
            "be non-empty")

    below = total > 0 and mapped * 5 < total * 4
    exemption = sections.get("Exemption")
    if below:
        if exemption is None:
            errors.append(
                "use-cases.md: coverage is below 80% and requires a "
                "'## Exemption' section")
        else:
            _validate_exemption(exemption, unmapped_rows, errors)
    elif exemption is not None:
        errors.append(
            "use-cases.md: coverage is at or above 80% — remove the stale "
            "'## Exemption' section")

    return errors
