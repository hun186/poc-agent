"""Read deployment-owner attestations for exact source definitions and saved snapshots."""

import json
import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from data_ingestion.requirements.hashing import canonical_sha256

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Classification = Literal["production", "test"]
Origin = Literal["production", "test", "unknown"]


class SourceAttestation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: Identifier
    definition_sha256: Digest
    classification: Classification
    evidence_ref: Identifier


class PackageAttestation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: Identifier
    requirement_set_id: Identifier
    snapshot_id: Identifier
    classification: Classification
    evidence_ref: Identifier

    def identity(self) -> tuple[str, str, str]:
        return self.source_id, self.requirement_set_id, self.snapshot_id


class InventoryAttestations(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    sources: list[SourceAttestation] = Field(default_factory=list)
    packages: list[PackageAttestation] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_attestations(self):
        if len({entry.source_id for entry in self.sources}) != len(self.sources):
            raise ValueError("duplicate source attestations")
        if len({entry.identity() for entry in self.packages}) != len(self.packages):
            raise ValueError("duplicate package attestations")
        return self

    def sources_by_identity(self) -> dict[tuple[str, str], Classification]:
        return {(item.source_id, item.definition_sha256): item.classification for item in self.sources}

    def packages_by_identity(self) -> dict[tuple[str, str, str], Classification]:
        return {item.identity(): item.classification for item in self.packages}


def source_definition_sha256(source: dict) -> str:
    return canonical_sha256({
        key: source[key]
        for key in ("source_type", "source_mode", "source_config", "import_profile_id")
    })


def source_origin(source: dict, attestations: dict) -> Origin:
    if not attestations:
        return "unknown"
    return attestations.get((source["source_id"], source_definition_sha256(source)), "unknown")


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate attestation field")
        result[key] = value
    return result


def load_inventory_attestations() -> InventoryAttestations:
    """A missing, unreadable, oversized or invalid file supplies no evidence."""
    path = os.getenv("REQUIREMENT_INVENTORY_ATTESTATIONS_FILE")
    if path:
        try:
            with Path(path).open("rb") as file:
                maximum = 256 * 1024
                content = file.read(maximum + 1)
            if len(content) <= maximum:
                parsed = json.loads(content, object_pairs_hook=_unique_fields)
                return InventoryAttestations.model_validate(parsed, strict=True)
        except (OSError, ValueError):
            pass
    return InventoryAttestations(version=1)
