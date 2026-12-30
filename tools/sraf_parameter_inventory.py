"""Render an offline source inventory. Reads committed-style source, never process values."""
from __future__ import annotations

import argparse
import ast
from collections import defaultdict
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs/operations/sraf_parameter_source_index.md"
DIRS = ("agent", "sra_api", "api", "config", "shared", "requirement_scheduler",
        "data_ingestion", "batch_scheduler", "integrations")
KEY = re.compile(r"[A-Z][A-Z0-9_]{2,}\Z")
SHELL_READ = re.compile(r"\$\{([A-Z][A-Z0-9_]+)(?::?[-+=?]([^}]*))?\}")
EXAMPLE = re.compile(r"^\s*#?\s*([A-Z][A-Z0-9_]+)\s*=", re.M)
FIRST_KEY = {"getenv", "_env_int", "_env_float", "_env_bool", "_env_str",
             "_positive_env_int", "_positive_env_float", "arc_shadow_enabled", "report_evidence_limit"}
SECOND_KEY = {"_required", "_integer", "_value", "requirement_enabled"}
ENV_MAPPINGS = {"os.environ", "env", "environ", "environment", "env_snapshot"}
SAFE_WORDS = {"", "off", "on", "true", "false", "shadow", "rules", "legacy",
              "default", "disabled", "auto", "ordinary_only", "fail_startup"}

# Navigation categories are independent of the evidence for each setting's status.
BASIC = "基本設定"
ADVANCED = "檢索與報告進階設定"
DEPLOYMENT = "部署與服務連線"
DIAGNOSTICS = "開發及診斷設定"
COMPATIBILITY = "舊版相容設定"
GROUPS = (BASIC, ADVANCED, DEPLOYMENT, DIAGNOSTICS, COMPATIBILITY)

BASIC_KEYS = {
    "SESSION_MAX_TURNS", "REPORT_JOBS_MAX_ACTIVE", "REPORT_MAX_EVIDENCE_SNIPS",
    "REPORT_MAX_EVIDENCE_SNIPS_FRONTEND", "REPORT_EV_NOTE_CHAR_LIMIT",
    "REPORT_EV_TITLE_CHAR_LIMIT", "REPORT_EV_NOTE_TOTAL_BUDGET",
}
ALIASES = {"REPORT_TIMEOUT", "QUERY_REFINER_TIMEOUT"}
DIAGNOSTIC_KEYS = {
    "ES_CLIENT_VERBOSE", "ES_TOOLS_DEBUG", "DEBUG_CALL_LLM", "SRAF_ARC_ORDINARY_RESOURCE_METRICS",
    "SRAF_EVIDENCE_TRACE", "SRAF_DEEP_CONTEXT_DISCOVERY", "SRAF_DEEP_REPORT_SHARED_EVIDENCE",
    "SRAF_ARC_MODE",
}
REVIEWED = {
    "使用中": BASIC_KEYS | {
        "ES_MAX_SIZE", "ES_TIMEOUT", "REPORT_LLM_TIMEOUT", "REPORT_MODEL_ID", "MODEL_ID",
        "MODEL_BASE_URL", "APP_ENV", "PORT", "SRAF_TRUSTED_LAN_HTTP",
    },
    "依模式啟用": {
        "REQUIREMENT_PIPELINE_ENABLED", "REQUIREMENT_SCHEDULER_ENABLED",
        "REQUIREMENT_SCHEDULE_WORKER_POLL_INTERVAL", "REQUIREMENT_SCHEDULE_SQL_REFRESH_ENABLED",
        "REQUIREMENT_HANDOFF_POLL_INTERVAL", "REQUIREMENT_HANDOFF_CONNECT_TIMEOUT",
        "REQUIREMENT_HANDOFF_READ_TIMEOUT", "REQUIREMENT_HANDOFF_CREDENTIAL_ENV",
        "REQUIREMENT_SQL_REGISTRY_FILE", "REQUIREMENT_CONTROL_DB_CONNECTION",
        "SRAF_DEEP_REPORT_ENABLED", "SRAF_DEEP_NUM_CTX", "SRAF_DEEP_REPORT_SHARED_EVIDENCE",
        "SRAF_REPORT_EVIDENCE_REVIEW", "REPORT_EV_FIELD_SELECTOR_MODE",
        "QUERY_REFINER_REPORT_ENABLED", "QUERY_REFINER_REPORT_TIMEOUT",
        "SRAF_REPORT_DIVERSE_EVIDENCE", "TOPIC_LLM_URL", "SRAF_ARC_LLM_PRIORITY",
    },
    "觀察與診斷": {"ES_TOOLS_DEBUG", "SRAF_ARC_ORDINARY_RESOURCE_METRICS", "SRAF_EVIDENCE_TRACE"},
    "相容回退": ALIASES,
}


