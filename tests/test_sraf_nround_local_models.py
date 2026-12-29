"""Local provider wire contract; synthetic HTTP only."""
import json

import pytest

from agent.adaptive_retrieval.coverage_evaluator import CoverageTarget
from agent.adaptive_retrieval.evidence_ledger import PrivateCanonicalEvidence
from api.services import sraf_nround_local_models as mod
from agent.report_candidate_replay import CandidateModelCapacityError


def models(endpoint="http://127.0.0.1:11434"):
    return mod.LocalDeepModels(endpoint, "planner:local", "semantic:local", "report:local", 32768)


@pytest.mark.parametrize("endpoint", [
    "https://example.org:443", "http://8.8.8.8:11434", "http://localhost:11434",
    "http://127.0.0.1:11434/?x=1", "http://user@127.0.0.1:11434",
    "http://127.0.0.1:11434/else", "http://127.0.0.1:11434/#",
    "http://169.254.169.254:80", "http://127.0.0.1",
])
def test_endpoint_rejects_nonapproved_forms(endpoint):
    with pytest.raises(mod.DeepModelError):
        models(endpoint)


def test_configuration_no_cloud_or_implicit_context():
    assert models("http://192.168.1.2:11434/").endpoint.endswith(":11434/api/chat")
    assert models("http://[::1]:11434").endpoint == "http://[::1]:11434/api/chat"
    with pytest.raises(mod.DeepModelError):
        mod.LocalDeepModels("http://127.0.0.1:11434", "foo:cloud", "s", "r", 32768)
    with pytest.raises(mod.DeepModelError):
        mod.LocalDeepModels("http://127.0.0.1:11434", "p", "s", "r", 0)


class Response:
    status_code = 200
    def __init__(self, content, *, reason="stop", role="assistant"):
        self.data = json.dumps({"done": True, "done_reason": reason,
                                "message": {"role": role, "content": content}}).encode()
    def __enter__(self):
        return self
    def __exit__(self, *_):
        return False
    def iter_content(self, **_):
        yield self.data


def wire(monkeypatch, *responses):
    calls = []
    queue = iter(responses)
    class Session:
        trust_env = True
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def post(self, url, **kw):
            assert self.trust_env is False
            calls.append((url, kw))
            return next(queue)
    monkeypatch.setattr(mod.requests, "Session", Session)
    return calls


def test_planner_semantic_and_report_use_explicit_models(monkeypatch):
    calls = wire(monkeypatch, Response('{"action":"stop"}'),
                 Response('{"supported":true}'), Response("報告"))
    m = models()
    assert m.plan("question", system_prompt="system", timeout=12) == '{"action":"stop"}'
    target = CoverageTarget("aspect", "外交")
    evidence = PrivateCanonicalEvidence("外交資料", "2025-01-01", (), ("event-1",))
    assert m.assess(target, evidence, timeout=3) is True
    assert m.report("report", system_prompt="system", timeout=10, model="report:local",
                    stage="report", extra_params={"options": {}}) == "報告"
    assert [c[1]["json"]["model"] for c in calls] == ["planner:local", "semantic:local", "report:local"]
    for url, kw in calls:
        assert url == m.endpoint and kw["allow_redirects"] is False
        assert kw["stream"] is True and kw["json"]["stream"] is False
    assert calls[1][1]["timeout"] == (3, 3)
    assert calls[1][1]["json"]["format"] == "json"
    assert "format" not in calls[2][1]["json"]


@pytest.mark.parametrize("raw", ['{"supported":"true"}', '{"supported":1}', '{}',
                                 '{"supported":true,"extra":1}', 'not JSON'])
def test_invalid_semantic_result_is_failure_not_false(monkeypatch, raw):
    wire(monkeypatch, Response(raw))
    with pytest.raises(mod.DeepModelError):
        models().assess(CoverageTarget("entity", "甲"),
                        PrivateCanonicalEvidence("資料", "2025-01-01", (), ("event-1",)), timeout=2)


