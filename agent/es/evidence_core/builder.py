#agent/es/evidence_core/builder.py
from __future__ import annotations

from agent.arc_mode import arc_shadow_enabled
from agent.es.ordinary_scope_receipt import current_ordinary_scope_capture

import json
import logging
import os
from dataclasses import replace
from typing import Any, Dict, List, Optional, Set, Tuple

from .models import EvidenceBuildConfig, EvidenceSnippet, HitDoc
from .parser import parse_es_hits
from .trace import EvidenceTrace
from .retrieval_health import assess_retrieval_slice
from .snippet import build_evidence_snippet
from .rescue import bounded_rescue, TARGET_EVIDENCE_COUNT
from .source_refill import source_refill_candidates
from .topic_match import match_topic
from .text_norm import normalize_for_match
from .fair_budget import MAX_SCAN_CITATIONS, MAX_VALID_EVIDENCE, select_valid_fair_evidence
from .topic_shadow import observe_topic_shadow
from .question_anchor import derive_explicit_question_anchor
from .topic_adaptive import consider_low_count, log_adaptive
from .group_frequency import log_group_frequency, observe_group_frequency
from .arc_rank_shadow import (observe_rank_shadow, log_rank_shadow,
                              _observe_rank_for_deep_order, MAX_ROWS as ARC_RANK_MAX_ROWS)
from ..arc_native_rank_receipt import NativeRankFrequency, DeepNativeRankFrequency
from .arc_tighten_shadow import CandidatePressure, observe_tightening, log_tightening
from .arc_relax_shadow import (StrictSliceCounts, observe_low_volume, log_low_volume,
                               prepare_low_volume_pilot, FacetRelaxPlan)
from ..arc_request_budget import ArcRequestBudget, bind_arc_budget, current_arc_budget
from .prose_anchor import propose_prose_shadow_anchor
from .topic_audit import record as record_topic_audit


logger = logging.getLogger(__name__)
_ARC_QUESTION_UNSET = object()


def collect_snippets(
    hits: List[HitDoc],
    *,
    date_from: Optional[str],
    date_to: Optional[str],
    term_groups: List[Set[str]],
    min_groups_required: Optional[int],
    allowed_years: Optional[Set[int]] = None,
    trace: EvidenceTrace | None = None,
    stage: str = "strict",
    arc_counts: StrictSliceCounts | None = None,
) -> List[EvidenceSnippet]:
    out: List[EvidenceSnippet] = []
    for h in hits:
        for citation_ordinal, c in enumerate(h.citations):
            reason: list[str] | None = [] if trace is not None or arc_counts is not None else None
            if arc_counts is not None:
                arc_counts.inspected += 1
            ev = build_evidence_snippet(
                h, c, date_from=date_from, date_to=date_to,
                allowed_years=allowed_years, rejection_reason=reason,
            )
            if ev is None:
                if arc_counts is not None:
                    arc_counts.reject(reason[0] if reason else "unknown")
                if trace is not None:
                    trace.citation(
                        stage=stage, hit_ordinal=h.source_hit_ordinal,
                        citation_ordinal=citation_ordinal,
                        reason=reason[0] if reason else "date_unknown",
                    )
                continue

            if arc_counts is not None:
                arc_counts.canonical_eligible += 1
            ok, hit_terms, scope, gh = match_topic(
                ev.text, h.subject, h.article_title, term_groups,
                min_groups_required=min_groups_required
            )
            if trace is not None and stage == "strict":
                trace.strict_group_hits(gh)
            if not ok:
                if arc_counts is not None:
                    arc_counts.topic_rejected += 1
                if trace is not None:
                    trace.citation(
                        stage=stage, hit_ordinal=h.source_hit_ordinal,
                        citation_ordinal=citation_ordinal, reason="topic_rejected",
                    )
                continue
            if trace is not None:
                trace.citation(
                    stage=stage, hit_ordinal=h.source_hit_ordinal,
                    citation_ordinal=citation_ordinal, reason="accepted",
                )

            ev.match_policy = "relaxed" if min_groups_required is not None else "strict"
            ev.match_scope = scope
            ev.group_hits = gh

            if hit_terms:
                ev.synonym_hits = sorted(hit_terms)

            if scope == "meta":
                ev.weak_evidence = True

            out.append(ev)

    return out


