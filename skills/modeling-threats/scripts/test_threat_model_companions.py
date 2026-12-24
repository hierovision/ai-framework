#!/usr/bin/env python3
"""Deterministic tests for threat_model_companions.py (RM-085).

Run: python3 skills/modeling-threats/scripts/test_threat_model_companions.py
Exit 0 = bundled init/emit/check CLI enforces the fixed companion contract,
fails closed on every named defect class, and the skill wiring is mandatory.
"""
import copy
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
TOOL = HERE / "threat_model_companions.py"
SKILL_MD = SKILL_ROOT / "SKILL.md"
CONTRACT_MD = SKILL_ROOT / "references" / "artifact-contract.md"

REQUIRED_KEYS = [
    "schema", "project", "version", "date", "prose", "model_status",
    "triage_policy", "confidence", "components", "entry_points",
    "contract_dimensions", "properties_provided", "properties_disclaimed",
    "adversaries", "dependencies", "build_flags", "known_misuses",
    "known_non_findings", "downstream_responsibilities", "dispositions",
    "disposition_precedence", "open_questions",
]

DISPOSITIONS = [
    "VALID",
    "VALID-HARDENING",
    "OUT-OF-MODEL: trusted-input",
    "OUT-OF-MODEL: adversary-not-in-scope",
    "OUT-OF-MODEL: unsupported-component",
    "OUT-OF-MODEL: non-default-build",
    "OUT-OF-MODEL: dependency-contract",
    "BY-DESIGN: property-disclaimed",
    "KNOWN-NON-FINDING",
    "MODEL-GAP",
]

PRECEDENCE = [
    "KNOWN-NON-FINDING",
    "OUT-OF-MODEL: unsupported-component",
    "OUT-OF-MODEL: non-default-build",
    "OUT-OF-MODEL: dependency-contract",
    "OUT-OF-MODEL: trusted-input",
    "OUT-OF-MODEL: adversary-not-in-scope",
    "BY-DESIGN: property-disclaimed",
    "VALID",
    "VALID-HARDENING",
    "MODEL-GAP",
]

PROSE_TEXT = "# Demo threat model\n\nCanonical prose.\n"


def _tool():
    assert TOOL.is_file(), (
        "missing capability: skills/modeling-threats/scripts/"
        "threat_model_companions.py (deterministic init/emit/check CLI) "
        "does not exist"
    )
    return TOOL


def _run(script, *args):
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, timeout=60,
    )


def _run_json(script, *args):
    cp = _run(script, *args)
    try:
        data = json.loads(cp.stdout)
    except ValueError as exc:
        raise AssertionError(
            f"tool stdout is not machine-readable JSON: {cp.stdout!r} "
            f"stderr={cp.stderr!r} ({exc})"
        )
    return cp, data


