"""Read-only Requirement Product browser contract; no live database required."""
from pathlib import Path
import shutil
import subprocess

from fastapi.testclient import TestClient

from api.main import app
from api.routers.editor import editor_static_asset, requirement_product_explorer_page

STATIC = Path(__file__).resolve().parents[1] / "sra_api" / "static"


def test_product_readonly_explorer_route_and_static_allowlist():
    response = requirement_product_explorer_page()
    assert response.path == STATIC / "requirement_product_explorer.html"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert editor_static_asset("requirement_product_explorer.js").media_type == "application/javascript"
    assert editor_static_asset("requirement_product_explorer.css").media_type == "text/css"
    with TestClient(app) as client:
        assert client.get("/requirement-product").status_code == 200
        assert client.get("/static/requirement_product_explorer.js").status_code == 200
        assert client.get("/static/requirement_product_explorer.css").status_code == 200
        assert client.get("/static/requirement_product_explorer.executable").status_code == 404


def test_product_explorer_is_readonly_and_does_not_store_tokens():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    js = (STATIC / "requirement_product_explorer.js").read_text(encoding="utf-8")
    editor = (STATIC / "editor.html").read_text(encoding="utf-8")
    bootstrap = (STATIC / "editor_bootstrap.js").read_text(encoding="utf-8")
    assert 'id="authToken" type="hidden"' in html
    assert 'src="/static/requirement_product_explorer.js"' in html
    assert 'id="mainNav" class="global-tree-nav hidden"' in editor
    assert "id: 'requirementProductBtn'" in (STATIC / "excel_global_nav.js").read_text(encoding="utf-8")
    assert "location.href = '/requirement-product'" not in bootstrap
    assert "path: '/requirement-product'" in (STATIC / "excel_global_nav.js").read_text(encoding="utf-8")
    for path in (
        "/v1/requirement-tasks?",
        "/v1/requirement-tasks/",
        "/v1/requirement-runs/",
    ):
        assert path in js
    for forbidden in ("localStorage", "sessionStorage", "document.cookie", "innerHTML", "eval(", "location.search"):
        assert forbidden not in js
    assert "method: 'GET'" in js
    assert "credentials: 'omit'" in js
    assert "redirect: 'error'" in js
    assert 'id="taskDetailBtn"' in html
    assert 'id="runDetailBtn"' in html
    assert 'id="taskDetails"' in html
    assert 'id="runDetails"' in html
    assert 'id="loadAllRuns"' in html
    assert 'id="allRunRows"' in html
    assert 'id="allRunPrev"' in html and 'id="allRunNext"' in html
    assert 'id="openRunTaskBtn"' in html
    assert 'id="lookupRunId"' in html
    assert 'id="lookupRunBtn"' in html
    assert "async function lookupRunById()" in js
    assert "run.run_id !== id || !safeId(run.task_id)" in js
    assert "'lookupRunId').value.trim() !== id" in js
    assert "/v1/requirement-runs?limit=" in js
    assert "openAllRun(run.run_id, run.task_id)" in js
    assert "runs.length > LIMIT" in js
    assert "loadTaskDetail()" in js and "loadRunDetail()" in js
    assert "item.task_id !== id" in js
    assert "item.run_id !== id || item.task_id !== state.taskId" in js


