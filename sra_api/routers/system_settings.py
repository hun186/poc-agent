"""Local, operator-only observations of existing SRAF settings."""
from dataclasses import dataclass
import math
import os
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent.arc_config_doctor import configuration_report
from agent.es import date_refill, query_terms
from agent.es.es_client import DEFAULT_ES_TIMEOUT, es_request_timeout
from agent.refiners.query_refiner import REFINER_REPORT_ENABLED
from agent.report_config import (
    DEFAULT_REPORT_TIMEOUT, REPORT_LLM_TIMEOUT, REPORT_MODEL_SOURCE_KEY, REPORT_TIMEOUT_SOURCE_KEY,
)
from agent.tools_es.common import es_tools_debug_enabled, normalize_size
from api.routers.editor_dependencies import require_superuser, static_path
from api.routers.report_jobs import _max_active_jobs
from api.services.sessions import SESSION_MAX_TURNS
from api.services.auth_support import AuthUser
from api.services.report_evidence_settings import evidence_processes, evidence_settings_state
from config.bootstrap import dotenv_startup
from config.report_evidence_file import EvidenceFileConflict, EvidenceFileUnavailable, save_evidence_file
from config.report_evidence import (
    A9_REPLAY_EVIDENCE_LIMIT, DEEP_REPORT_SHARED_EVIDENCE, REPORT_EVIDENCE_DEFAULTS,
    legacy_deep_report_evidence_limit, report_evidence_limit, shared_deep_report_evidence,
)

router = APIRouter(tags=["system settings"])
PRIVATE_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
API_SETTINGS_LOAD = "程序環境 → .env.local → .env.<APP_ENV> → .env → 程式預設"
RESTART = "變更環境設定後須重新啟動相應程序。"
NEXT_REPORT = "每次報告讀取程序環境。" + RESTART

BASIC = "基本設定"
ADVANCED = "檢索與報告進階設定"
DEPLOYMENT = "部署與服務連線"
DIAGNOSTICS = "開發及診斷設定"
COMPATIBILITY = "舊版相容設定"
SETTINGS_GROUPS = (BASIC, ADVANCED, DEPLOYMENT, DIAGNOSTICS, COMPATIBILITY)

REPORT_LABELS = {
    "REPORT_MAX_EVIDENCE_SNIPS": ("選入報告模型的片段上限", "適用於一般報告。多輪深度報告試行共用此目標時，實際段數仍受模型與內容預算限制。"),
    "REPORT_MAX_EVIDENCE_SNIPS_FRONTEND": ("介面保留片段的設定值", "程式會提升至至少等於選取上限。此值不等於送入模型的片段或 Word 引用筆數。"),
    "REPORT_EV_NOTE_CHAR_LIMIT": ("每段內容字元上限", "0 或負值不套用此層裁切，裁切時會加省略號。"),
    "REPORT_EV_TITLE_CHAR_LIMIT": ("每段標題字元上限", "0 或負值不套用此層裁切，標題仍可能被欄位篩選略去。"),
    "REPORT_EV_NOTE_TOTAL_BUDGET": ("所有片段內容的總字元預算", "在單段裁切後套用，額度用盡以省略號替代。不是模型 Token 數。"),
}


@dataclass(frozen=True)
class Setting:
    category: str
    name: str
    label: str
    default: int | float | str | bool
    reader: Callable[[Request], int | float | str | bool | None]
    purpose: str
    limits: str
    timing: str
    consumer: str
    group: str = ADVANCED
    kind: str = "runtime"


def _option(request: Request, feature: str) -> str:
    if not getattr(request.app.state, f"requirement_{feature}_enabled", False):
        return "停用"
    service = "requirement_import_service" if feature == "pipeline" else "requirement_schedule_service"
    return "已初始化" if getattr(request.app.state, service, None) is not None else "目前未就緒"


