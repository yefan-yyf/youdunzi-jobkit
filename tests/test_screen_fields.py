# -*- coding: utf-8 -*-
"""AI 初筛卡片字段修复的回归测试（不访问网络，不写 data）。"""

import unittest

import jobkit as jk
import jobkit_screen as js


def card(title, url="https://www.zhipin.com/job_detail/abc.html", **kw):
    c = {"title": title, "url": url, "company": "", "location": "", "salary": "",
         "tags": ["五险一金"], "snippet": title}
    c.update(kw)
    return c


class ScreenFieldsTest(unittest.TestCase):
    def test_jd_quality_flags_thin_and_not_job_but_accepts_real_jd(self):
        thin = {"title": "TikTok投放优化师 12-20K 某公司 上海", "company": "某公司",
                "location": "上海", "salary": "12-20K",
                "jd": "TikTok投放优化师 12-20K 某公司 上海\n" * 2}
        self.assertEqual(jk.jd_quality(thin)["level"], "thin")
        self.assertEqual(jk.jd_quality({"title": "岗位", "jd": ""})["level"], "empty")
        self.assertEqual(jk.jd_quality({"title": "示例招聘-2026年上海人才招聘信息",
                                        "url": "https://www.zhipin.com/web/geek/jobs",
                                        "jd": "首页 职位 公司" * 80})["level"], "not_job")
        ok = {"title": "抖音运营主管", "company": "某公司", "location": "上海", "salary": "20-30K",
              "jd": "岗位职责：负责抖音直播间投放与内容运营，管理投放预算，复盘 ROI。"
                    "任职要求：本科及以上，三年以上千川投放经验，有团队管理经验。"
                    "我们重视数据和内容，希望你和团队一起把账号做起来。"
                    "工作内容包括直播脚本、投放计划、达人对接、日常数据复盘和跨部门协作。"}
        self.assertEqual(jk.jd_quality(ok)["level"], "ok")

    def test_title_combined_with_salary_company_city(self):
        c = js._clean_card(card("短视频投放优化师（示例） 12-20K 星帆示例文化 上海"))
        self.assertEqual(c["title"], "短视频投放优化师（示例）")
        self.assertEqual(c["salary"], "12-20K")
        self.assertEqual(c["company"], "星帆示例文化")
        self.assertEqual(c["location"], "上海")

    def test_title_combined_salary_with_13th_month(self):
        c = js._clean_card(card("资深内容投放 12-15K·13薪 青柚示例品牌 上海"))
        self.assertEqual(c["title"], "资深内容投放")
        self.assertEqual(c["salary"], "12-15K·13薪")
        self.assertEqual(c["company"], "青柚示例品牌")
        self.assertEqual(c["location"], "上海")

    def test_existing_fields_are_not_overwritten_by_title(self):
        c = js._clean_card(card("投放专员 12-20K 某公司 上海", company="已经是公司",
                                location="北京", salary="20-30K"))
        self.assertEqual(c["title"], "投放专员 12-20K 某公司 上海")
        self.assertEqual(c["company"], "已经是公司")
        self.assertEqual(c["location"], "北京")
        self.assertEqual(c["salary"], "20-30K")

    def test_aggregate_cards(self):
        self.assertTrue(js._is_aggregate_card(card("职位搜索")))
        self.assertTrue(js._is_aggregate_card(card(
            "查看全部职位", url="https://www.zhipin.com/gongsi/job/abc.html")))
        self.assertTrue(js._is_aggregate_card(card(
            "职位搜索", url="https://www.zhipin.com/job_detail/")))
        self.assertFalse(js._is_aggregate_card(card("TikTok投放优化师")))

    def test_ingest_skips_aggregates_and_repairs_fields(self):
        run = {"items": [], "tab": {}}
        data = {"url": "https://www.zhipin.com/web/geek/job", "title": "职位搜索",
                "cards": [card("职位搜索"), card("查看全部职位",
                                                url="https://www.zhipin.com/gongsi/job/x.html"),
                          card("短视频投放优化师（示例） 12-20K 星帆示例文化 上海")]}
        new = js._ingest(run, data)
        self.assertEqual(len(new), 1)
        it = new[0]
        self.assertEqual(it["title"], "短视频投放优化师（示例）")
        self.assertEqual(it["company"], "星帆示例文化")
        self.assertEqual(it["location"], "上海")
        self.assertEqual(it["salary"], "12-20K")
        self.assertEqual(it["id"], "it-0001")


if __name__ == "__main__":
    unittest.main()
