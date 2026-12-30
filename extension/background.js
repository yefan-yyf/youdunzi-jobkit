"use strict";

// 求职工作台 · Chrome 扩展后台（MV3 service worker）
// 用户每次点击扩展图标后，才通过 activeTab 读取当前页可见文字；
// 不自动登录、翻页、点击沟通，也不访问本机工作台以外的任何地址。

const WORKBENCH_ORIGINS = ["http://127.0.0.1:8765", "http://localhost:8765"];
const MAX_TEXT_CHARS = 12000;
const CONFIG_TIMEOUT_MS = 4000;
const CAPTURE_TIMEOUT_MS = 20000;

const PLATFORM_RULES = [
  { pattern: /(^|\.)zhipin\.com$/i, label: "BOSS直聘", source: "BOSS直聘" },
  { pattern: /(^|\.)liepin\.com$/i, label: "猎聘", source: "猎聘" },
  { pattern: /(^|\.)zhaopin\.com$/i, label: "智联招聘", source: "智联招聘" },
  { pattern: /(^|\.)51job\.com$/i, label: "前程无忧", source: "前程无忧" },
  { pattern: /(^|\.)lagou\.com$/i, label: "拉勾", source: "拉勾" },
  { pattern: /(^|\.)linkedin\.com$/i, label: "LinkedIn", source: "LinkedIn" }
];

function hostOf(urlString) {
  try {
    return new URL(String(urlString || "")).hostname.toLowerCase();
  } catch (_error) {
    return "";
  }
}

function isWebUrl(urlString) {
  try {
    const parsed = new URL(String(urlString || ""));
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch (_error) {
    return false;
  }
}

function identifyPlatform(urlString) {
  const host = hostOf(urlString);
  if (!host) return null;
  for (const rule of PLATFORM_RULES) {
    if (rule.pattern.test(host)) return { label: rule.label, source: rule.source };
  }
  return { label: "官网", source: host.replace(/^www\./, "") };
}

async function fetchJson(url, options, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const requestOptions = Object.assign({}, options, {
      signal: controller.signal,
      cache: "no-store",
      credentials: "omit"
    });
    const response = await fetch(url, requestOptions);
    const rawText = await response.text();
    let data = null;
    if (rawText) {
      try {
        data = JSON.parse(rawText);
      } catch (_error) {
        data = null;
      }
    }
    return { response, data };
  } finally {
    clearTimeout(timer);
  }
}

async function getWorkbenchConfig() {
  let lastDetail = "";
  for (const origin of WORKBENCH_ORIGINS) {
    try {
      const { response, data } = await fetchJson(
        origin + "/api/config",
        { method: "GET", headers: { "Accept": "application/json" } },
        CONFIG_TIMEOUT_MS
      );
      if (!response.ok) {
        lastDetail = "HTTP " + response.status;
        continue;
      }
      const token = data && typeof data.capture_token === "string" ? data.capture_token.trim() : "";
      if (!token) {
        lastDetail = "配置里没有采集令牌";
        continue;
      }
      return { origin: origin, token: token };
    } catch (error) {
      lastDetail = error && error.name === "AbortError" ? "连接超时" : "连接失败";
    }
  }
  const wrapped = new Error(
    "连不上本地求职工作台。请先在本机求职工作台目录运行 python3 jobkit.py serve --open，再点一次保存。"
  );
  wrapped.stage = "config";
  wrapped.detail = lastDetail;
  throw wrapped;
}

async function findTargetTab(tabId) {
  if (Number.isInteger(tabId)) {
    try {
      return await chrome.tabs.get(tabId);
    } catch (_error) {
      return null;
    }
  }
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  return tabs && tabs.length ? tabs[0] : null;
}