SETTINGS = (
    Setting("系統", "SESSION_MAX_TURNS", "伺服器保留的對話訊息數", 20, lambda _: SESSION_MAX_TURNS,
            "限制 API 每段對話保留的訊息筆數。代理人的檔案式對話記錄另有預設。",
            "整數（筆）", RESTART, "sra_api/services/sessions.py", BASIC),
    Setting("系統", "SRAF_TRUSTED_LAN_HTTP", "可信區網 HTTP", False,
            lambda _: os.getenv("SRAF_TRUSTED_LAN_HTTP", "").strip().lower() == "true",
            "影響頁面的登入提示。登入與授權仍由既有機制處理。",
            "僅 true 啟用", "每次提供登入腳本時讀取。" + RESTART, "sra_api/routers/editor.py", DEPLOYMENT),
    Setting("檢索", "ES_MAX_SIZE", "一般查詢筆數上限", 10000, lambda _: normalize_size(None),
            "限制工具要求的筆數。精確日期分頁另有掃描上限，實際結果也受 ES 約束。",
            "整數，工具回傳的請求值下限 1", "每次一般查詢讀取。" + RESTART, "agent/tools_es/common.py"),
    Setting("檢索", "MAX_DATE_CANDIDATES", "日期篩選候選上限", date_refill.MAX_DATE_CANDIDATES,
            lambda _: date_refill.MAX_DATE_CANDIDATES, "達上限時可能回報搜尋不完整。",
            "程式固定安全上限", "程式常數", "agent/es/date_refill.py", kind="constant"),
    Setting("檢索", "MAX_PAGE_SIZE", "日期分頁每頁上限", date_refill.MAX_PAGE_SIZE,
            lambda _: date_refill.MAX_PAGE_SIZE, "每頁大小仍受此次查詢與候選掃描預算限制。",
            "程式固定安全上限", "程式常數", "agent/es/date_refill.py", kind="constant"),
    Setting("檢索", "KEYWORD_EXTRACTION_MAX_CHARS", "關鍵詞模型輸入字元上限", 6000,
            lambda _: query_terms.KEYWORD_EXTRACTION_MAX_CHARS, "過長的關鍵詞抽取輸入會裁切。",
            "整數，最低 512", RESTART, "agent/es/query_terms.py"),
    Setting("檢索", "QUERY_REFINER_REPORT_ENABLED", "報告問句精煉", False,
            lambda _: REFINER_REPORT_ENABLED, "僅改寫檢索用問句，保留使用者原問句。",
            "僅 1 啟用", RESTART, "agent/refiners/query_refiner.py"),
    Setting("證據處理", "SRAF_EVIDENCE_RESCUE", "低筆數證據補救", False,
            lambda _: os.getenv("SRAF_EVIDENCE_RESCUE") == "1",
            "符合既有低筆數與證據條件時補救。來源補取另受專用預算及開關限制。",
            "僅 1 啟用", NEXT_REPORT, "agent/es/evidence_core/builder.py"),
    Setting("證據處理", "SRAF_REPORT_DIVERSE_EVIDENCE", "優先涵蓋不同來源", False,
            lambda _: os.getenv("SRAF_REPORT_DIVERSE_EVIDENCE") == "1",
            "在證據強度優先的前提下選取多個來源。仍受模型片段與字元上限。",
            "僅 1 啟用", NEXT_REPORT, "agent/report_agent.py"),
    Setting("報告生成", "REPORT_MODEL_ID", "一般報告模型來源", "程式預設",
            lambda _: {"REPORT_MODEL_ID": "報告專用模型", "MODEL_ID": "繼承主模型"}.get(
                REPORT_MODEL_SOURCE_KEY, "程式預設"),
            "顯示設定層，模型名稱與端點留在部署端。",
            "專用 → 主模型 → 程式預設", RESTART, "agent/report_config.py", DEPLOYMENT),
    Setting("報告生成", "SRAF_DEEP_REPORT_ENABLED", "深度報告", "停用",
            lambda request: {"CONFIGURED": "已設定", "DISABLED": "停用"}.get(
                getattr(request.app.state, "deep_startup_status", None), "未就緒"),
            "獨立的模型、授權與執行預算，仍需滿足深度任務的接受條件。",
            "僅 1 啟用", RESTART, "sra_api/services/sraf_deep_startup_config.py", kind="mode"),
    Setting("進階設定", DEEP_REPORT_SHARED_EVIDENCE, "多輪深度報告共用證據上限（試行）", False,
            lambda _: shared_deep_report_evidence(os.environ),
            "多輪深度報告以一般報告的段數為目標，並核對本地模型輸入預算。此項為 API 程序設定。",
            "僅 1 啟用。A9 離線重播與實際模型段數各自計算。", RESTART,
            "sra_api/services/sraf_deep_runtime_composition.py", DIAGNOSTICS, "mode"),
    Setting("模型與資源", "ES_TIMEOUT", "ES 搜尋請求等待時間（秒）", DEFAULT_ES_TIMEOUT, lambda _: es_request_timeout(),
            "由 ES 用戶端套用。不能用來推算整輪檢索總時間。",
            "整數，ES 用戶端另有傳輸限制", "一般安全搜尋逐次讀取，ES 用戶端初始化也會讀取。" + RESTART, "agent/es/es_client.py", DEPLOYMENT),
    Setting("模型與資源", "REPORT_LLM_TIMEOUT", "一般報告模型等待時間（秒）", DEFAULT_REPORT_TIMEOUT,
            lambda _: REPORT_LLM_TIMEOUT, "用於一般報告的模型請求。既有部署可沿用舊設定名稱。",
            "正數。舊變數為相容回退", RESTART, "agent/report_config.py"),
    Setting("模型與資源", "REPORT_JOBS_MAX_ACTIVE", "待執行與執行中任務上限", 0,
            lambda _: _max_active_jobs() or 0, "0 表示不設定此項上限。已受理的相同請求可照常重試。",
            "0–10000，整數", "每次一般任務接受時讀取。" + RESTART, "sra_api/routers/report_jobs.py", BASIC),
    Setting("自動排程", "REQUIREMENT_SCHEDULER_ENABLED", "要項自動排程", "停用",
            lambda request: _option(request, "scheduler"),
            "顯示 API 啟動狀態。派工還需 Worker、資料與既有啟用程序。",
            "1、true、yes、on 啟用", RESTART, "sra_api/main.py / run_sra_api.sh", DEPLOYMENT, "mode"),
    Setting("選用 SQL 功能", "REQUIREMENT_PIPELINE_ENABLED", "外部要項來源與快照", "停用",
            lambda request: _option(request, "pipeline"),
            "顯示控制儲存的 API 初始化狀態。外部來源仍需獨立 SELECT 權限。",
            "1、true、yes、on 啟用", RESTART, "sra_api/main.py / data_ingestion/requirements", DEPLOYMENT, "mode"),
    Setting("自動排程", "REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL", "排程工作輪詢間隔（秒）", 2,
            lambda _: None, "排程程序啟動時讀取，生效值須從該程序確認。",
            "0.1–300 秒", RESTART, "requirement_scheduler/schedule_worker.py", DEPLOYMENT, "separate_process"),
    Setting("自動排程", "REQUIREMENT_HANDOFF_POLL_INTERVAL", "報告派工輪詢間隔（秒）", 2,
            lambda _: None, "派工程序啟動時讀取，生效值須從該程序確認。",
            "正數（秒），受派工設定檢查", RESTART, "requirement_scheduler/cli.py", DEPLOYMENT, "separate_process"),
    Setting("進階設定", "ES_TOOLS_DEBUG", "搜尋工具診斷記錄", False,
            lambda _: es_tools_debug_enabled(),
            "記錄查詢流程的診斷資訊。適合排查搜尋問題，平時維持關閉。",
            "僅 1 啟用", "搜尋工具逐次讀取。" + RESTART, "agent/tools_es/common.py", DIAGNOSTICS),
    Setting("舊版相容設定", "REPORT_TIMEOUT", "舊版報告模型等待時間", "使用現行預設",
            lambda _: "目前採用舊名稱" if REPORT_TIMEOUT_SOURCE_KEY == "REPORT_TIMEOUT" else "目前未採用",
            "有效的現行設定優先；現行值缺少、空白或無法解析時沿用原有回退規則。",
            "秒。原有解析規則保持相容", RESTART, "agent/report_config.py", COMPATIBILITY, "alias"),
)


