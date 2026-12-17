$('vercelPreviewLoginBtn').onclick = vercelPreviewLogin;
setupVercelPreviewLogin().catch(() => {});
$('excelDashboardBtn').onclick = () => { collapseMainNav(); location.href = '/excel-to-sql-dashboard'; };
$('excelSourceEditorBtn').onclick = () => { collapseMainNav(); location.href = '/excel-to-sql-source-editor'; };
$('excelSourceDashboardBtn').onclick = () => { collapseMainNav(); location.href = '/excel-to-sql-source-dashboard'; };
$('excelImportCenterBtn').onclick = () => { collapseMainNav(); location.href = '/excel-to-sql-import-center'; };
$('excelTaskConfigBtn').onclick = () => { collapseMainNav(); location.href = '/excel-to-sql-task-configs'; };
document.addEventListener('click', (ev) => { if ($('mainNav') && !$('mainNav').classList.contains('hidden') && !$('mainNav').contains(ev.target)) collapseMainNav(); });
document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') collapseMainNav(); });
$('searchAuditBtn').onclick = searchAuditLogs;
$('clearAuditBtn').onclick = () => { clearAuditFilters(); searchAuditLogs(); };
bindClientPagerActions('audit', () => state.auditPage, (page) => { state.auditPage = page; }, renderAuditHitsPage);
$('searchAccountAuditBtn').onclick = searchAccountAuditLogs;
$('clearAccountAuditBtn').onclick = () => { clearAccountAuditFilters(); searchAccountAuditLogs(); };
$('accountAuditStatsBtn').onclick = () => switchMainTab('stats', {source: 'account', category: 'account', view: 'mine'});
$('applyUsageStatsFiltersBtn').onclick = loadFilteredUsageStats;
$('clearUsageStatsFiltersBtn').onclick = () => { clearUsageStatsFilters(); loadFilteredUsageStats(); };
$('usageStatsBucket').onchange = loadFilteredUsageStats;
$('usageStatsCategory').onchange = loadFilteredUsageStats;
$('usageStatsEventsLimit').onchange = loadFilteredUsageStats;
bindClientPagerActions('accountAudit', () => state.accountAuditPage, (page) => { state.accountAuditPage = page; }, renderAccountAuditHitsPage);
bindClientPagerActions('usageStatsAudit', () => state.usageStatsAuditPage, (page) => { state.usageStatsAuditPage = page; }, renderUsageStatsAuditEventsPage);
$('deleteSelectedBtn').onclick = deleteSelectedHits;
$('copyResetTokenBtn').onclick = async () => { try { await copyTextToClipboard($('resetTokenModalValue').value); setStatus('resetTokenCopyStatus', '已複製 token。', 'ok'); } catch (err) { setStatus('resetTokenCopyStatus', err.message, 'error'); } };
$('closeResetTokenModalBtn').onclick = closeResetTokenDialog;
$('resetTokenModal').onclick = (ev) => { if (ev.target === $('resetTokenModal')) closeResetTokenDialog(); };
$('syncJsonBtn').onclick = () => { collectFormToSource(); setStatus('saveStatus', '已套用表單到 JSON', 'ok'); };
$('reloadFormBtn').onclick = reloadFormFromJson; $('formTabBtn').onclick = () => showPane('form'); $('jsonTabBtn').onclick = () => showPane('json'); $('compactModeToggle').onchange = applyCompactMode;
updateSearchPagerButtons();
$('indexSelect').onchange = () => {
  if (state.editorMode === 'new') syncDocIndexOptions($('indexSelect').value);
  loadFormConfig($('indexSelect').value).catch(err => setStatus('saveStatus', err.message, 'error'));
};
$('docIndex').onchange = () => {
  if (state.editorMode === 'new') loadFormConfig($('docIndex').value).catch(err => setStatus('saveStatus', err.message, 'error'));
};
async function restoreEditorSession() {
  const session = window.SrafSession;
  const token = session.read();
  if (!token) { $('auth').classList.remove('hidden'); return; }
  if (token.length > 4096) {
    session.clear(token);
    $('auth').classList.remove('hidden');
    return;
  }
  if (!session.canSend()) {
    $('auth').classList.remove('hidden');
    $('editorResumeSession').hidden = false;
    return;
  }
  state.token = token;
  try {
    const user = await editorIdentity();
    if (state.token === token && session.read() === token) await bootAuthed(user);
  } catch (error) {
    if (state.token !== token) return;
    if (!state.user && (error.status === 401 || error.status === 403)) {
      session.clear(token);
      session.forgetConsent();
    }
    if (!state.user) {
      state.token = '';
      $('auth').classList.remove('hidden');
    }
    setStatus('authStatus', error.message, 'error');
  }
}

$('editorHttpWarning').hidden = !window.SrafSession.plaintext;
$('authPassword').addEventListener('keydown', event => {
  if (event.key === 'Enter') login();
});
$('editorResumeSession').onclick = () => {
  if (confirmEditorTransport()) restoreEditorSession();
};
window.addEventListener('storage', event => {
  if (event.key !== window.SrafSession.key && event.key !== null) return;
  window.SrafSession.forgetConsent();
  if (state.token && state.token !== window.SrafSession.read()) window.location.reload();
  else if (!state.token) restoreEditorSession();
});
window.addEventListener('sraf-session-expired', event => {
  if (state.token !== event.detail || !state.user) return;
  window.SrafSession.clear(event.detail);
  window.SrafSession.forgetConsent();
  window.location.reload();
});
window.addEventListener('pageshow', event => {
  if (event.persisted) window.location.reload();
});
restoreEditorSession();
