# agent/tools_es/common.py
from __future__ import annotations

import os
from contextlib import nullcontext
from functools import wraps
from typing import Any, Dict, Iterable, List, Optional, Sequence
from typing import Iterable

from agent.es.es_client import resolve_index as _resolve_es_index
from agent.es.arc_request_budget import current_arc_budget, bind_arc_budget
from agent.es.arc_ordinary_review_execution import current_review_execution, bind_review_execution
from agent.arc_ordinary_resource_metrics import current_measurement, bind_measurement
from agent.es.evidence_core.topic_audit import current_sink, bind_sink
from agent.es.evidence_core.trace import bind_task_trace, current_task_trace
from agent.es.ordinary_scope_receipt import current_ordinary_scope_capture, bind_ordinary_scope_capture
from agent.report_replay import candidate_tool_capture, observe_candidate_search
from .question_scope import (
    bind_original_report_question, get_original_report_question,
    bind_arc_user_question, get_arc_user_question,
)


_REQUIREMENT_E2E_TOOL_SCOPE_ATTR = "_requirement_e2e_acceptance_scope"
_REQUIREMENT_E2E_TOOL_PLAN_ATTR = "_requirement_e2e_admitted_plan"
# One Report/Data Agent creates fresh ES tool objects per request. Attach the
# bounded caller-supplied ORIGINAL question to each object so tool worker
# threads can restore provenance without passing it as an LLM tool argument.
_REPORT_QUESTION_TOOL_ATTR = "_sraf_original_report_question_for_tool"
_ARC_USER_QUESTION_TOOL_ATTR = "_sraf_arc_user_question_for_tool"
_REPORT_AUDIT_TOOL_ATTR = "_sraf_topic_audit_sink_for_tool"
_ARC_BUDGET_TOOL_ATTR = "_sraf_arc_budget_for_tool"
_ARC_REVIEW_TOOL_ATTR = "_sraf_arc_review_execution_for_tool"
_RESOURCE_TOOL_ATTR = "_sraf_ordinary_resource_for_tool"
_CANDIDATE_TOOL_ATTR = "_sraf_report_candidate_capture_for_tool"
_ORDINARY_SCOPE_TOOL_ATTR = "_sraf_ordinary_scope_capture_for_tool"
_EVIDENCE_TRACE_TOOL_ATTR = "_sraf_evidence_task_trace_for_tool"


def bind_requirement_acceptance(tool: Any) -> Any:
    """Capture verified E2E scope on a per-Agent tool instance.

    smolagents may execute tool.forward() in a worker thread that does not
    inherit ContextVar state.  The tool instance crosses that thread boundary,
    so capture only the current job-scoped acceptance bit on that instance.
    Production tools are bound False and can never activate the E2E scope.
    """
    from agent.external_capabilities import (
        admitted_requirement_e2e_plan, requirement_acceptance_active,
    )

    active = bool(requirement_acceptance_active())
    setattr(tool, _REPORT_QUESTION_TOOL_ATTR, get_original_report_question())
    setattr(tool, _ARC_USER_QUESTION_TOOL_ATTR, get_arc_user_question())
    setattr(tool, _REPORT_AUDIT_TOOL_ATTR, current_sink())
    setattr(tool, _ARC_BUDGET_TOOL_ATTR, current_arc_budget())
    setattr(tool, _ARC_REVIEW_TOOL_ATTR, current_review_execution())
    setattr(tool, _RESOURCE_TOOL_ATTR, current_measurement())
    setattr(tool, _CANDIDATE_TOOL_ATTR, candidate_tool_capture())
    setattr(tool, _ORDINARY_SCOPE_TOOL_ATTR, current_ordinary_scope_capture())
    setattr(tool, _EVIDENCE_TRACE_TOOL_ATTR, current_task_trace())
    setattr(tool, _REQUIREMENT_E2E_TOOL_SCOPE_ATTR, active)
    # smolagents worker threads do not automatically inherit ContextVars.
    # Bind only the immutable plan from this verified job; production binds None.
    setattr(tool, _REQUIREMENT_E2E_TOOL_PLAN_ATTR,
            admitted_requirement_e2e_plan() if active else None)
    return tool


def requirement_acceptance_tool_scope(tool: Any):
    """Re-open the verified E2E scope inside a tool-execution thread."""
    from agent.external_capabilities import requirement_acceptance_scope

    if getattr(tool, _REQUIREMENT_E2E_TOOL_SCOPE_ATTR, False):
        return requirement_acceptance_scope(
            getattr(tool, _REQUIREMENT_E2E_TOOL_PLAN_ATTR, None))
    return nullcontext()


