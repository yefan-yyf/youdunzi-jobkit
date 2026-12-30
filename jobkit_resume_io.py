"""求职工作台 · 简历文件文本提取（独立模块，标准库优先）。

对外 API::

    extract_text(filename, data) -> str
    extract_to_markdown(filename, data) -> str
    safe_filename(name) -> str
    ResumeExtractError

不导入任何第三方库：pypdf / PyPDF2 只在已安装时通过 importlib 尝试。
PDF 依次尝试：
    1. 已安装的 pypdf / PyPDF2
    2. 系统 pdftotext（若存在）
    3. macOS 自带 PDFKit：osascript(JXA) → swift 脚本 → mdls
全部失败时抛 ResumeExtractError，并提示用户导出为 .docx / .md。
"""

from __future__ import annotations

import codecs
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

__all__ = [
    "ResumeExtractError",
    "extract_text",
    "extract_to_markdown",
    "safe_filename",
]

# 上传文件本身（压缩后）的上限。
MAX_FILE_BYTES = 20 * 1024 * 1024
# DOCX（zip）防护：解压总量、XML 大小、条目数上限。
MAX_DOCX_UNCOMPRESSED_BYTES = 10 * 1024 * 1024
MAX_DOCX_XML_BYTES = 10 * 1024 * 1024
MAX_DOCX_ENTRIES = 1000

TEXT_EXTENSIONS = (".md", ".markdown", ".txt")
SUPPORTED_EXTENSIONS = (".docx", ".pdf") + TEXT_EXTENSIONS

PDF_FAILURE_MESSAGE = (
    "无法读取这个 PDF：它可能是扫描件、加密文件或格式不受支持。"
    "请将 PDF 导出为 .docx 或 .md 后再导入。"
)


class ResumeExtractError(ValueError):
    """简历文件无法读取 / 提取不到文字时抛出（中文信息可直接给用户看）。"""


def safe_filename(name) -> str:
    """只取文件名本身（basename），去掉目录、路径分隔符和 NUL，防路径穿越。"""
    raw = "" if name is None else str(name)
    raw = raw.replace("\\", "/").replace("\x00", "")
    base = raw.rsplit("/", 1)[-1]
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip()
    if base in ("", ".", ".."):
        return "resume"
    return base


def _decode_text(data: bytes) -> str:
    """UTF-8（含 BOM）→ GB18030 → UTF-8(errors=replace)。"""
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("gb18030")
    except UnicodeDecodeError:
        pass
    return data.decode("utf-8", errors="replace")


# 不可见字符：零宽、方向控制、BOM、软连字符等（不影响数字/日期/公司名）。
_INVISIBLE_CHARS = (
    "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u00ad"
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
_INVISIBLE_TABLE = {ord(ch): None for ch in _INVISIBLE_CHARS}
_CONTROL_TABLE = {
    i: None for i in range(0x20) if i not in (0x09, 0x0A, 0x0D)
}
_CONTROL_TABLE[0x7F] = None


def _clean_text(text: str) -> str:
    """统一换行、去不可见字符、去过多的空行；不改动文字/数字本身。"""
    if not isinstance(text, str):
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u2028", "\n").replace("\u2029", "\n").replace("\u0085", "\n")
    # 换页符 / 垂直制表符当换行保留，避免两页文字粘在一起（丢失事实上下文）。
    text = text.replace("\x0c", "\n").replace("\x0b", "\n")
    text = text.replace("\u00a0", " ")
    text = text.translate(_INVISIBLE_TABLE).translate(_CONTROL_TABLE)
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# DOCX：zipfile + xml.etree，读取 word/document.xml 里的 w:t（含表格段落）
# ---------------------------------------------------------------------------

def _local_name(tag) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def _docx_element_text(el) -> str:
    """按文档顺序渲染一个 XML 节点：w:p → 段落换行，w:tab → \\t，w:br → \\n。"""
    tag = _local_name(el.tag)
    # 属性容器（pPr/rPr/tab stops 等）里也有 <w:tab>，不能当成正文 tab 读；
    # 域代码 instrText、删除的修订文本 delText 也都不是正文。
    if tag.endswith("Pr") or tag in ("instrText", "delText"):
        return ""
    if tag == "t":
        return el.text or ""
    if tag == "tab":
        return "\t"
    if tag in ("br", "cr"):
        return "\n"
    if tag == "noBreakHyphen":
        return "-"
    if tag == "softHyphen":
        return ""
    text = "".join(_docx_element_text(child) for child in el)
    if tag == "p":
        return text + "\n"
    return text


def _read_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int) -> bytes:
    """有上限地读取 zip 成员（不信任中央目录里声明的 file_size）。"""
    try:
        with zf.open(info, "r") as fh:
            chunks = []
            total = 0
            while True:
                chunk = fh.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise ResumeExtractError(
                        "DOCX 解压后的内容过大（超过 10MB），已拒绝读取。"
                    )
                chunks.append(chunk)
            return b"".join(chunks)
    except ResumeExtractError:
        raise
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, ValueError) as exc:
        raise ResumeExtractError("DOCX 文件已损坏，无法读取。") from exc


