"""Fast, read-only, non-blocking Elasticsearch nested mapping health check."""
from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
import time
from typing import Any, Mapping, Sequence

from elasticsearch import Elasticsearch

from agent.es import es_client
from config.bootstrap import bootstrap_env

REQUIRED_NESTED_PATHS: tuple[str, ...] = (
    "multidim_event_json",
    "multidim_event_json.Event",
    "multidim_event_json.Event_Timeline",
    "multidim_event_json.Person",
    "multidim_event_json.Involved_Parties",
    "multidim_event_json.evidence_snippets",
)

DEFAULT_TIMEOUT_SEC = 3.0
MIN_TIMEOUT_SEC = 0.5
MAX_TIMEOUT_SEC = 15.0
MAX_INDEXES_CHECKED = 32
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_FALSY = frozenset({"0", "false", "no", "off"})


def _resolve_field(mapping: Mapping[str, Any], dotted: str) -> Mapping[str, Any] | None:
    node: Mapping[str, Any] = mapping.get("properties", mapping)
    if not isinstance(node, Mapping):
        return None
    value: Any = None
    for part in dotted.split("."):
        value = node.get(part)
        if not isinstance(value, Mapping):
            return None
        if isinstance(value.get("properties"), Mapping):
            node = value["properties"]
        elif isinstance(value.get("fields"), Mapping):
            node = value["fields"]
        else:
            node = value
    return value if isinstance(value, Mapping) else None


def find_nested_mapping_issues(
    mapping_response: Mapping[str, Any],
    index: str,
) -> dict[str, list[str]]:
    """Inspect a get_mapping response and return incompatible nested paths per index."""
    if not isinstance(mapping_response, Mapping) and hasattr(mapping_response, "body"):
        mapping_response = mapping_response.body
    if not isinstance(mapping_response, Mapping) or not mapping_response:
        return {index: [f"{path}(missing)" for path in REQUIRED_NESTED_PATHS]}

    if isinstance(mapping_response.get("mappings"), Mapping):
        entries: Mapping[str, Any] = {index: mapping_response}
    else:
        entries = mapping_response

    result: dict[str, list[str]] = {}
    for resolved_index, entry in entries.items():
        mapping = entry.get("mappings", {}) if isinstance(entry, Mapping) else {}
        if not isinstance(mapping, Mapping):
            mapping = {}
        problems: list[str] = []
        for path in REQUIRED_NESTED_PATHS:
            field = _resolve_field(mapping, path)
            if field is None:
                problems.append(f"{path}(missing)")
            else:
                actual_type = field.get("type")
                if actual_type != "nested":
                    problems.append(f"{path}(actual={actual_type or 'object'})")
        if problems:
            result[str(resolved_index)] = problems
    return result


def _parse_timeout(raw: str | float | int | None) -> float:
    if raw is None:
        return DEFAULT_TIMEOUT_SEC
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return DEFAULT_TIMEOUT_SEC
        try:
            value = float(text)
        except ValueError:
            return DEFAULT_TIMEOUT_SEC
    else:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return DEFAULT_TIMEOUT_SEC
    if math.isnan(value) or math.isinf(value):
        return DEFAULT_TIMEOUT_SEC
    return min(max(value, MIN_TIMEOUT_SEC), MAX_TIMEOUT_SEC)


def startup_mapping_check_enabled(
    environ: Mapping[str, str] | None = None,
    *,
    default: bool = False,
) -> bool:
    env = os.environ if environ is None else environ
    raw = (env.get("ES_STARTUP_MAPPING_CHECK") or "").strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    if (env.get("ES_LIVE_CHECK") or "").strip() == "1":
        return True
    return default


def _build_probe_es(environ: Mapping[str, str], timeout_sec: float) -> Elasticsearch:
    es_url = (environ.get("ES_URL") or "").strip()
    service_token = (environ.get("ES_SERVICE_TOKEN") or "").strip()
    es_username = environ.get("ES_USERNAME")
    es_password = environ.get("ES_PASSWORD")
    ca_cert = Path(__file__).resolve().parents[2] / "agent" / "certs" / "http_ca.crt"

    kwargs: dict[str, Any] = {
        "ca_certs": str(ca_cert) if ca_cert.exists() else None,
        "ssl_assert_hostname": False,
        "request_timeout": timeout_sec,
        "max_retries": 0,
    }
    if service_token:
        kwargs["bearer_auth"] = service_token
    elif es_username is not None or es_password is not None:
        kwargs["basic_auth"] = (es_username, es_password)
    return Elasticsearch(es_url, **kwargs)


