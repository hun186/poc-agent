"""Static and route contract for the real Report Job browser UI."""
from pathlib import Path
import shutil
import subprocess

from fastapi.testclient import TestClient

from api.main import app
from api.routers.editor import editor_static_asset, report_jobs_page


STATIC = Path(__file__).resolve().parents[1] / "sra_api" / "static"


def test_report_job_ui_route_and_allowlisted_assets():
    page = report_jobs_page()
    assert page.path == STATIC / "report_jobs.html"
    assert page.headers["Cache-Control"] == "no-store"
    assert page.headers["Referrer-Policy"] == "no-referrer"
    assert "nosniff" in page.headers["X-Content-Type-Options"]
    assert "default-src 'none'" in page.headers["Content-Security-Policy"]
    assert editor_static_asset("report_jobs_ui.js").media_type == "application/javascript"
    assert editor_static_asset("report_jobs_ui.css").media_type == "text/css"
    assert editor_static_asset("report_jobs_auth.js").media_type == "application/javascript"
    with TestClient(app) as client:
        assert client.get("/report-jobs").status_code == 200
        assert client.get("/static/report_jobs_ui.js").status_code == 200
        assert client.get("/static/report_jobs_auth.js").status_code == 200
        assert client.get("/", follow_redirects=False).headers.get("location") == "/editor"
        assert client.get("/static/report_jobs_ui.css").status_code == 200
        assert client.get("/static/report_jobs_ui.bad").status_code == 404


def test_report_job_ui_real_status_contract_and_no_token_persistence():
    html = (STATIC / "report_jobs.html").read_text(encoding="utf-8")
    js = (STATIC / "report_jobs_ui.js").read_text(encoding="utf-8")
    editor = (STATIC / "editor.html").read_text(encoding="utf-8")
    bootstrap = (STATIC / "editor_bootstrap.js").read_text(encoding="utf-8")
    assert 'id="authToken" type="hidden"' in html
    assert 'id="reportAuthPassword"' not in html
    assert 'href="/editor#report-jobs"' in html
    assert 'id="reportLogoutBtn"' in html
    assert 'src="/static/report_jobs_auth.js"' in html
    assert 'src="/static/sraf_web_session.js"' in html
    shared_auth = (STATIC / "report_jobs_auth.js").read_text(encoding="utf-8")
    transport = (STATIC / "sraf_web_session.js").read_text(encoding="utf-8")
    assert "'sra_editor_token'" in transport
    assert "'/v1/auth/login'" not in shared_auth
    assert "'/v1/auth/me'" in shared_auth
    assert "'/v1/auth/logout'" in shared_auth
    assert "credentials: 'omit'" in transport
    assert "document.cookie" not in transport
    assert "innerHTML" not in shared_auth
    assert 'src="/static/report_jobs_ui.js"' in html
    assert 'href="/static/report_jobs_ui.css"' in html
    assert 'id="mainNav" class="global-tree-nav hidden"' in editor
    assert "id: 'reportJobsBtn'" in (STATIC / "excel_global_nav.js").read_text(encoding="utf-8")
    assert "location.href = '/report-jobs'" not in bootstrap
    assert "path: '/report-jobs'" in (STATIC / "excel_global_nav.js").read_text(encoding="utf-8")
    assert "/v1/report/jobs/" in js
    assert "phase.elapsed" not in js  # respect existing progress.elapsed_seconds
    for phase in ("queued", "unobserved", "agent_execution", "docx_export",
                  "finalizing", "completed", "failed", "interrupted", "cancelled"):
        assert phase + ":" in js
    assert "credentials: 'omit'" in js
    assert "cache: 'no-store'" in js
    assert "textContent" in js
    assert 'id="jobStatusFilter"' in html
    assert '<option value="cancelled">已取消</option>' in html
    assert "'jobStatusFilter').addEventListener('change'" in js
    assert "&status=" in js
    assert 'id="listJobsBtn"' in html
    assert 'id="jobRows"' in html
    assert 'id="jobPrev"' in html and 'id="jobNext"' in html
    assert "/v1/report/jobs?limit=20&offset=" in js
    assert "method: 'GET'" in js
    assert "historyGeneration" in js
    assert "clearHistory();" in js
    assert "item.job_id" in js
    assert "taipeiCreatedTime(item.created_at)" in js
    assert "timeZone: 'Asia/Taipei'" in js
    assert 'class="global-tree-nav"' in html
    assert '/static/excel_global_nav.js?v=shared-navigation' in html
    assert 'id="retrySubmitBtn"' in html
    assert 'id="discardSubmitBtn"' in html
    assert "'Idempotency-Key': attempt.key" in js
    assert 'id="createMessage" class="message" role="status"' in html
    assert "window.SrafSession?.newRequestNonce?.()" in js
    assert "window.crypto.getRandomValues(new Uint8Array(16))" in transport
    assert "pendingSubmission = attempt" in js
    assert "pendingSubmission = null" in js
    assert "await sendCreate(pendingSubmission)" in js
    assert "abortDownload();" in js
    assert "signal: ctrl.signal" in js
    assert "authVersion === version && completedId === id" in js
    assert "if (!stillAuthorized()) return;" in js
    for forbidden in ("localStorage.", "sessionStorage.", "innerHTML", "document.cookie",
                      "eval(", "window.prompt(", "location.search"):
        assert forbidden not in js


