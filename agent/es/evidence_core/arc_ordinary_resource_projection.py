"""Offline A9 paired ordinary adapter observations, never full transport costs."""
from __future__ import annotations

from .arc_facet_annotation_cli import evaluate_annotation, prepare_annotation
from .arc_chat_response_projection import _filename, project_chat_manifest
from .arc_relax_annotation_cli import _load
from .arc_resource_eval import METRICS, evaluate_resource_cases
from .arc_semantic_eval import MAX_CASES

_SCHEMA = "sraf_arc_ordinary_resource_v1"
_SCHEMA_V2 = "sraf_arc_ordinary_resource_v2"
_SCOPE = "ordinary_report_adapter_observation_not_full_transport_totals"
_ES = ("es_search", "es_highlight_retry", "es_optional_frequency")
_LLM = ("ollama_chat", "ollama_generate", "data_agent_generate")
_LLM_V2 = _LLM + ("a6_semantic_https", "a8_semantic_https")
_TOKENS = ("prompt_eval_count", "eval_count")
_LIMIT = 10**12
_NAMES = dict(zip(METRICS, ("ordinary_report_elapsed_ms", "es_adapter_attempts",
                            "llm_adapter_attempts", "observed_prompt_tokens",
                            "observed_completion_tokens")))


def _count(value):
    return type(value) is int and 0 <= value <= _LIMIT


def _project(record, status):
    """Validate exact sealed observation; preserve missing token usage as null."""
    if record is None:
        return {"status": status, **dict.fromkeys(METRICS)}, None
    if (type(record) is not dict
            or set(record) != {"schema", "scope", "outcome", "elapsed_ms",
                               "adapter_attempts", "ollama_reported_usage",
                               "complete_transport_totals"}
            or record["schema"] not in (_SCHEMA, _SCHEMA_V2) or record["scope"] != _SCOPE
            or record["complete_transport_totals"] is not False
            or record["outcome"] not in ("returned", "raised")
            or (record["outcome"] == "raised" and status == "completed")
            or not _count(record["elapsed_ms"])):
        return None
    attempts, usage = record["adapter_attempts"], record["ollama_reported_usage"]
    llm_kinds = _LLM_V2 if record["schema"] == _SCHEMA_V2 else _LLM
    if (type(attempts) is not dict or set(attempts) != set(_ES + llm_kinds)
            or not all(_count(v) for v in attempts.values())
            or type(usage) is not dict or set(usage) != set(_TOKENS)):
        return None
    es = sum(attempts[k] for k in _ES)
    llm = sum(attempts[k] for k in llm_kinds)
    if not _count(es) or not _count(llm):
        return None
    known = {}
    sums = {}
    for key in _TOKENS:
        row = usage[key]
        if (type(row) is not dict or set(row) != {"known_attempts", "observed_sum"}
                or not _count(row["known_attempts"]) or row["known_attempts"] > llm):
            return None
        n, value = row["known_attempts"], row["observed_sum"]
        if (n == 0 and value is not None) or (n > 0 and not _count(value)):
            return None
        known[key] = n
        # A partial token sum must not be compared as if it were a complete
        # adapter total. Retain coverage counts even when excluding the sum.
        sums[key] = value if n > 0 and n == llm else None
    return ({"status": status, "elapsed_ms": record["elapsed_ms"],
             "es_calls": es, "llm_calls": llm,
             "prompt_tokens": sums[_TOKENS[0]], "completion_tokens": sums[_TOKENS[1]]},
            known)


