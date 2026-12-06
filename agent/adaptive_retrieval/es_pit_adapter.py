"""Explicit, single-round Elasticsearch PIT transport for future SRAF N-round Jobs.

This module is NOT wired into production API/ReportJobWorker. A trusted caller
must inject an authorized ES client, an immutable *trusted* QueryConstraints
object, and the caller's actual authorized index allowlist. No import-time IO.

Unlike legacy safe_search, this path forbids ignored missing indexes, missing
shards and unverified ES pages. Uses a PIT and stable _shard_doc tie breaker
for search_after; the existing canonical RoundESPageFence still decides
page-chain completeness, not semantic request-wide coverage or Word readiness.
"""
from __future__ import annotations

from agent.arc_mode import arc_shadow_enabled

from dataclasses import dataclass, field
from typing import Any

from agent.es.query_body import build_main_query_body
from .contracts import QueryConstraints
from .coordinator import AdaptiveRequestCoordinator, _RoundLexicalStrategy
from .es_page_fence import PageFenceError, RoundESPageFence
from .planner import (BoundNextRoundPlan, _list_of_terms, mixed_term_partitions,
                      _validate_cooperative_lexical)
from .arc_deep_resource_metrics import measured_es_call
from .arc_deep_planner_hint import (candidate_expansion_scope_enabled,
                                    pressure_query_scope_enabled, PRESSURE_QUERY_MODES)


class LiveRoundESFailure(ValueError):
    """Reason code only: never leak client errors, private URLs or ES hits."""


@dataclass(frozen=True)
class FencedESRound:
    """Private hit batch for a trusted request-wide evaluator, never for UI."""

    hits: list[dict[str, Any]]
    audit: dict[str, object]
    # Actual frozen query compilation, not the requested planner mode.
    _arc_applied_strategy: str = field(default="baseline", repr=False, compare=False)

    @property
    def request_wide_attested(self) -> bool:
        # One complete PIT page chain is NOT full query/semantic coverage.
        return False


def _response(value: Any) -> dict[str, Any]:
    body = value if type(value) is dict else getattr(value, "body", None)
    if type(body) is not dict:
        raise LiveRoundESFailure("untrusted_es_transport_response")
    return body


def _pit(value: Any) -> str:
    if type(value) is not str or not 1 <= len(value) <= 4096:
        raise LiveRoundESFailure("untrusted_es_pit_identity")
    return value


def _timeout(coordinator: AdaptiveRequestCoordinator, limit_seconds: int) -> int:
    remaining = coordinator._budget.snapshot()
    seconds = remaining.remaining_seconds - remaining.generation_reserve_seconds
    if seconds <= 0:
        raise LiveRoundESFailure("es_retrieval_budget_exhausted")
    return min(seconds, limit_seconds)


def _required_entity_filter(entity: str) -> dict[str, Any]:
    """Require each server-owned entity somewhere in known SRAF text fields.

    Outer and child nested contexts must be entered separately. This is a
    conservative document *candidate* constraint: downstream canonical
    Evidence checks still decide whether any Event is admissible.
    """
    outer_should = [
        {"match_phrase": {"multidim_event_json.article_title": entity}},
        {"match_phrase": {"multidim_event_json.core_entities": entity}},
    ]
    children = {
        "Event": ("subject", "object", "location"),
        "Event_Timeline": ("description",),
        "Person": ("name",),
        "Involved_Parties": ("party_name",),
        "evidence_snippets": ("text",),
    }
    for child, fields in children.items():
        path = f"multidim_event_json.{child}"
        outer_should.append({"nested": {
            "path": path, "score_mode": "none",
            "query": {"bool": {
                "should": [
                    {"match_phrase": {f"{path}.{field}": entity}}
                    for field in fields
                ],
                "minimum_should_match": 1,
            }},
        }})
    return {"bool": {
        "should": [
            {"match_phrase": {"communication.subject": entity}},
            {"nested": {
                "path": "multidim_event_json", "score_mode": "none",
                "query": {"bool": {
                    "should": outer_should,
                    "minimum_should_match": 1,
                }},
            }},
        ],
        "minimum_should_match": 1,
    }}


