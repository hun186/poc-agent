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

GROUPS = (
    ("證據與報告", ("REPORT_", "DOCX_", "SRAF_EVIDENCE_", "SRAF_REPORT_")),
    ("ARC 與深度分析", ("SRAF_ARC_", "SRAF_DEEP_", "SRAF_NROUND_", "ARC_")),
    ("關鍵詞、同義詞與主題", ("QUERY_REFINER_", "TOPIC_", "KEYWORD_", "MANUAL_SYNONYMS_", "SRAF_TOPIC_")),
    ("檢索", ("ES_", "SRAF_INDEX_", "SRA_REFERENCE_TEXT_FIELD")),
    ("任務、佇列與模型", ("REPORT_JOBS_", "MODEL_", "SRA_BATCH_", "ROUTER_", "DATA_AGENT_",
                           "STYLE_", "PURE_LLM_", "LLM_", "SRAF_ETA_", "OPENAI_")),
    ("SQL 與排程", ("SQL_", "REQUIREMENT_", "SRAF_REQUIREMENT_", "EXCEL_", "ODBC")),
)


def section(name):
    if name.startswith("REPORT_JOBS_"):
        return "任務、佇列與模型"
    return next((label for label, prefixes in GROUPS if name.startswith(prefixes)), "API、Web 與部署")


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
        "索引也包含離線工具、相容模組與尚未接入的程式，不把找到讀取點視為已啟用。"
        "執行時的動態鍵、結構化設定和硬編碼上限另由人工清冊記錄。",
        "",
    ]
    for label in [name for name, _ in GROUPS] + ["API、Web 與部署"]:
        lines += [f"## {label}", "", "| 參數 | 讀取位置／該處預設 |", "| --- | --- |"]
        for name in sorted(k for k in rows if section(k) == label):
            sites = []
            grouped = defaultdict(list)
            for path, number, scope, default in sorted(rows[name]):
                grouped[path, scope, default].append(number)
            for (path, scope, default), numbers in grouped.items():
                sites.append(f"[{path}#L{numbers[0]}](../../{path}#L{numbers[0]})"
                             f"（`{scope}`，{default}）")
            lines.append(f"| `{name}` | {'<br>'.join(sites)} |")
        lines.append("")
    unknown = sorted(set(EXAMPLE.findall((ROOT / ".env.example").read_text())) - rows.keys())
    lines += ["## 範例中未找到固定鍵的項目", "",
              "以下名稱在掃描範圍內沒有直接匹配。可能由動態鍵、外部工具、既有部署機制或樣板使用，狀態需個別核對。", "",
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
