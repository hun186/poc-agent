"""Existing report-generation environment defaults, shared with operator views."""
import os

REPORT_EVIDENCE_DEFAULTS = {
    "REPORT_MAX_EVIDENCE_SNIPS": 120,
    "REPORT_MAX_EVIDENCE_SNIPS_FRONTEND": 150,
    "REPORT_EV_NOTE_CHAR_LIMIT": 0,
    "REPORT_EV_TITLE_CHAR_LIMIT": 0,
    "REPORT_EV_NOTE_TOTAL_BUDGET": 0,
}
RESTRICTED_REPORT_EVIDENCE_LIMIT = 120


def report_evidence_limit(name: str) -> int:
    return int(os.getenv(name, str(REPORT_EVIDENCE_DEFAULTS[name])))