def _fixture_facts():
    return {
        "schema": "threat-model/v1",
        "project": "demo",
        "version": "1.0 @ abc123",
        "date": "2026-12-24",
        "prose": {"path": "threat-model.md", "sha256": "0" * 64},
        "model_status": "unratified",
        "triage_policy": "strict",
        "confidence": {
            "documented": 4, "maintainer": 2, "assumption": 0, "inferred": 1,
        },
        "components": [
            {
                "name": "core",
                "scope": "in",
                "reachability_precondition": "reachable from input bytes",
                "provenance": {
                    "kind": "documented", "source": "README.md:1-3",
                },
            },
        ],
        "entry_points": [
            {
                "id": "parse",
                "component": "core",
                "parameters": [
                    {
                        "name": "data",
                        "attacker_controllable": True,
                        "control_kinds": ["data", "size/rate"],
                        "caller_must_enforce": "bound input size",
                        "provenance": {
                            "kind": "documented", "source": "README.md:4",
                        },
                    },
                ],
            },
        ],
        "contract_dimensions": [
            {
                "component": "core",
                "dimension": "resource-complexity",
                "status": "disclaimed",
                "conditions": "no output budget is enforced",
                "routes_to": "§12 DB-CAP",
                "provenance": {
                    "kind": "documented", "source": "README.md:5",
                },
            },
        ],
        "properties_provided": [
            {
                "id": "PP-MEM",
                "components": ["core"],
                "tier": "security-critical",
                "conditions": "well-formed input",
                "violation_symptoms": ["crash", "oob-read"],
                "voids": [{"what": "FAST build flag", "ref": "core.c:10"}],
                "provenance": {
                    "kind": "documented", "source": "README.md:6",
                },
            },
        ],
        "properties_disclaimed": [
            {
                "id": "DB-CAP",
                "components": ["core"],
                "conditions": "no output budget",
                "tier": "security-critical",
                "false_friend": False,
                "provenance": {
                    "kind": "documented", "source": "README.md:7",
                },
            },
        ],
        "adversaries": [
            {
                "name": "input-author",
                "scope": "in",
                "capabilities": ["supply-bytes"],
                "excluded_capabilities": ["execute-host"],
                "goals": ["resource-exhaustion"],
                "provenance": {"kind": "maintainer", "date": "2026-12"},
            },
        ],
        "dependencies": [
            {
                "name": "allocator",
                "relied_on_for": "standard allocator contract",
                "covered_here": False,
                "violation_disposition": "OUT-OF-MODEL: dependency-contract",
                "provenance": {
                    "kind": "documented", "source": "allocator.md:1",
                },
            },
        ],
        "build_flags": [
            {
                "name": "FAST",
                "default": "off",
                "maintainer_stance": "discouraged",
                "affects_properties": ["PP-MEM"],
                "provenance": {"kind": "maintainer", "date": "2026-12"},
            },
        ],
        "known_misuses": [
            {
                "id": "KM-1",
                "components": ["core"],
                "pattern": "untrusted FAST build",
                "safer_alternative": "disable FAST",
                "provenance": {"kind": "maintainer", "date": "2026-12"},
            },
        ],
        "known_non_findings": [
            {
                "id": "KNF-1",
                "components": ["core"],
                "symptom": "unbounded-allocation",
                "conditions": "no cap is promised",
                "discharged_by": ["DB-CAP"],
                "provenance": {
                    "kind": "documented", "source": "README.md:7",
                },
            },
        ],
        "downstream_responsibilities": [
            {
                "id": "DR-1",
                "statement": "cap output before allocating",
                "provenance": {
                    "kind": "documented", "source": "README.md:8",
                },
            },
            {
                "id": "DR-2",
                "statement": "operator caps memory",
                "provenance": {"kind": "inferred", "question_id": "Q1"},
            },
        ],
        "dispositions": list(DISPOSITIONS),
        "disposition_precedence": list(PRECEDENCE),
        "open_questions": [
            {
                "id": "Q1",
                "question": "Does the caller cap memory?",
                "proposed_answer": "yes",
                "lands_in": "§13",
            },
        ],
    }


def _write_root(root, facts=None, prose=PROSE_TEXT):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "threat-model.md").write_text(prose, encoding="utf-8")
    if facts is not None:
        (root / "threat-model.yaml").write_text(
            yaml.safe_dump(facts, sort_keys=False), encoding="utf-8")
    return root


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _expected_projection(facts, sha):
    return {
        "schema": "threat-model-export/v1",
        "project": facts["project"],
        "version": facts["version"],
        "date": facts["date"],
        "prose": {"path": "threat-model.md", "sha256": sha},
        "confidence": {
            k: facts["confidence"][k]
            for k in ("documented", "maintainer", "assumption", "inferred")
        },
        "components": [
            {"name": c["name"], "scope": c["scope"]}
            for c in facts["components"]
        ],
        "entry_points": [
            {
                "id": e["id"],
                "component": e["component"],
                "parameters": [
                    {
                        "name": p["name"],
                        "attacker_controllable": p["attacker_controllable"],
                        "control_kinds": p["control_kinds"],
                    }
                    for p in e["parameters"]
                ],
            }
            for e in facts["entry_points"]
        ],
        "properties_provided": [
            {
                "id": p["id"],
                "components": p["components"],
                "tier": p["tier"],
                "violation_symptoms": p["violation_symptoms"],
            }
            for p in facts["properties_provided"]
        ],
        "properties_disclaimed": [
            {"id": p["id"], "components": p["components"]}
            for p in facts["properties_disclaimed"]
        ],
        "known_non_findings": [
            {
                "id": k["id"],
                "components": k["components"],
                "symptom": k["symptom"],
                "why_safe": k["conditions"],
                "cites": k["discharged_by"],
            }
            for k in facts["known_non_findings"]
        ],
        "dispositions": list(facts["dispositions"]),
    }


