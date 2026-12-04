"""Candidate private A9 Ollama HTTPS integration, NOT production authority.

Explicit trusted Python caller only. Separate live exact-body report and
semantic policies are mandatory. No environment-derived destination,
default grant, credentials, public route, retries or production flag changes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import http.client
import ipaddress
import json
import math
import os
import re
import ssl
import time
from urllib.parse import urlsplit

from agent.arc_ordinary_resource_metrics import current_measurement
from agent.external_capabilities import requirement_acceptance_active
from agent.report_agent import REPORT_MODEL_ID
from ..arc_ordinary_a6_transport import _SYSTEM, _payload, _verdicts
from .arc_a9_batch_runner import _prepare_plan, run_private_batch
from .arc_a9_frozen_report_pair import _config
from .arc_facet_review_packet import _encoded
from .arc_ordinary_a6_selection import OrdinaryA6Batch, OrdinaryA6Passage
from .arc_ordinary_zero_execution import FrozenZeroBatch
from .arc_ordinary_zero_review import _MAX_REVIEW
from .arc_relax_shadow import MAX_ROW_CHARS
from .arc_semantic_review import MAX_INPUT_BYTES, MAX_RESPONSE_CHARS, _unique_pairs

_PRIVATE = tuple(ipaddress.IPv4Network(x) for x in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
_REPORT_LIMIT = 2 * 1024 * 1024
_REPORT_RESPONSE_LIMIT = 1024 * 1024
_SEMANTIC_RESPONSE_LIMIT = 65536


@dataclass(frozen=True, repr=False)
class PrivateA9Destination:
    endpoint: str
    model: str
    ca_pem: str = field(repr=False)

    def __post_init__(self):
        if (type(self.endpoint) is not str or len(self.endpoint) > 2048
                or type(self.model) is not str or not 0 < len(self.model) <= 240
                or self.model != self.model.strip()
                or any(ord(c) < 32 or ord(c) == 127 for c in self.model)
                or type(self.ca_pem) is not str or not 0 < len(self.ca_pem) <= 65536):
            raise ValueError("invalid_private_destination")
        parts = urlsplit(self.endpoint)
        try:
            host = ipaddress.IPv4Address(parts.hostname)
        except (ValueError, TypeError):
            raise ValueError("invalid_private_destination") from None
        if (not any(host in net for net in _PRIVATE)
                or parts.scheme != "https" or parts.port is None
                or not 1 <= parts.port <= 65535
                or self.endpoint != f"https://{host}:{parts.port}/api/chat"):
            raise ValueError("invalid_private_destination")


def _context(destination):
    # Bind to the supplied CA bytes, not a mutable filename or ambient
    # proxy/CA environment. The exact immutable destination reaches policy.
    context = ssl.create_default_context(cadata=destination.ca_pem)
    if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
        raise ValueError("invalid_tls_context")
    return context


def _body(destination, system, content, *, semantic):
    if (type(system) is not str or not system or type(content) is not str or not content
            or len(content.encode("utf-8")) > (MAX_INPUT_BYTES if semantic else _REPORT_LIMIT)):
        raise ValueError("invalid_model_payload")
    raw = json.dumps({"model": destination.model, "stream": False,
                      "messages": [{"role": "system", "content": system},
                                   {"role": "user", "content": content}],
                      "options": {"num_predict": 512 if semantic else 4096}},
                     ensure_ascii=False, allow_nan=False,
                     separators=(",", ":")).encode("utf-8")
    if len(raw) > _REPORT_LIMIT:
        raise ValueError("model_payload_too_large")
    return raw


def _post(destination, context, body, *, deadline, timeout, semantic):
    """One direct POST, bounded decoded body and cooperative wall deadline.

    Socket timeouts are not hard cancellation; no DNS, proxy, redirect,
    decompression, alternate provider, credential discovery or retry.
    """
    now = time.monotonic()
    end = min(deadline, now + min(timeout, 15 if semantic else 120))
    if end <= now:
        return None
    parts = urlsplit(destination.endpoint)
    conn = http.client.HTTPSConnection(parts.hostname, parts.port,
                timeout=min(8, end - now), context=context)
    measurement = current_measurement()
    counted = False
    limit = _SEMANTIC_RESPONSE_LIMIT if semantic else _REPORT_RESPONSE_LIMIT
    try:
        if time.monotonic() >= end:
            return None
        if measurement is not None:
            counted = measurement.attempt("a6_semantic_https" if semantic else "ollama_chat")
        conn.request("POST", "/api/chat", body=body, headers={
            "Content-Type": "application/json", "Accept": "application/json",
            "Accept-Encoding": "identity", "Connection": "close"})
        response = conn.getresponse()
        if (response.status != 200
                or response.getheader("Content-Encoding", "identity").lower() != "identity"):
            return None
        length = response.getheader("Content-Length")
        if length is not None and (not length.isdecimal() or int(length) > limit):
            return None
        data = bytearray()
        while time.monotonic() < end:
            chunk = response.read(min(4096, limit + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > limit:
                return None
        if not data or time.monotonic() >= end:
            return None
        if length is not None and len(data) != int(length):
            return None
        envelope = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_pairs)
        if type(envelope) is not dict or envelope.get("done") is not True:
            return None
        if counted:
            measurement.usage(envelope)
        message = envelope.get("message")
        if (type(message) is not dict or message.get("role") != "assistant"
                or message.get("tool_calls") or type(message.get("content")) is not str
                or not message["content"].strip()):
            return None
        return message["content"]
    except Exception:
        return None
    finally:
        conn.close()


def _zero_payload(batch):
    if (type(batch) is not FrozenZeroBatch
            or type(batch.question) is not str or not 0 < len(batch.question) <= 6000
            or type(batch.groups) is not tuple or not 3 <= len(batch.groups) <= 8
            or any(type(g) is not frozenset or not g
                   or any(type(t) is not str or not 0 < len(t) <= 160 for t in g)
                   for g in batch.groups)
            or sum(map(len, batch.groups)) > 64
            or type(batch.entity_axis) is not int
            or not 0 <= batch.entity_axis < len(batch.groups)
            or type(batch.passages) is not tuple
            or not 1 <= len(batch.passages) <= _MAX_REVIEW):
        return None
    passages = []
    for i, p in enumerate(batch.passages, 1):
        if (type(p) is not OrdinaryA6Passage or type(p.ordinal) is not int
                or p.ordinal != i or type(p.text) is not str
                or not 0 < len(p.text) <= MAX_ROW_CHARS
                or type(p.facet_axis) is not int
                or not 0 <= p.facet_axis < len(batch.groups)
                or p.facet_axis == batch.entity_axis):
            return None
        passages.append({"ordinal": i, "text": p.text,
                         "facet": sorted(batch.groups[p.facet_axis])})
    result = json.dumps({"question": batch.question,
                         "entity": sorted(batch.groups[batch.entity_axis]),
                         "date_from": batch.date_from, "date_to": batch.date_to,
                         "passages": passages}, ensure_ascii=False,
                        allow_nan=False, separators=(",", ":"))
    return result if len(result.encode("utf-8")) <= MAX_INPUT_BYTES else None


def _zero_verdicts(raw, count):
    if type(raw) is not str or not 0 < len(raw) <= MAX_RESPONSE_CHARS or not 1 <= count <= _MAX_REVIEW:
        return None
    try:
        rows = json.loads(raw, object_pairs_hook=_unique_pairs)
        if type(rows) is not list or len(rows) != count:
            return None
        result = []
        for row in rows:
            if (type(row) is not dict or set(row) != {"ordinal", "entity", "facet"}
                    or type(row["ordinal"]) is not int
                    or type(row["entity"]) is not bool or type(row["facet"]) is not bool):
                return None
            result.append((row["ordinal"], row["entity"], row["facet"]))
        return tuple(result) if {r[0] for r in result} == set(range(1, count + 1)) else None
    except (ValueError, TypeError, RecursionError):
        return None


def run_private_https_batch(plan, directory, *, report_destination,
                            semantic_destination, check_report_egress,
                            check_semantic_egress, deadline):
    """Trusted caller composes concrete private transport with existing A9.

    Both policies receive exact request bytes and immutable destination
    (including CA), case digest and task. Semantic additionally receives
    the immutable source batch; report receives its exact arm. Policies
    must independently prove caller/source scope and live permission.
    No policy is provided here. Neither a plan nor TLS is a grant.
    """
    if (type(report_destination) is not PrivateA9Destination
            or type(semantic_destination) is not PrivateA9Destination
            or report_destination.model != REPORT_MODEL_ID
            or not callable(check_report_egress) or not callable(check_semantic_egress)
            or type(deadline) not in (int, float) or not math.isfinite(deadline)
            or requirement_acceptance_active()
            or os.getenv("SRAF_ARC_MODE") != "off"
            or os.getenv("SRAF_TOPIC_MATCH_ADAPTIVE", "off") != "off"
            or os.getenv("SRAF_EVIDENCE_RESCUE", "0") != "0"):
        return None
    try:
        plan = json.loads(_encoded(plan))
        prepared = _prepare_plan(plan)
        if prepared is None or time.monotonic() >= deadline:
            return None
        _, mode, cases = prepared
        allowed = {digest for digest, _ in cases}
        report_context = _context(report_destination)
        semantic_context = _context(semantic_destination)
    except Exception:
        return None
    config = _config()
    report_attempts, semantic_attempts = {}, {}
    completed_semantic = {}
    report_pending = semantic_pending = None

    def live():
        return (time.monotonic() < deadline and _config() == config
                and not requirement_acceptance_active())

    def report_granted(grant, body):
        return (live() and check_report_egress(
            task="offline_frozen_report_synthesis", **grant,
            destination=report_destination, request_body=body) is True and live())

    def authorize(*, arm, prompt, system_prompt, model, fixture_digest):
        nonlocal report_pending
        try:
            if (arm not in ("baseline", "candidate") or fixture_digest not in allowed
                    or model != report_destination.model):
                return False
            grant = dict(arm=arm, prompt=prompt, system_prompt=system_prompt,
                         model=model, fixture_digest=fixture_digest)
            body = _body(report_destination, system_prompt, prompt, semantic=False)
            key = (fixture_digest, arm)
            if key in report_attempts and report_attempts[key] != hashlib.sha256(body).digest():
                return False
            if not report_granted(grant, body):
                return False
            if key not in report_attempts:
                report_pending = (grant, body)
            return True
        except Exception:
            return False

    def report_call(prompt, *, system_prompt, model, stage, timeout, extra_params):
        nonlocal report_pending
        pending, report_pending = report_pending, None
        if (pending is None or stage != "report" or extra_params != {"options": {}}
                or type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("private_report_denied")
        grant, body = pending
        key = (grant["fixture_digest"], grant["arm"])
        if (key in report_attempts or prompt != grant["prompt"]
                or system_prompt != grant["system_prompt"] or model != grant["model"]
                or not report_granted(grant, body)):
            raise ValueError("private_report_denied")
        # The independent report policy may change live semantic permission.
        # Recheck the same completed semantic grant after that callback.
        if grant["arm"] == "candidate":
            semantic_grant = completed_semantic.get(grant["fixture_digest"])
            if semantic_grant is None or not semantic_granted(*semantic_grant):
                raise ValueError("private_candidate_semantic_denied")
        if not live():
            raise ValueError("private_report_denied")
        report_attempts[key] = hashlib.sha256(body).digest()
        answer = _post(report_destination, report_context, body, deadline=deadline,
                       timeout=timeout, semantic=False)
        if answer is None or not report_granted(grant, body):
            raise ValueError("private_report_incomplete")
        return answer

    def semantic_granted(task, batch, digest, body):
        return (live() and check_semantic_egress(
            task=task, batch=batch, fixture_digest=digest,
            destination=semantic_destination, request_body=body) is True and live())

    def authorize_a6(*, batch, fixture_digest, task=None):
        nonlocal semantic_pending
        try:
            if fixture_digest not in allowed:
                return False
            if mode == "zero":
                if task != "offline_zero_strict_dual_verdict" or type(batch) is not FrozenZeroBatch:
                    return False
                payload = _zero_payload(batch)
            else:
                if task is not None or type(batch) is not OrdinaryA6Batch:
                    return False
                task = "offline_frozen_nonzero_dual_verdict"
                payload = _payload(batch)
            if payload is None:
                return False
            body = _body(semantic_destination, _SYSTEM, payload, semantic=True)
            if fixture_digest in semantic_attempts:
                fixed = completed_semantic.get(fixture_digest)
                if (fixed is None or fixed[0] != task or fixed[1] is not batch
                        or fixed[2] != fixture_digest or fixed[3] != body
                        or semantic_attempts[fixture_digest] != hashlib.sha256(body).digest()):
                    return False
            if not semantic_granted(task, batch, fixture_digest, body):
                return False
            if fixture_digest not in semantic_attempts:
                semantic_pending = (task, batch, fixture_digest, body)
            return True
        except Exception:
            return False

    def assess_a6(batch):
        nonlocal semantic_pending
        pending, semantic_pending = semantic_pending, None
        if pending is None:
            return None
        task, authorized, digest, body = pending
        if (batch is not authorized or digest in semantic_attempts
                or deadline - time.monotonic() < 25
                or not semantic_granted(task, batch, digest, body)
                or deadline - time.monotonic() < 25):
            return None
        semantic_attempts[digest] = hashlib.sha256(body).digest()
        answer = _post(semantic_destination, semantic_context, body, deadline=deadline,
                       timeout=15, semantic=True)
        if not semantic_granted(task, batch, digest, body):
            return None
        verdicts = (_zero_verdicts(answer, len(batch.passages)) if mode == "zero"
                    else _verdicts(answer, len(batch.passages)))
        if verdicts is None:
            return None
        completed_semantic[digest] = (task, batch, digest, body)
        return verdicts

    return run_private_batch(plan, directory, authorize=authorize, report_call=report_call,
                             authorize_a6=authorize_a6, assess_a6=assess_a6, deadline=deadline)
