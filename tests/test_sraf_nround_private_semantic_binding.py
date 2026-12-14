"""Canonical private Evidence binding to semantic witnesses, synthetic only."""
from __future__ import annotations

import json
from dataclasses import replace

import pytest

from agent.adaptive_retrieval.contracts import DateWindow, QueryConstraints
from agent.adaptive_retrieval.coverage_evaluator import (
    EvidenceFacetWitness, RequestWideCoverageEvaluator,
)
from agent.adaptive_retrieval.evidence_ledger import (
    PrivateCanonicalEvidence, observe_canonical_round,
)
from agent.adaptive_retrieval.private_semantic_binding import (
    PrivateSemanticBindingError, prepare_private_semantic_grant,
)
from test_sraf_shared_evidence_budget import _hit, D0


def scope():
    return QueryConstraints(
        question="PRIVATE_甲軸乙軸丙軸之政策影響",
        event_date=DateWindow(D0, D0, "day", "explicit_user", D0),
        analysis_date=DateWindow(),
        allowed_indexes=("news_test",),
        required_entities=("甲軸",),
        original_core_terms=("甲軸", "乙軸", "丙軸"),
    )


def make_grant(*, hits=None, validator=None, max_semantic_checks=512,
               min_evidence=1, min_sources=1):
    original = scope()
    evaluator = RequestWideCoverageEvaluator(
        constraints=original, target_aspects=("政策影響",),
        min_evidence_per_target=min_evidence, min_sources_per_target=min_sources,
    )
    called = []

    def assessor(target, private):
        called.append((target.kind, private.text, private.date_iso))
        return (validator(target, private) if validator is not None else True)

    grant = prepare_private_semantic_grant(
        constraints=original, evaluator=evaluator,
        es_hits=([_hit(2, "PRIVATE_DOC_A", inner=False)]
                 if hits is None else hits),
        term_groups=[{"甲軸"}, {"乙軸"}, {"丙軸"}],
        effective_terms=["甲軸", "乙軸", "丙軸"],
        query_for_snippet="甲軸乙軸丙軸",
        complete=True, assessor=assessor,
        max_semantic_checks=max_semantic_checks,
    )
    return grant, evaluator, called


def test_verified_private_passages_bind_source_and_date_and_support_facets():
    grant, evaluator, called = make_grant()
    assert len(grant.observation.evidence_source_pairs) == 2
    assert len(grant.witnesses) == 4  # 2 verified passages x 2 targets
    assert len(called) == 4
    assert all("甲軸乙軸丙軸資訊" in text and when == D0
               for _, text, when in called)
    assert all(grant.semantic_verifier(
        evaluator.targets[witness.target_index], witness
    ) for witness in grant.witnesses)
    wrong = EvidenceFacetWitness(
        0, grant.witnesses[0].evidence_digest,
        "0" * 64,
    )
    assert not grant.semantic_verifier(evaluator.targets[0], wrong)
    from agent.adaptive_retrieval.coverage_evaluator import CoverageTarget
    assert not grant.semantic_verifier(CoverageTarget("entity", "甲軸"),
                                      grant.witnesses[0])

    # Synthetic caller attestation for a known complete fake document; this
    # does NOT claim real ES request-wide completeness.
    assessment = evaluator.assess_round(
        round_number=1, observation=grant.observation,
        witnesses=grant.witnesses,
        semantic_verifier=grant.semantic_verifier,
        request_wide_attested=True,
    )
    assert assessment.coverage_sufficient is True
    audit = json.dumps(grant.safe_audit(), ensure_ascii=False)
    for secret in ("PRIVATE_DOC_A", "news_test", "甲軸", D0,
                   next(iter(grant.observation.verified_evidence))):
        assert secret not in audit
    assert grant.safe_audit()["request_wide_attested"] is False
    assert "甲軸乙軸丙軸" not in repr(grant)


def test_wrong_event_date_never_offered_to_semantic_assessor():
    grant, evaluator, called = make_grant(
        hits=[_hit(2, "PRIVATE_DOC_A", other_date_every=2, inner=False)])
    assert len(grant.witnesses) == 2
    assert len(called) == 2
    assert all("第0筆" in text for _, text, _ in called)
    assert len(grant.observation.verified_evidence) == 1


