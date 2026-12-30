#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""求职工作台 · 在线简历的结构化模块（纯本地，无第三方依赖）。

在线简历现在像 BOSS 的在线简历一样按模块保存：
  基本信息 / 求职期望 / 工作经历 / 项目经历 / 教育经历 / 证书与奖项 /
  专业技能 / 核心优势 / 其他

每个列表模块可以有多条记录，每条记录单独编辑。存储里同时保留
``online_md``：它是供 AI 阅读、兼容旧流程的 Markdown 呈现，由这里的
``to_markdown`` 从结构化数据生成。旧的整篇 Markdown 可用
``from_markdown`` 尽量还原为结构，无法识别的部分放进「其他」，不丢内容。
"""
from __future__ import annotations

import re


SCHEMA_VERSION = 1

BASIC_FIELDS = (
    "name", "title", "phone", "email", "city", "years", "wechat", "links", "extra",
)
INTENT_FIELDS = ("title", "city", "salary", "job_type", "industry", "note")
WORK_FIELDS = (
    "company", "industry", "start", "end", "title", "content", "skills", "performance",
)
PROJECT_FIELDS = ("name", "role", "start", "end", "content", "performance")
EDUCATION_FIELDS = ("school", "major", "degree", "start", "end", "extra")
AWARD_FIELDS = ("name", "date", "description")

LIST_FIELDS = {
    "intents": INTENT_FIELDS,
    "works": WORK_FIELDS,
    "projects": PROJECT_FIELDS,
    "educations": EDUCATION_FIELDS,
    "awards": AWARD_FIELDS,
}
TEXT_FIELDS = ("summary", "skills", "other")
MAX_LIST_ITEMS = 60

# 读旧 Markdown 时认得的标题（可包含其中的任意一个）
_SECTION_ALIASES = {
    "intents": ("求职期望", "求职意向", "期望岗位", "期望职位", "求职方向"),
    "works": ("工作经历", "工作经验", "任职经历", "实习经历"),
    "projects": ("项目经历", "项目经验"),
    "educations": ("教育经历", "教育背景", "学习经历"),
    "awards": ("证书与奖项", "证书和奖项", "证书奖项", "证书/奖项", "荣誉奖项", "获奖经历", "荣誉证书", "资格证书"),
    "skills": ("专业技能", "技能证书", "技能特长", "技能"),
    "summary": ("核心优势", "个人优势", "个人优势与亮点", "自我评价", "个人总结", "个人简介", "优势亮点"),
    "other": ("其他信息", "补充信息", "其他"),
}

_BASIC_LABEL_MAP = {
    "姓名": "name", "名字": "name",
    "个人定位": "title", "定位": "title", "求职身份": "title", "一句话定位": "title",
    "电话": "phone", "手机": "phone", "手机号": "phone",
    "邮箱": "email", "email": "email", "邮箱地址": "email",
    "城市": "city", "所在城市": "city", "现居地": "city", "现居城市": "city",
    "工作年限": "years", "年限": "years", "经验": "years",
    "微信": "wechat", "wechat": "wechat",
    "链接": "links", "主页": "links", "作品链接": "links", "作品/主页": "links",
    "补充": "extra", "其他": "extra",
}

_WORK_LABEL_MAP = {
    "公司": "company", "公司名称": "company", "任职公司": "company",
    "职位": "title", "职位名称": "title", "岗位": "title", "职务": "title",
    "行业": "industry", "所在行业": "industry",
    "时间": "_time", "在职时间": "_time", "任职时间": "_time",
    "工作内容": "content", "工作职责": "content", "职责": "content", "内容": "content", "岗位职责": "content",
    "技能": "skills", "拥有技能": "skills", "技能标签": "skills",
    "业绩": "performance", "工作业绩": "performance", "成果": "performance", "工作成果": "performance",
}
_PROJECT_LABEL_MAP = {
    "项目": "name", "项目名称": "name",
    "角色": "role", "项目角色": "role", "担任角色": "role",
    "时间": "_time", "项目时间": "_time",
    "项目内容": "content", "项目职责": "content", "内容": "content", "职责": "content",
    "项目成果": "performance", "项目业绩": "performance", "成果": "performance", "业绩": "performance",
}
_EDU_LABEL_MAP = {
    "学校": "school", "院校": "school", "毕业院校": "school",
    "专业": "major", "所学专业": "major",
    "学历": "degree", "学位": "degree",
    "时间": "_time", "在校时间": "_time", "就读时间": "_time",
    "说明": "extra", "其他": "extra", "主修课程": "extra", "在校经历": "extra",
}

_DATE_TOKEN = r"\d{4}\s*[./年\-]\s*\d{1,2}\s*月?"
_RANGE_RE = re.compile(
    r"(" + _DATE_TOKEN + r")\s*(?:–|—|−|－|-|~|～|至|到)\s*((?:至今|现在|目前)|" + _DATE_TOKEN + r")"
)
_SINGLE_START_RE = re.compile(r"(" + _DATE_TOKEN + r")\s*(?:–|—|−|－|-|~|～|至|到)\s*(至今|现在|目前)")


def empty() -> dict:
    """一份空的在线简历结构。"""
    out = {"version": SCHEMA_VERSION, "basics": {k: "" for k in BASIC_FIELDS}}
    for k in TEXT_FIELDS:
        out[k] = ""
    for k in LIST_FIELDS:
        out[k] = []
    return out


def _s(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "、".join(_s(x) for x in value if _s(x))
    if isinstance(value, bool):
        return "是" if value else ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n").strip()


def _date_text(s: str) -> str:
    s = (s or "").strip().replace(" ", "")
    s = s.replace("年", ".").replace("月", "")
    s = re.sub(r"[./\-]", ".", s)
    s = re.sub(r"\.+", ".", s).strip(".")
    # 补零只是为了统一写法，不改变日期含义
    if re.match(r"^\d{4}\.\d$", s):
        s = s[:5] + "0" + s[5:]
    if re.match(r"^\d{4}\.\d{2}$", s):
        return s
    return s


def _extract_range(text: str):
    """从标题里摘出起止时间，并返回去掉时间后的文字。"""
    text = text or ""
    m = _RANGE_RE.search(text)
    if m:
        start, end = _date_text(m.group(1)), m.group(2)
        end = end if end in ("至今", "现在", "目前") else _date_text(end)
        rest = (text[:m.start()] + " " + text[m.end():]).strip(" ｜|·-—–")
        return start, ("至今" if end == "现在" else end), rest
    return "", "", text


def normalize(data) -> dict:
    """把任意输入规整成固定 schema；未知字段丢弃，空条目丢弃。"""
    out = empty()
    if not isinstance(data, dict):
        return out
    b = data.get("basics")
    if isinstance(b, dict):
        for k in BASIC_FIELDS:
            out["basics"][k] = _s(b.get(k))
    for k in TEXT_FIELDS:
        out[k] = _s(data.get(k))
    for group, fields in LIST_FIELDS.items():
        got = data.get(group)
        if not isinstance(got, list):
            continue
        for raw in got[:MAX_LIST_ITEMS]:
            if not isinstance(raw, dict):
                continue
            item = {f: _s(raw.get(f)) for f in fields}
            if any(item.values()):
                out[group].append(item)
    # 兼容：把误填在 version 之类位置的数据忽略即可
    return out


def has_content(data) -> bool:
    d = normalize(data)
    if any(d["basics"].values()):
        return True
    if any(d[k] for k in TEXT_FIELDS):
        return True
    return any(d[g] for g in LIST_FIELDS)


def count_items(data) -> int:
    d = normalize(data)
    return sum(len(d[g]) for g in LIST_FIELDS)


# ---------------------------------------------------------------------------
# 结构化 → Markdown（供 AI 阅读、兼容旧流程；也是界面的预览）
# ---------------------------------------------------------------------------

def _date_range(it: dict) -> str:
    a, b = it.get("start", "").strip(), it.get("end", "").strip()
    return (a + " – " + b) if a and b else (a or b)


def _line(label: str, value: str) -> str:
    return label + "：" + value


def _add_section(blocks: list, title: str, body: str) -> None:
    body = (body or "").strip()
    if body:
        blocks.append("## " + title + "\n\n" + body)


def to_markdown(data) -> str:
    """把模块化在线简历生成 Markdown（给 AI 的阅读版本）。"""
    d = normalize(data)
    b = d["basics"]
    blocks: list = []

    head = ["# " + (b["name"] or "在线简历")]
    if b["title"]:
        head.append(_line("个人定位", b["title"]))
    contacts = []
    for key, label in (("phone", "电话"), ("email", "邮箱"), ("city", "城市"),
                       ("years", "工作年限"), ("wechat", "微信"), ("links", "作品/主页")):
        if b[key]:
            contacts.append(_line(label, b[key]))
    if contacts:
        head.append(" ｜ ".join(contacts))
    if b["extra"]:
        head.append(_line("补充", b["extra"]))
    blocks.append("\n".join(head))

    _add_section(blocks, "核心优势", d["summary"])

    if d["intents"]:
        ls = ["## 求职期望", ""]
        for it in d["intents"]:
            bits = []
            for key, label in (("title", "期望岗位"), ("city", "城市"), ("salary", "期望薪资"),
                               ("job_type", "工作类型"), ("industry", "行业")):
                if it[key]:
                    bits.append(_line(label, it[key]))
            ls.append("- " + (" ｜ ".join(bits) if bits else "待补充"))
            if it["note"]:
                nl = it["note"].split("\n")
                ls.append("  备注：" + nl[0])
                ls.extend("  " + ln for ln in nl[1:])
        blocks.append("\n".join(ls))

    if d["works"]:
        ls = ["## 工作经历"]
        for it in d["works"]:
            ls += ["", "### " + (it["company"] or "工作经历")]
            if it["title"]:
                ls.append(_line("职位", it["title"]))
            if _date_range(it):
                ls.append(_line("时间", _date_range(it)))
            if it["industry"]:
                ls.append(_line("行业", it["industry"]))
            if it["content"]:
                ls += ["", "工作内容：", it["content"].strip()]
            if it["skills"]:
                ls += ["", _line("技能", it["skills"])]
            if it["performance"]:
                ls += ["", _line("业绩", it["performance"])]
        blocks.append("\n".join(ls))

    if d["projects"]:
        ls = ["## 项目经历"]
        for it in d["projects"]:
            ls += ["", "### " + (it["name"] or "项目经历")]
            if it["role"]:
                ls.append(_line("角色", it["role"]))
            if _date_range(it):
                ls.append(_line("时间", _date_range(it)))
            if it["content"]:
                ls += ["", "项目内容：", it["content"].strip()]
            if it["performance"]:
                ls += ["", _line("项目成果", it["performance"])]
        blocks.append("\n".join(ls))

    if d["educations"]:
        ls = ["## 教育经历"]
        for it in d["educations"]:
            ls += ["", "### " + (it["school"] or "教育经历")]
            if it["major"]:
                ls.append(_line("专业", it["major"]))
            if it["degree"]:
                ls.append(_line("学历", it["degree"]))
            if _date_range(it):
                ls.append(_line("时间", _date_range(it)))
            if it["extra"]:
                ls += ["", _line("说明", it["extra"])]
        blocks.append("\n".join(ls))

    if d["awards"]:
        ls = ["## 证书与奖项"]
        for it in d["awards"]:
            s = "- " + it["name"]
            if it["date"]:
                s += "｜" + it["date"]
            if it["description"]:
                s += "：" + it["description"].replace("\n", " ")
            ls.append(s)
        blocks.append("\n".join(ls))

    _add_section(blocks, "专业技能", d["skills"])
    _add_section(blocks, "其他", d["other"])
    return "\n\n".join(blocks).strip() + "\n"


# ---------------------------------------------------------------------------
# Markdown → 结构化（读旧数据 / 手动 paste 的文本时尽量还原）
# ---------------------------------------------------------------------------

def _clean_label(s: str) -> str:
    s = (s or "").replace("**", "").replace("__", "").strip()
    s = re.sub(r"^\s*[-*+]\s*", "", s)
    return re.sub(r"\s+", "", s)


def _take_label(line: str):
    """把一行拆成 (label, value)，不是『标签：值』就返回 (None, None)。"""
    probe = line.strip()
    probe = re.sub(r"^\s*[-*+]\s*", "", probe).replace("**", "").strip()
    m = re.match(r"^([^：:\n]{1,14})\s*([：:])\s*(.*)$", probe)
    if not m:
        return None, None
    return _clean_label(m.group(1)), m.group(3).strip()


def _parse_labeled(lines, label_map):
    """把『标签：值』及后续续行提取到字段。"""
    vals = {}
    rest = []
    cur = None
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            if cur:
                vals[cur] = vals.get(cur, "") + "\n"
            continue
        label, value = _take_label(line)
        key = label_map.get(label) if label else None
        if key:
            cur = key
            vals.setdefault(key, "")
            if value:
                vals[key] = (vals[key] + "\n" + value) if vals[key].strip() else value
            continue
        line2 = line.strip()
        if cur:
            vals[cur] = (vals[cur] + "\n" + line2) if vals[cur].strip() else line2
        else:
            rest.append(line2)
    return {k: v.strip() for k, v in vals.items() if v.strip()}, "\n".join(rest).strip()


def _h3_blocks(lines):
    """按三级标题切块，返回 [(heading, [lines...]), ...]。"""
    blocks = []
    cur = None
    for raw in lines:
        m = re.match(r"^\s*###(?!#)\s*(.+?)\s*#*\s*$", raw)
        if m:
            if cur:
                blocks.append(cur)
            cur = (m.group(1).strip(), [])
        elif cur is not None:
            cur[1].append(raw)
    if cur:
        blocks.append(cur)
    return blocks


def _clean_heading(h: str) -> str:
    h = (h or "").strip().replace("**", "")
    return re.sub(r"^\s*\d+\s*[.、)）]\s*", "", h).strip()


def _split_parts(text: str):
    return [p.strip() for p in re.split(r"\s*[｜|]\s*", text or "") if p.strip()]


def _parse_list_block(kind: str, lines):
    """解析工作 / 项目 / 教育 的 H3 块或退化的无标题正文。"""
    blocks = _h3_blocks(lines)
    out = []
    if not blocks:
        # 没有 H3：不强行猜，全部并入 content/说明；至少不丢原文
        text = "\n".join(x.strip() for x in lines).strip()
        if not text:
            return []
        if kind == "works":
            out.append({"company": "", "content": text})
        elif kind == "projects":
            out.append({"name": "", "content": text})
        elif kind == "educations":
            out.append({"school": "", "extra": text})
        return out

    for heading, raw_lines in blocks:
        h = _clean_heading(heading)
        start, end, hrest = _extract_range(h)
        item = {"start": start, "end": end}
        if kind == "works":
            label_map = _WORK_LABEL_MAP
            fields, rest = _parse_labeled(raw_lines, label_map)
            parts = _split_parts(hrest)
            company = ""
            title = fields.get("title", "")
            if len(parts) >= 2:
                company, maybe_title = parts[0], parts[1]
                title = title or maybe_title
                if fields.get("company"):
                    company = fields["company"]
            elif len(parts) == 1:
                company = parts[0]
            if not company:
                company = fields.get("company", "")
            item.update({
                "company": company, "title": title,
                "industry": fields.get("industry", ""),
                "content": fields.get("content", "") or rest,
                "skills": fields.get("skills", ""),
                "performance": fields.get("performance", ""),
            })
        elif kind == "projects":
            fields, rest = _parse_labeled(raw_lines, _PROJECT_LABEL_MAP)
            parts = _split_parts(hrest)
            name = parts[0] if parts else ""
            role = fields.get("role", "")
            if len(parts) >= 2:
                role = role or parts[1]
            if not name:
                name = fields.get("name", "")
            item.update({
                "name": name, "role": role,
                "content": fields.get("content", "") or rest,
                "performance": fields.get("performance", ""),
            })
        else:  # educations
            fields, rest = _parse_labeled(raw_lines, _EDU_LABEL_MAP)
            parts = _split_parts(hrest)
            school = parts[0] if parts else ""
            major = fields.get("major", "")
            degree = fields.get("degree", "")
            if len(parts) >= 2:
                major = major or parts[1]
            if len(parts) >= 3:
                degree = degree or parts[2]
            item.update({
                "school": fields.get("school", "") or school,
                "major": major, "degree": degree,
                "extra": fields.get("extra", "") or rest,
            })
        if "_time" in fields:
            ts, te, _ = _extract_range(str(fields["_time"]))
            if ts:
                item["start"], item["end"] = ts, te
        out.append(item)
    return out


def _parse_intents(lines):
    """求职期望：支持 H3、项目符号和普通行三种常见写法。"""
    ls = [x.rstrip() for x in lines]
    blocks = []
    for raw in ls:
        s = raw.strip()
        if not s:
            continue
        if s.startswith("###"):
            h = _clean_heading(s.lstrip("#").strip())
            if h:
                blocks.append([h])
        elif s.startswith(("-", "*", "•", "·", "－")):
            blocks.append([s[1:].strip()])
        elif blocks:
            blocks[-1].append(s)
        else:
            blocks.append([s])
    out = []
    for block in blocks:
        first = " ｜ ".join(block)
        fields = []
        for tok in re.split(r"\s*[｜|]\s*", first):
            label, val = _take_label(tok)
            fields.append((label or "", val if val is not None else tok))
        item = {}
        known = {
            "期望岗位": "title", "岗位": "title", "职位": "title", "期望职位": "title",
            "城市": "city", "期望城市": "city", "地点": "city",
            "期望薪资": "salary", "薪资": "salary", "薪资范围": "salary",
            "工作类型": "job_type", "类型": "job_type", "全职/兼职": "job_type",
            "行业": "industry", "期望行业": "industry",
            "备注": "note",
        }
        positional = []
        for label, val in fields:
            key = known.get(label)
            if key:
                item[key] = (item.get(key, "") + " " + val).strip() if item.get(key) else val
            else:
                positional.append((label, val))
        if positional:
            # 无标签的常见顺序：岗位 / 城市 / 薪资 / 类型 / 行业
            if not item.get("title"):
                item["title"] = positional[0][1] if positional[0][0] in ("", "期望岗位") else positional[0][0]
                positional = positional[1:]
            for key, (_, val) in zip(("city", "salary", "job_type", "industry"), positional):
                item.setdefault(key, val)
        out.append(item)
    return out


def _parse_awards(lines):
    out = []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        s = re.sub(r"^[-*+•·]\s*", "", s)
        s = s.replace("**", "")
        date = ""
        m = re.search(r"(?:19|20)\d{2}(?:[./年\-]\d{1,2})?", s)
        if m:
            date = m.group(0).replace("年", ".").replace("月", "").replace("-", ".").replace("/", ".")
            # 日期单独抽出来；避免把「｜2024.12」留在证书名里
            s = s[:m.start()] + s[m.end():]
        s = s.strip(" \t｜|:：-–—,，")
        name, desc = s, ""
        if re.search(r"[：:]", s):
            a, b = re.split(r"\s*[：:]\s*", s, 1)
            name, desc = a, b
        elif "｜" in s or "|" in s:
            parts = _split_parts(s)
            name, desc = parts[0], "｜".join(parts[1:])
        name = name.strip(" \t｜|:：-–—,，")
        desc = desc.strip(" \t｜|:：-–—,，")
        out.append({"name": name.strip(), "date": date, "description": desc.strip()})
    return out


def _section_kind(title: str):
    t = re.sub(r"[\s#*_：:()（）0-9.、]+", "", title or "")
    for kind, names in _SECTION_ALIASES.items():
        for n in names:
            if n in t or t in n:
                return kind
    return None


def from_markdown(markdown: str) -> dict:
    """尽量把一份 Markdown 简历还原成结构化模块；识别不了的保留在「其他」。"""
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    d = empty()
    if not text:
        return d
    lines = text.split("\n")

    # 先按 ## 二级标题切 section
    sections = []
    intro = []
    cur = None
    for line in lines:
        m = re.match(r"^\s*##(?!#)\s*(.+?)\s*#*\s*$", line)
        if m:
            if cur is not None:
                sections.append(cur)
            cur = (m.group(1).strip(), [])
        elif cur is None:
            intro.append(line)
        else:
            cur[1].append(line)
    if cur is not None:
        sections.append(cur)

    # 头部：H1 姓名 + 联系方式
    leftover_intro = []
    intro_fields = []
    for line in intro:
        hm = re.match(r"^\s*#(?!#)\s*(.+?)\s*#*\s*$", line)
        if hm:
            d["basics"]["name"] = _clean_heading(hm.group(1))
            continue
        if not line.strip():
            continue
        parts = _split_parts(line)
        if len(parts) > 1:
            intro_fields.extend(parts)
        else:
            intro_fields.append(line.strip())
    for part in intro_fields:
        label, val = _take_label(part)
        key = _BASIC_LABEL_MAP.get(_clean_label(label)) if label else None
        if key and val is not None:
            d["basics"][key] = (d["basics"][key] + " " + val).strip() if d["basics"][key] else val
        else:
            leftover_intro.append(part)
    low = "\n".join(intro)
    m = re.search(r"1[3-9]\d{9}", low)
    if m and not d["basics"]["phone"]:
        d["basics"]["phone"] = m.group(0)
    m = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", low)
    if m and not d["basics"]["email"]:
        d["basics"]["email"] = m.group(0)
    if leftover_intro:
        d["basics"]["extra"] = (d["basics"]["extra"] + "\n" + "\n".join(leftover_intro)).strip()

    # sections
    other_parts = []
    for title, slines in sections:
        kind = _section_kind(title)
        raw_text = "\n".join(x.strip() for x in slines).strip()
        if kind in ("works", "projects", "educations"):
            d[kind].extend(_parse_list_block(kind, slines))
        elif kind == "intents":
            d["intents"].extend(_parse_intents(slines))
        elif kind == "awards":
            d["awards"].extend(_parse_awards(slines))
        elif kind in ("summary", "skills", "other"):
            cleaned = "\n".join(re.sub(r"^\s*[-*+]\s+", "", x.strip()) for x in slines).strip()
            if not cleaned:
                continue
            if kind == "summary":
                d["summary"] = (d["summary"] + "\n\n" + cleaned).strip() if d["summary"] else cleaned
            elif kind == "skills":
                d["skills"] = (d["skills"] + "\n" + cleaned).strip() if d["skills"] else cleaned
            else:
                # 「## 其他」本身是我们生成的 section，不再把标题写回正文；
                # 只有真正无法归类的标题才连标题一起留在「其他」里。
                if title and "其他" not in title:
                    cleaned = "## " + title + "\n" + cleaned
                other_parts.append(cleaned)
        else:
            if raw_text:
                other_parts.append("## " + title + "\n" + raw_text)
    if other_parts:
        d["other"] = (d["other"] + "\n\n" + "\n\n".join(other_parts)).strip() if d["other"] else "\n\n".join(other_parts)
    return normalize(d)
