# ARC A9 operator-only primary sample capture

Default no network. From a private deployed repository with dependencies:

```bash
python -m agent.es.evidence_core.arc_primary_capture --run PRIVATE_SPEC.json PRIVATE_CASES.json
python -m agent.es.evidence_core.arc_relax_annotation_cli PRIVATE_CASES.json PRIVATE_ANNOTATION.json
python -m agent.es.evidence_core.arc_eval_cli relax-replay PRIVATE_ANNOTATION.json
```

Before the last command, label every gold field relevant/uncertain/unrelated.
The source and annotation files contain private text, IDs and question; use
a protected local directory outside Git, CI, logs and shared storage. Never
upload them. No overwrite; POSIX initial file mode 0600, Windows requires
a private directory ACL. A write failure may leave a partial file.

Explicitly configure the dedicated read-only ES principal and trusted CA
with SRAF_ARC_CAPTURE_ES_URL, SRAF_ARC_CAPTURE_ES_USERNAME,
SRAF_ARC_CAPTURE_ES_PASSWORD and SRAF_ARC_CAPTURE_ES_CA_FILE in the local
environment. Do not put credentials in the JSON specification, commands,
Git or shell history. URL must be private numeric HTTPS with explicit port
and no userinfo/path/query/fragment. Strict CA and IP SAN identity is required;
no hostname-disable fallback, proxy, redirects, compression or retries.
The principal must have only the necessary read/search/mapping permissions
on news_test; the command verifies the authenticated username and a single
concrete mapping target, not the principal's full role privileges or mapping
compatibility.

The specification contains exactly question (explicit required subject),
query (operator-written search string), groups (ordered lists of aliases;
first term represents each group), date_from/date_to (ISO day range), size
(1–32). Example synthetic shape:

```json
{"question":"主題：甲軸","query":"甲軸乙軸丙軸","groups":[["甲軸"],["乙軸"],["丙軸"]],"date_from":"2023-08-24","date_to":"2023-08-24","size":8}
```

The command uses the existing canonical main query builder with fixed
default scoring, the explicit date range and operator-supplied terms, not
an LLM-generated rewrite or a recording of an actual production request.
Local query-builder configuration may influence the request. Two preflight
GETs (authentication, mapping) and one read-only POST to the fixed
/news_test/_search endpoint. No writes, fallback, pagination, PIT open or
LLM call. Rejects incomplete shard results, timeouts, duplicate/mismatched
hit identities and empty results. ES timeout 5s; socket timeout 8s per
operation (not a hard overall deadline); maximum response 1 MiB and saved
file 2 MiB. These are small operator samples, not corpus recall. The
separate annotation preparation may reject a captured case that is not
low-volume or has a truncated/ambiguous canonical parsed slice.

Stdout only reports counts, observed search elapsed milliseconds and
request attempts on successful capture. Preflight attempts are separate;
no actual paired full-production latency or token usage is measured here.
Both offline A6 arms replay the same frozen single response. Live private
TLS/mapping/load and human labeling have not been verified by Hosted CI.

## Prepare a private A9 batch from saved captures

After an independently authorized capture on the private host, place the one-case capture JSON files in an owner-only POSIX directory. Create a private manifest in that directory with exactly policy (existing A9 acceptance policy), mode ("zero" or "nonzero"), and cases (each has capture, facet_names, min_evidence, min_sources). The capture field is a single explicit JSON filename alongside the manifest; no glob or directory traversal. Use distinct manifests per mode.

```bash
python -m agent.es.evidence_core.arc_a9_capture_plan PRIVATE_CAPTURE_MANIFEST.json NEW_PRIVATE_PLAN.json
```

The input and output parent directories must be owner-only; input files owner-only regular files, no symlinks, output exclusive 0600. Each selected file must be the existing one-case capture list. Preflight checks exhausted primary response, existing nonzero pilot or zero-pool eligibility, exact batch metadata/digest uniqueness and 2 MiB aggregate plan bound. Any ineligible case blocks the whole plan and returns counts without silently selecting successful cases; malformed input returns a sanitized error. The resulting plan is directly compatible with the existing trusted Python batch runner. No network/LLM invocation, grant, actual replay parity, same-snapshot/identity attestation or production activation. This is not an actual production request capture. The operator must independently select representative cases, confirm authorization, and later perform actual paired replay. Existing narrow eligibility may reject large real retrievals; do not weaken it to force an experiment through.

## Candidate: private A9 explicit HTTPS integration (not enabled)

The private Python interface `arc_a9_private_https.run_private_https_batch`
is a security-sensitive candidate. It composes the existing saved-capture plan,
zero/nonzero frozen semantic runners, actual report synthesis and adapter
measurements. It accepts two explicit immutable `PrivateA9Destination`
values (private/loopback numeric IPv4 HTTPS /api/chat, exact model, explicit
CA PEM bytes) and two independently trusted live egress callbacks. Report
policy receives task, fixture digest, exact arm/prompt/system/model,
destination and exact outgoing request bytes; semantic policy receives
distinct task, fixture digest, complete immutable source batch, destination
and exact outgoing bytes. Callers must independently validate the actual
identity, document scope, destination and revocation; no automatic grant
or policy implementation exists. The module does not read credentials or
ambient provider URLs, use proxies, redirects, retries, HTTP fallback,
compression, DNS, or change rollout flags. Each semantic attempt uses one
bounded POST with 512 prediction tokens; report synthesis uses 4096 and
the established REPORT_MODEL_ID. Strict TLS with provided CA, private
directory output, repeated pre/post/final authorization and bounded body
sizes; socket timeout and cooperative deadline are not hard cancellation.
Adapter counts and provider-reported token fields are observations, not full
transport totals. Do not instantiate or run this candidate on real sources
before independent security review, explicit applicable merge approval and
separate operator authorization. Synthetic transport regression is not real
TLS or provider acceptance. #614 remains independently blocked; this does
not wire its policy into a public service or grant production egress.

Candidate report dispatch also requires rechecking the identical completed semantic task, immutable batch, fixture digest and request bytes after the final independent report-policy callback. A revocation at that boundary blocks candidate transmission itself, rather than merely discarding a returned result. This is a cooperative pre-dispatch check, not an atomic multi-policy/transport transaction or a guarantee of cancellation after bytes leave the host.