def test_negative_assessor_never_turns_raw_hits_into_approved_witnesses():
    grant, evaluator, called = make_grant(validator=lambda *_: False)
    assert len(called) == 4
    assert grant.witnesses == ()
    record = evaluator.assess_round(
        round_number=1, observation=grant.observation,
        witnesses=grant.witnesses,
        semantic_verifier=grant.semantic_verifier,
        request_wide_attested=True,
    )
    assert record.coverage_sufficient is False
    assert len(record.missing_aspects) == 2


def test_no_verified_hits_still_requires_real_assessor_dependency():
    grant, evaluator, called = make_grant(hits=[])
    assert grant.witnesses == ()
    assert grant.observation.evidence_source_pairs == frozenset()
    assert called == []
    assert grant.safe_audit()["canonical_sources"] == 0


@pytest.mark.parametrize("bad", [
    "missing", "non_bool", "exception", "budget", "partial", "mismatched_scope",
])
def test_missing_or_invalid_semantic_dependency_fails_closed_without_raw_leak(bad):
    original = scope()
    evaluator = RequestWideCoverageEvaluator(
        constraints=original, target_aspects=("政策影響",))
    calls = []

    def assessor(*args):
        calls.append(1)
        if bad == "non_bool":
            return "PRIVATE_SECRET_NOT_A_BOOLEAN"
        if bad == "exception":
            raise RuntimeError("PRIVATE_SECRET_PROVIDER_RESPONSE")
        return True

    kwargs = dict(
        constraints=original, evaluator=evaluator,
        es_hits=[_hit(2, "PRIVATE_DOC_A", inner=False)],
        term_groups=[{"甲軸"}, {"乙軸"}, {"丙軸"}],
        effective_terms=["甲軸", "乙軸", "丙軸"],
        query_for_snippet="甲軸乙軸丙軸",
        complete=bad != "partial",
        assessor=None if bad == "missing" else assessor,
        max_semantic_checks=(1 if bad == "budget" else 512),
    )
    if bad == "mismatched_scope":
        kwargs["constraints"] = scope()
    with pytest.raises(PrivateSemanticBindingError) as ex:
        prepare_private_semantic_grant(**kwargs)
    assert "PRIVATE" not in str(ex.value)
    if bad in ("budget", "missing", "partial", "mismatched_scope"):
        assert calls == []


def test_private_capture_atomic_on_late_untrusted_source_row(monkeypatch):
    from agent.adaptive_retrieval import evidence_ledger as ledger
    sample = [_hit(2, "PRIVATE_DOC_A", inner=False)]
    from agent.es.evidence_core.builder import build_hits_and_evidence

    _, evidence, _ = build_hits_and_evidence(
        sample, date_from=D0, date_to=D0,
        term_groups=[{"甲軸"}, {"乙軸"}, {"丙軸"}],
        effective_terms=["甲軸", "乙軸", "丙軸"],
        query_for_snippet="甲軸乙軸丙軸",
        original_question=scope().question,
        include_source_hit_ordinal=True,
    )
    assert len(evidence) == 2
    bad = dict(evidence[0])
    bad["__sraf_source_hit_ordinal"] = 50000
    monkeypatch.setattr(
        ledger, "build_hits_and_evidence",
        lambda *args, **kwargs: ([], evidence + [bad], {}),
    )
    capture: dict[tuple[str, str], PrivateCanonicalEvidence] = {}
    with pytest.raises(ValueError, match="invalid_evidence_source_provenance"):
        observe_canonical_round(
            sample, date_from=D0, date_to=D0,
            term_groups=[{"甲軸"}, {"乙軸"}, {"丙軸"}],
            effective_terms=["甲軸", "乙軸", "丙軸"],
            query_for_snippet="甲軸乙軸丙軸",
            original_question=scope().question, complete=True,
            private_evidence=capture,
        )
    assert capture == {}  # no partial private text escape


def test_private_collector_must_start_empty_and_never_enter_public_observation():
    capture = {("not", "empty"): "PRIVATE_SECRET"}
    with pytest.raises(ValueError, match="invalid_private_evidence_collector"):
        observe_canonical_round(
            [], date_from=D0, date_to=D0,
            term_groups=[{"甲軸"}], effective_terms=["甲軸"],
            query_for_snippet="甲軸", original_question=scope().question,
            complete=True, private_evidence=capture,
        )
    assert capture == {("not", "empty"): "PRIVATE_SECRET"}


