# -*- coding: utf-8 -*-
"""统一 A 外壳、品牌与功能标题护栏（离线静态检查）。

用户 2026-12-26 确认：保留原路由/功能与安全边界，但全站共用 A 方向侧栏导航，
品牌改为「油墩子求职工作台」并使用本人猫图；各页首屏用紧凑功能标题，不再用营销口号。
"""
import hashlib
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
BRAND = "油墩子求职工作台"
CAT_SHA256 = "ec0ea8e5630b8c5f873b88c4a95e3840c181bfd96c5789000076d03214b18d94"

# 主页 / 分组 / 当前组二级导航 / 顶栏上下文 / H1
PAGES = {
    "index.html": ("岗位管理", "岗位库", "/", ["/", "/evidence", "/trash"], "岗位管理"),
    "search.html": ("找工作", "搜岗位", "/search", ["/search", "/screening", "/platforms"], "搜岗位"),
    "screening.html": ("找工作", "AI 初筛", "/search", ["/search", "/screening", "/platforms"], "AI 初筛"),
    "platforms.html": ("找工作", "多平台补搜", "/search", ["/search", "/screening", "/platforms"], "多平台补搜"),
    "resumes.html": ("简历", "底稿库", "/resumes", ["/resumes", "/review", "/facts"], "在线简历底稿库"),
    "review.html": ("简历", "定制工坊", "/resumes", ["/resumes", "/review", "/facts"], "定制简历工坊"),
    "facts.html": ("简历", "事实账本", "/resumes", ["/resumes", "/review", "/facts"], "事实账本"),
    "tracker.html": ("求职跟进", "跟进工作台", "/tracker", ["/tracker", "/interview", "/funnel"], "跟进工作台"),
    "interview.html": ("求职跟进", "面试准备", "/tracker", ["/tracker", "/interview", "/funnel"], "面试准备"),
    "funnel.html": ("求职跟进", "投递漏斗", "/tracker", ["/tracker", "/interview", "/funnel"], "投递漏斗"),
    "evidence.html": ("岗位管理", "岗位证据", "/", ["/", "/evidence", "/trash"], "岗位证据评分"),
    "trash.html": ("岗位管理", "回收站", "/", ["/", "/evidence", "/trash"], "回收站"),
    "job.html": ("岗位管理", "岗位详情", "/", ["/", "/evidence", "/trash"], "岗位详情"),
    "ai.html": ("设置与工具", "AI 设置", None, ["/ai", "/browser", "/tools", "/onboarding"], "AI 设置"),
    "browser.html": ("设置与工具", "平台登录", None, ["/ai", "/browser", "/tools", "/onboarding"], "平台登录与受控 Chrome"),
    "tools.html": ("设置与工具", "数据与工具", None, ["/ai", "/browser", "/tools", "/onboarding"], "数据与工具"),
    "onboarding.html": ("设置与工具", "新手指引", None, ["/ai", "/browser", "/tools", "/onboarding"], "新手指引"),
}

MAIN_NAV = [("/search", "找工作"), ("/", "岗位管理"), ("/resumes", "简历"), ("/tracker", "求职跟进")]
INDEX_MAIN_NAV = MAIN_NAV
SETTINGS = ["/ai", "/browser", "/tools", "/onboarding"]

# 用户点名的巨大营销标题 + 旧首页被替换的装饰口号。
BANNED_SLOGANS = (
    "每一句事实，都要有一处出处",
    "把做过的事，讲成证据",
    "别凭感觉，看哪一步在转化",
    "把每一次跟进，做成下一步",
    "一份底稿库，每一岗用对的那份",
    "先找一片，再挑合适的",
    "把海投，变成",
    "今天，先看清一条岗位",
    "不替你海投，也不替你下结论",
    "每句话，都有出处",
)


def read(name):
    return (UI / name).read_text(encoding="utf-8")


def strip_tags(fragment):
    return " ".join(re.sub(r"<[^>]+>", " ", fragment).split())