def _row(category, name, label, default, read, purpose, limits, timing, consumer,
         *, group=ADVANCED, kind="runtime"):
    try:
        value = read()
        if type(value) is float and not math.isfinite(value):
            raise ValueError("non_finite")
        if type(value) is int and abs(value) > 2**53 - 1:
            raise ValueError("browser_integer_range")
    except (ValueError, RuntimeError, OverflowError):
        state, value = "invalid", None
    else:
        state = "unknown" if value is None else "ok"
    return {"category": category, "group": group, "kind": kind, "name": name, "label": label, "default": default, "value": value,
            "state": state, "purpose": purpose, "limits": limits, "timing": timing, "consumer": consumer}


def _report_rows():
    rows = []
    for name, (label, purpose) in REPORT_LABELS.items():
        rows.append(_row("證據處理", name, label, REPORT_EVIDENCE_DEFAULTS[name],
                         lambda: report_evidence_limit(name), purpose,
                         "程序讀取整數。預覽另採保守範圍。", NEXT_REPORT, "agent/report_agent.py",
                         group=BASIC, kind="editable"))
    return rows


def _report_counts(values):
    ordinary = values.get("REPORT_MAX_EVIDENCE_SNIPS")
    frontend = values.get("REPORT_MAX_EVIDENCE_SNIPS_FRONTEND")
    valid = type(ordinary) is int and ordinary > 0
    shared = shared_deep_report_evidence(os.environ)
    return {
        "ordinary": ordinary if valid else None,
        "deep": (ordinary if shared else legacy_deep_report_evidence_limit(ordinary)) if valid else None,
        "restricted": min(A9_REPLAY_EVIDENCE_LIMIT, ordinary) if valid else None,
        "frontend": max(frontend, ordinary)
        if type(frontend) is int and valid else None,
    }


