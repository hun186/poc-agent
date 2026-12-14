"""Private bounded planner guidance, not a request-wide coverage verdict."""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import QueryConstraints, RoundEvidenceSummary


@dataclass(frozen=True, repr=False)
class _OrdinaryPlannerHint:
    constraints: QueryConstraints
    history: tuple[RoundEvidenceSummary, ...]
    targets: tuple[str, ...]
    goal: str
    authorize_prompt: object

    def payload_for(self, constraints, history):
        if (constraints is not self.constraints or history is not self.history
                or type(constraints) is not QueryConstraints
                or constraints.keyword_policy != "flexible"
                or type(history) is not tuple or not 1 <= len(history) < 32
                or any(type(row) is not RoundEvidenceSummary
                       or row.number != i + 1 or not row.request_wide
                       or row.result_incomplete for i, row in enumerate(history))
                or history[-1].coverage_sufficient
                or type(self.targets) is not tuple or not 1 <= len(self.targets) <= 7
                or any(type(t) is not str or history[-1].missing_aspects.count(t) != 1
                       for t in self.targets)
                or len(set(self.targets)) != len(self.targets)
                or self.goal not in ("focus_remaining_support", "try_alternative_terms")
                or not callable(self.authorize_prompt)):
            return None
        return {
            "scope": "retained_slice_not_request_wide",
            "goal": self.goal,
            "preferred_missing_aspects": list(self.targets),
            "guidance": "僅為局部已保留證據的增益建議；優先考慮列出的現有缺口，"
                        "仍保留其他必要面向。無局部增益不代表全資料庫無證據。"
                        "只提出原有契約允許的策略，不能更動硬限制或驗證門檻。",
        }
