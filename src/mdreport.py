"""Markdown 报告导出。运行 python mdreport.py --help 查看命令。"""
import argparse
import os
import posixpath
from tempfile import TemporaryDirectory
from urllib.parse import unquote
from xml.etree import ElementTree as ET
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PROFILE = HERE / "profile.yaml"
if HERE.name == "scripts" and not DEFAULT_PROFILE.is_file():
    DEFAULT_PROFILE = HERE.parent / "assets/profiles/default.yaml"
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))

import docxpost  # noqa: E402

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
def load_profile(path: Path) -> dict:
    if yaml is None:
        sys.exit("缺少 pyyaml：pip install pyyaml")
    with open(path, encoding="utf-8") as f:
        try:
            raw = yaml.safe_load(f) or {}
        except yaml.YAMLError as exc:
            sys.exit(f"E201 请修正 YAML 配置 {path}：{exc}")
    if not isinstance(raw, dict) or not isinstance(raw.get("reference"), dict) or not raw["reference"].get("file"):
        sys.exit(f"E201 请在 {path} 指定 reference.file")

    for key in ("file", "source"):
        if raw["reference"].get(key):
            raw["reference"][key] = path.resolve().parent / raw["reference"][key]
    st = raw.get("styles", {})
    tb = raw.get("table", {})
    fg = raw.get("figure", {})
    ck = raw.get("checks", {})

    cfg = {
        "title_style": st.get("title", "Title"),
        "body_style": st.get("body", "Body Text"),
        "body_from": st.get("body_from", ["Body Text", "First Paragraph", "Compact"]),
        "table_caption_style": st.get("table_caption", "Table Caption"),
        "figure_caption_style": st.get("figure_caption", "Image Caption"),
        "code_style": st.get("code", "Source Code"),
        "shift_headings": st.get("shift_headings", True),
        "title_from_first_h1": st.get("title_from_first_h1", True),
        "table_caption_pattern": ck.get("table_caption_pattern", r"^表\s*\d+"),
        "center_figures": fg.get("center", True),
        "max_width_cm": fg.get("max_width_cm", 15.5),
        "list_hanging_twips": st.get("list_hanging_twips", 0),
        "info_line_pattern": st.get("info_line_pattern", ""),
        "info_line_size_hp": st.get("info_line_size_hp", 0),
    }
    cfg.update(ck)
    cfg.update(tb)
    return {"raw": raw, "cfg": cfg}


def ensure_reference(raw: dict, force=False) -> Path:
    ref = raw["reference"]["file"]
    if ref.is_file() and not force:
        return ref
    src = raw["reference"].get("source")
    if not src:
        sys.exit(f"E201 请恢复参考文档 {ref}，或在自定义配置中指定 reference.source")
    if src.resolve() == ref.resolve():
        sys.exit("E201 样板和参考文档必须使用不同路径")
    if not src.exists():
        sys.exit(f"样板文档不存在：{src}")
    print(f"[ref] 从 {src.name} 抽取样式 → {ref.name}")
    import build_reference
    info = build_reference.build(src, ref)
    print(f"[ref] {info['size_kb']} KB，{info['parts']} 个部件，"
          f"剔除图片 {info['removed_media']} 张")
    return ref


# --------------------------------------------------------------------------- #
# pandoc
# --------------------------------------------------------------------------- #
def run_pandoc(md: Path, out: Path, ref: Path, raw: dict):
    p = raw.get("pandoc", {})
    cmd = [
        "pandoc", str(md),
        "-f", p.get("from", "markdown+pipe_tables+tex_math_dollars+implicit_figures"),
        "-t", "docx",
        "--reference-doc", str(ref),
        "--wrap", p.get("wrap", "none"),
        "--resource-path", str(md.parent),
        "-o", str(out),
    ] + list(p.get("extra_args", []))
    if not shutil.which("pandoc"):
        sys.exit("E202 请安装 Pandoc 并加入 PATH，用 pandoc --version 验证")
    r = subprocess.run(cmd, capture_output=True)
    messages = r.stderr.decode("utf-8", "replace").strip()
    if messages and not r.returncode:
        if re.search("Could not fetch resource|Could not convert TeX math|Could not determine image size.*corrupt", messages, re.I):
            sys.exit("E203 请检查图片格式、路径或公式语法：" + messages)
        print("W203 " + messages)
    if r.returncode != 0:
        sys.exit("E203 Pandoc 转换失败，请检查输入、模板和参数：\n" + messages)


