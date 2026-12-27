# api/main.py
# cd D:\shared\TopicClassification\poc-agent&& uvicorn api.main:app --host 0.0.0.0 --port 9002
# cd /mntCZJ/TopicClassification/poc-agent&& uvicorn api.main:app --host 0.0.0.0 --port 9002
# http://192.168.0.228:9002/v1
# http://192.168.0.133:9002/v1

#cd D:\shared\TopicClassification\poc-agent&&python -m api.run_api --public --ssl --port 9002
#cd /mntCZJ/TopicClassification/poc-agent&&python -m api.run_api --public --port 9002

from api.core.proctitle import init_proctitle

# 啟動時先設定 process title
init_proctitle(app_name="SRA-API")

import asyncio
import os
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from config.bootstrap import bootstrap_env

# Security singletons and router globals read environment at import time.  Load
# the project environment before importing any of them.
bootstrap_env()

from fastapi import FastAPI  # , HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from api.routers import chat, docs, export, editor, excel_to_sql, report_jobs, report_writing, service_keys
from api.routers import requirements, system_settings
from sra_api.routers import operator_e2e, requirement_schedules, requirement_tasks, nround_progress, nround_admission
from api.services.report_job_store import ReportJobStore
from api.services.report_job_worker import ReportJobWorker
from api.security.signed_urls import validate_signing_config
from api.services.auth_support import PRODUCTION_ENVS
from sra_api.middleware.product_preview_body_limit import ProductPreviewBodyLimitMiddleware
from shared.runtime_provenance import requirement_sql_registry_path
from shared.requirement_runtime import MANAGED_RUNTIME_ENV, requirement_enabled
from sra_api.startup_diagnostics import startup_phase
from api.services.sraf_deep_startup_config import load_deep_startup_config, DeepStartupConfigError
from agent.es.mapping_health import run_startup_es_mapping_check, startup_mapping_check_enabled

def _initialize_requirements(pipeline_enabled, scheduler_enabled, runtime):
    from data_ingestion.requirements.connections import SqlRegistry
    from data_ingestion.requirements.service import RequirementImportService
    from data_ingestion.requirements.store import RequirementStore
    from requirement_scheduler.service import ScheduleService
    from requirement_scheduler.store import ScheduleStore
    from sra_api.services.editor_audit import append_audit_event
    from sra_api.services.requirement_product_service import RequirementProductService

    logger = logging.getLogger("uvicorn.error")
    control_ref = os.getenv("REQUIREMENT_CONTROL_DB_CONNECTION", "requirement_control")
    requirement_schema = os.getenv("REQUIREMENT_DB_SCHEMA", "sra_requirement")
    schedule_schema = os.getenv("REQUIREMENT_SCHEDULE_DB_SCHEMA", "sra_schedule")
    try:
        registry = SqlRegistry.load_control(requirement_sql_registry_path(Path.cwd()), control_ref)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, ValueError) and str(exc).startswith("requirement_control_") else "requirement_control_unavailable"
        logger.warning("Requirement extensions unavailable: %s", reason)
        return None, None, None

    if registry.external_source_error is not None:
        logger.warning("External Requirement SQL source unavailable: %s", registry.external_source_error)
    importer = scheduler = product = None
    if pipeline_enabled:
        try:
            with startup_phase("requirement_pipeline"):
                requirement_store = RequirementStore(
                    registry, control_ref, requirement_schema,
                    # Keep the existing Product fence even when the scheduler fails to start.
                    schedule_schema=schedule_schema if scheduler_enabled else None,
                )
                requirement_store.initialize()
                importer = RequirementImportService(requirement_store, registry)
        except Exception:
            logger.warning("Requirement pipeline unavailable: requirement_control_initialization_failed")

    if scheduler_enabled and runtime != "blocked" and (not pipeline_enabled or importer is not None):
        try:
            with startup_phase("schedule_pipeline"):
                schedule_store = ScheduleStore(
                    registry, control_ref, schedule_schema, requirement_schema, audit_sink=append_audit_event,
                )
                schedule_store.initialize()
                scheduler = ScheduleService(schedule_store)
                if importer is not None:
                    product = RequirementProductService(requirement_import_service=importer, schedule_store=schedule_store)
        except Exception:
            logger.warning("Requirement scheduler unavailable: requirement_control_initialization_failed")
            scheduler = None
    return importer, scheduler, product