def _extract_docx_text(data: bytes) -> str:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, ValueError) as exc:
        raise ResumeExtractError("DOCX 文件已损坏，或不是有效的 Word 文档。") from exc

    try:
        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise ResumeExtractError(
                    "DOCX 文件条目过多（超过 %d 个），已拒绝读取。" % MAX_DOCX_ENTRIES
                )
            declared = 0
            for info in infos:
                try:
                    declared += max(0, int(info.file_size))
                except (TypeError, ValueError):
                    declared += 0
                if declared > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise ResumeExtractError(
                        "DOCX 解压后的内容过大（超过 10MB），已拒绝读取。"
                    )
            try:
                info = zf.getinfo("word/document.xml")
            except KeyError as exc:
                raise ResumeExtractError(
                    "DOCX 文件缺少正文 word/document.xml，可能不是 Word 文档或已损坏。"
                ) from exc
            if info.flag_bits & 0x1:
                raise ResumeExtractError("DOCX 文件已加密，无法读取。请取消密码保护后再导入。")
            xml_bytes = _read_zip_member(zf, info, MAX_DOCX_XML_BYTES)
    except ResumeExtractError:
        raise
    except (zipfile.BadZipFile, OSError, EOFError, RuntimeError, ValueError) as exc:
        raise ResumeExtractError("DOCX 文件已损坏，无法读取。") from exc

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ResumeExtractError("DOCX 正文 XML 已损坏，无法读取。") from exc
    try:
        return _docx_element_text(root)
    except RecursionError as exc:
        raise ResumeExtractError("DOCX 文档结构过于复杂，无法读取。") from exc


# ---------------------------------------------------------------------------
# PDF：可选库 → pdftotext → macOS PDFKit（JXA / Swift）→ mdls
# ---------------------------------------------------------------------------

def _pdf_text_from_optional_libraries(data: bytes) -> str:
    """只使用已经安装的 pypdf / PyPDF2；没装或解析失败就返回空串。"""
    import importlib

    for module_name in ("pypdf", "PyPDF2"):
        try:
            module = importlib.import_module(module_name)
        except Exception:
            continue
        try:
            reader = module.PdfReader(io.BytesIO(data))
            parts = []
            for page in reader.pages:
                try:
                    parts.append(page.extract_text() or "")
                except Exception:
                    continue
            joined = "\n".join(parts)
            if joined.strip():
                return joined
        except Exception:
            continue
    return ""


