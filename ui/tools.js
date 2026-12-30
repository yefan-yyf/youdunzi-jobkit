/* 数据与扩展：备份下载 / 恢复、MCP 配置、Chrome 扩展下载、工作台状态。 */
(function () {
  'use strict';

  const MAX_BACKUP_BYTES = 50 * 1024 * 1024;

  const state = {
    token: '',
    data: null,
    loading: false,
    loadingBrowser: false,
    restoreFile: null,
    pendingRestore: null,
    restoring: false,
    restored: false,
    busyDownload: false,
    busyExtension: false,
    toastTimer: null
  };

  function byId(id) {
    return document.getElementById(id);
  }

  const pageAlert = byId('page-alert');
  const pageAlertText = byId('page-alert-text');
  const retryBtn = byId('retry-state-btn');
  const statusBody = byId('status-body');

  const backupScopeLine = byId('backup-scope-line');
  const backupCategories = byId('backup-categories');
  const backupScopeNote = byId('backup-scope-note');
  const downloadBackupBtn = byId('download-backup-btn');
  const restoreFileInput = byId('restore-file');
  const restoreFileInfo = byId('restore-file-info');
  const restoreBtn = byId('restore-btn');
  const backupFeedback = byId('backup-feedback');
  const latestBackupBox = byId('latest-backup');
  const backupHistoryBox = byId('backup-history');
  const backupHistoryList = byId('backup-history-list');
  const restoreResultBox = byId('restore-result');
  const reloadBar = byId('reload-bar');
  const reloadBtn = byId('reload-btn');

  const mcpCommand = byId('mcp-command');
  const mcpConfig = byId('mcp-config');
  const mcpMeta = byId('mcp-meta');
  const mcpTools = byId('mcp-tools');

  const extensionVersion = byId('extension-version');
  const extensionDir = byId('extension-dir');
  const downloadExtensionBtn = byId('download-extension-btn');

  const browserStateBadge = byId('browser-state-badge');
  const sitesList = byId('sites-list');

  const restoreDialog = byId('restore-dialog');
  const dialogFile = byId('restore-dialog-file');
  const dialogSize = byId('restore-dialog-size');
  const dialogMode = byId('restore-dialog-mode');
  const dialogWarning = byId('restore-dialog-warning');
  const restoreCancelBtn = byId('restore-cancel-btn');
  const restoreConfirmBtn = byId('restore-confirm-btn');

  const toastEl = byId('toast');

  /* ---------- 基础工具 ---------- */

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function errorMessage(err) {
    if (err && err.message) return String(err.message);
    return String(err || '未知错误');
  }

  function formatNumber(value) {
    const n = Number(value);
    if (!isFinite(n)) return '0';
    try { return n.toLocaleString('zh-CN'); } catch (_err) { return String(n); }
  }

  function formatBytes(value) {
    const n = Number(value);
    if (!isFinite(n) || n < 0) return '—';
    if (n < 1024) return Math.round(n) + ' B';
    if (n < 1024 * 1024) {
      const kb = n / 1024;
      return (kb >= 100 ? kb.toFixed(0) : kb.toFixed(1)) + ' KB';
    }
    const mb = n / (1024 * 1024);
    return (mb >= 100 ? mb.toFixed(0) : mb.toFixed(1)) + ' MB';
  }

  function formatDateTime(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    try {
      return d.toLocaleString('zh-CN', {
        year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hour12: false
      });
    } catch (_err) {
      return String(iso);
    }
  }

  function settle(promise) {
    return promise.then(
      (value) => ({ status: 'fulfilled', value: value }),
      (reason) => ({ status: 'rejected', reason: reason })
    );
  }

  async function readJsonOrThrow(response, fallback) {
    let data = null;
    try { data = await response.json(); } catch (_err) { /* 非 JSON */ }
    if (!response.ok || !data) {
      const message = data && (data.error || data.message) ? (data.error || data.message) : ((fallback || '请求失败') + '（HTTP ' + response.status + '）');
      throw new Error(String(message));
    }
    if (data.ok === false) throw new Error(String(data.error || data.message || '请求失败'));
    return data;
  }

  async function fetchJson(url) {
    const response = await fetch(url, { cache: 'no-store' });
    return readJsonOrThrow(response, '读取数据失败');
  }

  function toast(message) {
    toastEl.textContent = message;
    toastEl.classList.add('show');
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () {
      toastEl.classList.remove('show');
    }, 2400);
  }

  function setPageAlert(message) {
    if (!message) {
      pageAlert.hidden = true;
      pageAlertText.textContent = '';
      return;
    }
    pageAlertText.textContent = message;
    pageAlert.hidden = false;
  }

  function showFeedback(kind, message) {
    backupFeedback.hidden = false;
    backupFeedback.className = 'feedback ' + (kind === 'ok' ? 'is-ok' : kind === 'error' ? 'is-error' : 'is-info');
    backupFeedback.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    backupFeedback.textContent = message;
  }

  function hideFeedback() {
    backupFeedback.hidden = true;
    backupFeedback.textContent = '';
    backupFeedback.className = 'feedback';
  }

  /* ---------- 配置与状态读取 ---------- */

  async function getConfigToken() {
    const response = await fetch('/api/config', { cache: 'no-store' });
    const data = await readJsonOrThrow(response, '读取工作台配置失败');
    const token = data && typeof data.capture_token === 'string' ? data.capture_token : '';
    if (!token) throw new Error('工作台配置里没有采集令牌。');
    return token;
  }

  async function loadState() {
    if (state.loading) return;
    state.loading = true;
    retryBtn.disabled = true;
    retryBtn.textContent = '读取中…';
    try {
      const results = await Promise.all([
        settle(getConfigToken()),
        settle(fetchJson('/api/tools/state'))
      ]);
      const configResult = results[0];
      const stateResult = results[1];
      const errors = [];

      if (configResult.status === 'fulfilled') {
        state.token = configResult.value;
      } else {
        state.token = '';
        errors.push('读取工作台令牌失败：' + errorMessage(configResult.reason));
      }

      if (stateResult.status === 'fulfilled') {
        state.data = stateResult.value;
        renderAll(state.data);
      } else {
        state.data = null;
        errors.push('读取工作台状态失败：' + errorMessage(stateResult.reason));
        renderUnavailable();
      }

      if (errors.length) {
        setPageAlert(errors.join(' ') + ' 请确认工作台仍在运行，再点「重新读取」。');
      } else {
        setPageAlert('');
      }
    } catch (err) {
      state.data = null;
      renderUnavailable();
      setPageAlert('读取工作台状态失败：' + errorMessage(err) + ' 请确认工作台仍在运行，再点「重新读取」。');
    } finally {
      state.loading = false;
      retryBtn.disabled = false;
      retryBtn.textContent = '重新读取';
      updateRestoreControls();
      syncDownloadButtons();
    }
  }

  function renderAll(data) {
    renderStatus(data);
    renderBackup(data.backup || {});
    renderMcp(data.mcp || {});
    renderExtension(data.extension || {});
  }

  function renderUnavailable() {
    clear(statusBody);
    statusBody.appendChild(el('div', 'status-empty', '暂时读不到工作台状态。请确认服务仍在运行，再点「重新读取」。'));

    clear(backupCategories);
    backupScopeLine.textContent = '暂时读不到备份范围，请重新读取。';
    backupScopeNote.hidden = true;
    backupScopeNote.textContent = '';
    latestBackupBox.className = 'latest-backup is-empty';
    latestBackupBox.textContent = '暂时读不到最近快照。';
    backupHistoryBox.hidden = true;
    clear(backupHistoryList);

    mcpMeta.textContent = '读取失败 · 请重新读取';
    mcpConfig.textContent = '读取失败，请重新读取后再复制。';
    clear(mcpTools);
    mcpTools.appendChild(el('li', 'mcp-tool-loading', '暂时读不到工具清单。'));

    extensionVersion.textContent = '—';
    extensionDir.textContent = '—';
  }

  /* ---------- 工作台状态 ---------- */

  function renderStatus(data) {
    clear(statusBody);
    const jobs = data.jobs || {};
    const scope = (data.backup && data.backup.scope) || {};
    const resume = data.active_resume;
    const latest = data.backup && data.backup.latest;

    const kpis = el('div', 'status-kpis');
    const kpiJobs = el('div', 'status-kpi');
    kpiJobs.appendChild(el('span', 'status-kpi-num', formatNumber(jobs.total || 0)));
    kpiJobs.appendChild(el('span', 'status-kpi-cap', '个岗位'));
    const kpiFiles = el('div', 'status-kpi');
    kpiFiles.appendChild(el('span', 'status-kpi-num', formatNumber(scope.files || 0)));
    kpiFiles.appendChild(el('span', 'status-kpi-cap', '个文件可备份'));
    kpis.appendChild(kpiJobs);
    kpis.appendChild(kpiFiles);
    statusBody.appendChild(kpis);

    const rows = el('dl', 'status-rows');

    const resumeRow = el('div', 'status-row');
    resumeRow.appendChild(el('dt', null, '当前在线简历'));
    const resumeValue = el('dd');
    if (resume) {
      resumeValue.appendChild(el('strong', null, resume.name || '未命名简历'));
      const sub = [];
      if (resume.status) sub.push(String(resume.status));
      if (resume.updated_at) sub.push(formatDateTime(resume.updated_at));
      if (sub.length) resumeValue.appendChild(el('small', null, sub.join(' · ')));
    } else {
      const link = el('a', 'status-inline-link', '还没有设置，去简历库 →');
      link.href = '/resumes';
      resumeValue.appendChild(link);
    }
    resumeRow.appendChild(resumeValue);
    rows.appendChild(resumeRow);

    const backupRow = el('div', 'status-row');
    backupRow.appendChild(el('dt', null, '最近本地快照'));
    const backupValue = el('dd');
    if (latest) {
      backupValue.appendChild(el('strong', null, latest.name || latest.path || '未命名快照'));
      const sub = [];
      if (latest.bytes !== undefined) sub.push(formatBytes(latest.bytes));
      if (latest.created_at) sub.push(formatDateTime(latest.created_at));
      if (latest.kind) sub.push(latest.kind === 'pre-restore' ? '恢复前快照' : '备份');
      if (sub.length) backupValue.appendChild(el('small', null, sub.join(' · ')));
    } else {
      backupValue.appendChild(el('small', 'status-muted', '还没有本地快照。下载的 zip 请另存到安全位置。'));
    }
    backupRow.appendChild(backupValue);
    rows.appendChild(backupRow);

    const sizeRow = el('div', 'status-row');
    sizeRow.appendChild(el('dt', null, '备份体积'));
    const sizeValue = el('dd');
    if (scope.error) {
      sizeValue.appendChild(el('small', 'status-warn-text', String(scope.error)));
    } else {
      sizeValue.appendChild(el('small', null, formatBytes(scope.bytes || 0) + ' / 上限 ' + formatBytes(scope.limit_bytes || 0)));
    }
    sizeRow.appendChild(sizeValue);
    rows.appendChild(sizeRow);
    statusBody.appendChild(rows);

    const byStatus = Array.isArray(jobs.by_status) ? jobs.by_status : [];
    if (byStatus.length) {
      const tagWrap = el('div', 'status-tags');
      tagWrap.appendChild(el('div', 'status-tags-label', '状态分布'));
      byStatus.forEach(function (item) {
        const pill = el('span', 'status-pill');
        pill.appendChild(el('strong', null, String(item.status || '未分类')));
        pill.appendChild(document.createTextNode(' ' + formatNumber(item.count || 0)));
        tagWrap.appendChild(pill);
      });
      statusBody.appendChild(tagWrap);
    }

    const warnings = Array.isArray(data.warnings) ? data.warnings : [];
    if (warnings.length) {
      const details = el('details', 'status-warnings');
      details.appendChild(el('summary', null, '有 ' + warnings.length + ' 条提醒'));
      const list = el('ul');
      warnings.forEach(function (warning) {
        list.appendChild(el('li', null, String(warning)));
      });
      details.appendChild(list);
      statusBody.appendChild(details);
    }

    if (data.generated_at) {
      statusBody.appendChild(el('div', 'status-generated', '状态读取于 ' + formatDateTime(data.generated_at)));
    }
  }

  /* ---------- 备份范围与快照 ---------- */

  function skippedText(item) {
    if (item && typeof item === 'object') {
      const path = item.path || item.name || '';
      const reason = item.reason ? '（' + item.reason + '）' : '';
      return String(path) + reason;
    }
    return String(item);
  }

  function renderBackup(backup) {
    const scope = backup.scope || {};
    const categories = Array.isArray(scope.categories) ? scope.categories : [];
    clear(backupCategories);

    if (scope.error) {
      backupScopeLine.textContent = '当前数据暂时不能生成备份：' + String(scope.error);
      backupScopeLine.classList.add('is-error');
    } else {
      backupScopeLine.classList.remove('is-error');
      backupScopeLine.textContent = '将备份 ' + formatNumber(scope.files || 0) + ' 个文件，约 ' + formatBytes(scope.bytes || 0) + '（上限 ' + formatBytes(scope.limit_bytes || 0) + '）';
      categories.forEach(function (category) {
        const chip = el('span', 'scope-chip');
        chip.title = String(category.label || category.key || '') + ' · ' + formatBytes(category.bytes || 0);
        chip.appendChild(el('strong', null, String(category.label || category.key || '其他')));
        chip.appendChild(document.createTextNode(' · ' + formatNumber(category.files || 0) + ' 个'));
        backupCategories.appendChild(chip);
      });
    }

    const skipped = Array.isArray(scope.skipped) ? scope.skipped : [];
    if (skipped.length) {
      const names = skipped.slice(0, 2).map(skippedText).join('；');
      backupScopeNote.hidden = false;
      backupScopeNote.textContent = '有 ' + skipped.length + ' 个文件未纳入备份：' + names + (skipped.length > 2 ? ' 等。' : '。');
    } else {
      backupScopeNote.hidden = true;
      backupScopeNote.textContent = '';
    }

    const latest = backup.latest;
    const history = Array.isArray(backup.history) ? backup.history : [];

    if (latest) {
      clear(latestBackupBox);
      latestBackupBox.className = 'latest-backup';
      const label = el('span', 'latest-label', '最近本地快照');
      const name = el('strong', 'latest-name', latest.name || latest.path || '未命名快照');
      const meta = el('span', 'latest-meta', [
        formatBytes(latest.bytes || 0),
        formatDateTime(latest.created_at || ''),
        latest.kind === 'pre-restore' ? '恢复前自动快照' : '备份'
      ].filter(Boolean).join(' · '));
      latestBackupBox.appendChild(label);
      latestBackupBox.appendChild(name);
      latestBackupBox.appendChild(meta);
    } else {
      latestBackupBox.className = 'latest-backup is-empty';
      latestBackupBox.textContent = '还没有本地快照。下载的 zip 交给浏览器保存，不会自动存进工作台；建议另存到网盘或移动硬盘。';
    }

    clear(backupHistoryList);
    if (history.length) {
      backupHistoryBox.hidden = false;
      const summary = backupHistoryBox.querySelector('summary');
      if (summary) summary.textContent = '全部本地快照（' + history.length + '）';
      history.forEach(function (item) {
        const li = el('li', 'history-item');
        li.appendChild(el('strong', null, item.name || item.path || '未命名快照'));
        li.appendChild(el('span', 'history-meta', [
          formatBytes(item.bytes || 0),
          formatDateTime(item.created_at || ''),
          item.kind === 'pre-restore' ? '恢复前快照' : '备份'
        ].filter(Boolean).join(' · ')));
        backupHistoryList.appendChild(li);
      });
    } else {
      backupHistoryBox.hidden = true;
    }
  }

  function syncDownloadButtons() {
    const scope = state.data && state.data.backup && state.data.backup.scope;
    downloadBackupBtn.disabled = !(scope && !scope.error && !state.busyDownload);
    downloadExtensionBtn.disabled = !(state.data && state.data.extension && !state.busyExtension);
  }

  /* ---------- 下载（backup / extension） ---------- */

  function triggerBlobDownload(blob, filename) {
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = filename;
    link.rel = 'noopener';
    link.style.display = 'none';
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(function () { URL.revokeObjectURL(objectUrl); }, 30000);
  }

  function stampNow() {
    const d = new Date();
    const pad = function (n) { return (n < 10 ? '0' : '') + n; };
    return '' + d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '-' +
      pad(d.getHours()) + pad(d.getMinutes()) + pad(d.getSeconds());
  }

  function filenameFromDisposition(value, fallback) {
    if (!value) return fallback;
    const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(value);
    if (star) {
      try { return decodeURIComponent(star[1].trim().replace(/^"|"$/g, '')); } catch (_err) { /* 继续 */ }
    }
    const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(value);
    if (plain) {
      try { return decodeURIComponent(plain[1].trim()); } catch (_err) { return plain[1].trim(); }
    }
    return fallback;
  }

  function safeFilename(name) {
    return String(name || 'download.zip').replace(/[\\/:*?"<>|]/g, '_').slice(0, 180);
  }

  async function downloadBackup() {
    if (state.busyDownload || !state.data) return;
    state.busyDownload = true;
    downloadBackupBtn.textContent = '正在生成备份…';
    syncDownloadButtons();
    hideFeedback();
    try {
      const headers = {};
      if (state.token) headers['X-Jobkit-Token'] = state.token;
      const url = '/api/backup/download' + (state.token ? '?t=' + encodeURIComponent(state.token) : '');
      const response = await fetch(url, { cache: 'no-store', headers: headers });
      if (!response.ok) {
        throw new Error(await readJsonOrThrow(response, '下载备份失败').catch(function (err) { return errorMessage(err); }));
      }
      const contentType = response.headers.get('content-type') || '';
      if (contentType.indexOf('application/json') !== -1) {
        const data = await response.json().catch(function () { return null; });
        throw new Error(data && (data.error || data.message) ? String(data.error || data.message) : '工作台返回了 JSON 而不是 zip 文件，请确认 /api/backup/download 路由已接入。');
      }
      const blob = await response.blob();
      if (!blob.size) throw new Error('工作台返回了空文件。');
      const filename = safeFilename(filenameFromDisposition(response.headers.get('content-disposition'), 'jobkit-backup-' + stampNow() + '.zip'));
      triggerBlobDownload(blob, filename);
      showFeedback('ok', '备份已生成（' + formatBytes(blob.size) + '），浏览器已开始下载。请把 zip 另存到安全的位置。');
    } catch (err) {
      showFeedback('error', '下载备份失败：' + errorMessage(err));
    } finally {
      state.busyDownload = false;
      downloadBackupBtn.textContent = '下载备份 zip';
      syncDownloadButtons();
    }
  }

  async function downloadExtension() {
    if (state.busyExtension || !state.data) return;
    state.busyExtension = true;
    downloadExtensionBtn.textContent = '正在打包扩展…';
    syncDownloadButtons();
    hideFeedback();
    try {
      const headers = {};
      if (state.token) headers['X-Jobkit-Token'] = state.token;
      const url = '/api/extension.zip' + (state.token ? '?t=' + encodeURIComponent(state.token) : '');
      const response = await fetch(url, { cache: 'no-store', headers: headers });
      if (!response.ok) {
        throw new Error(await readJsonOrThrow(response, '下载扩展失败').catch(function (err) { return errorMessage(err); }));
      }
      const contentType = response.headers.get('content-type') || '';
      if (contentType.indexOf('application/json') !== -1) {
        const data = await response.json().catch(function () { return null; });
        throw new Error(data && (data.error || data.message) ? String(data.error || data.message) : '工作台返回了 JSON 而不是 zip 文件，请确认 /api/extension.zip 路由已接入。');
      }
      const blob = await response.blob();
      if (!blob.size) throw new Error('工作台返回了空文件。');
      const version = state.data.extension && state.data.extension.version ? state.data.extension.version : '1.0.0';
      const filename = safeFilename(filenameFromDisposition(response.headers.get('content-disposition'), 'jobkit-extension-v' + version + '.zip'));
      triggerBlobDownload(blob, filename);
      showFeedback('ok', '扩展 zip 已生成（' + formatBytes(blob.size) + '），浏览器已开始下载。解压后在 chrome://extensions 用「加载已解压的扩展程序」加载。');
    } catch (err) {
      showFeedback('error', '下载扩展失败：' + errorMessage(err));
    } finally {
      state.busyExtension = false;
      downloadExtensionBtn.textContent = '下载扩展 zip';
      syncDownloadButtons();
    }
  }

  /* ---------- 恢复 ---------- */

  function selectedMode() {
    const checked = document.querySelector('input[name="restore-mode"]:checked');
    return checked && checked.value === 'replace' ? 'replace' : 'merge';
  }

  function updateRestoreControls() {
    const busy = state.restoring;
    const hasToken = !!state.token;
    restoreBtn.disabled = !state.restoreFile || busy || state.restored || !hasToken;
    restoreBtn.textContent = busy ? '正在恢复…' : '恢复备份…';
    if (busy) restoreBtn.setAttribute('aria-busy', 'true');
    else restoreBtn.removeAttribute('aria-busy');
    restoreFileInput.disabled = busy || state.restored;
    Array.prototype.forEach.call(document.querySelectorAll('input[name="restore-mode"]'), function (radio) {
      radio.disabled = busy || state.restored;
    });
  }

  function handleFileChange() {
    const files = restoreFileInput.files;
    const file = files && files.length ? files[0] : null;
    state.restoreFile = null;

    if (!file) {
      restoreFileInfo.textContent = '尚未选择文件（上限 50MB）';
      updateRestoreControls();
      return;
    }
    if (!/\.zip$/i.test(file.name)) {
      restoreFileInput.value = '';
      restoreFileInfo.textContent = '尚未选择文件（上限 50MB）';
      showFeedback('error', '只接受 .zip 备份文件；当前选择的是：' + file.name);
      updateRestoreControls();
      return;
    }
    if (file.size === 0) {
      restoreFileInput.value = '';
      restoreFileInfo.textContent = '尚未选择文件（上限 50MB）';
      showFeedback('error', '这个文件是空的，不是有效的备份 zip。');
      updateRestoreControls();
      return;
    }
    if (file.size > MAX_BACKUP_BYTES) {
      restoreFileInput.value = '';
      restoreFileInfo.textContent = '尚未选择文件（上限 50MB）';
      showFeedback('error', '这份文件 ' + formatBytes(file.size) + '，超过 50MB 的恢复上限。请选择更小的备份 zip。');
      updateRestoreControls();
      return;
    }

    state.restoreFile = file;
    restoreFileInfo.textContent = file.name + ' · ' + formatBytes(file.size);
    hideFeedback();
    updateRestoreControls();
  }

  function openRestoreDialog() {
    const file = state.restoreFile;
    if (!file || state.restoring || state.restored) return;
    if (!state.token) {
      showFeedback('error', '读取不到工作台的采集令牌，暂时不能恢复。请确认工作台仍在运行，再点「重新读取」。');
      return;
    }
    const mode = selectedMode();
    state.pendingRestore = { file: file, mode: mode };

    dialogFile.textContent = file.name;
    dialogSize.textContent = formatBytes(file.size);
    dialogMode.textContent = mode === 'replace' ? '替换（整体替换备份里出现的范围）' : '合并（覆盖同名文件，保留其它数据）';
    if (mode === 'replace') {
      dialogWarning.className = 'dialog-warning is-replace';
      dialogWarning.textContent = '替换会把备份里出现的范围整体换成备份内容，当前多出来的数据会被移走。恢复前工作台会自动快照当前数据。';
      restoreConfirmBtn.textContent = '确认替换并恢复';
    } else {
      dialogWarning.className = 'dialog-warning is-merge';
      dialogWarning.textContent = '合并会覆盖备份里的同名文件；当前多出来的其它用户数据会保留。恢复前工作台会自动快照当前数据。';
      restoreConfirmBtn.textContent = '确认合并并恢复';
    }

    if (typeof restoreDialog.showModal === 'function') {
      restoreDialog.showModal();
    } else {
      restoreDialog.setAttribute('open', '');
    }
    restoreCancelBtn.focus();
  }

  function arrayBufferToBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    const chunk = 0x8000;
    let binary = '';
    for (let i = 0; i < bytes.length; i += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  function renderRestoreResult(result) {
    clear(restoreResultBox);
    restoreResultBox.hidden = false;

    const modeLabel = result.mode === 'replace' ? '替换' : '合并';
    restoreResultBox.appendChild(el('div', 'restore-result-title', '恢复完成 · ' + modeLabel));

    const stats = el('p', 'restore-result-stats');
    stats.appendChild(el('strong', null, '写入 ' + formatNumber(result.restored_files || 0) + ' 个文件'));
    stats.appendChild(document.createTextNode('，共 ' + formatBytes(result.restored_bytes || 0) + '。'));
    restoreResultBox.appendChild(stats);

    if (result.snapshot && result.snapshot.path) {
      restoreResultBox.appendChild(el('p', 'restore-result-line', '恢复前快照：' + result.snapshot.path + (result.snapshot.bytes !== undefined ? '（' + formatBytes(result.snapshot.bytes) + '）' : '')));
    }

    const skipped = Array.isArray(result.skipped) ? result.skipped : [];
    if (skipped.length) {
      restoreResultBox.appendChild(el('p', 'restore-result-line', '跳过 ' + skipped.length + ' 项：' + skipped.slice(0, 3).map(skippedText).join('；') + (skipped.length > 3 ? ' 等。' : '')));
    }

    const warnings = Array.isArray(result.warnings) ? result.warnings : [];
    if (warnings.length) {
      const details = el('details', 'restore-result-warnings');
      details.appendChild(el('summary', null, warnings.length + ' 条警告'));
      const list = el('ul');
      warnings.forEach(function (warning) {
        list.appendChild(el('li', null, typeof warning === 'string' ? warning : JSON.stringify(warning)));
      });
      details.appendChild(list);
      restoreResultBox.appendChild(details);
    }

    if (result.message) {
      restoreResultBox.appendChild(el('p', 'restore-result-message', String(result.message)));
    }
  }

  async function performRestore(file, mode) {
    if (state.restoring || state.restored) return;
    state.restoring = true;
    updateRestoreControls();
    hideFeedback();
    showFeedback('info', '正在读取文件并恢复，请不要关闭页面…');

    try {
      if (!state.token) throw new Error('读取不到工作台的采集令牌，请先点「重新读取」。');
      if (file.size > MAX_BACKUP_BYTES) throw new Error('文件超过 50MB 的恢复上限。');

      const buffer = await file.arrayBuffer();
      const base64 = arrayBufferToBase64(buffer);

      const response = await fetch('/api/backup/restore', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Jobkit-Token': state.token
        },
        body: JSON.stringify({ token: state.token, mode: mode, data: base64 })
      });

      let text = '';
      try { text = await response.text(); } catch (_err) { /* 忽略 */ }
      let data = null;
      if (text) {
        try { data = JSON.parse(text); } catch (_err) { data = null; }
      }
      if (!response.ok || !data || data.ok === false) {
        const message = data && (data.error || data.message) ? String(data.error || data.message) : '恢复失败（HTTP ' + response.status + '）';
        throw new Error(message);
      }

      state.restored = true;
      renderRestoreResult(data);
      reloadBar.hidden = false;
      showFeedback('ok', data.message ? String(data.message) : '恢复完成。请刷新页面加载新数据。');
      setTimeout(function () {
        try { restoreResultBox.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (_err) { /* 忽略 */ }
      }, 60);
    } catch (err) {
      let message = errorMessage(err);
      if (err && err.name === 'QuotaExceededError') message = '浏览器内存不足，无法读取这么大的备份文件。';
      showFeedback('error', '恢复没有完成：' + message);
    } finally {
      state.restoring = false;
      updateRestoreControls();
    }
  }

  /* ---------- MCP ---------- */

  function renderMcp(mcp) {
    mcpCommand.textContent = mcp.command || 'python3 mcp_server.py';

    let config = mcp.config;
    if (!config || typeof config !== 'object') {
      config = { mcpServers: { jobkit: { command: 'python3', args: [mcp.script || 'mcp_server.py'] } } };
    }
    mcpConfig.textContent = JSON.stringify(config, null, 2);

    const tools = Array.isArray(mcp.tools) ? mcp.tools : [];
    mcpMeta.textContent = String(mcp.transport || 'stdio') + ' · 只读 · ' + tools.length + ' 个工具';

    clear(mcpTools);
    if (!tools.length) {
      mcpTools.appendChild(el('li', 'mcp-tool-loading', '这个版本没有注册工具。'));
      return;
    }
    tools.forEach(function (tool) {
      const li = el('li', 'mcp-tool');
      const name = el('code', 'mcp-tool-name', tool.name || '未命名工具');
      const desc = el('p', 'mcp-tool-desc', tool.description || '');
      li.appendChild(name);
      li.appendChild(desc);
      mcpTools.appendChild(li);
    });
  }

  /* ---------- Chrome 扩展 ---------- */

  function renderExtension(ext) {
    extensionVersion.textContent = 'v' + String(ext.version || '—');
    extensionDir.textContent = ext.directory || '—';
  }

  /* ---------- 多平台登录入口 ---------- */

  async function loadBrowserSites() {
    if (state.loadingBrowser) return;
    state.loadingBrowser = true;
    try {
      const payload = await fetchJson('/api/browser');
      browserStateBadge.className = 'browser-pill ' + (payload.running ? 'is-running' : 'is-stopped');
      if (payload.running) {
        browserStateBadge.textContent = '受控 Chrome 运行中' + (payload.port ? ' · 端口 ' + payload.port : '');
      } else {
        browserStateBadge.textContent = '受控 Chrome 未启动 · 需要时到登录页启动';
      }

      clear(sitesList);
      const sites = Array.isArray(payload.sites) ? payload.sites : [];
      if (!sites.length) {
        sitesList.appendChild(el('li', 'sites-empty', '还没有配置平台登录入口。你仍可到登录页启动受控 Chrome 后自行登录招聘网站。'));
        return;
      }
      sites.forEach(function (site) {
        const li = el('li', 'site-item');
        const link = el('a', 'site-link');
        link.href = '/browser';
        link.appendChild(el('strong', 'site-name', site.name || '招聘平台'));
        if (site.note) link.appendChild(el('small', 'site-note', site.note));
        link.appendChild(el('span', 'site-arrow', '→'));
        li.appendChild(link);
        sitesList.appendChild(li);
      });
    } catch (err) {
      browserStateBadge.className = 'browser-pill is-stopped';
      browserStateBadge.textContent = '暂时读不到受控 Chrome 状态';
      clear(sitesList);
      sitesList.appendChild(el('li', 'sites-empty', '暂时读不到平台入口：' + errorMessage(err) + ' 仍可点下面按钮打开登录页。'));
    } finally {
      state.loadingBrowser = false;
    }
  }

  /* ---------- 复制 ---------- */

  async function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return;
      } catch (_err) { /* 使用降级方案 */ }
    }
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.left = '0';
    area.style.top = '0';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.focus();
    area.select();
    area.setSelectionRange(0, area.value.length);
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (_err) { ok = false; }
    area.remove();
    if (!ok) throw new Error('复制失败');
  }

  async function copyFromButton(button) {
    const targetId = button.getAttribute('data-copy-target');
    const target = targetId ? byId(targetId) : null;
    if (!target) return;
    const text = target.textContent || '';
    if (!text || text.indexOf('正在读取') === 0 || text.indexOf('读取失败') === 0 || text === '—') {
      toast('内容还没读取出来，请稍候再试。');
      return;
    }
    try {
      await copyText(text);
      const original = button.getAttribute('data-original-label') || button.textContent;
      button.setAttribute('data-original-label', original);
      button.textContent = '已复制';
      clearTimeout(button._copyTimer);
      button._copyTimer = setTimeout(function () { button.textContent = original; }, 1500);
      toast('已复制到剪贴板');
    } catch (_err) {
      toast('复制失败，请手动选择文本复制。');
    }
  }

  /* ---------- 事件绑定与启动 ---------- */

  function bindEvents() {
    retryBtn.addEventListener('click', function () { loadState(); });
    downloadBackupBtn.addEventListener('click', downloadBackup);
    downloadExtensionBtn.addEventListener('click', downloadExtension);
    restoreFileInput.addEventListener('change', handleFileChange);
    restoreBtn.addEventListener('click', openRestoreDialog);

    restoreCancelBtn.addEventListener('click', function () {
      state.pendingRestore = null;
      restoreDialog.close('cancel');
    });

    restoreConfirmBtn.addEventListener('click', function () {
      const pending = state.pendingRestore;
      if (!pending || state.restoring) return;
      state.pendingRestore = null;
      restoreDialog.close('confirm');
      performRestore(pending.file, pending.mode);
    });

    restoreDialog.addEventListener('close', function () {
      state.pendingRestore = null;
    });

    reloadBtn.addEventListener('click', function () {
      window.location.reload();
    });

    document.addEventListener('click', function (event) {
      const node = event.target && event.target.closest ? event.target.closest('[data-copy-target]') : null;
      if (!node) return;
      event.preventDefault();
      copyFromButton(node);
    });
  }

  async function init() {
    bindEvents();
    updateRestoreControls();
    await loadState();
    loadBrowserSites();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