def _batch_limits(**kwargs):
    from agent.adaptive_retrieval.semantic_batch import SemanticBatchLimits
    return SemanticBatchLimits(**dict(dict(report_row_limit=500, context_bytes=131072,
                                          response_bytes=16384), **kwargs))


def _batch_fixture(n, text="甲軸乙軸資訊"):
    from agent.adaptive_retrieval.coverage_evaluator import CoverageTarget
    return ((CoverageTarget("entity", "甲軸"), CoverageTarget("aspect", "政策影響")),
            tuple(PrivateCanonicalEvidence(text, D0, (), ()) for _ in range(n)))


def test_quarter_report_cap_and_full_500_row_ordinal_mapping():
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches, validate_semantic_batch
    targets, passages = _batch_fixture(500, "甲" * 500)
    limits = _batch_limits(context_bytes=262144)
    batches = plan_semantic_batches(targets, passages, limits)
    assert [b.count for b in batches] == [125] * 4
    assert [b.first_id for b in batches] == [1, 126, 251, 376]
    assert sum(b.count for b in batches) == len(passages)
    for b in batches:
        rows = json.loads(b.prompt)["evidence"]
        assert all(row["text"] == passages[0].text for row in rows)
        answer = json.dumps({"results": [{"id": row["id"], "matches": [1, 0]}
                                        for row in reversed(rows)]})
        assert validate_semantic_batch(answer, b) == (frozenset({0, 1}),) * 125


def test_dynamic_split_uses_encoded_input_and_output_reserves_without_truncation():
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches
    targets, passages = _batch_fixture(500, "甲" * 500)
    limits = _batch_limits(context_bytes=65536, response_bytes=4096)
    batches = plan_semantic_batches(targets, passages, limits)
    assert 4 < len(batches) <= 16
    rows = [row for b in batches for row in json.loads(b.prompt)["evidence"]]
    assert [row["id"] for row in rows] == list(range(1, 501))
    assert all(row["text"] == passages[0].text for row in rows)
    assert all(b.input_bytes + limits.response_bytes + limits.envelope_reserve_bytes
               <= limits.context_bytes for b in batches)
    tiny = _batch_limits(response_bytes=512)
    small = plan_semantic_batches(targets, passages[:125], tiny)
    assert len(small) > 1 and sum(b.count for b in small) == 125


@pytest.mark.parametrize("raw", [
    '{"results":[]}',
    '{"results":[{"id":1,"matches":[0]},{"id":1,"matches":[]}]}',
    '{"results":[{"id":1,"matches":[true]},{"id":2,"matches":[]}]}',
    '{"results":[{"id":1,"matches":[2]},{"id":2,"matches":[]}]}',
    '{"results":[{"id":1,"matches":[0,0]},{"id":2,"matches":[]}]}',
    '{"results":[{"id":1,"matches":[],"text":"PRIVATE"},{"id":2,"matches":[]}]}',
    '{"results":[{"id":1,"id":2,"matches":[]},{"id":2,"matches":[]}]}',
    '{"results":[{"id":1,"matches":[]},{"id":3,"matches":[]}]}',
])
def test_batch_response_rejects_missing_duplicate_foreign_or_untrusted_ordinals(raw):
    from agent.adaptive_retrieval.semantic_batch import (
        plan_semantic_batches, validate_semantic_batch, SemanticBatchError)
    targets, passages = _batch_fixture(2)
    batch, = plan_semantic_batches(targets, passages, _batch_limits())
    with pytest.raises(SemanticBatchError, match="invalid_semantic_batch_response"):
        validate_semantic_batch(raw, batch)


