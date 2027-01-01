"""Optional non-mutating DataAgent model.generate timing observation.

Only existing production LiteLLMModel instances are instrumented.  No provider
request is emitted here; callbacks transparently preserve args, result and
exceptions.  A synthetic E2E semantic model must never be instrumented.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import logging
import math
import time
from typing import Any

import requests
from smolagents import LiteLLMModel
from smolagents.memory import ActionStep
from smolagents.utils import AgentMaxStepsError, AgentParsingError

from agent.llm_utils.ollama_client import _llm_failure_category
from agent.arc_ordinary_resource_metrics import observed_attempt

logger = logging.getLogger(__name__)

OLLAMA_CODE_OUTPUT_STALLED = "ollama_code_output_stalled"
MIN_CONSECUTIVE_PARSE_FAILURES = 3
MAX_OBSERVED_STEPS = 64


class OllamaCodeOutputStalled(ValueError):
    def __init__(self):
        super().__init__(
            "資料代理人多次未取得可執行程式碼，任務未進入工具執行。"
            "請維護者核對 Ollama 模型與同一端點的基本推論。"
        )


class DataAgentProviderFailure(ValueError):
    def __init__(self, category: str):
        super().__init__("資料代理人未能完成模型呼叫。")
        self.category = category


@dataclass
class _RunObservation:
    model: Any
    failure: str | None = None


_active_run: ContextVar[_RunObservation | None] = ContextVar("data_agent_diagnostic_run", default=None)


@contextmanager
def observe_code_agent_run(agent: Any):
    observation = _RunObservation(getattr(agent, "model", None))
    token = _active_run.set(observation)
    try:
        yield observation
    finally:
        _active_run.reset(token)


def _action_has_no_executable_code(step: ActionStep) -> bool:
    if step.model_output_message is None:
        return False
    code = getattr(step, "code_action", None)
    if isinstance(step.error, AgentParsingError):
        return not code and not step.tool_calls and not step.observations
    # Some versions pass the empty string to the local Python interpreter.
    # Executing a blank string cannot call a business tool. Any nonblank code
    # or an execution error still disqualifies the model-format diagnosis.
    calls = step.tool_calls
    return (step.error is None and isinstance(code, str) and not code.strip()
            and isinstance(calls, list) and len(calls) == 1
            and getattr(calls[0], "name", None) == "python_interpreter"
            and getattr(calls[0], "arguments", None) == code)


def ollama_code_output_stalled(agent: Any) -> bool:
    """Read this CodeAgent's completed action steps without recording content."""
    model = getattr(agent, "model", None)
    model_id = getattr(model, "model_id", None)
    if not isinstance(model, LiteLLMModel) or not isinstance(model_id, str):
        return False
    if model_id.partition("/")[0] not in {"ollama_chat", "ollama"}:
        return False
    if not getattr(model.generate, "_sraf_data_agent_observed", False):
        return False

    steps = getattr(getattr(agent, "memory", None), "steps", None)
    if not isinstance(steps, list) or len(steps) > MAX_OBSERVED_STEPS:
        return False
    actions = [step for step in steps if isinstance(step, ActionStep)]
    if not actions or not isinstance(actions[-1].error, AgentMaxStepsError):
        return False

    # Require completed model responses and no executable code in this run.
    # A tool returning zero hits or raising an error is a different outcome.
    attempts = actions[:-1]
    return len(attempts) >= MIN_CONSECUTIVE_PARSE_FAILURES and all(
        _action_has_no_executable_code(step) for step in attempts
    )

# Never emit exception text, prompt, response, model IDs, endpoints or keys.
_LITELLM_ERROR_CATEGORIES = {
    "Timeout": "provider_timeout",
    "APITimeoutError": "provider_timeout",
    "RateLimitError": "provider_rate_limited",
    "ServiceUnavailableError": "provider_unavailable",
    "APIConnectionError": "provider_connection_error",
    "InternalServerError": "provider_error",
    "APIError": "provider_error",
    "BadRequestError": "provider_error",
    "AuthenticationError": "provider_error",
    "PermissionDeniedError": "provider_error",
}


def _data_agent_error_category(exc: Exception) -> str:
    """Categorize actual exception objects, not sensitive message text."""
    pending: list[BaseException] = [exc]
    visited: set[int] = set()
    while pending and len(visited) < 12:
        current = pending.pop()
        if id(current) in visited:
            continue
        visited.add(id(current))
        if isinstance(current, requests.exceptions.RequestException):
            return _llm_failure_category(current)
        if isinstance(current, TimeoutError):
            return "provider_timeout"
        cls = type(current)
        if cls.__module__.startswith(("litellm.", "litellm_exceptions.")):
            category = _LITELLM_ERROR_CATEGORIES.get(cls.__name__)
            if category is not None:
                return category
        for child in (current.__cause__, current.__context__, *current.args[:4]):
            if isinstance(child, BaseException) and id(child) not in visited:
                pending.append(child)
    return "provider_error"


def observe_data_agent_model(model: Any) -> Any:
    """Wrap *only* the instance's generate method; retain its concrete type.

    If an incompatible future smolagents version forbids method wrapping,
    production model creation must still work: report the instrumentation gap,
    never mark its calls as observed.
    """
    generate = getattr(model, "generate", None)
    if not callable(generate):
        logger.warning(
            "[llm_call] stage=data_agent outcome=not_observed category=generate_unavailable"
        )
        return model
    if getattr(generate, "_sraf_data_agent_observed", False):
        return model

    @wraps(generate)
    def observed_generate(*args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            result = observed_attempt("data_agent_generate", generate, *args, **kwargs)
        except Exception as exc:
            elapsed = time.perf_counter() - started
            if not math.isfinite(elapsed):
                elapsed = 0.0
            category = _data_agent_error_category(exc)
            observation = _active_run.get()
            if observation is not None and observation.model is model:
                observation.failure = category
            logger.warning(
                "[llm_call] stage=data_agent outcome=error category=%s "
                "elapsed_sec=%.3f requests_timeout_sec=unknown",
                category, max(0.0, elapsed),
            )
            raise
        elapsed = time.perf_counter() - started
        if not math.isfinite(elapsed):
            elapsed = 0.0
        (logger.warning if elapsed >= 30 else logger.info)(
            "[llm_call] stage=data_agent outcome=success category=none "
            "elapsed_sec=%.3f requests_timeout_sec=unknown",
            max(0.0, elapsed),
        )
        return result

    observed_generate._sraf_data_agent_observed = True
    try:
        model.generate = observed_generate
    except (AttributeError, TypeError):
        logger.warning(
            "[llm_call] stage=data_agent outcome=not_observed category=generate_readonly"
        )
    return model
