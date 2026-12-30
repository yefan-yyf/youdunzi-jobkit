#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""jobkit_browser — 受控 Chrome 的采集与半自动预填（只用 Python 标准库）。

设计：
- 启动一个独立的 Chrome（专属 --user-data-dir：data/browser-profile），
  登录状态留在本机；不读取、不保存密码。
- 只连接 127.0.0.1 上的 Chrome DevTools 调试端口。
- 只做两件事：读当前页岗位文字；把现有资料填进当前表单。
- **从不点击提交、发送或“立即沟通”**；由你在浏览器里确认后自己操作。
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BROWSER_PORT = 9223
_SESSION_NAME = "browser-session.json"
_PROFILE_NAME = "browser-profile"
_LAUNCH_LOCK = threading.Lock()


class BrowserError(RuntimeError):
    """受控浏览器没启动、连不上，或页面脚本失败。"""

    def __init__(self, message="", code="", can_retry_compat=False):
        super().__init__(message)
        self.code = code
        self.can_retry_compat = bool(can_retry_compat)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _http_json(url: str, method: str = "GET", timeout: float = 1.5):
    req = urllib.request.Request(url, method=method, data=(b"" if method == "PUT" else None))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw.decode("utf-8", "replace"))


def _endpoint(port: int, timeout: float = 0.6) -> bool:
    try:
        v = _http_json(f"http://127.0.0.1:{port}/json/version", timeout=timeout)
        return isinstance(v, dict) and bool(v.get("webSocketDebuggerUrl"))
    except Exception:
        return False


