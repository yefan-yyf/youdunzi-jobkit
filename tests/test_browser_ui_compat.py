"""SEC-05：/browser 标准启动失败不得自动降级；兼容模式需用户明确确认，只重试一次。

前端静态契约测试；动态流程见隔离 Chrome e2e（fetch stub，不接触真实 Chrome / 招聘站）。
"""
import pathlib
import re
import unittest


ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = (ROOT / "ui" / "browser.html").read_text(encoding="utf-8")
JS = (ROOT / "ui" / "browser.js").read_text(encoding="utf-8")


def _block(src, start, end):
    i = src.index(start)
    j = src.index(end, i)
    return src[i:j]


class CompatConfirmationTests(unittest.TestCase):
    def test_standard_failure_shows_explicit_confirm_and_never_auto_retries(self):
        self.assertIn("id=\"browser-compat\"", HTML)
        self.assertIn("role=\"region\"", HTML)
        self.assertIn("aria-labelledby=\"browser-compat-title\"", HTML)
        self.assertIn(">兼容模式启动（需确认）</button>", HTML)
        self.assertIn("--no-sandbox", HTML)
        self.assertIn("降低 Chrome 的沙箱隔离", HTML)
        self.assertIn("失败不会自动重试", HTML)
        start = _block(JS, "async function startBrowser(allowNoSandbox) {", "function bind()")
        # 只允许手动生成按钮带允许标记；没有自动调用 / 递归重试。
        self.assertEqual(JS.count("startBrowser(true)"), 1, "只有兼容模式确认按钮可以 allow=true")
        self.assertEqual(JS.count("startBrowser(false)"), 1, "只有主启动按钮走标准模式")
        self.assertEqual(start.count("startBrowser("), 1, "startBrowser 内部不得自行再调启动")
        self.assertIn("if (!allow && err.canRetryCompat) {", start)
        self.assertIn("showCompatPrompt(msg);", start)
        self.assertIn("if (allow) {", start)
        self.assertIn("不会自动再重试", start)
        self.assertIn("hideCompatPrompt();", start)
        # 标准启动始终发送空对象；只有 allow===true 才带允许字段。
        self.assertIn("body: JSON.stringify(allow ? { allow_no_sandbox: true } : {})", start)
        self.assertEqual(JS.count("allow_no_sandbox: true"), 1)
        self.assertIn("const allow = allowNoSandbox === true;", start)

    def test_can_retry_flag_comes_only_from_backend_true(self):
        api = _block(JS, "async function api(path, options) {", "function showCompatPrompt(")
        self.assertIn("res.ok", api)
        self.assertIn("err.data = data || null;", api)
        self.assertIn("err.canRetryCompat = !!(data && data.can_retry_compat === true);", api)
        # 未知 / 缺失字段不能触发确认框。
        start = _block(JS, "async function startBrowser(allowNoSandbox) {", "function bind()")
        self.assertIn("!allow && err.canRetryCompat", start)

    def test_confirm_prompt_and_cancel_are_accessible_keyboard_controls(self):
        bind = _block(JS, "function bind() {", "init();")
        self.assertIn("$('#browser-compat-start')", bind)
        self.assertIn("$('#browser-compat-cancel')", bind)
        self.assertIn("hideCompatPrompt();", bind)
        self.assertIn("if (start) start.focus();", bind)
        self.assertIn("if (compatBtn) compatBtn.disabled = true;", JS)
        self.assertIn("if (compatBtn) compatBtn.disabled = false;", JS)
        self.assertNotIn("<button type=\"button\" id=\"browser-compat-start\">", HTML)
        self.assertIn("type=\"button\" id=\"browser-compat-start\"", HTML)


class SandboxWarningTests(unittest.TestCase):
    def test_warning_is_persistent_for_no_sandbox_and_visible_on_reload(self):
        self.assertIn("id=\"browser-sandbox-warn\"", HTML)
        self.assertIn("role=\"status\"", HTML)
        self.assertIn("aria-live=\"polite\"", HTML)
        self.assertIn("已禁用沙箱", JS)
        self.assertIn("仅本次启动生效", JS)
        self.assertIn("下次启动仍先尝试标准模式", JS)
        refresh = _block(JS, "async function refreshStatus() {", "async function startBrowser(")
        warn_line = refresh.index("renderSandboxWarning(data);")
        early_return = refresh.index("if (!data.running) {")
        self.assertLess(warn_line, early_return, "未运行时也要先清掉旧警示；运行中才按 launch_mode 显示")
        self.assertIn("data.launch_mode === 'no-sandbox'", JS)
        warn = _block(JS, "function renderSandboxWarning(data)", "function refreshStatus(")
        self.assertIn("data.launch_mode === 'no-sandbox'", warn)
        self.assertIn("data.sandbox_disabled === true", warn)
        self.assertNotIn("data.running", warn, "警示只看启动模式，不因刷新 / 重绘消失")
        self.assertIn("warn.hidden = !disabled;", warn)
        self.assertIn("compat ? ' · 兼容模式' : ''", refresh)
        # 启动成功后立即 refreshStatus，使 no-sandbox 警示马上出现。
        start = _block(JS, "async function startBrowser(allowNoSandbox) {", "function bind()")
        self.assertIn("await refreshStatus();", start)


if __name__ == "__main__":
    unittest.main()