def _pdf_text_from_pdftotext(data: bytes) -> str:
    exe = shutil.which("pdftotext")
    if not exe:
        return ""
    try:
        proc = subprocess.run(
            [exe, "-layout", "-enc", "UTF-8", "-", "-"],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=45,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", "replace")


# macOS 自带的 PDFKit 通过 OSA JavaScript（JXA）调用：无需编译，通常很快。
_PDFKIT_JXA_SCRIPT = r"""
ObjC.import("Foundation");
ObjC.import("PDFKit");
function run(argv) {
  var url = $.NSURL.fileURLWithPath(argv[0]);
  var doc = $.PDFDocument.alloc.initWithURL(url);
  if (!doc) { throw new Error("PDFKit cannot open the PDF"); }
  if (doc.isLocked) { throw new Error("PDF is locked"); }
  var parts = [];
  var n = Number(doc.pageCount || 0);
  for (var i = 0; i < n; i++) {
    var page = doc.pageAtIndex(i);
    if (!page) { continue; }
    var s = page.string;
    if (s && !s.isNil()) { parts.push(ObjC.unwrap(s)); }
  }
  return parts.join("\n");
}
"""

_PDFKIT_SWIFT_SCRIPT = r'''
import Foundation
import PDFKit

let args = CommandLine.arguments
guard args.count > 1, let doc = PDFDocument(url: URL(fileURLWithPath: args[1])) else {
    FileHandle.standardError.write(Data("PDFKit cannot open the PDF".utf8))
    exit(2)
}
if doc.isLocked {
    FileHandle.standardError.write(Data("PDF is locked".utf8))
    exit(3)
}
var parts = [String]()
for i in 0..<doc.pageCount {
    if let s = doc.page(at: i)?.string {
        parts.append(s)
    }
}
FileHandle.standardOutput.write(Data(parts.joined(separator: "\n").utf8))
'''


def _pdf_text_from_jxa(path: str, workdir: str) -> str:
    if sys.platform != "darwin":
        return ""
    exe = shutil.which("osascript")
    if not exe:
        return ""
    try:
        proc = subprocess.run(
            [exe, "-l", "JavaScript", "-e", _PDFKIT_JXA_SCRIPT, path],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=60,
            cwd=workdir,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", "replace")


def _pdf_text_from_swift(path: str, workdir: str) -> str:
    if sys.platform != "darwin":
        return ""
    exe = shutil.which("swift")
    if not exe:
        return ""
    script = os.path.join(workdir, "pdfkit_extract.swift")
    cache = os.path.join(tempfile.gettempdir(), "jobkit_resume_io_swift_cache")
    try:
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(_PDFKIT_SWIFT_SCRIPT)
        try:
            os.makedirs(cache, exist_ok=True)
        except OSError:
            cache = workdir
        proc = subprocess.run(
            [exe, "-module-cache-path", cache, script, path],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=150,
            cwd=workdir,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", "replace")


def _pdf_text_from_mdls(path: str) -> str:
    if sys.platform != "darwin":
        return ""
    exe = shutil.which("mdls")
    if not exe:
        return ""
    try:
        proc = subprocess.run(
            [exe, "-raw", "-name", "kMDItemTextContent", path],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    text = proc.stdout.decode("utf-8", "replace").strip()
    if not text or text == "(null)":
        return ""
    return text


def _pdf_text_from_macos(data: bytes) -> str:
    if sys.platform != "darwin":
        return ""
    with tempfile.TemporaryDirectory(prefix="jobkit_resume_io_") as tmpdir:
        path = os.path.join(tmpdir, "resume.pdf")
        with open(path, "wb") as fh:
            fh.write(data)
        text = _pdf_text_from_jxa(path, tmpdir)
        if text.strip():
            return text
        text = _pdf_text_from_swift(path, tmpdir)
        if text.strip():
            return text
        return _pdf_text_from_mdls(path)


def _extract_pdf_text(data: bytes) -> str:
    text = _pdf_text_from_optional_libraries(data)
    if text.strip():
        return text
    text = _pdf_text_from_pdftotext(data)
    if text.strip():
        return text
    try:
        text = _pdf_text_from_macos(data)
    except Exception:
        text = ""
    if text.strip():
        return text
    raise ResumeExtractError(PDF_FAILURE_MESSAGE)


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------

def extract_text(filename: str, data: bytes) -> str:
    """按文件后缀把简历字节流提取成纯文本；失败抛 ResumeExtractError。"""
    if isinstance(data, str):
        raise TypeError("data 必须是 bytes，不能是 str。")
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("data 必须是 bytes。")
    data = bytes(data)

    name = safe_filename(filename)
    ext = os.path.splitext(name)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        shown = ext if ext else "（无后缀）"
        raise ResumeExtractError(
            "不支持的文件格式 %s：请上传 .docx、.pdf、.md 或 .txt 简历。" % shown
        )
    if len(data) > MAX_FILE_BYTES:
        raise ResumeExtractError("文件过大（超过 20MB），无法读取。请压缩后再导入。")
    if not data:
        raise ResumeExtractError("文件是空的，没有可提取的文字。")

    if ext == ".docx":
        raw = _extract_docx_text(data)
    elif ext == ".pdf":
        raw = _extract_pdf_text(data)
    else:
        raw = _decode_text(data)

    text = _clean_text(raw or "")
    if not text:
        if ext == ".pdf":
            raise ResumeExtractError(PDF_FAILURE_MESSAGE)
        raise ResumeExtractError(
            "没有从文件中提取到任何文字。请确认文件不是空白或损坏；"
            "PDF 可导出为 .docx 或 .md 再导入。"
        )
    return text


def extract_to_markdown(filename: str, data: bytes) -> str:
    """返回 Markdown 文本：与 extract_text 一致，必要时补一级标题（不改原文）。"""
    text = extract_text(filename, data)
    first_line = ""
    for line in text.split("\n"):
        if line.strip():
            first_line = line.strip()
            break
    if first_line.startswith("# "):
        return text

    stem = os.path.splitext(safe_filename(filename))[0].strip()
    title = re.sub(r"[_\-]+", " ", stem)
    title = re.sub(r"[#*`]+", "", title).strip() or "简历"
    return "# %s\n\n%s" % (title, text)