def _port_busy(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False
    finally:
        s.close()


def find_chrome(explicit: str = "") -> str:
    """找一个本机 Chrome / Chromium 的可执行文件。"""
    env = ("JOBKIT_CHROME", "CHROME_PATH")
    cands = []
    if explicit:
        cands.append(explicit)
    for k in env:
        if os.environ.get(k):
            cands.append(os.environ[k])
    if sys.platform == "darwin":
        cands += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            str(Path.home() / "Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]
    elif os.name == "nt":
        for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [
                    os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
                    os.path.join(base, "Chromium", "Application", "chrome.exe"),
                ]
    else:
        for nm in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            p = shutil.which(nm)
            if p:
                cands.append(p)
    for c in cands:
        if c and Path(c).is_file():
            return c
    raise BrowserError("没有找到 Google Chrome / Chromium。请安装 Chrome，或设置环境变量 JOBKIT_CHROME 指向浏览器可执行文件。")


# ---------------------------------------------------------------------------
# 极简 WebSocket + Chrome DevTools Protocol（只连本机，标准库）
# ---------------------------------------------------------------------------

class WS:
    def __init__(self, ws_url: str, timeout: float = 25.0):
        u = urllib.parse.urlsplit(ws_url)
        host = u.hostname or "127.0.0.1"
        port = u.port or 80
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserError("DevTools WebSocket 握手时连接关闭了")
            buf += chunk
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            self.sock.close()
            raise BrowserError("DevTools WebSocket 握手失败（Chrome 的调试端口可能被别的程序占用）")
        self.next_id = 0

    # ---- framing ----
    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise BrowserError("受控浏览器连接断开了（Chrome 被关闭？）")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _recv_frame(self):
        b0, b1 = self._recv_exact(2)
        fin, opcode = bool(b0 & 0x80), b0 & 0x0F
        masked, n = bool(b1 & 0x80), b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._recv_exact(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._recv_exact(8))[0]
        if n > 64 * 1024 * 1024:
            raise BrowserError("DevTools 返回了过大的消息")
        mask = self._recv_exact(4) if masked else None
        data = self._recv_exact(n)
        if mask:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return fin, opcode, data

    def _send_frame(self, opcode: int, payload: bytes = b"") -> None:
        header = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send_json(self, obj) -> None:
        self._send_frame(1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def recv_json(self):
        parts = []
        while True:
            fin, op, data = self._recv_frame()
            if op == 9:  # ping
                self._send_frame(10, data)
                continue
            if op == 8:  # close
                raise BrowserError("受控浏览器连接关闭了")
            if op == 10:
                continue
            if op in (0, 1, 2):
                parts.append(data)
                if fin:
                    break
        raw = b"".join(parts).decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except Exception as e:  # noqa: BLE001
            raise BrowserError("DevTools 返回了无法解析的消息: " + str(e))

    def cmd(self, method: str, params=None):
        self.next_id += 1
        mid = self.next_id
        try:
            self.send_json({"id": mid, "method": method, "params": params or {}})
            while True:
                msg = self.recv_json()
                if msg.get("id") != mid:
                    continue
                if "error" in msg:
                    err = msg.get("error") or {}
                    raise BrowserError("CDP: " + str(err.get("message") or err)[:300])
                return msg.get("result") or {}
        except socket.timeout:
            raise BrowserError("受控浏览器响应超时（Chrome 窗口是否还开着？）")

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


class TabSession:
    """连接一个标签页并收发 CDP 命令。"""

    def __init__(self, ws_url: str):
        self.ws = WS(ws_url)

    def _exc(self, r) -> None:
        ex = r.get("exceptionDetails")
        if not ex:
            return
        desc = (ex.get("exception") or {}).get("description") or ex.get("text") or "页面脚本出错"
        raise BrowserError("页面脚本出错: " + str(desc).replace("\n", " ")[:500])

    def cmd(self, method: str, params=None):
        return self.ws.cmd(method, params)

    def ev(self, expression: str):
        r = self.cmd("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                           "awaitPromise": True})
        self._exc(r)
        return r.get("result", {}).get("value")

    def ev_handle(self, expression: str):
        r = self.cmd("Runtime.evaluate", {"expression": expression, "awaitPromise": False})
        self._exc(r)
        return r.get("result", {}).get("objectId")

    def close(self) -> None:
        self.ws.close()


# ---------------------------------------------------------------------------
# 浏览器生命周期
# ---------------------------------------------------------------------------

def _session_file(data_dir) -> Path:
    return Path(data_dir) / _SESSION_NAME


def get_session(data_dir):
    """返回仍然活着的受控浏览器会话，否则 None。"""
    sess = _read_json(_session_file(data_dir))
    if not isinstance(sess, dict):
        return None
    try:
        port = int(sess.get("port") or 0)
    except Exception:
        return None
    if port and _endpoint(port):
        sess["port"] = port
        return sess
    return None


def _pick_port(preferred: int) -> int:
    for p in range(int(preferred), int(preferred) + 30):
        if not _port_busy(p):
            return p
    raise BrowserError("找不到空闲的本地调试端口（从 %s 起试了 30 个）" % preferred)


def _stability_seconds(headless: bool) -> float:
    """有头模式启动后观察片刻，避免调试端口刚出现就返回、窗口随即崩溃。"""
    if headless:
        return 0.0
    raw = os.environ.get("JOBKIT_CHROME_STABILITY_SECONDS", "").strip()
    if raw:
        try:
            return max(0.0, min(30.0, float(raw)))
        except ValueError:
            pass
    return 6.0


def _chrome_launch_args(chrome: str, profile: Path, port: int, headless: bool, no_sandbox: bool) -> list:
    args = [chrome, "--remote-debugging-port=%d" % port,
            "--user-data-dir=%s" % profile, "--no-first-run", "--no-default-browser-check",
            "--disable-background-mode", "--window-size=1360,920"]
    if headless:
        args += ["--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                 "--disable-crash-reporter", "--disable-breakpad"]
    elif no_sandbox:
        # 某些受限环境（容器 / 受限的终端沙箱）里 Chrome 自己的沙箱或 GPU 进程起不来，
        # 调试端口刚出现、窗口却会在几秒后退出。这里禁用这些可选组件后重试。
        args += ["--no-sandbox", "--disable-gpu", "--disable-crash-reporter", "--disable-breakpad"]
    return args


def _stop_process(proc) -> None:
    try:
        proc.terminate()
    except Exception:
        pass
    try:
        proc.wait(timeout=1.0)
        return
    except Exception:
        pass
    try:
        proc.kill()
        proc.wait(timeout=1.0)
    except Exception:
        pass


def _start_chrome_attempt(chrome: str, profile: Path, port: int, headless: bool,
                          no_sandbox: bool, start_url: str, stability_seconds=None) -> object:
    """启动一次 Chrome；只有调试端口可用且稳定存活才返回进程。"""
    args = _chrome_launch_args(chrome, profile, port, headless, no_sandbox)
    if start_url:
        args.append(start_url)
    kwargs = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            kwargs["startupinfo"] = si
        except Exception:
            pass
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(args, **kwargs)
    except Exception as e:  # noqa: BLE001
        raise BrowserError("启动 Chrome 进程失败: " + str(e))

    deadline = time.monotonic() + 25
    ready = False
    while time.monotonic() < deadline:
        if _endpoint(port, timeout=0.5):
            ready = True
            break
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    if not ready:
        rc = proc.poll()
        _stop_process(proc)
        if rc is not None:
            raise BrowserError("Chrome 未打开调试端口就退出了（退出码 %s）" % rc)
        raise BrowserError("Chrome 没能在 25 秒内打开调试端口（可能启动失败或端口被拦截）")

    stable = _stability_seconds(headless) if stability_seconds is None else max(0.0, float(stability_seconds))
    if stable > 0:
        until = time.monotonic() + stable
        while time.monotonic() < until and proc.poll() is None:
            time.sleep(0.35)
        if proc.poll() is not None or not _endpoint(port, timeout=0.5):
            rc = proc.poll()
            _stop_process(proc)
            raise BrowserError("Chrome 刚打开调试端口就退出了（退出码 %s），窗口未能保持运行" % rc)
    return proc


def ensure_browser(data_dir, preferred_port: int = DEFAULT_BROWSER_PORT, start_url: str = "",
                   headless: bool = False, stability_seconds=None, allow_no_sandbox: bool = False):
    """确保受控 Chrome 在跑；已跑就复用。返回会话 dict（port/pid/...）。"""
    data_dir = Path(data_dir)
    with _LAUNCH_LOCK:
        sess = get_session(data_dir)
        if sess:
            if start_url:
                new_tab(sess["port"], start_url)
            return sess

        chrome = find_chrome()
        profile = data_dir / _PROFILE_NAME
        profile.mkdir(parents=True, exist_ok=True)
        # SEC-05：有头标准模式失败后默认停止并给出诊断，绝不自动降级为 no-sandbox。
        # 兼容模式只能由用户本次明确同意（allow_no_sandbox=True，来自 CLI 参数或页面请求）后启用；
        # 旧的 JOBKIT_CHROME_NO_SANDBOX 环境变量不再隐式跳过标准尝试（避免一次设置后长期降级）。
        # headless 仅用于自动化 / 测试，本身带 no-sandbox。
        compat_requested = bool(allow_no_sandbox)
        attempts = [True] if (headless or compat_requested) else [False]
        errors = []
        proc = None
        port = 0
        used_no_sandbox = False
        for no_sandbox in attempts:
            port = _pick_port(preferred_port)
            try:
                proc = _start_chrome_attempt(chrome, profile, port, headless,
                                             bool(no_sandbox), start_url, stability_seconds)
                used_no_sandbox = bool(no_sandbox)
                break
            except BrowserError as e:
                errors.append(str(e))
                if no_sandbox:
                    raise BrowserError(
                        "Chrome 兼容模式启动失败（已禁用沙箱）：" + errors[-1] + "。"
                        "请关闭已有窗口后重试，或在终端运行 `python3 jobkit.py browser` 查看报错。",
                        code="chrome_compat_failed")
                raise BrowserError(
                    "Chrome 标准安全模式启动失败：" + errors[-1] + "。"
                    "为避免自动降低隔离，本次没有禁用沙箱重试。请先关闭已有 Chrome 窗口、重启终端后再试；"
                    "如仍失败，可在终端运行 `python3 jobkit.py browser --allow-no-sandbox` "
                    "明确允许本次禁用沙箱，或运行 `python3 jobkit.py browser` 查看诊断。",
                    code="chrome_standard_failed", can_retry_compat=True)

        sess = {"port": port, "pid": proc.pid, "profile": str(profile), "started_at": _now(),
                "headless": bool(headless), "chrome": chrome,
                "launch_mode": "no-sandbox" if used_no_sandbox else "standard"}
        if used_no_sandbox:
            sess["sandbox_disabled"] = True
            sess["compat_reason"] = "user_confirmed" if allow_no_sandbox else "headless"
        _write_json(_session_file(data_dir), sess)
        if start_url:
            new_tab(port, start_url)
        return sess


def list_tabs(port: int):
    """列出可通过 CDP 操作的普通页面标签页。"""
    try:
        arr = _http_json(f"http://127.0.0.1:{port}/json/list", timeout=2.0)
    except Exception as e:  # noqa: BLE001
        raise BrowserError("连不上受控浏览器: " + str(e))
    out = []
    for t in arr or []:
        if t.get("type") != "page":
            continue
        url = t.get("url") or ""
        if not url or url.startswith(("chrome://", "chrome-extension://", "devtools://", "edge://", "about:blank")):
            continue
        out.append({"id": t.get("id") or "", "title": t.get("title") or "", "url": url})
    return out


def _tab_info(port: int, tab_id: str):
    try:
        arr = _http_json(f"http://127.0.0.1:{port}/json/list", timeout=2.0)
    except Exception as e:  # noqa: BLE001
        raise BrowserError("连不上受控浏览器: " + str(e))
    for t in arr or []:
        if t.get("id") == tab_id and t.get("type") == "page":
            return t
    raise BrowserError("找不到这个标签页（也许已经关了）。请在招聘平台登录页刷新标签页列表。")


def _tab_session(port: int, tab_id: str) -> TabSession:
    t = _tab_info(port, tab_id)
    ws_url = t.get("webSocketDebuggerUrl") or ""
    if not ws_url:
        raise BrowserError("这个标签页没有可用的调试连接")
    return TabSession(ws_url)


def _browser_ws(port: int) -> WS:
    try:
        ver = _http_json(f"http://127.0.0.1:{port}/json/version", timeout=2.0)
    except Exception as e:  # noqa: BLE001
        raise BrowserError("连不上受控浏览器: " + str(e))
    ws_url = ver.get("webSocketDebuggerUrl") or ""
    if not ws_url:
        raise BrowserError("受控浏览器没有返回调试地址")
    return WS(ws_url)


def new_tab(port: int, url: str):
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise BrowserError("只能打开 http:// 或 https:// 链接")
    ws = _browser_ws(port)
    try:
        r = ws.cmd("Target.createTarget", {"url": url})
    finally:
        ws.close()
    tid = r.get("targetId") or ""
    return {"id": tid, "url": url, "title": ""}


def close_tab(port: int, tab_id: str) -> None:
    ws = _browser_ws(port)
    try:
        ws.cmd("Target.closeTarget", {"targetId": tab_id})
    finally:
        ws.close()


def close_browser(port: int) -> None:
    ws = _browser_ws(port)
    try:
        # Browser.close 往往在关闭连接前不回包；不用等它。
        ws.send_json({"id": 999999, "method": "Browser.close", "params": {}})
    except Exception:
        pass
    finally:
        ws.close()


# ---------------------------------------------------------------------------
# 读当前页
# ---------------------------------------------------------------------------

_SNAPSHOT_JS = r"""
(() => {
  const one = (v) => String(v == null ? "" : v).replace(/\s+/g, " ").trim();
  let heading = "";
  const hs = Array.from(document.querySelectorAll("h1")).filter((e) => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && e.innerText && e.innerText.trim();
  });
  if (hs.length) heading = one(hs[0].innerText).slice(0, 120);
  return {url: location.href, title: document.title || "", heading,
          text: document.body ? document.body.innerText : ""};
})()
"""


def snapshot(port: int, tab_id: str):
    ts = _tab_session(port, tab_id)
    try:
        return ts.ev(_SNAPSHOT_JS) or {}
    finally:
        ts.close()


# ---------------------------------------------------------------------------
# 半自动预填：把资料填进当前可见表单（不点任何按钮）
# ---------------------------------------------------------------------------

FIELD_LABELS = {
    "name": "姓名", "phone": "手机号", "email": "邮箱", "wechat": "微信",
    "city": "城市", "years_experience": "工作年限", "degree": "最高学历",
    "school": "毕业院校", "major": "专业", "expected_salary": "期望薪资",
    "available_from": "到岗时间", "self_intro": "自我介绍",
    "job_title": "应聘岗位", "greeting": "打招呼/留言",
}

# 顺序就是匹配优先级。每个规则：key -> (关键词...), (排除词...)
_RULES = [
    ("phone", ("手机号码", "手机号", "联系电话", "电话号码", "联系方式", "手机", "phone", "mobile", "telephone"),
     ("验证码", "校验码", "captcha", "推荐人", "紧急", "传真", "座机")),
    ("email", ("电子邮箱", "邮箱", "电子邮件", "email", "e-mail"),
     ("验证码", "校验码", "captcha")),
    ("wechat", ("微信号", "微信", "wechat"), ("公众号", "二维码")),
    ("city", ("现居城市", "所在城市", "目前城市", "现居住地", "现居地", "居住城市",
              "期望城市", "意向城市", "期望工作地", "工作城市", "工作地点", "所在地区", "city"),
     ("出生", "籍贯", "户口")),
    ("years_experience", ("工作年限", "工作经验", "从业年限", "experience"), ()),
    ("degree", ("最高学历", "学历", "degree", "education"), ()),
    ("school", ("毕业院校", "毕业学校", "学校", "院校", "school"), ("公司",)),
    ("major", ("所学专业", "专业", "major"), ("技能", "证书", "特长")),
    ("expected_salary", ("期望薪资", "期望月薪", "期望工资", "薪资期望", "期望薪酬", "salary"), ()),
    ("available_from", ("到岗时间", "可到岗", "可入职", "入职时间", "available"), ()),
    ("self_intro", ("自我介绍", "个人简介", "个人优势", "自我评价", "个人总结"), ()),
    ("job_title", ("应聘职位", "应聘岗位", "意向岗位", "申请职位", "意向职位"),
     ("公司", "地点", "城市", "薪资")),
    ("greeting", ("留言", "附言", "给hr", "给 hr", "求职信", "打招呼", "输入消息",
                  "输入文字", "说点什么", "想对", "发消息", "聊天内容", "消息内容"), ()),
    ("name", ("姓名", "真实姓名", "名字", "full name"),
     ("公司", "企业", "单位", "门店", "联系人", "推荐人", "紧急", "家属", "父亲", "母亲",
      "配偶", "英文", "拼音", "昵称", "账号", "用户名", "登录")),
]

# 只有这些 key 才允许填进长文本域 / contenteditable，避免把“工作年限”误填进“工作经历描述”
_LONG_TEXT_KEYS = ("self_intro", "greeting")

_JS_HELPERS = r"""
const __jkOne = (v) => String(v == null ? "" : v).replace(/\s+/g, " ").trim();
const __jkHint = (el) => {
  const bits = [];
  try { if (el.labels) for (const l of el.labels) bits.push(__jkOne(l.innerText)); } catch (e) {}
  for (const a of ["aria-label", "placeholder", "title", "name", "id", "autocomplete", "data-placeholder"]) {
    const v = el.getAttribute(a);
    if (v) bits.push(v);
  }
  const prev = el.previousElementSibling;
  if (prev && prev.textContent && prev.textContent.length < 120) bits.push(__jkOne(prev.textContent));
  const __jkCount = (scope) => scope ? scope.querySelectorAll('input:not([type="hidden"]), textarea, select, [contenteditable="true"]').length : 0;
  const p = el.parentElement;
  if (p && __jkCount(p) === 1) {
    for (const l of p.querySelectorAll(":scope > label, :scope > legend, :scope > .label, :scope > .form-label")) {
      bits.push(__jkOne(l.textContent));
    }
  }
  const q = el.closest(".ant-form-item, .el-form-item, .form-group, .form-item, .field");
  if (q && __jkCount(q) === 1) {
    const l = q.querySelector("label, .ant-form-item-label, .el-form-item__label, .form-label");
    if (l) bits.push(__jkOne(l.textContent));
  }
  return __jkOne(bits.join(" | ")).slice(0, 500);
};
const __jkFields = () => {
  const skipTypes = new Set(["hidden", "submit", "button", "reset", "checkbox", "radio", "file", "password", "image", "range", "color"]);
  const all = Array.from(document.querySelectorAll('input, textarea, select, [contenteditable="true"], [role="textbox"]'));
  const out = [];
  for (const el of all) {
    const tag = el.tagName;
    if (tag === "INPUT") {
      const t = (el.getAttribute("type") || "text").toLowerCase();
      if (skipTypes.has(t)) continue;
    }
    if (el.disabled || el.readOnly === true) continue;
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    out.push(el);
  }
  return out;
};
"""

_COLLECT_JS = "(function(){\n" + _JS_HELPERS + r"""
  return __jkFields().map((el, i) => {
    const tag = el.tagName.toLowerCase();
    let value = "";
    if (tag === "select") {
      value = el.options[el.selectedIndex] ? __jkOne(el.options[el.selectedIndex].textContent) : "";
    } else if (el.isContentEditable) {
      value = __jkOne(el.innerText);
    } else {
      value = __jkOne(el.value);
    }
    const type = (el.getAttribute("type") || "").toLowerCase();
    const item = {index: i, tag, type, hint: __jkHint(el), current: value.slice(0, 160),
                  autocomplete: (el.getAttribute("autocomplete") || "").toLowerCase()};
    if (tag === "select") {
      item.options = Array.from(el.options).map((o) => ({value: o.value, text: __jkOne(o.textContent), disabled: !!o.disabled})).slice(0, 200);
    }
    item.empty = tag === "select" ? (!el.value || /^(请选择|选择|--|select|please)/i.test(value)) : value.length === 0;
    return item;
  });
})()
"""

_APPLY_JS = "(function(payload){\n" + _JS_HELPERS + r"""
  const els = __jkFields();
  const el = els[payload.index];
  if (!el) return {ok: false, reason: "字段位置变了（页面可能刷新了）"};
  const tag = el.tagName.toLowerCase();
  if (tag === "select") {
    const opt = (payload.option_index >= 0) ? el.options[payload.option_index] : null;
    if (!opt) return {ok: false, reason: "下拉选项里没有匹配项"};
    el.selectedIndex = payload.option_index;
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
    return {ok: true, tag};
  }
  el.focus();
  if (el.isContentEditable) {
    el.innerText = payload.value;
    try {
      el.dispatchEvent(new InputEvent("input", {bubbles: true, inputType: "insertText", data: payload.value}));
    } catch (e) {
      el.dispatchEvent(new Event("input", {bubbles: true}));
    }
  } else {
    const proto = tag === "textarea" ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    if (setter) setter.call(el, payload.value); else el.value = payload.value;
    el.dispatchEvent(new Event("input", {bubbles: true}));
    el.dispatchEvent(new Event("change", {bubbles: true}));
  }
  return {ok: true, tag};
})
"""

_FILES_JS = r"""
(() => {
  const one = (v) => String(v == null ? "" : v).replace(/\s+/g, " ").trim();
  return Array.from(document.querySelectorAll('input[type=file]')).map((el, i) => {
    const bits = [];
    try { if (el.labels) for (const l of el.labels) bits.push(one(l.innerText)); } catch (e) {}
    for (const a of ["aria-label", "title", "name", "id", "accept"]) {
      const v = el.getAttribute(a);
      if (v) bits.push(v);
    }
    const p = el.parentElement;
    if (p && p.textContent && p.textContent.length < 150) bits.push(one(p.textContent));
    return {index: i, hint: one(bits.join(" | ")).slice(0, 300), accept: el.getAttribute("accept") || ""};
  });
})()
"""


def _norm(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def _pick_key(field: dict, values: dict):
    """根据字段文字/属性，决定用 application.json 的哪个 key 来填。"""
    hint = (field.get("hint") or "").lower()
    typ = (field.get("type") or "").lower()
    ac = (field.get("autocomplete") or "").lower()
    tag = (field.get("tag") or "").lower()

    if typ == "email" and values.get("email"):
        return "email"
    if typ == "tel" and values.get("phone"):
        return "phone"
    if ac == "name" and values.get("name"):
        return "name"

    for key, pats, bads in _RULES:
        if not values.get(key):
            continue
        if tag not in ("input", "select") and key not in _LONG_TEXT_KEYS:
            continue
        if tag == "select" and key in ("self_intro", "greeting"):
            continue
        if any(b.lower() in hint for b in bads):
            continue
        if any(p.lower() in hint for p in pats):
            return key
    return None


def _option_index(field: dict, key: str, value: str):
    """在 select.options 里给一个值找最合适的选项。找不到返回 -1。"""
    opts = field.get("options") or []
    val = _norm(value)
    if not val:
        return -1
    for i, o in enumerate(opts):
        if o.get("disabled"):
            continue
        if _norm(o.get("value")) == val or _norm(o.get("text")) == val:
            return i
    for i, o in enumerate(opts):
        if o.get("disabled"):
            continue
        t = _norm(o.get("text"))
        if t and (val in t or t in val):
            return i
    if key == "years_experience":
        m = re.search(r"(\d+)", value)
        if m:
            n = int(m.group(1))
            for i, o in enumerate(opts):
                if o.get("disabled"):
                    continue
                t = _norm(o.get("text"))
                mm = re.search(r"(\d+)[-~至到](\d+)", t)
                if mm and int(mm.group(1)) <= n <= int(mm.group(2)):
                    return i
                mm = re.search(r"(\d+)年(以上|及以上|以下)", t)
                if mm:
                    a = int(mm.group(1))
                    if ("以上" in mm.group(2) and n >= a) or ("以下" in mm.group(2) and n <= a):
                        return i
    return -1


def _pick_file(files: list):
    """挑一个“简历附件”文件框；不确定就返回 None。"""
    best, best_score = None, 0
    for f in files:
        h = ((f.get("hint") or "") + " " + (f.get("accept") or "")).lower()
        score = 0
        if any(w in h for w in ("简历", "resume", "cv")): score += 3
        if any(w in h for w in ("附件", "上传简历", "简历上传")): score += 1
        if any(w in (f.get("accept") or "").lower() for w in ("pdf", ".doc", "word")): score += 1
        if any(w in h for w in ("头像", "照片", "avatar", "photo")): score -= 5
        if "image" in (f.get("accept") or "").lower() and "pdf" not in (f.get("accept") or "").lower(): score -= 3
        if score > best_score:
            best, best_score = f, score
    if best:
        return best
    if len(files) == 1:
        h = ((files[0].get("hint") or "") + " " + (files[0].get("accept") or "")).lower()
        if "image" not in h:
            return files[0]
    return None


def _upload_resume(ts: TabSession, pdf_path: str):
    """尝试把简历 PDF 设置到最合适的附件 input，并回读文件名确认。不触发提交。"""
    if not pdf_path:
        return {"status": "none", "reason": "还没有这个岗位的定制简历 PDF（先按 JD 生成再导出 PDF）"}
    p = Path(pdf_path)
    if not p.is_file():
        return {"status": "none", "reason": "定制简历 PDF 文件不存在"}
    try:
        files = ts.ev(_FILES_JS) or []
    except Exception as e:  # noqa: BLE001
        return {"status": "failed", "reason": "找附件框失败: " + str(e)[:160]}
    if not files:
        return {"status": "none", "reason": "页面上没有找到附件上传框"}
    pick = _pick_file(files)
    if not pick:
        return {"status": "none", "reason": "有 %d 个上传框，但看不出哪个是简历附件，没有上传" % len(files)}
    idx = int(pick["index"])
    try:
        ts.cmd("DOM.enable")
        objid = ts.ev_handle("Array.from(document.querySelectorAll('input[type=file]'))[%d]" % idx)
        if not objid:
            return {"status": "failed", "reason": "拿不到附件框对象"}
        ts.cmd("DOM.setFileInputFiles", {"files": [str(p.resolve())], "objectId": objid})
        time.sleep(0.2)
        got = ts.ev("(() => { const el = Array.from(document.querySelectorAll('input[type=file]'))[%d];"
                    " return el && el.files && el.files[0] ? (el.files[0].name || '') : ''; })()" % idx)
        if got:
            return {"status": "uploaded", "name": got}
        return {"status": "failed", "reason": "设置后文件框里仍没有文件"}
    except Exception as e:  # noqa: BLE001
        return {"status": "failed", "reason": str(e)[:200]}


def fill_page(port: int, tab_id: str, values: dict, greeting: str = "",
              job_title: str = "", resume_pdf: str = "") -> dict:
    """把资料填进当前标签页的可见表单；返回报告。绝不按按钮/提交。

    values 通常是 jobkit 的 profile/application.json 内容去掉 _ 开头的说明键。
    greeting/job_title 来自当前岗位，不在 application.json 里。
    """
    values = {k: str(v).strip() for k, v in (values or {}).items()
              if not str(k).startswith("_") and isinstance(v, (str, int, float)) and str(v).strip()}
    if job_title:
        values["job_title"] = job_title
    if greeting:
        values["greeting"] = greeting

    ts = _tab_session(port, tab_id)
    try:
        page_url = ts.ev("location.href") or ""
        page_title = ts.ev("document.title") or ""
        fields = ts.ev(_COLLECT_JS) or []
        report = {
            "page": {"url": page_url, "title": page_title},
            "filled": [], "failed": [], "skipped_existing": 0,
            "skipped_no_value": [], "unmatched_empty": 0,
            "files": {"status": "none", "reason": "未尝试"},
        }
        plan = []
        for f in fields:
            if not f.get("empty"):
                report["skipped_existing"] += 1
                continue
            key = _pick_key(f, values)
            if not key:
                report["unmatched_empty"] += 1
                continue
            if not values.get(key):
                report["skipped_no_value"].append(FIELD_LABELS.get(key, key))
                continue
            payload = {"index": f.get("index"), "value": values.get(key, "")}
            if f.get("tag") == "select":
                oi = _option_index(f, key, values.get(key, ""))
                if oi < 0:
                    report["failed"].append({"key": key, "label": FIELD_LABELS.get(key, key),
                                             "reason": "下拉选项里没有「%s」" % str(values.get(key, ""))[:30]})
                    continue
                payload["option_index"] = oi
            plan.append((f, key, payload))

        for f, key, payload in plan:
            label = FIELD_LABELS.get(key, key)
            try:
                res = ts.ev(_APPLY_JS + "(" + json.dumps(payload, ensure_ascii=False) + ")")
            except Exception as e:  # noqa: BLE001
                report["failed"].append({"key": key, "label": label, "reason": str(e)[:200]})
                continue
            if not res or not res.get("ok"):
                reason = (res or {}).get("reason") or "页面没接受"
                report["failed"].append({"key": key, "label": label, "reason": str(reason)[:200]})
                continue
            time.sleep(0.06)
            try:
                after = ts.ev(_COLLECT_JS) or []
                cur = after[payload["index"]].get("current", "") if payload["index"] < len(after) else ""
            except Exception as e:  # noqa: BLE001
                report["failed"].append({"key": key, "label": label, "reason": "填写后回读失败: " + str(e)[:120]})
                continue
            if cur:
                report["filled"].append({"key": key, "label": label})
            else:
                report["failed"].append({"key": key, "label": label, "reason": "填写后页面又清空了（可能不被这个网站支持）"})

        report["files"] = _upload_resume(ts, resume_pdf)

        try:
            ts.cmd("Page.bringToFront")
        except Exception:
            pass
        return report
    finally:
        ts.close()
