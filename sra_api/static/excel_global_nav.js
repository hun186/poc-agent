/* Single-source SRAF cross-page navigation for 9002 and standalone pages.
 * Only hardcoded same-origin paths; no remote menu data, HTML injection or secrets.
 */
(function () {
  'use strict';
  const systemSettings = ['系統設定', '/system-settings'];
  const MENU = [
    {title: 'ES 資料庫', links: [
      ['搜尋與編輯文件', '/editor#search', {mainTab: 'search'}],
      ['新增文件', '/editor#new-document', {id: 'navNewDocBtn'}],
      ['統計與檢核曲線儀表板', '/editor#stats', {
        mainTab: 'stats', statsSource: 'document', statsCategory: 'document', statsView: 'mine'
      }]
    ]},
    {title: '匯入管理', links: [
      ['Excel→SQL 匯入查詢儀表板', '/excel-to-sql-dashboard'],
      ['Excel 匯入作業中心', '/excel-to-sql-import-center'],
      ['任務 JSON 管理', '/excel-to-sql-task-configs', {linkId: 'excelTaskConfigBtn'}],
      ['SQL 來源資料編輯器', '/excel-to-sql-source-editor'],
      ['SQL 來源資料統計儀表板', '/excel-to-sql-source-dashboard']
    ]},
    {title: '系統管理', editorId: 'adminNavGroup', links: [
      systemSettings, ['帳號審核', '/editor#review', {id: 'mainReviewTab', mainTab: 'review'}]
    ]},
    {title: '帳號安全', links: [
      ['變更密碼', '/editor#account', {mainTab: 'account'}],
      ['帳號操作記錄', '/editor#account-audit', {mainTab: 'account-audit'}]
    ]}
  ];
  const PAGE_LINKS = [
    {id: 'agentDataFlowBtn', label: '代理人資料流程圖', path: '/agent-data-flow'},
    {id: 'reportJobsBtn', label: '報告任務進度', path: '/report-jobs'},
    {id: 'requirementProductBtn', label: '需求任務與執行紀錄', path: '/requirement-product'}
  ];
  const currentPath = window.location && window.location.pathname || '';
  const makeLink = (label, path, cssClass) => {
    const a = document.createElement('a');
    a.textContent = label;
    a.href = path;
    a.className = cssClass;
    if (currentPath === path) a.setAttribute('aria-current', 'page');
    return a;
  };
  function renderShared(nav) {
    const editor = nav.id === 'mainNav';
    // Some pages contain a separate whoami display; preserve that owned node.
    const identity = Array.from(nav.children).filter(node => node.id === 'whoami');
    nav.replaceChildren(...identity);
    for (const group of MENU) {
      const details = document.createElement('details');
      if (editor && group.editorId) {
        details.id = group.editorId;
        details.className = 'hidden';
      }
      const summary = document.createElement('summary');
      summary.textContent = group.title;
      const panel = document.createElement('div');
      panel.className = 'global-nav-actions';
      for (const [label, path, editorAction] of group.links) {
        if (editor && editorAction && !editorAction.linkId) {
          const button = document.createElement('button');
          const {id, ...data} = editorAction;
          if (id) button.id = id;
          Object.assign(button.dataset, data);
          button.type = 'button';
          button.className = 'global-nav-link';
          button.textContent = label;
          panel.appendChild(button);
        } else {
          const link = makeLink(label, path, 'global-nav-link');
          if (editor && editorAction?.linkId) link.id = editorAction.linkId;
          if (link.getAttribute('aria-current')) summary.className = 'current-group';
          panel.appendChild(link);
        }
      }
      details.append(summary, panel);
      nav.appendChild(details);
    }
    for (const {id, label, path} of PAGE_LINKS) {
      const link = makeLink(label, path, 'global-nav-direct');
      if (editor) link.id = id;
      nav.appendChild(link);
    }
    if (!editor && !document.getElementById('reportLoginLink')) {
      nav.appendChild(makeLink('SRAF 帳號／登入', '/editor', 'global-nav-direct'));
    }
  }
  const navs = Array.from(document.querySelectorAll('.global-tree-nav'));
  const supportsHover = typeof window.matchMedia === 'function' &&
    window.matchMedia('(hover: hover)').matches;
  for (const nav of navs) {
    renderShared(nav);
    const menus = Array.from(nav.querySelectorAll(':scope > details'));
    const closeTimers = new WeakMap();
    const openTimers = new WeakMap();
    const cancelClose = (menu) => {
      window.clearTimeout(closeTimers.get(menu));
      window.clearTimeout(openTimers.get(menu));
      closeTimers.delete(menu);
      openTimers.delete(menu);
    };
    const closeMenus = (except) => menus.forEach((menu) => {
      if (menu !== except) { cancelClose(menu); menu.open = false; }
    });
    const fitPanel = (menu) => {
      const panel = menu.lastElementChild;
      const maximumLeft = document.documentElement.clientWidth - panel.offsetWidth - 12;
      const left = menu.getBoundingClientRect().left;
      panel.style.setProperty('--global-nav-offset', `${Math.max(12, Math.min(left, maximumLeft)) - left}px`);
    };
    for (const menu of menus) {
      menu.addEventListener('mouseenter', () => {
        if (!supportsHover) return;
        cancelClose(menu);
        if (!menu.open) openTimers.set(menu, window.setTimeout(() => { menu.open = true; }, 180));
      });
      menu.firstElementChild.addEventListener('click', () => cancelClose(menu));
      menu.addEventListener('toggle', () => {
        if (menu.open) { closeMenus(menu); fitPanel(menu); }
      });
      menu.addEventListener('mouseleave', () => {
        if (!supportsHover) return;
        cancelClose(menu);
        closeTimers.set(menu, window.setTimeout(() => {
          if (!menu.contains(document.activeElement)) menu.open = false;
          closeTimers.delete(menu);
        }, 600));
      });
    }
    window.addEventListener('resize', () => menus.filter(menu => menu.open).forEach(fitPanel));
    nav.addEventListener('sraf:close-navigation', () => closeMenus());
    document.addEventListener('pointerdown', (event) => {
      if (!nav.contains(event.target)) closeMenus();
    });
    nav.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        menus.find(menu => menu.open && menu.contains(event.target))?.firstElementChild.focus();
        closeMenus();
      }
    });
  }
})();