@pytest.mark.parametrize("mode", ["success", "deny", "revoke", "invalid", "capacity"])
def test_actual_canonical_grant_batch_transport_preserves_witness_binding(mode, caplog):
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor
    original = scope()
    evaluator = RequestWideCoverageEvaluator(
        constraints=original, target_aspects=("政策影響",),
        min_evidence_per_target=1, min_sources_per_target=1)
    sent, seen = [], []

    def authorize(batch, rows):
        seen.append(batch.first_id)
        assert len(rows) == batch.count
        assert all(type(p) is PrivateCanonicalEvidence for _, p in rows)
        return mode != "deny" and not (mode == "revoke" and sent)

    def call(prompt, *, system_prompt):
        data = json.loads(prompt)
        sent.append(data)
        assert all("甲軸乙軸丙軸資訊" in row["text"] for row in data["evidence"])
        assert all(set(row) == {"id", "text"} for row in data["evidence"])
        if mode == "invalid":
            return "{}"
        return json.dumps({"results": [{"id": row["id"], "matches": [0, 1]}
                                      for row in data["evidence"]]})

    limits = _batch_limits(report_row_limit=4, max_batches=1 if mode == "capacity" else 4)
    batch = BatchSemanticAssessor(limits, authorize, call)
    kwargs = dict(constraints=original, evaluator=evaluator,
        es_hits=[_hit(2, "PRIVATE_DOC_A", inner=False)],
        term_groups=[{"甲軸"}, {"乙軸"}, {"丙軸"}],
        effective_terms=["甲軸", "乙軸", "丙軸"], query_for_snippet="甲軸乙軸丙軸",
        complete=True, assessor=None, _batch_assessor=batch)
    if mode == "success":
        grant = prepare_private_semantic_grant(**kwargs)
        assert len(sent) == 2 and len(grant.witnesses) == 4
        assert all(grant.semantic_verifier(evaluator.targets[w.target_index], w)
                   for w in grant.witnesses)
        assert len(grant._report_rows) == 2
        assert len(seen) == 6
        assert "SRAF_ARC_SEMANTIC_BATCH" in caplog.text
    else:
        with pytest.raises(PrivateSemanticBindingError):
            prepare_private_semantic_grant(**kwargs)
        assert len(sent) == (1 if mode in ("revoke", "invalid") else 0)
    assert "PRIVATE_DOC_A" not in caplog.text and "甲軸乙軸丙軸資訊" not in caplog.text


@pytest.mark.parametrize("failure", ["malformed", "transient"])
def test_batch_local_recovery_splits_only_failed_batch(failure, caplog):
    from agent.adaptive_retrieval.semantic_batch import (
        BatchSemanticAssessor, RecoverableSemanticBatchTransportError)
    targets, passages = _batch_fixture(6)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    calls, authorized = [], []

    def authorize(batch, bound):
        authorized.append((batch.first_id, batch.count))
        assert bound == rows[batch.first_id - 1:batch.first_id - 1 + batch.count]
        return True

    def call(prompt, *, system_prompt):
        entries = json.loads(prompt)["evidence"]
        ids = tuple(row["id"] for row in entries)
        calls.append(ids)
        if ids == (3, 4):
            if failure == "transient":
                raise RecoverableSemanticBatchTransportError("PRIVATE_PROVIDER")
            return "{}"
        return json.dumps({"results": [{"id": i, "matches": [i % 2]} for i in ids]})

    assessor = BatchSemanticAssessor(_batch_limits(report_row_limit=8, max_recovery_calls=2),
                                     authorize, call)
    assert assessor.assess(targets, rows) == tuple(frozenset({i % 2}) for i in range(1, 7))
    assert calls == [(1, 2), (3, 4), (3,), (4,), (5, 6)]
    assert authorized.count((1, 2)) == 3  # pre, post, final; never resent
    assert '"status":"split_scheduled"' in caplog.text
    assert "PRIVATE_PROVIDER" not in caplog.text


@pytest.mark.parametrize("mode,expected", [
    ("disabled", 1), ("insufficient_split_budget", 1), ("unknown_error", 1),
    ("revoked", 1), ("child_denied", 1), ("child_fails", 2), ("final_revoked", 3),
])
def test_batch_recovery_never_bypasses_hard_gates_or_publishes_partial(mode, expected):
    from agent.adaptive_retrieval.semantic_batch import (
        BatchSemanticAssessor, SemanticBatchError, RecoverableSemanticBatchTransportError)
    targets, passages = _batch_fixture(2)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    calls = []

    def authorize(batch, bound):
        if mode == "revoked" and calls:
            return False
        if mode == "child_denied" and batch.count == 1:
            return False
        if mode == "final_revoked" and len(calls) == 3 and batch.first_id == 1:
            return False
        return True

    def call(prompt, *, system_prompt):
        ids = tuple(row["id"] for row in json.loads(prompt)["evidence"])
        calls.append(ids)
        if mode == "unknown_error":
            raise RuntimeError("PRIVATE_HARD_GATE")
        if mode == "revoked":
            raise RecoverableSemanticBatchTransportError("PRIVATE_TRANSIENT")
        if len(ids) == 2 or mode == "child_fails":
            return "{}"
        return json.dumps({"results": [{"id": ids[0], "matches": []}]})

    limit = 0 if mode == "disabled" else 1 if mode == "insufficient_split_budget" else 2
    with pytest.raises(SemanticBatchError):
        BatchSemanticAssessor(_batch_limits(max_recovery_calls=limit), authorize, call).assess(targets, rows)
    assert len(calls) == expected