# --------------------------------------------------------------------------- #
# 体检
# --------------------------------------------------------------------------- #
def parse_md(md: Path, cfg: dict):
    lines = md.read_text(encoding="utf-8-sig").splitlines()
    headings, tables, captions, images = [], [], [], []
    fence = math_start = None
    caption = re.compile(cfg["table_caption_pattern"])
    for i, line in enumerate(lines, 1):
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + "{" + str(len(fence)) + r",}\s*", line):
                fence = None
            continue
        match = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if match:
            fence = match[1]
            fence_line = i
            continue
        text = re.sub(r"(`+).*?\1", "", line)
        if len(re.findall(r"(?<!\\)\$\$", text)) % 2:
            math_start = None if math_start else i
        match = re.match(r"^(#{1,6})\s+(.*)$", line)
        if match:
            headings.append((i, len(match[1]), match[2].strip()))
        if (line.lstrip().startswith("|") and i < len(lines)
                and re.fullmatch(r"\s*\|(?:\s*:?-+:?\s*\|)+\s*", lines[i])):
            tables.append(i)
        t = line.strip()
        if (caption.match(t) and len(t) <= 60 and "。" not in t
                and not re.match(r"^表\s*\d+\s*[与和是]", t)):
            captions.append((i, t))
        for match in re.finditer(r'(?<!\\)!\[[^\]]*\]\((<[^>]+>|(?:[^()]|\([^()]*\))+)\)', text):
            path = re.sub(r"""\s+(?:"[^"]*"|'[^']*')$""", "", match[1].strip()).strip("<>")
            if not re.match(r"(?:https?://|data:)", path, re.I):
                images.append((i, unquote(path)))
    return dict(lines=lines, headings=headings, table_starts=tables, captions=captions,
                images=images, fence=fence_line if fence else None, math=math_start)