async function readVisiblePage(tabId) {
  // 这个函数会被序列化注入页面，只能使用页面里存在的 Web API；不要引用外部变量。
  const injection = await chrome.scripting.executeScript({
    target: { tabId: tabId },
    func: () => {
      const rawTitle = (document.title || "").replace(/\s+/g, " ").trim();
      const root = document.body || document.documentElement;
      const rawText = root ? (root.innerText || "") : "";
      const text = rawText
        .replace(/\r\n?/g, "\n")
        .replace(/[ \t]+\n/g, "\n")
        .replace(/\n{3,}/g, "\n\n")
        .trim();
      const maxChars = 12000;
      return {
        url: String(location.href || ""),
        title: rawTitle.slice(0, 300),
        text: text.slice(0, maxChars),
        pageChars: text.length,
        wasTruncated: text.length > maxChars
      };
    }
  });
  const last = Array.isArray(injection) ? injection[injection.length - 1] : null;
  if (!last || !last.result || typeof last.result !== "object") return null;
  return last.result;
}

function failure(stage, message) {
  return { ok: false, stage: stage, error: message };
}

async function captureCurrentTab(tabId) {
  let tab = null;
  try {
    tab = await findTargetTab(tabId);
  } catch (_error) {
    tab = null;
  }
  if (!tab || !Number.isInteger(tab.id)) {
    return failure("tab", "找不到当前标签页。请重新打开扩展弹窗后再试。");
  }

  // 先向本机工作台取令牌；失败时直接提示启动工作台，不读取页面。
  let config;
  try {
    config = await getWorkbenchConfig();
  } catch (error) {
    return failure(error.stage || "config", error.message || "无法读取求职工作台配置。");
  }

  let page = null;
  try {
    page = await readVisiblePage(tab.id);
  } catch (error) {
    return failure(
      "page",
      "无法读取当前页面的文字。Chrome 内置页、扩展商店、本地文件或 PDF 等页面不支持采集，请打开一个普通招聘网页（http / https）后重试。"
    );
  }
  if (!isWebUrl(page && page.url)) {
    return failure("page", "当前页面不是普通网页（仅支持 http / https），无法采集。请打开一个招聘网页后重试。");
  }
  const text = page && typeof page.text === "string" ? page.text.trim().slice(0, MAX_TEXT_CHARS) : "";
  if (!text) {
    return failure("page", "这个页面没有读到可见文字。请等待页面加载完成，或点开岗位详情后再试。");
  }

  const url = page.url;
  const title = (page.title || tab.title || "").trim().slice(0, 300);
  const platform = identifyPlatform(url) || { label: "官网", source: "" };
  const payload = {
    url: url,
    title: title,
    text: text,
    source: platform.source,
    token: config.token
  };

  let result;
  try {
    result = await fetchJson(
      config.origin + "/api/capture",
      {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/json" },
        body: JSON.stringify(payload)
      },
      CAPTURE_TIMEOUT_MS
    );
  } catch (error) {
    if (error && error.name === "AbortError") {
      return failure("capture", "保存超时，工作台没有及时响应。岗位可能还没保存，请稍后重试。");
    }
    return failure("capture", "保存失败：连接不上本地工作台。请确认工作台仍在运行后重试。");
  }

  const { response, data } = result;
  if (!response.ok || !data || data.ok !== true) {
    const serverError = data && typeof data.error === "string" && data.error.trim()
      ? data.error.trim()
      : "工作台返回错误（HTTP " + response.status + "）";
    return failure("capture", serverError);
  }

  const job = data.job && typeof data.job === "object" ? data.job : {};
  const existed = data.existed === true;
  return {
    ok: true,
    existed: existed,
    origin: config.origin,
    platform: platform.label,
    collectedChars: text.length,
    truncated: page.wasTruncated === true,
    job: {
      id: String(job.id || ""),
      title: String(job.title || title),
      company: String(job.company || "")
    }
  };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || message.type !== "JOBKIT_CAPTURE_CURRENT_TAB") return false;

  captureCurrentTab(message.tabId)
    .then((response) => sendResponse(response))
    .catch((error) => {
      const detail = error && error.message ? String(error.message) : "未知错误";
      sendResponse(failure("internal", "扩展内部出错：" + detail.slice(0, 200)));
    });
  return true; // 异步 sendResponse
});