def test_singleton_retry_is_once_only_and_explicit():
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor, SemanticBatchError
    targets, passages = _batch_fixture(1)
    rows = ((("evidence", "source"), passages[0]),)
    calls = []
    def call(prompt, *, system_prompt):
        calls.append(prompt)
        return "{}"
    with pytest.raises(SemanticBatchError):
        BatchSemanticAssessor(_batch_limits(max_recovery_calls=16), lambda *_: True,
                              call).assess(targets, rows)
    assert len(calls) == 2 and calls[0] == calls[1]


def test_adaptive_output_uses_actual_json_shape_and_more_input_capacity():
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches, response_budget_for_prompt
    targets, passages = _batch_fixture(125, "甲" * 500)
    fixed = _batch_limits(context_bytes=32768, response_bytes=16384)
    dynamic = _batch_limits(context_bytes=32768, response_bytes=16384, adaptive_output=True)
    old = plan_semantic_batches(targets, passages, fixed)
    new = plan_semantic_batches(targets, passages, dynamic)
    assert len(new) < len(old)
    assert sum(b.count for b in new) == 125
    assert all(b.response_bytes == response_budget_for_prompt(b.prompt, dynamic)
               and b.input_bytes + b.response_bytes + dynamic.envelope_reserve_bytes <= dynamic.context_bytes
               for b in new)
    assert [row["id"] for b in new for row in json.loads(b.prompt)["evidence"]] == list(range(1, 126))


def test_adaptive_output_recalculates_children_and_preserves_ordinals():
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor
    targets, passages = _batch_fixture(12)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    budgets, calls = {}, []
    def authorize(batch, bound):
        budgets[batch.prompt] = batch.response_bytes
        assert bound == rows[batch.first_id - 1:batch.first_id - 1 + batch.count]
        return True
    def call(prompt, *, system_prompt):
        ids = [row["id"] for row in json.loads(prompt)["evidence"]]
        calls.append((ids, budgets[prompt]))
        if len(ids) == 12:
            return "{}"
        return json.dumps({"results": [{"id": i, "matches": [1]} for i in ids]})
    limits = _batch_limits(report_row_limit=48, adaptive_output=True, max_recovery_calls=2)
    assert BatchSemanticAssessor(limits, authorize, call).assess(targets, rows) == (frozenset({1}),) * 12
    assert [ids for ids, _ in calls] == [list(range(1, 13)), list(range(1, 7)), list(range(7, 13))]
    assert all(256 <= budget < calls[0][1] for _, budget in calls[1:])


def test_cached_batch_partition_preserves_order_and_reauthorizes_without_io():
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor
    targets, passages = _batch_fixture(4)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    calls, checks, remembered = [], [], []
    def authorize(batch, bound):
        checks.append(tuple(row[0][0] for row in bound))
        assert len(json.loads(batch.prompt)["evidence"]) == len(bound)
        return True
    def call(prompt, *, system_prompt):
        calls.append(json.loads(prompt))
        return json.dumps({"results": [{"id": row["id"], "matches": [0]}
                                      for row in calls[-1]["evidence"]]})
    assessor = BatchSemanticAssessor(_batch_limits(adaptive_output=True), authorize, call,
        _reuse_targets=lambda ts, row: frozenset(range(len(ts))) if row[0][0] in ("0", "2") else frozenset(),
        _remember=lambda *args: remembered.append(args))
    verdicts = assessor.assess(targets, rows)
    assert verdicts == (frozenset({0, 1}), frozenset({0}), frozenset({0, 1}), frozenset({0}))
    assert len(calls) == 1 and len(calls[0]["evidence"]) == 2
    assert checks.count(("0", "2")) == 2
    assert checks.count(("1", "3")) == 3
    assert remembered[0][1:] == (rows, verdicts, (frozenset({0, 1}), frozenset(), frozenset({0, 1}), frozenset()))