def test_report_job_browser_javascript_syntax_and_flow():
    node = shutil.which("node")
    if node is None:
        raise AssertionError("Node.js required for hosted UI behavior gate")
    script = STATIC / "report_jobs_ui.js"
    suite = Path(__file__).with_name("report_jobs_ui_flow.cjs")
    for cmd in (
        [node, "--check", str(script)],
        [node, "--check", str(STATIC / "report_jobs_auth.js")],
        [node, str(suite)],
        [node, str(Path(__file__).with_name("report_jobs_shared_auth.cjs"))],
    ):
        result = subprocess.run(cmd, cwd=STATIC.parents[1], capture_output=True,
                                text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr[-1600:]

def test_report_job_completion_is_not_misrepresented_as_content_verified():
    from pathlib import Path
    html = Path("sra_api/static/report_jobs.html").read_text(encoding="utf-8")
    js = Path("sra_api/static/report_jobs_ui.js").read_text(encoding="utf-8")
    assert 'id="nroundProgress"' in html
    assert "'/nround-progress'" in js
    assert 'id="reportContentCaveat"' in html
    assert '「已完成」只代表 Report Job 產製及保存流程完成' in html
    assert '不代表 Word 中的事件、數字、引用或資料來源已經查證' in html
    assert '報告已完成，可下載 Word；內容、數據與引用仍須查核。' in js
    assert '已向瀏覽器提供 Word 下載；請先核對內容及證據' in js
    assert '本機' not in html.split('id="reportContentCaveat"')[1].split('</p>')[0]



def test_initial_report_pair_controls_use_separate_explicit_probe():
    html = (STATIC / "report_jobs.html").read_text(encoding="utf-8")
    js = (STATIC / "report_jobs_ui.js").read_text(encoding="utf-8")
    assert 'id="initialDownloadBtn"' in html and 'id="initialReportStatus"' in html
    assert "'/initial-report'" in js and "'/initial-word'" in js
    assert "initialChecked || job.execution_mode !== 'adaptive_multiround'" in js
    assert "initialId === id" in js


def test_word_eta_and_observed_timing_have_dedicated_status_display():
    html = (STATIC / "report_jobs.html").read_text(encoding="utf-8")
    js = (STATIC / "report_jobs_ui.js").read_text(encoding="utf-8")
    assert 'id="jobTiming"' in html
    assert 'queue_elapsed_seconds' in js and 'execution_elapsed_seconds' in js
    assert 'sraf_word_eta_status_v1' in js
    assert '尚無可靠預估' in js


def test_standalone_history_uses_same_owner_ui_without_fake_job():
    html = (STATIC / "report_jobs.html").read_text(encoding="utf-8")
    js = (STATIC / "report_jobs_ui.js").read_text(encoding="utf-8")
    assert 'id="historyKind"' in html
    assert "initial-reports?limit=20&offset=" in js
    assert "historyRun === historyGeneration && initialHistory()" in js
    assert "metadata_only" in js

def test_report_header_shows_shared_session_identity():
    html = (STATIC / "report_jobs.html").read_text(encoding="utf-8")
    header = html.split("</header>")[0]
    assert 'id="reportAuthUser"' in header
    assert 'id="reportLogoutBtn"' in header
    assert 'id="reportLoginLink"' in html
