"""Writing choices shared by the API and the report synthesis boundary."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Detail = Literal["concise", "standard", "detailed", "complete"]
Structure = Literal["automatic", "topics", "timeline"]
Presentation = Literal["mixed", "prose", "tables"]


class ReportWritingOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    detail: Detail | None = None
    structure: Structure | None = None
    presentation: Presentation | None = None
    instructions: str | None = Field(default=None, max_length=2000)

    def values(self) -> dict:
        return self.model_dump(exclude_none=True)


class ReportWritingPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detail: Detail = "standard"
    structure: Structure = "automatic"
    presentation: Presentation = "mixed"
    instructions: str = Field(default="", max_length=2000)


def resolve_report_writing(
    profile: ReportWritingOverrides | None = None,
    override: ReportWritingOverrides | None = None,
) -> ReportWritingPreferences:
    values = profile.values() if profile is not None else {}
    if override is not None:
        values.update(override.values())
    return ReportWritingPreferences.model_validate(values)