def test_truncation_redirect_overflow_and_report_model_mismatch(monkeypatch):
    redirect = Response("private")
    redirect.status_code = 302
    oversized = Response("x")
    oversized.data = b"x" * 1048577
    calls = wire(monkeypatch, Response("partial", reason="length"), redirect, oversized)
    m = models()
    for _ in range(3):
        with pytest.raises(mod.DeepModelError):
            m.plan("question", system_prompt="system", timeout=2)
    with pytest.raises(mod.DeepModelError):
        m.report("report", system_prompt="system", timeout=2, model="wrong",
                 stage="report", extra_params={"options": {}})
    assert len(calls) == 3
    with pytest.raises(mod.DeepModelError):
        m.plan("中" * 20000, system_prompt="system", timeout=2)
    assert len(calls) == 3


def batch_response(content, *, prompt_tokens=100, completion_tokens=25, model="semantic:local", reason="stop"):
    response = Response(content, reason=reason)
    obj = json.loads(response.data)
    obj.update(model=model, prompt_eval_count=prompt_tokens, eval_count=completion_tokens)
    response.data = json.dumps(obj).encode()
    return response


def test_local_batch_planner_and_transport_share_limits_and_large_json(monkeypatch, caplog):
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches, validate_semantic_batch, SYSTEM_PROMPT
    adapter = mod.LocalSemanticBatchTransport(models(), 500, prediction_limit=8192,
                                              count_prompt_tokens=lambda p, s: 1000)
    targets = tuple(CoverageTarget("aspect", str(i)) for i in range(8))
    passages = tuple(PrivateCanonicalEvidence("資料", "2025-01-01", (), ()) for _ in range(125))
    batch, = plan_semantic_batches(targets, passages, adapter.limits)
    raw = json.dumps({"results": [{"id": i, "matches": list(range(8))}
                                  for i in range(1, 126)]})
    assert 4096 < len(raw) < adapter.limits.response_bytes
    calls = wire(monkeypatch, batch_response(raw, prompt_tokens=1000, completion_tokens=2000))
    assert validate_semantic_batch(adapter(batch.prompt, system_prompt=SYSTEM_PROMPT, timeout=10),
                                   batch) == (frozenset(range(8)),) * 125
    data = calls[0][1]["json"]
    assert data["options"]["num_ctx"] == adapter.limits.context_bytes == 32768
    assert data["options"]["num_predict"] == 8192
    assert data["model"] == "semantic:local" and data["format"] == "json"
    assert data["think"] is False
    assert '"prompt_tokens":1000' in caplog.text
    assert '"completion_tokens":2000' in caplog.text
    assert "資料" not in caplog.text and "semantic:local" not in caplog.text


def test_local_tokenizer_capacity_splits_before_io(monkeypatch):
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches, SYSTEM_PROMPT
    calls = wire(monkeypatch)
    def counter(prompt, system):
        assert system == SYSTEM_PROMPT
        return 1000 + 3000 * len(json.loads(prompt)["evidence"])
    adapter = mod.LocalSemanticBatchTransport(models(), 500, prediction_limit=4096,
                                              count_prompt_tokens=counter)
    targets = (CoverageTarget("entity", "甲"),)
    passages = tuple(PrivateCanonicalEvidence("資料", "2025-01-01", (), ()) for _ in range(20))
    batches = plan_semantic_batches(targets, passages, adapter.limits)
    assert [b.count for b in batches] == [9, 9, 2]
    assert not calls
    with pytest.raises(mod.DeepModelError):
        adapter(json.dumps({"evidence": [1] * 10}), system_prompt=SYSTEM_PROMPT, timeout=1)
    assert not calls


@pytest.mark.parametrize("kwargs", [
    {"prompt_tokens": None}, {"prompt_tokens": True}, {"completion_tokens": 8193},
    {"prompt_tokens": 30000}, {"prompt_tokens": 999}, {"model": "other"}, {"reason": "length"},
])
def test_batch_provider_rejects_missing_drifted_or_truncated_usage(monkeypatch, kwargs):
    from agent.adaptive_retrieval.semantic_batch import SYSTEM_PROMPT
    values = dict(prompt_tokens=1000, completion_tokens=25)
    values.update(kwargs)
    calls = wire(monkeypatch, batch_response('{"results":[]}', **values))
    adapter = mod.LocalSemanticBatchTransport(models(), 120, prediction_limit=8192,
                                              count_prompt_tokens=lambda p, s: 1000)
    with pytest.raises(mod.DeepModelError):
        adapter('{"evidence":[]}', system_prompt=SYSTEM_PROMPT, timeout=2)
    assert len(calls) == 1