def run_startup_es_mapping_check(
    *,
    es: Any = None,
    indexes: Sequence[str] | None = None,
    timeout_sec: float | None = None,
    environ: Mapping[str, str] | None = None,
    logger: logging.Logger | None = None,
) -> dict[str, Any]:
    """Run a bounded read-only nested mapping check and log warnings without raising."""
    log = logger or logging.getLogger("uvicorn.error")
    env = os.environ if environ is None else environ
    owned_client = False
    client = es

    try:
        timeout = (
            _parse_timeout(timeout_sec)
            if timeout_sec is not None
            else _parse_timeout(env.get("ES_STARTUP_MAPPING_CHECK_TIMEOUT"))
        )

        if client is None:
            if not (env.get("ES_URL") or "").strip():
                return {
                    "status": "skipped",
                    "reason": "es_url_unset",
                    "checked": 0,
                    "incompatible": {},
                    "missing": [],
                    "truncated": False,
                }
            if es_client.using_mock_es():
                return {
                    "status": "skipped",
                    "reason": "mock_es",
                    "checked": 0,
                    "incompatible": {},
                    "missing": [],
                    "truncated": False,
                }

        if indexes is None:
            if not es_client.ALL_INDEXES:
                es_client.init_index_cache(live_check=False)
            raw_indexes: Sequence[str] = list(es_client.ALL_INDEXES)
        else:
            raw_indexes = indexes

        unique: list[str] = []
        seen: set[str] = set()
        for item in raw_indexes:
            name = str(item).strip() if item is not None else ""
            if name and name not in seen:
                seen.add(name)
                unique.append(name)

        truncated = len(unique) > MAX_INDEXES_CHECKED
        targets = unique[:MAX_INDEXES_CHECKED]
        if not targets:
            return {
                "status": "skipped",
                "reason": "no_indexes",
                "checked": 0,
                "incompatible": {},
                "missing": [],
                "truncated": False,
            }

        if client is None:
            client = _build_probe_es(env, timeout)
            owned_client = True

        deadline = time.monotonic() + min(timeout * 3.0, 10.0)
        checked = 0
        incompatible: dict[str, list[str]] = {}
        missing: list[str] = []
        unreachable = False

        for idx in targets:
            if checked > 0 and time.monotonic() >= deadline:
                log.warning(
                    "[ES mapping check] WARNING: time budget reached after checked=%d index(es); "
                    "skipping remaining %d index(es).",
                    checked,
                    len(targets) - checked,
                )
                truncated = True
                break
            try:
                resp = client.indices.get_mapping(index=idx)
            except Exception as exc:
                status_code = getattr(exc, "status_code", None)
                if status_code == 404:
                    missing.append(idx)
                    checked += 1
                    log.warning(
                        "[ES mapping check] WARNING: index=%s does not exist (404); "
                        "queries targeting it will fail unless created or excluded via INDEXES_CONFIG.",
                        idx,
                    )
                    continue
                log.warning(
                    "[ES mapping check] WARNING: skipped remaining checks after index=%s "
                    "due to %s (status=%s); API startup continues.",
                    idx,
                    type(exc).__name__,
                    status_code,
                )
                unreachable = True
                break

            checked += 1
            issues = find_nested_mapping_issues(resp, idx)
            for resolved_idx, problems in issues.items():
                incompatible[resolved_idx] = problems
                log.warning(
                    "[ES mapping check] WARNING: index=%s has incompatible nested mapping (%s). "
                    "Queries using multidim_event_json.Event/Event_Timeline will fail with "
                    "'failed to find nested object'. Fix: recreate with "
                    "docs/es help/InfoExtraction-MultiDim-mapping.yaml and _reindex, "
                    "or exclude via INDEXES_CONFIG.",
                    resolved_idx,
                    ", ".join(problems),
                )

        if unreachable and not incompatible and not missing:
            status = "unreachable"
        elif incompatible or missing or unreachable:
            status = "warning"
        else:
            status = "ok"

        summary = {
            "status": status,
            "checked": checked,
            "incompatible": incompatible,
            "missing": missing,
            "truncated": truncated,
        }
        if status == "ok":
            log.info(
                "[ES mapping check] OK: checked=%d index(es), all required nested paths present.",
                checked,
            )
        else:
            log.warning(
                "[ES mapping check] SUMMARY status=%s checked=%d incompatible=%d missing=%d truncated=%s",
                status,
                checked,
                len(incompatible),
                len(missing),
                truncated,
            )
        return summary
    except Exception as exc:
        log.warning(
            "[ES mapping check] WARNING: check failed due to %s; API startup continues.",
            type(exc).__name__,
        )
        return {
            "status": "unreachable",
            "checked": 0,
            "incompatible": {},
            "missing": [],
            "truncated": False,
        }
    finally:
        if owned_client and client is not None:
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass


def main(argv: Sequence[str] | None = None) -> int:
    _ = argv
    bootstrap_env()
    result = run_startup_es_mapping_check()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if result.get("status") == "ok":
        return 0
    if result.get("status") == "skipped":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
