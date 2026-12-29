"""Existing report-generation environment defaults, shared with operator views."""
import os
from collections.abc import Mapping

REPORT_EVIDENCE_DEFAULTS = {
    "REPORT_MAX_EVIDENCE_SNIPS": 120,
    "REPORT_MAX_EVIDENCE_SNIPS_FRONTEND": 150,
    "REPORT_EV_NOTE_CHAR_LIMIT": 0,
    "REPORT_EV_TITLE_CHAR_LIMIT": 0,
    "REPORT_EV_NOTE_TOTAL_BUDGET": 0,
}
A9_REPLAY_EVIDENCE_LIMIT = 120
LEGACY_DEEP_REPORT_EVIDENCE_LIMIT = 120
DEEP_REPORT_PROMPT_CHARS = 200_000
DEEP_REPORT_SHARED_EVIDENCE = "SRAF_DEEP_REPORT_SHARED_EVIDENCE"


def report_evidence_limit(name: str) -> int:
    return int(os.getenv(name, str(REPORT_EVIDENCE_DEFAULTS[name])))


def shared_deep_report_evidence(env: Mapping[str, str]) -> bool:
    return env.get(DEEP_REPORT_SHARED_EVIDENCE) == "1"


def legacy_deep_report_evidence_limit(ordinary_limit: int) -> int:
    return min(LEGACY_DEEP_REPORT_EVIDENCE_LIMIT, ordinary_limit)