def test_batch_conservative_fence_without_tokenizer_and_no_implicit_provider(monkeypatch):
    from agent.adaptive_retrieval.semantic_batch import SYSTEM_PROMPT
    adapter = mod.LocalSemanticBatchTransport(models(), 120)
    calls = wire(monkeypatch, batch_response('{"results":[]}', prompt_tokens=100))
    assert adapter('{"evidence":[]}', system_prompt=SYSTEM_PROMPT, timeout=2) == '{"results":[]}'
    with pytest.raises(mod.DeepModelError):
        adapter("中" * 15000, system_prompt=SYSTEM_PROMPT, timeout=2)
    with pytest.raises(mod.DeepModelError):
        adapter("question", system_prompt="wrong", timeout=2)
    assert len(calls) == 1


def metadata_wire(monkeypatch, *responses):
    calls = []
    queue = iter(responses)
    class Session:
        trust_env = True
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def dispatch(self, method, url, **kw):
            assert self.trust_env is False and kw["allow_redirects"] is False and kw["stream"] is True
            calls.append((method, url, kw))
            item = next(queue)
            if isinstance(item, Exception):
                raise item
            response = Response("")
            if type(item) is dict:
                response.data = json.dumps(item).encode()
            else:
                response.status_code = item
            return response
        def post(self, url, **kw):
            return self.dispatch("POST", url, **kw)
        def get(self, url, **kw):
            return self.dispatch("GET", url, **kw)
    monkeypatch.setattr(mod.requests, "Session", Session)
    return calls


def show_context(native, default=None):
    return {"model_info": {"general.architecture": "qwen3", "qwen3.context_length": native,
                           "qwen3.vision.context_length": 1},
            "parameters": "" if default is None else f"num_ctx {default}"}


def test_context_discovery_deduplicates_caps_per_model_and_never_increases(monkeypatch, caplog):
    original = mod.LocalDeepModels("http://127.0.0.1:11434", "plan", "sem", "plan", 65536)
    running = {"models": [{"name": "plan:latest", "model": "plan:latest", "context_length": 32768},
                          {"name": "other", "context_length": 1024}]}
    calls = metadata_wire(monkeypatch, running, show_context(131072, 16384),
                          show_context(262144, 49152))
    m = original.discover_contexts()
    assert original.context_for("sem") == 65536 and not original._model_contexts
    assert m.num_ctx == 65536 and m.context_for("plan") == 32768 and m.context_for("sem") == 49152
    assert [(method, url.rsplit("/", 1)[-1]) for method, url, _ in calls] == [
        ("GET", "ps"), ("POST", "show"), ("POST", "show")]
    assert [kw["json"] for _, _, kw in calls[1:]] == [
        {"model": "plan", "verbose": False}, {"model": "sem", "verbose": False}]
    assert mod.LocalSemanticBatchTransport(m, 120).limits.context_bytes == 49152
    assert '"effective":32768' in caplog.text and '"effective":49152' in caplog.text
    assert "127.0.0.1" not in caplog.text and '"model":' not in caplog.text


def test_context_metadata_lower_native_and_unloaded_fallback(monkeypatch):
    original = models()
    calls = metadata_wire(monkeypatch, {"models": []},
                          show_context(8192, 65536), show_context(131072, 16384),
                          show_context(262144, 262144))
    m = original.discover_contexts()
    assert m.context_for(original.planner_model) == 8192
    assert m.context_for(original.semantic_model) == 16384
    assert m.context_for(original.report_model) == 32768
    assert len(calls) == 4
    sent = wire(monkeypatch, Response('{"action":"stop"}'))
    m.plan("question", system_prompt="system", timeout=3)
    assert sent[0][1]["json"]["options"]["num_ctx"] == 8192


def test_context_metadata_unavailable_retains_operator_cap(monkeypatch, caplog):
    calls = metadata_wire(monkeypatch, 302, mod.requests.ConnectionError("PRIVATE_METADATA_ERROR"),
                          {"model_info": {"general.architecture": "x", "x.context_length": True},
                           "parameters": "num_ctx bogus"}, 404)
    m = models().discover_contexts()
    assert all(m.context_for(name) == 32768 for name in
               (m.planner_model, m.semantic_model, m.report_model))
    assert len(calls) == 4
    assert '"metadata_available":false' in caplog.text
    assert "PRIVATE_METADATA_ERROR" not in caplog.text