def propagate_requirement_acceptance(func):
    """Decorator for Tool.forward methods that may run in worker threads."""
    @wraps(func)
    def wrapped(self, *args, **kwargs):
        # Both scopes are tool-instance-bound and reset after every call.
        # The established Requirement E2E authorization guard is unchanged.
        with requirement_acceptance_tool_scope(self):
            with bind_original_report_question(
                getattr(self, _REPORT_QUESTION_TOOL_ATTR, None)
            ), bind_arc_user_question(getattr(self, _ARC_USER_QUESTION_TOOL_ATTR, None)):
                with bind_arc_budget(getattr(self, _ARC_BUDGET_TOOL_ATTR, None)), bind_sink(getattr(self, _REPORT_AUDIT_TOOL_ATTR, None)), bind_measurement(getattr(self, _RESOURCE_TOOL_ATTR, None)):
                    capture = getattr(self, _ORDINARY_SCOPE_TOOL_ATTR, None)
                    with bind_task_trace(getattr(self, _EVIDENCE_TRACE_TOOL_ATTR, None)), bind_ordinary_scope_capture(capture), bind_review_execution(
                        getattr(self, _ARC_REVIEW_TOOL_ATTR, None)
                    ):
                        candidate = getattr(self, _CANDIDATE_TOOL_ATTR, None)
                        if capture is not None:
                            capture.begin_tool(func.__qualname__, acceptance=bool(
                                getattr(self, _REQUIREMENT_E2E_TOOL_SCOPE_ATTR, False)))
                        success = False
                        try:
                            result = func(self, *args, **kwargs)
                            if candidate is not None and func.__qualname__ == "ESSearchNews.forward":
                                observe_candidate_search(candidate, result)
                            if capture is not None:
                                success = isinstance(result, dict) and not result.get("error")
                                if success and func.__qualname__ == "ESSearchNews.forward":
                                    capture.observe_tool_evidence(result.get("evidence_snippets"))
                            return result
                        finally:
                            if capture is not None:
                                capture.end_tool(success=success)
    return wrapped


def es_tools_debug_enabled() -> bool:
    return os.getenv("ES_TOOLS_DEBUG", "0") == "1"


def dbg(*args: Any) -> None:
    """用環境變數控制 debug：ES_TOOLS_DEBUG=1 才會印。"""
    if es_tools_debug_enabled():
        print(*args)


def normalize_size(size: Optional[int], *, env_key: str = "ES_MAX_SIZE", default: int = 10000) -> int:
    max_size = int(os.getenv(env_key, str(default)))
    try:
        req = int(size) if size is not None else max_size
    except Exception:
        req = max_size
    return max(1, min(req, max_size))


def resolve_index(index_hint: Optional[str]) -> str:
    resolved = _resolve_es_index(index_hint)

    # 1) list/tuple -> join 成 ES 可吃的 "a,b,c"
    if isinstance(resolved, (list, tuple)):
        parts = [str(x).strip() for x in resolved if str(x).strip()]
        return ",".join(parts)

    s = (str(resolved) or "").strip()
    if not s:
        return s

    # 2) 防呆：如果長得像 "['a','b']" 就嘗試還原
    if s.startswith("[") and s.endswith("]"):
        try:
            import ast
            v = ast.literal_eval(s)
            if isinstance(v, (list, tuple)):
                parts = [str(x).strip() for x in v if str(x).strip()]
                return ",".join(parts)
        except Exception:
            pass

    return s



def split_indexes(resolved: Any) -> List[str]:
    """把 resolve_index 的結果轉成 list[str]，支援 'a,b,c' / list / tuple。"""
    if not resolved:
        return []
    if isinstance(resolved, (list, tuple)):
        out: List[str] = []
        for it in resolved:
            s = (str(it) or "").strip()
            if s:
                out.append(s)
        return out
    s = str(resolved).strip()
    if not s:
        return []
    return [p.strip() for p in s.split(",") if p.strip()]


def dot_get(d: Any, path: str) -> Any:
    """支援 'a.b.c' 讀取 nested dict。"""
    cur = d
    for p in (path or "").split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
        if cur is None:
            return None
    return cur


def flatten_syn_terms(grouped_syns: Dict[str, Iterable[str]]) -> List[str]:
    """把 grouped_syns 扁平化，去重、去空白，供 ES 查詢加分用。"""
    out: List[str] = []
    seen: set[str] = set()
    for syns in (grouped_syns or {}).values():
        for s in syns or []:
            if not isinstance(s, str):
                continue
            t = s.strip()
            if not t or t in seen:
                continue
            seen.add(t)
            out.append(t)
    return out


def term_groups_to_jsonable(term_groups: Iterable[Iterable[str]]) -> List[List[str]]:
    """term_groups 常是 list[set]，轉成 list[list] 才好序列化。"""
    out: List[List[str]] = []
    for g in term_groups or []:
        try:
            out.append(sorted([str(x) for x in g if str(x).strip()]))
        except Exception:
            out.append([])
    return out


def build_query_meta(
    *,
    raw_query: str,
    es_query: str,
    core_terms: List[str],
    syn_terms: List[str],
    effective_terms: List[str],
    manual_terms_in_q: List[str],
    is_manual_entity_query: bool,
    term_groups: Iterable[Iterable[str]],
    date_from: Optional[str],
    date_to: Optional[str],
) -> Dict[str, Any]:
    qm = {
        "query": raw_query,
        "es_query": es_query,
        "core_terms": core_terms or [],
        "syn_terms": syn_terms or [],
        "effective_terms": effective_terms or [],
        "manual_terms_in_q": manual_terms_in_q or [],
        "is_manual_entity_query": bool(is_manual_entity_query),
        "term_groups": term_groups_to_jsonable(term_groups),
        "date_from": date_from,
        "date_to": date_to,
    }
    # Metadata intentionally carries the authorized question to the caller,
    # but logging must not duplicate private prompts, index hints or terms.
    dbg("[es_tools] query_meta populated (content redacted)")
    return qm
