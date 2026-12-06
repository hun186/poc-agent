"""Private trusted pre-round composition of the existing query preparation.

Lexical proposals are not scope, admission, or authority to change the
persisted intent. A sequential request owner supplies the exact-prompt egress
decision and transport. No default provider, public route, or Worker wiring.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from agent.es.query_terms import compute_effective_terms
from .contracts import QueryConstraints, _bounded_text, _terms
from .request_budget import RequestAdmissionBudget


@dataclass(frozen=True, repr=False)
class PreparedQueryTerms:
    constraints: QueryConstraints
    core_terms: tuple[str, ...]
    grouped_synonyms: tuple[tuple[str, tuple[str, ...]], ...]
    manual_entity_query: bool
    manual_terms: tuple[str, ...]
    effective_terms: tuple[str, ...]
    term_groups: tuple[tuple[str, ...], ...]
    model_calls_claimed: int
    _budget: RequestAdmissionBudget


def prepare_query_terms(
    *,
    constraints: QueryConstraints,
    budget: RequestAdmissionBudget,
    authorize_prompt: Callable[[QueryConstraints, str, str], bool],
    model_call: Callable[..., str],
) -> PreparedQueryTerms:
    """Use the original extraction/synonym/script pipeline under one budget.

    The caller owns this fresh request budget exclusively until return.
    Authorization is an exact prompt decision, not a general branch grant.
    The returned lexical proposal must be separately validated for adoption.
    Denials/failures never fall back to an ordinary provider or partial result.
    """
    if (type(constraints) is not QueryConstraints
            or constraints.keyword_policy != "flexible"
            or type(budget) is not RequestAdmissionBudget
            or not callable(authorize_prompt) or not callable(model_call)
            or budget.preparation_calls_claimed != 0):
        raise ValueError("query_preparation_unverified")

    def check_window():
        snapshot = budget.snapshot()
        if (budget.rounds_started != 0
                or snapshot.remaining_seconds <= snapshot.generation_reserve_seconds):
            raise ValueError("query_preparation_deadline")

    def check_prompt(prompt, system_prompt):
        if authorize_prompt(constraints, prompt, system_prompt) is not True:
            raise ValueError("query_preparation_denied")
        check_window()

    prompts: list[tuple[str, str]] = []

    def guarded_call(prompt: str, *, system_prompt: str) -> str:
        if (type(prompt) is not str or type(system_prompt) is not str
                or not prompt or not system_prompt
                or len(prompt) + len(system_prompt) > 32768):
            raise ValueError("query_preparation_prompt_limit")
        check_window()
        check_prompt(prompt, system_prompt)
        timeout = budget.claim_preparation_call()
        if timeout < 1:
            raise ValueError("query_preparation_budget_denied")
        result = model_call(prompt, system_prompt=system_prompt, timeout=timeout)
        check_prompt(prompt, system_prompt)
        if type(result) is not str or not result or len(result) > 16384:
            raise ValueError("query_preparation_response_limit")
        prompts.append((prompt, system_prompt))
        return result

    check_window()
    core, grouped, manual, manual_terms, effective, groups = compute_effective_terms(
        constraints.question, model_call=guarded_call,
    )

    def checked_terms(values, cap):
        if not 0 <= len(values) <= cap:
            raise ValueError("query_preparation_term_limit")
        values = tuple(values)
        if (any(_bounded_text(v, limit=100) != v for v in values)
                or len(set(values)) != len(values)):
            raise ValueError("query_preparation_term_invalid")
        return values

    core = checked_terms(core, 32)
    effective = checked_terms(effective, 64)
    manual_terms = checked_terms(manual_terms, 64)
    if (not core or not effective or len(groups) != len(core)
            or not set(grouped).issubset(core)
            or type(manual) is not bool or not prompts):
        raise ValueError("query_preparation_incomplete")
    synonyms = tuple((key, checked_terms(grouped[key], 31))
                     for key in core if key in grouped)
    synonym_map = dict(synonyms)
    ordered_groups = tuple((key, *synonym_map.get(key, ())) for key in core)
    if (any(len(g) != len(set(g)) or set(g) != actual
            for g, actual in zip(ordered_groups, groups))
            or set(effective) != {term for g in ordered_groups for term in g}):
        raise ValueError("query_preparation_inconsistent")
    # Recheck both exact transmissions before exposing even a private result.
    for prompt, system_prompt in prompts:
        check_prompt(prompt, system_prompt)
    check_window()
    if budget.preparation_calls_claimed != len(prompts):
        raise ValueError("query_preparation_accounting_mismatch")
    return PreparedQueryTerms(constraints, core, synonyms, manual, manual_terms,
                              effective, ordered_groups, len(prompts), budget)


def validate_initial_preparation(prepared: PreparedQueryTerms, constraints: QueryConstraints) -> None:
    """Validate the actual first-round lexical contract, not authorize IO.

    The round ledger retains up to eight core terms; all bounded aliases are
    stored separately in the executed lexical snapshot. No silent truncation.
    """
    if (type(prepared) is not PreparedQueryTerms
            or prepared.constraints is not constraints
            or constraints.keyword_policy != "flexible"
            or type(prepared._budget) is not RequestAdmissionBudget
            or type(prepared.model_calls_claimed) is not int
            or not 1 <= prepared.model_calls_claimed <= 2
            or prepared._budget.preparation_calls_claimed != prepared.model_calls_claimed
            or not prepared.core_terms
            or _terms(prepared.core_terms) != prepared.core_terms
            or type(prepared.term_groups) is not tuple
            or len(prepared.term_groups) != len(prepared.core_terms)
            or type(prepared.grouped_synonyms) is not tuple
            or type(prepared.effective_terms) is not tuple
            or not 1 <= len(prepared.effective_terms) <= 64):
        raise ValueError("initial_preparation_unverified")
    aliases = {}
    for entry in prepared.grouped_synonyms:
        if (type(entry) is not tuple or len(entry) != 2
                or entry[0] not in prepared.core_terms or entry[0] in aliases
                or type(entry[1]) is not tuple or not 1 <= len(entry[1]) <= 31):
            raise ValueError("initial_preparation_unverified")
        aliases[entry[0]] = entry[1]
    groups = tuple((core, *aliases.get(core, ())) for core in prepared.core_terms)
    if (prepared.term_groups != groups
            or any(len(set(g)) != len(g) for g in groups)
            or any(_bounded_text(t, limit=100) != t for g in groups for t in g)):
        raise ValueError("initial_preparation_unverified")
    effective = tuple(dict.fromkeys((*prepared.core_terms,
                                   *(t for g in groups for t in g[1:]))))
    if prepared.effective_terms != effective:
        raise ValueError("initial_preparation_unverified")
