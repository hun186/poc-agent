from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from typing import Any
from uuid import uuid4

from .connections import SqlRegistry
from .hashing import canonical_sha256
from .migrations import (
    SCHEMA_VERSION,
    bootstrap_schema_statements,
    migration_0_to_1_statements,
    KeyConstraint,
    nullable_diagnostic_check,
    repair_diagnostic_nullability_statement,
    validation_queries,
    validate_schema_name,
)
from .models import ImportProfileDocument, NormalizedCandidate, RowDiagnostic, SourceMode, SourceType
from .source_adapters import validate_source_config


def _now() -> datetime: return datetime.now(timezone.utc)
def _id(prefix: str) -> str: return f"{prefix}_{uuid4().hex}"


DOMAIN_ERRORS = {
    "profile_invalid", "source_disabled", "source_version_anomaly",
    "stale_source_version", "requirement_input_conflict", "source_config_invalid",
    "requirement_product_owned_source",
    "source_config_secret_or_executable_rejected",
    "sql_refresh_source_invalid", "sql_refresh_base_required",
    "sql_refresh_empty", "sql_refresh_invalid_rows", "sql_refresh_removal_requires_review",
    "sql_first_import_already_exists",
    "sql_profile_review_changed", "sql_profile_review_ineligible",
    "sql_source_enable_changed", "sql_source_enable_ineligible", "sql_source_registry_invalid",
}


def _stable_persistence_error(exc: Exception) -> Exception:
    if isinstance(exc, KeyError) or (exc.args and str(exc.args[0]).split(":", 1)[0] in DOMAIN_ERRORS):
        return exc
    return RuntimeError("persistence_error")


def reviewed_sql_profile_document(profile, digest: str) -> dict[str, Any]:
    """Validate the persisted document, not merely the stored digest."""
    try:
        document = ImportProfileDocument.model_validate(profile)
        value = document.model_dump(mode="json")
        if document.format != "sql_rows" or document.source_mode != SourceMode.AUTHORITATIVE_SNAPSHOT:
            raise ValueError("sql_profile_review_ineligible")
        if canonical_sha256(value) != digest:
            raise ValueError("sql_profile_review_changed")
    except Exception as exc:
        if str(exc) in {"sql_profile_review_changed", "sql_profile_review_ineligible"}:
            raise
        raise ValueError("sql_profile_review_changed") from None
    return value


