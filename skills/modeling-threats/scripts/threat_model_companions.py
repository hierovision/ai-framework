#!/usr/bin/env python3
"""Deterministic threat-model companion generator and validator (RM-085).

Commands:
  init  --root DIR   write the deterministic YAML skeleton (never overwrites)
  emit  --root DIR   validate YAML facts, bind prose hash, write YAML + JSON
  check --root DIR   revalidate both companions against the prose and schema

Only the three fixed artifact names below --root are read or written:
threat-model.md, threat-model.yaml, threat-model.json. The tool performs no
network access, executes no modeled code, and uses only the standard library
plus pyyaml. Every command prints a machine-readable JSON result with "ok".
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import yaml

PROSE_NAME = "threat-model.md"
YAML_NAME = "threat-model.yaml"
JSON_NAME = "threat-model.json"
YAML_SCHEMA = "threat-model/v1"
JSON_SCHEMA = "threat-model-export/v1"

REQUIRED_KEYS = (
    "schema", "project", "version", "date", "prose", "model_status",
    "triage_policy", "confidence", "components", "entry_points",
    "contract_dimensions", "properties_provided", "properties_disclaimed",
    "adversaries", "dependencies", "build_flags", "known_misuses",
    "known_non_findings", "downstream_responsibilities", "dispositions",
    "disposition_precedence", "open_questions",
)

CLOSED_DISPOSITIONS = (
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
)

CLOSED_PRECEDENCE = (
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
)

MODEL_STATUSES = {"draft", "unratified", "accepted"}
TRIAGE_POLICIES = {"strict", "relaxed"}
PROVENANCE_KINDS = {"documented", "maintainer", "assumption", "inferred"}
SCOPES = {"in", "out"}
DIMENSION_STATUSES = {"claimed", "disclaimed", "not-applicable", "unresolved"}
TIERS = {"security-critical", "correctness-only"}
STANCES = {"supported", "dev-only", "discouraged", "unsupported"}
DIMENSIONS = {
    "numeric-domain", "failure-atomicity", "recursive-topology",
    "callback-execution", "serialization", "lifecycle", "concurrency",
    "resource-complexity",
}
CONTROL_KINDS = {
    "data", "size", "rate", "size/rate", "type", "class", "type/class",
    "callback", "code", "callback/code", "object-graph-topology",
    "collaborator-implementation", "resource-name", "serialized-state",
}
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_MISSING = object()


def _err(errors, message):
    errors.append(message)


def _norm_any(value):
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _norm_any(value[k]) for k in sorted(value, key=str)}
    if isinstance(value, list):
        return [_norm_any(v) for v in value]
    return value


def _ordered(mapping, preferred, extras=()):
    out = {}
    for key in list(preferred) + list(extras):
        if key in mapping:
            out[key] = mapping[key]
    for key in sorted((k for k in mapping if k not in out), key=str):
        out[key] = mapping[key]
    return out


def _field(obj, field, where, errors):
    if not isinstance(obj, dict):
        return _MISSING
    if field not in obj:
        _err(errors, f"{where}: missing required field: {field}")
        return _MISSING
    return obj[field]


def _nonempty_str(value):
    return isinstance(value, str) and bool(value.strip())


def _top_str(facts, field, errors):
    value = facts.get(field)
    if not _nonempty_str(value):
        _err(errors, f"{field} must be a non-empty string")
        return ""
    return value


def _str_field(obj, field, where, errors):
    value = _field(obj, field, where, errors)
    if value is _MISSING:
        return None
    if not _nonempty_str(value):
        _err(errors, f"{where}.{field} must be a non-empty string")
        return None
    return value


def _bool_field(obj, field, where, errors):
    value = _field(obj, field, where, errors)
    if value is _MISSING:
        return None
    if not isinstance(value, bool):
        _err(errors, f"{where}.{field} must be a boolean")
        return None
    return value


def _list_field(obj, field, where, errors):
    value = _field(obj, field, where, errors)
    if value is _MISSING:
        return None
    if not isinstance(value, list):
        _err(errors, f"{where}.{field} must be a list")
        return None
    return value


def _str_list_field(obj, field, where, errors, nonempty=True):
    value = _list_field(obj, field, where, errors)
    if value is None:
        return None
    if nonempty and not value:
        _err(errors, f"{where}.{field} must be a non-empty list")
        return value
    cleaned = []
    for idx, item in enumerate(value):
        if not _nonempty_str(item):
            _err(errors,
                 f"{where}.{field}[{idx}] must be a non-empty string")
        else:
            cleaned.append(item)
    return cleaned


def _date_value(value):
    if isinstance(value, datetime.datetime):
        return value.date().isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    if _nonempty_str(value):
        return value
    return None


def _validate_provenance(prov, where, errors):
    if not isinstance(prov, dict):
        _err(errors, f"{where}: provenance must be a mapping")
        return _norm_any(prov)
    kind = prov.get("kind")
    if kind not in PROVENANCE_KINDS:
        _err(errors, f"{where}: invalid provenance kind: {kind!r}")
    if kind == "documented":
        if not _nonempty_str(prov.get("source")):
            _err(errors, f"{where}: documented provenance requires source")
    elif kind == "maintainer":
        if _date_value(prov.get("date")) is None:
            _err(errors, f"{where}: maintainer provenance requires date")
    elif kind in ("assumption", "inferred"):
        if not _nonempty_str(prov.get("question_id")):
            _err(errors,
                 f"{where}: {kind} provenance requires question_id")
    normalized = {}
    for key in ("kind", "source", "date", "question_id", "rationale"):
        if key in prov:
            val = prov[key]
            if key == "date":
                val = _date_value(val) if _date_value(val) is not None else val
            normalized[key] = _norm_any(val)
    for key in sorted((k for k in prov if k not in normalized), key=str):
        normalized[key] = _norm_any(prov[key])
    return normalized


def _validate_control_kinds(value, where, errors):
    if not isinstance(value, list) or not value:
        _err(errors, f"{where}.control_kinds must be a non-empty list")
        return []
    result = []
    for idx, kind in enumerate(value):
        if (not isinstance(kind, str)
                or not (kind in CONTROL_KINDS
                        or (kind.startswith("x-") and len(kind) > 2))):
            _err(errors,
                 f"{where}.control_kinds[{idx}]: invalid control kind: "
                 f"{kind!r}")
        else:
            result.append(kind)
    return result


def _validate_component(item, idx, errors):
    where = f"components[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    name = _str_field(item, "name", where, errors)
    scope = _field(item, "scope", where, errors)
    if scope is not _MISSING and scope not in SCOPES:
        _err(errors, f"{where}.scope: invalid scope: {scope!r}")
    prov = _field(item, "provenance", where, errors)
    norm_prov = (_validate_provenance(prov, f"{where}.provenance", errors)
                 if prov is not _MISSING else None)
    out = {"name": name, "scope": scope}
    for key in ("reachability_precondition", "reason"):
        if key in item:
            if not isinstance(item[key], str):
                _err(errors, f"{where}.{key} must be a string")
            out[key] = item[key]
    for key in sorted((k for k in item
                       if k not in out and k != "provenance"), key=str):
        out[key] = _norm_any(item[key])
    if norm_prov is not None:
        out["provenance"] = norm_prov
    return out


def _validate_parameter(item, where, errors):
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {}
    out["name"] = _str_field(item, "name", where, errors)
    out["attacker_controllable"] = _bool_field(
        item, "attacker_controllable", where, errors)
    kinds = _field(item, "control_kinds", where, errors)
    if kinds is not _MISSING:
        out["control_kinds"] = _validate_control_kinds(kinds, where, errors)
    out["caller_must_enforce"] = _str_field(
        item, "caller_must_enforce", where, errors)
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("name", "attacker_controllable", "control_kinds",
                "caller_must_enforce", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_entry_point(item, idx, errors):
    where = f"entry_points[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {}
    out["id"] = _str_field(item, "id", where, errors)
    out["component"] = _str_field(item, "component", where, errors)
    params = _field(item, "parameters", where, errors)
    if params is not _MISSING:
        if not isinstance(params, list):
            _err(errors, f"{where}.parameters must be a list")
        else:
            out["parameters"] = [
                _validate_parameter(p, f"{where}.parameters[{i}]", errors)
                for i, p in enumerate(params)
            ]
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("id", "component", "parameters"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_dimension(item, idx, errors):
    where = f"contract_dimensions[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    component = _str_field(item, "component", where, errors)
    dimension = _str_field(item, "dimension", where, errors)
    if (dimension is not None and dimension not in DIMENSIONS
            and not (dimension.startswith("x-") and len(dimension) > 2)):
        _err(errors, f"{where}.dimension: invalid dimension: {dimension!r}")
    status = _field(item, "status", where, errors)
    if status is not _MISSING and status not in DIMENSION_STATUSES:
        _err(errors, f"{where}.status: invalid status: {status!r}")
    conditions = _str_field(item, "conditions", where, errors)
    routes_to = _str_field(item, "routes_to", where, errors)
    prov = _field(item, "provenance", where, errors)
    norm_prov = (_validate_provenance(prov, f"{where}.provenance", errors)
                 if prov is not _MISSING else None)
    out = {
        "component": component, "dimension": dimension, "status": status,
        "conditions": conditions, "routes_to": routes_to,
    }
    if norm_prov is not None:
        out["provenance"] = norm_prov
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("component", "dimension", "status", "conditions",
                "routes_to", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_voids(value, where, errors):
    if not isinstance(value, list):
        _err(errors, f"{where}.voids must be a list")
        return []
    out = []
    for idx, entry in enumerate(value):
        if isinstance(entry, str):
            if not entry.strip():
                _err(errors,
                     f"{where}.voids[{idx}] must be a non-empty string or "
                     "mapping")
            out.append(entry)
        elif isinstance(entry, dict):
            what = entry.get("what")
            if not _nonempty_str(what):
                _err(errors,
                     f"{where}.voids[{idx}].what must be a non-empty string")
            norm = _ordered(entry, ("what", "ref"))
            out.append(_norm_any(norm))
        else:
            _err(errors,
                 f"{where}.voids[{idx}] must be a string or mapping")
            out.append(entry)
    return out


def _validate_property_provided(item, idx, errors):
    where = f"properties_provided[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {}
    out["id"] = _str_field(item, "id", where, errors)
    out["components"] = _str_list_field(
        item, "components", where, errors, nonempty=True)
    tier = _field(item, "tier", where, errors)
    if tier is not _MISSING and tier not in TIERS:
        _err(errors, f"{where}.tier: invalid tier: {tier!r}")
    out["tier"] = tier
    out["conditions"] = _str_field(item, "conditions", where, errors)
    symptoms = _str_list_field(
        item, "violation_symptoms", where, errors, nonempty=True)
    out["violation_symptoms"] = symptoms
    voids = _field(item, "voids", where, errors)
    if voids is not _MISSING:
        out["voids"] = _validate_voids(voids, where, errors)
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("id", "components", "tier", "conditions",
                "violation_symptoms", "voids", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_property_disclaimed(item, idx, errors):
    where = f"properties_disclaimed[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {}
    out["id"] = _str_field(item, "id", where, errors)
    out["components"] = _str_list_field(
        item, "components", where, errors, nonempty=True)
    out["conditions"] = _str_field(item, "conditions", where, errors)
    tier = _field(item, "tier", where, errors)
    if tier is not _MISSING and tier not in TIERS:
        _err(errors, f"{where}.tier: invalid tier: {tier!r}")
    out["tier"] = tier
    out["false_friend"] = _bool_field(item, "false_friend", where, errors)
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("id", "components", "conditions", "tier", "false_friend",
                "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_adversary(item, idx, errors):
    where = f"adversaries[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {}
    out["name"] = _str_field(item, "name", where, errors)
    scope = _field(item, "scope", where, errors)
    if scope is not _MISSING and scope not in SCOPES:
        _err(errors, f"{where}.scope: invalid scope: {scope!r}")
    out["scope"] = scope
    out["capabilities"] = _str_list_field(
        item, "capabilities", where, errors, nonempty=True)
    out["excluded_capabilities"] = _str_list_field(
        item, "excluded_capabilities", where, errors, nonempty=False)
    out["goals"] = _str_list_field(item, "goals", where, errors, nonempty=True)
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("name", "scope", "capabilities", "excluded_capabilities",
                "goals", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_dependency(item, idx, errors):
    where = f"dependencies[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {
        "name": _str_field(item, "name", where, errors),
        "relied_on_for": _str_field(item, "relied_on_for", where, errors),
        "covered_here": _bool_field(item, "covered_here", where, errors),
        "violation_disposition": _str_field(
            item, "violation_disposition", where, errors),
    }
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("name", "relied_on_for", "covered_here",
                "violation_disposition", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_build_flag(item, idx, errors):
    where = f"build_flags[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {}
    out["name"] = _str_field(item, "name", where, errors)
    default = _field(item, "default", where, errors)
    if default is not _MISSING and not isinstance(default, (str, bool)):
        _err(errors, f"{where}.default must be a string or boolean")
    out["default"] = default
    stance = _field(item, "maintainer_stance", where, errors)
    if stance is not _MISSING and stance not in STANCES:
        _err(errors, f"{where}.maintainer_stance: invalid stance: {stance!r}")
    out["maintainer_stance"] = stance
    out["affects_properties"] = _str_list_field(
        item, "affects_properties", where, errors, nonempty=False)
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("name", "default", "maintainer_stance",
                "affects_properties", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_misuse(item, idx, errors):
    where = f"known_misuses[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {
        "id": _str_field(item, "id", where, errors),
        "components": _str_list_field(
            item, "components", where, errors, nonempty=True),
        "pattern": _str_field(item, "pattern", where, errors),
        "safer_alternative": _str_field(
            item, "safer_alternative", where, errors),
    }
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("id", "components", "pattern", "safer_alternative",
                "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_knf(item, idx, errors, claim_ids):
    where = f"known_non_findings[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {}
    out["id"] = _str_field(item, "id", where, errors)
    components = _list_field(item, "components", where, errors)
    if isinstance(components, list):
        if not components or any(not _nonempty_str(c) for c in components):
            _err(errors,
                 f"{where}.components must be a non-empty list of component "
                 "names (not 'all-in-scope')")
        elif "all-in-scope" in components:
            _err(errors,
                 f"{where}.components must not use 'all-in-scope'")
    out["components"] = components
    out["symptom"] = _str_field(item, "symptom", where, errors)
    out["conditions"] = _str_field(item, "conditions", where, errors)
    discharged = _field(item, "discharged_by", where, errors)
    if discharged is not _MISSING:
        if not isinstance(discharged, list) or not discharged:
            _err(errors,
                 f"{where}.discharged_by must be a non-empty list of claim "
                 "IDs")
        else:
            for cid in discharged:
                if not _nonempty_str(cid):
                    _err(errors,
                         f"{where}.discharged_by: entries must be claim IDs")
                elif cid not in claim_ids:
                    _err(errors,
                         f"{where}.discharged_by: unresolved citation: "
                         f"{cid}")
    out["discharged_by"] = discharged
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("id", "components", "symptom", "conditions",
                "discharged_by", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_downstream(item, idx, errors):
    where = f"downstream_responsibilities[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {
        "id": _str_field(item, "id", where, errors),
        "statement": _str_field(item, "statement", where, errors),
    }
    prov = _field(item, "provenance", where, errors)
    if prov is not _MISSING:
        out["provenance"] = _validate_provenance(
            prov, f"{where}.provenance", errors)
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("id", "statement", "provenance"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_open_question(item, idx, errors):
    where = f"open_questions[{idx}]"
    if not isinstance(item, dict):
        _err(errors, f"{where}: must be a mapping")
        return None
    out = {
        "id": _str_field(item, "id", where, errors),
        "question": _str_field(item, "question", where, errors),
        "proposed_answer": _str_field(
            item, "proposed_answer", where, errors),
        "lands_in": _str_field(item, "lands_in", where, errors),
    }
    for key in sorted((k for k in item if k not in out), key=str):
        out[key] = _norm_any(item[key])
    ordered = {}
    for key in ("id", "question", "proposed_answer", "lands_in"):
        if key in out:
            ordered[key] = out[key]
    for key in sorted((k for k in out if k not in ordered), key=str):
        ordered[key] = out[key]
    return ordered


def _validate_items(facts, key, validator, errors, *args):
    value = facts.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        _err(errors, f"{key} must be a list")
        return []
    return [validator(item, idx, errors, *args)
            for idx, item in enumerate(value)]


def validate_facts(facts, prose_bytes, *, binding, errors):
    """Validate facts and return the normalized YAML mapping.

    binding='emit' recomputes prose.sha256 from prose_bytes after requiring a
    well-formed 64-hex input hash. binding='check' requires the input hash to
    match prose_bytes exactly (stale is rejected).
    """
    if not isinstance(facts, dict):
        _err(errors, "threat-model.yaml must be a mapping")
        return None
    if "schema_version" in facts:
        _err(errors,
             "schema_version is forbidden; fixed schema is threat-model/v1")
    for key in REQUIRED_KEYS:
        if key not in facts:
            _err(errors, f"missing required key: {key}")

    normalized = {}
    schema = facts.get("schema")
    if "schema" in facts and schema != YAML_SCHEMA:
        _err(errors, f"schema must be {YAML_SCHEMA}")
    normalized["schema"] = YAML_SCHEMA
    normalized["project"] = _top_str(facts, "project", errors)
    normalized["version"] = _top_str(facts, "version", errors)
    date_raw = facts.get("date")
    date_val = _date_value(date_raw)
    if "date" in facts and date_val is None:
        _err(errors, "date must be a non-empty string or date")
    normalized["date"] = date_val or ""

    prose = facts.get("prose")
    if "prose" in facts:
        if not isinstance(prose, dict):
            _err(errors, "prose: must be a mapping")
            normalized["prose"] = {"path": PROSE_NAME, "sha256": ""}
        else:
            path_val = _field(prose, "path", "prose", errors)
            if path_val is not _MISSING and path_val != PROSE_NAME:
                _err(errors, "prose.path must be threat-model.md")
            sha_val = _field(prose, "sha256", "prose", errors)
            sha_ok = (isinstance(sha_val, str)
                      and bool(HEX64_RE.match(sha_val)))
            if sha_val is not _MISSING and not sha_ok:
                _err(errors,
                     "prose.sha256 must be 64 lowercase hex characters")
            current = hashlib.sha256(prose_bytes).hexdigest()
            if binding == "check" and sha_ok and sha_val != current:
                _err(errors,
                     "prose.sha256 stale: does not match current "
                     "threat-model.md bytes")
            final_sha = current if binding == "emit" else (
                sha_val if sha_ok else "")
            normalized["prose"] = {
                "path": PROSE_NAME, "sha256": final_sha,
            }
            for key in sorted((k for k in prose
                               if k not in ("path", "sha256")), key=str):
                normalized["prose"][key] = _norm_any(prose[key])
    else:
        normalized["prose"] = {"path": PROSE_NAME, "sha256": ""}

    model_status = facts.get("model_status")
    if "model_status" in facts and model_status not in MODEL_STATUSES:
        _err(errors, f"model_status must be one of "
                     f"{sorted(MODEL_STATUSES)}")
    normalized["model_status"] = model_status
    policy = facts.get("triage_policy")
    if "triage_policy" in facts and policy not in TRIAGE_POLICIES:
        _err(errors, f"triage_policy must be one of "
                     f"{sorted(TRIAGE_POLICIES)}")
    normalized["triage_policy"] = policy

    confidence = facts.get("confidence")
    conf_norm = {}
    if "confidence" in facts:
        if not isinstance(confidence, dict):
            _err(errors, "confidence must be a mapping")
        else:
            for key in ("documented", "maintainer", "assumption", "inferred"):
                if key not in confidence:
                    _err(errors, f"confidence: missing key: {key}")
                    continue
                val = confidence[key]
                if (not isinstance(val, int) or isinstance(val, bool)
                        or val < 0):
                    _err(errors,
                         f"confidence.{key} must be a non-negative integer")
                else:
                    conf_norm[key] = val
    normalized["confidence"] = conf_norm

    normalized["components"] = _validate_items(
        facts, "components", _validate_component, errors)
    normalized["entry_points"] = _validate_items(
        facts, "entry_points", _validate_entry_point, errors)
    normalized["contract_dimensions"] = _validate_items(
        facts, "contract_dimensions", _validate_dimension, errors)
    normalized["properties_provided"] = _validate_items(
        facts, "properties_provided", _validate_property_provided, errors)
    normalized["properties_disclaimed"] = _validate_items(
        facts, "properties_disclaimed", _validate_property_disclaimed, errors)
    normalized["adversaries"] = _validate_items(
        facts, "adversaries", _validate_adversary, errors)
    normalized["dependencies"] = _validate_items(
        facts, "dependencies", _validate_dependency, errors)
    normalized["build_flags"] = _validate_items(
        facts, "build_flags", _validate_build_flag, errors)
    normalized["known_misuses"] = _validate_items(
        facts, "known_misuses", _validate_misuse, errors)

    claim_ids = set()
    for key in ("properties_provided", "properties_disclaimed",
                "known_misuses", "downstream_responsibilities"):
        for item in normalized.get(key) or []:
            if isinstance(item, dict) and _nonempty_str(item.get("id")):
                claim_ids.add(item["id"])

    normalized["known_non_findings"] = _validate_items(
        facts, "known_non_findings", _validate_knf, errors, claim_ids)
    normalized["downstream_responsibilities"] = _validate_items(
        facts, "downstream_responsibilities", _validate_downstream, errors)

    dispositions = facts.get("dispositions")
    if "dispositions" in facts:
        if (not isinstance(dispositions, list)
                or tuple(dispositions) != CLOSED_DISPOSITIONS):
            _err(errors,
                 "dispositions must equal the closed disposition list in "
                 "order")
        normalized["dispositions"] = list(CLOSED_DISPOSITIONS)
    else:
        normalized["dispositions"] = []
    precedence = facts.get("disposition_precedence")
    if "disposition_precedence" in facts:
        if (not isinstance(precedence, list)
                or tuple(precedence) != CLOSED_PRECEDENCE):
            _err(errors,
                 "disposition_precedence must equal the closed precedence "
                 "list in order")
        normalized["disposition_precedence"] = list(CLOSED_PRECEDENCE)
    else:
        normalized["disposition_precedence"] = []

    normalized["open_questions"] = _validate_items(
        facts, "open_questions", _validate_open_question, errors)

    for key in ("host_side_effects", "outputs"):
        if key in facts:
            items = facts[key]
            if not isinstance(items, list):
                _err(errors, f"{key} must be a list")
                normalized[key] = _norm_any(items)
            else:
                norm_items = []
                for idx, item in enumerate(items):
                    where = f"{key}[{idx}]"
                    if not isinstance(item, dict):
                        _err(errors, f"{where}: must be a mapping")
                        norm_items.append(_norm_any(item))
                        continue
                    if "provenance" not in item:
                        _err(errors,
                             f"{where}: missing required field: provenance")
                    else:
                        item = dict(item)
                        item["provenance"] = _validate_provenance(
                            item["provenance"], f"{where}.provenance",
                            errors)
                    norm_items.append(_ordered(item, ()))
                normalized[key] = norm_items
    if "generation" in facts:
        if not isinstance(facts["generation"], (str, dict, list)):
            _err(errors, "generation must be a string, list, or mapping")
        normalized["generation"] = _norm_any(facts["generation"])

    known_optional = set(REQUIRED_KEYS) | {
        "host_side_effects", "outputs", "generation",
    }
    for key in sorted((k for k in facts if k not in known_optional), key=str):
        normalized[key] = _norm_any(facts[key])

    ordered = {}
    for key in REQUIRED_KEYS:
        if key in normalized:
            ordered[key] = normalized[key]
    for key in ("host_side_effects", "outputs", "generation"):
        if key in normalized:
            ordered[key] = normalized[key]
    for key in sorted((k for k in normalized if k not in ordered), key=str):
        ordered[key] = normalized[key]
    return ordered


def project_export(facts):
    return {
        "schema": JSON_SCHEMA,
        "project": facts["project"],
        "version": facts["version"],
        "date": facts["date"],
        "prose": {
            "path": facts["prose"]["path"],
            "sha256": facts["prose"]["sha256"],
        },
        "confidence": {
            key: facts["confidence"].get(key, 0)
            for key in ("documented", "maintainer", "assumption", "inferred")
        },
        "components": [
            {"name": item.get("name"), "scope": item.get("scope")}
            for item in facts["components"]
        ],
        "entry_points": [
            {
                "id": entry.get("id"),
                "component": entry.get("component"),
                "parameters": [
                    {
                        "name": param.get("name"),
                        "attacker_controllable":
                            param.get("attacker_controllable"),
                        "control_kinds": param.get("control_kinds"),
                    }
                    for param in entry.get("parameters") or []
                ],
            }
            for entry in facts["entry_points"]
        ],
        "properties_provided": [
            {
                "id": item.get("id"),
                "components": item.get("components"),
                "tier": item.get("tier"),
                "violation_symptoms": item.get("violation_symptoms"),
            }
            for item in facts["properties_provided"]
        ],
        "properties_disclaimed": [
            {"id": item.get("id"), "components": item.get("components")}
            for item in facts["properties_disclaimed"]
        ],
        "known_non_findings": [
            {
                "id": item.get("id"),
                "components": item.get("components"),
                "symptom": item.get("symptom"),
                "why_safe": item.get("conditions"),
                "cites": item.get("discharged_by"),
            }
            for item in facts["known_non_findings"]
        ],
        "dispositions": list(facts["dispositions"]),
    }


def dump_yaml(facts):
    return yaml.safe_dump(
        facts, sort_keys=False, default_flow_style=False,
        allow_unicode=True, width=1000,
    )


def dump_json(export):
    return json.dumps(export, indent=2, ensure_ascii=False) + "\n"


def _atomic_write_pair(root, yaml_text, json_text):
    temps = []
    try:
        for name, text in ((YAML_NAME, yaml_text), (JSON_NAME, json_text)):
            fd, temp_path = tempfile.mkstemp(
                dir=str(root), prefix=f".{name}.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            temps.append((temp_path, root / name))
        for temp_path, dest in temps:
            os.replace(temp_path, dest)
        temps = []
    finally:
        for temp_path, _ in temps:
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def _json_diffs(expected, actual, path="$"):
    diffs = []
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in expected:
            if key not in actual:
                diffs.append(
                    f"json projection mismatch: missing key {path}.{key}")
        for key in actual:
            if key not in expected:
                diffs.append(
                    f"json projection mismatch: unexpected key {path}.{key}")
        for key in expected:
            if key in actual:
                diffs.extend(_json_diffs(
                    expected[key], actual[key], f"{path}.{key}"))
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            diffs.append(
                f"json projection mismatch at {path}: length expected "
                f"{len(expected)} got {len(actual)}")
        for idx in range(min(len(expected), len(actual))):
            diffs.extend(_json_diffs(
                expected[idx], actual[idx], f"{path}[{idx}]"))
    elif expected != actual or type(expected) is not type(actual):
        diffs.append(
            f"json projection mismatch at {path}: expected "
            f"{expected!r} got {actual!r}")
    return diffs


def _emit_result(command, ok, errors, **extra):
    payload = {"command": command, "ok": ok, "errors": errors}
    payload.update(extra)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0 if ok else 1


def cmd_init(args):
    root = Path(args.root)
    errors = []
    if not root.is_dir():
        errors.append(f"root is not a directory: {root}")
    prose_path = root / PROSE_NAME
    if root.is_dir() and not prose_path.is_file():
        errors.append(f"missing prose: {PROSE_NAME}")
    yaml_path = root / YAML_NAME
    if yaml_path.exists():
        errors.append(
            f"refusing to overwrite existing {YAML_NAME}")
    if errors:
        return _emit_result("init", False, errors)
    prose_bytes = prose_path.read_bytes()
    sha = hashlib.sha256(prose_bytes).hexdigest()
    skeleton = {
        "schema": YAML_SCHEMA,
        "project": "replace-with-project",
        "version": "replace-with-version",
        "date": "1970-01-01",
        "prose": {"path": PROSE_NAME, "sha256": sha},
        "model_status": "draft",
        "triage_policy": "strict",
        "confidence": {
            "documented": 0, "maintainer": 0, "assumption": 0,
            "inferred": 0,
        },
        "components": [],
        "entry_points": [],
        "contract_dimensions": [],
        "properties_provided": [],
        "properties_disclaimed": [],
        "adversaries": [],
        "dependencies": [],
        "build_flags": [],
        "known_misuses": [],
        "known_non_findings": [],
        "downstream_responsibilities": [],
        "dispositions": list(CLOSED_DISPOSITIONS),
        "disposition_precedence": list(CLOSED_PRECEDENCE),
        "open_questions": [],
    }
    yaml_text = dump_yaml(skeleton)
    check_errors = []
    validate_facts(
        yaml.safe_load(yaml_text), prose_bytes, binding="check",
        errors=check_errors)
    if check_errors:
        return _emit_result(
            "init", False,
            [f"internal skeleton invalid: {e}" for e in check_errors])
    fd, temp_path = tempfile.mkstemp(
        dir=str(root), prefix=f".{YAML_NAME}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(yaml_text)
        os.replace(temp_path, yaml_path)
    except OSError:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise
    return _emit_result(
        "init", True, [], wrote=[YAML_NAME], prose_sha256=sha)


def cmd_emit(args):
    root = Path(args.root)
    errors = []
    if not root.is_dir():
        errors.append(f"root is not a directory: {root}")
        return _emit_result("emit", False, errors)
    prose_path = root / PROSE_NAME
    yaml_path = root / YAML_NAME
    if not prose_path.is_file():
        errors.append(f"missing prose: {PROSE_NAME}")
    if not yaml_path.is_file():
        errors.append(f"missing companion: {YAML_NAME}")
    if errors:
        return _emit_result("emit", False, errors)
    prose_bytes = prose_path.read_bytes()
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return _emit_result(
            "emit", False, [f"yaml parse error: {exc}"])
    normalized = validate_facts(
        raw, prose_bytes, binding="emit", errors=errors)
    if errors or normalized is None:
        return _emit_result("emit", False, errors)
    yaml_text = dump_yaml(normalized)
    export = project_export(normalized)
    json_text = dump_json(export)
    _atomic_write_pair(root, yaml_text, json_text)
    return _emit_result(
        "emit", True, [], wrote=[YAML_NAME, JSON_NAME],
        prose_sha256=normalized["prose"]["sha256"])


def cmd_check(args):
    root = Path(args.root)
    errors = []
    if not root.is_dir():
        errors.append(f"root is not a directory: {root}")
        return _emit_result("check", False, errors)
    prose_path = root / PROSE_NAME
    yaml_path = root / YAML_NAME
    json_path = root / JSON_NAME
    if not prose_path.is_file():
        errors.append(f"missing companion: {PROSE_NAME}")
    if not yaml_path.is_file():
        errors.append(f"missing companion: {YAML_NAME}")
    if not json_path.is_file():
        errors.append(f"missing companion: {JSON_NAME}")
    if errors:
        return _emit_result("check", False, errors)
    prose_bytes = prose_path.read_bytes()

    yaml_ok = True
    normalized = None
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        errors.append(f"yaml parse error: {exc}")
        yaml_ok = False
        raw = None
    if yaml_ok:
        normalized = validate_facts(
            raw, prose_bytes, binding="check", errors=errors)
        if errors:
            yaml_ok = False

    json_obj = None
    try:
        json_obj = json.loads(json_path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        errors.append(f"threat-model.json json parse error: {exc}")
    if json_obj is not None:
        if not isinstance(json_obj, dict):
            errors.append("threat-model.json must be a JSON object")
        else:
            if "schema_version" in json_obj:
                errors.append(
                    "schema_version is forbidden in threat-model.json; "
                    f"fixed schema is {JSON_SCHEMA}")
            if json_obj.get("schema") != JSON_SCHEMA:
                errors.append(
                    f"threat-model.json schema must be {JSON_SCHEMA}")
            if yaml_ok and normalized is not None:
                expected = project_export(normalized)
                errors.extend(_json_diffs(expected, json_obj))
    return _emit_result("check", not errors, errors)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Deterministic threat-model companion generator/validator")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("init", "write the deterministic YAML skeleton (never overwrites)"),
        ("emit", "validate YAML facts and emit YAML + lossy JSON from prose"),
        ("check", "revalidate both companions against prose and schema"),
    ):
        child = sub.add_parser(name, help=help_text)
        child.add_argument("--root", required=True,
                           help="modeled root directory")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "emit":
        return cmd_emit(args)
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