def section(name):
    if name in BASIC_KEYS:
        return BASIC
    if name in ALIASES:
        return COMPATIBILITY
    if name in DIAGNOSTIC_KEYS or name.startswith(("SRAF_ARC_", "DEBUG_", "SRAF_ETA_", "SRA_SMOKE_")):
        return DIAGNOSTICS
    if name in {"ES_TIMEOUT", "REPORT_MODEL_ID"} or name.startswith((
        "ES_URL", "ES_USERNAME", "ES_PASSWORD", "MODEL_", "SQL_", "REQUIREMENT_",
        "ODBC", "SRA_AUTH_", "SRA_SERVICE_", "SRAF_HANDOFF_", "SRAF_TRUSTED_",
    )):
        return DEPLOYMENT
    if name.startswith((
        "ES_", "REPORT_", "DOCX_", "SRAF_EVIDENCE_", "SRAF_REPORT_", "SRAF_DEEP_",
        "SRAF_NROUND_", "QUERY_REFINER_", "TOPIC_", "KEYWORD_", "MANUAL_SYNONYMS_",
        "SRAF_TOPIC_", "ROUTER_", "DATA_AGENT_", "STYLE_", "PURE_LLM_", "LLM_",
    )):
        return ADVANCED
    return DEPLOYMENT


def disposition(name):
    return next((label for label, names in REVIEWED.items() if name in names), "路徑待確認")


def safe_default(node):
    if node is None:
        return "未提供於此處"
    if isinstance(node, ast.Constant):
        value = node.value
        if value is None or type(value) in {int, float, bool}:
            return repr(value)
        if isinstance(value, str) and (value.lower() in SAFE_WORDS or re.fullmatch(r"-?[0-9.]{1,12}", value)):
            return repr(value)
        return "程式字串（值不列出）"
    return "由程式計算或繼承"


def key(node, defined):
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and KEY.fullmatch(node.value):
        return node.value
    if isinstance(node, ast.Name):
        return defined.get(node.id)
    return None


class Reads(ast.NodeVisitor):
    def __init__(self, path, tree, rows):
        self.path = path
        self.rows = rows
        self.scope = []
        self.defined = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                resolved = key(node.value, {})
                if resolved:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            self.defined[target.id] = resolved

    def record(self, name, line, default):
        if name:
            self.rows[name].add((self.path, line, ".".join(self.scope) or "模組載入", default))

    def visit_FunctionDef(self, node):
        self.scope.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.scope.pop()
        for arg in (*node.args.defaults, *node.args.kw_defaults):
            if arg is not None:
                self.visit(arg)
    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node):
        target = ast.unparse(node.func)
        function = target.rsplit(".", 1)[-1]
        position = None
        if function in FIRST_KEY:
            position = 0
        elif function in SECOND_KEY:
            position = 1
        elif function == "get" and target.rsplit(".", 1)[0] in ENV_MAPPINGS:
            position = 0
        if position is not None and len(node.args) > position:
            name = key(node.args[position], self.defined)
            follow = position + 1
            default = node.args[follow] if len(node.args) > follow and function not in {"_required", "_value"} else None
            self.record(name, node.lineno, safe_default(default))
        self.generic_visit(node)

    def visit_Subscript(self, node):
        if isinstance(node.ctx, ast.Load) and ast.unparse(node.value) in ENV_MAPPINGS:
            self.record(key(node.slice, self.defined), node.lineno, "無")
        self.generic_visit(node)