def jpeg_dimensions(data):
    """纯标准库读取 JPEG SOF 尺寸（无需 Pillow）。"""
    if data[:2] != b"\xff\xd8":
        raise AssertionError("不是 JPEG 文件")
    i = 2
    while i + 3 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        i += 2
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            continue
        if i + 2 > len(data):
            break
        seglen = int.from_bytes(data[i:i + 2], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height = int.from_bytes(data[i + 3:i + 5], "big")
            width = int.from_bytes(data[i + 5:i + 7], "big")
            return width, height
        i += seglen
    raise AssertionError("JPEG 中未找到 SOF 尺寸")


class UnifiedShellTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = {name: read(name) for name in PAGES}
        cls.css = read("shell.css")
        cls.js = read("ux.js")

    def test_all_pages_use_the_same_sidebar_and_mobile_nav(self):
        for name, (section, page, top, subs, h1) in PAGES.items():
            with self.subTest(page=name):
                s = self.html[name]
                self.assertRegex(s, r'<body class="[^"]*\by-app\b[^"]*"')
                self.assertIn('<link rel="stylesheet" href="/static/shell.css">', s,
                              "每页都要加载统一外壳样式")
                self.assertIn('<aside class="yside" aria-label="工作区导航">', s)
                self.assertIn('class="app-shell"', s)
                self.assertIn('class="topbar"', s)
                self.assertIn('class="ysubbar" aria-label="本组导航"', s)
                self.assertIn('<nav class="ybotnav" aria-label="移动端主导航">', s)
                # 同一组主入口、同一顺序；当前分组高亮。
                nav = re.search(r'<nav class="yside-nav"[^>]*>(.*?)</nav>', s, re.S).group(1)
                links = re.findall(r'<a class="yside-link[^"]*" href="([^"]+)"[^>]*>(.*?)</a>', nav, re.S)
                expected_main = INDEX_MAIN_NAV if name in ("index.html", "job.html") else MAIN_NAV
                self.assertEqual([h for h, _ in links], [h for h, _ in expected_main])
                for href, label in expected_main:
                    self.assertIn(label, nav)
                if top:
                    self.assertRegex(nav, r'<a class="yside-link is-on" href="%s" aria-current="page">'
                                     % re.escape(top))
                else:
                    self.assertNotIn('yside-link is-on', nav, "设置/工具组没有一级导航高亮")
                # 顶栏上下文与当前页分组一致。
                self.assertIn('<span class="tb-section">%s</span>' % section, s)
                self.assertIn('<span class="tb-page">%s</span>' % page, s)

    def test_sub_navigation_matches_group_and_keeps_all_routes(self):
        for name, (section, page, top, subs, h1) in PAGES.items():
            with self.subTest(page=name):
                s = self.html[name]
                subnav = re.search(r'<nav class="ysubnav"[^>]*>(.*?)</nav>', s, re.S).group(1)
                links = re.findall(r'<a class="ysub-link[^"]*" href="([^"]+)"', subnav)
                self.assertEqual(links, subs, "二级页签应与所在分组一致：%s" % name)
                on = re.findall(r'<a class="ysub-link is-on" href="([^"]+)"', subnav)
                self.assertEqual(len(on), 1, "当前二级页应高亮且只高亮一个")
                self.assertIn(on[0], subs)
                if name == "job.html":
                    self.assertEqual(on[0], "/", "岗位详情归属岗位库组；单岗位库统一后 `/` 是唯一岗位库")
                else:
                    self.assertIn(on[0], ("/", "/evidence", "/trash", "/ai", "/browser", "/tools",
                                         "/onboarding") + tuple(x[0] for x in MAIN_NAV) + ("/screening", "/platforms", "/review", "/facts", "/interview", "/funnel"),
                                  "高亮目标应是已存在路由")
                for href in subs:
                    self.assertIn('href="%s"' % href, s, "二级入口 %s 保留" % href)

    def test_settings_menu_and_global_entries_remain(self):
        for name in PAGES:
            with self.subTest(page=name):
                s = self.html[name]
                top = re.search(r'<nav class="top-actions"[^>]*>(.*?)</nav>', s, re.S).group(1)
                self.assertIn('<details class="tb-settings', top)
                for href in SETTINGS:
                    self.assertIn('href="%s"' % href, top, "设置菜单保留 %s" % href)
                self.assertIn('data-ux-palette', top, "快速跳转保留")
                # 其余分组的二级页不需要跨组出现：主入口和本组次导航由上面的测试覆盖。

    def test_every_page_has_one_compact_functional_h1(self):
        for name, (section, page, top, subs, expected) in PAGES.items():
            with self.subTest(page=name):
                h1s = re.findall(r'<h1\b[^>]*>(.*?)</h1>', self.html[name], re.S)
                self.assertEqual(len(h1s), 1, "每页只保留一个 h1")
                text = strip_tags(h1s[0])
                if name == "job.html":
                    self.assertIn("岗位", text)
                else:
                    self.assertEqual(text, expected)
                self.assertLessEqual(len(text), 16, "h1 应是短功能标题，不写长句：%s" % text)
                self.assertNotIn("<br", h1s[0])

    def test_no_marketing_slogans_left_in_ui(self):
        files = sorted(UI.glob("*.html")) + sorted(UI.glob("*.js")) + sorted(UI.glob("*.css"))
        combined = {p.name: p.read_text(encoding="utf-8") for p in files}
        for slogan in BANNED_SLOGANS:
            for name, text in combined.items():
                self.assertNotIn(slogan, text, "旧营销口号 %r 仍出现在 %s" % (slogan, name))
        # 首页首屏不再摆大段营销解释，只留标题、功能说明和折叠的「本页怎么看」。
        index = self.html["index.html"]
        hero = index[index.index('<section class="hero"'):index.index("</section>", index.index('<section class="hero"'))]
        self.assertIn('<details class="hero-more">', hero)
        self.assertNotRegex(index, r'<details class="hero-more"[^>]*\bopen\b')

    def test_resume_flow_puts_generation_before_workshop(self):
        """生成入口在岗位详情；工坊只审阅、排版和导出，不能承诺会生成或改底稿。"""
        resumes = self.html["resumes.html"]
        review = self.html["review.html"]
        bridge = resumes[resumes.index('<section class="resume-bridge"'):]
        bridge = bridge[:bridge.index("</section>")]
        self.assertIn("先到岗位详情生成，再到工坊审阅", bridge)
        self.assertIn("AI 定制简历", bridge)
        self.assertIn("生成该岗位的定制稿", bridge)
        self.assertIn("审阅、排版和导出 PDF", bridge)
        self.assertIn("工坊不调用 AI，也不会改动在线底稿", bridge)
        self.assertIn('href="/review"', bridge, "底稿库仍保留明显的工坊入口")
        self.assertIn('href="/"', bridge, "同时给出回岗位库选岗位的路径")
        self.assertIn("先在岗位详情点「AI 定制简历」生成定制稿，再到工坊审阅、排版和导出 PDF", review)
        self.assertIn("不会改动在线简历底稿", review)
        self.assertIn("本页不调用 AI", review)
        self.assertIn("在岗位详情点「AI 定制简历」生成后", review)
        self.assertIn("先在岗位详情点「AI 定制简历」生成，再到", self.html["index.html"])
        for wrong in (
            "工坊会按岗位 JD 生成定制版",
            "按岗位生成和管理定制简历",
            "按岗位生成定制简历",
            "按岗位定制 / 模板 / 差异 / PDF",
        ):
            for name, text in (("resumes.html", resumes), ("review.html", review),
                               ("ux.js", self.js)):
                self.assertNotIn(wrong, text, "不应再暗示工坊生成定制稿：%s / %s" % (wrong, name))
        # AI 生成入口保留在岗位详情；工坊脚本不调用 AI 生成接口。
        self.assertRegex(self.html["job.html"],
                         r'<button[^>]*data-ai-kind="resume"[^>]*>AI 定制简历</button>')
        self.assertNotIn("/api/ai", read("review.js"))

    def test_brand_and_user_cat_asset(self):
        asset = UI / "youdunzi-cat.jpg"
        self.assertTrue(asset.is_file(), "缺少用户猫图资产")
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()
        self.assertEqual(digest, CAT_SHA256, "猫图必须是用户原图字节，不可伪造或重绘")
        for name in PAGES:
            s = self.html[name]
            self.assertIn(BRAND, s, "页面应出现完整新品牌名")
            self.assertRegex(s, r'<img class="yside-logo"[^>]*alt="油墩子的猫"',
                             "侧栏猫图有可读替代文字")
            self.assertNotIn("栖岸", s, "旧品牌名应全部移除")
            self.assertNotIn("QIAN", s)
            self.assertRegex(s, r'<title>[^<]+ · 油墩子求职工作台</title>')
        self.assertIn("object-fit: contain", self.css, "猫图应完整 contain，不裁切、不拉伸")
        self.assertNotIn("205%", self.css, "旧裁切放大规则不应回流")
        for p in sorted(UI.glob("*.js")) + sorted(UI.glob("*.css")):
            self.assertNotIn("栖岸", p.read_text(encoding="utf-8"), "旧品牌仍出现在 %s" % p.name)

    def test_logo_images_show_full_512_square_original_without_crop(self):
        """用户要求：整张 512×512 猫图原样完整显示（猫、扇子、茶壶、白底），不裁切不拉伸。"""
        asset = UI / "youdunzi-cat.jpg"
        data = asset.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), CAT_SHA256, "原 JPEG 字节不可改")
        self.assertEqual(jpeg_dimensions(data), (512, 512), "原图必须保持 512×512")
        for name in PAGES:
            with self.subTest(page=name):
                s = self.html[name]
                side = re.search(r'<img class="yside-logo"[^>]*>', s)
                top = re.search(r'<img class="tb-brand-mark"[^>]*>', s)
                self.assertIsNotNone(side, "每页侧栏 logo 应为真实 img")
                self.assertIsNotNone(top, "每页手机顶栏 logo 应为真实 img")
                self.assertEqual(s.count('class="yside-logo"'), 1)
                self.assertEqual(s.count('class="tb-brand-mark"'), 1)
                self.assertNotIn('<span class="yside-logo"', s)
                self.assertNotIn('<span class="tb-brand-mark"', s)
                for tag in (side.group(0), top.group(0)):
                    self.assertIn('src="/static/youdunzi-cat.jpg"', tag)
                    self.assertIn('width="512"', tag)
                    self.assertIn('height="512"', tag)
                self.assertIn('alt="油墩子的猫"', side.group(0))
                self.assertIn('alt=""', top.group(0))
                self.assertIn('aria-hidden="true"', top.group(0))
        # 实际显示规则：正方形白底 + object-fit:contain、无圆角/无裁切背景；不再是局部放大。
        css = read("shell.css")
        for selector, size in ((".yside-logo", 76), (".tb-brand-mark", 44)):
            rule = re.search(r'(?m)^%s\s*\{([^}]*)\}' % re.escape(selector), css)
            self.assertIsNotNone(rule, "缺少 %s 规则" % selector)
            body = rule.group(1)
            self.assertRegex(body, r"\bwidth:\s*%dpx;" % size)
            self.assertRegex(body, r"\bheight:\s*%dpx;" % size)
            self.assertRegex(body, r"\bobject-fit:\s*contain;")
            self.assertRegex(body, r"\bobject-position:\s*center;")
            self.assertRegex(body, r"\bborder-radius:\s*0;")
            self.assertRegex(body, r"\boverflow:\s*visible;")
            self.assertIn("background-color: #fff", body)
            self.assertNotIn("background-image", body)
            self.assertNotIn("background-size", body)
        # 手机断点的容器也必须保持正方形：390px 宽用 42×42，380px 及以下用 40×40。
        self.assertIn(".tb-brand-mark { flex-basis: 42px; width: 42px; height: 42px; }", css,
                      "≤560px 手机顶栏 logo 容器应保持 42×42 正方形")
        self.assertIn(".tb-brand-mark { flex-basis: 40px; width: 40px; height: 40px; }", css,
                      "≤380px 小屏顶栏 logo 容器应保持 40×40 正方形")
        for p in sorted(UI.glob("*.css")):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("205%", text, "不应再有局部放大裁切：%s" % p.name)
            self.assertNotIn('url("/static/youdunzi-cat.jpg")', text,
                             "猫图必须由 img 原图显示，不能退回背景裁切：%s" % p.name)

    def test_ux_shell_script_stays_local_and_route_preserving(self):
        # 统一导航是原生链接；ux.js 只增强跳转面板/焦点，不发 AI/投递请求。
        for banned in ("/api/ai", "/api/apply", "/api/send", "XMLHttpRequest", "sendBeacon", "WebSocket"):
            self.assertNotIn(banned, self.js, "ux.js 不应自动发起 AI / 投递 / 联络")
        self.assertIn('data-ux-palette', self.js)
        self.assertIn("location.href = x.href", self.js, "快速跳转走原生路由")
        for href in ("/search", "/screening", "/platforms", "/", "/evidence", "/trash",
                     "/resumes", "/review", "/facts", "/tracker", "/interview", "/funnel",
                     "/ai", "/browser", "/tools", "/onboarding", "/api/export.csv"):
            self.assertIn("href: '%s'" % href, self.js, "命令面板保留入口 %s" % href)


if __name__ == "__main__":
    unittest.main()