def test_product_explorer_browser_flow():
    node = shutil.which("node")
    assert node is not None, "Node.js required for hosted Product browser behavior gate"
    script = STATIC / "requirement_product_explorer.js"
    suite = Path(__file__).with_name("requirement_product_explorer_flow.cjs")
    for args in ([node, "--check", str(script)], [node, str(suite)]):
        result = subprocess.run(args, cwd=STATIC.parents[1],
                                capture_output=True, text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr[-2000:]



def test_product_preview_ui_is_opt_in_bounded_and_no_persistence():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    js = (STATIC / "requirement_product_preview.js").read_text(encoding="utf-8")
    assert 'src="/static/requirement_product_preview.js"' in html
    assert 'id="previewProfile"' in html
    assert 'id="previewMode"' in html
    assert 'id="previewFile"' in html
    assert 'id="previewJson"' in html
    assert 'id="previewBtn"' in html
    assert 'id="loadProfilesBtn"' in html
    assert 'id="previewProfileSelect"' in html
    assert "/v1/requirement-import-profiles" in js
    assert "clearProfileOptions()" in js
    assert "profile.active_version_id" in js
    assert editor_static_asset("requirement_product_preview.js").media_type == "application/javascript"
    assert "MAX_FILE = 10 * 1024 * 1024" in js
    assert "MAX_JSON = 1024 * 1024" in js
    assert "POST" in js and "/v1/requirement-task-previews" in js
    assert "append('task'" in js
    assert "append('requirements_json'" in js
    assert "append('file'" in js
    assert "credentials: 'omit'" in js
    assert "redirect: 'error'" in js
    assert "textContent" in js
    assert "controller.abort()" in js
    assert "window.addEventListener('pagehide'" in js
    for forbidden in ("innerHTML", "localStorage", "sessionStorage", "document.cookie",
                      "location.search", "eval(", "new Function("):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/requirement_product_preview.js").status_code == 200


def test_product_preview_simulated_browser_flow():
    node = shutil.which("node")
    assert node is not None, "Node.js required for browser test"
    script = STATIC / "requirement_product_preview.js"
    suite = Path(__file__).with_name("requirement_product_preview_flow.cjs")
    for args in ([node, "--check", str(script)], [node, str(suite)]):
        proc = subprocess.run(args, cwd=STATIC.parents[1], capture_output=True,
                              text=True, timeout=20, check=False)
        assert proc.returncode == 0, proc.stderr[-2500:]


def test_sql_first_import_ui_explicit_review_and_safe_asset():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    script = STATIC / "requirement_sql_setup.js"
    js = script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_sql_setup.js"' in html
    assert 'id="sqlCommitBtn" type="button" disabled' in html
    assert 'id="sqlConfirm" type="checkbox" disabled' in html
    assert editor_static_asset("requirement_sql_setup.js").media_type == "application/javascript"
    assert "/first-sql-import" in js and "source_config_sha256" in js
    assert "credentials: 'omit'" in js and "redirect: 'error'" in js
    for forbidden in ("innerHTML", "localStorage", "sessionStorage", "document.cookie",
                      "location.search", "eval(", "new Function(", "/v1/requirement-schedules"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/requirement_sql_setup.js").status_code == 200


def test_sql_first_import_simulated_browser_flow():
    node = shutil.which("node")
    assert node is not None
    script = STATIC / "requirement_sql_setup.js"
    suite = Path(__file__).with_name("requirement_sql_setup_flow.cjs")
    for args in ([node, "--check", str(script)], [node, str(suite)]):
        result = subprocess.run(args, cwd=STATIC.parents[1], capture_output=True,
                                text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr[-2500:]


def test_sql_provision_ui_draft_only_and_simulated_flow():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    script = STATIC / "requirement_sql_provision.js"
    js = script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_sql_provision.js"' in html
    assert editor_static_asset("requirement_sql_provision.js").media_type == "application/javascript"
    for forbidden in ("innerHTML", "localStorage", "sessionStorage", "document.cookie",
                      "location.search", "eval(", "/approve", "PATCH", "/v1/requirement-schedules"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/requirement_sql_provision.js").status_code == 200
    node = shutil.which("node")
    assert node is not None
    suite = Path(__file__).with_name("requirement_sql_provision_flow.cjs")
    for args in ([node, "--check", str(script)], [node, str(suite)]):
        result = subprocess.run(args, cwd=STATIC.parents[1], capture_output=True,
                                text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr[-2500:]


def test_sql_profile_review_ui_exact_version_and_simulated_flow():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    script = STATIC / "requirement_sql_profile_review.js"
    js = script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_sql_profile_review.js"' in html
    assert 'id="sqlProvisionEnableSource" type="button" disabled' in html
    assert 'id="sqlProvisionEnableConfirm" type="checkbox" disabled' in html
    assert 'id="sqlReviewApprove" type="button" disabled' in html
    assert 'id="sqlReviewConfirm" type="checkbox" disabled' in html
    assert 'id="sqlReviewEnable" type="button" disabled' in html
    assert 'id="sqlReviewEnableConfirm" type="checkbox" disabled' in html
    assert editor_static_asset("requirement_sql_profile_review.js").media_type == "application/javascript"
    for forbidden in ("innerHTML", "localStorage", "sessionStorage", "document.cookie",
                      "location.search", "eval(", "PATCH", "/v1/requirement-schedules"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/requirement_sql_profile_review.js").status_code == 200
    node = shutil.which("node")
    assert node is not None
    suite = Path(__file__).with_name("requirement_sql_profile_review_flow.cjs")
    for args in ([node, "--check", str(script)], [node, str(suite)]):
        result = subprocess.run(args, cwd=STATIC.parents[1], capture_output=True,
                                text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr[-2500:]

def test_schedule_inventory_readonly_static_and_simulated_browser():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    script = STATIC / "requirement_schedule_inventory.js"
    js = script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_schedule_inventory.js"' in html
    assert 'id="scheduleReadVersion" type="button" disabled' in html
    assert editor_static_asset(script.name).media_type == "application/javascript"
    for forbidden in ("innerHTML","localStorage","sessionStorage","document.cookie","location.search",
                      "eval(","'POST'","'PATCH'","'DELETE'","setInterval"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/" + script.name).status_code == 200
    node = shutil.which("node")
    assert node is not None
    suite = Path(__file__).with_name("requirement_schedule_inventory_flow.cjs")
    for args in ([node,"--check",str(script)],[node,str(suite)]):
        result = subprocess.run(args,cwd=STATIC.parents[1],capture_output=True,text=True,timeout=20,check=False)
        assert result.returncode == 0, result.stderr[-2500:]

def test_schedule_draft_static_and_simulated_browser():
    html=(STATIC/"requirement_product_explorer.html").read_text(encoding="utf-8")
    script=STATIC/"requirement_schedule_draft.js"
    js=script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_schedule_draft.js"' in html
    assert 'id="scheduleDraftCreate" type="button" disabled' in html
    assert editor_static_asset(script.name).media_type=="application/javascript"
    for forbidden in ("innerHTML","localStorage","sessionStorage","document.cookie","location.search","eval(","'PATCH'","'DELETE'","/approve","/runs"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/"+script.name).status_code==200
    node=shutil.which("node")
    assert node is not None
    suite=Path(__file__).with_name("requirement_schedule_draft_flow.cjs")
    for args in ([node,"--check",str(script)],[node,str(suite)]):
        result=subprocess.run(args,cwd=STATIC.parents[1],capture_output=True,text=True,timeout=20,check=False)
        assert result.returncode==0,result.stderr[-2500:]

def test_schedule_version_draft_static_and_simulated_browser():
    html=(STATIC/"requirement_product_explorer.html").read_text(encoding="utf-8")
    script=STATIC/"requirement_schedule_version_draft.js"
    js=script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_schedule_version_draft.js"' in html
    assert 'id="svDraftCreate" type="button" disabled' in html
    assert editor_static_asset(script.name).media_type=="application/javascript"
    for forbidden in ("innerHTML","localStorage","sessionStorage","document.cookie","location.search","eval(","'PATCH'","'DELETE'","/approve","/runs"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/"+script.name).status_code==200
    node=shutil.which("node");assert node is not None
    suite=Path(__file__).with_name("requirement_schedule_version_draft_flow.cjs")
    for args in ([node,"--check",str(script)],[node,str(suite)]):
        result=subprocess.run(args,cwd=STATIC.parents[1],capture_output=True,text=True,timeout=20,check=False)
        assert result.returncode==0,result.stderr[-2500:]

def test_schedule_approval_static_and_simulated_browser():
    html=(STATIC/"requirement_product_explorer.html").read_text(encoding="utf-8")
    script=STATIC/"requirement_schedule_approval.js";js=script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_schedule_approval.js"' in html
    assert 'id="scheduleApproveCommit" type="button" disabled' in html
    assert editor_static_asset(script.name).media_type=="application/javascript"
    for forbidden in ("innerHTML","localStorage","sessionStorage","document.cookie","location.search","eval(","'PATCH'","'DELETE'","/runs"):
        assert forbidden not in js
    with TestClient(app) as client:assert client.get("/static/"+script.name).status_code==200
    node=shutil.which("node");assert node is not None
    suite=Path(__file__).with_name("requirement_schedule_approval_flow.cjs")
    for args in ([node,"--check",str(script)],[node,str(suite)]):
        result=subprocess.run(args,cwd=STATIC.parents[1],capture_output=True,text=True,timeout=20,check=False)
        assert result.returncode==0,result.stderr[-2500:]

def test_schedule_enable_static_and_simulated_browser():
    html=(STATIC/"requirement_product_explorer.html").read_text(encoding="utf-8")
    script=STATIC/"requirement_schedule_enable.js";js=script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_schedule_enable.js"' in html
    assert 'id="scheduleEnableCommit" type="button" disabled' in html
    assert editor_static_asset(script.name).media_type=="application/javascript"
    for forbidden in ("innerHTML","localStorage","sessionStorage","document.cookie","location.search","eval(","'PATCH'","'DELETE'","/runs"):
        assert forbidden not in js
    with TestClient(app) as client:assert client.get("/static/"+script.name).status_code==200
    node=shutil.which("node");assert node is not None
    suite=Path(__file__).with_name("requirement_schedule_enable_flow.cjs")
    for args in ([node,"--check",str(script)],[node,str(suite)]):
        result=subprocess.run(args,cwd=STATIC.parents[1],capture_output=True,text=True,timeout=20,check=False)
        assert result.returncode==0,result.stderr[-2500:]

def test_schedule_maintenance_static_and_simulated_browser():
    html=(STATIC/"requirement_product_explorer.html").read_text(encoding="utf-8")
    script=STATIC/"requirement_schedule_maintenance.js";js=script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_schedule_maintenance.js"' in html
    for name in ("scheduleMaintainDisable","scheduleMaintainRename"):
        assert f'id="{name}" type="button" disabled' in html
    assert editor_static_asset(script.name).media_type=="application/javascript"
    for forbidden in ("innerHTML","localStorage","sessionStorage","document.cookie","location.search","eval(","'PATCH'","'DELETE'","/runs"):
        assert forbidden not in js
    with TestClient(app) as client:assert client.get("/static/"+script.name).status_code==200
    node=shutil.which("node");assert node is not None
    suite=Path(__file__).with_name("requirement_schedule_maintenance_flow.cjs")
    for args in ([node,"--check",str(script)],[node,str(suite)]):
        result=subprocess.run(args,cwd=STATIC.parents[1],capture_output=True,text=True,timeout=20,check=False)
        assert result.returncode==0,result.stderr[-2500:]

def test_product_uses_existing_shared_login_and_header_identity():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    assert 'id="authToken" type="hidden"' in html
    assert 'src="/static/report_jobs_auth.js"' in html
    assert 'id="reportAuthUser"' in html.split("</header>")[0]
    assert 'id="reportLogoutBtn"' in html.split("</header>")[0]
    assert '已授權的 Bearer Token' not in html
    assert 'href="/editor#requirement-product"' in html
    assert 'id="reportAuthPassword"' not in html
    node = shutil.which("node")
    assert node is not None
    result = subprocess.run([node, str(Path(__file__).with_name("report_jobs_shared_auth.cjs"))],
                            cwd=STATIC.parents[1], capture_output=True, text=True, timeout=20, check=False)
    assert result.returncode == 0, result.stderr[-2000:]

def test_requirement_workspace_sections_and_read_only_browser():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    assert 'src="/static/requirement_workspace.js"' in html
    for name in ("Sources", "Setup", "Schedules", "Runs", "Advanced"):
        assert f'id="workspace{name}Panel"' in html
    assert 'id="workspaceSourcesPanel">' in html
    assert 'id="workspaceAdvancedPanel" hidden' in html
    assert 'id="sourceBrowserOrigin"' in html
    assert editor_static_asset("requirement_workspace.js").media_type == "application/javascript"
    js = (STATIC / "requirement_workspace.js").read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "localStorage", "sessionStorage", "document.cookie", "'POST'", "'PATCH'", "'DELETE'"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/requirement_workspace.js").status_code == 200
    node = shutil.which("node")
    assert node is not None
    for args in ([node, "--check", str(STATIC / "requirement_workspace.js")],
                 [node, str(Path(__file__).with_name("requirement_workspace_flow.cjs"))]):
        result = subprocess.run(args, cwd=STATIC.parents[1], capture_output=True, text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr[-2000:]

def test_requirement_package_has_actual_table_and_source_type_filter():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    assert '<tbody id="sourceBrowserRows">' in html
    assert '來源與快照技術資訊' in html and '期限（Asia/Taipei）' in html
    assert 'id="sourceBrowserType"' in html
    assert 'value="manual_upload"' in html
    assert 'id="sourceBrowserSnapshot"' in html
    assert 'id="sourceBrowserFirstImport" type="button" class="secondary" hidden disabled' in html
    assert 'id="sourceBrowserSchedules" type="button" disabled' in html
    assert 'src="/static/requirement_schedule_wizard.js"' in html
    assert editor_static_asset("requirement_schedule_wizard.js").media_type == "application/javascript"
    assert 'id="scheduleAdvanced"' in html
    assert html.count('<details class="panel setup-disclosure">') == 2


def test_live_sql_preview_button_is_explicit_and_read_only():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    assert 'id="sourceBrowserLive" type="button" disabled' in html
    assert '即時 SQL 預覽（不匯入）' in html
    assert 'id="sourceBrowserItemsTitle"' in html


def test_guided_sql_wizard_uses_existing_reviewed_routes():
    html = (STATIC / "requirement_product_explorer.html").read_text(encoding="utf-8")
    script = STATIC / "requirement_sql_wizard.js"
    js = script.read_text(encoding="utf-8")
    assert 'src="/static/requirement_sql_wizard.js"' in html
    assert 'id="sqlWizardNext" type="button" disabled' in html
    assert editor_static_asset(script.name).media_type == "application/javascript"
    for forbidden in ("innerHTML", "localStorage", "sessionStorage", "document.cookie", "/v1/requirement-schedules", "PATCH", "DELETE"):
        assert forbidden not in js
    with TestClient(app) as client:
        assert client.get("/static/requirement_sql_wizard.js").status_code == 200
    node = shutil.which("node")
    assert node is not None
    for args in ([node, "--check", str(script)], [node, str(Path(__file__).with_name("requirement_sql_wizard_flow.cjs"))]):
        result = subprocess.run(args, cwd=STATIC.parents[1], capture_output=True, text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr[-3500:]