def evaluate_ordinary_observations(fixture):
    """Compare count-only sidecars alongside an independently annotated A9 case.

    The operator supplies one observation pair per annotation case, in order.
    This tool cannot establish capture identity or same snapshot. It never
    fills missing full resource totals or turns returned into completed.
    """
    if (type(fixture) is not dict or set(fixture) != {"annotation", "observations"}
            or type(fixture["annotation"]) is not dict
            or type(fixture["annotation"].get("cases")) is not list
            or type(fixture["observations"]) is not list
            or not 1 <= len(fixture["observations"]) <= MAX_CASES
            or len(fixture["observations"]) != len(fixture["annotation"]["cases"])):
        return None
    acceptance = evaluate_annotation(fixture["annotation"])
    if acceptance is None:
        return None
    pairs = []
    schemas = set()
    coverage = {arm: {"missing_records": 0, "llm_adapter_attempts": 0,
                      "prompt_known_attempts": 0, "completion_known_attempts": 0,
                      "prompt_partial_records": 0, "completion_partial_records": 0}
                for arm in ("baseline", "candidate")}
    for case, observations in zip(fixture["annotation"]["cases"], fixture["observations"]):
        if type(observations) is not dict or set(observations) != {"baseline", "candidate"}:
            return None
        pair = {}
        for arm in ("baseline", "candidate"):
            result = _project(observations[arm], case["resources"][arm]["status"])
            if result is None:
                return None
            row, known = result
            pair[arm] = row
            counts = coverage[arm]
            if known is None:
                counts["missing_records"] += 1
                continue
            schemas.add(observations[arm]["schema"])
            if len(schemas) > 1:
                # V1 lacks the optional HTTPS counters. Do not treat
                # uninstrumented work as measured zero across versions.
                return None
            n = row["llm_calls"]
            counts["llm_adapter_attempts"] += n
            for prefix, key in zip(("prompt", "completion"), _TOKENS):
                counts[prefix + "_known_attempts"] += known[key]
                if 0 < known[key] < n:
                    counts[prefix + "_partial_records"] += 1
        pairs.append(pair)
    comparison = evaluate_resource_cases(pairs)
    if comparison is None:
        return None
    # Reuse paired arithmetic, not the full-resource acceptance thresholds.
    for subset in ("all_attempts", "both_completed"):
        comparison[subset] = {_NAMES[k]: v for k, v in comparison[subset].items()}
    comparison["schema"] = "sraf_arc_ordinary_adapter_paired_eval_v1"
    comparison["scope"] = _SCOPE
    return {"schema": "sraf_arc_a9_ordinary_observation_screen_v1",
            "scope": "operator_paired_ordinary_adapter_observations_only",
            "production_authorized": False, "complete_transport_totals": False,
            "observation_schema": next(iter(schemas), None),
            "acceptance": acceptance, "adapter_comparison": comparison,
            "coverage": coverage}


def prepare_chat_observation_bundle(manifest, directory, *, load=_load):
    """Prepare one local annotation + count-only observation bundle.

    Each arm explicitly names its saved Chat response and optional sealed
    observation. This reduces positional copying mistakes; file association
    remains operator-attested, not a capture identity or snapshot proof.
    """
    if (type(manifest) is not dict or set(manifest) != {"policy", "cases"}
            or type(manifest["cases"]) is not list
            or not 1 <= len(manifest["cases"]) <= MAX_CASES):
        return None
    cases = []
    observations = []
    filenames = set()

    def local_file(name):
        if not _filename(name) or name.casefold() in filenames:
            return None
        path = directory / name
        if path.is_symlink():
            return None
        filenames.add(name.casefold())
        return path

    for case in manifest["cases"]:
        if (type(case) is not dict
                or set(case) != {"facet_count", "min_evidence", "min_sources",
                                 "baseline", "candidate", "resources"}):
            return None
        projected = dict(case)
        records = {}
        for arm in ("baseline", "candidate"):
            spec = case[arm]
            if type(spec) is not dict or set(spec) != {"response", "observation"}:
                return None
            response = local_file(spec["response"])
            if response is None:
                return None
            projected[arm] = spec["response"]
            name = spec["observation"]
            if name is None:
                records[arm] = None
            else:
                path = local_file(name)
                if path is None:
                    return None
                record = load(path)
                # An explicitly supplied sidecar must contain a sealed record.
                if type(record) is not dict:
                    return None
                records[arm] = record
        cases.append(projected)
        observations.append(records)
    paired = project_chat_manifest({"policy": manifest["policy"], "cases": cases},
                                   directory, load=load)
    annotation = prepare_annotation(paired)
    if annotation is None:
        return None
    schemas = set()
    for case, records in zip(annotation["cases"], observations):
        for arm in ("baseline", "candidate"):
            if _project(records[arm], case["resources"][arm]["status"]) is None:
                return None
            if records[arm] is not None:
                schemas.add(records[arm]["schema"])
                if len(schemas) > 1:
                    return None
    return {"annotation": annotation, "observations": observations}
