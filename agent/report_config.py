"""Resolve the ordinary report's model and timeout at import time."""
import os

DEFAULT_REPORT_TIMEOUT = 300.0


def _report_model():
    if value := os.getenv("REPORT_MODEL_ID"):
        return value, "REPORT_MODEL_ID"
    if value := os.getenv("MODEL_ID"):
        return value, "MODEL_ID"
    return "gpt-oss:120b-32k", None


def _env_float(name: str) -> float | None:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if value <= 0:
        print(f"[report] invalid {name}; using the fallback")
        return None
    return value


def _report_timeout() -> tuple[float, str | None]:
    legacy = _env_float("REPORT_TIMEOUT")
    current = _env_float("REPORT_LLM_TIMEOUT")
    if current is not None:
        return current, "REPORT_LLM_TIMEOUT"
    if legacy is not None:
        return legacy, "REPORT_TIMEOUT"
    return DEFAULT_REPORT_TIMEOUT, None


REPORT_MODEL_ID, REPORT_MODEL_SOURCE_KEY = _report_model()
REPORT_LLM_TIMEOUT, REPORT_TIMEOUT_SOURCE_KEY = _report_timeout()