async def _start_requirements(app, pipeline_enabled, scheduler_enabled, runtime):
    try:
        importer, scheduler, product = await asyncio.to_thread(
            _initialize_requirements, pipeline_enabled, scheduler_enabled, runtime,
        )
    except Exception:
        logging.getLogger("uvicorn.error").warning("Requirement extensions unavailable: startup failed")
        importer = scheduler = product = None
    app.state.requirement_import_service = importer
    app.state.requirement_schedule_service = scheduler
    app.state.requirement_product_service = product
    if runtime and runtime != "blocked":
        try:
            (Path(runtime) / ("api.ready" if scheduler is not None else "api.failed")).touch(exist_ok=False)
        except OSError:
            logging.getLogger("uvicorn.error").warning("Requirement scheduler unavailable: startup status publication failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    previous = getattr(app.state, "report_job_worker", None)
    previous_thread = getattr(previous, "thread", None)
    if previous_thread is not None and previous_thread.is_alive():
        raise RuntimeError("report_worker_previous_lifespan_active")
    app.state.deep_scope_policy = None
    app.state.deep_chat_auto_base_url = None
    app.state.handoff_listener_status = "DISABLED"
    app.state.handoff_listener_runtime = None
    env_snapshot = dict(os.environ)
    # Explicit operator choice only; never silently downgrade security.
    failure_policy = env_snapshot.get("SRAF_DEEP_STARTUP_FAILURE_POLICY", "fail_startup")
    if failure_policy not in ("fail_startup", "ordinary_only"):
        raise RuntimeError("deep_startup_failure_policy_invalid")
    app.state.deep_startup_status = "DISABLED"
    deep_config = None
    try:
        with startup_phase("deep_report_config"):
            deep_config = load_deep_startup_config(env_snapshot)
    except DeepStartupConfigError:
        if failure_policy != "ordinary_only":
            raise
        app.state.deep_startup_status = "DEGRADED_CONFIG"
        logging.getLogger("uvicorn.error").warning("SRAF deep runtime disabled: configuration invalid; ordinary-only startup")
    with startup_phase("signing_config"):
        validate_signing_config()
    # The API process owns ReportJobWorker and therefore owns/fixes the E2E
    # external plan before any Report Job can be claimed. The operator harness
    # merely asserts this evidence through the authenticated endpoint.
    with startup_phase("external_plan"):
        from agent.external_capabilities import parse_mode
        # Normal service startup validates configuration but does not run
        # expensive LLM/ES acceptance probes or seed the E2E fixture index.
        # An authenticated operator runtime-evidence request prepares the plan.
        parse_mode(os.getenv("REQUIREMENT_E2E_EXTERNAL_MODE"))
    app.state.requirement_import_service = None
    app.state.requirement_schedule_service = None
    app.state.requirement_product_service = None
    pipeline_enabled = requirement_enabled(env_snapshot, "REQUIREMENT_PIPELINE_ENABLED")
    scheduler_enabled = requirement_enabled(env_snapshot, "REQUIREMENT_SCHEDULER_ENABLED")
    app.state.requirement_pipeline_enabled = pipeline_enabled
    app.state.requirement_scheduler_enabled = scheduler_enabled
    runtime = env_snapshot.get(MANAGED_RUNTIME_ENV, "")
    app.state.requirement_scheduler_runtime = runtime
    requirement_startup = None
    composition = None
    worker = None
    handoff = None
    try:
        if deep_config is not None:
            from api.services.sraf_deep_runtime_composition import compose_deep_runtime, DeepAdaptiveCompositionError
            from api.services.sraf_deep_es_connection import DeepESConfigError
            try:
                with startup_phase("deep_report_runtime"):
                    composition = compose_deep_runtime(
                        deep_config, env_snapshot, project_root=Path(__file__).resolve().parents[1])
            except DeepESConfigError:
                if failure_policy != "ordinary_only":
                    raise
                app.state.deep_startup_status = "DEGRADED_ES_CONFIG"
                logging.getLogger("uvicorn.error").warning("SRAF deep runtime disabled: ES setup invalid; ordinary-only startup")
            except DeepAdaptiveCompositionError:
                if failure_policy != "ordinary_only":
                    raise
                app.state.deep_startup_status = "DEGRADED_ADAPTIVE_CONFIG"
                logging.getLogger("uvicorn.error").warning("SRAF deep runtime disabled: adaptive setup invalid; ordinary-only startup")
        with startup_phase("report_job_store"):
            store = ReportJobStore(os.getenv("REPORT_JOBS_DB_PATH", ".api_jobs/jobs.sqlite3"), int(os.getenv("REPORT_JOBS_SQLITE_BUSY_TIMEOUT_MS", "5000")))
            reports_root = Path(os.getenv("REPORT_JOBS_REPORTS_ROOT", ".api_jobs/reports"))
            store.initialize()
            store.recover_running()
        with startup_phase("report_job_worker_start"):
            if composition is None:
                worker = (ReportJobWorker(store, reports_root, hold_adaptive_queue=True)
                          if failure_policy == "ordinary_only" else ReportJobWorker(store, reports_root))
            else:
                def release_deep_runtime():
                    app.state.deep_scope_policy = None
                    app.state.deep_chat_auto_base_url = None
                    composition.close()
                worker = ReportJobWorker(store, reports_root,
                                         adaptive_runtime=composition.runtime,
                                         on_exit=release_deep_runtime)
            app.state.report_job_store = store
            app.state.report_jobs_reports_root = reports_root
            app.state.report_job_worker = worker
            app.state.deep_scope_policy = composition.policy if composition is not None else None
            app.state.deep_chat_auto_base_url = deep_config.chat_auto_base_url if composition is not None else None
            worker.start()
            if composition is not None:
                app.state.deep_startup_status = "CONFIGURED"
        if startup_mapping_check_enabled(
            env_snapshot,
            default=bool(getattr(app.state, "default_es_startup_mapping_check", False)),
        ):
            with startup_phase("es_mapping_check"):
                await asyncio.to_thread(run_startup_es_mapping_check, environ=env_snapshot)
        if env_snapshot.get("SRAF_HANDOFF_ENABLED", "0") != "0":
            from api.security.sraf_handoff_lifecycle import start_optional_handoff
            handoff = await start_optional_handoff(
                app, env_snapshot, project_root=Path(__file__).resolve().parents[1])
        if pipeline_enabled or (scheduler_enabled and runtime != "blocked"):
            requirement_startup = asyncio.create_task(
                _start_requirements(app, pipeline_enabled, scheduler_enabled, runtime)
            )
        yield
    finally:
        if requirement_startup is not None:
            requirement_startup.cancel()
            try:
                await requirement_startup
            except asyncio.CancelledError:
                pass
        if handoff is not None:
            await handoff.stop()
        app.state.deep_scope_policy = None
        app.state.deep_chat_auto_base_url = None
        try:
            if worker is not None:
                worker.stop()
        finally:
            # A bounded stop may leave an executing Worker alive. Its own
            # finally block closes ES only when it actually exits.
            thread = getattr(worker, "thread", None)
            if composition is not None and (thread is None or not thread.is_alive()):
                composition.close()

app = FastAPI(
    title="SRA-Structured Retrieval Agent (OpenAI-compatible)",
    version="1.0.0",
    lifespan=lifespan,
    redoc_url=None,
)

# Registered first so CORS wraps the limiter's early 413 ASGI response.
# The limiter still executes before multipart form parsing and disk spooling.
app.add_middleware(ProductPreviewBodyLimitMiddleware)

cors_origins = [origin.strip() for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if origin.strip()]
wildcard = not cors_origins and (os.getenv("APP_ENV") or "").lower() not in PRODUCTION_ENVS
app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or (["*"] if wildcard else []),
        allow_credentials=not wildcard,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-OpenWebUI-Chat-Id", "X-Conversation-Id", "X-Session-Id", "X-SRAF-OpenWebUI-Chat-Id"],
    )



@app.get("/", include_in_schema=False)
def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/editor")


app.include_router(chat.router)
app.include_router(docs.router)
app.include_router(export.router)
app.include_router(report_jobs.router)
app.include_router(report_writing.router)
app.include_router(system_settings.router)
app.include_router(nround_progress.router)
app.include_router(nround_admission.router)
app.include_router(service_keys.router)
app.include_router(editor.router)
app.include_router(excel_to_sql.router)
app.include_router(requirements.router)
app.include_router(requirement_schedules.router)
app.include_router(operator_e2e.router)
app.include_router(requirement_tasks.router)