def serialize_evidence_snippet(e: EvidenceSnippet, *, include_source_hit_ordinal: bool = False) -> dict:
    """Shared exact builder row projection; no provenance by default."""
    return {
        "uuid": e.uuid,
        **({"__sraf_source_hit_ordinal": e.source_hit_ordinal}
           if include_source_hit_ordinal else {}),
        # Only available when opt-in internal provenance is requested.
        # Prevent two distinct nested blocks with identical Event IDs
        # and text being accidentally deduplicated across planner rounds.
        **({"__sraf_block_index": e.block_index}
           if include_source_hit_ordinal and e.block_index is not None else {}),
        "text": e.text,
        "date_iso": e.date_iso,
        "article_date_iso": e.article_date_iso,
        "subject": e.subject,
        "article_title": e.article_title,
        **({"paragraph_id": e.paragraph_id} if e.paragraph_id is not None else {}),
        **({"source_id": e.source_id} if e.source_id is not None else {}),
        **({"event_ids": e.event_ids} if e.event_ids else {}),
        **({"event_time_candidates": e.event_time_candidates} if e.event_time_candidates else {}),
        **({"matched_event_time_candidates": e.matched_event_time_candidates} if e.event_time_candidates else {}),
        **({"structured_time_context": True} if e.structured_time_context else {}),
        **({"synonym_hits": e.synonym_hits} if e.synonym_hits else {}),
        "match_policy": e.match_policy,
        "match_scope": e.match_scope,
        "group_hits": e.group_hits,
        **({"weak_evidence": True} if e.weak_evidence else {}),
    }