def _invalid_emit_cases():
    cases = []

    def add(name, mutate, expected):
        cases.append((name, mutate, expected))

    for key in REQUIRED_KEYS:
        def remove_key(f, k=key):
            del f[k]
        add(f"missing-{key}", remove_key, f"missing required key: {key}")

    add("wrong-yaml-schema", lambda f: f.update(schema="other/v2"),
        "schema must be threat-model/v1")
    add("schema-version-key", lambda f: f.update(schema_version="1.0"),
        "schema_version")
    add("components-non-list", lambda f: f.update(components={"name": "x"}),
        "components must be a list")
    add("entry-points-non-list",
        lambda f: f.update(entry_points={"id": "parse"}),
        "entry_points must be a list")

    add("component-missing-name",
        lambda f: f["components"][0].pop("name"),
        "components[0]: missing required field: name")
    add("component-missing-provenance",
        lambda f: f["components"][0].pop("provenance"),
        "components[0]: missing required field: provenance")
    add("param-missing-caller",
        lambda f: f["entry_points"][0]["parameters"][0].pop(
            "caller_must_enforce"),
        "entry_points[0].parameters[0]: missing required field: "
        "caller_must_enforce")
    add("confidence-missing-key",
        lambda f: f["confidence"].pop("inferred"),
        "confidence: missing key: inferred")
    add("open-question-missing-proposed",
        lambda f: f["open_questions"][0].pop("proposed_answer"),
        "open_questions[0]: missing required field: proposed_answer")
    add("prose-missing-path",
        lambda f: f["prose"].pop("path"),
        "prose: missing required field: path")
    add("knf-empty-components",
        lambda f: f["known_non_findings"][0].update(components=[]),
        "known_non_findings[0].components")
    add("boolean-attacker",
        lambda f: f["entry_points"][0]["parameters"][0].update(
            attacker_controllable="yes"),
        "attacker_controllable")
    add("boolean-false-friend",
        lambda f: f["properties_disclaimed"][0].update(false_friend="no"),
        "false_friend")
    add("project-not-string", lambda f: f.update(project=123),
        "project must be a non-empty string")

    add("documented-missing-source",
        lambda f: f["components"][0].update(provenance={"kind": "documented"}),
        "documented provenance requires source")
    add("maintainer-missing-date",
        lambda f: f["adversaries"][0].update(
            provenance={"kind": "maintainer"}),
        "maintainer provenance requires date")
    add("assumption-missing-qid",
        lambda f: f["downstream_responsibilities"][1].update(
            provenance={"kind": "assumption"}),
        "assumption provenance requires question_id")
    add("inferred-missing-qid",
        lambda f: f["downstream_responsibilities"][1].update(
            provenance={"kind": "inferred"}),
        "inferred provenance requires question_id")
    add("provenance-not-mapping",
        lambda f: f["components"][0].update(provenance=["documented"]),
        "provenance must be a mapping")
    add("invalid-provenance-kind",
        lambda f: f["components"][0].update(provenance={"kind": "rumor"}),
        "invalid provenance kind")

    add("bad-model-status",
        lambda f: f.update(model_status="ready"), "model_status")
    add("bad-triage-policy",
        lambda f: f.update(triage_policy="loose"), "triage_policy")
    add("bad-component-scope",
        lambda f: f["components"][0].update(scope="maybe"),
        "components[0].scope")
    add("bad-dimension-status",
        lambda f: f["contract_dimensions"][0].update(status="unknown"),
        "contract_dimensions[0].status")
    add("bad-dimension-name",
        lambda f: f["contract_dimensions"][0].update(dimension="bogus-dim"),
        "contract_dimensions[0].dimension")
    add("bad-tier",
        lambda f: f["properties_provided"][0].update(tier="critical"),
        "properties_provided[0].tier")
    add("bad-stance",
        lambda f: f["build_flags"][0].update(maintainer_stance="sometimes"),
        "build_flags[0].maintainer_stance")
    add("bad-dispositions",
        lambda f: f["dispositions"].pop(), "dispositions must equal")
    add("bad-precedence",
        lambda f: f["disposition_precedence"].reverse(),
        "disposition_precedence must equal")
    add("bad-control-kind",
        lambda f: f["entry_points"][0]["parameters"][0].update(
            control_kinds=["bogus"]),
        "control_kinds")
    add("bad-void-shape",
        lambda f: f["properties_provided"][0].update(voids=[123]),
        "properties_provided[0].voids")

    add("malformed-prose-hash",
        lambda f: f["prose"].update(sha256="not-a-hash"),
        "prose.sha256")
    add("wrong-prose-path",
        lambda f: f["prose"].update(path="other.md"),
        "prose.path must be threat-model.md")

    add("unresolved-knf-citation",
        lambda f: f["known_non_findings"][0].update(
            discharged_by=["NOPE"]),
        "known_non_findings[0].discharged_by")
    add("empty-knf-citation",
        lambda f: f["known_non_findings"][0].update(discharged_by=[]),
        "known_non_findings[0].discharged_by")
    return cases


