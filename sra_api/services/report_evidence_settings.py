"""Separate live report limits from the saved dotenv input and process scope."""
from collections.abc import Mapping

from config.bootstrap import dotenv_startup
from config.report_evidence_file import EvidenceFileUnavailable, evidence_file_writable, read_evidence_file
from shared.requirement_runtime import dispatch_allowed


def evidence_settings_state(current: Mapping[str, int | None], *, allow_edit: bool) -> dict:
    startup = dotenv_startup()
    sources = startup[1] if startup else {}
    saved = None
    writable = False
    if startup is not None:
        try:
            saved = read_evidence_file(startup[0])
            writable = allow_edit and evidence_file_writable(startup[0], saved)
        except (OSError, EvidenceFileUnavailable):
            pass
    fields = {}
    for name, effective in current.items():
        source = sources.get(name, "default") if startup else "unknown"
        has_saved = saved is not None and name in saved.saved
        value = saved.saved.get(name) if saved else None
        overridden = has_saved and source == "environment"
        pending = None
        if saved is not None and source != "unknown":
            if source == "environment":
                pending = False
            elif has_saved and value is not None:
                pending = effective != value
            elif not has_saved:
                pending = source == "local"
        fields[name] = {
            "saved": value,
            "saved_state": ("unavailable" if saved is None else "unset" if not has_saved
                            else "unresolved" if value is None else "set"),
            "source": source, "overridden": overridden, "pending": pending,
        }
    comparisons = [item["pending"] for item in fields.values()]
    overridden = any(field["overridden"] and field["saved"] != current[name]
                     for name, field in fields.items())
    consistency = ("different" if True in comparisons else "overridden" if overridden else
                   "unknown" if None in comparisons else "matching")
    return {"writable": writable, "revision": saved.revision if saved else None, "fields": fields,
            "environment_values": {name: current[name] for name, field in fields.items()
                                   if field["source"] == "environment"},
            "consistency": consistency}


def evidence_processes(state, current: dict, consistency: str) -> list[dict]:
    worker = getattr(state, "report_job_worker", None)
    thread = getattr(worker, "thread", None)
    active = thread is not None and thread.is_alive()
    enabled = getattr(state, "requirement_scheduler_enabled", False)
    runtime = getattr(state, "requirement_scheduler_runtime", "")
    if not enabled:
        optional = "disabled"
    elif not runtime:
        optional = "not_observed"
    else:
        optional = "ready" if dispatch_allowed(runtime) else "unavailable"
    worker_observation = ("disabled" if not enabled else
                          "dispatch_readiness" if runtime else "unconfirmed")
    return [
        {"name": "api", "status": "ready", "values": current, "consistency": consistency,
         "observation": "current_api"},
        {"name": "report_job", "status": "ready" if active else "not_running",
         "values": current if active else None, "consistency": consistency if active else "unknown",
         "observation": "shared_environment" if active else "unconfirmed"},
        {"name": "schedule", "status": optional, "values": None, "consistency": "not_applicable",
         "observation": worker_observation},
        {"name": "handoff", "status": optional, "values": None, "consistency": "not_applicable",
         "observation": worker_observation},
        {"name": "independent", "status": "not_observed", "values": None, "consistency": "unknown",
         "observation": "unconfirmed"},
    ]
