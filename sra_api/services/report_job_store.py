"""SQLite persistence for single-machine report jobs."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import re
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, TYPE_CHECKING

from .sraf_handoff_archive import HandoffArchive, validate_archive, MAX_ARCHIVE_BYTES, MAX_TOTAL_BYTES

if TYPE_CHECKING:
    from agent.report_preferences import ReportWritingPreferences


class IdempotencyConflict(Exception):
    pass


class ReportJobAdmissionFull(Exception):
    """Active Report Job admission ceiling; does not reject idempotent replays."""
    pass

REPORT_JOB_SCHEMA_VERSION = 2
ADAPTIVE_JOB_OPTION = "sraf_adaptive_intent_v1"
WRITING_JOB_OPTION = "sraf_report_writing_v1"
ADAPTIVE_OWNER_BINDING = "adaptive_owner_binding"
CHAT_DEEP_KEY_PREFIX = "sraf-auto-chat-v1:"


@dataclass(frozen=True, repr=False)
class InitialReportRef:
    """Private, immutable identity of one observed saved ordinary snapshot.

    Not an access token, proof of retention, or deep evidence authorization.
    """
    session_id: str
    turn_id: str
    snapshot_sha256: str
    # Present only on trusted new admission, never returned by reference lookup.
    _snapshot_json: bytes | None = field(default=None, repr=False, compare=False)


def _valid_initial_ref(ref, binding) -> bool:
    if (type(ref) is not InitialReportRef or type(binding) is not str
            or re.fullmatch(r"[0-9a-f]{64}", binding) is None):
        return False
    tag = sha256(("sraf-chat-owner-v1:" + binding).encode()).hexdigest()[:32]
    return (
        type(ref.session_id) is str
        and re.fullmatch("srafowui1-" + tag + r"-[0-9a-f]{64}", ref.session_id) is not None
        and type(ref.turn_id) is str
        and re.fullmatch(r"[0-9a-f]{32}", ref.turn_id) is not None
        and type(ref.snapshot_sha256) is str
        and re.fullmatch(r"[0-9a-f]{64}", ref.snapshot_sha256) is not None
    )


_PAIR_TABLE = "sraf_chat_initial_report_refs"
_PAIR_META = (
    ("job_id", "TEXT", 1, None, 1),
    ("session_id", "TEXT", 1, None, 0),
    ("turn_id", "TEXT", 1, None, 0),
    ("snapshot_sha256", "TEXT", 1, None, 0),
)


# Bounded, private archive. Do not evict older reports silently; reaching the
# logical cap leaves the reference-only association intact. SQLite overhead
# and WAL are not covered by this logical byte limit.
_INITIAL_ARCHIVE = "sraf_chat_initial_report_archive"
_INITIAL_ARCHIVE_MAX_BYTES = 8 * 1024 * 1024
_INITIAL_ARCHIVE_TOTAL_BYTES = 512 * 1024 * 1024
_ORDINARY_ARCHIVE = "sraf_ordinary_initial_archive"
_ORDINARY_ARCHIVE_MAX_ROWS = 65536
_ORDINARY_ARCHIVE_META = (
    ("report_id", "TEXT", 1, None, 1),
    ("owner_id", "TEXT", 1, None, 0),
    ("owner_binding", "TEXT", 1, None, 0),
    ("session_id", "TEXT", 1, None, 0),
    ("turn_id", "TEXT", 1, None, 0),
    ("snapshot_sha256", "TEXT", 1, None, 0),
    ("snapshot_json", "BLOB", 1, None, 0),
    ("created_at", "TEXT", 1, None, 0),
)
_ARCHIVE_META = (
    ("job_id", "TEXT", 1, None, 1),
    ("snapshot_json", "BLOB", 1, None, 0),
)


_INITIAL_TITLE_TABLE = "sraf_initial_report_titles"
_INITIAL_TITLE_META = (
    ("record_id", "TEXT", 1, None, 1),
    ("snapshot_sha256", "TEXT", 1, None, 0),
    ("display_title", "TEXT", 1, None, 0),
)


def _safe_initial_title(value):
    # Plain bounded display text only; never use as filename or HTML.
    if (type(value) is not str or not 1 <= len(value) <= 100
            or value != value.strip()
            or any(unicodedata.category(ch).startswith("C") for ch in value)
            or any(ch in value for ch in "<>\x60[]\\")
            or any(ch.isspace() and ch != " " for ch in value)):
        return None
    return value


def _initial_display_title(out):
    """Conservative literal heading, or labelled existing structured core terms.

    No question/prompt, source text, citation title, reasoning or model call.
    Only a first nonempty Markdown heading is considered, not later sections.
    """
    answer = out.get("answer")
    if type(answer) is str:
        first = answer[:1024].lstrip().split("\n", 1)[0].strip()
        match = re.fullmatch(r"#{1,2} +(.+?) *#*", first)
        if match and ("\n" in answer[:1024] or len(answer) < 1024):
            value = _safe_initial_title(match.group(1))
            if value and value not in {"報告", "分析報告", "研究報告", "摘要", "前言", "結論",
                                       "AI 代理人輸出報告", "AI 代理人回答", "情報分析報告"}:
                return value
    qm = out.get("query_meta")
    terms = qm.get("core_terms") if type(qm) is dict else None
    if terms is None:
        da = out.get("data_agent")
        runs = da.get("runs") if type(da) is dict else None
        last = runs[-1] if type(runs) is list and runs else None
        qm = last.get("query_meta") if type(last) is dict else None
        terms = qm.get("core_terms") if type(qm) is dict else None
    if type(terms) is list and 1 <= len(terms) <= 64:
        chosen = []
        for term in terms[:4]:
            if type(term) is str and len(term) <= 24 and _safe_initial_title(term):
                if term not in chosen:
                    chosen.append(term)
        if chosen:
            return _safe_initial_title("主題詞：" + "、".join(chosen))
    return None


_HANDOFF_TABLE = "sraf_chat_evidence_handoff"
_HANDOFF_META = (
    ("job_id", "TEXT", 1, None, 1),
    ("archive_sha256", "TEXT", 1, None, 0),
    ("archive_json", "BLOB", 1, None, 0),
)


def _decode_initial_snapshot(ref: InitialReportRef, raw: bytes) -> dict | None:
    if (type(raw) is not bytes or not 0 < len(raw) <= _INITIAL_ARCHIVE_MAX_BYTES
            or sha256(raw).hexdigest() != ref.snapshot_sha256):
        return None
    try:
        out = json.loads(raw.decode("utf-8"))
        if (type(out) is not dict or out.get("mode") != "SRA_REPORT"
                or out.get("session_id") != ref.session_id
                or out.get("turn_id") != ref.turn_id
                or out.get("request_id") != ref.turn_id):
            return None
        canonical = json.dumps(out, ensure_ascii=False, allow_nan=False,
                               sort_keys=True, separators=(",", ":")).encode("utf-8")
        return out if canonical == raw else None
    except (TypeError, ValueError, RecursionError, OverflowError):
        return None


@dataclass(frozen=True)
class ReportJob:
    job_id: str
    status: str
    prompt: str
    filename: str | None
    session_id: str
    model: str
    options: dict[str, Any]
    metadata: dict[str, Any]
    idempotency_key: str | None
    request_hash: str
    owner_kind: str | None = None
    owner_id: str | None = None
    turn_id: str | None = None
    docx_basename: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    updated_at: str | None = None
    phase: str = "unobserved"
    phase_updated_at: str | None = None
    failure_category: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ReportJobStore:
    def __init__(self, db_path: str | Path, busy_timeout_ms: int = 5000):
        self.db_path = Path(db_path)
        self.busy_timeout_ms = busy_timeout_ms

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db_path, timeout=self.busy_timeout_ms / 1000)
        con.row_factory = sqlite3.Row
        con.execute(f"PRAGMA busy_timeout={int(self.busy_timeout_ms)}")
        deadline = time.monotonic() + self.busy_timeout_ms / 1000
        while True:
            try:
                con.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or time.monotonic() >= deadline:
                    con.close()
                    raise
                time.sleep(0.01)
        return con

    def _migration_checkpoint(self, name: str) -> None:
        """Test seam for proving transactional rollback; production is a no-op."""

    def _migration_execute(self, con: sqlite3.Connection, operation: str, sql: str):
        """Execute one migration SQL operation (named for failure injection tests)."""
        return con.execute(sql)

    def initialize(self) -> None:
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            version = con.execute("PRAGMA user_version").fetchone()[0]
            exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='report_jobs'").fetchone()
            if not exists:
                if version != 0:
                    raise RuntimeError("Report job schema version without canonical table")
                self._create_v1(con, "report_jobs")
                self._create_owner_index(con)
                self._validate_v1(con)
                self._migrate_v1_to_v2(con)
            elif version == 0:
                self._migrate_v0(con)
                self._migrate_v1_to_v2(con)
            elif version == 1:
                self._validate_v1(con)
                self._migrate_v1_to_v2(con)
            elif version == REPORT_JOB_SCHEMA_VERSION:
                self._validate_v2(con)
            else:
                raise RuntimeError(f"Unsupported report job schema version: {version}")
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    @staticmethod
    def _create_v1(con, name):
        con.execute(f"""CREATE TABLE {name} (
              job_id TEXT PRIMARY KEY, status TEXT NOT NULL, prompt TEXT NOT NULL,
              filename TEXT, session_id TEXT NOT NULL, model TEXT NOT NULL,
              options_json TEXT NOT NULL, metadata_json TEXT NOT NULL,
              idempotency_key TEXT, request_hash TEXT NOT NULL,
              owner_kind TEXT, owner_id TEXT,
              turn_id TEXT, docx_basename TEXT, error_type TEXT, error_message TEXT,
              created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, updated_at TEXT NOT NULL)""")

    @staticmethod
    def _create_owner_index(con):
        con.execute("CREATE UNIQUE INDEX uq_report_jobs_owner_idempotency ON report_jobs(owner_kind, owner_id, idempotency_key) WHERE idempotency_key IS NOT NULL")

    def _migrate_v0(self, con):
        legacy = ["job_id","status","prompt","filename","session_id","model","options_json","metadata_json","idempotency_key","request_hash","turn_id","docx_basename","error_type","error_message","created_at","started_at","finished_at","updated_at"]
        info = list(con.execute("PRAGMA table_info(report_jobs)"))
        if [r[1] for r in info] != legacy or info[0][5] != 1:
            raise RuntimeError("Unsupported legacy report_jobs schema")
        required = {"status","prompt","session_id","model","options_json","metadata_json","request_hash","created_at","updated_at"}
        if {r[1] for r in info if r[3]} != required:
            raise RuntimeError("Unsupported legacy report_jobs constraints")
        unique = [r for r in con.execute("PRAGMA index_list(report_jobs)") if r[2]]
        if not any([x[2] for x in con.execute(f"PRAGMA index_info({r[1]})")] == ["idempotency_key"] for r in unique):
            raise RuntimeError("Unsupported legacy report_jobs uniqueness")
        count = con.execute("SELECT COUNT(*) FROM report_jobs").fetchone()[0]
        self._create_v1(con, "report_jobs_new")
        fields = ",".join(legacy)
        self._migration_execute(con, "copy", f"INSERT INTO report_jobs_new ({fields},owner_kind,owner_id) SELECT {fields},NULL,NULL FROM report_jobs")
        staged = con.execute("SELECT COUNT(*) FROM report_jobs_new").fetchone()[0]
        missing = con.execute("SELECT COUNT(*) FROM report_jobs l LEFT JOIN report_jobs_new n ON n.job_id=l.job_id WHERE n.job_id IS NULL").fetchone()[0]
        nulls = con.execute("SELECT COUNT(*) FROM report_jobs_new WHERE status IS NULL OR prompt IS NULL OR session_id IS NULL OR model IS NULL OR options_json IS NULL OR metadata_json IS NULL OR request_hash IS NULL OR created_at IS NULL OR updated_at IS NULL OR owner_kind IS NOT NULL OR owner_id IS NOT NULL").fetchone()[0]
        if staged != count or missing or nulls: raise RuntimeError("Staged report job validation failed")
        self._migration_checkpoint("staged_validation")
        self._migration_execute(con, "rename_old", "ALTER TABLE report_jobs RENAME TO report_jobs_old")
        self._migration_checkpoint("first_rename")
        self._migration_execute(con, "rename_new", "ALTER TABLE report_jobs_new RENAME TO report_jobs")
        self._migration_execute(con, "create_index", "CREATE UNIQUE INDEX uq_report_jobs_owner_idempotency ON report_jobs(owner_kind, owner_id, idempotency_key) WHERE idempotency_key IS NOT NULL")
        self._migration_checkpoint("index_creation")
        self._validate_v1(con, expected_rows=count)
        self._migration_execute(con, "drop_old", "DROP TABLE report_jobs_old")
        self._migration_execute(con, "set_version", "PRAGMA user_version=1")
        self._migration_checkpoint("user_version")
        if con.execute("PRAGMA user_version").fetchone()[0] != 1: raise RuntimeError("Schema version update failed")

    def _migrate_v1_to_v2(self, con: sqlite3.Connection) -> None:
        """Extend only a validated canonical v1 table; one outer transaction."""
        self._validate_v1(con)
        self._migration_execute(con, "v2_phase", "ALTER TABLE report_jobs ADD COLUMN phase TEXT NOT NULL DEFAULT 'unobserved'")
        self._migration_execute(con, "v2_phase_time", "ALTER TABLE report_jobs ADD COLUMN phase_updated_at TEXT")
        self._migration_execute(con, "v2_failure_category", "ALTER TABLE report_jobs ADD COLUMN failure_category TEXT")
        self._migration_execute(
            con, "v2_backfill",
            "UPDATE report_jobs SET phase=CASE status WHEN 'running' THEN 'unobserved' ELSE status END, "
            "phase_updated_at=updated_at",
        )
        self._migration_checkpoint("v2_backfill")
        self._migration_execute(con, "v2_user_version", f"PRAGMA user_version={REPORT_JOB_SCHEMA_VERSION}")
        self._validate_v2(con)
        self._migration_checkpoint("v2_validated")

    @staticmethod
    def _validate_v1(con: sqlite3.Connection, expected_rows: int | None = None, *, version: int = 1) -> None:
        expected = ["job_id","status","prompt","filename","session_id","model","options_json","metadata_json","idempotency_key","request_hash","owner_kind","owner_id","turn_id","docx_basename","error_type","error_message","created_at","started_at","finished_at","updated_at"]
        if version == 2:
            expected += ["phase", "phase_updated_at", "failure_category"]
        info = list(con.execute("PRAGMA table_info(report_jobs)"))
        required = {"status","prompt","session_id","model","options_json","metadata_json","request_hash","created_at","updated_at"}
        if version == 2:
            required.add("phase")
        indexes = list(con.execute("PRAGMA index_list(report_jobs)"))
        owner = [r for r in indexes if r[1] == "uq_report_jobs_owner_idempotency" and r[2] == 1 and r[4] == 1]
        global_unique = any([x[2] for x in con.execute(f"PRAGMA index_info({r[1]})")] == ["idempotency_key"] for r in indexes if r[2])
        owner_cols = [r[2] for r in con.execute("PRAGMA index_info(uq_report_jobs_owner_idempotency)")]
        count = con.execute("SELECT COUNT(*) FROM report_jobs").fetchone()[0]
        if ([r[1] for r in info] != expected or info[0][5] != 1 or
                {r[1] for r in info if r[3]} != required or not owner or global_unique or
                owner_cols != ["owner_kind", "owner_id", "idempotency_key"] or
                (expected_rows is not None and count != expected_rows)):
            raise RuntimeError("Canonical report job validation failed")

    @staticmethod
    def _validate_v2(con: sqlite3.Connection) -> None:
        ReportJobStore._validate_v1(con, version=2)
        if con.execute("PRAGMA user_version").fetchone()[0] != REPORT_JOB_SCHEMA_VERSION:
            raise RuntimeError("Canonical report job schema version mismatch")
        if con.execute("SELECT 1 FROM report_jobs WHERE phase NOT IN "
                       "('queued','unobserved','agent_execution','docx_export','finalizing',"
                       "'completed','failed','interrupted','cancelled') LIMIT 1").fetchone():
            raise RuntimeError("Canonical report job phase invalid")

    @staticmethod
    def _row(row: sqlite3.Row | None) -> ReportJob | None:
        if row is None:
            return None
        data = dict(row)
        data["options"] = json.loads(data.pop("options_json"))
        data["metadata"] = json.loads(data.pop("metadata_json"))
        return ReportJob(**data)

    def create(self, *, job_id: str, prompt: str, filename: str | None, session_id: str,
               model: str, options: dict, metadata: dict, idempotency_key: str | None,
               request_hash: str, owner_kind: str | None = None, owner_id: str | None = None,
               max_active_jobs: int | None = None,
               register_adaptive: bool = False,
               initial_report_ref: InitialReportRef | None = None,
               handoff_archive: HandoffArchive | None = None,
               snapshot_writing: Callable[[], ReportWritingPreferences | None] | None = None,
               ) -> tuple[ReportJob, bool]:
        if (type(register_adaptive) is not bool
                or register_adaptive != (ADAPTIVE_JOB_OPTION in options)):
            raise ValueError("invalid_adaptive_job_registration")
        if (idempotency_key and idempotency_key.startswith(CHAT_DEEP_KEY_PREFIX)
                and not register_adaptive):
            raise ValueError("reserved_chat_deep_idempotency_key")
        if register_adaptive:
            if snapshot_writing is not None:
                raise ValueError("adaptive_job_writing_preference_unsupported")
            from api.services.sraf_adaptive_job_runtime import AdaptiveJobIntent
            AdaptiveJobIntent.from_options(options, prompt)
            if (owner_kind != "user" or not owner_id or not idempotency_key):
                raise ValueError("adaptive_job_owner_unverified")
        if initial_report_ref is not None and (
            not register_adaptive or owner_kind != "user"
            or type(idempotency_key) is not str
            or re.fullmatch(re.escape(CHAT_DEEP_KEY_PREFIX) + r"[0-9a-f]{64}", idempotency_key) is None
            or set(metadata) != {ADAPTIVE_OWNER_BINDING}
            or not _valid_initial_ref(initial_report_ref, metadata.get(ADAPTIVE_OWNER_BINDING))
        ):
            raise ValueError("initial_report_ref_unverified")
        if handoff_archive is not None and (
            initial_report_ref is None or initial_report_ref._snapshot_json is None
            or not validate_archive(handoff_archive, owner=owner_id,
                binding=metadata.get(ADAPTIVE_OWNER_BINDING), key=idempotency_key,
                prompt=prompt, options=options, ref=initial_report_ref)
        ):
            raise ValueError("handoff_archive_unverified")
        if max_active_jobs is not None and (
            isinstance(max_active_jobs, bool) or not isinstance(max_active_jobs, int)
            or not 1 <= max_active_jobs <= 10000
        ):
            raise ValueError("invalid_report_job_admission_limit")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            # An idempotent replay must return the original job even when the
            # admission ceiling is full. Keep replay + admission + insert in the
            # same SQLite write transaction to prevent concurrent overbooking.
            if idempotency_key:
                existing = con.execute(
                    "SELECT * FROM report_jobs WHERE owner_kind IS ? AND owner_id IS ? AND idempotency_key=?",
                    (owner_kind, owner_id, idempotency_key),
                ).fetchone()
                if existing is not None:
                    if existing["request_hash"] != request_hash:
                        raise IdempotencyConflict("Idempotency-Key was already used for a different request")
                    if register_adaptive:
                        from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
                        NroundCheckpointStore.ensure_schema_in_transaction(con)
                        if con.execute("SELECT 1 FROM sraf_nround_checkpoints WHERE job_id=?",
                                       (existing["job_id"],)).fetchone() is None:
                            raise ValueError("adaptive_job_checkpoint_missing")
                    return self._row(existing), False
            if max_active_jobs is not None:
                active_count = con.execute(
                    "SELECT COUNT(*) FROM report_jobs WHERE status IN ('queued','running')"
                ).fetchone()[0]
                if active_count >= max_active_jobs:
                    raise ReportJobAdmissionFull("report_job_queue_full")
            # Read the bounded local profile only when inserting a new job.
            # Failed reads cannot disturb an earlier frozen idempotent replay.
            writing = snapshot_writing() if snapshot_writing is not None else None
            if writing is not None:
                options = {**options, WRITING_JOB_OPTION: writing.model_dump()}
            try:
                con.execute("INSERT INTO report_jobs (job_id,status,prompt,filename,session_id,model,options_json,metadata_json,idempotency_key,request_hash,owner_kind,owner_id,created_at,updated_at,phase,phase_updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (job_id,"queued",prompt,filename,session_id,model,json.dumps(options,sort_keys=True),json.dumps(metadata,sort_keys=True),idempotency_key,request_hash,owner_kind,owner_id,now,now,"queued",now))
            except sqlite3.IntegrityError:
                if not idempotency_key:
                    raise
                row = con.execute("SELECT * FROM report_jobs WHERE owner_kind IS ? AND owner_id IS ? AND idempotency_key=?", (owner_kind,owner_id,idempotency_key)).fetchone()
                if row is None or row["request_hash"] != request_hash:
                    raise IdempotencyConflict("Idempotency-Key was already used for a different request")
                if register_adaptive:
                    # An unexpected INSERT conflict must roll back rather than
                    # accept a row without its same-transaction sidecar.
                    raise
                return self._row(row), False
            if register_adaptive:
                from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
                NroundCheckpointStore.register_in_transaction(con, job_id)
            if initial_report_ref is not None:
                self._register_initial_report_ref(con, job_id, initial_report_ref)
                if initial_report_ref._snapshot_json is not None:
                    self._register_initial_snapshot(con, job_id, initial_report_ref)
            if handoff_archive is not None:
                self._register_handoff_archive(con, job_id, initial_report_ref, handoff_archive)
            return self.get(job_id, connection=con), True

    @staticmethod
    def _check_initial_ref_schema(con: sqlite3.Connection, *, create: bool) -> bool:
        found = con.execute(
            "SELECT type FROM sqlite_master WHERE name=?", (_PAIR_TABLE,)
        ).fetchone()
        if found is None:
            if not create:
                return False
            con.execute(f"""CREATE TABLE {_PAIR_TABLE} (
                job_id TEXT NOT NULL PRIMARY KEY,
                session_id TEXT NOT NULL,
                turn_id TEXT NOT NULL,
                snapshot_sha256 TEXT NOT NULL
            )""")
        elif found["type"] != "table":
            raise ValueError("initial_report_ref_schema_unverified")
        info = tuple(
            (r["name"], r["type"].upper(), r["notnull"], r["dflt_value"], r["pk"])
            for r in con.execute(f"PRAGMA table_info({_PAIR_TABLE})")
        )
        if info != _PAIR_META:
            raise ValueError("initial_report_ref_schema_unverified")
        return True

    @staticmethod
    def _register_initial_report_ref(con, job_id, ref):
        # Same transaction as the new Report Job and checkpoint. No UPDATE,
        # REPLACE, replay backfill, or use of the latest session turn.
        ReportJobStore._check_initial_ref_schema(con, create=True)
        con.execute(f"INSERT INTO {_PAIR_TABLE} VALUES (?,?,?,?)",
                    (job_id, ref.session_id, ref.turn_id, ref.snapshot_sha256))

    @staticmethod
    def _check_initial_archive_schema(con, *, create: bool) -> bool:
        found = con.execute("SELECT type FROM sqlite_master WHERE name=?",
                            (_INITIAL_ARCHIVE,)).fetchone()
        if found is None:
            if not create:
                return False
            con.execute(f"""CREATE TABLE {_INITIAL_ARCHIVE} (
                job_id TEXT NOT NULL PRIMARY KEY,
                snapshot_json BLOB NOT NULL
            )""")
        elif found["type"] != "table":
            raise ValueError("initial_archive_schema_unverified")
        info = tuple(
            (r["name"], r["type"].upper(), r["notnull"], r["dflt_value"], r["pk"])
            for r in con.execute(f"PRAGMA table_info({_INITIAL_ARCHIVE})")
        )
        if info != _ARCHIVE_META:
            raise ValueError("initial_archive_schema_unverified")
        return True

    @staticmethod
    def _check_ordinary_archive_schema(con, *, create):
        found = con.execute("SELECT type FROM sqlite_master WHERE name=?",
                            (_ORDINARY_ARCHIVE,)).fetchone()
        if found is None:
            if not create:
                return False
            con.execute(f"""CREATE TABLE {_ORDINARY_ARCHIVE} (
                report_id TEXT NOT NULL PRIMARY KEY,
                owner_id TEXT NOT NULL, owner_binding TEXT NOT NULL,
                session_id TEXT NOT NULL, turn_id TEXT NOT NULL,
                snapshot_sha256 TEXT NOT NULL, snapshot_json BLOB NOT NULL,
                created_at TEXT NOT NULL
            )""")
        elif found["type"] != "table":
            raise ValueError("ordinary_archive_schema_unverified")
        info = tuple((r["name"], r["type"].upper(), r["notnull"], r["dflt_value"], r["pk"])
                     for r in con.execute(f"PRAGMA table_info({_ORDINARY_ARCHIVE})"))
        if info != _ORDINARY_ARCHIVE_META:
            raise ValueError("ordinary_archive_schema_unverified")
        return True

    @staticmethod
    def _check_initial_title_schema(con, *, create):
        found = con.execute("SELECT type FROM sqlite_master WHERE name=?",
                            (_INITIAL_TITLE_TABLE,)).fetchone()
        if found is None:
            if not create:
                return False
            con.execute(f"""CREATE TABLE {_INITIAL_TITLE_TABLE} (
                record_id TEXT NOT NULL PRIMARY KEY,
                snapshot_sha256 TEXT NOT NULL,
                display_title TEXT NOT NULL
            )""")
        elif found["type"] != "table":
            raise ValueError("initial_title_schema_unverified")
        info = tuple((r["name"], r["type"].upper(), r["notnull"], r["dflt_value"], r["pk"])
                     for r in con.execute(f"PRAGMA table_info({_INITIAL_TITLE_TABLE})"))
        if info != _INITIAL_TITLE_META:
            raise ValueError("initial_title_schema_unverified")
        return True

    @staticmethod
    def _register_initial_title(con, record_id, ref, out):
        title = _initial_display_title(out)
        if title is None:
            return
        # Optional metadata must never block the already verified report
        # retention. Savepoint confines schema/insert errors to the title.
        con.execute("SAVEPOINT initial_title")
        try:
            ReportJobStore._check_initial_title_schema(con, create=True)
            con.execute(f"INSERT INTO {_INITIAL_TITLE_TABLE} VALUES (?,?,?)",
                        (record_id, ref.snapshot_sha256, title))
        except (ValueError, sqlite3.Error):
            con.execute("ROLLBACK TO initial_title")
        finally:
            con.execute("RELEASE initial_title")

    @staticmethod
    def _read_initial_title(con, record_id, digest):
        try:
            if not ReportJobStore._check_initial_title_schema(con, create=False):
                return None
            row = con.execute(
                f"SELECT display_title FROM {_INITIAL_TITLE_TABLE} "
                "WHERE record_id=? AND snapshot_sha256=? "
                "AND typeof(display_title)='text' "
                "AND length(CAST(display_title AS BLOB)) BETWEEN 1 AND 400",
                (record_id, digest)).fetchone()
            return _safe_initial_title(row["display_title"]) if row else None
        except (ValueError, TypeError, sqlite3.Error):
            return None

    @staticmethod
    def _initial_archive_bytes(con):
        total = 0
        for table, present in (
            (_INITIAL_ARCHIVE, ReportJobStore._check_initial_archive_schema(con, create=False)),
            (_ORDINARY_ARCHIVE, ReportJobStore._check_ordinary_archive_schema(con, create=False)),
        ):
            if present:
                total += con.execute(f"SELECT COALESCE(SUM(length(CAST(snapshot_json AS BLOB))),0) "
                                     f"FROM {table}").fetchone()[0]
        return total

    @staticmethod
    def _ordinary_report_id(owner_id, owner_binding, ref):
        raw = json.dumps(["sraf-ordinary-initial-v1", owner_id, owner_binding,
                          ref.session_id, ref.turn_id], ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
        return "ini_" + sha256(raw).hexdigest()

    def retain_ordinary_initial(self, *, owner_id, owner_binding, ref):
        """Private insert-only snapshot, not a Job or authorization grant.

        Caller must independently authenticate and bind the actual saved turn.
        Global logical initial archive cap is shared with paired snapshots.
        """
        if (type(owner_id) is not str or not 1 <= len(owner_id) <= 256
                or not _valid_initial_ref(ref, owner_binding)):
            raise ValueError("ordinary_initial_unverified")
        out = _decode_initial_snapshot(ref, ref._snapshot_json)
        if out is None:
            raise ValueError("ordinary_initial_unverified")
        report_id = self._ordinary_report_id(owner_id, owner_binding, ref)
        con = self._connect()
        try:
            with con:
                con.execute("BEGIN IMMEDIATE")
                self._check_ordinary_archive_schema(con, create=True)
                existing = con.execute(
                    f"SELECT owner_id,owner_binding,session_id,turn_id,snapshot_sha256,"
                    f"CASE WHEN typeof(snapshot_json)='blob' AND length(snapshot_json) BETWEEN 1 AND ? "
                    f"THEN snapshot_json ELSE NULL END AS snapshot_json FROM {_ORDINARY_ARCHIVE} "
                    "WHERE report_id=?", (_INITIAL_ARCHIVE_MAX_BYTES, report_id)).fetchone()
                if existing is not None:
                    if tuple(existing) != (owner_id, owner_binding, ref.session_id, ref.turn_id,
                                           ref.snapshot_sha256, ref._snapshot_json):
                        raise ValueError("ordinary_initial_conflict")
                    return report_id
                count = con.execute(f"SELECT COUNT(*) FROM {_ORDINARY_ARCHIVE}").fetchone()[0]
                if (count >= _ORDINARY_ARCHIVE_MAX_ROWS or
                        self._initial_archive_bytes(con) + len(ref._snapshot_json) > _INITIAL_ARCHIVE_TOTAL_BYTES):
                    return None
                con.execute(f"INSERT INTO {_ORDINARY_ARCHIVE} VALUES (?,?,?,?,?,?,?,?)",
                            (report_id, owner_id, owner_binding, ref.session_id, ref.turn_id,
                             ref.snapshot_sha256, ref._snapshot_json, datetime.now(timezone.utc).isoformat()))
                self._register_initial_title(con, report_id, ref, out)
                return report_id
        finally:
            con.close()

    def list_ordinary_initial(self, *, owner_id, owner_binding, limit=20, offset=0, include_titles=False, keyword=None):
        """Owner-bound metadata page, not verification of Word or snapshot bytes.

        No BLOB materialization, global totals, or schema creation on read.
        The trusted caller independently authenticates the owner. Invalid
        metadata fails the page instead of silently hiding an archive error.
        """
        if (type(owner_id) is not str or not 1 <= len(owner_id) <= 256
                or type(owner_binding) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", owner_binding)
                or type(limit) is not int or not 1 <= limit <= 100
                or type(offset) is not int or not 0 <= offset < _ORDINARY_ARCHIVE_MAX_ROWS):
            raise ValueError("ordinary_initial_list_invalid")
        keyword = self._history_keyword(keyword)
        con = self._connect()
        try:
            with con:
                con.execute("BEGIN")
                if not self._check_ordinary_archive_schema(con, create=False):
                    return [], False
                sql = (
                    f"SELECT report_id,session_id,turn_id,snapshot_sha256,created_at,"
                    f"typeof(snapshot_json) AS snapshot_type,length(snapshot_json) AS snapshot_size "
                    f"FROM {_ORDINARY_ARCHIVE} WHERE owner_id=? AND owner_binding=?"
                )
                args = [owner_id, owner_binding]
                if keyword is not None:
                    sql += " AND (instr(report_id,?)>0"
                    args.append(keyword)
                    title_table = False
                    if include_titles is True:
                        try:
                            title_table = self._check_initial_title_schema(con, create=False)
                        except (ValueError, sqlite3.Error):
                            pass
                    if title_table:
                        def safe_match(title):
                            value = _safe_initial_title(title)
                            return int(value is not None and keyword in value)
                        con.create_function("sraf_safe_history_title", 1, safe_match)
                        sql += (
                            f" OR EXISTS (SELECT 1 FROM {_INITIAL_TITLE_TABLE} t "
                            f"WHERE t.record_id={_ORDINARY_ARCHIVE}.report_id "
                            f"AND t.snapshot_sha256={_ORDINARY_ARCHIVE}.snapshot_sha256 "
                            "AND typeof(t.display_title)='text' "
                            "AND length(CAST(t.display_title AS BLOB)) BETWEEN 1 AND 400 "
                            "AND instr(t.display_title,?)>0 "
                            "AND sraf_safe_history_title(t.display_title)=1)"
                        )
                        args.append(keyword)
                    sql += ")"
                sql += " ORDER BY created_at DESC,report_id DESC LIMIT ? OFFSET ?"
                args.extend((limit + 1, offset))
                rows = con.execute(sql, args).fetchall()
                items = []
                for row in rows:
                    ref = InitialReportRef(row["session_id"], row["turn_id"], row["snapshot_sha256"])
                    created = row["created_at"]
                    if (not _valid_initial_ref(ref, owner_binding)
                            or self._ordinary_report_id(owner_id, owner_binding, ref) != row["report_id"]
                            or type(created) is not str or len(created) > 40
                            or datetime.fromisoformat(created).utcoffset() != timedelta(0)
                            or row["snapshot_type"] != "blob"
                            or not 1 <= row["snapshot_size"] <= _INITIAL_ARCHIVE_MAX_BYTES):
                        raise ValueError("ordinary_initial_metadata_unverified")
                    items.append({"report_id": row["report_id"], "created_at": created,
                                  "execution_mode": "ordinary",
                                  "retention": "metadata_only"})
                    if include_titles is True:
                        items[-1]["display_title"] = self._read_initial_title(
                            con, row["report_id"], ref.snapshot_sha256)
                return items[:limit], len(items) > limit
        finally:
            con.close()

    def read_ordinary_initial(self, *, report_id, owner_id, owner_binding):
        """Private exact owner/generation read; caller must authorize access."""
        if (type(report_id) is not str or not re.fullmatch(r"ini_[0-9a-f]{64}", report_id)
                or type(owner_id) is not str or not owner_id
                or type(owner_binding) is not str or not re.fullmatch(r"[0-9a-f]{64}", owner_binding)):
            return None
        con = None
        try:
            con = self._connect()
            with con:
                con.execute("BEGIN")
                if not self._check_ordinary_archive_schema(con, create=False):
                    return None
                row = con.execute(
                    f"SELECT session_id,turn_id,snapshot_sha256,snapshot_json FROM {_ORDINARY_ARCHIVE} "
                    "WHERE report_id=? AND owner_id=? AND owner_binding=? "
                    "AND typeof(snapshot_json)='blob' AND length(snapshot_json) BETWEEN 1 AND ?",
                    (report_id, owner_id, owner_binding, _INITIAL_ARCHIVE_MAX_BYTES)).fetchone()
                if row is None:
                    return None
                ref = InitialReportRef(row["session_id"], row["turn_id"], row["snapshot_sha256"])
                if (not _valid_initial_ref(ref, owner_binding) or
                        self._ordinary_report_id(owner_id, owner_binding, ref) != report_id):
                    return None
                return _decode_initial_snapshot(ref, row["snapshot_json"])
        except (ValueError, TypeError, sqlite3.Error, RecursionError, OverflowError):
            return None
        finally:
            if con is not None:
                con.close()

    @staticmethod
    def _register_initial_snapshot(con, job_id, ref):
        raw = ref._snapshot_json
        out = _decode_initial_snapshot(ref, raw)
        if out is None:
            raise ValueError("initial_archive_snapshot_unverified")
        ReportJobStore._check_initial_archive_schema(con, create=True)
        used = ReportJobStore._initial_archive_bytes(con)
        if used + len(raw) > _INITIAL_ARCHIVE_TOTAL_BYTES:
            return  # preserve reference, do not evict or claim archived
        con.execute(f"INSERT INTO {_INITIAL_ARCHIVE} VALUES (?,?)", (job_id, raw))
        ReportJobStore._register_initial_title(con, job_id, ref, out)

    @staticmethod
    def _initial_lookup_args(job_id, owner_id, owner_binding):
        return (type(job_id) is str and re.fullmatch(r"rpt_[0-9a-f]{32}", job_id) is not None
                and type(owner_id) is str and bool(owner_id)
                and type(owner_binding) is str
                and re.fullmatch(r"[0-9a-f]{64}", owner_binding) is not None)

    @staticmethod
    def _initial_ref_in_transaction(con, job_id, owner_id, owner_binding):
        if not ReportJobStore._check_initial_ref_schema(con, create=False):
            return None
        row = con.execute(
            f"SELECT p.session_id,p.turn_id,p.snapshot_sha256,j.metadata_json,"
            f"j.options_json,j.idempotency_key FROM {_PAIR_TABLE} p "
            "JOIN report_jobs j ON j.job_id=p.job_id "
            "WHERE j.job_id=? AND j.owner_kind='user' AND j.owner_id=?",
            (job_id, owner_id),
        ).fetchone()
        if row is None:
            return None
        options = json.loads(row["options_json"])
        if (json.loads(row["metadata_json"]) != {ADAPTIVE_OWNER_BINDING: owner_binding}
                or type(options) is not dict or ADAPTIVE_JOB_OPTION not in options
                or type(row["idempotency_key"]) is not str
                or re.fullmatch(re.escape(CHAT_DEEP_KEY_PREFIX) + r"[0-9a-f]{64}",
                                row["idempotency_key"]) is None):
            return None
        ref = InitialReportRef(row["session_id"], row["turn_id"], row["snapshot_sha256"])
        return ref if _valid_initial_ref(ref, owner_binding) else None

    def get_initial_report_ref(self, *, job_id: str, owner_id: str,
                               owner_binding: str) -> InitialReportRef | None:
        """Private lookup; callers must independently authenticate the owner."""
        if not self._initial_lookup_args(job_id, owner_id, owner_binding):
            return None
        con = self._connect()
        try:
            with con:
                con.execute("BEGIN")
                return self._initial_ref_in_transaction(con, job_id, owner_id, owner_binding)
        except (ValueError, TypeError, sqlite3.Error):
            return None
        finally:
            con.close()

    def _read_initial_report(self, *, job_id: str, owner_id: str,
                             owner_binding: str) -> tuple[str, dict | None]:
        """One owner-bound read snapshot; status never implies deletion cause."""
        if not self._initial_lookup_args(job_id, owner_id, owner_binding):
            return "unverified", None
        con = None
        try:
            con = self._connect()
            with con:
                con.execute("BEGIN")
                ref = self._initial_ref_in_transaction(con, job_id, owner_id, owner_binding)
                if ref is None:
                    return "no_verified_reference", None
                if not self._check_initial_archive_schema(con, create=False):
                    return "reference_only", None
                row = con.execute(
                    f"SELECT CASE WHEN typeof(snapshot_json)='blob' "
                    "AND length(snapshot_json) BETWEEN 1 AND ? "
                    f"THEN snapshot_json ELSE NULL END AS snapshot_json FROM {_INITIAL_ARCHIVE} "
                    "WHERE job_id=?", (_INITIAL_ARCHIVE_MAX_BYTES, job_id),
                ).fetchone()
                if row is None:
                    return "reference_only", None
                out = _decode_initial_snapshot(ref, row["snapshot_json"])
                return ("retained", out) if out is not None else ("unverified", None)
        except (ValueError, TypeError, sqlite3.Error, RecursionError, OverflowError):
            return "unverified", None
        finally:
            if con is not None:
                con.close()

    def get_initial_report_snapshot(self, *, job_id: str, owner_id: str,
                                    owner_binding: str) -> dict | None:
        """Only an exact owner's original archived snapshot, never a newer turn."""
        return self._read_initial_report(job_id=job_id, owner_id=owner_id,
                                         owner_binding=owner_binding)[1]

    def get_initial_report_retention(self, *, job_id: str, owner_id: str,
                                     owner_binding: str) -> str:
        """Private fixed status only; caller must authenticate current owner.

        No cause inference, global capacity, paths, raw data or permission
        grant. Missing association is not proof that an initial never existed.
        """
        return self._read_initial_report(job_id=job_id, owner_id=owner_id,
                                         owner_binding=owner_binding)[0]

    @staticmethod
    def _check_handoff_schema(con, *, create):
        found = con.execute("SELECT type FROM sqlite_master WHERE name=?", (_HANDOFF_TABLE,)).fetchone()
        if found is None:
            if not create:
                return False
            con.execute(f"""CREATE TABLE {_HANDOFF_TABLE} (
                job_id TEXT NOT NULL PRIMARY KEY,
                archive_sha256 TEXT NOT NULL,
                archive_json BLOB NOT NULL
            )""")
        elif found["type"] != "table":
            raise ValueError("handoff_schema_unverified")
        info = tuple((r["name"], r["type"].upper(), r["notnull"], r["dflt_value"], r["pk"])
                     for r in con.execute(f"PRAGMA table_info({_HANDOFF_TABLE})"))
        if info != _HANDOFF_META:
            raise ValueError("handoff_schema_unverified")
        return True

    @staticmethod
    def _register_handoff_archive(con, job_id, ref, archive):
        # An explicitly requested bundle is all-or-nothing. A missing initial
        # archive (including cap exhaustion) must roll back the new job.
        snapshot = con.execute(f"SELECT snapshot_json FROM {_INITIAL_ARCHIVE} WHERE job_id=? "
                               "AND typeof(snapshot_json)='blob' AND length(snapshot_json) BETWEEN 1 AND ?",
                               (job_id, _INITIAL_ARCHIVE_MAX_BYTES)).fetchone()
        if snapshot is None or _decode_initial_snapshot(ref, snapshot["snapshot_json"]) is None:
            raise ValueError("handoff_initial_snapshot_unavailable")
        ReportJobStore._check_handoff_schema(con, create=True)
        used = con.execute(f"SELECT COALESCE(SUM(length(archive_json)),0) FROM {_HANDOFF_TABLE}").fetchone()[0]
        if used + len(archive.raw) > MAX_TOTAL_BYTES:
            raise ValueError("handoff_archive_capacity")
        con.execute(f"INSERT INTO {_HANDOFF_TABLE} VALUES (?,?,?)",
                    (job_id, archive.digest, archive.raw))

    def _read_handoff_archive(self, *, job_id, owner_id, owner_binding):
        """Private storage verification only. NOT an authenticated Worker read.

        A future caller must independently validate live ownership, job claim,
        document versions and source/model grants before consuming bytes.
        """
        if not self._initial_lookup_args(job_id, owner_id, owner_binding):
            return None
        con = self._connect()
        try:
            with con:
                con.execute("BEGIN")
                ref = self._initial_ref_in_transaction(con, job_id, owner_id, owner_binding)
                if (ref is None or not self._check_initial_archive_schema(con, create=False)
                        or not self._check_handoff_schema(con, create=False)):
                    return None
                snapshot = con.execute(f"SELECT snapshot_json FROM {_INITIAL_ARCHIVE} WHERE job_id=? "
                                       "AND typeof(snapshot_json)='blob' AND length(snapshot_json) BETWEEN 1 AND ?",
                                       (job_id, _INITIAL_ARCHIVE_MAX_BYTES)).fetchone()
                if snapshot is None or _decode_initial_snapshot(ref, snapshot["snapshot_json"]) is None:
                    return None
                row = con.execute(
                    f"SELECT archive_sha256,archive_json FROM {_HANDOFF_TABLE} WHERE job_id=? "
                    "AND typeof(archive_json)='blob' AND length(archive_json) BETWEEN 1 AND ?",
                    (job_id, MAX_ARCHIVE_BYTES)).fetchone()
                job = self.get(job_id, connection=con)
                if row is None or job is None:
                    return None
                archive = HandoffArchive(row["archive_json"], row["archive_sha256"])
                return archive if validate_archive(
                    archive, owner=owner_id, binding=owner_binding, key=job.idempotency_key,
                    prompt=job.prompt, options=job.options, ref=ref) else None
        except (ValueError, TypeError, sqlite3.Error, OverflowError, RecursionError):
            return None
        finally:
            con.close()

    def fail_adaptive_claim(self, claimed: ReportJob, *, report_capacity: bool = False) -> bool:
        """Only fail the exact live claim, never overwrite a terminal result."""
        if type(claimed) is not ReportJob or ADAPTIVE_JOB_OPTION not in claimed.options:
            return False
        from agent.adaptive_retrieval.job_checkpoint import NroundCheckpointStore
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            if not NroundCheckpointStore._running_report_job_matches(con, claimed):
                return False
            changed = con.execute(
                "UPDATE report_jobs SET status='failed',phase='failed',"
                "error_type='AdaptiveJobExecutionError',error_message='Deep report execution failed',"
                "failure_category=?,finished_at=?,phase_updated_at=?,updated_at=? "
                "WHERE job_id=? AND status='running' AND phase='agent_execution' "
                "AND turn_id IS NULL AND docx_basename IS NULL",
                ("report_capacity" if report_capacity is True else "execution_error",
                 now, now, now, claimed.job_id),
            ).rowcount
            return changed == 1

    @staticmethod
    def _paired_history_title(con, job_id, owner_id, binding):
        try:
            ref = ReportJobStore._initial_ref_in_transaction(con, job_id, owner_id, binding)
            if ref is None or not ReportJobStore._check_initial_archive_schema(con, create=False):
                return None
            present = con.execute(
                f"SELECT 1 FROM {_INITIAL_ARCHIVE} WHERE job_id=? "
                "AND typeof(snapshot_json)='blob' AND length(snapshot_json) BETWEEN 1 AND ?",
                (job_id, _INITIAL_ARCHIVE_MAX_BYTES)).fetchone()
            if present:
                return ReportJobStore._read_initial_title(con, job_id, ref.snapshot_sha256)
        except (ValueError, TypeError, sqlite3.Error, RecursionError, OverflowError):
            pass
        return None

    @staticmethod
    def _history_keyword(value):
        if value is None:
            return None
        if (type(value) is not str or not 1 <= len(value) <= 100
                or value != value.strip()
                or any(unicodedata.category(ch).startswith("C") for ch in value)):
            raise ValueError("invalid_history_keyword")
        return value

    def list_owned_summaries(self, *, owner_kind: str, owner_id: str, limit: int = 20, offset: int = 0, status: str | None = None, deep_owner_binding: str | None = None, include_initial_titles: bool = False, keyword: str | None = None) -> list[dict[str, Any]]:
        """Read only this exact principal's Job metadata, never prompts/secrets.

        Legacy rows with NULL owner identifiers are deliberately invisible.
        No admin cross-owner enumeration and no schema mutation.
        """
        if (not isinstance(owner_kind, str) or not owner_kind
                or not isinstance(owner_id, str) or not owner_id
                or isinstance(limit, bool) or not isinstance(limit, int)
                or not 1 <= limit <= 100
                or isinstance(offset, bool) or not isinstance(offset, int)
                or not 0 <= offset <= 10000
                or status not in {None, "queued", "running", "completed", "failed", "interrupted", "cancelled"}):
            raise ValueError("invalid_report_job_list")
        # Restrict SQL fragments to fixed, reviewed literals. Status is always a bind.
        sql = (
            "SELECT job_id,status,filename,created_at,started_at,finished_at,"
            "phase,phase_updated_at,failure_category "
            "FROM report_jobs WHERE owner_kind=? AND owner_id=?"
        )
        # The binding is server-derived. Apply the fence BEFORE pagination;
        # no filtered rows, hidden job IDs or filenames may leave SQLite.
        if deep_owner_binding is not None and (
                type(deep_owner_binding) is not str
                or len(deep_owner_binding) != 64
                or any(c not in "0123456789abcdef" for c in deep_owner_binding)):
            raise ValueError("invalid_deep_owner_binding")
        sql += (
            " AND CASE WHEN NOT json_valid(options_json) THEN 0 "
            "WHEN json_type(options_json) <> 'object' THEN 0 "
            "WHEN json_type(options_json, '$.sraf_report_replay_v1') IS NOT NULL THEN "
            "owner_kind = 'user' AND json_extract(options_json, '$.sraf_report_replay_v1.owner_binding') = ? "
            "WHEN json_type(options_json, '$.sraf_adaptive_intent_v1') IS NULL THEN 1 "
            "WHEN owner_kind <> 'user' OR ? IS NULL THEN 0 "
            "WHEN NOT json_valid(metadata_json) THEN 0 "
            "ELSE json_type(metadata_json) = 'object' "
            "AND json_extract(metadata_json, '$.adaptive_owner_binding') = ? "
            "AND (SELECT COUNT(*) FROM json_each(metadata_json)) = 1 END"
        )
        arguments: list[Any] = [owner_kind, owner_id, deep_owner_binding, deep_owner_binding, deep_owner_binding]
        if status is not None:
            sql += " AND status=?"
            arguments.append(status)
        keyword = self._history_keyword(keyword)
        titles = include_initial_titles is True and owner_kind == "user" and bool(deep_owner_binding)
        con = self._connect()
        try:
            with con:
                if titles or keyword is not None:
                    con.execute("BEGIN")
                if keyword is not None:
                    # Literal substring, not LIKE wildcards or regex. Filter
                    # authorized metadata BEFORE ORDER/LIMIT/OFFSET.
                    sql += " AND (instr(job_id,?)>0 OR instr(COALESCE(filename,''),?)>0"
                    arguments.extend((keyword, keyword))
                    title_table = False
                    if titles:
                        try:
                            title_table = self._check_initial_title_schema(con, create=False)
                        except (ValueError, sqlite3.Error):
                            pass
                    if title_table:
                        # The correlated sidecar predicate narrows candidates;
                        # use the exact same ref/digest/scope validation as
                        # the projection, so a hidden title cannot match.
                        def verified_match(job_id):
                            title = self._paired_history_title(con, job_id, owner_id, deep_owner_binding)
                            return int(title is not None and keyword in title)
                        con.create_function("sraf_verified_history_title", 1, verified_match)
                        sql += (
                            f" OR EXISTS (SELECT 1 FROM {_INITIAL_TITLE_TABLE} t "
                            "WHERE t.record_id=report_jobs.job_id "
                            "AND typeof(t.display_title)='text' "
                            "AND length(CAST(t.display_title AS BLOB)) BETWEEN 1 AND 400 "
                            "AND instr(t.display_title,?)>0 "
                            "AND sraf_verified_history_title(report_jobs.job_id)=1)"
                        )
                        arguments.append(keyword)
                    sql += ")"
                sql += " ORDER BY created_at DESC,job_id DESC LIMIT ? OFFSET ?"
                arguments.extend((limit, offset))
                rows = [dict(row) for row in con.execute(sql, arguments)]
                if titles:
                    for item in rows:
                        item["display_title"] = self._paired_history_title(
                            con, item["job_id"], owner_id, deep_owner_binding)
                return rows
        finally:
            con.close()

    def get_chat_deep_replay(self, *, owner_id: str, key: str) -> ReportJob | None:
        """Internal owner-key lookup; caller must authenticate and revalidate."""
        import re
        if (type(owner_id) is not str or not owner_id.strip()
                or type(key) is not str
                or not re.fullmatch(re.escape(CHAT_DEEP_KEY_PREFIX) + r"[0-9a-f]{64}", key)):
            raise ValueError("deep_chat_replay_key_invalid")
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM report_jobs WHERE owner_kind='user' AND owner_id=? AND idempotency_key=?",
                (owner_id, key),
            ).fetchone()
            return self._row(row)

    def get(self, job_id: str, connection: sqlite3.Connection | None = None) -> ReportJob | None:
        if connection is not None:
            return self._row(connection.execute("SELECT * FROM report_jobs WHERE job_id=?", (job_id,)).fetchone())
        with self._connect() as con:
            return self._row(con.execute("SELECT * FROM report_jobs WHERE job_id=?", (job_id,)).fetchone())

    def cancel_queued(self, job_id: str, *, owner_kind: str | None, owner_id: str | None) -> bool:
        """Atomically cancel only an unclaimed Job belonging to the verified owner.

        In-flight Agent/LLM/ES calls cannot be stopped by this operation.
        """
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as con:
            return con.execute(
                "UPDATE report_jobs SET status='cancelled',phase='cancelled',"
                "phase_updated_at=?,finished_at=?,updated_at=? "
                "WHERE job_id=? AND status='queued' AND owner_kind IS ? AND owner_id IS ?",
                (now, now, now, job_id, owner_kind, owner_id),
            ).rowcount == 1

    def claim_next(self, *, allow_adaptive: bool = True,
                   _auto_deep_max_wait_seconds: int | None = None) -> ReportJob | None:
        """Claim atomically; optional private priority for fresh automatic deep work.

        Default is existing FIFO. Aged automatic work rejoins ordinary FIFO;
        this is not a completion deadline or a provider scheduling guarantee.
        """
        if (type(allow_adaptive) is not bool
                or (_auto_deep_max_wait_seconds is not None and (
                    type(_auto_deep_max_wait_seconds) is not int
                    or not 30 <= _auto_deep_max_wait_seconds <= 3600))):
            raise ValueError("invalid_adaptive_claim_policy")
        current = datetime.now(timezone.utc)
        now = current.isoformat()
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            sql = "SELECT job_id FROM report_jobs WHERE status='queued'"
            if not allow_adaptive:
                # Leave durable deep jobs and malformed options untouched.
                # Do not claim/fail/reinterpret deep jobs or block ordinary FIFO.
                sql += (" AND CASE WHEN NOT json_valid(options_json) THEN 0 "
                        "WHEN json_type(options_json) <> 'object' THEN 0 "
                        "ELSE json_type(options_json, '$.sraf_adaptive_intent_v1') IS NULL END")
            params = ()
            order = " ORDER BY created_at LIMIT 1"
            if allow_adaptive and _auto_deep_max_wait_seconds is not None:
                cutoff = (current - timedelta(seconds=_auto_deep_max_wait_seconds)).isoformat()
                # The reserved key namespace is internal admission provenance,
                # not an authorization grant. Do not infer priority from any
                # caller-supplied metadata, prompt, model or quality count.
                # Exact prefix and lowercase hex suffix avoid LIKE wildcards.
                order = (
                    " ORDER BY CASE WHEN owner_kind='user' "
                    "AND substr(idempotency_key,1,?)=? "
                    "AND length(idempotency_key)=? "
                    "AND substr(idempotency_key,?) NOT GLOB '*[^0-9a-f]*' "
                    "AND CASE WHEN NOT json_valid(options_json) THEN 0 "
                    "WHEN json_type(options_json)<>'object' THEN 0 "
                    "ELSE json_type(options_json,'$.sraf_adaptive_intent_v1')='object' END "
                    "AND julianday(created_at)>julianday(?) THEN 1 ELSE 0 END,"
                    " created_at, job_id LIMIT 1")
                params = (len(CHAT_DEEP_KEY_PREFIX), CHAT_DEEP_KEY_PREFIX,
                          len(CHAT_DEEP_KEY_PREFIX) + 64, len(CHAT_DEEP_KEY_PREFIX) + 1,
                          cutoff)
            row = con.execute(sql + order, params).fetchone()
            if not row:
                return None
            changed = con.execute("UPDATE report_jobs SET status='running',phase='agent_execution',phase_updated_at=?,started_at=?,updated_at=? WHERE job_id=? AND status='queued'", (now,now,now,row[0])).rowcount
            return self.get(row[0], connection=con) if changed == 1 else None

    def update_phase(self, job_id: str, phase: str) -> bool:
        """CAS-only stage update; never revive a terminal or queued job."""
        if phase not in ("docx_export", "finalizing"):
            raise ValueError("unsupported_report_phase")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as con:
            return con.execute(
                "UPDATE report_jobs SET phase=?,phase_updated_at=?,updated_at=? "
                "WHERE job_id=? AND status='running' AND phase IN ('agent_execution','docx_export') "
                "AND (phase='agent_execution' OR ?='finalizing')",
                (phase, now, now, job_id, phase),
            ).rowcount == 1

    def recover_running(self) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            return con.execute("UPDATE report_jobs SET status='interrupted',phase='interrupted',phase_updated_at=?,error_type='service_restart',error_message='Execution interrupted by service restart',finished_at=?,updated_at=? WHERE status='running'", (now,now,now)).rowcount

    def complete(self, job_id: str, turn_id: str, basename: str, *, report_input=None) -> None:
        self._finish(job_id, "completed", turn_id=turn_id, basename=basename, report_input=report_input)

    def fail(self, job_id: str, error_type: str, message: str, *, failure_category: str = "execution_error") -> None:
        if failure_category not in (
            "timeout", "rate_limited", "provider_unavailable", "execution_error",
            "report_capacity", "report_capacity_unverified",
            "ollama_code_output_stalled",
        ):
            raise ValueError("unsupported_report_failure_category")
        self._finish(job_id, "failed", error_type=error_type, message=message,
                     failure_category=failure_category)

    def _finish(self, job_id: str, status: str, *, turn_id=None, basename=None,
                error_type=None, message=None, failure_category=None, report_input=None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as con:
            changed = con.execute("UPDATE report_jobs SET status=?,phase=?,phase_updated_at=?,turn_id=?,docx_basename=?,error_type=?,error_message=?,failure_category=?,finished_at=?,updated_at=? WHERE job_id=? AND status='running'",
                        (status,status,now,turn_id,basename,error_type,message,failure_category,now,now,job_id)).rowcount
            if report_input is not None:
                if changed != 1:
                    raise ValueError("report_input_completion_claim_lost")
                from .report_replay import store_snapshot
                binding, raw = report_input
                store_snapshot(con, job_id, binding, raw)