def _query(
    constraints: QueryConstraints,
    *,
    optional_terms: tuple[str, ...],
    page_size: int,
    _arc_candidate_expansion: bool = False,
    _arc_pressure_query: str = "none",
    _arc_mixed_expand_terms: tuple[str, ...] = (),
    _lexical_strategy: _RoundLexicalStrategy | None = None,
) -> dict[str, Any]:
    # Do not accept a plan's own DSL, indexes, dates, or scope fields.
    # The existing query builder creates nested Event/Timeline date candidate
    # clauses; canonical evidence verification must still enforce exact dates.
    cooperative = None
    prepared = None
    if _lexical_strategy is not None:
        if (type(_lexical_strategy) is not _RoundLexicalStrategy
                or _lexical_strategy.constraints is not constraints
                or _lexical_strategy.optional_terms != optional_terms):
            raise LiveRoundESFailure("untrusted_round_lexical_strategy")
        plan = _lexical_strategy.approved_plan
        cooperative = plan._cooperative_lexical if plan is not None else None
        prepared = _lexical_strategy.prepared_initial
        if prepared is not None:
            from .query_preparation import validate_initial_preparation
            try:
                validate_initial_preparation(prepared, constraints)
                if (plan is not None or _lexical_strategy.round_number != 1
                        or optional_terms or _arc_candidate_expansion
                        or _arc_pressure_query != "none" or _arc_mixed_expand_terms
                        or _lexical_strategy.core_terms != prepared.core_terms
                        or _lexical_strategy.effective_terms != prepared.effective_terms
                        or _lexical_strategy.history_terms != prepared.core_terms
                        or _lexical_strategy.term_groups != tuple(
                            frozenset(g) for g in prepared.term_groups)):
                    raise ValueError("initial_preparation_unverified")
            except Exception:
                raise LiveRoundESFailure("untrusted_round_lexical_strategy") from None
        elif cooperative is None:
            if _lexical_strategy.core_terms != constraints.original_core_terms:
                raise LiveRoundESFailure("untrusted_round_lexical_strategy")
        else:
            try:
                validated = _validate_cooperative_lexical(
                    cooperative.core_terms, cooperative.term_groups, optional_terms)
                if (constraints.keyword_policy != "flexible"
                        or plan.constraints is not constraints
                        or plan.round_number != _lexical_strategy.round_number
                        or plan.optional_terms != optional_terms
                        or _lexical_strategy.core_terms != validated.core_terms
                        or _lexical_strategy.term_groups != tuple(frozenset(g) for g in validated.term_groups)
                        or _lexical_strategy.effective_terms != validated.core_terms + optional_terms
                        or _arc_candidate_expansion or _arc_pressure_query != "none"
                        or _arc_mixed_expand_terms):
                    raise ValueError("invalid_cooperative_lexical")
            except Exception:
                raise LiveRoundESFailure("untrusted_round_lexical_strategy") from None
    query_terms = list(constraints.original_core_terms if _lexical_strategy is None
                       else _lexical_strategy.core_terms)
    all_terms = (list(prepared.effective_terms) if prepared is not None
                 else query_terms + list(optional_terms))
    # Mixed mode partitions existing terms, never invents a new query or
    # changes the mandatory filters. Each term still participates in the
    # legacy all_terms candidate clauses.
    if (type(_arc_mixed_expand_terms) is not tuple
            or (_arc_mixed_expand_terms and (
                _arc_pressure_query != "focus" or _arc_candidate_expansion
                or not set(_arc_mixed_expand_terms) < set(optional_terms)
                or len(set(_arc_mixed_expand_terms)) != len(_arc_mixed_expand_terms)))):
        raise LiveRoundESFailure("invalid_mixed_term_partition")
    focus_terms = tuple(t for t in optional_terms if t not in _arc_mixed_expand_terms)
    if not query_terms and not constraints.question.strip():
        raise LiveRoundESFailure("missing_trusted_query_terms")
    body = build_main_query_body(
        query=constraints.question,
        must_high_value=False, must_selected=False, size=page_size,
        date_from=constraints.event_date.start,
        date_to=constraints.event_date.end,
        selected_boost=None, high_value_boost=None,
        recency_boost=False, recency_field=None, recency_scale=None,
        with_date=constraints.event_date.source != "none",
        effective_terms=all_terms, core_terms=query_terms,
        # Reuse existing OR synonym candidate clauses. These terms are NOT
        # verified aliases or canonical keyword-group membership.
        syn_terms=(list(dict.fromkeys(t for _, terms in prepared.grouped_synonyms
                                      for t in terms)) if prepared is not None else
                   list(optional_terms) if (cooperative is not None
                    or _arc_candidate_expansion is True
                    or _arc_pressure_query == "expand") else list(_arc_mixed_expand_terms)),
        all_terms=all_terms,
        original_question=constraints.question,
    )
    if type(body) is not dict or type(body.get("query")) is not dict:
        raise LiveRoundESFailure("invalid_es_query_builder")
    # Preserve all request-wide required entities, but do NOT force every
    # document to mention all of them: comparative research may need sources
    # focused on only one side. At least one required entity must match each
    # candidate document; request-wide entity/aspect coverage is still the
    # future trusted evaluator's responsibility, NEVER this page chain's.
    # Planner-proposed optional terms cannot change this immutable filter.
    try:
        filters = body["query"]["function_score"]["query"]["bool"]["filter"]
        if type(filters) is not list:
            raise TypeError("unexpected query shape")
        if constraints.required_entities:
            filters.append({"bool": {
                "should": [
                    _required_entity_filter(entity)
                    for entity in constraints.required_entities
                ],
                "minimum_should_match": 1,
            }})
    except (KeyError, TypeError, AttributeError):
        raise LiveRoundESFailure("invalid_es_query_builder") from None
    # A5 focus is a single bounded score bonus, NOT a new mandatory
    # filter or a deletion of already validated Evidence. The entire base
    # candidate query stays unchanged, so the same PIT completeness gate
    # applies. Only planner-validated optional terms are used.
    if _arc_pressure_query == "focus":
        body["query"]["function_score"]["functions"].append({
            "filter": {"bool": {"should": [
                _required_entity_filter(term) for term in focus_terms
            ], "minimum_should_match": 1}},
            "weight": 2.0,
        })
    # PIT _shard_doc breaks ties across documents with identical _score and
    # importDT, making the next page's cursor stable within one PIT.
    body["sort"] = [
        {"_score": {"order": "desc"}},
        {"importDT": {"order": "desc", "missing": "_last"}},
        {"_shard_doc": {"order": "asc"}},
    ]
    body["size"] = page_size
    return body