@pytest.mark.parametrize("case", ["all", "denied", "revoked"])
def test_fully_cached_batch_no_transport_and_revocation_is_fail_closed(case):
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor, SemanticBatchError
    targets, passages = _batch_fixture(2)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    checks, remembered, live = [], [], [True]
    def authorize(batch, bound):
        checks.append(bound)
        if case == "revoked" and len(checks) == 2:
            live[0] = False
        return case != "denied"
    def forbid(*args, **kwargs):
        pytest.fail("cached rows must not consume transport quota")
    assessor = BatchSemanticAssessor(_batch_limits(), authorize, forbid,
        _reuse_targets=lambda ts, row: frozenset(range(len(ts))) if live[0] else frozenset(), _remember=lambda *args: remembered.append(args))
    if case == "all":
        assert assessor.assess(targets, rows) == (frozenset({0, 1}),) * 2
        assert len(remembered) == 1 and len(checks) == 2
    else:
        with pytest.raises(SemanticBatchError):
            assessor.assess(targets, rows)
        assert not remembered


@pytest.mark.parametrize("row_limit,expected_calls,expected_reused", [(8, 2, 2), (16, 1, 0)])
def test_differential_reuse_compares_full_and_missing_target_batches(row_limit, expected_calls, expected_reused):
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor
    targets, passages = _batch_fixture(4)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    calls, remembered = [], []
    def call(prompt, *, system_prompt):
        payload = json.loads(prompt)
        calls.append(payload)
        return json.dumps({"results": [{"id": row["id"], "matches": [len(payload["targets"]) - 1]}
                                       for row in payload["evidence"]]})
    assessor = BatchSemanticAssessor(_batch_limits(report_row_limit=row_limit, adaptive_output=True),
        lambda *_: True, call,
        _reuse_targets=lambda ts, row: frozenset({0}) if row[0][0] in ("0", "2") else frozenset(),
        _remember=lambda *args: remembered.append(args))
    result = assessor.assess(targets, rows)
    assert len(calls) == expected_calls
    assert sum(map(len, remembered[0][3])) == expected_reused
    if expected_reused:
        assert result == (frozenset({0, 1}), frozenset({1}), frozenset({0, 1}), frozenset({1}))
        assert sorted(len(p["targets"]) for p in calls) == [1, 2]
    else:
        assert result == (frozenset({1}),) * 4


def test_differential_groups_share_recovery_budget_and_never_publish_partial():
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor, SemanticBatchError
    targets, passages = _batch_fixture(4)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    calls, remembered = [], []
    def call(prompt, *, system_prompt):
        payload = json.loads(prompt)
        calls.append(payload)
        if len(payload["evidence"]) == 2:
            return "{}"
        return json.dumps({"results": [{"id": row["id"], "matches": [0]}
                                       for row in payload["evidence"]]})
    assessor = BatchSemanticAssessor(
        _batch_limits(report_row_limit=8, adaptive_output=True, max_recovery_calls=2),
        lambda *_: True, call,
        _reuse_targets=lambda ts, row: frozenset({0}) if row[0][0] in ("0", "2") else frozenset(),
        _remember=lambda *args: remembered.append(args))
    with pytest.raises(SemanticBatchError):
        assessor.assess(targets, rows)
    assert [len(p["evidence"]) for p in calls] == [2, 1, 1, 2]
    assert not remembered


@pytest.mark.parametrize("case", ["rank", "revoked", "off", "invalid", "recover"])
def test_ranked_batch_dispatch_keeps_exact_plan_and_recovers_without_repeating_success(case):
    from agent.adaptive_retrieval.semantic_batch import BatchSemanticAssessor
    targets, passages = _batch_fixture(6)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    # Three two-row envelopes: rank the final batch before the first two.
    order = tuple(rows[i][0] for i in (4, 5, 2, 3, 0, 1))
    if case == "invalid":
        order = order[:-1] + (order[0],)
    live = [case != "off"]
    calls, grants, completed = [], [], []
    def authorize(batch, bound):
        grants.append((batch.first_id, tuple(row[0] for row in bound)))
        return True
    def call(prompt, *, system_prompt):
        payload = json.loads(prompt)
        ids = tuple(row["id"] for row in payload["evidence"])
        calls.append(ids)
        if case == "revoked" and len(calls) == 1:
            live[0] = False
        if case == "recover" and ids == (3, 4):
            return "{}"
        return json.dumps({"results": [{"id": i, "matches": [i % 2]} for i in ids]})
    assessor = BatchSemanticAssessor(
        _batch_limits(report_row_limit=8, adaptive_output=True,
                      max_recovery_calls=2 if case == "recover" else 0),
        authorize, call, _observe_completed=lambda *args: completed.append(args))
    result = assessor.assess(targets, rows, _rank_order=order, _rank_live=lambda: live[0])
    assert result == tuple(frozenset({i % 2}) for i in range(1, 7))
    expected = {
        "rank": [(5, 6), (3, 4), (1, 2)],
        "revoked": [(5, 6), (1, 2), (3, 4)],
        "off": [(1, 2), (3, 4), (5, 6)],
        "invalid": [(1, 2), (3, 4), (5, 6)],
        "recover": [(5, 6), (3, 4), (3,), (4,), (1, 2)],
    }
    assert calls == expected[case]
    assert completed == [(6, 3, len(calls), (6, 6), (0, 0))]
    for first, pairs in grants:
        assert pairs == tuple(row[0] for row in rows[first-1:first-1+len(pairs)])


