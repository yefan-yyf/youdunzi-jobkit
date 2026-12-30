(function () {
  "use strict";

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function fmtTime(s) {
    if (!s) return "—";
    var t = String(s).replace("T", " ").replace("+08:00", "");
    return t.slice(0, 16);
  }

  // ------------------------------------------------------------ 简历照片
  // 照片只保存到本机底稿库；这里只处理照片元数据，任何照片操作都不编辑简历文字，
  // 也不把照片放进 structured / online_md / AI 请求。
  var PHOTO_TYPES = { "image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WebP" };
  var PHOTO_ACCEPT = "image/jpeg,image/png,image/webp";
  var MAX_PHOTO_BYTES = 5 * 1024 * 1024;
  var PHOTO_LOAD_FAILED = "照片加载失败，可点「更换照片」重试";

  function photoOf(r) {
    return r && r.photo && typeof r.photo === "object" ? r.photo : null;
  }

  function photoMimeLabel(mime) {
    return PHOTO_TYPES[String(mime || "").toLowerCase()] || "图片";
  }

  function fmtBytes(n) {
    n = Number(n) || 0;
    if (n >= 1024 * 1024) {
      var mb = n / (1024 * 1024);
      return (mb >= 10 ? mb.toFixed(0) : String(Math.round(mb * 10) / 10)) + " MB";
    }
    if (n >= 1024) return Math.round(n / 1024) + " KB";
    return n + " B";
  }

  function photoUrl(r) {
    var p = photoOf(r);
    if (!p) return "";
    var base = p.url;
    if (typeof base !== "string" || base.indexOf("/api/resumes/photo/") !== 0) {
      base = "/api/resumes/photo/" + encodeURIComponent(r.id);
    }
    return base + "?t=" + encodeURIComponent(state.token) + "&v=" + encodeURIComponent(p.sha256 || "");
  }

  function photoFrameHtml(r, large) {
    var p = photoOf(r);
    var name = r.name || "未命名简历";
    var cls = "rs-photo-frame" + (large ? " is-large" : "");
    if (p) {
      return '<div class="' + cls + '">' +
        '<img class="rs-photo-img" src="' + esc(photoUrl(r)) + '" alt="「' + esc(name) + '」的简历照片" loading="lazy" decoding="async">' +
        '<span class="rs-photo-fallback" role="status" hidden>' + esc(PHOTO_LOAD_FAILED) + '</span>' +
      '</div>';
    }
    return '<div class="' + cls + ' rs-photo-frame-empty">' +
      '<span class="rs-photo-empty"><span class="rs-photo-empty-ico" aria-hidden="true">＋</span>未上传照片</span>' +
    '</div>';
  }

  function photoCellHtml(r) {
    var p = photoOf(r);
    var inputId = "rs-photo-file-list-" + String(r.id || "resume").replace(/[^a-zA-Z0-9_-]/g, "_");
    return '<div class="rs-photo-cell" data-photo-cell="' + esc(r.id) + '">' +
      photoFrameHtml(r, false) +
      '<div class="rs-photo-ops">' +
        '<input class="rs-photo-input" type="file" id="' + esc(inputId) + '" accept="' + PHOTO_ACCEPT +
          '" data-photo-input="' + esc(r.id) + '" data-photo-scope="list">' +
        '<label class="btn btn-small rs-photo-label" for="' + esc(inputId) + '">' + (p ? "更换照片" : "上传照片") +
          '<span class="rs-photo-sr"> · ' + esc(r.name || "未命名简历") + '</span></label>' +
        (p ? '<button class="btn btn-small btn-danger rs-photo-remove" type="button" data-photo-action="remove" data-photo-id="' +
          esc(r.id) + '">移除照片</button>' : "") +
      '</div>' +
    '</div>';
  }

  function photoMimeOf(file) {
    var t = String((file && file.type) || "").toLowerCase().trim();
    if (t === "image/jpg" || t === "image/pjpeg") return "image/jpeg";
    if (PHOTO_TYPES[t]) return t;
    if (!t) {
      var n = String((file && file.name) || "").toLowerCase();
      if (/\.jpe?g$/.test(n)) return "image/jpeg";
      if (/\.png$/.test(n)) return "image/png";
      if (/\.webp$/.test(n)) return "image/webp";
    }
    return "";
  }

  function validatePhoto(file) {
    if (!file) return "请选择一张照片。";
    if (!photoMimeOf(file)) return "只支持 JPEG、PNG 或 WebP 图片。照片没有变化，请重新选择。";
    if (!file.size) return "这个文件是空的，请重新选择照片。";
    if (file.size > MAX_PHOTO_BYTES) {
      var bytesText = String(file.size).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
      return "照片太大（" + bytesText + " 字节），最大 5MB。照片没有变化，请换一张小一点的照片。";
    }
    return "";
  }

  function cleanReason(msg) {
    return String(msg == null ? "" : msg).replace(/[。.!！；;]+$/, "");
  }

  var toastTimer = 0;
  function toast(text) {
    var el = $("#toast");
    if (!el) return;
    el.textContent = text || "";
    el.classList.add("show");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { el.classList.remove("show"); }, 2600);
  }

  function showMsg(el, html, tone) {
    if (!el) return;
    if (!html) {
      el.hidden = true;
      el.innerHTML = "";
      el.classList.remove("ok", "bad");
      return;
    }
    el.className = (el.classList.contains("resume-page-msg") ? "resume-page-msg " : "ai-result ") + (tone || "");
    el.innerHTML = html;
    el.hidden = false;
  }

  var state = {
    token: "",
    aiConfigured: false,
    aiModel: "",
    list: [],
    activeId: "",
    current: null,
    busy: false,
    struct: null,
    dirty: false
  };

  var GROUP_ORDER = ["intents", "works", "projects", "educations", "awards"];
  var BASIC_FIELDS = [
    { k: "name", label: "姓名", ph: "姓名" },
    { k: "title", label: "个人定位", ph: "例如：抖音电商运营主管", span: 2 },
    { k: "phone", label: "电话", ph: "手机号" },
    { k: "email", label: "邮箱", ph: "name@example.com" },
    { k: "city", label: "所在城市", ph: "上海" },
    { k: "years", label: "工作年限", ph: "8 年" },
    { k: "wechat", label: "微信", ph: "可选" },
    { k: "links", label: "作品 / 主页", ph: "链接，可选", span: 2 },
    { k: "extra", label: "补充", ph: "其他基本信息", area: true, span: 3, rows: 2 }
  ];
  var TEXT_FIELDS = [
    { k: "summary", label: "核心优势", ph: "两到四句话，一定要用真实数据和经历。", rows: 4 },
    { k: "skills", label: "专业技能", ph: "例如：千川投放、抖音小店、直播运营、数据分析", rows: 4 },
    { k: "other", label: "其他", ph: "其他需要保留的信息，可选", rows: 2 }
  ];
  var GROUP_FIELDS = {
    intents: [
      { k: "title", label: "期望岗位", ph: "例如：抖音运营主管", span: 2 },
      { k: "city", label: "城市", ph: "上海" },
      { k: "salary", label: "期望薪资", ph: "15-25K" },
      { k: "job_type", label: "工作类型", ph: "全职" },
      { k: "industry", label: "行业", ph: "电商 / 不限" },
      { k: "note", label: "备注", ph: "可写：到岗时间、要不要带团队等", area: true, span: 3, rows: 2 }
    ],
    works: [
      { k: "company", label: "公司名称", ph: "公司名称", span: 2 },
      { k: "title", label: "职位名称", ph: "例如：千川投手 / 运营主管" },
      { k: "industry", label: "所在行业", ph: "例如：电子商务" },
      { k: "start", label: "开始时间", ph: "2024.06" },
      { k: "end", label: "结束时间", ph: "2026.05 或 至今" },
      { k: "content", label: "工作内容", ph: "职责、动作，可分行。只写真实做过的事情。", area: true, span: 3, rows: 5 },
      { k: "skills", label: "技能标签", ph: "例如：千川投放、直播运营", span: 3 },
      { k: "performance", label: "工作业绩", ph: "有数据就写，没有就留空，不要编数字。", area: true, span: 3, rows: 2 }
    ],
    projects: [
      { k: "name", label: "项目名称", ph: "项目名称", span: 2 },
      { k: "role", label: "角色", ph: "例如：项目负责人" },
      { k: "start", label: "开始时间", ph: "2025.01" },
      { k: "end", label: "结束时间", ph: "2025.03 或 至今" },
      { k: "content", label: "项目内容", ph: "做了什么", area: true, span: 3, rows: 4 },
      { k: "performance", label: "项目成果", ph: "可量化结果；没有证据就留空", area: true, span: 3, rows: 2 }
    ],
    educations: [
      { k: "school", label: "学校", ph: "学校名称", span: 2 },
      { k: "major", label: "专业", ph: "专业" },
      { k: "degree", label: "学历", ph: "例如：大专 / 本科" },
      { k: "start", label: "开始时间", ph: "2012.09" },
      { k: "end", label: "结束时间", ph: "2015.06" },
      { k: "extra", label: "说明", ph: "主修课程等，可选", area: true, span: 3, rows: 2 }
    ],
    awards: [
      { k: "name", label: "证书 / 奖项", ph: "证书或奖项名称", span: 2 },
      { k: "date", label: "时间", ph: "2024.05" },
      { k: "description", label: "说明", ph: "可选", area: true, span: 3, rows: 2 }
    ]
  };
  var GROUP_META = {
    intents: { title: "求职期望", add: "添加一条求职期望", empty: "还没有求职期望。点「添加一条求职期望」写下希望做什么岗位、在哪个城市、期望薪资。" },
    works: { title: "工作经历", add: "添加一段工作经历", empty: "还没有工作经历。每一段任职时间单独一条，公司、职位、起止时间、内容、业绩分开填。" },
    projects: { title: "项目经历", add: "添加一段项目经历", empty: "还没有项目经历。每个项目单独一条。" },
    educations: { title: "教育经历", add: "添加一段教育经历", empty: "还没有教育经历。" },
    awards: { title: "证书与奖项", add: "添加一条证书 / 奖项", empty: "还没有证书或奖项。" }
  };

  function clone(v) { return JSON.parse(JSON.stringify(v)); }

  function blankItem(group) {
    var item = {};
    (GROUP_FIELDS[group] || []).forEach(function (f) { item[f.k] = ""; });
    return item;
  }

  function blankStruct() {
    var s = { version: 1, basics: {}, summary: "", skills: "", other: "" };
    BASIC_FIELDS.forEach(function (f) { s.basics[f.k] = ""; });
    GROUP_ORDER.forEach(function (g) { s[g] = []; });
    return s;
  }

  function normStruct(raw) {
    var s = blankStruct();
    if (!raw || typeof raw !== "object") return s;
    if (raw.basics && typeof raw.basics === "object") {
      Object.keys(s.basics).forEach(function (k) { s.basics[k] = String(raw.basics[k] == null ? "" : raw.basics[k]); });
    }
    ["summary", "skills", "other"].forEach(function (k) { s[k] = String(raw[k] == null ? "" : raw[k]); });
    GROUP_ORDER.forEach(function (g) {
      var arr = Array.isArray(raw[g]) ? raw[g] : [];
      s[g] = arr.filter(function (x) { return x && typeof x === "object"; }).map(function (x) {
        var it = blankItem(g);
        Object.keys(it).forEach(function (k) { it[k] = String(x[k] == null ? "" : x[k]); });
        return it;
      });
    });
    return s;
  }

  function setCurrentResume(resume) {
    state.current = resume || null;
    state.struct = (resume && resume.has_structured !== false && resume.structured)
      ? normStruct(resume.structured) : null;
    state.dirty = false;
  }

  function setByPath(obj, path, value) {
    var p = String(path || "").split(".");
    var cur = obj;
    for (var i = 0; i < p.length - 1; i++) cur = cur[p[i]];
    if (cur) cur[p[p.length - 1]] = value;
  }

  async function readResponse(res) {
    var data;
    try { data = await res.json(); }
    catch (e) { throw new Error("服务器返回格式不对（HTTP " + res.status + "）"); }
    if (!res.ok || data.ok === false) {
      throw new Error((data && (data.error || data.message)) || ("请求失败（HTTP " + res.status + "）"));
    }
    return data;
  }

  async function apiGet(path) {
    var res = await fetch(path, { cache: "no-store" });
    return readResponse(res);
  }

  async function apiPost(path, payload) {
    var res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Jobkit-Token": state.token },
      body: JSON.stringify(payload || {})
    });
    return readResponse(res);
  }

  function applyLibrary(lib) {
    lib = lib || {};
    state.list = lib.resumes || [];
    state.activeId = lib.active_id || "";
    if (state.current && !state.list.some(function (r) { return r.id === state.current.id; })) {
      state.current = null;
      state.struct = null;
      state.dirty = false;
    }
    if (!state.activeId && state.list.length) state.activeId = "";
    renderList();
    renderEditor();
  }

  function stateLabel(r) {
    if (r.parse_error && r.status !== "parsed") return "上次拆分失败";
    return r.status_label || "在线简历";
  }

  function renderList() {
    var listEl = $("#resume-list");
    var countEl = $("#count-pill");
    if (!listEl) return;
    if (!state.list.length) {
      listEl.innerHTML = '<div class="placeholder">还没有在线简历。上传第一份后，AI 可以帮你拆成可编辑的在线简历。<br><span class="field-hint">也可以先到 <a href="/ai">AI 设置</a> 配置模型；不配置也能先上传并手动编辑。</span></div>';
      if (countEl) countEl.textContent = "0 份";
      return;
    }
    if (countEl) countEl.textContent = state.list.length + " 份" + (state.activeId ? " · 已设当前" : "");
    listEl.innerHTML = state.list.map(function (r) {
      var active = r.id === state.activeId;
      var n = (r.online_chars || 0) + " 字";
      var hasPhoto = !!photoOf(r);
      return '<article class="resume-item' + (active ? " current" : "") + '" data-resume-id="' + esc(r.id) + '">' +
        photoCellHtml(r) +
        '<div class="resume-item-main">' +
          '<div class="resume-item-title"><b>' + esc(r.name || "未命名简历") + '</b>' +
            (active ? '<span class="resume-badge">当前底稿</span>' : "") +
            '<span class="resume-badge plain">' + esc(stateLabel(r)) + '</span></div>' +
          '<div class="resume-item-meta">' + esc(r.source_filename || "—") + " · 原文 " + (r.chars || 0) +
            " 字 · 在线 " + n + (r.module_count ? " · " + r.module_count + " 条模块" : "") +
            (r.has_structured === false ? " · 待重新拆分" : "") +
            " · 照片 " + (hasPhoto ? "已上传" : "未上传") +
            " · 更新 " + fmtTime(r.updated_at) + '</div>' +
          '<div class="resume-snippet">' + esc(r.snippet || "（还没有正文）") + '</div>' +
          '<p class="rs-photo-msg" data-photo-msg="' + esc(r.id) + '" role="status" aria-live="polite" hidden></p>' +
        '</div>' +
        '<div class="resume-item-actions">' +
          '<button class="btn btn-small" type="button" data-resume-action="edit" data-id="' + esc(r.id) + '">打开 / 编辑</button>' +
          (active ? "" : '<button class="btn btn-small" type="button" data-resume-action="activate" data-id="' + esc(r.id) + '">设为当前</button>') +
          '<button class="btn btn-small btn-danger" type="button" data-resume-action="delete" data-id="' + esc(r.id) + '">删除</button>' +
        '</div>' +
      '</article>';
    }).join("");
    syncPhotoControls();
  }

  // 照片面板与操作：只合并照片元数据，绝不调用 setCurrentResume / applyLibrary / renderEditor，
  // 这样当前 dirty 的编辑区（state.struct、state.current.name、输入焦点）不会被照片响应覆盖。
  function findPhotoResume(id) {
    if (state.current && state.current.id === id) return state.current;
    for (var i = 0; i < state.list.length; i++) {
      if (state.list[i].id === id) return state.list[i];
    }
    return null;
  }

  function findPhotoMsg(id, fromEditor) {
    var scope = fromEditor ? $("#editor-photo") : $("#resume-list");
    var other = fromEditor ? $("#resume-list") : $("#editor-photo");
    var roots = [scope, other];
    for (var r = 0; r < roots.length; r++) {
      if (!roots[r]) continue;
      var els = $$("[data-photo-msg]", roots[r]);
      for (var i = 0; i < els.length; i++) {
        if (els[i].getAttribute("data-photo-msg") === id) return els[i];
      }
    }
    return null;
  }

  function showPhotoMsg(el, text, tone) {
    if (!el) return;
    el.classList.remove("ok", "bad");
    if (!text) {
      el.hidden = true;
      el.textContent = "";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      return;
    }
    el.textContent = text;
    if (tone === "ok") el.classList.add("ok");
    else if (tone === "bad") el.classList.add("bad");
    el.setAttribute("role", tone === "bad" ? "alert" : "status");
    el.setAttribute("aria-live", tone === "bad" ? "assertive" : "polite");
    el.hidden = false;
  }

  function refreshPhotoDirtyHint() {
    var hint = $("#editor-photo .rs-photo-dirty-hint");
    if (hint) hint.hidden = !state.dirty;
  }

  function syncPhotoControls() {
    $$("#resume-list .rs-photo-input, #editor-photo .rs-photo-input").forEach(function (el) { el.disabled = state.busy; });
    $$("#resume-list [data-photo-action], #editor-photo [data-photo-action]").forEach(function (el) { el.disabled = state.busy; });
    $$("#resume-list .rs-photo-label, #editor-photo .rs-photo-label").forEach(function (el) {
      el.classList.toggle("is-disabled", state.busy);
      if (state.busy) el.setAttribute("aria-disabled", "true");
      else el.removeAttribute("aria-disabled");
    });
  }

  function renderEditorPhoto() {
    var wrap = $("#editor-photo");
    if (!wrap) return;
    var cur = state.current;
    if (!cur) {
      wrap.hidden = true;
      wrap.innerHTML = "";
      return;
    }
    wrap.hidden = false;
    var p = photoOf(cur);
    var name = cur.name || "未命名简历";
    var inputId = "rs-photo-file-editor";
    var status = p
      ? ("已上传 · " + photoMimeLabel(p.mime) + " · " + fmtBytes(p.bytes) + (p.updated_at ? " · 更新于 " + fmtTime(p.updated_at) : ""))
      : "尚未上传照片";
    var meta = p && p.filename ? '<p class="rs-photo-meta">文件：' + esc(p.filename) + '</p>' : "";
    wrap.innerHTML =
      '<div class="rs-photo-preview">' + photoFrameHtml(cur, true) + '</div>' +
      '<div class="rs-photo-body">' +
        '<div class="rs-photo-head"><h3>简历照片</h3><span class="rs-photo-local">只存本机</span>' +
          '<span class="rs-photo-state' + (p ? " is-on" : "") + '">' + esc(status) + '</span></div>' +
        '<p class="rs-photo-copy">每份底稿可各存一张照片，只保存在这台电脑本机，<b>不会发给 AI</b>。' +
          '在定制工坊里可以单独选择是否把照片排进简历或导出 PDF；在这里上传、更换或移除照片，<b>都不会改动简历里的文字</b>。</p>' +
        meta +
        '<p class="rs-photo-dirty-hint" hidden>当前有未保存的文字修改：照片操作只更新照片，不会覆盖你正在编辑的文字；改完文字记得点「保存修改」。</p>' +
        '<div class="rs-photo-ops rs-photo-ops-editor">' +
          '<input class="rs-photo-input" type="file" id="' + inputId + '" accept="' + PHOTO_ACCEPT +
            '" data-photo-input="' + esc(cur.id) + '" data-photo-scope="editor">' +
          '<label class="btn' + (p ? "" : " btn-primary") + ' rs-photo-label" for="' + inputId + '">' + (p ? "更换照片" : "上传照片") +
            '<span class="rs-photo-sr"> · ' + esc(name) + '</span></label>' +
          (p ? '<button class="btn btn-danger rs-photo-remove" type="button" data-photo-action="remove" data-photo-id="' +
            esc(cur.id) + '">移除照片</button>' : "") +
        '</div>' +
        '<p class="rs-photo-msg" data-photo-msg="' + esc(cur.id) + '" role="status" aria-live="polite" hidden></p>' +
      '</div>';
    syncPhotoControls();
    refreshPhotoDirtyHint();
  }

  async function photoRequest(url, opts) {
    var res;
    try {
      res = await fetch(url, opts);
    } catch (e) {
      var ne = new Error("网络连接异常");
      ne.network = true;
      throw ne;
    }
    try {
      return await readResponse(res);
    } catch (re) {
      // HTTP 200 但 JSON 损坏时，无法确定服务器是否已经写入，按“不确定”提示刷新核对。
      if (res && res.ok) re.uncertain = true;
      throw re;
    }
  }

  function applyPhotoResult(data, id) {
    var server = data && data.resume;
    var lib = data && data.library;
    if (lib && Array.isArray(lib.resumes)) {
      state.list = lib.resumes;
      if (Object.prototype.hasOwnProperty.call(lib, "active_id")) state.activeId = lib.active_id || "";
    } else {
      state.list = state.list.map(function (r) {
        if (r.id !== id || !server) return r;
        return Object.assign({}, r, {
          photo: server.photo || null,
          has_photo: !!server.has_photo,
          updated_at: server.updated_at || r.updated_at
        });
      });
    }
    if (server && state.current && state.current.id === id) {
      // 只合并照片元数据；state.struct、state.current.name、state.dirty 全部保持原样。
      state.current.photo = server.photo || null;
      state.current.has_photo = !!server.has_photo;
      if (server.updated_at) state.current.updated_at = server.updated_at;
    }
    renderList();
    renderEditorPhoto();
    syncPhotoControls();
    refreshPhotoDirtyHint();
  }

  function focusPhotoInput(id, fromEditor) {
    var roots = [];
    if (fromEditor) roots.push($("#editor-photo"));
    roots.push($("#resume-list"));
    for (var r = 0; r < roots.length; r++) {
      var root = roots[r];
      if (!root) continue;
      var inputs = $$(".rs-photo-input", root);
      for (var i = 0; i < inputs.length; i++) {
        if (inputs[i].getAttribute("data-photo-input") === id) {
          try { inputs[i].focus({ preventScroll: true }); } catch (e) { inputs[i].focus(); }
          return;
        }
      }
    }
  }

  async function uploadPhoto(id, file, fromEditor) {
    if (state.busy) return;
    var resume = findPhotoResume(id);
    if (!resume) {
      showPhotoMsg(findPhotoMsg(id, fromEditor), "找不到这份简历，请刷新页面后再试。", "bad");
      return;
    }
    var mime = photoMimeOf(file);
    var label = resume.name || "未命名简历";
    setBusy(true);
    showPhotoMsg(findPhotoMsg(id, fromEditor), "正在上传并保存照片……", "");
    try {
      // 把原始文件名带给后端（后端会清洗；只作为本机照片的元数据展示，不会发给 AI）。
      var uploadName = (file && file.name) ? String(file.name) : "照片";
      var data = await photoRequest("/api/resumes/photo?id=" + encodeURIComponent(id) + "&filename=" + encodeURIComponent(uploadName), {
        method: "POST",
        headers: { "Content-Type": mime, "X-Jobkit-Token": state.token },
        body: file,
        cache: "no-store"
      });
      if (!data.resume || !photoOf(data.resume)) {
        var ie = new Error("服务器没有返回照片信息");
        ie.uncertain = true;
        throw ie;
      }
      applyPhotoResult(data, id);
      showPhotoMsg(findPhotoMsg(id, fromEditor), "「" + label + "」的照片已保存（只保存在本机，不会发给 AI）。", "ok");
      toast("已保存「" + label + "」的简历照片");
    } catch (e) {
      var reason = cleanReason(e.message);
      var text;
      if (e.network) {
        text = "照片上传失败：网络连接异常，无法确认照片是否已保存。请刷新页面核对照片状态后再试；如仍未保存，请重新上传。";
      } else if (e.uncertain) {
        text = "照片上传失败：" + reason + "。无法确认照片是否已保存，请刷新页面核对后再试。";
      } else {
        text = "照片上传失败：" + reason + "。原照片没有被覆盖，请检查后重试。";
      }
      showPhotoMsg(findPhotoMsg(id, fromEditor), text, "bad");
      toast("照片上传失败，请查看页面提示");
    } finally {
      setBusy(false);
      // 焦点只能在控件解除禁用后恢复，否则浏览器会忽略对禁用 input 的 focus()。
      focusPhotoInput(id, fromEditor);
    }
  }

  async function removePhoto(id, fromEditor) {
    if (state.busy) return;
    var resume = findPhotoResume(id);
    var p = photoOf(resume);
    if (!resume || !p) return;
    var label = resume.name || "未命名简历";
    var ok = window.confirm("移除「" + label + "」的简历照片？\n只移除这张照片，不会改动在线简历的文字；已导出的 PDF 不受影响。如需使用照片，需要重新上传。");
    if (!ok) return;
    setBusy(true);
    showPhotoMsg(findPhotoMsg(id, fromEditor), "正在移除照片……", "");
    try {
      var data = await photoRequest("/api/resumes/photo-remove", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Jobkit-Token": state.token },
        body: JSON.stringify({ id: id }),
        cache: "no-store"
      });
      if (!data.resume || photoOf(data.resume)) {
        var ie = new Error("服务器返回的数据与移除结果不一致");
        ie.uncertain = true;
        throw ie;
      }
      applyPhotoResult(data, id);
      showPhotoMsg(findPhotoMsg(id, fromEditor), "「" + label + "」的照片已移除，在线简历的文字没有改动。如需再次使用，请重新上传。", "ok");
      toast("已移除简历照片");
    } catch (e) {
      var reason = cleanReason(e.message);
      var text;
      if (e.network) {
        text = "移除照片失败：网络连接异常，无法确认照片是否已移除。请刷新页面核对照片状态后再试。";
      } else if (e.uncertain) {
        text = "移除照片失败：" + reason + "。无法确认照片状态，请刷新页面核对后再试。";
      } else {
        text = "移除照片失败：" + reason + "。照片没有被移除，请稍后重试。";
      }
      showPhotoMsg(findPhotoMsg(id, fromEditor), text, "bad");
      toast("移除照片失败，请查看页面提示");
    } finally {
      setBusy(false);
      // 移除成功后按钮/输入会被重建，必须在解除禁用后把焦点还给照片输入。
      focusPhotoInput(id, fromEditor);
    }
  }

  function onPhotoImgError(ev) {
    var img = ev.target;
    if (!img || img.tagName !== "IMG" || !img.classList || !img.classList.contains("rs-photo-img")) return;
    var frame = img.closest ? img.closest(".rs-photo-frame") : null;
    if (!frame) return;
    img.hidden = true;
    frame.classList.add("is-broken");
    var fb = frame.querySelector(".rs-photo-fallback");
    if (fb) fb.hidden = false;
  }

  function bindPhotoRoot(root, fromEditor) {
    root.addEventListener("change", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute || !t.hasAttribute("data-photo-input")) return;
      var id = t.getAttribute("data-photo-input");
      var file = t.files && t.files[0];
      t.value = "";
      if (!file || state.busy) return;
      var bad = validatePhoto(file);
      if (bad) {
        showPhotoMsg(findPhotoMsg(id, fromEditor), bad, "bad");
        // 选中文件后浏览器可能因清空 input.value 丢失焦点；把焦点还给同一照片控件，方便键盘重选。
        focusPhotoInput(id, fromEditor);
        return;
      }
      uploadPhoto(id, file, fromEditor);
    });
    root.addEventListener("click", function (ev) {
      var b = ev.target && ev.target.closest ? ev.target.closest("[data-photo-action]") : null;
      if (!b) return;
      if (b.getAttribute("data-photo-action") === "remove") removePhoto(b.getAttribute("data-photo-id"), fromEditor);
    });
    root.addEventListener("error", onPhotoImgError, true);
  }

  function updateAiCopy() {
    var pill = $("#ai-state");
    if (pill) {
      pill.textContent = state.aiConfigured ? ("AI 已配置 · " + (state.aiModel || "模型")) : "AI 未配置";
      pill.classList.toggle("ok", state.aiConfigured);
      pill.classList.toggle("warn", !state.aiConfigured);
    }
    var hint = $("#import-hint");
    if (hint) {
      hint.innerHTML = state.aiConfigured
        ? "已配置 AI。默认不外发：不勾选「上传后同时用 AI 拆分原文」时，只在本机保存原文，不调用 AI；勾选并点「上传简历」后，本次提取文本和文件名会发送给上方显示的模型接口。拆分结果请先核对再保存。"
        : '还没有配置 AI：上传后先保存原始文字，你可以手动编辑；也可以到 <a href="/ai">AI 设置</a> 配置后再点「AI 重新拆分原文」。';
    }
    var aiOpt = $("#import-ai-opt");
    if (aiOpt) {
      aiOpt.disabled = state.busy || !state.aiConfigured;
      if (!state.aiConfigured) aiOpt.checked = false;
    }
  }

  function setBusy(busy) {
    state.busy = !!busy;
    var cur = state.current;
    var body = document.body;
    body.classList.toggle("resume-busy", state.busy);
    $$("#import-form input, #import-form button").forEach(function (el) { el.disabled = state.busy; });
    var aiOpt = $("#import-ai-opt");
    if (aiOpt) aiOpt.disabled = state.busy || !state.aiConfigured;
    $$("#module-forms input, #module-forms textarea, #module-forms button").forEach(function (el) { el.disabled = state.busy; });
    $$("#module-forms .rs-drag-handle").forEach(function (el) {
      el.setAttribute("draggable", state.busy ? "false" : "true");
      if (state.busy) el.setAttribute("aria-disabled", "true");
      else el.removeAttribute("aria-disabled");
    });
    ["#save-btn", "#activate-btn", "#reparse-btn", "#delete-btn"].forEach(function (sel) {
      var el = $(sel);
      if (!el) return;
      if (sel === "#reparse-btn") el.disabled = state.busy || !cur || !state.aiConfigured;
      else if (sel === "#activate-btn") el.disabled = state.busy || !cur || state.activeId === cur.id;
      else if (sel === "#save-btn") el.disabled = state.busy || !cur || !state.struct;
      else el.disabled = state.busy || !cur;
    });
    var nameEl = $("#edit-name");
    if (nameEl) nameEl.disabled = state.busy;
    syncPhotoControls();
  }

  function fieldHtml(path, f, value) {
    var id = "rs-" + String(path).replace(/[^a-zA-Z0-9_-]/g, "-");
    var span = f.span && f.span > 1 ? " rs-span-" + f.span : "";
    var h = '<div class="field rs-field' + span + '">' +
      '<label for="' + id + '">' + esc(f.label) + '</label>';
    if (f.area) {
      h += '<textarea id="' + id + '" data-path="' + esc(path) + '" rows="' + (f.rows || 3) +
        '" placeholder="' + esc(f.ph || "") + '" spellcheck="false">' + esc(value || "") + '</textarea>';
    } else {
      h += '<input id="' + id + '" type="text" data-path="' + esc(path) + '" value="' + esc(value || "") +
        '" placeholder="' + esc(f.ph || "") + '" autocomplete="off" spellcheck="false">';
    }
    return h + '</div>';
  }

  function timeText(it) {
    var a = (it.start || "").trim(), b = (it.end || "").trim();
    return a && b ? a + " – " + b : (a || b || "");
  }

  function itemHeading(group, it, i) {
    if (group === "intents") {
      return (it.title || "未填期望岗位") + (it.city ? " · " + it.city : "") + (it.salary ? " · " + it.salary : "");
    }
    if (group === "works") {
      var s = it.company || "未填公司";
      if (it.title) s += " · " + it.title;
      if (timeText(it)) s += " · " + timeText(it);
      return s;
    }
    if (group === "projects") {
      var p = it.name || "未填项目";
      if (it.role) p += " · " + it.role;
      if (timeText(it)) p += " · " + timeText(it);
      return p;
    }
    if (group === "educations") {
      var e = it.school || "未填学校";
      if (it.major) e += " · " + it.major;
      if (it.degree) e += " · " + it.degree;
      return e;
    }
    var a = it.name || "未填证书 / 奖项";
    if (it.date) a += " · " + it.date;
    return a;
  }

  function renderGroupModule(group) {
    var arr = state.struct[group] || [];
    var meta = GROUP_META[group];
    var seq = GROUP_ORDER.indexOf(group) + 2;
    var h = '<section class="rs-module" data-module="' + group + '" aria-labelledby="rs-h-' + group + '">' +
      '<div class="rs-module-head"><div><span class="rs-seq">' + (seq < 10 ? "0" + seq : seq) + '</span>' +
      '<h3 id="rs-h-' + group + '">' + esc(meta.title) + '</h3>' +
      '<span class="rs-count">' + arr.length + ' 条</span></div>' +
      '<button class="btn btn-small" type="button" data-rs-add data-group="' + group + '">+ ' + esc(meta.add) + '</button></div>';
    if (!arr.length) {
      h += '<div class="rs-empty">' + esc(meta.empty) + '</div>';
    }
    arr.forEach(function (it, i) {
      var heading = itemHeading(group, it, i);
      h += '<article class="rs-item" data-rs-group="' + group + '" data-rs-index="' + i + '">' +
        '<div class="rs-item-head"><div class="rs-item-lead">' +
        '<span class="rs-drag-handle" draggable="true" tabindex="0" role="button" aria-label="拖动排序：' +
        esc(heading) + '；聚焦后按 ↑ 或 ↓ 键移动" title="按住拖动排序；聚焦后按 ↑ / ↓ 键移动">⋮⋮</span>' +
        '<div class="rs-item-title"><b>' + esc(heading) + '</b>' +
        '<span class="rs-item-no">第 ' + (i + 1) + ' 条</span></div></div>' +
        '<div class="rs-item-ops">' +
          (i > 0 ? '<button class="btn btn-small" type="button" data-rs-move data-group="' + group + '" data-index="' + i + '" data-dir="-1">上移</button>' : "") +
          (i < arr.length - 1 ? '<button class="btn btn-small" type="button" data-rs-move data-group="' + group + '" data-index="' + i + '" data-dir="1">下移</button>' : "") +
          '<button class="btn btn-small btn-danger" type="button" data-rs-del data-group="' + group + '" data-index="' + i + '">删除这条</button>' +
        '</div></div>' +
        '<div class="rs-grid">' +
        (GROUP_FIELDS[group] || []).map(function (f) {
          return fieldHtml(group + "." + i + "." + f.k, f, it[f.k] || "");
        }).join("") +
        '</div></article>';
    });
    if (arr.length) {
      h += '<div class="rs-add-row"><button class="btn btn-small" type="button" data-rs-add data-group="' + group + '">+ ' + esc(meta.add) + '</button></div>';
    }
    return h + '</section>';
  }

  function renderModules() {
    var wrap = $("#module-forms");
    if (!wrap || !state.struct) return;
    stopDrag();
    var s = state.struct;
    var h = '<section class="rs-module" data-module="basics" aria-labelledby="rs-h-basics">' +
      '<div class="rs-module-head"><div><span class="rs-seq">01</span><h3 id="rs-h-basics">基本信息</h3></div></div>' +
      '<div class="rs-grid">' +
      BASIC_FIELDS.map(function (f) { return fieldHtml("basics." + f.k, f, s.basics[f.k] || ""); }).join("") +
      '</div></section>';
    h += GROUP_ORDER.map(renderGroupModule).join("");
    TEXT_FIELDS.forEach(function (f, i) {
      var seq = GROUP_ORDER.length + i + 2;
      h += '<section class="rs-module" data-module="' + f.k + '" aria-labelledby="rs-h-' + f.k + '">' +
        '<div class="rs-module-head"><div><span class="rs-seq">' + (seq < 10 ? "0" + seq : seq) + '</span>' +
        '<h3 id="rs-h-' + f.k + '">' + esc(f.label) + '</h3></div></div>' +
        fieldHtml(f.k, f, s[f.k] || "") + '</section>';
    });
    wrap.innerHTML = h;
  }

  // ------------------------------------------------------------ 条目拖拽 / 键盘排序
  var dragState = null;

  function clearDropMarks() {
    $$("#module-forms .rs-drop-before, #module-forms .rs-drop-after").forEach(function (el) {
      el.classList.remove("rs-drop-before", "rs-drop-after");
    });
  }

  function dropInsertIndex(moduleEl, clientY) {
    var items = $$(".rs-item", moduleEl);
    for (var i = 0; i < items.length; i++) {
      var rect = items[i].getBoundingClientRect();
      if (clientY < rect.top + rect.height / 2) return i;
    }
    return items.length;
  }

  function showDropMark(moduleEl, index) {
    clearDropMarks();
    var items = $$(".rs-item", moduleEl);
    if (!items.length) return;
    if (index >= items.length) items[items.length - 1].classList.add("rs-drop-after");
    else if (index >= 0) items[index].classList.add("rs-drop-before");
  }

  function stopDrag() {
    if (dragState && dragState.item) dragState.item.classList.remove("rs-dragging");
    dragState = null;
    clearDropMarks();
  }

  // 把 from 位置的条目插到原始数组的 insertionIndex 之前（0..length）。
  // insertionIndex === from 或 from + 1 表示原位，不改 state、不标脏。
  function moveItemTo(group, from, insertionIndex) {
    var arr = state.struct && state.struct[group];
    if (!arr || from < 0 || from >= arr.length) return false;
    var to = insertionIndex > from ? insertionIndex - 1 : insertionIndex;
    if (to === from || to < 0 || to >= arr.length) return false;
    var moved = arr.splice(from, 1)[0];
    arr.splice(to, 0, moved);
    markDirty();
    renderModules();
    setBusy(state.busy);
    var handle = $('#module-forms .rs-item[data-rs-group="' + group + '"][data-rs-index="' + to + '"] .rs-drag-handle');
    if (handle) handle.focus();
    toast("已调整「" + GROUP_META[group].title + "」的顺序，记得点击保存");
    return true;
  }

  function refreshDirtyPill() {
    var cur = state.current;
    if (!cur) return;
    var base = (state.activeId === cur.id ? "当前底稿 · " : "") + (cur.status_label || "在线简历");
    var el = $("#editor-state");
    if (el) el.textContent = base + (state.dirty ? " · 有未保存修改" : "");
  }

  function markDirty() {
    if (!state.dirty) state.dirty = true;
    refreshDirtyPill();
    refreshPhotoDirtyHint();
  }

  function renderEditor() {
    var card = $("#editor-card");
    var cur = state.current;
    if (!card) return;
    if (!cur) { card.hidden = true; renderEditorPhoto(); setBusy(state.busy); return; }
    var legacy = cur.has_structured === false;
    if (legacy) state.struct = null;
    else if (!state.struct) state.struct = normStruct(cur.structured);
    card.hidden = false;
    $("#editor-title").textContent = "在线简历 · " + (cur.name || "未命名简历");
    refreshDirtyPill();
    renderEditorPhoto();
    $("#edit-name").value = cur.name || "";
    if (state.struct) renderModules();
    else $("#module-forms").innerHTML = "";
    $("#edit-preview").textContent = cur.online_md || "";
    $("#raw-text").textContent = cur.source_text || "（没有原始文字）";
    $("#edit-meta").textContent = "来源 " + (cur.source_filename || "—") + " · 原文 " + (cur.chars || 0) +
      " 字 · 在线 " + (cur.online_chars || 0) + " 字 · " +
      (legacy ? "旧版数据 · 尚未生成可编辑模块 · " : "") +
      "更新 " + fmtTime(cur.updated_at);
    var err = cur.parse_error ? "上次 AI 拆分失败：" + cur.parse_error : "";
    if (!state.busy) {
      var el = $("#edit-result");
      if (legacy) {
        showMsg(el, "这份简历是旧版导入的文字，还没有可用的模块结构。" +
          "为避免把识别不准的内容写回原文，已暂停模块编辑和保存。<br><br>" +
          "请先点右上的「AI 重新拆分原文」；拆完并核对后再保存。" +
          (state.aiConfigured ? "" : ' 还没有配置 AI：先到 <a href="/ai">AI 设置</a> 配置。'), "bad");
      }
      else if (err) showMsg(el, esc(err) + "。可以点「AI 重新拆分原文」重试。", "bad");
      else if (el && !el.dataset.keep) showMsg(el, "");
    }
    setBusy(state.busy);
  }

  async function loadResume(id, quiet) {
    if (!id) return;
    if (state.dirty) {
      showMsg($("#page-msg"), "当前有未保存的修改。先点「保存修改」，或刷新页面放弃修改后再切换简历。", "bad");
      return;
    }
    try {
      var data = await apiGet("/api/resumes/" + encodeURIComponent(id));
      setCurrentResume(data.resume);
      state.activeId = data.resume.active ? data.resume.id : state.activeId;
      renderList();
      renderEditor();
      if (!quiet) {
        showMsg($("#page-msg"), "");
        var card = $("#editor-card");
        if (card && card.scrollIntoView) card.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    } catch (e) {
      showMsg($("#page-msg"), "读取简历失败：" + esc(e.message), "bad");
    }
  }

  async function activate(id) {
    if (state.busy) return;
    if (state.dirty) {
      showMsg($("#page-msg"), "当前有未保存的修改。先点「保存修改」，或刷新页面放弃修改后再切换当前底稿。", "bad");
      return;
    }
    setBusy(true);
    try {
      var data = await apiPost("/api/resumes/activate", { id: id });
      if (state.current && state.current.id === id) {
        setCurrentResume(data.resume);
      }
      applyLibrary(data.library);
      toast("已设为当前在线简历");
      showMsg($("#page-msg"), "已把「" + esc(data.resume.name) + "」设为当前底稿。岗位详情的「AI 定制简历」会只用这一份。", "ok");
    } catch (e) {
      showMsg($("#page-msg"), "设置失败：" + esc(e.message), "bad");
    } finally { setBusy(false); }
  }

  async function saveCurrent() {
    if (state.busy || !state.current) return;
    if (state.current.has_structured === false) {
      showMsg($("#edit-result"), "这份旧版简历还没有可用的模块结构。请先点「AI 重新拆分原文」，核对后再保存。", "bad");
      return;
    }
    var name = ($("#edit-name").value || "").trim();
    if (!name) { showMsg($("#edit-result"), "简历名称不能为空。", "bad"); return; }
    if (!state.struct) { showMsg($("#edit-result"), "还没有可以保存的简历内容。", "bad"); return; }
    setBusy(true);
    showMsg($("#edit-result"), "正在保存…", "");
    try {
      var data = await apiPost("/api/resumes/save", { id: state.current.id, name: name, structured: state.struct });
      state.list = data.library.resumes;
      state.activeId = data.library.active_id;
      setCurrentResume(data.resume);
      renderList();
      renderEditor();
      showMsg($("#edit-result"), "已保存。改动已写入这份在线简历" +
        (state.activeId === state.current.id ? "，并同步为当前底稿。" : "。"), "ok");
      toast("已保存修改");
    } catch (e) {
      showMsg($("#edit-result"), "保存失败：" + esc(e.message), "bad");
    } finally { setBusy(false); }
  }

  async function parseCurrent(fromImport) {
    if (!state.current) return false;
    if (state.dirty && !window.confirm("AI 重新拆分原文会按原始文字重写当前模块，未保存的修改会丢失。继续？")) return false;
    if (!state.aiConfigured) {
      showMsg($("#edit-result"), '还没有配置 AI 模型，先去 <a href="/ai">AI 设置</a> 配置。', "bad");
      return false;
    }
    if (state.busy) return false;
    var id = state.current.id;
    setBusy(true);
    showMsg($("#edit-result"), "AI 正在把原文拆成在线简历，可能需要半分钟，请稍候……", "");
    var ok = false;
    try {
      var data = await apiPost("/api/resumes/parse", { id: id });
      state.list = data.library.resumes;
      state.activeId = data.library.active_id;
      setCurrentResume(data.resume);
      renderList();
      renderEditor();
      var warns = (data.warnings || []).map(function (w) { return "<li>" + esc(w) + "</li>"; }).join("");
      showMsg($("#edit-result"), "AI 已拆分并回填。请逐项核对数字、时间线和职责，确认后点「保存修改」。" +
        (warns ? "<ul>" + warns + "</ul>" : ""), "ok");
      toast("AI 拆分完成，请检查");
      ok = true;
    } catch (e) {
      showMsg($("#edit-result"), "AI 拆分失败：" + esc(e.message) + "。可以稍后重试；拆分成功前，这份旧版数据不能保存。", "bad");
      try {
        var d = await apiGet("/api/resumes/" + encodeURIComponent(id));
        if (state.current && state.current.id === id) {
          setCurrentResume(d.resume);
          renderEditor();
          showMsg($("#edit-result"), "AI 拆分失败：" + esc(e.message) + "。可以稍后重试；拆分成功前，这份旧版数据不能保存。", "bad");
        }
      } catch (e2) { /* ignore */ }
    } finally {
      setBusy(false);
      if (fromImport && ok) showMsg($("#import-result"), "上传成功，并已用 AI 拆成在线简历。请在下方核对、修改。", "ok");
    }
    return ok;
  }

  async function deleteResume(id) {
    if (state.busy) return;
    if (state.dirty) {
      showMsg($("#page-msg"), "当前有未保存的修改。先点「保存修改」，或刷新页面放弃修改后再删除简历。", "bad");
      return;
    }
    var item = state.list.filter(function (r) { return r.id === id; })[0];
    var label = item ? item.name : id;
    if (!window.confirm("删除「" + label + "」？\n原始文件和在线简历都会从本机删除，不能恢复。")) return;
    setBusy(true);
    try {
      var data = await apiPost("/api/resumes/delete", { id: id });
      if (state.current && state.current.id === id) {
        state.current = null;
        state.struct = null;
        state.dirty = false;
      }
      applyLibrary(data.library);
      renderList();
      if (state.activeId) await loadResume(state.activeId, true);
      else renderEditor();
      toast("已删除这份简历");
      showMsg($("#page-msg"), "已删除「" + esc(label) + "」。", "ok");
    } catch (e) {
      showMsg($("#page-msg"), "删除失败：" + esc(e.message), "bad");
    } finally { setBusy(false); }
  }

  async function onImport(ev) {
    ev.preventDefault();
    if (state.busy) return;
    if (state.dirty) {
      showMsg($("#import-result"), "当前有未保存的修改。先点「保存修改」，或刷新页面放弃修改后再上传新简历。", "bad");
      return;
    }
    var fi = $("#file-input");
    var file = fi && fi.files && fi.files[0];
    if (!file) {
      showMsg($("#import-result"), "先选择一个简历文件（.docx / .pdf / .md / .txt）。", "bad");
      return;
    }
    var display = ($("#name-input").value || "").trim();
    var aiOpt = $("#import-ai-opt");
    var wantAi = !!(aiOpt && aiOpt.checked && state.aiConfigured);
    setBusy(true);
    showMsg($("#import-result"), "正在上传并读取文件……", "");
    try {
      var qs = "?t=" + encodeURIComponent(state.token) + "&filename=" + encodeURIComponent(file.name);
      if (display) qs += "&name=" + encodeURIComponent(display);
      var res = await fetch("/api/resumes/import" + qs, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file
      });
      var data = await readResponse(res);
      state.aiConfigured = !!data.ai_configured;
      state.list = data.library.resumes;
      state.activeId = data.library.active_id;
      setCurrentResume(data.resume);
      updateAiCopy();
      renderList();
      renderEditor();
      fi.value = "";
      $("#name-input").value = "";
      var willAi = wantAi && state.aiConfigured;
      if (aiOpt) aiOpt.checked = false;
      showMsg($("#import-result"), "已上传「" + esc(data.resume.name) + "」" +
        (willAi ? "，正在用 AI 拆成在线简历……" : "。未发送给 AI：原文只保存在本机，可手动编辑，或稍后点「AI 重新拆分原文」。"),
        willAi ? "" : "ok");
      toast("已新增一份在线简历");
      if (willAi) {
        setBusy(false);
        await parseCurrent(true);
      }
    } catch (e) {
      showMsg($("#import-result"), "上传失败：" + esc(e.message), "bad");
    } finally {
      setBusy(false);
    }
  }

  function bind() {
    $("#import-form").addEventListener("submit", onImport);
    $("#edit-name").addEventListener("input", function () {
      if (!state.current) return;
      state.current.name = this.value;
      markDirty();
    });
    $("#module-forms").addEventListener("input", function (ev) {
      var t = ev.target;
      if (!t || !t.getAttribute || !state.struct) return;
      var path = t.getAttribute("data-path");
      if (!path) return;
      setByPath(state.struct, path, t.value);
      markDirty();
    });
    $("#module-forms").addEventListener("click", function (ev) {
      var b = ev.target.closest ? ev.target.closest("button") : null;
      if (!b || state.busy || !state.struct) return;
      var group = b.getAttribute("data-group");
      if (!group || !GROUP_FIELDS[group]) return;
      if (b.hasAttribute("data-rs-add")) {
        state.struct[group].push(blankItem(group));
      } else if (b.hasAttribute("data-rs-del")) {
        if (!window.confirm("删除这一条「" + GROUP_META[group].title + "」记录？保存前可以刷新页面放弃。")) return;
        state.struct[group].splice(parseInt(b.getAttribute("data-index"), 10), 1);
      } else if (b.hasAttribute("data-rs-move")) {
        var i = parseInt(b.getAttribute("data-index"), 10);
        var dir = parseInt(b.getAttribute("data-dir"), 10);
        var j = i + dir;
        var arr = state.struct[group];
        if (j < 0 || j >= arr.length) return;
        var tmp = arr[i]; arr[i] = arr[j]; arr[j] = tmp;
      } else {
        return;
      }
      markDirty();
      renderModules();
      setBusy(state.busy);
    });
    var forms = $("#module-forms");

    // 只有把手能开始拖拽；输入框里选中文字的原生拖拽不设置 dragState，照常工作。
    forms.addEventListener("dragstart", function (ev) {
      if (!state.struct) return;
      var handle = ev.target && ev.target.closest ? ev.target.closest(".rs-drag-handle") : null;
      if (!handle) return;
      var item = handle.closest(".rs-item");
      var group = item ? item.getAttribute("data-rs-group") : "";
      var arr = group ? state.struct[group] : null;
      var from = item ? parseInt(item.getAttribute("data-rs-index"), 10) : -1;
      if (state.busy || !GROUP_FIELDS[group] || !arr || !(from >= 0 && from < arr.length)) {
        ev.preventDefault();
        return;
      }
      dragState = { group: group, index: from, item: item };
      item.classList.add("rs-dragging");
      try {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", group + ":" + from);
        ev.dataTransfer.setDragImage(item, 24, 24);
      } catch (e) { /* 旧浏览器没有这些能力也不影响排序 */ }
    });
    forms.addEventListener("dragover", function (ev) {
      if (!dragState || state.busy || !state.struct) return;
      var moduleEl = ev.target && ev.target.closest ? ev.target.closest(".rs-module") : null;
      if (!moduleEl || moduleEl.getAttribute("data-module") !== dragState.group) {
        clearDropMarks();
        return;
      }
      var idx = dropInsertIndex(moduleEl, ev.clientY);
      if (idx === dragState.index || idx === dragState.index + 1) clearDropMarks();
      else showDropMark(moduleEl, idx);
      ev.preventDefault();
      try { ev.dataTransfer.dropEffect = "move"; } catch (e) {}
    });
    forms.addEventListener("dragleave", function (ev) {
      if (!dragState) return;
      if (!forms.contains(ev.relatedTarget)) clearDropMarks();
    });
    forms.addEventListener("drop", function (ev) {
      if (!dragState || state.busy || !state.struct) return;
      var moduleEl = ev.target && ev.target.closest ? ev.target.closest(".rs-module") : null;
      if (!moduleEl || moduleEl.getAttribute("data-module") !== dragState.group) return;
      ev.preventDefault();
      var group = dragState.group;
      var from = dragState.index;
      var insertion = dropInsertIndex(moduleEl, ev.clientY);
      stopDrag();
      moveItemTo(group, from, insertion);
    });
    forms.addEventListener("dragend", function () { stopDrag(); });
    forms.addEventListener("keydown", function (ev) {
      var handle = ev.target && ev.target.closest ? ev.target.closest(".rs-drag-handle") : null;
      if (!handle || state.busy || !state.struct) return;
      if (ev.key !== "ArrowUp" && ev.key !== "ArrowDown") return;
      if (ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
      var item = handle.closest(".rs-item");
      var group = item ? item.getAttribute("data-rs-group") : "";
      var arr = group && GROUP_FIELDS[group] ? state.struct[group] : null;
      var from = item ? parseInt(item.getAttribute("data-rs-index"), 10) : -1;
      if (!arr || !(from >= 0 && from < arr.length)) return;
      var target = from + (ev.key === "ArrowDown" ? 1 : -1);
      if (target < 0 || target >= arr.length) return;
      ev.preventDefault();
      moveItemTo(group, from, target > from ? target + 1 : target);
    });
    window.addEventListener("beforeunload", function (ev) {
      if (!state.dirty) return;
      ev.preventDefault();
      ev.returnValue = "";
    });
    var photoListRoot = $("#resume-list");
    if (photoListRoot) bindPhotoRoot(photoListRoot, false);
    var photoEditorRoot = $("#editor-photo");
    if (photoEditorRoot) bindPhotoRoot(photoEditorRoot, true);
    $("#resume-list").addEventListener("click", function (ev) {
      var b = ev.target.closest ? ev.target.closest("button[data-resume-action]") : null;
      if (!b) return;
      var id = b.getAttribute("data-id");
      var act = b.getAttribute("data-resume-action");
      if (act === "edit") loadResume(id);
      else if (act === "activate") activate(id);
      else if (act === "delete") deleteResume(id);
    });
    $("#save-btn").addEventListener("click", saveCurrent);
    $("#activate-btn").addEventListener("click", function () {
      if (state.current) activate(state.current.id);
    });
    $("#reparse-btn").addEventListener("click", function () { parseCurrent(false); });
    $("#delete-btn").addEventListener("click", function () {
      if (state.current) deleteResume(state.current.id);
    });
  }

  async function init() {
    try {
      var results = await Promise.all([
        apiGet("/api/config"),
        apiGet("/api/ai/config"),
        apiGet("/api/resumes")
      ]);
      state.token = results[0].capture_token || "";
      state.aiConfigured = !!(results[1].config && results[1].config.configured);
      state.aiModel = (results[1].config && results[1].config.model) || "";
      state.list = results[2].resumes || [];
      state.activeId = results[2].active_id || "";
      updateAiCopy();
      bind();
      renderList();
      setBusy(false);
      if (state.activeId) await loadResume(state.activeId, true);
      else renderEditor();
    } catch (e) {
      showMsg($("#page-msg"), "加载简历库失败：" + esc(e.message), "bad");
    }
  }

  init();
})();