def search_fenced_es_round(
    *,
    coordinator: AdaptiveRequestCoordinator,
    constraints: QueryConstraints,
    authorized_indexes: tuple[str, ...],
    client: Any,
    plan: BoundNextRoundPlan | None = None,
    page_size: int = 50,
    max_pages: int = 20,
    request_timeout_seconds: int = 20,
    execution_token: object | None = None,
    frequency_plan: Any = None,
    frequency_binding: Any = None,
    frequency_receipts: list | None = None,
) -> FencedESRound:
    """Run ONE full PIT page chain after worker-owned authorization and budget.

    Caller MUST separately attest original request/tenant RBAC and all intended
    query branches. Passing authorized_indexes is not itself an RBAC check.
    The only method here that accesses ES is this explicitly invoked function.
    It does not call complete_round, LLM or ReportJobWorker.

    PIT open consumes one admission; each search page uses a fresh PageTicket
    and ES budget admission. PIT close is mandatory cleanup even if a budget
    or ES error occurred. Errors cancel coordinator and never pass partial
    hits into the Evidence or Word pipeline.
    """
    if (type(coordinator) is not AdaptiveRequestCoordinator
            or type(constraints) is not QueryConstraints
            or coordinator._constraints is not constraints
            or type(authorized_indexes) is not tuple
            or not set(constraints.allowed_indexes).issubset(set(authorized_indexes))
            or any(type(index) is not str for index in authorized_indexes)
            or type(page_size) is not int or not 1 <= page_size <= 100
            or type(max_pages) is not int or not 1 <= max_pages <= 24
            or type(request_timeout_seconds) is not int
            or not 1 <= request_timeout_seconds <= 30
            or not all(callable(getattr(client, method, None))
                       for method in ("options", "open_point_in_time",
                                      "search", "close_point_in_time"))):
        raise LiveRoundESFailure("untrusted_es_adapter_context")

    # Root/child mapping-aware mandatory entities are compiled below, but
    # fixed-field and analysis-date semantics still need a trusted dedicated
    # adapter. Reject rather than silently dropping either hard scope.
    if constraints.fixed_fields or constraints.analysis_date.source != "none":
        raise LiveRoundESFailure("unsupported_es_hard_scope")

    round_number = coordinator.safe_progress()["round"]
    expand = False
    pressure = "none"
    mixed_expand_terms = ()
    if plan is None:
        if round_number != 1:
            raise LiveRoundESFailure("missing_next_round_strategy")
        optional_terms: tuple[str, ...] = ()
    else:
        if (type(plan) is not BoundNextRoundPlan
                or plan is not coordinator._approved_plan
                or plan.constraints is not constraints
                or plan.round_number != round_number
                or type(plan._arc_candidate_expansion) is not bool
                or type(plan._arc_pressure_query) is not str
                or plan._arc_pressure_query not in PRESSURE_QUERY_MODES
                or type(plan._arc_history_switch) is not bool
                or type(plan._arc_history_cost_choice) is not bool
                or (plan._arc_history_cost_choice and not plan._arc_history_switch)
                or (plan._arc_history_switch and (plan._arc_pressure_query != "expand"
                    or plan._arc_facet_term_positions or plan._arc_mixed_expand_positions))
                or (plan._arc_candidate_expansion and plan._arc_pressure_query != "none")
                or round_number < 2):
            raise LiveRoundESFailure("untrusted_next_round_strategy")
        try:
            optional_terms = _list_of_terms(
                list(plan.optional_terms), limit=8, max_chars=100)
            aspects = _list_of_terms(
                list(plan.target_aspects), limit=5, max_chars=120)
            if not optional_terms or not aspects:
                raise ValueError("missing_terms")
            expand = (plan._arc_candidate_expansion is True
                      and coordinator._planner._arc_deep_hint_enabled is True
                      and coordinator._planner._arc_deep_candidate_expansion_enabled is True
                      and constraints.keyword_policy == "flexible"
                      and candidate_expansion_scope_enabled())
            if (coordinator._planner._arc_deep_hint_enabled is True
                    and coordinator._planner._arc_deep_pressure_query_enabled is True
                    and constraints.keyword_policy == "flexible"
                    and pressure_query_scope_enabled(plan._arc_pressure_query)):
                pressure = plan._arc_pressure_query
            if (plan._arc_history_switch and (not coordinator._planner.history_switch_scope_active()
                    or (plan._arc_history_cost_choice
                        and not coordinator._planner.history_cost_choice_scope_active()))):
                # Revoked history-based preference does not become a focus
                # query with expand-generated terms. Keep ordinary terms only.
                pressure = "none"
            if type(plan._arc_mixed_expand_positions) is not tuple:
                raise ValueError("invalid_mixed_term_partition")
            if plan._arc_mixed_expand_positions:
                history = coordinator.history
                if not history or history[-1].number != round_number - 1:
                    raise ValueError("invalid_mixed_term_partition")
                partition, _ = mixed_term_partitions(plan, history[-1])
                if (pressure == "focus"
                        and coordinator._planner._arc_deep_facet_terms_enabled is True
                        and pressure_query_scope_enabled("expand")):
                    mixed_expand_terms = partition
                else:
                    # Never reinterpret a revoked mixed partition as an
                    # all-term focus bonus; preserve ordinary candidate terms.
                    pressure = "none"
        except Exception:
            raise LiveRoundESFailure("untrusted_next_round_strategy") from None

    try:
        lexical_strategy = coordinator._active_lexical_strategy(round_number, plan)
        if lexical_strategy.optional_terms != optional_terms:
            raise ValueError("untrusted_round_lexical_strategy")
    except ValueError:
        raise LiveRoundESFailure("untrusted_round_lexical_strategy") from None

    fence = RoundESPageFence(
        coordinator=coordinator, constraints=constraints,
        round_number=round_number, page_size=page_size, max_pages=max_pages,
        execution_token=execution_token,
    )
    # Validate the complete DSL before admitting any ES IO.
    try:
        base_query = _query(
            constraints, optional_terms=optional_terms,
            page_size=page_size,
            _lexical_strategy=lexical_strategy,
            **({"_arc_candidate_expansion": True} if expand else {}),
            **({"_arc_pressure_query": pressure} if pressure != "none" else {}),
            **({"_arc_mixed_expand_terms": mixed_expand_terms} if mixed_expand_terms else {}),
        )
    except Exception:
        raise LiveRoundESFailure("invalid_es_query_builder") from None

    # Local imports avoid the frozen-plan/adapter module cycle. No import
    # failure may be hidden inside the optional transport exception handler.
    if frequency_binding is not None:
        from .arc_deep_frequency_transport import observe_same_pit_frequency, log_same_pit_frequency
        from .arc_deep_rank_receipt import DeepRoundRankReceipt
        from agent.es.arc_native_rank_receipt import DeepNativeRankFrequency

    pit_id: str | None = None
    frequency_record = None
    frequency_groups = None
    error: str | None = None
    result: FencedESRound | None = None
    try:
        # Account for PIT-open as an ES IO, not merely metadata. Each page
        # independently claims a second nonrefundable slot before search.
        if not coordinator.admit_es_call(execution_token=execution_token):
            raise LiveRoundESFailure("es_retrieval_budget_exhausted")
        pit_resp = _response(measured_es_call(coordinator, "pit_open", client.options(
            request_timeout=_timeout(coordinator, request_timeout_seconds),
            max_retries=0, retry_on_timeout=False, retry_on_status=(),
        ).open_point_in_time,
            index=",".join(constraints.allowed_indexes),
            keep_alive="1m", ignore_unavailable=False,
            # Requires Elasticsearch Python client/server supporting PIT
            # allow_partial_search_results=False (8.17+). Fail closed on
            # older versions; never create a PIT with missing shards.
            allow_partial_search_results=False,
        ))
        pit_id = _pit(pit_resp.get("id"))

        while True:
            ticket = fence.begin_page()
            body = dict(base_query)
            body["pit"] = {"id": pit_id, "keep_alive": "1m"}
            if ticket.search_after is not None:
                body["search_after"] = list(ticket.search_after)
            response = _response(measured_es_call(coordinator, "canonical_page", client.options(
                request_timeout=_timeout(coordinator, request_timeout_seconds),
                max_retries=0, retry_on_timeout=False, retry_on_status=(),
            ).search,
                body=body, allow_partial_search_results=False,
            ))
            next_id = response.get("pit_id")
            if next_id is not None:
                pit_id = _pit(next_id)
            if fence.submit_page(ticket, response):
                result = FencedESRound(
                    hits=fence.take_complete_hits(), audit=fence.safe_audit(),
                    _arc_applied_strategy=("a5_a6_mixed" if mixed_expand_terms else
                        "a2_expand" if expand else "a5_focus" if pressure == "focus" else
                        "a6_expand" if pressure == "expand" else "baseline"))
                if frequency_binding is not None:
                    frequency_groups = tuple(frozenset(g) for g in coordinator._groups)
                    pit_id, frequency_record = observe_same_pit_frequency(
                        plan=frequency_plan, binding=frequency_binding, fence=fence,
                        client=client, pit_id=pit_id, canonical_body=base_query,
                        request_timeout_seconds=request_timeout_seconds,
                    )
                break
    except (PageFenceError, LiveRoundESFailure):
        error = "es_pit_page_chain_unverified"
    except Exception:
        error = "es_transport_unverified"
    finally:
        # The cleanup request never consumes a new search admission; PIT close
        # is required to avoid leaking ES server search contexts on failures.
        coordinator.cancel() if error is not None else None
        if pit_id is not None:
            try:
                closed = _response(measured_es_call(coordinator, "pit_close", client.options(
                    request_timeout=min(5, request_timeout_seconds),
                    max_retries=0, retry_on_timeout=False, retry_on_status=(),
                ).close_point_in_time, id=pit_id))
                if closed.get("succeeded") is not True:
                    raise LiveRoundESFailure("es_pit_cleanup_unverified")
            except Exception:
                # A failed PIT-close cannot authorize or complete anything;
                # report the cleanup failure instead of asserting full health.
                error = "es_pit_cleanup_unverified"
        if error is not None:
            coordinator.cancel()

    if error is not None or result is None:
        raise LiveRoundESFailure(error or "es_pit_page_chain_unverified")
    if frequency_record is not None:
        verified = log_same_pit_frequency(frequency_record, plan=frequency_plan,
                                          binding=frequency_binding)
        if (verified is not None and type(frequency_receipts) is list
                and not frequency_receipts and arc_shadow_enabled("SRAF_ARC_RANK_DEEP")
                and frequency_groups == tuple(frozenset(g) for g in coordinator._groups)):
            frequency = DeepNativeRankFrequency.from_record(
                verified, groups=frequency_groups,
                date_from=constraints.event_date.start, date_to=constraints.event_date.end,
            )
            if frequency is not None:
                frequency_receipts.append(DeepRoundRankReceipt(
                    frequency_plan, frequency_binding, tuple(result.hits), frequency))
    return result
