from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .hashing import canonical_sha256
from .models import ImportProfileDocument, RowDiagnostic, SourceMode
from .profile import normalize_rows
from .source_adapters import acquire_source


class RequirementImportService:
    def __init__(self, store: Any, registry: Any | None = None, allowed_roots: str | None = None):
        self.store, self.registry, self.allowed_roots = store, registry, allowed_roots

    def _prepare(self, source_id: str, *, profile_version_id: str | None, upload_bytes: bytes | None, upload_filename: str | None, commit: bool) -> tuple[Any, ...]:
        source = self.store.get_source(source_id)
        version = (
            self.store.get_profile_version(profile_version_id)
            if profile_version_id is not None
            else self.store.get_active_profile_version(source["import_profile_id"])
        )
        if version["profile_id"] != source["import_profile_id"]: raise ValueError("profile_invalid")
        profile: ImportProfileDocument = version["profile"]
        if profile.source_mode.value != source["source_mode"]: raise ValueError("profile_invalid")
        acquired = acquire_source(source, profile, upload_bytes=upload_bytes, upload_filename=upload_filename, registry=self.registry, allowed_roots=self.allowed_roots)
        candidate = normalize_rows(acquired.rows, profile, acquired.source_row_numbers)
        classifications: list[dict[str, Any]] = []
        current = self.store.current_versions(source_id)
        for row in candidate.rows:
            old = current.get(row.external_item_id)
            if old is None: classification = "new"
            elif row.source_updated_at < old["source_updated_at"]:
                classification = "stale"; candidate.diagnostics.append(RowDiagnostic(source_row_number=row.source_row_number, external_item_id=row.external_item_id, code="stale_source_version", message="Source timestamp is older"))
            elif row.source_updated_at == old["source_updated_at"] and row.source_payload_hash != old["source_payload_hash"]:
                classification = "anomaly"; candidate.diagnostics.append(RowDiagnostic(source_row_number=row.source_row_number, external_item_id=row.external_item_id, code="source_version_anomaly", message="Payload changed without source version change"))
            elif row.source_payload_hash == old["source_payload_hash"]: classification = "unchanged"
            elif row.execution_content_hash == old["execution_content_hash"]: classification = "provenance_only"
            else: classification = "changed"
            classifications.append({"external_item_id": row.external_item_id, "classification": classification})
        if source["source_mode"] == SourceMode.AUTHORITATIVE_SNAPSHOT.value:
            present = {row.external_item_id for row in candidate.rows}
            classifications.extend({"external_item_id": key, "classification": "removal_candidate"} for key in current if key not in present)
        return source, version, acquired, candidate, classifications

    @staticmethod
    def _bounded_sql_preview_rows(candidate) -> dict[str, Any]:
        """Bound complete row display from the same acquired candidate."""
        fields = {"external_item_id", "title", "prompt_content", "source_updated_at", "expires_at"}
        rows = []
        remaining = 256 * 1024
        for row in candidate.rows[:100]:
            data = row.model_dump(mode="json", include=fields)
            size = len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
            if size > remaining:
                break
            rows.append(data)
            remaining -= size
        return {"items": rows, "returned_count": len(rows), "truncated": len(rows) < len(candidate.rows)}

    def preview(self, source_id: str, *, profile_version_id: str | None = None, upload_bytes: bytes | None = None, upload_filename: str | None = None) -> dict[str, Any]:
        source, version, acquired, candidate, classifications = self._prepare(source_id, profile_version_id=profile_version_id, upload_bytes=upload_bytes, upload_filename=upload_filename, commit=False)
        now = datetime.now(timezone.utc)
        counts: dict[str, int] = {}
        for item in classifications: counts[item["classification"]] = counts.get(item["classification"], 0) + 1
        return {"source_id": source_id, "profile_version_id": version["profile_version_id"], **({"profile_sha256": version["profile_sha256"], "source_config_sha256": canonical_sha256(source["source_config"]), "sql_content_preview": self._bounded_sql_preview_rows(candidate)} if source["source_type"] == "sql_query" else {}), "source_sha256": acquired.source_sha256, "row_count": len(acquired.rows), "accepted_count": len(candidate.rows), "rejected_count": len(candidate.diagnostics), "expired_count": sum(row.expires_at is not None and row.expires_at <= now for row in candidate.rows), "has_errors": candidate.has_errors, "counts": counts, "classifications": classifications, "diagnostics": [item.model_dump(mode="json") for item in candidate.diagnostics]}

    def preview_live_sql_rows(self, source_id: str) -> dict[str, Any]:
        """Inspect current named SQL source; never create a snapshot or import run."""
        source = self.store.get_source(source_id)
        if (source.get("source_id") != source_id or source.get("source_type") != "sql_query"
                or source.get("enabled") is not True):
            raise ValueError("sql_preview_source_ineligible")
        version = self.store.get_active_profile_version(source["import_profile_id"])
        profile = version["profile"]
        if (version["profile_id"] != source["import_profile_id"]
                or version["status"] != "approved" or profile.format != "sql_rows"
                or profile.source_mode.value != source["source_mode"]):
            raise ValueError("profile_invalid")
        acquired = acquire_source(source, profile, registry=self.registry, allowed_roots=self.allowed_roots)
        candidate = normalize_rows(acquired.rows, profile, acquired.source_row_numbers)
        return {
            "source_id": source_id, "profile_version_id": version["profile_version_id"],
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "row_count": len(acquired.rows), "accepted_count": len(candidate.rows),
            "diagnostic_count": len(candidate.diagnostics), "has_errors": candidate.has_errors,
            **self._bounded_sql_preview_rows(candidate),
        }

    def commit_low_level(
        self,
        source_id: str,
        *,
        actor: str,
        upload_bytes: bytes | None = None,
        upload_filename: str | None = None,
    ) -> dict[str, Any]:
        source, version, acquired, candidate, _ = self._prepare(
            source_id,
            profile_version_id=None,
            upload_bytes=upload_bytes,
            upload_filename=upload_filename,
            commit=True,
        )
        return self.store.guarded_commit_candidate(
            source, version, acquired, candidate, actor
        )

    def commit(
        self,
        source_id: str,
        *,
        actor: str,
        upload_bytes: bytes | None = None,
        upload_filename: str | None = None,
        import_run_id: str | None = None,
        snapshot_id: str | None = None,
        expected_base_snapshot_id: str | None = None,
        expected_profile_version_id: str | None = None,
        expected_profile_sha256: str | None = None,
    ) -> dict[str, Any]:
        if (expected_profile_version_id is None) != (expected_profile_sha256 is None):
            raise ValueError("profile_invalid")
        if import_run_id is not None:
            if expected_profile_version_id is None:
                recovered = self.store.recover_preallocated_import_result(
                    source_id, import_run_id, snapshot_id
                )
            else:
                recovered = self.store.recover_preallocated_import_result(
                    source_id,
                    import_run_id,
                    snapshot_id,
                    expected_profile_version_id=expected_profile_version_id,
                    expected_profile_sha256=expected_profile_sha256,
                )
            if recovered is not None:
                return recovered
        source, version, acquired, candidate, _ = self._prepare(
            source_id,
            profile_version_id=expected_profile_version_id,
            upload_bytes=upload_bytes,
            upload_filename=upload_filename,
            commit=True,
        )
        if expected_profile_version_id is not None:
            if (
                version.get("profile_version_id") != expected_profile_version_id
                or version.get("profile_sha256") != expected_profile_sha256
                or version.get("status") != "approved"
            ):
                raise ValueError("profile_invalid")
        if (
            import_run_id is None
            and snapshot_id is None
            and expected_base_snapshot_id is None
            and expected_profile_version_id is None
        ):
            return self.store.commit_candidate(source, version, acquired, candidate, actor)
        return self.store.commit_candidate(
            source,
            version,
            acquired,
            candidate,
            actor,
            import_run_id=import_run_id,
            snapshot_id=snapshot_id,
            expected_base_snapshot_id=expected_base_snapshot_id,
            expected_profile_version_id=expected_profile_version_id,
            expected_profile_sha256=expected_profile_sha256,
        )


    def refresh_sql_source(self, source_id: str, *, actor: str) -> dict[str, Any]:
        """Internal refresh of an already provisioned SQL source, not a schedule trigger.

        Capture the base snapshot before reading upstream. The store rechecks
        source, approved profile and base identity under its existing write locks.
        """
        source = self.store.get_source(source_id)
        if (source.get("source_type") != "sql_query"
                or source.get("source_mode") != SourceMode.AUTHORITATIVE_SNAPSHOT.value
                or not source.get("enabled")):
            raise ValueError("sql_refresh_source_invalid")
        version = self.store.get_active_profile_version(source["import_profile_id"])
        profile = version["profile"]
        if (version.get("status") != "approved"
                or version.get("profile_id") != source["import_profile_id"]
                or profile.format != "sql_rows"
                or profile.source_mode != SourceMode.AUTHORITATIVE_SNAPSHOT):
            raise ValueError("profile_invalid")
        base = self.store.get_requirement_set_for_source(source_id)
        snapshot = base.get("active_snapshot_id")
        if not snapshot:
            raise ValueError("sql_refresh_base_required")
        acquired = acquire_source(source, profile, registry=self.registry)
        candidate = normalize_rows(acquired.rows, profile, acquired.source_row_numbers)
        if not acquired.rows:
            raise ValueError("sql_refresh_empty")
        if candidate.has_errors or len(candidate.rows) != len(acquired.rows):
            raise ValueError("sql_refresh_invalid_rows")
        result = self.store.guarded_refresh_candidate(
            source, version, acquired, candidate, actor,
            expected_base_snapshot_id=snapshot,
        )
        if (result.get("status") != "committed" or not result.get("snapshot_id")
                or not result.get("import_run_id")):
            raise RuntimeError("sql_refresh_not_committed")
        return {**result, "source_id": source_id,
                "profile_version_id": version["profile_version_id"],
                "profile_sha256": version["profile_sha256"],
                "source_config_sha256": canonical_sha256(source["source_config"])}


    def first_sql_import(self, source_id: str, *, actor: str,
                         profile_version_id: str, profile_sha256: str,
                         source_sha256: str, source_config_sha256: str) -> dict[str, Any]:
        """Commit a reviewed nonempty first SQL snapshot, never replace a set."""
        source = self.store.get_source(source_id)
        if (source.get("source_type") != "sql_query"
                or source.get("source_mode") != SourceMode.AUTHORITATIVE_SNAPSHOT.value
                or not source.get("enabled")):
            raise ValueError("sql_refresh_source_invalid")
        version = self.store.get_active_profile_version(source["import_profile_id"])
        profile = version["profile"]
        if (version.get("status") != "approved"
                or version.get("profile_id") != source["import_profile_id"]
                or profile.format != "sql_rows"
                or profile.source_mode != SourceMode.AUTHORITATIVE_SNAPSHOT):
            raise ValueError("profile_invalid")
        if (version["profile_version_id"] != profile_version_id
                or version["profile_sha256"] != profile_sha256
                or canonical_sha256(source["source_config"]) != source_config_sha256):
            raise ValueError("sql_first_import_preview_changed")
        try:
            self.store.get_requirement_set_for_source(source_id)
        except KeyError as exc:
            if exc.args != ("requirement_set_not_found",):
                raise
        else:
            raise ValueError("sql_first_import_already_exists")
        acquired = acquire_source(source, profile, registry=self.registry)
        if acquired.source_sha256 != source_sha256:
            raise ValueError("sql_first_import_preview_changed")
        if not acquired.rows:
            raise ValueError("sql_refresh_empty")
        candidate = normalize_rows(acquired.rows, profile, acquired.source_row_numbers)
        if candidate.has_errors or len(candidate.rows) != len(acquired.rows):
            raise ValueError("sql_refresh_invalid_rows")
        return self.store.guarded_first_sql_candidate(source, version, acquired, candidate, actor)