class CompanionToolTests(unittest.TestCase):
    maxDiff = None

    def test_init_skeleton_and_overwrite_refusal(self):
        tool = _tool()
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_root(tmp)
            cp, data = _run_json(tool, "init", "--root", str(root))
            self.assertEqual(cp.returncode, 0, cp.stderr + cp.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(
                sorted(p.name for p in root.iterdir()),
                ["threat-model.md", "threat-model.yaml"],
            )
            loaded = yaml.safe_load(
                (root / "threat-model.yaml").read_text(encoding="utf-8"))
            for key in REQUIRED_KEYS:
                self.assertIn(key, loaded, key)
            self.assertEqual(loaded["schema"], "threat-model/v1")
            self.assertIsInstance(loaded["components"], list)
            self.assertEqual(loaded["dispositions"], DISPOSITIONS)
            self.assertEqual(
                loaded["disposition_precedence"], PRECEDENCE)
            self.assertEqual(loaded["prose"]["path"], "threat-model.md")
            self.assertEqual(
                loaded["prose"]["sha256"], _sha(PROSE_TEXT))
            before = (root / "threat-model.yaml").read_bytes()
            cp2, data2 = _run_json(tool, "init", "--root", str(root))
            self.assertNotEqual(cp2.returncode, 0)
            self.assertFalse(data2["ok"])
            self.assertTrue(any("overwrite" in e or "exists" in e
                                for e in data2["errors"]), data2)
            self.assertEqual((root / "threat-model.yaml").read_bytes(), before)
            self.assertFalse((root / "threat-model.json").exists())

    def test_isolated_without_schema_reference_completes_path(self):
        tool = _tool()
        with tempfile.TemporaryDirectory() as tmp:
            isolated = Path(tmp) / "isolated"
            isolated.mkdir()
            script = isolated / "threat_model_companions.py"
            shutil.copy2(tool, script)
            self.assertFalse((isolated / "references").exists())
            root = _write_root(Path(tmp) / "model")
            for args in (
                ("init", "--root", str(root)),
                ("emit", "--root", str(root)),
            ):
                cp = _run(script, *args)
                self.assertEqual(cp.returncode, 0,
                                 cp.stdout + cp.stderr)
            cp, data = _run_json(script, "check", "--root", str(root))
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            self.assertTrue(data["ok"], data)
            self.assertEqual(
                sorted(p.name for p in root.iterdir()),
                ["threat-model.json", "threat-model.md", "threat-model.yaml"],
            )

    def test_emit_determinism_and_exact_export_projection(self):
        tool = _tool()
        facts = _fixture_facts()
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_root(tmp, facts)
            cp1, data1 = _run_json(tool, "emit", "--root", str(root))
            self.assertEqual(cp1.returncode, 0, cp1.stdout + cp1.stderr)
            self.assertTrue(data1["ok"])
            yaml1 = (root / "threat-model.yaml").read_bytes()
            json1 = (root / "threat-model.json").read_bytes()
            cp2, data2 = _run_json(tool, "emit", "--root", str(root))
            self.assertEqual(cp2.returncode, 0, cp2.stdout + cp2.stderr)
            self.assertTrue(data2["ok"])
            self.assertEqual((root / "threat-model.yaml").read_bytes(), yaml1)
            self.assertEqual((root / "threat-model.json").read_bytes(), json1)

            emitted = yaml.safe_load(yaml1.decode("utf-8"))
            self.assertEqual(emitted["schema"], "threat-model/v1")
            self.assertEqual(emitted["prose"]["sha256"], _sha(PROSE_TEXT))
            self.assertEqual(list(emitted.keys())[:len(REQUIRED_KEYS)],
                             REQUIRED_KEYS)

            exported = json.loads(json1.decode("utf-8"))
            expected = _expected_projection(facts, _sha(PROSE_TEXT))
            self.assertEqual(exported, expected)
            self.assertEqual(exported["schema"], "threat-model-export/v1")

            text = json1.decode("utf-8")
            for forbidden in ("schema_version", "triage_policy",
                              "disposition_precedence", "open_questions"):
                self.assertNotIn(forbidden, text, forbidden)
            for item in exported["properties_disclaimed"]:
                self.assertNotIn("tier", item, item)
            # stale input hash was recomputed, not trusted
            self.assertNotEqual(facts["prose"]["sha256"], _sha(PROSE_TEXT))

    def test_emit_fails_closed_without_partial_output_for_every_class(self):
        tool = _tool()
        cases = _invalid_emit_cases()
        self.assertGreaterEqual(len(cases), 22)
        for name, mutate, expected in cases:
            with self.subTest(case=name):
                facts = copy.deepcopy(_fixture_facts())
                mutate(facts)
                with tempfile.TemporaryDirectory() as tmp:
                    root = _write_root(tmp, facts)
                    original_yaml = (root / "threat-model.yaml").read_bytes()
                    cp, data = _run_json(tool, "emit", "--root", str(root))
                    self.assertNotEqual(cp.returncode, 0, name)
                    self.assertFalse(data["ok"], name)
                    joined = " | ".join(data["errors"])
                    self.assertIn(expected, joined, f"{name}: {data}")
                    self.assertEqual(
                        (root / "threat-model.yaml").read_bytes(),
                        original_yaml, name)
                    self.assertFalse(
                        (root / "threat-model.json").exists(), name)

    def test_emit_preserves_both_outputs_when_validation_fails_later(self):
        tool = _tool()
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_root(tmp, _fixture_facts())
            cp = _run(tool, "emit", "--root", str(root))
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            yaml_before = (root / "threat-model.yaml").read_bytes()
            json_before = (root / "threat-model.json").read_bytes()
            bad = _fixture_facts()
            bad["dispositions"] = ["VALID"]
            (root / "threat-model.yaml").write_text(
                yaml.safe_dump(bad, sort_keys=False), encoding="utf-8")
            yaml_before = (root / "threat-model.yaml").read_bytes()
            cp2, data = _run_json(tool, "emit", "--root", str(root))
            self.assertNotEqual(cp2.returncode, 0)
            self.assertFalse(data["ok"])
            self.assertEqual((root / "threat-model.yaml").read_bytes(),
                             yaml_before)
            self.assertEqual((root / "threat-model.json").read_bytes(),
                             json_before)

    def test_check_accepts_emitted_and_rejects_stale_or_malformed_prose(self):
        tool = _tool()
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_root(tmp, _fixture_facts())
            self.assertEqual(_run(tool, "emit", "--root", str(root)).returncode, 0)
            cp, data = _run_json(tool, "check", "--root", str(root))
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            self.assertTrue(data["ok"])

            yaml_path = root / "threat-model.yaml"
            original = yaml_path.read_text(encoding="utf-8")
            stale = original.replace(
                _sha(PROSE_TEXT), "f" * 64)
            self.assertNotEqual(original, stale)
            yaml_path.write_text(stale, encoding="utf-8")
            cp2, data2 = _run_json(tool, "check", "--root", str(root))
            self.assertNotEqual(cp2.returncode, 0)
            self.assertFalse(data2["ok"])
            self.assertIn("stale", " | ".join(data2["errors"]).lower())

            # malformed hash
            yaml_path.write_text(
                original.replace(_sha(PROSE_TEXT), "short"),
                encoding="utf-8")
            cp3, data3 = _run_json(tool, "check", "--root", str(root))
            self.assertNotEqual(cp3.returncode, 0)
            self.assertIn("prose.sha256", " | ".join(data3["errors"]))

            # stale prose bytes after binding
            yaml_path.write_text(original, encoding="utf-8")
            (root / "threat-model.md").write_text(
                PROSE_TEXT + "changed\n", encoding="utf-8")
            cp4, data4 = _run_json(tool, "check", "--root", str(root))
            self.assertNotEqual(cp4.returncode, 0)
            self.assertIn("stale", " | ".join(data4["errors"]).lower())

    def test_check_rejects_every_yaml_input_defect(self):
        tool = _tool()
        for name, mutate, expected in _invalid_emit_cases():
            with self.subTest(case=name):
                facts = copy.deepcopy(_fixture_facts())
                mutate(facts)
                with tempfile.TemporaryDirectory() as tmp:
                    root = _write_root(tmp, _fixture_facts())
                    cp = _run(tool, "emit", "--root", str(root))
                    self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
                    (root / "threat-model.yaml").write_text(
                        yaml.safe_dump(facts, sort_keys=False),
                        encoding="utf-8")
                    cp2, data = _run_json(tool, "check", "--root", str(root))
                    self.assertNotEqual(cp2.returncode, 0, name)
                    self.assertFalse(data["ok"], name)
                    joined = " | ".join(data["errors"])
                    self.assertIn(expected, joined, f"{name}: {data}")

    def test_check_rejects_json_tampering_and_restores_green(self):
        tool = _tool()
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_root(tmp, _fixture_facts())
            self.assertEqual(_run(tool, "emit", "--root", str(root)).returncode, 0)
            json_path = root / "threat-model.json"
            good_bytes = json_path.read_bytes()
            good = json.loads(good_bytes.decode("utf-8"))

            # break -> red -> restore -> green on one emitted JSON key
            broken = copy.deepcopy(good)
            broken["properties_provided"][0]["tier"] = "correctness-only"
            json_path.write_text(json.dumps(broken, indent=2) + "\n",
                                 encoding="utf-8")
            cp, data = _run_json(tool, "check", "--root", str(root))
            self.assertNotEqual(cp.returncode, 0)
            self.assertFalse(data["ok"])
            self.assertIn("json projection mismatch",
                          " | ".join(data["errors"]))
            json_path.write_bytes(good_bytes)
            cp_ok, data_ok = _run_json(tool, "check", "--root", str(root))
            self.assertEqual(cp_ok.returncode, 0, cp_ok.stdout)
            self.assertTrue(data_ok["ok"])

            # forbidden direct-authoring keys, wrong identifier, invalid JSON
            for label, mutate_export, snippet in (
                ("triage-policy",
                 lambda o: o.update(triage_policy="strict"),
                 "triage_policy"),
                ("schema-version",
                 lambda o: o.update(schema_version="1.0"),
                 "schema_version"),
                ("wrong-schema",
                 lambda o: o.update(schema="threat-model-export/v2"),
                 "threat-model-export/v1"),
                ("disclaimer-tier",
                 lambda o: o["properties_disclaimed"][0].update(
                     tier="security-critical"),
                 "json projection mismatch"),
                ("missing-project",
                 lambda o: o.pop("project"),
                 "project"),
            ):
                with self.subTest(case=label):
                    mutated = copy.deepcopy(good)
                    mutate_export(mutated)
                    json_path.write_text(
                        json.dumps(mutated, indent=2) + "\n",
                        encoding="utf-8")
                    cp2, data2 = _run_json(
                        tool, "check", "--root", str(root))
                    self.assertNotEqual(cp2.returncode, 0, label)
                    self.assertFalse(data2["ok"], label)
                    self.assertIn(snippet, " | ".join(data2["errors"]), data2)
            json_path.write_text("{not json", encoding="utf-8")
            cp3, data3 = _run_json(tool, "check", "--root", str(root))
            self.assertNotEqual(cp3.returncode, 0)
            self.assertIn("json parse error", " | ".join(data3["errors"]))
            json_path.write_bytes(good_bytes)
            self.assertEqual(
                _run_json(tool, "check", "--root", str(root))[0].returncode, 0)

    def test_check_missing_artifacts_fails_closed(self):
        tool = _tool()
        with tempfile.TemporaryDirectory() as tmp:
            root = _write_root(tmp, _fixture_facts())
            cp, data = _run_json(tool, "check", "--root", str(root))
            self.assertNotEqual(cp.returncode, 0)
            self.assertFalse(data["ok"])
            self.assertTrue(any("missing companion" in e
                                for e in data["errors"]), data)

    def test_skill_wiring_requires_cli_and_prohibits_direct_json(self):
        _tool()
        skill = SKILL_MD.read_text(encoding="utf-8")
        contract = CONTRACT_MD.read_text(encoding="utf-8")
        step8 = skill.split("### Step 8", 1)[1].split("### Step 9", 1)[0]
        step9 = skill.split("### Step 9", 1)[1].split(
            "## Triage a finding", 1)[0]
        gates = contract.split("## Self-check gates", 1)[1]

        self.assertIn("threat_model_companions.py", step8)
        self.assertIn("threat_model_companions.py", step9)
        self.assertIn("threat_model_companions.py", gates)
        pos_init = step8.find("init --root")
        pos_emit = step8.find("emit --root")
        pos_check = step8.find("check --root")
        self.assertTrue(0 <= pos_init < pos_emit < pos_check,
                        (pos_init, pos_emit, pos_check))
        self.assertIn("only the yaml facts are agent-edited",
                      step8.lower())
        self.assertIn("never author `threat-model.json` directly",
                      step8.lower())
        self.assertIn("only permitted execution exception", skill.lower())
        self.assertIn("trusted bundled companion tool", skill.lower())
        self.assertIn("never execute", skill.lower())
        self.assertIn("network", skill.lower())
        for sentinel in ("schema: threat-model/v1", "threat-model-export/v1",
                         "components", "schema_version"):
            self.assertIn(sentinel, step8)
            self.assertIn(sentinel, gates)
        self.assertIn("artifact-schemas.md", step9)
        self.assertIn("human contract", skill.lower())
        self.assertTrue(any(tok in step9.lower()
                            for tok in ("re-read", "reread", "read both")))
        self.assertIn("ok: true", gates.lower())
        self.assertIn("check --root", gates)
        self.assertIn("only the yaml facts", gates.lower())
        self.assertTrue(any(tok in gates.lower()
                            for tok in ("never author", "never hand-author",
                                        "prohibit")))
        self.assertIn("prose > yaml > json", contract.lower())
        for gate in ("Gate 1 — Provenance and authority",
                     "Gate 2 — Coverage",
                     "Gate 3 — Triage readiness",
                     "Gate 4 — Style and scope"):
            self.assertIn(gate, contract)


if __name__ == "__main__":
    unittest.main(verbosity=2)
