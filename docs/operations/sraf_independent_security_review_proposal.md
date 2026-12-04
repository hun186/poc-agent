# SRAF provider-neutral independent security acceptance — V1 PROPOSAL

Status: **PROPOSED / NOT ACTIVE / HOLD**. This is a candidate operational
policy and exact-revision review work order, not an alternative approval,
security review receipt, runtime authorization or merge instruction.
The Owner's conditional approval of #614 requires the existing full gate
and formal independent security review. #646 also requires explicit
applicable merge approval. No change of security standard or approval
source is authorized merely by preparing this proposal.

## 1. Relationship to GLM and existing gates

Reference the separately owner-approved GLM V1 policy at
hun186/GenerativeLanguageModel#461 (head
ad4bcffeda65180b3eaa4bb84c8ecbb3a0534bb2) and its candidate signed
delivery / operational ceremony at #465 and #467. They are unmerged
candidates; neither GLM approval nor GLM's checker confers SRAF authority.
Do not copy GLM-specific CI profiles, PR numbers, PKI or report signature
domain into SRAF. Reuse principles; independently review any future tool.

Preserve the exact current V3 gate: current full head and base, expected
applicable Hosted CI and actual jobs, independent Secret Scan, formal
Code Review clean, resolved threads, clean mergeability, required branch
protection/rules/approvals, independent security review, and explicit
human authorization for sensitive work. Preserve any applicable private
physical acceptance and deployment gates. A merge authorization is not
an egress grant or production enablement. Do not bypass actual GitHub
protections. Retain the native Codex security state exactly as observed.

If a native independent security review is negative, running, stale,
malformed or has unresolved findings, HOLD; investigate rather than
selecting a favorable replacement. An absent/null native receipt is
not PASS and may only be addressed by a separately owner-approved
provider-neutral policy and verified reviewer. Until then HOLD.

## 2. Reviewer designation and evidence authority

Before commissioning: Owner independently confirms identity, accountable
reviewer/service, independence from implementer, conflicts, exact
repository access scope, provider/data handling authorization, report
channel and authorization period. Different agent name, chat, API key,
ordinary code reviewer, self-review, Secret Scan, SAST or CI does not
alone establish independent security review. The implementing agent may
fix issues but cannot sign off its own fix. No external transfer of
source or private operator data without specific applicable approval.
Use read-only exact-revision checkout, relevant dependencies, disposable
isolated tests, synthetic fixtures and no production credentials/services.

Review the complete PR diff against its exact base, relevant callers,
unchanged trust boundaries, configuration defaults and relevant tests.
Review accepted parents and integrated candidate where applicable.
Changed head or base, newly opened finding, reviewer revocation or
unverified evidence => HOLD and new review. Do not use a stale signed
report for a new version.

## 3. Required report and security coverage

The independently obtained original report must identify policy
`sraf-independent-security-v1` (only after Owner activation), repository,
PR, full 40-hex head/base, diff/scope, unique report ID, UTC start/end,
accountable reviewer identity/provider/model/version, independence,
conflicts, authorization reference, access limits and provenance.
Require actual code references and evidence per boundary, with examined
scope and threats, commands/results if executed or NOT_RUN explicitly.
Record each boundary reviewed / not_applicable (reason required) /
incomplete. Applicable unexamined boundary or unverified mandatory
evidence => incomplete/HOLD. Six SRAF-specific boundaries:

1. Authentication, identity, source access, separate live egress grants,
   credential expiry/version/denylist/account generation/revocation;
   direct user vs service/delegation; no A8/deep grant inheritance.
2. Destination/model/request bytes and immutable source/fixture association;
   strict TLS identity/CA validation, hostname/IP SAN, redirects/proxy/
   downgrade/alternate transport, semantic vs report grant separation.
3. Pre/post/final authorization and time-of-check/time-of-use races;
   policy changes during other callbacks, timeout, cancellation, retries,
   in-flight transmission limitations, no cross-case grant reuse.
4. Canonical evidence/source IDs, exact question/date and structured
   Event/Timeline provenance, malformed/oversized/duplicate input,
   no data egress inferred from query, model output, config or digest alone.
5. Private local storage/ACL, symlink/race/partial-write handling,
   sensitive logging/exception/output redaction and prompt/credential
   exposure; retention, review packets and no public upload.
6. Resource limits and negative/error paths, measured adapter usage,
   independent quality/acceptance boundaries, dependency/runtime trust,
   default-off/no production grants and explicit deployment separation.

Findings: stable ID, severity, exact revision/path/line, impact, actual
analysis/reproduction, mitigation, open/resolved state and independent
retest evidence. Include all historical findings and GitHub thread IDs;
no hidden findings. Overall result complete_clean / findings_present /
incomplete. complete_clean requires all applicable boundaries, no
unresolved findings or threads, independent exact-head retest of previous
findings, no unverified mandatory evidence. It is not merge permission.

## 4. Future evidence reconciliation, never self-authorization

Owner must obtain reviewer identity, exact report bytes/digest and
verification channel independently. Proposed detached signature format:
a separately domain-separated SRAF review-message contract, dedicated
reviewer-controlled Ed25519 key, pinned public key fingerprint, original
report bytes and independently verified current reviewer authorization/
revocation record scoped to repository, PR, head, base and time. A
signature/digest only proves a byte/key association, not a real identity,
independence, actual execution or current authorization. Never generate
reviewer's private key or owner status on behalf of implementer. Never
reuse production keys. State validity must be independently checked
immediately before any decision, not inferred from old valid state.
Owner authenticates reviewer, report and current status outside the
implementer-controlled evidence package.