@router.get("/system-settings", include_in_schema=False)
def system_settings_page() -> FileResponse:
    return FileResponse(static_path("system_settings.html"), media_type="text/html", headers={
        **PRIVATE_HEADERS, "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'",
    })


@router.get("/v1/system-settings")
def system_settings(request: Request, response: Response, user: AuthUser = Depends(require_superuser)):
    response.headers.update(PRIVATE_HEADERS)
    rows = _report_rows()
    current = {row["name"]: row["value"] for row in rows}
    counts = _report_counts(current)
    evidence = evidence_settings_state(current, allow_edit=not user.mock_preview)
    rows.extend(_row(s.category, s.name, s.label, s.default, lambda: s.reader(request),
                     s.purpose, s.limits, s.timing, s.consumer, group=s.group, kind=s.kind) for s in SETTINGS)
    arc = configuration_report()
    rows.append(_row("進階設定", "SRAF_ARC_MODE", "ARC 模式", "legacy", lambda: arc["mode"],
                     "觀察模式仍受各搜尋路徑的證據、預算與授權條件限制。",
                     "off、shadow；未設定沿用各開關", "呼叫路徑判定。" + RESTART, "agent/arc_mode.py",
                     group=DIAGNOSTICS, kind="mode"))
    startup = dotenv_startup()
    sources = startup[1] if startup else {}
    for row in rows:
        if row["name"] == "REPORT_LLM_TIMEOUT":
            row["active_key"] = REPORT_TIMEOUT_SOURCE_KEY
            row["source"] = (sources.get(REPORT_TIMEOUT_SOURCE_KEY, "unknown")
                             if REPORT_TIMEOUT_SOURCE_KEY else "default")
        elif row["name"] == "REPORT_MODEL_ID":
            row["active_key"] = REPORT_MODEL_SOURCE_KEY
            row["source"] = (sources.get(REPORT_MODEL_SOURCE_KEY, "unknown")
                             if REPORT_MODEL_SOURCE_KEY else "default")
    return {"settings": rows, "groups": SETTINGS_GROUPS, "report_counts": counts, "source_order": API_SETTINGS_LOAD,
            "report_evidence": evidence,
            "processes": evidence_processes(request.app.state, current, evidence["consistency"]),
            "arc": {"status": arc["status"], "features": arc["features"],
                    "group_frequency_budget": arc["group_frequency_budget"]}}


