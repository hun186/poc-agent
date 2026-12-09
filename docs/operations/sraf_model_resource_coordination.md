# Foreground/background model resource coordination — Phase 1 candidate

Baseline: main after #756, `3dfb745909aaf951cd726b5c76677c8b50070b8d`. #755 controls selection of queued auto-deep jobs only; it does not control active model calls. #756 is an offline ETA calibration contract, not a live estimate.

## Audited source boundaries (not exhaustive)

| Source | Actual entry or transport | Integration requirement |
|---|---|---|
| agent/agent.py, agent/report_agent.py | call_llm and ordinary report/data routing | Carry trusted foreground or worker classification; no public priority header. |
| agent/llm_utils/ollama_client.py | LLMClient.chat/generate → observed_ollama_json | Admit once at actual physical model request, not again at outer call_llm. |
| agent/direct_llm_json.py | OpenAIStyleOllama.chat → requests.post | Include direct meta/JSON requests; no assumption that common wrapper covers them. |
| agent/data_agent/builder.py | shared LiteLLMModel wrapped by observe_data_agent_model | Observe actual generate/transport, including worker context; identify provider internal retry behavior. |
| sra_api/services/sraf_nround_local_models.py | LocalDeepModels._call, plan/prepare/assess/report; LocalSemanticBatchTransport | Shared per-call boundary for deep roles; admission waiting must not bypass current grants or context/output/deadline checks. |
| sra_api/services/report_job_worker.py | existing claim/run/execute; adaptive runtime or ordinary execute_agent_turn | Distinguish interactive foreground, ordinary job and automatic deep without relying on user input. Do not add a second durable job queue. |
| sra_api/services/sraf_deep_runtime_composition.py | existing trusted transport and independent policy composition | Preserve exact LocalDeepModels/PrivateModelEgressPolicy binding and existing model/document grant checks. No changes to startup or authority in this PR. |

Inspect remaining model/refiner/semantic callback, retry, async/thread propagation and deployment worker topology before any coverage claim. Existing source uses api.services imports under the sra_api runtime; do not introduce a second module identity or lock.

## Private decision contract

The new pure policy evaluates a trusted resource-pool snapshot for one candidate slot. A capacity of 2–128 requires a foreground reserve of 1..capacity-1; background active count cannot exceed capacity minus reserve through a new admission. A single-slot pool explicitly uses reserve zero: idle background runs but cannot be preempted. Background is held while any foreground waits. A full or shrinking/overcommitted pool grants no new call. Invalid/unknown inputs abstain. No idle borrowing or automatic promotion of aged background to foreground. #755 queue-level aging remains unchanged; continuous foreground traffic can starve background, and that must be measured rather than promising fairness.

This is NOT a scheduler, queue, semaphore, distributed lock, model capacity discovery or authorization. No runtime imports/callers, provider I/O, API/schema, flag, activation, or new process. A real arbiter must atomically observe+admit+acquire using one authoritative pool identity; aliases and models sharing accelerator memory must share the correct pool, and a model name alone is not topology. Foreground/backpressure counters must be trusted and include all relevant processes. Do not treat provider parallelism or context capacity as proof of actual available slots. If GLM already owns scheduling on a shared provider, prefer that authoritative arbiter; verify its existing contracts and priorities separately. Never add two independent queues/limits and call the combined result global coordination.

## Integration and acceptance order

1. Establish full transport/call and deployment topology inventory; check GLM/Ollama shared-provider ownership and bounded queue APIs. Select exactly one actual admission owner per resource pool. Preserve default parity.
2. Explicitly classify caller in server-controlled request/job lifetime, including nested threads and model role. Missing classification must not be silently promoted. No public priority input. Integrate the same authority at actual transport boundaries, not both logical and physical levels.
3. Bound waiting by existing per-call and parent deadline; after any wait recheck exact live scope/grant, model/destination, cancellation, remaining budget, and job ownership immediately before transmission. Keep wait separate from inference and do not hold leases during unrelated ES/Word work. Release exactly once on success, error, denial and cancellation; never assume a client timeout stopped provider execution.
4. Offline actual concurrent boundary tests with deterministic callbacks: shared pool/alias, foreground arriving during background, single slot, cap shrink, independent pools, errors, cancelled wait, expired/revoked grant, no double acquisition and no bypass of existing deadline. No provider calls. Verify worker and API process identity and actual topology before any cross-process claim.
5. Separately authorized real idle/busy comparison: matched models/context/revision/workload, foreground p50/p95 wait and end-to-end, background completion/age/throughput, provider counters, failures/censored and resource occupancy. Compare original #755-only baseline vs coordinated candidate. Calibrate #756 ETA using complete independently attested cohorts; don't infer actual provider slots from synthetic receipts. No automatic rollout.

No live calls, DB writes, production environment changes, security-boundary relaxation or UI behavior in this PR. Pure decision tests are not concurrent execution, latency or fairness evidence.

## Phase 2 — process-local atomic candidate after #757

One explicitly constructed LocalModelSlotArbiter instance wraps the pure #757 policy with Condition-protected snapshot, admission and occupancy increment, bounded monotonic waiting, cancellation polling and exact scoped decrement. Nonpreemptive resize may temporarily exceed new capacity; no new admission while full. Separate instances are independent, not automatically mapped to endpoints. Waiter limit 1024; no FIFO or background starvation guarantee. The context is limited to controlled operations known to have ended. A client-side HTTP timeout does not prove model termination and must not release an authoritative provider lease merely because a local context exits. No startup, transport, public priority, owner authority or persistent queue changes.

Read-only GLM source inspection: [ollama_lb.py](https://github.com/hun186/GenerativeLanguageModel/blob/main/czjLLM/infrastructure/ollama_lb.py), observed blob bfb2a49748425f99c86db7c8d7ab422f4247bfd2, implements file-backed endpoint selection, max_concurrent_per_endpoint, exact lease tokens, admission_timeout_sec and maintain_url_load_lease. This is a candidate existing cross-process owner, not proof of shared physical pool or global foreground priority. Before integration, inspect actual lease TTL/recovery/failure semantics, configured paths/aliases and all callers; prefer one authoritative owner rather than nesting independent queues. No GLM changes.

Actual Python thread tests exercise foreground overtaking queued background, reserve and total cap, cancellation cleanup, timeout, exception release, shrink and independent instances. They do not measure GPU or provider behavior. Post-wait grant rechecks remain a required separate transport-boundary integration; do not wrap existing calls before resolving that contract.