def test_detected_smaller_context_never_silently_restores_original_cap(monkeypatch):
    calls = metadata_wire(monkeypatch, {"models": []}, show_context(2048),
                          show_context(2048), show_context(2048))
    m = models().discover_contexts()
    assert m.context_for(m.semantic_model) == 2048
    with pytest.raises(mod.DeepModelError):
        mod.LocalSemanticBatchTransport(m, 120)
    with pytest.raises(mod.DeepModelError):
        m.report("report", system_prompt="system", timeout=3, model=m.report_model,
                 stage="report", extra_params={"options": {}})
    assert len(calls) == 4


def test_metadata_dependency_and_programming_failures_are_not_capacity_fallback(monkeypatch):
    import builtins
    real_import = builtins.__import__
    def missing(name, *args, **kwargs):
        if name == "agent.es.evidence_core.arc_private_json":
            raise ImportError("synthetic parser failure")
        return real_import(name, *args, **kwargs)
    calls = metadata_wire(monkeypatch)
    with monkeypatch.context() as ctx:
        ctx.setattr(builtins, "__import__", missing)
        with pytest.raises(ImportError, match="synthetic parser failure"):
            models().discover_contexts()
    assert not calls
    calls = metadata_wire(monkeypatch, RuntimeError("synthetic programming failure"))
    with pytest.raises(RuntimeError, match="synthetic programming failure"):
        models().discover_contexts()
    assert len(calls) == 1


def test_adaptive_local_batch_wire_matches_plan_and_output_limits(monkeypatch, caplog):
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches, validate_semantic_batch, SYSTEM_PROMPT
    adapter = mod.LocalSemanticBatchTransport(models(), 120, prediction_limit=8192, adaptive_output=True)
    targets = tuple(CoverageTarget("aspect", str(i)) for i in range(8))
    passages = tuple(PrivateCanonicalEvidence("資料", "2025-01-01", (), ()) for _ in range(31))
    batches = plan_semantic_batches(targets, passages, adapter.limits)
    assert [b.count for b in batches] == [30, 1]
    assert batches[0].response_bytes > batches[1].response_bytes == 256
    raw = [json.dumps({"results": [{"id": i, "matches": list(range(8))}
                                  for i in range(b.first_id, b.first_id + b.count)]}) for b in batches]
    calls = wire(monkeypatch, *(batch_response(item, prompt_tokens=100, completion_tokens=25)
                               for item in raw))
    for b in batches:
        assert len(validate_semantic_batch(adapter(b.prompt, system_prompt=SYSTEM_PROMPT, timeout=2), b)) == b.count
    assert [kw["json"]["options"]["num_predict"] for _, kw in calls] == [b.response_bytes for b in batches]
    assert all(kw["json"]["options"]["num_ctx"] == 32768 for _, kw in calls)
    assert '"prediction_token_limit":256' in caplog.text


def test_adaptive_capacity_rejects_reported_usage_consuming_reserve(monkeypatch):
    from agent.adaptive_retrieval.semantic_batch import plan_semantic_batches, SYSTEM_PROMPT
    adapter = mod.LocalSemanticBatchTransport(models(), 120, adaptive_output=True)
    target = (CoverageTarget("entity", "甲"),)
    passage = (PrivateCanonicalEvidence("資料", "2025-01-01", (), ()),)
    batch, = plan_semantic_batches(target, passage, adapter.limits)
    ctx = adapter.limits.context_bytes
    calls = wire(monkeypatch, batch_response('{"results":[{"id":1,"matches":[]}]}',
                 prompt_tokens=ctx - batch.response_bytes - adapter.limits.envelope_reserve_bytes + 1))
    with pytest.raises(mod.DeepModelError):
        adapter(batch.prompt, system_prompt=SYSTEM_PROMPT, timeout=2)
    assert len(calls) == 1