def build_hits_and_evidence(
    es_hits: List[Dict[str, Any]],
    *,
    date_from: Optional[str],
    date_to: Optional[str],
    effective_terms: Optional[List[str]],
    term_groups: List[Set[str]],
    query_for_snippet: str,
    config: Optional[EvidenceBuildConfig] = None,
    allowed_years: Optional[Set[int]] = None,
    include_source_hit_ordinal: bool = False,
    original_question: Optional[str] = None,
    native_rank_frequency: NativeRankFrequency | None = None,
    deep_rank_frequency: DeepNativeRankFrequency | None = None,
    arc_candidate_pressure: CandidatePressure | None = None,
    arc_strategy_diagnostics: dict | None = None,
    _arc_shadow_question=_ARC_QUESTION_UNSET,
    _arc_ordinary_decision_audit: bool = False,
    _arc_deep_local_diagnostics: dict | None = None,
    _arc_deep_rank_order: list | None = None,
    _offline_a6_pilot: bool = False,
    _arc_deep_a6_scope=None,
    _arc_deep_a6_result: dict | None = None,
    _offline_a6_status: dict | None = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    config = config or EvidenceBuildConfig()
    # Experimental, default-OFF. Use already-returned _source only; bounded
    # global candidate+scan+text budgets, not an uncapped single-document scan.
    if os.getenv("SRAF_EVIDENCE_SHARED_SOURCE_BUDGET") == "1":
        if os.getenv("SRAF_EVIDENCE_VALID_FAIR_BUDGET") == "1":
            config = replace(
                config, shared_citation_budget=MAX_SCAN_CITATIONS,
                valid_postfilter_budget=MAX_VALID_EVIDENCE,
            )
        else:
            config = replace(config, shared_citation_budget=1024)
    term_groups = term_groups or []
    effective_terms = effective_terms or []
    shadow_question = (original_question if _arc_shadow_question is _ARC_QUESTION_UNSET
                       else _arc_shadow_question)

    evidence_trace = EvidenceTrace.from_env()
    out_hits, stats = parse_es_hits(
        es_hits, query_for_snippet=query_for_snippet, config=config,
        trace=evidence_trace,
    )

    logger.info(
        "build_hits_and_evidence: es_hits=%d out_hits=%d citations=%d inner_used=%d source_evidence_used=%d fallback_used=%d "
        "term_groups=%d effective_terms=%d date_range=%s~%s",
        stats["n_es_hits"], len(out_hits), stats["n_total_citations"], stats["n_inner_used"],
        stats["n_source_evidence_used"], stats["n_fallback_used"],
        len(term_groups), len(effective_terms),
        date_from or "N/A", date_to or "N/A",
    )

    # Explicit private offline pilot only. No env/public report caller can
    # grant this parameter. Refuse overlapping selection features so the
    # comparator is the existing legacy builder, not a different rescue policy.
    pilot = False
    deep_pilot = (_offline_a6_pilot is False
                  and type(_arc_deep_a6_scope) is tuple and len(_arc_deep_a6_scope) in (2, 3)
                  and (len(_arc_deep_a6_scope) == 2 or type(_arc_deep_a6_scope[2]) is FacetRelaxPlan)
                  and type(_arc_deep_a6_scope[0]) is ArcRequestBudget
                  and type(_arc_deep_a6_scope[1]) is int
                  and arc_shadow_enabled("SRAF_ARC_RELAX")
                  and arc_shadow_enabled("SRAF_ARC_STRATEGY"))
    if _offline_a6_pilot is True or deep_pilot:
        from agent.external_capabilities import requirement_acceptance_active
        pilot = (
            not requirement_acceptance_active()
            and current_ordinary_scope_capture() is None
            and config == EvidenceBuildConfig()
            and os.getenv("SRAF_EVIDENCE_RESCUE", "") != "1"
            and os.getenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off") == "off"
            and include_source_hit_ordinal is True
            and type(arc_candidate_pressure) is CandidatePressure
            and current_arc_budget() is not None
        )
        if type(_offline_a6_status) is dict:
            _offline_a6_status["status"] = "not_prepared" if pilot else "incompatible_scope_or_rescue"
    pilot_candidates = ()
    # 1) strict
    relax_requested = pilot or arc_shadow_enabled("SRAF_ARC_RELAX")
    arc_counts = StrictSliceCounts() if (
        relax_requested
        and type(arc_candidate_pressure) is CandidatePressure
        and current_arc_budget() is not None
    ) else None
    evidence = collect_snippets(
        out_hits,
        date_from=date_from, date_to=date_to,
        term_groups=term_groups,
        min_groups_required=None,
        allowed_years=allowed_years,
        trace=evidence_trace, stage="strict",
        arc_counts=arc_counts,
    )
    strict_evidence_count = len(evidence)
    if evidence_trace is not None:
        if not relax_requested:
            evidence_trace.stage_count("arc_relax.not_enabled", 1)
        elif type(arc_candidate_pressure) is not CandidatePressure:
            evidence_trace.stage_count("arc_relax.missing_primary_pressure", 1)
        elif arc_counts is None:
            evidence_trace.stage_count("arc_relax.missing_request_budget", 1)
        else:
            evidence_trace.stage_count("arc_relax.evaluated", 1)
    if arc_counts is not None:
        try:
            if pilot:
                # Both deep passes spend from a pre-reserved request-local
                # child scope; unrelated diagnostics cannot starve replay.
                with bind_arc_budget(_arc_deep_a6_scope[:2] if deep_pilot else current_arc_budget()):
                    low_observation, _, pilot_candidates, pilot_status = prepare_low_volume_pilot(
                        out_hits, evidence, term_groups, counts=arc_counts,
                        pressure=arc_candidate_pressure, original_question=original_question,
                        date_from=date_from, date_to=date_to, allowed_years=allowed_years,
                        **({"_complete_pit_batch": True} if deep_pilot else {}),
                        **({"_facet_plan": _arc_deep_a6_scope[2]}
                           if deep_pilot and len(_arc_deep_a6_scope) == 3 else {}),
                    )
                if deep_pilot:
                    facet_plan = _arc_deep_a6_scope[2] if len(_arc_deep_a6_scope) == 3 else None
                    low_observation["scope"] = (
                        "initial_zero_complete_pit_round"
                        if facet_plan is not None and facet_plan.initial_zero_only and not strict_evidence_count
                        else "prior_facet_deficits_complete_pit_round"
                        if facet_plan is not None and not facet_plan.initial_zero_only
                        else "complete_pit_round_parser_slice")
                if type(_offline_a6_status) is dict:
                    _offline_a6_status["status"] = pilot_status
            else:
                low_observation = observe_low_volume(
                    out_hits, evidence, term_groups, counts=arc_counts,
                    pressure=arc_candidate_pressure, original_question=shadow_question,
                    date_from=date_from, date_to=date_to, allowed_years=allowed_years,
                )
            log_low_volume(low_observation, trace=evidence_trace)
            if (type(arc_strategy_diagnostics) is dict
                    and not (deep_pilot and len(_arc_deep_a6_scope) == 3
                             and (not _arc_deep_a6_scope[2].initial_zero_only
                                  or not strict_evidence_count))):
                arc_strategy_diagnostics["low"] = low_observation
        except Exception:
            pilot_candidates = ()
            if pilot and type(_offline_a6_status) is dict:
                _offline_a6_status["status"] = "unavailable"
            log_low_volume({"schema": "sraf_arc_relax_shadow_v1", "status": "unavailable"}, trace=evidence_trace)
    # ARC A3: observation only, no ES/LLM calls or Evidence changes.
    observation = native_observation = None
    rank_order, rank_basis = [], ()
    if arc_shadow_enabled("SRAF_ARC_GROUP_FREQUENCY"):
        if evidence_trace is not None:
            evidence_trace.stage_count("group_frequency.enabled", 1)
        observation = observe_group_frequency(
            out_hits, term_groups, date_from=date_from, date_to=date_to,
            allowed_years=allowed_years,
        )
        log_group_frequency(observation, trace=evidence_trace)
        if type(_arc_deep_local_diagnostics) is dict:
            _arc_deep_local_diagnostics["frequency"] = observation
        if arc_shadow_enabled("SRAF_ARC_RANK"):
            try:
                if (type(_arc_deep_rank_order) is list and not _arc_deep_rank_order
                        and include_source_hit_ordinal is True
                        and not pilot and len(evidence) <= ARC_RANK_MAX_ROWS):
                    local_rank = _observe_rank_for_deep_order(
                        evidence, term_groups, observation, rank_order)
                    if (local_rank.get("status") == "observed_rank"
                            and local_rank.get("prefix_limited") is False
                            and local_rank.get("frequency_sample_limited") is False
                            and len(rank_order) == len(evidence)):
                        rank_basis = tuple(
                            (e, e.text, e.match_policy, e.group_hits,
                             e.weak_evidence, e.source_hit_ordinal) for e in evidence)
                else:
                    local_rank = observe_rank_shadow(evidence, term_groups, observation)
                log_rank_shadow(local_rank)
                if type(_arc_deep_local_diagnostics) is dict:
                    _arc_deep_local_diagnostics["rank"] = local_rank
            except Exception:
                # Optional diagnostics must never modify or block Evidence.
                log_rank_shadow({"schema": "sraf_arc_rank_shadow_v1",
                                 "status": "unavailable"})
    if (arc_shadow_enabled("SRAF_ARC_RANK_NATIVE") or arc_shadow_enabled("SRAF_ARC_TIGHTEN")) and type(native_rank_frequency) is NativeRankFrequency:
        try:
            native_observation = native_rank_frequency.for_builder(
                term_groups, date_from=date_from, date_to=date_to, allowed_years=allowed_years)
            if native_observation is not None and arc_shadow_enabled("SRAF_ARC_RANK_NATIVE"):
                log_rank_shadow(observe_rank_shadow(evidence, term_groups, native_observation))
        except Exception:
            log_rank_shadow({"schema": "sraf_arc_rank_shadow_v1",
                             "scope": "same_search_native_df_strict_first_prefix_not_pit",
                             "status": "unavailable"})
    if arc_shadow_enabled("SRAF_ARC_RANK_DEEP") and type(deep_rank_frequency) is DeepNativeRankFrequency:
        try:
            deep_observation = deep_rank_frequency.for_builder(
                term_groups, date_from=date_from, date_to=date_to, allowed_years=allowed_years)
            if deep_observation is not None:
                log_rank_shadow(observe_rank_shadow(evidence, term_groups, deep_observation))
        except Exception:
            log_rank_shadow({"schema": "sraf_arc_rank_shadow_v1",
                             "scope": "same_round_pit_native_df_strict_first_prefix",
                             "status": "unavailable"})
    if arc_shadow_enabled("SRAF_ARC_TIGHTEN") and type(arc_candidate_pressure) is CandidatePressure:
        try:
            high_observation = observe_tightening(
                evidence, term_groups, original_question=shadow_question,
                pressure=arc_candidate_pressure, local_frequency=observation,
                native_frequency=native_observation,
            )
            log_tightening(high_observation)
            if type(arc_strategy_diagnostics) is dict:
                arc_strategy_diagnostics["high"] = high_observation
        except Exception:
            log_tightening({"schema": "sraf_arc_tighten_shadow_v1", "status": "unavailable"})
    # #406: diagnostic only. The existing strict (or legacy zero-only
    # fallback) Evidence output remains authoritative. Neither two-group
    # matches nor meta-only matches can enter the report from this shadow.
    if evidence_trace is not None:
        # Derive only from original user report question, NOT the CodeAgent
        # search rewrite or ES query. Candidate contract is conservatively
        # explicit; no-anchor and ambiguous cases return None.
        explicit_anchor = derive_explicit_question_anchor(
            original_question, term_groups,
        )
        shadow = observe_topic_shadow(
            out_hits, date_from=date_from, date_to=date_to,
            allowed_years=allowed_years, term_groups=term_groups,
            explicit_anchor=explicit_anchor,
        )
        if shadow is not None:
            for key in (
                "inspected", "date_eligible", "strict_in_sample",
                "unanchored_text_two_group_only", "meta_only_two_group_only",
                "oversized_or_over_budget", "uninspected_by_cap",
                "explicit_subject_available",
                "explicit_subject_direct_two_group_only",
                "explicit_subject_not_direct_two_group_only",
                "strict_subject_text_anchors_in_sample",
                "same_event_subject_context_two_group_only",
                "no_same_event_subject_context_two_group_only",
                "subject_anchors_dropped_by_cap",
                "text_two_axis_only", "metadata_assisted_two_axis_only",
                "same_event_two_text_axis_only",
                "no_same_event_two_text_axis_only",
            ):
                evidence_trace.stage_count(
                    "shadow_3to2." + key, getattr(shadow, key),
                )
    logger.info("build_hits_and_evidence: evidence strict=%d", len(evidence))

    # Both stages are default OFF. Source refill additionally requires the
    # original bounded-rescue opt-in; never affect existing installations.
    rescue_enabled = os.getenv("SRAF_EVIDENCE_RESCUE", "") == "1"
    source_enabled = (
        rescue_enabled and os.getenv("SRAF_EVIDENCE_SOURCE_REFILL", "") == "1"
    )
    source_weak_candidates = []
    source_strong = []
    source_strong_added = 0
    if evidence_trace is not None:
        evidence_trace.stage_count("source_refill.enabled", int(source_enabled))
        evidence_trace.stage_count("source_refill.skipped_no_evidence", int(source_enabled and not evidence))
        evidence_trace.stage_count("bounded_rescue.enabled", int(rescue_enabled))
        evidence_trace.stage_count("bounded_rescue.skipped_no_evidence", int(rescue_enabled and not evidence))
    if source_enabled and evidence:
        # Source-only candidates are from already strong-anchored ES hits,
        # revalidated against their own structured Event/Timeline dates.
        source_strong, source_weak_candidates = source_refill_candidates(
            es_hits, out_hits, evidence,
            query_for_snippet=query_for_snippet,
            date_from=date_from, date_to=date_to,
            allowed_years=allowed_years, term_groups=term_groups,
        )
        if evidence_trace is not None:
            evidence_trace.stage_count("source_refill.strict_candidates", len(source_strong))
            evidence_trace.stage_count("source_refill.weak_candidates", len(source_weak_candidates))
        source_strong_added = 0
        for h, citation, source_ev in source_strong:
            if len(evidence) >= TARGET_EVIDENCE_COUNT:
                break
            h.citations.append(citation)
            evidence.append(source_ev)
            source_strong_added += 1
        if evidence_trace is not None:
            evidence_trace.stage_count("source_refill.strict_selected", source_strong_added)
        if source_strong_added:
            logger.info(
                "build_hits_and_evidence: source_refill_strict_count=%d",
                source_strong_added,
            )

    # First rescue from already-parsed citations before considering weaker
    # source-only candidates; strict Evidence always stays at the front.
    if rescue_enabled and evidence:
        rescued = bounded_rescue(
            out_hits, evidence,
            date_from=date_from, date_to=date_to,
            allowed_years=allowed_years, term_groups=term_groups,
        )
        if evidence_trace is not None:
            evidence_trace.stage_count("bounded_rescue.selected", len(rescued))
        if rescued:
            logger.info(
                "build_hits_and_evidence: bounded_rescue_count=%d",
                len(rescued),
            )
            evidence.extend(rescued)

    if source_enabled and source_weak_candidates and evidence:
        source_weak_added = 0
        for h, citation, source_ev in source_weak_candidates:
            if len(evidence) >= TARGET_EVIDENCE_COUNT:
                break
            h.citations.append(citation)
            evidence.append(source_ev)
            source_weak_added += 1
        if evidence_trace is not None:
            evidence_trace.stage_count("source_refill.weak_selected", source_weak_added)
            evidence_trace.stage_count(
                "source_refill.unselected_by_target",
                (len(source_strong) + len(source_weak_candidates))
                - source_strong_added - source_weak_added,
            )
        if source_weak_added:
            logger.info(
                "build_hits_and_evidence: source_refill_weak_count=%d",
                source_weak_added,
            )

    elif source_enabled and evidence_trace is not None and evidence:
        # Strict source candidates may exceed the shared low-count target
        # even when no weak source candidates were eligible.
        evidence_trace.stage_count(
            "source_refill.unselected_by_target",
            max(0, len(source_strong) - source_strong_added),
        )

    # Conditional 3->2 adaptive proposal for *low but nonzero* valid Evidence.
    # An opt-in mode is required; unlike the legacy zero-only fallback this
    # can add material to an existing strict result, so the rules are narrower:
    # two TEXT axes, a verified explicit original-question subject, and the
    # canonical per-citation Event/Timeline date guard. No ES or LLM call.
    adaptive_mode = os.getenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off")
    if evidence_trace is not None and adaptive_mode not in ("shadow", "on"):
        evidence_trace.stage_count("adaptive_3to2.status.disabled", 1)
    if adaptive_mode in ("shadow", "on"):
        anchor = derive_explicit_question_anchor(original_question, term_groups)
        anchor_source = "explicit" if anchor is not None else "none"
        # A natural-prose match is a hypothesis ONLY.  It can improve
        # SHADOW coverage measurements, NEVER grant admission in ON mode.
        if adaptive_mode == "shadow" and anchor is None:
            anchor = propose_prose_shadow_anchor(original_question, term_groups)
            if anchor is not None:
                anchor_source = "prose"
        adaptive = consider_low_count(
            out_hits, evidence,
            date_from=date_from, date_to=date_to,
            allowed_years=allowed_years, groups=term_groups,
            anchor=anchor, mode=adaptive_mode,
        )
        log_adaptive(adaptive, mode=adaptive_mode, strict_count=strict_evidence_count,
                     anchor_source=anchor_source)
        record_topic_audit(
            mode=adaptive_mode, status=adaptive.status,
            strict=strict_evidence_count, anchor_source=anchor_source,
            counts={key: getattr(adaptive, key) for key in (
                'inspected', 'date_eligible', 'two_text_axes',
                'direct_subject', 'same_event_context',
                'blocked_meta_only', 'blocked_unanchored',
                'uninspected_by_cap', 'proposed', 'selected',
            )},
        )
        if evidence_trace is not None:
            evidence_trace.stage_count("adaptive_3to2.status." + adaptive.status, 1)
            for key in (
                "inspected", "date_eligible", "two_text_axes",
                "direct_subject", "same_event_context",
                "blocked_meta_only", "blocked_unanchored",
                "uninspected_by_cap", "proposed", "selected",
            ):
                evidence_trace.stage_count(
                    "adaptive_3to2." + key, getattr(adaptive, key),
                )
            evidence_trace.stage_count(
                "adaptive_3to2.attempted",
                int(adaptive.status in ("shadow", "applied")),
            )
        if adaptive_mode == "on" and adaptive.candidates:
            evidence.extend(adaptive.candidates)

    # Only the explicit offline caller can exercise the real serialization
    # and downstream selection of these prepared rows. Normal production
    # calls retain the existing fallback/rescue sequence unchanged.
    if (pilot and pilot_candidates
            and (not deep_pilot or (arc_shadow_enabled("SRAF_ARC_RELAX")
                                   and arc_shadow_enabled("SRAF_ARC_STRATEGY")))):
        evidence.extend(pilot_candidates)
        if (deep_pilot and strict_evidence_count == 0
                and type(_arc_deep_a6_result) is dict):
            _arc_deep_a6_result["zero_strict_takeover"] = True

    legacy_relax_attempts = []
    legacy_relax_threshold = None
    legacy_relax_count = 0
    if evidence_trace is not None:
        evidence_trace.stage_count("legacy.skipped_existing_evidence", int(bool(evidence)))
        evidence_trace.stage_count("legacy.skipped_no_parsed_hits", int(not out_hits))
    # 2) relax
    if not evidence and out_hits and term_groups:
        n = len(term_groups)
        strict_req = 1 if n <= 1 else (2 if n == 2 else 3)  # n>=3 -> 3
        for req in range(strict_req - 1, 0, -1):
            legacy_relax_attempts.append(req)
            logger.warning(
                "build_hits_and_evidence: strict evidence=0 -> relax try (groups=%d strict_req=%d try_req=%d)",
                n, strict_req, req
            )
            tmp = collect_snippets(
                out_hits,
                date_from=date_from, date_to=date_to,
                term_groups=term_groups,
                min_groups_required=req,
                allowed_years=allowed_years,
                trace=evidence_trace, stage="relaxed",
            )
            logger.info("build_hits_and_evidence: evidence relaxed(req=%d)=%d", req, len(tmp))
            if tmp:
                legacy_relax_threshold = req
                legacy_relax_count = len(tmp)
                evidence = tmp
                break

    # 3) fallback：無主題詞 → 每篇取第一段
    if not evidence and out_hits and not effective_terms:
        if evidence_trace is not None:
            evidence_trace.stage_count("legacy.fallback_no_terms_attempted", 1)
        logger.warning("build_hits_and_evidence: evidence=0 and no effective_terms -> fallback pick first citation")
        for h in out_hits[:config.max_docs_for_fallback]:
            if not h.citations:
                continue
            reason: list[str] | None = [] if evidence_trace is not None else None
            ev = build_evidence_snippet(
                h, h.citations[0], date_from=date_from, date_to=date_to,
                allowed_years=allowed_years, rejection_reason=reason,
            )
            if evidence_trace is not None:
                evidence_trace.citation(
                    stage="fallback_no_terms", hit_ordinal=h.source_hit_ordinal,
                    citation_ordinal=0,
                    reason="fallback_selected" if ev else (reason[0] if reason else "date_unknown"),
                )
            if ev:
                evidence.append(ev)
        logger.info("build_hits_and_evidence: evidence fallback(no_terms)=%d", len(evidence))

    # 4) fallback：有主題詞但都 0 → any effective_term
    if not evidence and out_hits and effective_terms:
        if evidence_trace is not None:
            evidence_trace.stage_count("legacy.fallback_any_term_attempted", 1)
        logger.warning("build_hits_and_evidence: evidence=0 with effective_terms -> fallback contains-any-effective-term")
        eff_norm = [(normalize_for_match(t), t) for t in effective_terms if t]

        for h in out_hits:
            for citation_ordinal, c in enumerate(h.citations):
                reason: list[str] | None = [] if evidence_trace is not None else None
                ev = build_evidence_snippet(
                    h, c, date_from=date_from, date_to=date_to,
                    allowed_years=allowed_years, rejection_reason=reason,
                )
                if not ev:
                    if evidence_trace is not None:
                        evidence_trace.citation(
                            stage="fallback_any_term", hit_ordinal=h.source_hit_ordinal,
                            citation_ordinal=citation_ordinal,
                            reason=reason[0] if reason else "date_unknown",
                        )
                    continue

                haystack_norm = normalize_for_match((ev.text or "") + " " + (h.subject or "") + " " + (h.article_title or ""))
                hit_terms = [orig for norm, orig in eff_norm if norm and norm in haystack_norm]
                if not hit_terms:
                    if evidence_trace is not None:
                        evidence_trace.citation(
                            stage="fallback_any_term", hit_ordinal=h.source_hit_ordinal,
                            citation_ordinal=citation_ordinal, reason="topic_rejected",
                        )
                    continue

                if evidence_trace is not None:
                    evidence_trace.citation(
                        stage="fallback_any_term", hit_ordinal=h.source_hit_ordinal,
                        citation_ordinal=citation_ordinal, reason="fallback_selected",
                    )
                ev.match_scope = "fallback_any_term"
                ev.weak_evidence = True
                ev.synonym_hits = sorted(set(hit_terms))
                evidence.append(ev)

        logger.info("build_hits_and_evidence: evidence fallback(effective_terms)=%d", len(evidence))

    # The second opt-in limits only validated Evidence, rather than using up
    # the 1024 count on out-of-date or off-topic parser candidates. Allocation
    # already protected later ES hits from earlier source monopolization.
    if config.valid_postfilter_budget:
        eligible_count = len(evidence)
        evidence = select_valid_fair_evidence(evidence, config.valid_postfilter_budget)
        if evidence_trace is not None:
            evidence_trace.stage_count("valid_budget.eligible", eligible_count)
            evidence_trace.stage_count("valid_budget.selected", len(evidence))
            evidence_trace.stage_count(
                "valid_budget.not_selected", eligible_count - len(evidence),
            )
        logger.info(
            "build_hits_and_evidence: valid_budget eligible=%d selected=%d",
            eligible_count, len(evidence),
        )

    # 5) filtered_hits：只留有 evidence 的 doc
    if evidence:
        # UUID is application metadata, not an ES hit identity: independent
        # indices can carry the same UUID with different event dates. Match
        # Evidence back to its source hit, never to a different same-UUID hit.
        kept = {e.source_hit_ordinal for e in evidence}
        filtered = [h for h in out_hits if h.source_hit_ordinal in kept]
    elif date_from or date_to or allowed_years:
        # A document-level ES date match does not establish that one of its
        # Evidence citations belongs to the matching event. Do not expose a
        # date-filtered document with zero date-valid supporting evidence.
        filtered = []
    else:
        filtered = out_hits

    syn_snippets = sum(1 for e in evidence if e.synonym_hits)
    weak_cnt = sum(1 for e in evidence if e.weak_evidence)

    logger.info(
        "build_hits_and_evidence: filtered_hits=%d evidence=%d syn_snippets=%d weak=%d",
        len(filtered), len(evidence), syn_snippets, weak_cnt
    )

    # Count the actual legacy decision, not the counterfactual proposal.
    # Only the primary ARC parser slice has pressure/strict counters; a
    # downstream refill or report LLM may produce different final counts.
    if (_arc_ordinary_decision_audit is True and arc_counts is not None
            and not pilot and arc_shadow_enabled("SRAF_ARC_RELAX")):
        try:
            logger.warning("SRAF_ARC_EVIDENCE_DECISION=%s", json.dumps({
                "schema": "sraf_arc_evidence_decision_v1",
                "scope": "first_primary_builder_slice_not_final_report",
                "group_count": len(term_groups),
                "initial_required_groups": min(3, len(term_groups)),
                "strict_count": strict_evidence_count,
                "legacy_relax_attempted_thresholds": legacy_relax_attempts,
                "legacy_relax_selected_threshold": legacy_relax_threshold,
                "legacy_relaxed_count_before_budget": legacy_relax_count,
                "final_builder_evidence_count": len(evidence),
                "final_builder_relaxed_count": sum(e.match_policy == "relaxed" for e in evidence),
                "final_builder_weak_count": weak_cnt,
                "final_builder_source_hits": len(filtered),
            }, sort_keys=True, separators=(",", ":")))
        except Exception:
            pass  # Optional diagnostics must never break Evidence serialization.

    # ---- 轉回 dict（維持舊回傳格式） ----
    filtered_hits_dict = [
        {
            "uuid": h.uuid,
            **({"__sraf_source_hit_ordinal": h.source_hit_ordinal}
               if include_source_hit_ordinal else {}),
            "subject": h.subject,
            "score": h.score,
            "citations": [
                {
                    "text": c.text,
                    "source_id": c.source_id,
                    "paragraph_id": c.paragraph_id,
                    **({"date_iso": c.date_iso} if c.date_iso else {}),
                    **({"uuid": c.uuid} if c.uuid else {}),
                    **({"subject": c.subject} if c.subject else {}),
                    **({"event_ids": c.event_ids} if c.event_ids else {}),
                    **({"event_time_candidates": [
                        {"time_iso": p.time_iso, "time_precision": p.precision, "date_start": p.start,
                         "date_end": p.end, "source": p.source} for p in c.linked_times
                    ]} if c.linked_times else {}),
                }
                for c in (h.citations or [])
            ],
            "article_date_iso": h.article_date_iso,
            "event_dates": h.event_dates,
            "event_date_span": {"min": min(h.event_dates), "max": max(h.event_dates)} if h.event_dates else None,
            "article_title": h.article_title,
            "selectedMessage": h.selectedMessage,
            "highValue": h.highValue,
        }
        for h in filtered
    ]

    # The rank was computed on the strict parser prefix, before downstream
    # rescue/selection. Export a permutation only if the final sequence and
    # rank inputs are still EXACTLY the same; never alter builder output.
    if (type(_arc_deep_rank_order) is list and not _arc_deep_rank_order
            and rank_basis and len(rank_basis) == len(evidence)
            and sorted(rank_order) == list(range(len(evidence)))
            and arc_shadow_enabled("SRAF_ARC_GROUP_FREQUENCY")
            and arc_shadow_enabled("SRAF_ARC_RANK")
            and all(basis[0] is e and basis[1:] == (
                e.text, e.match_policy, e.group_hits, e.weak_evidence,
                e.source_hit_ordinal) for basis, e in zip(rank_basis, evidence))):
        _arc_deep_rank_order.extend(rank_order)

    evidence_dict = [serialize_evidence_snippet(e, include_source_hit_ordinal=include_source_hit_ordinal)
                     for e in evidence]

    if evidence_trace is not None:
        # A parser invocation may be one of several date-refill pages: this
        # conservative signal is only an input to a future request-level
        # quality/deadline planner, never an automatic extra ES/LLM call.
        health = assess_retrieval_slice(
            evidence_trace.counts, strict_accepted=strict_evidence_count,
        )
        evidence_trace.stage_count("legacy.relax_attempts", len(legacy_relax_attempts))
        evidence_trace.stage_count("legacy.relaxed_selected", legacy_relax_count)
        evidence_trace.stage_count("health.date_eligible", health.date_eligible)
        evidence_trace.stage_count("health.known_uninspected", health.known_uninspected)
        evidence_trace.stage_count("health.known_capped", health.known_capped)
        evidence_trace.stage_count("health.reason." + health.reason, 1)
        evidence_trace.emit(
            output_hits=len(filtered_hits_dict), output_evidence=len(evidence_dict),
            strict_count=strict_evidence_count,
            relaxed_used=any(e.match_policy == "relaxed" for e in evidence),
        )
    capture = current_ordinary_scope_capture()
    if capture is not None:
        # Observe the actual final builder projection with private ordinals;
        # the existing public serialization and selection remain unchanged.
        try:
            capture.observe_builder(es_hits, [
                serialize_evidence_snippet(e, include_source_hit_ordinal=True)
                for e in evidence
            ] if len(evidence) <= 256 else None)
        except Exception:
            capture.observe_builder(None, None)
    return filtered_hits_dict, evidence_dict, syn_snippets