@pytest.mark.parametrize("case", ["cap", "recovery", "revoked"])
def test_staged_batch_round_shares_caps_and_reauthorizes_all_waves(case):
    from agent.adaptive_retrieval.semantic_batch import (
        BatchSemanticAssessor, SemanticBatchError, _BatchRoundState)
    targets, passages = _batch_fixture(4)
    rows = tuple(((str(i), "source"), p) for i, p in enumerate(passages))
    calls, grants = [], []
    live = [True]
    def authorize(batch, bound):
        grants.append(tuple(row[0] for row in bound))
        return live[0] or bound[0][0] != rows[0][0]
    def call(prompt, *, system_prompt):
        payload = json.loads(prompt)
        calls.append(payload)
        if case == "recovery" and len(calls) in (1, 4):
            return "{}"
        return json.dumps({"results": [{"id": row["id"], "matches": [0, 1]}
                                      for row in payload["evidence"]]})
    assessor = BatchSemanticAssessor(_batch_limits(report_row_limit=8, max_batches=2,
        max_recovery_calls=2 if case == "recovery" else 0), authorize, call)
    state = _BatchRoundState(assessor, targets, lambda: 8-len(calls))
    assert assessor.assess(targets, rows[:2], _round_state=state) == (frozenset({0, 1}),) * 2
    if case == "recovery":
        with pytest.raises(SemanticBatchError):
            assessor.assess(targets, rows[2:3], _round_state=state, _optional=True)
        assert len(calls) == 4
        return
    assert assessor.assess(targets, rows[2:3], _round_state=state, _optional=True)
    assert assessor.assess(targets, rows[3:], _round_state=state, _optional=True) is None
    assert len(calls) == 2
    if case == "revoked":
        live[0] = False
        with pytest.raises(SemanticBatchError):
            state.finish()
    else:
        state.finish()
        assert grants.count(tuple(row[0] for row in rows[:2])) == 4

@pytest.mark.parametrize("mode", ["sufficient", "evidence_gap", "source_gap",
    "facet_gap", "duplicate", "unbound", "foreign", "incomplete"])
def test_current_grant_skip_proof_is_conservative_and_readonly(mode):
    grant, evaluator, called = make_grant(
        min_evidence=3 if mode == "evidence_gap" else 2,
        min_sources=2 if mode == "source_gap" else 1,
        validator=(lambda target, _: target.kind == "entity") if mode == "facet_gap" else None)
    if mode == "duplicate":
        one_each = tuple(next(w for w in grant.witnesses if w.target_index == i)
                         for i in range(len(evaluator.targets)))
        grant = replace(grant, witnesses=one_each + one_each)
    if mode == "unbound":
        invalid = replace(grant.witnesses[0], source_digest="0" * 64)
        grant = replace(grant, witnesses=grant.witnesses + (invalid,))
    if mode == "foreign":
        evaluator = RequestWideCoverageEvaluator(
            constraints=scope(), target_aspects=("政策影響",),
            min_evidence_per_target=2, min_sources_per_target=1)
    if mode == "incomplete":
        grant = replace(grant, observation=replace(grant.observation, complete=False))
    before = (len(called), evaluator._rounds, evaluator._last,
              {i: set(pairs) for i, pairs in evaluator._support.items()})
    assert grant._sufficient_from_current_grant(evaluator) is (mode == "sufficient")
    assert before == (len(called), evaluator._rounds, evaluator._last, evaluator._support)