RowCount = Annotated[int, Field(strict=True, ge=1, le=10000)]
TextCap = Annotated[int, Field(strict=True, ge=0, le=1_000_000)]


class EvidencePlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    REPORT_MAX_EVIDENCE_SNIPS: RowCount | None = None
    REPORT_MAX_EVIDENCE_SNIPS_FRONTEND: RowCount | None = None
    REPORT_EV_NOTE_CHAR_LIMIT: TextCap | None = None
    REPORT_EV_TITLE_CHAR_LIMIT: TextCap | None = None
    REPORT_EV_NOTE_TOTAL_BUDGET: TextCap | None = None

    @model_validator(mode="after")
    def require_integer_for_each_submitted_key(self):
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("report_evidence_value_required")
        return self


class EvidenceWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: str = Field(pattern=r"^(missing|[a-f0-9]{64})$")
    settings: EvidencePlan


@router.post("/v1/system-settings/report-evidence/preview", dependencies=[Depends(require_superuser)])
def evidence_preview(plan: EvidencePlan, response: Response):
    response.headers.update(PRIVATE_HEADERS)
    updates = plan.model_dump(exclude_unset=True)
    current = {row["name"]: row["value"] for row in _report_rows()}
    state = evidence_settings_state(current, allow_edit=False)
    baseline = {name: current[name] if row["saved_state"] == "unset" else row["saved"]
                for name, row in state["fields"].items()}
    if state["revision"] is None:
        baseline = current
    proposed = baseline | updates
    effective_after_restart = {
        name: current[name] if row["source"] == "environment" else proposed[name]
        for name, row in state["fields"].items()
    }
    counts = _report_counts(effective_after_restart)
    return {
        "report_counts": counts,
        "changes": {name: {"from": baseline[name], "to": value} for name, value in updates.items()
                    if baseline[name] != value},
        "overridden": [name for name in updates if state["fields"][name]["source"] == "environment"],
        "frontend_raised": counts["frontend"] is not None
        and counts["frontend"] > effective_after_restart["REPORT_MAX_EVIDENCE_SNIPS_FRONTEND"],
        "restricted_capped": counts["restricted"] is not None and counts["restricted"] < counts["ordinary"],
    }


@router.put("/v1/system-settings/report-evidence")
def save_report_evidence(payload: EvidenceWrite, response: Response,
                         user: AuthUser = Depends(require_superuser)):
    response.headers.update(PRIVATE_HEADERS)
    if user.mock_preview:
        raise HTTPException(403, detail="settings_preview_account_read_only")
    startup = dotenv_startup()
    updates = payload.settings.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(422, detail="report_evidence_values_required")
    if startup is None:
        raise HTTPException(503, detail="report_evidence_file_unavailable")
    try:
        save_evidence_file(startup[0], updates, payload.revision)
    except EvidenceFileConflict as exc:
        raise HTTPException(409, detail="report_evidence_file_changed") from exc
    except (OSError, EvidenceFileUnavailable) as exc:
        raise HTTPException(503, detail="report_evidence_save_unverified") from exc
    return {"status": "saved"}