def cmd_check(md: Path, prof: dict) -> int:
    info = parse_md(md, prof["cfg"])
    lines = info["lines"]
    problems, warns = [], []
    prev = 0
    for ln, lv, txt in info["headings"]:
        if txt and lv > prev + 1 and prev > 0 and not prof["cfg"].get("allow_heading_jump"):
            problems.append(f"第 {ln} 行 标题跳级：{prev} → {lv}（{txt[:24]}）")
        prev = lv

    # 2) 图片路径
    for ln, p in info["images"]:
        target = (md.parent / p).resolve()
        if not target.is_file():
            problems.append(f"第 {ln} 行 图片缺失，请检查相对路径：{target}")
        elif target.stat().st_size < 1024:
            warns.append(f"第 {ln} 行 图片过小（{target.stat().st_size} B）：{p}")

    # 3) 表题与表格一一对应，且在表格上方
    caps = info["captions"]
    ts = info["table_starts"]
    require = prof["cfg"].get("require_caption_above_table", True)
    if require and len(caps) != len(ts):
        warns.append(f"表题 {len(caps)} 个，表格 {len(ts)} 个，数量不一致"
                     "（有的表格可能是无编号的清单表，属正常）")
    cap_lines = [c[0] for c in caps]
    for t in ts:
        above = [c for c in cap_lines if 0 < t - c <= 3]
        if require and not above:
            warns.append(f"第 {t} 行 表格上方 3 行内没有表题")

    # 4) 表格列数一致性
    for t in ts:
        head = lines[t - 1]
        n = len(re.split(r"(?<!\\)\|", head.strip().strip("|")))
        j = t + 1
        while j < len(lines) and lines[j].lstrip().startswith("|"):
            c = len(re.split(r"(?<!\\)\|", lines[j].strip().strip("|")))
            if c != n:
                problems.append(f"第 {j+1} 行 表格列数 {c} ≠ 表头 {n}")
            j += 1

    if info["fence"]:
        problems.append(f"第 {info['fence']} 行 代码围栏未闭合，请补齐结束围栏")
    if info["math"]:
        warns.append(f"第 {info['math']} 行 请检查独立公式的 $$ 是否成对")
    words = len(re.findall(r"[\u4e00-\u9fff]", "".join(lines)))
    print(f"文件：{md.name}　汉字 {words} 字　标题 {len(info['headings'])} 个　"
          f"表格 {len(ts)} 个　图片 {len(info['images'])} 张　表题 {len(caps)} 个")
    for w in warns:
        print("W101 " + w)
    for p in problems:
        print("E101 " + p)
    return 1 if problems else 0


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def validate_docx(path: Path):
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith((".xml", ".rels")):
                ET.fromstring(z.read(name))
        doc = ET.fromstring(z.read("word/document.xml"))
        z.read("word/styles.xml")
        rels = ET.fromstring(z.read("word/_rels/document.xml.rels"))
        images = set()
        for rel in rels:
            if rel.get("Type", "").endswith("/image") and rel.get("TargetMode") != "External":
                target = posixpath.normpath(posixpath.join("word", unquote(rel.attrib["Target"])))
                if not z.read(target.lstrip("/")):
                    raise ValueError(f"图片为空：{target}")
                images.add(rel.attrib["Id"])
        embed = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
        for blip in doc.findall(".//{*}blip"):
            if embed in blip.attrib and blip.get(embed) not in images:
                raise ValueError("图片关系缺失，请检查源图片及模板")
        return tuple(len(doc.findall(".//{*}" + tag)) for tag in ("oMath", "drawing", "tbl"))


def cmd_build(md: Path, out: Path, prof: dict, do_pdf=False) -> int:
    md, out = md.resolve(), out.absolute()
    if md.suffix.lower() == ".docx":
        sys.exit("请提供 Markdown 源文件，转换已有 DOCX 请用 pdf 命令")
    if cmd_check(md, prof):
        return 1
    ref = ensure_reference(prof["raw"])
    source = prof["raw"]["reference"].get("source")
    if out.resolve() in (ref.resolve(), md) or (source and out.resolve() == source.resolve()):
        sys.exit("请用 -o 指定不同于模板或源文件的输出路径")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".mdreport-") as work:
        tmp = Path(work) / "report.docx"
        run_pandoc(md, tmp, ref, prof["raw"])
        before = validate_docx(tmp)
        docxpost.process(tmp, tmp, prof["cfg"], verbose=False)
        counts = validate_docx(tmp)
        if counts != before:
            sys.exit("E301 后处理改变了公式、图片或表格数量，请检查模板与源文档")
        try:
            os.replace(tmp, out)
        except PermissionError:
            if not out.is_file():
                raise
            for n in range(1, 101):
                alt = out.with_name(out.stem + "_导出" + (str(n) if n > 1 else "") + ".docx")
                try:
                    with alt.open("xb") as dst, tmp.open("rb") as src:
                        shutil.copyfileobj(src, dst)
                except FileExistsError:
                    continue
                out = alt
                print("W302 目标占用或只读，已另存")
                break
            else:
                raise
    print("DOCX 结构检查通过，数学对象 %d，绘图 %d，表格 %d" % counts)
    print(f"DOCX: {out}", flush=True)
    print("未执行页面视觉复核。")
    if do_pdf:
        return cmd_pdf(out)
    return 0