class RequirementStore:
    """SQL Server-backed Phase 1B control-plane store."""
    def __init__(
        self,
        registry: SqlRegistry,
        connection_ref: str,
        schema: str = "sra_requirement",
        schedule_schema: str | None = None,
    ):
        self.registry = registry
        self.connection_ref = connection_ref
        self.schema = validate_schema_name(schema)
        self.schedule_schema = (
            validate_schema_name(schedule_schema) if schedule_schema else None
        )

    def _connect(self):
        try:
            return self.registry.open_named_connection(self.connection_ref)
        except Exception as exc:
            raise RuntimeError("persistence_error") from exc

    def _guard_low_level_source_mutation_locked(
        self, cursor, source_id: str
    ) -> None:
        if self.schedule_schema is None:
            return
        schedule = f"[{self.schedule_schema}]"
        cursor.execute(
            f"SELECT TOP 1 task_id FROM {schedule}.[requirement_product_tasks] "
            f"WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?",
            source_id,
        )
        if cursor.fetchone() is not None:
            raise ValueError("requirement_product_owned_source")
        cursor.execute(
            f"SELECT TOP 1 request_id FROM {schedule}.[requirement_product_requests] "
            f"WITH (UPDLOCK,HOLDLOCK) "
            f"WHERE operation='task_create' AND source_id=?",
            source_id,
        )
        if cursor.fetchone() is not None:
            raise ValueError("requirement_product_owned_source")

    def initialize(self) -> None:
        connection = self._connect()
        try:
            cursor = connection.cursor()
            for statement in bootstrap_schema_statements(self.schema): cursor.execute(statement)
            table = f"[{self.schema}].[schema_version]"
            cursor.execute(f"SELECT version FROM {table}"); row = cursor.fetchone()
            version = 0 if row is None else int(row[0])
            if version == 0:
                for statement in migration_0_to_1_statements(self.schema): cursor.execute(statement)
            elif version != SCHEMA_VERSION:
                raise RuntimeError("unsupported requirement schema version")
            nullable_sql, nullable_params = nullable_diagnostic_check(self.schema)
            cursor.execute(nullable_sql, *nullable_params)
            nullable_row = cursor.fetchone()
            if (
                version == SCHEMA_VERSION
                and nullable_row is not None
                and not bool(nullable_row[0])
            ):
                # The sole compatibility repair for PR #194 canonical v1: early v1
                # made non-row-scoped diagnostics impossible to persist.
                cursor.execute(repair_diagnostic_nullability_statement(self.schema))
                cursor.execute(nullable_sql, *nullable_params)
                nullable_row = cursor.fetchone()
            if nullable_row is None or not bool(nullable_row[0]):
                raise RuntimeError("malformed requirement schema version 1")
            for name, sql, params, expected in validation_queries(self.schema):
                cursor.execute(sql, *params)
                if name.startswith("columns:"):
                    result = cursor.fetchone()
                    valid = result is not None and int(result[0]) == expected
                elif isinstance(expected, KeyConstraint):
                    rows = tuple(cursor.fetchall())
                    structures: dict[str, list[str]] = {}
                    structurally_sound = True
                    for row_schema, table_name, constraint_name, kind, column, ordinal in rows:
                        columns = structures.setdefault(constraint_name, [])
                        structurally_sound = structurally_sound and (
                            row_schema == self.schema and table_name == expected.table
                            and kind == expected.kind and ordinal == len(columns) + 1
                        )
                        columns.append(column)
                    matches = [name for name, columns in structures.items() if tuple(columns) == expected.columns]
                    valid = structurally_sound and len(matches) == 1
                else:
                    actual = tuple(tuple(row) for row in cursor.fetchall())
                    valid = actual == expected
                if not valid:
                    raise RuntimeError("malformed requirement schema version 1")
            if version == 0:
                if row is None: cursor.execute(f"INSERT INTO {table}(version) VALUES (?)", SCHEMA_VERSION)
                else: cursor.execute(f"UPDATE {table} SET version=? WHERE version=0", SCHEMA_VERSION)
            connection.commit()
        except Exception as exc:
            connection.rollback()
            if str(exc) in {"unsupported requirement schema version", "malformed requirement schema version 1"}:
                raise
            raise _stable_persistence_error(exc) from exc
        finally: connection.close()

    @staticmethod
    def _rows(cursor) -> list[dict[str, Any]]:
        names = [item[0] for item in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    def _query(self, sql: str, *params: Any) -> list[dict[str, Any]]:
        connection = self._connect()
        try: cursor = connection.cursor(); cursor.execute(sql, *params); return self._rows(cursor)
        except Exception as exc: raise _stable_persistence_error(exc) from exc
        finally: connection.close()

    def _execute(self, sql: str, *params: Any) -> None:
        connection = self._connect()
        try: connection.cursor().execute(sql, *params); connection.commit()
        except Exception as exc:
            connection.rollback(); raise _stable_persistence_error(exc) from exc
        finally: connection.close()

    @property
    def t(self) -> str: return f"[{self.schema}]"

    def create_profile(self, name: str, description: str, actor: str, *, enabled: bool = False, profile_id: str | None = None) -> dict[str, Any]:
        pid, now = profile_id or _id("prof"), _now()
        self._execute(f"INSERT INTO {self.t}.[import_profiles] VALUES (?,?,?,?,NULL,?,?,?,?)", pid, name, description, enabled, actor, now, actor, now)
        return self.get_profile(pid)

    def list_profiles(self) -> list[dict[str, Any]]: return self._query(f"SELECT * FROM {self.t}.[import_profiles] ORDER BY created_at")
    def get_profile(self, profile_id: str) -> dict[str, Any]:
        rows = self._query(f"SELECT * FROM {self.t}.[import_profiles] WHERE profile_id=?", profile_id)
        if not rows: raise KeyError("profile_not_found")
        result = rows[0]; result["versions"] = self._query(f"SELECT profile_version_id,profile_id,version_number,format,source_mode,profile_sha256,status,created_by,created_at,approved_by,approved_at,retired_at FROM {self.t}.[import_profile_versions] WHERE profile_id=? ORDER BY version_number", profile_id)
        return result

    def patch_profile(self, profile_id: str, actor: str, **changes: Any) -> dict[str, Any]:
        allowed = {k: v for k, v in changes.items() if k in {"name", "description", "enabled"}}
        if not allowed: return self.get_profile(profile_id)
        assignments = ",".join(f"{key}=?" for key in allowed) + ",updated_by=?,updated_at=?"
        self._execute(f"UPDATE {self.t}.[import_profiles] SET {assignments} WHERE profile_id=?", *allowed.values(), actor, _now(), profile_id)
        return self.get_profile(profile_id)

    def create_profile_version(self, profile_id: str, document: dict[str, Any], actor: str) -> dict[str, Any]:
        profile = ImportProfileDocument.model_validate(document); serialized = json.dumps(profile.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")); digest = canonical_sha256(profile.model_dump(mode="json"))
        connection = self._connect()
        try:
            cursor = connection.cursor(); cursor.execute(f"SELECT COALESCE(MAX(version_number),0)+1 FROM {self.t}.[import_profile_versions] WITH (UPDLOCK,HOLDLOCK) WHERE profile_id=?", profile_id); number = int(cursor.fetchone()[0]); vid = _id("pv")
            cursor.execute(f"INSERT INTO {self.t}.[import_profile_versions] VALUES (?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)", vid, profile_id, number, profile.format, profile.source_mode.value, serialized, digest, "draft", actor, _now()); connection.commit()
        except Exception as exc: connection.rollback(); raise _stable_persistence_error(exc) from exc
        finally: connection.close()
        return self.get_profile_version(vid)

    def get_profile_version(self, profile_version_id: str) -> dict[str, Any]:
        rows = self._query(f"SELECT * FROM {self.t}.[import_profile_versions] WHERE profile_version_id=?", profile_version_id)
        if not rows: raise KeyError("profile_version_not_found")
        result = rows[0]; result["profile"] = ImportProfileDocument.model_validate_json(result.pop("profile_json")); return result

    def approve_profile_version(self, profile_id: str, version_number: int, actor: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            cursor = connection.cursor(); cursor.execute(f"SELECT profile_version_id FROM {self.t}.[import_profile_versions] WITH (UPDLOCK,HOLDLOCK) WHERE profile_id=? AND version_number=?", profile_id, version_number); row = cursor.fetchone()
            if row is None: raise KeyError("profile_version_not_found")
            vid = row[0]; now = _now(); cursor.execute(f"UPDATE {self.t}.[import_profile_versions] SET status='approved',approved_by=?,approved_at=? WHERE profile_version_id=? AND status IN ('draft','approved')", actor, now, vid); cursor.execute(f"UPDATE {self.t}.[import_profiles] SET active_version_id=?,updated_by=?,updated_at=? WHERE profile_id=?", vid, actor, now, profile_id); connection.commit()
        except Exception as exc: connection.rollback(); raise _stable_persistence_error(exc) from exc
        finally: connection.close()
        return self.get_profile_version(vid)

    def approve_reviewed_first_sql_profile(
        self, profile_id: str, profile_version_id: str, profile_sha256: str, actor: str,
    ) -> dict[str, Any]:
        """Approve exactly the reviewed draft for a disabled, never-active profile.

        Legacy approval remains separate. Lock version before profile, as in the
        existing approval path; no source, enablement or schedule mutation.
        """
        connection = self._connect()
        try:
            cursor = connection.cursor()
            cursor.execute(
                f"SELECT profile_version_id,profile_id,version_number,format,source_mode,"
                f"profile_json,profile_sha256,status FROM {self.t}.[import_profile_versions] "
                f"WITH (UPDLOCK,HOLDLOCK) WHERE profile_version_id=?",
                profile_version_id,
            )
            row = cursor.fetchone()
            if row is None or row[0] != profile_version_id or row[1] != profile_id:
                raise KeyError("profile_version_not_found")
            if row[6] != profile_sha256:
                raise ValueError("sql_profile_review_changed")
            if row[3] != "sql_rows" or row[4] != "authoritative_snapshot" or row[7] != "draft":
                raise ValueError("sql_profile_review_ineligible")
            try:
                document = ImportProfileDocument.model_validate_json(row[5])
            except Exception:
                raise ValueError("sql_profile_review_changed") from None
            reviewed_sql_profile_document(document, profile_sha256)
            cursor.execute(
                f"SELECT profile_id,enabled,active_version_id FROM {self.t}.[import_profiles] "
                f"WITH (UPDLOCK,HOLDLOCK) WHERE profile_id=?",
                profile_id,
            )
            profile = cursor.fetchone()
            if profile is None or profile[0] != profile_id:
                raise KeyError("profile_not_found")
            if bool(profile[1]) or profile[2] is not None:
                raise ValueError("sql_profile_review_ineligible")
            now = _now()
            cursor.execute(
                f"UPDATE {self.t}.[import_profile_versions] SET status='approved',approved_by=?,approved_at=? "
                f"WHERE profile_version_id=? AND status='draft'",
                actor, now, profile_version_id,
            )
            cursor.execute(
                f"UPDATE {self.t}.[import_profiles] SET active_version_id=?,updated_by=?,updated_at=? "
                f"WHERE profile_id=? AND enabled=0 AND active_version_id IS NULL",
                profile_version_id, actor, now, profile_id,
            )
            connection.commit()
            return {
                "profile_id": profile_id, "profile_version_id": profile_version_id,
                "version_number": int(row[2]), "profile_sha256": profile_sha256,
                "status": "approved", "active_version_id": profile_version_id,
                "enabled": False,
            }
        except Exception as exc:
            connection.rollback()
            raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()

    def enable_reviewed_sql_profile(
        self, profile_id: str, profile_version_id: str, profile_sha256: str, actor: str,
    ) -> dict[str, Any]:
        """Enable only the unchanged approved active SQL version; never enable a source."""
        connection = self._connect()
        try:
            cursor = connection.cursor()
            cursor.execute(
                f"SELECT profile_version_id,profile_id,version_number,format,source_mode,"
                f"profile_json,profile_sha256,status FROM {self.t}.[import_profile_versions] "
                f"WITH (UPDLOCK,HOLDLOCK) WHERE profile_version_id=?",
                profile_version_id,
            )
            row = cursor.fetchone()
            if row is None or row[0] != profile_version_id or row[1] != profile_id:
                raise KeyError("profile_version_not_found")
            if row[6] != profile_sha256:
                raise ValueError("sql_profile_review_changed")
            if row[3] != "sql_rows" or row[4] != "authoritative_snapshot" or row[7] != "approved":
                raise ValueError("sql_profile_review_ineligible")
            try:
                document = ImportProfileDocument.model_validate_json(row[5])
            except Exception:
                raise ValueError("sql_profile_review_changed") from None
            reviewed_sql_profile_document(document, profile_sha256)
            cursor.execute(
                f"SELECT profile_id,enabled,active_version_id FROM {self.t}.[import_profiles] "
                f"WITH (UPDLOCK,HOLDLOCK) WHERE profile_id=?",
                profile_id,
            )
            profile = cursor.fetchone()
            if profile is None or profile[0] != profile_id:
                raise KeyError("profile_not_found")
            if profile[2] != profile_version_id:
                raise ValueError("sql_profile_review_changed")
            if profile[1] != False:
                raise ValueError("sql_profile_review_ineligible")
            cursor.execute(
                f"UPDATE {self.t}.[import_profiles] SET enabled=1,updated_by=?,updated_at=? "
                f"WHERE profile_id=? AND enabled=0 AND active_version_id=?",
                actor, _now(), profile_id, profile_version_id,
            )
            connection.commit()
            return {
                "profile_id": profile_id, "profile_version_id": profile_version_id,
                "version_number": int(row[2]), "profile_sha256": profile_sha256,
                "status": "approved", "active_version_id": profile_version_id,
                "enabled": True,
            }
        except Exception as exc:
            connection.rollback()
            raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()

    def get_active_profile_version(self, profile_id: str) -> dict[str, Any]:
        profile = self.get_profile(profile_id)
        if not profile.get("enabled") or not profile.get("active_version_id"): raise ValueError("profile_invalid")
        version = self.get_profile_version(profile["active_version_id"])
        if version["status"] != "approved": raise ValueError("profile_invalid")
        return version

    def create_source(self, name: str, source_type: str, source_mode: str, source_config: dict[str, Any], import_profile_id: str, actor: str, *, enabled: bool = False, source_id: str | None = None) -> dict[str, Any]:
        kind, mode = SourceType(source_type), SourceMode(source_mode)
        config = validate_source_config(kind, source_config)
        sid, now = source_id or _id("src"), _now()
        encoded_config = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        connection = self._connect()
        replayed = False
        try:
            cursor = connection.cursor()
            if source_id is not None:
                cursor.execute(
                    f"SELECT name,source_type,source_mode,source_config_json,import_profile_id,enabled "
                    f"FROM {self.t}.[requirement_sources] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?",
                    sid,
                )
                existing = cursor.fetchone()
                if existing is not None:
                    try:
                        existing_config = json.dumps(
                            json.loads(existing[3]),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        )
                    except (TypeError, json.JSONDecodeError):
                        raise RuntimeError("persistence_error") from None
                    if (
                        existing[0] != name
                        or existing[1] != kind.value
                        or existing[2] != mode.value
                        or existing_config != encoded_config
                        or existing[4] != import_profile_id
                        or bool(existing[5]) != bool(enabled)
                    ):
                        raise RuntimeError("persistence_error")
                    replayed = True
            if not replayed:
                cursor.execute(
                    f"INSERT INTO {self.t}.[requirement_sources] VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    sid, name, kind.value, mode.value, encoded_config, import_profile_id,
                    enabled, actor, now, actor, now,
                )
            connection.commit()
        except Exception as exc:
            connection.rollback()
            raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()
        return self.get_source(sid)

    def list_sources(self) -> list[dict[str, Any]]: return [self._source(row) for row in self._query(f"SELECT * FROM {self.t}.[requirement_sources] ORDER BY created_at")]
    def _source(self, row: dict[str, Any]) -> dict[str, Any]: row["source_config"] = json.loads(row.pop("source_config_json")); return row
    def get_source(self, source_id: str) -> dict[str, Any]:
        rows = self._query(f"SELECT * FROM {self.t}.[requirement_sources] WHERE source_id=?", source_id)
        if not rows: raise KeyError("source_not_found")
        return self._source(rows[0])
    def patch_source(self, source_id: str, actor: str, **changes: Any) -> dict[str, Any]:
        current = self.get_source(source_id); allowed = {k: v for k, v in changes.items() if k in {"name", "source_mode", "enabled", "import_profile_id"}}
        if "source_config" in changes: allowed["source_config_json"] = json.dumps(validate_source_config(current["source_type"], changes["source_config"]))
        assignments = ",".join(f"{key}=?" for key in allowed) + ",updated_by=?,updated_at=?"; self._execute(f"UPDATE {self.t}.[requirement_sources] SET {assignments} WHERE source_id=?", *allowed.values(), actor, _now(), source_id); return self.get_source(source_id)

    def guarded_patch_source(
        self, source_id: str, actor: str, **changes: Any
    ) -> dict[str, Any]:
        connection = self._connect()
        try:
            cursor = connection.cursor()
            self._guard_low_level_source_mutation_locked(cursor, source_id)
            cursor.execute(
                f"SELECT source_type FROM {self.t}.[requirement_sources] "
                f"WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?",
                source_id,
            )
            current = cursor.fetchone()
            if current is None:
                raise KeyError("source_not_found")
            allowed = {
                key: value
                for key, value in changes.items()
                if key in {"name", "source_mode", "enabled", "import_profile_id"}
            }
            if "source_config" in changes:
                allowed["source_config_json"] = json.dumps(
                    validate_source_config(current[0], changes["source_config"])
                )
            assignments = ",".join(f"{key}=?" for key in allowed)
            assignments = (
                f"{assignments}," if assignments else ""
            ) + "updated_by=?,updated_at=?"
            cursor.execute(
                f"UPDATE {self.t}.[requirement_sources] SET {assignments} "
                f"WHERE source_id=?",
                *allowed.values(),
                actor,
                _now(),
                source_id,
            )
            connection.commit()
        except Exception as exc:
            connection.rollback()
            raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()
        return self.get_source(source_id)

    def _review_sql_source_enable_locked(self, cursor, source_id: str) -> dict[str, Any]:
        # Same Product ownership fence as the low-level source mutation path.
        self._guard_low_level_source_mutation_locked(cursor, source_id)
        cursor.execute(
            f"SELECT source_id,name,source_type,source_mode,source_config_json,import_profile_id,enabled "
            f"FROM {self.t}.[requirement_sources] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?",
            source_id,
        )
        source = cursor.fetchone()
        if source is None or source[0] != source_id:
            raise KeyError("source_not_found")
        if source[2] != "sql_query" or source[3] != "authoritative_snapshot" or source[6] != False:
            raise ValueError("sql_source_enable_ineligible")
        try:
            config = validate_source_config("sql_query", json.loads(source[4]))
            if any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value)
                   for value in config.values()):
                raise ValueError
            if config["connection_ref"] == self.connection_ref:
                raise ValueError
            query = self.registry.query(config["query_ref"])
            if (query.get("connection_ref") != config["connection_ref"]
                    or not isinstance(query.get("sql"), str) or not query["sql"].strip()):
                raise ValueError
            self.registry.validate_named_connection(config["connection_ref"])
        except Exception:
            raise ValueError("sql_source_registry_invalid") from None
        cursor.execute(
            f"SELECT p.profile_id,p.enabled,p.active_version_id,v.profile_version_id,v.profile_id,"
            f"v.format,v.source_mode,v.profile_json,v.profile_sha256,v.status "
            f"FROM {self.t}.[import_profiles] p WITH (UPDLOCK,HOLDLOCK) "
            f"JOIN {self.t}.[import_profile_versions] v WITH (UPDLOCK,HOLDLOCK) "
            f"ON v.profile_version_id=p.active_version_id WHERE p.profile_id=?",
            source[5],
        )
        row = cursor.fetchone()
        if (row is None or row[0] != source[5] or row[1] != True or not row[2]
                or row[2] != row[3] or row[4] != source[5] or row[5] != "sql_rows"
                or row[6] != "authoritative_snapshot" or row[9] != "approved"):
            raise ValueError("sql_source_enable_ineligible")
        try:
            document = reviewed_sql_profile_document(ImportProfileDocument.model_validate_json(row[7]), row[8])
        except Exception:
            raise ValueError("sql_source_enable_ineligible") from None
        # Restrict to first provisioning: an existing Set can have scheduled work.
        cursor.execute(
            f"SELECT requirement_set_id FROM {self.t}.[requirement_sets] "
            f"WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?", source_id,
        )
        if cursor.fetchone() is not None:
            raise ValueError("sql_source_enable_ineligible")
        review = {
            "source_id": source_id, "name": source[1], "source_type": source[2],
            "source_mode": source[3], "source_config": config,
            "import_profile_id": source[5], "profile_version_id": row[3],
            "profile_sha256": row[8], "profile": document, "enabled": False,
        }
        return {**review, "review_sha256": canonical_sha256(review)}

    def review_sql_source_enable(self, source_id: str) -> dict[str, Any]:
        """Read-only review of the current first-provisioning eligibility."""
        connection = self._connect()
        try:
            result = self._review_sql_source_enable_locked(connection.cursor(), source_id)
            return result
        except Exception as exc:
            raise _stable_persistence_error(exc) from exc
        finally:
            try:
                connection.rollback()
            finally:
                connection.close()

    def enable_reviewed_sql_source(self, source_id: str, review_sha256: str, actor: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            cursor = connection.cursor()
            review = self._review_sql_source_enable_locked(cursor, source_id)
            if review["review_sha256"] != review_sha256:
                raise ValueError("sql_source_enable_changed")
            cursor.execute(
                f"UPDATE {self.t}.[requirement_sources] SET enabled=1,updated_by=?,updated_at=? "
                f"WHERE source_id=? AND enabled=0", actor, _now(), source_id,
            )
            connection.commit()
            return {
                "source_id": source_id, "import_profile_id": review["import_profile_id"],
                "profile_version_id": review["profile_version_id"],
                "review_sha256": review_sha256, "enabled": True,
            }
        except Exception as exc:
            connection.rollback()
            raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()

    def current_versions(self, source_id: str) -> dict[str, dict[str, Any]]:
        rows = self._query(f"SELECT r.external_item_id,v.* FROM {self.t}.[requirements] r JOIN {self.t}.[requirement_versions] v ON v.requirement_id=r.requirement_id WHERE r.source_id=? AND v.version_number=(SELECT MAX(v2.version_number) FROM {self.t}.[requirement_versions] v2 WHERE v2.requirement_id=r.requirement_id)", source_id)
        return {row["external_item_id"]: row for row in rows}

    @staticmethod
    def _preallocated_import_result(
        source_id: str,
        import_run_id: str,
        snapshot_id: str | None,
        run_row: Any,
        snapshot_rows: list[Any],
        *,
        expected_profile_version_id: str | None = None,
    ) -> dict[str, Any] | None:
        if run_row is None:
            return None
        if len(snapshot_rows) > 1:
            raise RuntimeError("persistence_error")
        (
            existing_source_id,
            existing_profile_version_id,
            status,
            accepted_count,
            rejected_count,
        ) = run_row
        existing_snapshot_id = snapshot_rows[0][0] if snapshot_rows else None
        existing_snapshot_profile_id = snapshot_rows[0][1] if snapshot_rows else None
        if existing_source_id != source_id:
            raise RuntimeError("persistence_error")
        if expected_profile_version_id is not None:
            if existing_profile_version_id != expected_profile_version_id:
                raise RuntimeError("persistence_error")
            if status == "committed" and existing_snapshot_profile_id != expected_profile_version_id:
                raise RuntimeError("persistence_error")
        if status == "committed":
            if existing_snapshot_id is None:
                raise RuntimeError("persistence_error")
            if snapshot_id is not None and existing_snapshot_id != snapshot_id:
                raise RuntimeError("persistence_error")
        elif status == "failed":
            if existing_snapshot_id is not None:
                raise RuntimeError("persistence_error")
        else:
            raise RuntimeError("persistence_error")
        return {
            "import_run_id": import_run_id,
            "snapshot_id": existing_snapshot_id,
            "status": status,
            "accepted_count": int(accepted_count),
            "rejected_count": int(rejected_count),
        }

    @staticmethod
    def _expected_profile_args_valid(
        expected_profile_version_id: str | None,
        expected_profile_sha256: str | None,
    ) -> bool:
        return (expected_profile_version_id is None) == (expected_profile_sha256 is None)

    def _verify_expected_profile_record(
        self,
        cursor,
        *,
        expected_profile_version_id: str | None,
        expected_profile_sha256: str | None,
    ) -> None:
        if not self._expected_profile_args_valid(
            expected_profile_version_id, expected_profile_sha256
        ):
            raise ValueError("profile_invalid")
        if expected_profile_version_id is None:
            return
        cursor.execute(
            f"SELECT profile_sha256 FROM {self.t}.[import_profile_versions] WITH (HOLDLOCK) "
            f"WHERE profile_version_id=?",
            expected_profile_version_id,
        )
        row = cursor.fetchone()
        if row is None or row[0] != expected_profile_sha256:
            raise ValueError("profile_invalid")

    def _lock_expected_profile_for_import(
        self,
        cursor,
        *,
        source: dict[str, Any],
        version: dict[str, Any],
        expected_profile_version_id: str | None,
        expected_profile_sha256: str | None,
    ) -> None:
        if not self._expected_profile_args_valid(
            expected_profile_version_id, expected_profile_sha256
        ):
            raise ValueError("profile_invalid")
        if expected_profile_version_id is None:
            return
        if (
            version.get("profile_version_id") != expected_profile_version_id
            or version.get("profile_sha256") != expected_profile_sha256
        ):
            raise ValueError("profile_invalid")
        cursor.execute(
            f"SELECT s.import_profile_id,s.enabled,p.enabled,p.active_version_id,"
            f"v.profile_id,v.profile_sha256,v.status "
            f"FROM {self.t}.[requirement_sources] s WITH (UPDLOCK,HOLDLOCK) "
            f"JOIN {self.t}.[import_profiles] p WITH (UPDLOCK,HOLDLOCK) "
            f"ON p.profile_id=s.import_profile_id "
            f"JOIN {self.t}.[import_profile_versions] v WITH (UPDLOCK,HOLDLOCK) "
            f"ON v.profile_version_id=? "
            f"WHERE s.source_id=?",
            expected_profile_version_id,
            source["source_id"],
        )
        row = cursor.fetchone()
        if (
            row is None
            or row[0] != version.get("profile_id")
            or not bool(row[1])
            or not bool(row[2])
            or row[3] != expected_profile_version_id
            or row[4] != row[0]
            or row[5] != expected_profile_sha256
            or row[6] != "approved"
        ):
            raise ValueError("profile_invalid")

    def recover_preallocated_import_result(
        self,
        source_id: str,
        import_run_id: str,
        snapshot_id: str | None = None,
        *,
        expected_profile_version_id: str | None = None,
        expected_profile_sha256: str | None = None,
    ) -> dict[str, Any] | None:
        """Return a terminal preallocated import result without re-reading source input."""
        connection = self._connect()
        try:
            cursor = connection.cursor()
            self._verify_expected_profile_record(
                cursor,
                expected_profile_version_id=expected_profile_version_id,
                expected_profile_sha256=expected_profile_sha256,
            )
            cursor.execute(
                f"SELECT source_id,import_profile_version_id,status,accepted_count,rejected_count "
                f"FROM {self.t}.[import_runs] WHERE import_run_id=?",
                import_run_id,
            )
            run_row = cursor.fetchone()
            if run_row is None:
                return None
            cursor.execute(
                f"SELECT snapshot_id,import_profile_version_id "
                f"FROM {self.t}.[requirement_set_snapshots] WHERE import_run_id=?",
                import_run_id,
            )
            snapshot_rows = list(cursor.fetchall())
            return self._preallocated_import_result(
                source_id,
                import_run_id,
                snapshot_id,
                run_row,
                snapshot_rows,
                expected_profile_version_id=expected_profile_version_id,
            )
        except Exception as exc:
            raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()

    def guarded_commit_candidate(
        self,
        source: dict[str, Any],
        version: dict[str, Any],
        acquired: Any,
        candidate: NormalizedCandidate,
        actor: str,
    ) -> dict[str, Any]:
        return self.commit_candidate(
            source,
            version,
            acquired,
            candidate,
            actor,
            _guard_low_level=True,
        )

    def guarded_refresh_candidate(
        self, source, version, acquired, candidate, actor, *, expected_base_snapshot_id: str,
    ):
        """Only existing, enabled, non-Product authoritative SQL sources."""
        if not expected_base_snapshot_id:
            raise ValueError("sql_refresh_base_required")
        if not candidate.rows:
            raise ValueError("sql_refresh_empty")
        if candidate.has_errors or len(candidate.rows) != len(acquired.rows):
            raise ValueError("sql_refresh_invalid_rows")
        if (source.get("source_type") != SourceType.SQL_QUERY.value
                or source.get("source_mode") != SourceMode.AUTHORITATIVE_SNAPSHOT.value
                or not source.get("enabled")):
            raise ValueError("sql_refresh_source_invalid")
        return self.commit_candidate(
            source, version, acquired, candidate, actor,
            expected_base_snapshot_id=expected_base_snapshot_id,
            expected_profile_version_id=version["profile_version_id"],
            expected_profile_sha256=version["profile_sha256"],
            _guard_low_level=True, _sql_refresh=True,
        )

    def guarded_first_sql_candidate(self, source, version, acquired, candidate, actor):
        if (source.get("source_type") != SourceType.SQL_QUERY.value
                or source.get("source_mode") != SourceMode.AUTHORITATIVE_SNAPSHOT.value
                or not source.get("enabled")):
            raise ValueError("sql_refresh_source_invalid")
        if not candidate.rows:
            raise ValueError("sql_refresh_empty")
        if candidate.has_errors or len(candidate.rows) != len(acquired.rows):
            raise ValueError("sql_refresh_invalid_rows")
        return self.commit_candidate(
            source, version, acquired, candidate, actor,
            expected_profile_version_id=version["profile_version_id"],
            expected_profile_sha256=version["profile_sha256"],
            _guard_low_level=True, _sql_first_import=True,
        )

    def _guard_refresh_source_locked(self, cursor, source):
        cursor.execute(
            f"SELECT source_type,source_mode,source_config_json,import_profile_id,enabled "
            f"FROM {self.t}.[requirement_sources] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?",
            source["source_id"],
        )
        row = cursor.fetchone()
        if (row is None or row[0] != SourceType.SQL_QUERY.value
                or row[1] != SourceMode.AUTHORITATIVE_SNAPSHOT.value
                or json.loads(row[2]) != source["source_config"]
                or row[3] != source["import_profile_id"] or not bool(row[4])):
            raise ValueError("sql_refresh_source_invalid")

    def _guard_refresh_membership_locked(self, cursor, prior_snapshot, candidate):
        if not prior_snapshot:
            raise ValueError("sql_refresh_base_required")
        cursor.execute(
            f"SELECT r.external_item_id FROM {self.t}.[requirement_snapshot_items] i WITH (HOLDLOCK) "
            f"JOIN {self.t}.[requirements] r WITH (HOLDLOCK) ON r.requirement_id=i.requirement_id "
            f"WHERE i.snapshot_id=?",
            prior_snapshot,
        )
        present = {row.external_item_id for row in candidate.rows}
        if any(row[0] not in present for row in cursor.fetchall()):
            raise ValueError("sql_refresh_removal_requires_review")

    # Commit deliberately re-runs comparison while holding update locks.
    def commit_candidate(
        self,
        source: dict[str, Any],
        version: dict[str, Any],
        acquired: Any,
        candidate: NormalizedCandidate,
        actor: str,
        *,
        import_run_id: str | None = None,
        snapshot_id: str | None = None,
        expected_base_snapshot_id: str | None = None,
        expected_profile_version_id: str | None = None,
        expected_profile_sha256: str | None = None,
        _guard_low_level: bool = False,
        _sql_refresh: bool = False,
        _sql_first_import: bool = False,
    ) -> dict[str, Any]:
        if _sql_first_import and (_sql_refresh or not _guard_low_level
                or not expected_profile_version_id or not expected_profile_sha256
                or not candidate.rows or candidate.has_errors or import_run_id is not None
                or expected_base_snapshot_id is not None or snapshot_id is not None):
            raise ValueError("sql_refresh_invalid_rows")
        if _sql_refresh and (not _guard_low_level or not expected_base_snapshot_id
                             or not expected_profile_version_id or not expected_profile_sha256
                             or not candidate.rows or candidate.has_errors):
            raise ValueError("sql_refresh_invalid_rows")
        if candidate.has_errors:
            if expected_base_snapshot_id is not None:
                # CAS and the failed-import audit must commit atomically. Releasing
                # the set's HOLDLOCK before recording failure makes the same
                # preallocated request race-dependent against a newer snapshot.
                connection = self._connect()
                try:
                    c = connection.cursor()
                    if _guard_low_level:
                        self._guard_low_level_source_mutation_locked(
                            c, source["source_id"]
                        )
                    if import_run_id is not None:
                        c.execute(
                            f"SELECT source_id,import_profile_version_id,status,accepted_count,rejected_count FROM {self.t}.[import_runs] WITH (UPDLOCK,HOLDLOCK) WHERE import_run_id=?",
                            import_run_id,
                        )
                        existing_run = c.fetchone()
                        if existing_run is not None:
                            self._verify_expected_profile_record(
                                c,
                                expected_profile_version_id=expected_profile_version_id,
                                expected_profile_sha256=expected_profile_sha256,
                            )
                            c.execute(
                                f"SELECT snapshot_id,import_profile_version_id FROM {self.t}.[requirement_set_snapshots] WITH (HOLDLOCK) WHERE import_run_id=?",
                                import_run_id,
                            )
                            result = self._preallocated_import_result(
                                source["source_id"], import_run_id, snapshot_id,
                                existing_run, list(c.fetchall()),
                                expected_profile_version_id=expected_profile_version_id,
                            )
                            connection.commit()
                            return result
                    self._lock_expected_profile_for_import(
                        c,
                        source=source,
                        version=version,
                        expected_profile_version_id=expected_profile_version_id,
                        expected_profile_sha256=expected_profile_sha256,
                    )
                    c.execute(
                        f"SELECT source_id FROM {self.t}.[requirement_sources] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=? AND enabled=1",
                        source["source_id"],
                    )
                    if c.fetchone() is None:
                        raise ValueError("source_disabled")
                    c.execute(
                        f"SELECT requirement_set_id,active_snapshot_id FROM {self.t}.[requirement_sets] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?",
                        source["source_id"],
                    )
                    setrow = c.fetchone()
                    prior_snapshot = setrow[1] if setrow else None
                    if prior_snapshot != expected_base_snapshot_id:
                        raise ValueError("requirement_input_conflict")
                    result = self._record_failed_import_locked(
                        c, source, version, acquired, candidate, actor,
                        import_run_id=import_run_id,
                    )
                    connection.commit()
                    return result
                except Exception as exc:
                    connection.rollback()
                    raise _stable_persistence_error(exc) from exc
                finally:
                    connection.close()
            return self.record_failed_import(
                source,
                version,
                acquired,
                candidate,
                actor,
                import_run_id=import_run_id,
                _guard_low_level=_guard_low_level,
            )
        connection = self._connect()
        now = _now()
        run_id = import_run_id or _id("run")
        committed_snapshot_id = snapshot_id or _id("snap")
        try:
            c = connection.cursor()
            if _guard_low_level:
                self._guard_low_level_source_mutation_locked(
                    c, source["source_id"]
                )
            if import_run_id is not None:
                c.execute(
                    f"SELECT source_id,import_profile_version_id,status,accepted_count,rejected_count FROM {self.t}.[import_runs] WITH (UPDLOCK,HOLDLOCK) WHERE import_run_id=?",
                    run_id,
                )
                existing_run = c.fetchone()
                if existing_run is not None:
                    self._verify_expected_profile_record(
                        c,
                        expected_profile_version_id=expected_profile_version_id,
                        expected_profile_sha256=expected_profile_sha256,
                    )
                    c.execute(
                        f"SELECT snapshot_id,import_profile_version_id FROM {self.t}.[requirement_set_snapshots] WITH (HOLDLOCK) WHERE import_run_id=?",
                        run_id,
                    )
                    result = self._preallocated_import_result(
                        source["source_id"],
                        run_id,
                        snapshot_id,
                        existing_run,
                        list(c.fetchall()),
                        expected_profile_version_id=expected_profile_version_id,
                    )
                    connection.commit()
                    return result
            self._lock_expected_profile_for_import(
                c,
                source=source,
                version=version,
                expected_profile_version_id=expected_profile_version_id,
                expected_profile_sha256=expected_profile_sha256,
            )
            c.execute(
                f"SELECT source_id FROM {self.t}.[requirement_sources] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=? AND enabled=1",
                source["source_id"],
            )
            if c.fetchone() is None:
                raise ValueError("source_disabled")
            c.execute(
                f"SELECT requirement_set_id,active_snapshot_id FROM {self.t}.[requirement_sets] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=?",
                source["source_id"],
            )
            setrow = c.fetchone()
            set_id, prior_snapshot = (setrow[0], setrow[1]) if setrow else (_id("set"), None)
            if expected_base_snapshot_id is not None and prior_snapshot != expected_base_snapshot_id:
                raise ValueError("requirement_input_conflict")
            if _sql_first_import:
                if setrow is not None:
                    raise ValueError("sql_first_import_already_exists")
                self._guard_refresh_source_locked(c, source)
            if _sql_refresh:
                self._guard_refresh_source_locked(c, source)
                self._guard_refresh_membership_locked(c, prior_snapshot, candidate)
            if not setrow:
                c.execute(
                    f"INSERT INTO {self.t}.[requirement_sets] VALUES (?,?,?,NULL,?)",
                    set_id, source["source_id"], source["name"], now,
                )
            memberships: list[tuple[str, str, int]] = []
            for order, row in enumerate(candidate.rows, 1):
                c.execute(
                    f"SELECT requirement_id FROM {self.t}.[requirements] WITH (UPDLOCK,HOLDLOCK) WHERE source_id=? AND external_item_id=?",
                    source["source_id"], row.external_item_id,
                )
                req = c.fetchone()
                rid = req[0] if req else _id("req")
                if not req:
                    c.execute(
                        f"INSERT INTO {self.t}.[requirements] VALUES (?,?,?,?)",
                        rid, source["source_id"], row.external_item_id, now,
                    )
                c.execute(
                    f"SELECT TOP 1 requirement_version_id,version_number,source_updated_at,source_payload_hash,source_row_hash FROM {self.t}.[requirement_versions] WHERE requirement_id=? ORDER BY version_number DESC",
                    rid,
                )
                old = c.fetchone()
                if old and row.source_updated_at < old[2]:
                    raise ValueError("stale_source_version")
                if old and row.source_updated_at == old[2] and row.source_payload_hash != old[3]:
                    raise ValueError("source_version_anomaly")
                if old and row.source_updated_at == old[2] and row.source_payload_hash == old[3]:
                    rvid = old[0]
                else:
                    rvid, number = _id("rv"), (int(old[1]) + 1 if old else 1)
                    c.execute(
                        f"INSERT INTO {self.t}.[requirement_versions] VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        rvid, rid, number, row.title, row.prompt_content, row.source_updated_at,
                        row.expires_at, row.source_created_by, row.source_updated_by,
                        row.source_created_at, row.source_row_hash, row.source_payload_hash,
                        row.execution_content_hash,
                        json.dumps(row.source_raw, default=str, ensure_ascii=False), now,
                    )
                memberships.append((rid, rvid, order))
            if source["source_mode"] == SourceMode.UPSERT_DELTA.value and prior_snapshot:
                c.execute(
                    f"SELECT requirement_id,requirement_version_id,source_order FROM {self.t}.[requirement_snapshot_items] WHERE snapshot_id=?",
                    prior_snapshot,
                )
                present = {item[0] for item in memberships}
                memberships.extend(
                    (r[0], r[1], r[2]) for r in c.fetchall() if r[0] not in present
                )
            c.execute(
                f"INSERT INTO {self.t}.[import_runs] VALUES (?,?,?,?,?,'staged',?,?,?,?,?,'user',?,NULL)",
                run_id, source["source_id"], version["profile_version_id"],
                acquired.source_uri_display, acquired.source_sha256,
                len(candidate.rows), len(candidate.rows), 0, now, now, actor,
            )
            for row in candidate.rows:
                c.execute(
                    f"INSERT INTO {self.t}.[import_run_rows] VALUES (?,?,?,?,?,?,?)",
                    run_id, row.source_row_number, row.external_item_id, "accepted",
                    row.source_row_hash, None, None,
                )
            c.execute(
                f"INSERT INTO {self.t}.[requirement_set_snapshots] VALUES (?,?,?,?,?,?,?)",
                committed_snapshot_id, set_id, run_id, acquired.source_sha256,
                version["profile_version_id"], now, now,
            )
            for rid, rvid, order in memberships:
                c.execute(
                    f"INSERT INTO {self.t}.[requirement_snapshot_items] VALUES (?,?,?,?)",
                    committed_snapshot_id, rid, rvid, order,
                )
            c.execute(
                f"UPDATE {self.t}.[requirement_sets] SET active_snapshot_id=? WHERE requirement_set_id=?",
                committed_snapshot_id, set_id,
            )
            c.execute(
                f"UPDATE {self.t}.[import_runs] SET status='committed',completed_at=? WHERE import_run_id=?",
                now, run_id,
            )
            connection.commit()
        except Exception as exc:
            connection.rollback()
            code = str(exc.args[0] if exc.args else exc).split(":", 1)[0]
            if code in {"stale_source_version", "source_version_anomaly"}:
                failed_row = row if "row" in locals() else (candidate.rows[0] if candidate.rows else None)
                diagnostic = RowDiagnostic(
                    source_row_number=failed_row.source_row_number if failed_row else None,
                    external_item_id=failed_row.external_item_id if failed_row else None,
                    code=code,
                    message=code,
                )
                failed_candidate = candidate.model_copy(
                    update={"diagnostics": [*candidate.diagnostics, diagnostic]}
                )
                # The mutation connection is closed by finally before the independent
                # audit transaction is opened below.
            else:
                raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()
        if "failed_candidate" in locals():
            self.record_failed_import(
                source,
                version,
                acquired,
                failed_candidate,
                actor,
                import_run_id=run_id if import_run_id is not None else None,
                _guard_low_level=_guard_low_level,
            )
            raise ValueError(code)
        return {
            "import_run_id": run_id,
            "snapshot_id": committed_snapshot_id,
            "status": "committed",
            "accepted_count": len(candidate.rows),
            "rejected_count": 0,
        }

    def _record_failed_import_locked(
        self,
        cursor,
        source: dict[str, Any],
        version: dict[str, Any],
        acquired: Any,
        candidate: NormalizedCandidate,
        actor: str,
        *,
        import_run_id: str | None = None,
    ) -> dict[str, Any]:
        """Write failure under caller's transaction, preserving existing set locks."""
        run_id, now = import_run_id or _id("run"), _now()
        observed_rows = {row.source_row_number for row in candidate.rows}
        observed_rows.update(
            item.source_row_number
            for item in candidate.diagnostics
            if item.source_row_number is not None
        )
        if import_run_id is not None:
            cursor.execute(
                f"SELECT source_id,import_profile_version_id,status,accepted_count,rejected_count FROM {self.t}.[import_runs] WITH (UPDLOCK,HOLDLOCK) WHERE import_run_id=?",
                run_id,
            )
            existing_run = cursor.fetchone()
            if existing_run is not None:
                cursor.execute(
                    f"SELECT snapshot_id,import_profile_version_id FROM {self.t}.[requirement_set_snapshots] WITH (HOLDLOCK) WHERE import_run_id=?",
                    run_id,
                )
                result = self._preallocated_import_result(
                    source["source_id"], run_id, None, existing_run, list(cursor.fetchall())
                )
                if result is None or result["status"] != "failed":
                    raise RuntimeError("persistence_error")
                return result
        cursor.execute(
            f"INSERT INTO {self.t}.[import_runs] VALUES (?,?,?,?,?,'failed',?,?,?,?,?,'user',?,?)",
            run_id, source["source_id"], version["profile_version_id"],
            acquired.source_uri_display, acquired.source_sha256,
            len(observed_rows), len(candidate.rows), len(candidate.diagnostics),
            now, now, actor,
            candidate.diagnostics[0].code if candidate.diagnostics else "import_failed",
        )
        row_hashes = {row.source_row_number: row.source_row_hash for row in candidate.rows}
        for diagnostic in candidate.diagnostics:
            cursor.execute(
                f"INSERT INTO {self.t}.[import_run_rows] VALUES (?,?,?,?,?,?,?)",
                run_id, diagnostic.source_row_number, diagnostic.external_item_id, "rejected",
                row_hashes.get(diagnostic.source_row_number), diagnostic.code,
                diagnostic.message[:500],
            )
        return {
            "import_run_id": run_id,
            "snapshot_id": None,
            "status": "failed",
            "accepted_count": len(candidate.rows),
            "rejected_count": len(candidate.diagnostics),
        }

    def record_failed_import(
        self,
        source: dict[str, Any],
        version: dict[str, Any],
        acquired: Any,
        candidate: NormalizedCandidate,
        actor: str,
        *,
        import_run_id: str | None = None,
        _guard_low_level: bool = False,
    ) -> dict[str, Any]:
        connection = self._connect()
        try:
            cursor = connection.cursor()
            if _guard_low_level:
                self._guard_low_level_source_mutation_locked(
                    cursor, source["source_id"]
                )
            result = self._record_failed_import_locked(
                cursor, source, version, acquired, candidate, actor,
                import_run_id=import_run_id,
            )
            connection.commit()
            return result
        except Exception as exc:
            connection.rollback()
            raise _stable_persistence_error(exc) from exc
        finally:
            connection.close()

    def get_import_run(self, run_id: str) -> dict[str, Any]:
        rows = self._query(f"SELECT * FROM {self.t}.[import_runs] WHERE import_run_id=?", run_id)
        if not rows: raise KeyError("import_run_not_found")
        rows[0]["rows"] = self._query(f"SELECT * FROM {self.t}.[import_run_rows] WHERE import_run_id=? ORDER BY source_row_number", run_id); return rows[0]
    def get_requirement_set_for_source(self, source_id: str) -> dict[str, Any]:
        rows = self._query(
            f"SELECT * FROM {self.t}.[requirement_sets] WHERE source_id=?",
            source_id,
        )
        if not rows:
            raise KeyError("requirement_set_not_found")
        if len(rows) != 1:
            raise RuntimeError("persistence_error")
        return rows[0]

    def list_requirement_sets(self): return self._query(f"SELECT * FROM {self.t}.[requirement_sets] ORDER BY created_at")
    def list_snapshots(self, set_id: str): return self._query(f"SELECT * FROM {self.t}.[requirement_set_snapshots] WHERE requirement_set_id=? ORDER BY created_at", set_id)
    def get_snapshot(self, snapshot_id: str):
        rows = self._query(f"SELECT * FROM {self.t}.[requirement_set_snapshots] WHERE snapshot_id=?", snapshot_id)
        if not rows: raise KeyError("snapshot_not_found")
        return rows[0]
    def list_snapshot_items(self, snapshot_id: str): return self._query(f"SELECT i.*,r.external_item_id,v.title,v.prompt_content,v.source_updated_at,v.expires_at,v.source_created_by,v.source_updated_by,v.source_created_at FROM {self.t}.[requirement_snapshot_items] i JOIN {self.t}.[requirements] r ON r.requirement_id=i.requirement_id JOIN {self.t}.[requirement_versions] v ON v.requirement_version_id=i.requirement_version_id WHERE i.snapshot_id=? ORDER BY i.source_order", snapshot_id)