Future checker is a separate candidate requiring independent tests:
verify exact inputs, report schema/scope, prior findings/retests, digest,
signature and independently pinned state; reconcile actual GitHub exact
head/base, expected workflow profiles, checks, threads, branch rules
and original formal review state. Invalid, missing, stale, mismatched,
revoked or incomplete evidence remains HOLD. A locally consistent
envelope must still output HOLD; no GitHub merge/deploy action and no
rewriting bot status or substituting supplied success booleans.
Do not implement a self-approval path or claim that this checker exists.

## 5. Initial work orders (actual observed revisions, 2026-12-04)

Both work orders are preparation only; no reviewer designated, no review
commissioned, no repository content transferred externally. Refresh exact
head/base and full thread history immediately before commissioning. Keep
review materials in independently controlled private storage. The observed
main/base for both is 6bc3549014881e907dc2b5a8a5ec5ab5fd4f3d71.

### SRAF #614 — authenticated ordinary A6 owner/document egress policy

PR https://github.com/hun186/poc-agent/pull/614
HEAD a3d36e6efb84909b719a7f2a9224d5b11484bacf
Core sra_api/services/sraf_ordinary_a6_policy.py (blob
850211a6f6a058d3a99781fa1a05f898a5d84a79), regression
tests/test_sraf_deep_scope_policy.py (blob
69e757981dc1de7be0d96f0aa41c45f96538bc4e).
Review actual direct credential and AuthStore parsing, account generation,
expiry and same-second ambiguity, active status/role/scopes/version/denylist,
resolver equality/revocation and TOCTOU, exact concrete index and ES
source IDs, question/date, exact endpoint/model/CA, no A8/deep inheritance
or service/delegation, callable trust and exception/privacy paths.
Review actual downstream ordinary A6 HTTPS/selection/receipt contracts,
including unchanged dependencies. Test negative credentials/scope/destination,
revocation, replacement of account/role/token, malformed grants and failures
using disposable AuthStore and signed synthetic credentials. Confirm no
installed grant resolver/caller, public route or production activation.
Do not infer live egress permission.

Machine evidence (context only): 7/7 checks, 5/5 workflows, scan
https://github.com/hun186/poc-agent/actions/runs/47296932695 ,
coordinator https://github.com/hun186/poc-agent/actions/runs/47296932681 ,
formal code https://github.com/hun186/poc-agent/pull/614#issuecomment-7355083775 .
No current review threads observed; query full history again.
Native security request https://github.com/hun186/poc-agent/pull/614#issuecomment-7405845160 ;
structured security_review null. Existing conditional owner approval
does not authorize substitution or live transmission.

### SRAF #646 — frozen A9 private HTTPS candidate

PR https://github.com/hun186/poc-agent/pull/646
HEAD 0c0846d0a1b9f526e77cc02887ee6bc08f566d25
Core agent/es/evidence_core/arc_a9_private_https.py, regression
tests/test_sraf_topic_adaptive.py. Review actual frozen report pair,
zero-strict executor, batch runner, resource observer, report synthesis,
canonical evidence and private file helpers. Review exact destination
and CA context, private/loopback IPv4, actual TLS peer identity,
exact report and semantic request bytes and independent grant lifetimes,
mutable provider/callback state, cross-case binding, failure/no retry,
response framing/limits/duplicate JSON, strict verdict parsing, token
measurement and private journal/error leakage. Test actual local HTTPS
with disposable CA/leaf and IP SAN, invalid CA/SAN, HTTP/redirect/
compression/oversize/truncated response, negative/invalid semantic verdict,
grant denied/revoked pre/post dispatch, cross-case and deadline.
Hosted synthetic transport is NOT real TLS acceptance. Only isolated
local synthetic fixtures; no private sources or production model.
Explicitly re-evaluate whether independent callback checks provide a
sufficient admission contract, including reciprocal policy mutation;
no claim of atomic cancellation. Review hard limits and compare actual
model adapter requirements. Record limitations, don't silently approve.

Mandatory historical finding retest:
PRRT_kwDOQXLC9c6_hDlD / comment 4794983711, P1 final report-policy
callback revoked semantic permission but Candidate POST still sent.
Fix 0c0846d retains exact completed semantic task/batch/digest/body,
rechecks after final Candidate report-policy callback. Independently
reproduce both zero/nonzero, require two synthetic POSTs (semantic and
baseline), zero candidate adapter attempts, saved incomplete and no
pair. Also check reciprocal revoke and later actual socket boundary.
Closed thread evidence https://github.com/hun186/poc-agent/pull/646#discussion_r4797251043 .
Do not infer independent security closure from Code Review closure.

Machine evidence (context only): 13/13 checks, 8/8 workflows,
https://github.com/hun186/poc-agent/actions/runs/47278323965
(706 passed, 3 warnings on both Python 3.10/3.11),
scan https://github.com/hun186/poc-agent/actions/runs/47278323995 ,
code receipt https://github.com/hun186/poc-agent/pull/646#issuecomment-7403070608 .
Native security request https://github.com/hun186/poc-agent/pull/646#issuecomment-7403019766 ;
structured security_review null. Separate explicit owner merge approval
not recorded. No deployment or real source egress authorized.

## 6. Required Owner decision before activating alternate policy

Approve the SRAF-specific V1 version and its unchanged mandatory gate,
or retain native-only gate. Reviewer/channel/data access/identity/key
and provenance must separately be verified before work or acceptance.
No preapproved candidate service, self-appointed reviewer, forged bot
receipt, retrospective waiver, source transfer or production action.
Until every required condition is satisfied, #614 and #646 remain HOLD.