def find_soffice():
    candidates = [shutil.which("soffice"), r"C:\Program Files\LibreOffice\program\soffice.exe",
                  r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"]
    return next((c for c in candidates if c and Path(c).is_file()), None)


def cmd_pdf(docx: Path) -> int:
    docx = docx.resolve()
    if not docx.is_file() or docx.suffix.lower() != ".docx":
        sys.exit(f"请指定已有 DOCX 文件：{docx}")
    soffice = find_soffice()
    try:
        if not soffice:
            raise RuntimeError("请安装 LibreOffice 或将 soffice 加入 PATH")
        pdf = docx.with_suffix(".pdf")
        with TemporaryDirectory(dir=docx.parent, prefix=".mdreport-") as work:
            profile = (Path(work) / "lo").as_uri()
            result = subprocess.run([soffice, "-env:UserInstallation=" + profile, "--headless",
                                     "--convert-to", "pdf", "--outdir", work, str(docx)],
                                    capture_output=True, timeout=600)
            fresh = Path(work) / pdf.name
            if result.returncode or not fresh.is_file():
                raise RuntimeError((result.stderr or result.stdout).decode("utf-8", "replace") or "未生成新 PDF")
            with fresh.open("rb") as f:
                if f.read(5) != b"%PDF-":
                    raise RuntimeError("渲染器未生成有效 PDF")
            os.replace(fresh, pdf)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"E401 已保留 DOCX，PDF 未导出。请检查 LibreOffice 和输出权限后重试 pdf 命令。{exc}",
              file=sys.stderr)
        return 2
    print(f"PDF: {pdf}")
    try:
        import pymupdf
        with pymupdf.open(pdf) as document:
            print(f"页数：{document.page_count}")
    except ImportError:
        pass
    except Exception as exc:
        print(f"W402 无法读取页数：{exc}")
    return 0


def cmd_styles(ref: Path):
    with zipfile.ZipFile(ref) as z:
        book = docxpost.StyleBook(z.read("word/styles.xml").decode("utf-8"))
    want = ["Normal", "Body Text", "First Paragraph", "Compact", "Title",
            "heading 1", "heading 2", "heading 3", "caption", "Table Caption",
            "Image Caption", "Captioned Figure", "Source Code", "Table"]
    print(f"参考文档：{ref.name}")
    for n in want:
        sid = book.sid(n)
        print(f"  {'✓' if sid else '✗'} {n:20s} {'styleId=' + sid if sid else '（缺少）'}")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="mdreport", description="Markdown → Word 报告导出")
    ap.add_argument("command", choices=["build", "check", "pdf", "styles"])
    ap.add_argument("target", nargs="?", help="build/check 传 md；pdf 传 docx；styles 传模板")
    ap.add_argument("-o", "--output", help="输出 docx 路径")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE))
    ap.add_argument("--pdf", action="store_true", help="顺带导出 PDF")
    ap.add_argument("--rebuild-ref", action="store_true", help="强制重建参考文档")
    a = ap.parse_args()

    if a.command == "pdf":
        if not a.target:
            sys.exit("请给出 docx 路径")
        sys.exit(cmd_pdf(Path(a.target)))
    prof = load_profile(Path(a.profile))

    if a.command == "build":
        if not a.target:
            sys.exit("请给出 Markdown 路径")
        md = Path(a.target)
        out = Path(a.output) if a.output else md.with_suffix(".docx")
        if out.suffix.lower() != ".docx":
            out = out.with_suffix(".docx")
        if a.rebuild_ref:
            ensure_reference(prof["raw"], force=True)
        sys.exit(cmd_build(md, out, prof, a.pdf))

    if a.command == "check":
        if not a.target:
            sys.exit("请给出 Markdown 路径")
        sys.exit(cmd_check(Path(a.target), prof))

    if a.command == "styles":
        ref = Path(a.target) if a.target else ensure_reference(prof["raw"])
        if not ref.exists():
            sys.exit(f"找不到模板文件：{ref}")
        sys.exit(cmd_styles(ref))


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError, KeyError, ET.ParseError, zipfile.BadZipFile, re.error) as exc:
        sys.exit(f"E300 请检查文件路径、权限、配置和 DOCX 完整性：{exc}")