def inventory():
    rows = defaultdict(set)
    for directory in DIRS:
        for path in sorted((ROOT / directory).rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
            Reads(path.relative_to(ROOT).as_posix(), tree, rows).visit(tree)
    for number, line in enumerate((ROOT / "run_sra_api.sh").read_text().splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for match in SHELL_READ.finditer(line):
            name, default = match.groups()
            rows[name].add(("run_sra_api.sh", number, "啟動腳本", safe_default(ast.Constant(default))))
    return rows


def render(rows):
    lines = [
        "# SRAF 參數原始碼索引",
        "",
        "由 `python -m tools.sraf_parameter_inventory` 產生。維運語意、先後順序與設定指引見 [參數盤點與操作契約](sraf_parameter_inventory.md)。",
        "",
        f"共 **{len(rows)}** 個名稱有固定鍵的讀取位置。下表保留不同模組各自的回預設值。"
        "分類供查閱；路徑確認涵蓋已核對的入口。索引中的其餘讀取點維持待確認。"
        "執行時的動態鍵、結構化設定和硬編碼上限另由人工清冊記錄。",
        "",
    ]
    for label in GROUPS:
        group = sorted(name for name in rows if section(name) == label)
        lines += [f"## {label}（{len(group)}）", "", "| 參數 | 路徑狀態 | 讀取位置／該處預設 |",
                  "| --- | --- | --- |"]
        for name in group:
            sites = []
            grouped = defaultdict(list)
            for path, number, scope, default in sorted(rows[name]):
                grouped[path, scope, default].append(number)
            for (path, scope, default), numbers in grouped.items():
                sites.append(f"[{path}#L{numbers[0]}](../../{path}#L{numbers[0]})"
                             f"（`{scope}`，{default}）")
            lines.append(f"| `{name}` | {disposition(name)} | {'<br>'.join(sites)} |")
        lines.append("")
    unmatched = set(EXAMPLE.findall((ROOT / ".env.example").read_text())) - rows.keys()
    # Resolve the documented dynamic family from the budget's actual fields.
    budget_path = "agent/es/evidence_core/group_frequency.py"
    tree = ast.parse((ROOT / budget_path).read_text(encoding="utf-8"))
    budget = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                  and node.name == "GroupFrequencyBudget")
    dynamic = {"SRAF_ARC_GROUP_FREQUENCY_MAX_" + node.target.id.upper()
               for node in budget.body if isinstance(node, ast.AnnAssign)}
    reader = next(node for node in budget.body if isinstance(node, ast.FunctionDef)
                  and node.name == "from_env")
    lines += [f"## 已核對的動態鍵（{len(dynamic)}）", "",
              f"[{budget_path}#L{reader.lineno}](../../{budget_path}#L{reader.lineno}) 按欄位名稱讀取，"
              "僅適用啟用的 ARC 本機觀察；配置值受各欄位的程式上限約束。", "",
              "、".join(f"`{name}`" for name in sorted(dynamic)), ""]
    unknown = sorted(unmatched - dynamic)
    lines += [f"## 範例中未確認讀取路徑（{len(unknown)}）", "",
              "以下名稱仍須核對外部工具、啟動流程或動態鍵。", "",
              "、".join(f"`{name}`" for name in unknown), ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    document = render(inventory())
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != document:
            parser.exit(1, "Parameter source index is out of date. Run with --write.\n")
    elif args.write:
        OUTPUT.write_text(document, encoding="utf-8")
    else:
        print(document, end="")


if __name__ == "__main__":
    main()