def test_preparation_uses_original_templates_and_distinct_json_schemas(monkeypatch):
    from agent.es.query_terms import extract_topic_terms_llm, expand_synonyms_grouped_llm
    m = models()
    calls = wire(monkeypatch, Response('["甲","乙"]'), Response('{"甲":["別名"],"乙":[]}'))
    def call(prompt, *, system_prompt):
        return m.prepare(prompt, system_prompt=system_prompt, timeout=3)
    assert extract_topic_terms_llm("甲與乙", model_call=call) == ["甲", "乙"]
    assert expand_synonyms_grouped_llm("甲與乙", ["甲", "乙"], model_call=call)["甲"] == ["別名"]
    assert len(calls) == 2
    for url, kw in calls:
        assert url == m.endpoint
        assert kw["allow_redirects"] is False
        assert kw["json"]["model"] == m.planner_model
        assert kw["json"]["options"]["num_ctx"] == 32768
        assert kw["json"]["options"]["num_predict"] == 2048
        assert kw["json"]["think"] is False
    assert calls[0][1]["json"]["format"] == {"type": "array", "items": {"type": "string"}}
    assert calls[1][1]["json"]["format"]["type"] == "object"


@pytest.mark.parametrize("kind,raw", [
    ("keyword", '{}'), ("keyword", '[1]'), ("keyword", 'not JSON'),
    ("synonym", '[]'), ("synonym", '{"甲":"乙"}'),
    ("synonym", '{"甲":[true]}'), ("synonym", '{"甲":[],"甲":["乙"]}'),
])
def test_preparation_invalid_json_is_failure_not_fallback(monkeypatch, kind, raw):
    from agent.es.query_terms import KEYWORD_EXTRACTION_SYSTEM_PROMPT, SYNONYM_EXPANSION_SYSTEM_PROMPT
    template = KEYWORD_EXTRACTION_SYSTEM_PROMPT if kind == "keyword" else SYNONYM_EXPANSION_SYSTEM_PROMPT
    calls = wire(monkeypatch, Response(raw))
    with pytest.raises(mod.DeepModelError, match="^deep_model_preparation_response_invalid$"):
        models().prepare("synthetic", system_prompt=template, timeout=2)
    assert len(calls) == 1


def test_preparation_unknown_template_and_over_budget_never_transmit(monkeypatch):
    from agent.es.query_terms import KEYWORD_EXTRACTION_SYSTEM_PROMPT
    calls = wire(monkeypatch)
    m = models()
    with pytest.raises(mod.DeepModelError, match="^deep_model_preparation_template_invalid$"):
        m.prepare("synthetic", system_prompt="other", timeout=2)
    with pytest.raises(mod.DeepModelError):
        m.prepare("中" * 15000, system_prompt=KEYWORD_EXTRACTION_SYSTEM_PROMPT, timeout=2)
    assert not calls


def test_candidate_model_budget_uses_same_origin_and_smallest_reported_capacity(monkeypatch):
    calls = []
    def metadata(endpoint, path, *, model=None, deadline):
        calls.append((endpoint, path, model))
        if path == "/api/show":
            return {**show_context(131072, 65536), "parameters": "num_ctx 65536\nnum_predict 2048",
                    "template": "fixture template", "system": "fixture system"}
        return {"models": [{"name": "report:latest", "context_length": 32768},
                           {"name": "another:latest", "context_length": 2048}]}

    monkeypatch.setattr(mod, "_metadata_request", metadata)
    endpoint = "http://127.0.0.1:11434/api/chat"
    budget = mod.discover_candidate_model_budget(endpoint, "report")
    assert budget.options() == {"num_ctx": 32768, "num_predict": 2048}
    assert budget.prompt_bytes("系統") == 32768 - 2048 - 1024 - 16 - 14 - 6
    assert calls == [(endpoint, "/api/show", "report"), (endpoint, "/api/ps", None)]
    with pytest.raises(CandidateModelCapacityError, match="capacity_unknown"):
        mod.discover_candidate_model_budget("https://example.org:443/api/chat", "report")
    assert len(calls) == 2
    monkeypatch.setattr(mod, "_metadata_request", lambda *_a, **_kw: show_context(131072))
    with pytest.raises(CandidateModelCapacityError, match="capacity_unknown"):
        mod.discover_candidate_model_budget(endpoint, "report")
