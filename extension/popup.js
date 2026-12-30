"use strict";

const DEFAULT_ORIGIN = "http://127.0.0.1:8765";
const ALLOWED_ORIGINS = [DEFAULT_ORIGIN, "http://localhost:8765"];
const JOB_ID_PATTERN = /^[A-Za-z0-9_-]{1,120}$/;

const PLATFORM_RULES = [
  { pattern: /(^|\.)zhipin\.com$/i, label: "BOSS直聘" },
  { pattern: /(^|\.)liepin\.com$/i, label: "猎聘" },
  { pattern: /(^|\.)zhaopin\.com$/i, label: "智联招聘" },
  { pattern: /(^|\.)51job\.com$/i, label: "前程无忧" },
  { pattern: /(^|\.)lagou\.com$/i, label: "拉勾" },
  { pattern: /(^|\.)linkedin\.com$/i, label: "LinkedIn" }
];

const state = {
  tab: null,
  saving: false,
  origin: DEFAULT_ORIGIN,
  jobId: ""
};

function el(id) {
  return document.getElementById(id);
}

const titleEl = el("page-title");
const urlEl = el("page-url");
const hintEl = el("page-hint");
const badgeEl = el("platform-badge");
const saveBtn = el("save-btn");
const statusEl = el("status");
const successActionsEl = el("success-actions");
const viewJobBtn = el("view-job-btn");
const toolsBtn = el("open-tools-btn");

function platformLabel(urlString) {
  let host = "";
  try {
    host = new URL(urlString).hostname.toLowerCase();
  } catch (_error) {
    return "官网";
  }
  for (const rule of PLATFORM_RULES) {
    if (rule.pattern.test(host)) return rule.label;
  }
  return "官网";
}

function showStatus(kind, message) {
  statusEl.hidden = false;
  statusEl.className = "status " + (kind === "ok" ? "is-ok" : "is-error");
  statusEl.textContent = message;
}

function hideStatus() {
  statusEl.hidden = true;
  statusEl.className = "status";
  statusEl.textContent = "";
}

function setUnsupported(message) {
  titleEl.textContent = "这个页面不能采集";
  hintEl.textContent = message;
  badgeEl.hidden = true;
  saveBtn.disabled = true;
  successActionsEl.hidden = true;
}

function setSaving(saving) {
  state.saving = saving;
  saveBtn.disabled = saving;
  saveBtn.textContent = saving ? "正在保存…" : "保存当前岗位到工作台";
  if (saving) {
    saveBtn.setAttribute("aria-busy", "true");
  } else {
    saveBtn.removeAttribute("aria-busy");
  }
}

async function init() {
  let tabs = [];
  try {
    tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  } catch (_error) {
    tabs = [];
  }
  if (!tabs || !tabs.length) {
    titleEl.textContent = "没有可采集的标签页";
    setUnsupported("找不到当前标签页。请切换到要采集的招聘网页后，重新打开扩展弹窗。");
    return;
  }

  const tab = tabs[0];
  state.tab = tab;
  const url = String(tab.url || "");
  titleEl.textContent = (tab.title || "（这个页面没有标题）").trim();
  urlEl.textContent = url;
  urlEl.title = url;

  let isWeb = false;
  try {
    const parsed = new URL(url);
    isWeb = parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (_error) {
    isWeb = false;
  }
  if (!isWeb) {
    setUnsupported("仅支持普通招聘网页（http / https）。Chrome 内置页、扩展商店、本地文件或 PDF 等页面无法采集，请打开一个招聘网页后重试。");
    return;
  }

  badgeEl.textContent = platformLabel(url);
  badgeEl.hidden = false;
  hintEl.textContent = "读取当前页面你看到的文字（最多 12000 字），保存到本机工作台。保存前请自己确认这是要投的岗位。";
  saveBtn.disabled = false;
}

async function handleSave() {
  if (state.saving || !state.tab) return;

  setSaving(true);
  hideStatus();
  successActionsEl.hidden = true;
  state.jobId = "";

  let response = null;
  try {
    response = await chrome.runtime.sendMessage({
      type: "JOBKIT_CAPTURE_CURRENT_TAB",
      tabId: state.tab.id
    });
  } catch (_error) {
    response = null;
  }

  setSaving(false);

  if (!response || typeof response !== "object") {
    showStatus("error", "扩展后台没有响应。请关闭并重新打开弹窗；如果仍不行，到 chrome://extensions 重新加载扩展。");
    return;
  }
  if (response.ok !== true) {
    showStatus("error", typeof response.error === "string" && response.error ? response.error : "保存失败，请稍后重试。");
    return;
  }

  if (ALLOWED_ORIGINS.indexOf(response.origin) !== -1) {
    state.origin = response.origin;
  }
  const job = response.job && typeof response.job === "object" ? response.job : {};
  const jobId = String(job.id || "");
  state.jobId = JOB_ID_PATTERN.test(jobId) ? jobId : "";
  const name = String(job.title || "未命名岗位");
  const company = String(job.company || "");

  if (response.existed === true) {
    showStatus("ok", "这条岗位已经在工作台里了：" + name + (company ? " · " + company : "") + "。若这次页面文字更完整，工作台会更新 JD。");
  } else {
    showStatus("ok", "已保存到工作台：" + name + (company ? " · " + company : ""));
  }
  successActionsEl.hidden = !state.jobId;
}

function openJob() {
  if (!state.jobId) return;
  chrome.tabs.create({ url: state.origin + "/job/" + encodeURIComponent(state.jobId) });
}

function openTools() {
  chrome.tabs.create({ url: state.origin + "/tools" });
}

saveBtn.addEventListener("click", () => {
  handleSave();
});

viewJobBtn.addEventListener("click", openJob);

toolsBtn.addEventListener("click", openTools);

init().catch(() => {
  titleEl.textContent = "读取页面信息失败";
  hintEl.textContent = "请关闭弹窗后重试。";
  badgeEl.hidden = true;
  saveBtn.disabled = true;
});
