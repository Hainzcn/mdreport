"""Markdown 报告导出。运行 python mdreport.py --help 查看命令。"""
import argparse
from contextlib import ExitStack
from copy import deepcopy
import json
import math
import os
import platform
import posixpath
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote
from xml.parsers.expat import ExpatError
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))

import environment
import diagrams
import cover
import style_analysis
import optimization
import history  # noqa: E402
import docxpost  # noqa: E402
import review_config  # noqa: E402
import page_breaks  # noqa: E402
import profiles  # noqa: E402
import publishing  # noqa: E402
import anchors
import source_checks  # noqa: E402
import word_fields  # noqa: E402
import page_cache  # noqa: E402
from rendering import render, title_probe, tool_version  # noqa: E402
from reporting import BuildError, Result  # noqa: E402

DEFAULT_PROFILE = profiles.DEFAULT
DEFAULT_READER = "markdown+pipe_tables+tex_math_dollars+implicit_figures"

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
def project_defaults(args, root, options):
    """Apply only declared publishing defaults. Never guess among nearby files."""
    root = root.resolve()
    path = root / "mdreport.yaml"
    if args.no_project_config or not path.is_file():
        return
    if yaml is None:
        raise BuildError("E200", "缺少 PyYAML，请运行 python -m pip install PyYAML")
    try:
        data = cover.read_yaml(path)
        if not isinstance(data, dict):
            raise ValueError("请填写项目设置映射")
        keys = {"profile", "bibliography", "csl", "toc", "toc_depth"}
        if not keys.intersection(data) and ("extends" in data or "reference" in data):
            return  # A legacy profile with this filename still requires --profile.
        keys.update(("mermaid", "cover", "bibliography_position", "toc_fallback"))
        if "toc_fallback" in data:
            if data["toc_fallback"] not in ("pending", "libreoffice"):
                raise ValueError("toc_fallback 需要 pending 或 libreoffice")
            if args.command == "build":
                options.setdefault("toc_fallback", data["toc_fallback"])
        if "bibliography_position" in data:
            if data["bibliography_position"] not in ("before_appendix", "end"):
                raise ValueError("bibliography_position 需要 before_appendix 或 end")
            options.setdefault("bibliography_position", data["bibliography_position"])
        if "cover" in data:
            options["cover_config"] = str(path)
        for name in data:
            if name not in keys:
                raise ValueError(f"不支持项目字段 {name}，排版设置请放入单独的 profile 文件")

        def string(name, value):
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise ValueError(f"{name} 需要非空字符串")
            return value

        if "mermaid" in data:
            theme = diagrams.settings(data["mermaid"]).get("theme")
            if theme:
                options["mermaid_theme"] = theme
        if "profile" in data and args.profile is DEFAULT_PROFILE:
            name = string("profile", data["profile"])
            if re.fullmatch(r"(?:(?:project|user):)?[\w-]+", name):
                args.profile = profiles.resolve(name, root)
            elif Path(name).suffix.lower() in (".yaml", ".yml"):
                args.profile = root / name
            else:
                raise ValueError("profile 需要模板名或 YAML 路径")
            options["auto_profile"] = True
        if "bibliography" in data and not args.bibliography:
            items = data["bibliography"]
            args.bibliography = [root / string("bibliography", v)
                                 for v in (items if isinstance(items, list) else [items])]
        if "csl" in data and not args.csl:
            args.csl = root / string("csl", data["csl"])
        depth = data.get("toc_depth")
        if "toc_depth" in data and (type(depth) is not int or not 1 <= depth <= 6):
            raise ValueError("toc_depth 需要 1 到 6 的整数")
        toc = data.get("toc", depth is not None)
        if type(toc) is not bool:
            raise ValueError("toc 需要 true 或 false")
        if args.command == "build" and not args.no_toc and not args.toc_depth and (args.toc or toc):
            args.toc_depth = depth or 3
        options["project_config"] = str(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise BuildError("E201", f"请检查 {path}。{exc}。可用 --no-project-config 跳过。") from exc


def user_preferences(*, creating=False):
    """Load personal preferences only for the requested build/check/doctor."""
    location = os.getenv("MDREPORT_CONFIG")
    user = {}
    source = None
    if location != "off":
        config = Path(location).expanduser() if location else Path.home() / ".mdreport/config.yaml"
        if (location and not creating) or config.exists():
            if yaml is None:
                raise BuildError("E200", "缺少 PyYAML，请运行 python -m pip install PyYAML")
            try:
                data = cover.read_yaml(config)
                if not isinstance(data, dict) or not data or not set(data) <= {"review", "mermaid", "default_profile"}:
                    raise ValueError("用户配置仅支持 review、mermaid 和 default_profile")
                review_config.resolve(data.get("review", {}))
                diagrams.settings(data.get("mermaid", {}), personal=True)
                default = data.get("default_profile", "default")
                if not isinstance(default, str) or (default not in profiles.BUNDLED and not
                        re.fullmatch(r"user:[\w-]{1,64}", default)):
                    raise ValueError("default_profile 请使用内置名或 user:名称")
                user = data
                source = str(config.resolve())
            except (OSError, ValueError, yaml.YAMLError) as exc:
                raise BuildError("E201", f"请检查用户配置 {config}。{exc}") from exc
    return user, source


def configured_profile(path, *, automatic=False, preferences=None):
    user, source = preferences if preferences is not None else user_preferences()
    prof = load_profile(path, user=user.get("review"), themes=user.get("mermaid"))
    if automatic:
        # A report directory cannot opt into executable readers/filters or template writes.
        pandoc = prof["raw"].get("pandoc", {})
        reader = pandoc.get("from", DEFAULT_READER)
        if (pandoc.get("extra_args") or not isinstance(reader, str)
                or not re.fullmatch(r"[a-zA-Z][\w+-]*", reader)
                or pandoc.get("wrap", "none") not in ("none", "auto", "preserve")):
            raise BuildError("E201", f"自动模板不支持额外 Pandoc 参数或自定义读取器。确认后请显式指定 --profile \"{path}\"。")
        if not prof["raw"]["reference"]["file"].is_file():
            raise BuildError("E201", f"自动模板须有现成的参考文档。如需重建请显式指定 --profile \"{path}\"。")
    prof["user_config"] = source
    return prof


def load_profile(path: Path, parents=(), *, user=None, themes=None) -> dict:
    if yaml is None:
        raise BuildError("E200", "缺少 PyYAML，请运行 python -m pip install PyYAML")
    path = path.resolve()
    if path in parents or len(parents) >= 32:
        chain = " → ".join(p.name for p in (*parents, path))
        raise BuildError("E201", f"配置循环继承或继承过深。{chain}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise BuildError("E201", f"请检查 YAML 配置 {path}。{exc}") from exc
    chain = [str(path)]
    themes = themes or {}
    try:
        declared = diagrams.settings(raw.get("mermaid", {})).get("theme") if isinstance(raw, dict) else None
    except ValueError as exc:
        raise BuildError("E201", f"{path}。{exc}") from exc
    inherited_theme = themes.get("theme", "default")
    if isinstance(raw, dict) and "extends" in raw:
        parent = raw.pop("extends")
        if not isinstance(parent, str) or not parent.strip():
            raise BuildError("E201", "extends 请填写内置配置名或 YAML 路径。")
        base_path = profiles.BUNDLED.get(parent)
        if base_path is None:
            if Path(parent).suffix.lower() not in (".yaml", ".yml"):
                raise BuildError("E201", f"未找到内置配置 {parent}，也可使用相对 YAML 路径。")
            base_path = path.parent / parent
        inherited = load_profile(base_path, (*parents, path), user=user, themes=themes)
        inherited_theme = inherited["mermaid_theme"]
        chain += inherited["chain"]
        base = inherited["raw"]
        for key, value in raw.items():
            if key == "review":
                try:
                    base[key] = review_config.merge(base.get(key, {}), value)
                except ValueError as exc:
                    raise BuildError("E201", f"{path}。{exc}") from exc
            elif isinstance(value, dict) and isinstance(base.get(key), dict) and key != "reference":
                base[key].update(value)
            else:
                base[key] = value
        raw = base
    if not isinstance(raw, dict) or not isinstance(raw.get("reference"), dict) or not raw["reference"].get("file"):
        raise BuildError("E201", f"请在 {path} 指定 reference.file")

    # Each bundled profile has an independent personal default, even though
    # academic inherits its Word formatting from default.
    bundled = next((k for k, p in profiles.BUNDLED.items() if path == p.resolve()), None)
    per_profile = themes.get("profiles", {})
    if bundled:
        theme = per_profile.get(bundled, themes.get("theme", declared or "default"))
    else:
        name = path.parent.name if path.name == "profile.yaml" else path.stem
        theme = declared or per_profile.get(name, inherited_theme)

    for key in ("file", "source"):
        if raw["reference"].get(key):
            if not isinstance(raw["reference"][key], (str, Path)):
                raise BuildError("E201", f"请在 {path} 将 reference.{key} 设为文件路径")
            raw["reference"][key] = path.resolve().parent / raw["reference"][key]
    for key in ("styles", "checks", "table", "figure", "code", "review", "pandoc", "numbering", "pagination"):
        if key in raw and not isinstance(raw[key], dict):
            raise BuildError("E201", f"请在 {path} 将 {key} 设为键值映射")
    extra = raw.get("pandoc", {}).get("extra_args", [])
    if not isinstance(extra, list) or not all(isinstance(arg, str) for arg in extra):
        raise BuildError("E201", "请将 pandoc.extra_args 设为字符串列表")
    st = raw.get("styles", {})
    for role in profiles.ROLES:
        if role in st and (not isinstance(st[role], str) or not st[role].strip()):
            raise BuildError("E201", f"styles.{role} 请填写 Word 样式名。")
    tb = raw.get("table", {})
    for name in ("header_border", "row_border", "outer_border"):
        spec = tb.get(name, {})
        if (not isinstance(spec, dict) or spec.get("val", "single") not in ("none", "nil", "single", "double", "dotted", "dashed")
                or type(spec.get("sz", 4)) is not int or not 0 <= spec.get("sz", 4) <= 96
                or not re.fullmatch(r"(?:[A-Fa-f0-9]{6}|auto)", str(spec.get("color", "000000")))):
            raise BuildError("E201", f"请检查 table.{name} 的 val、sz（0～96）和六位颜色值。")
    fg = raw.get("figure", {})
    code = raw.get("code", {})
    numbering = raw.get("numbering", {})
    if numbering.get("level1_style", "chinese") not in ("chinese", "arabic"):
        raise BuildError("E201", "numbering.level1_style 请填写 chinese 或 arabic")
    if numbering.get("caption_number_mode", "keep") not in ("keep", "auto"):
        raise BuildError("E201", "numbering.caption_number_mode 请填写 keep 或 auto")
    excluded = numbering.get("unnumbered_titles", [])
    if not isinstance(numbering.get("enabled", True), bool):
        raise BuildError("E201", "numbering.enabled 请填写 true 或 false")
    if numbering.get("captions", "continuous") not in ("continuous", "chapter"):
        raise BuildError("E201", "numbering.captions 请填写 continuous 或 chapter")
    if not isinstance(excluded, list) or not all(isinstance(t, str) and t.strip() for t in excluded):
        raise BuildError("E201", "numbering.unnumbered_titles 请填写标题文字列表")
    try:
        review = review_config.resolve(user or {}, raw.get("review", {}))
    except ValueError as exc:
        raise BuildError("E201", f"{path}。{exc}") from exc
    for name in ("font", "east_asia_font"):
        if name in code and not isinstance(code[name], str):
            raise BuildError("E201", f"请将 code.{name} 设为字体名称")
    if "background" in code and not re.fullmatch(r"[0-9a-fA-F]{6}", str(code["background"])):
        raise BuildError("E201", '请将 code.background 设为六位色值，如 "F2F4F7"')
    size = code.get("size_pt", 9)
    if type(size) not in (int, float) or not 1 <= size <= 1638 or size * 2 != int(size * 2):
        raise BuildError("E201", "code.size_pt 应为以半磅为单位的正字号，如 9 或 9.5")
    limit = code.get("keep_together_max_lines", 6)
    if type(limit) is not int or limit < 0 or not isinstance(code.get("highlight", True), bool):
        raise BuildError("E201", "code.keep_together_max_lines 须为非负整数，highlight 须为 true 或 false")
    limits = {k: fg[k] for k in ("max_width_cm", "landscape_max_width_cm", "portrait_max_width_cm") if k in fg}
    for key, value in limits.items():
        if type(value) not in (int, float) or not 0 < value < math.inf:
            raise BuildError("E201", f"figure.{key} 须为正数")
    size = st.get("title_size_pt")
    if "title_size_pt" in st and (type(size) not in (int, float) or not 1 <= size <= 1638
                                   or int(size * 2) != size * 2):
        raise BuildError("E201", "styles.title_size_pt 请填写 1 至 1638 磅的整数或半磅值")
    ck = raw.get("checks", {})

    cfg = {
        "faithful": raw.get("mode") == "faithful",
        "title_style": st.get("title", "Title"),
        "title_size_pt": size,
        "body_style": st.get("body", "Body Text"),
        "body_from": st.get("body_from", ["Body Text", "First Paragraph", "Compact"]),
        "table_caption_style": st.get("table_caption", "Caption"),
        "figure_caption_style": st.get("figure_caption", "Caption"),
        "code_style": st.get("code", "Source Code"),
        "heading_styles": {i: st[f"heading{i}"] for i in range(1, 7) if f"heading{i}" in st},
        "table_style": st.get("table", "Table"),
        "code": code,
        "numbering": numbering,
        "pagination": page_breaks.settings(raw.get("pagination", {})),
        "shift_headings": st.get("shift_headings", True),
        "title_from_first_h1": st.get("title_from_first_h1", True),
        "table_caption_pattern": ck.get("table_caption_pattern", r"^表\s*(?:[A-Za-z][.-])?\d+"),
        "center_figures": fg.get("center", True),
        **limits,
        "list_hanging_twips": st.get("list_hanging_twips"),
        "info_line_pattern": st.get("info_line_pattern", ""),
        "info_line_size_hp": st.get("info_line_size_hp", 0),
    }
    cfg.update(ck)
    cfg.update(tb)
    for key in ("table_caption_pattern", "info_line_pattern"):
        try:
            re.compile(cfg[key])
        except (re.error, TypeError) as exc:
            raise BuildError("E201", f"请修正 {path} 中的正则表达式 {key}。{exc}") from exc
    return {"raw": raw, "cfg": cfg, "review": review, "chain": chain, "mermaid_theme": theme}


def ensure_reference(raw: dict, force=False, *, inspect_only=False) -> Path:
    ref = raw["reference"]["file"]
    if ref.is_file() and not force:
        return ref
    src = raw["reference"].get("source")
    if not src:
        raise BuildError("E201", f"请恢复参考文档 {ref}，或在自定义配置中指定 reference.source")
    if src.resolve() == ref.resolve():
        raise BuildError("E201", "样板和参考文档必须使用不同路径")
    if not src.is_file():
        raise BuildError("E201", f"请检查样板文档路径：{src}")
    if inspect_only:
        return src
    import build_reference
    build_reference.build(src, ref, fallback=load_profile(DEFAULT_PROFILE)["raw"]["reference"]["file"])
    return ref


# --------------------------------------------------------------------------- #
# pandoc
# --------------------------------------------------------------------------- #
def run_pandoc(md: Path, out: Path, ref: Path, raw: dict, result: Result):
    p = raw.get("pandoc", {})
    cmd = [
        "pandoc", str(md),
        "-f", p.get("from", DEFAULT_READER),
        "-t", "docx" if out else "json",
        "--wrap", p.get("wrap", "none"),
        "--resource-path", str(md.parent),
    ]
    if out:
        cmd.extend(["--reference-doc", str(ref), "-o", str(out)])
    cmd.extend(p.get("extra_args", []))
    cmd.extend(result.trace["publishing"]["pandoc_args"])
    if raw.get("code", {}).get("highlight") is False:
        cmd.append("--syntax-highlighting=none")
    if not shutil.which("pandoc"):
        raise BuildError("E202", "请安装 Pandoc 并加入 PATH，用 pandoc --version 验证")
    text = result.layout.get("pandoc_text")
    if text is not None:
        cmd[1] = "-"
    with ExitStack() as stack:
        if out and result.layout.get("diagram_images"):
            folder = Path(stack.enter_context(TemporaryDirectory(prefix="mdreport-images-")))
            for name, data in result.layout["diagram_images"].items():
                (folder / name).write_bytes(data)
            cmd[cmd.index("--resource-path")+1] = os.pathsep.join((str(folder), str(md.parent)))
        r = subprocess.run(cmd, capture_output=True, input=text.encode("utf8") if text is not None else None)
    messages = r.stderr.decode("utf-8", "replace").strip()
    other = []
    for message in messages.splitlines():
        if not message.startswith("MDREPORT_NOTE "):
            other.append(message)
            continue
        note = json.loads(message.split(" ", 1)[1])
        key, kind = note["identifier"], note["subtype"]
        if kind in ("duplicate_label", "double_parentheses"):
            if result.layout.get("preflight"):
                fix = "去掉外层括号" if kind == "double_parentheses" else "去掉引用前重复的图或表"
                result.issue("W122", f"#{key} 的引用会重复显示，{fix}。", suggested_fix=fix, **note)
            continue
        if kind == "duplicate_anchor" and any(d.get("identifier") == key and
                d.get("subtype") == kind and "first_line" in d for d in result.diagnostics):
            continue
        problem = {"duplicate_anchor": "重复的交叉引用标识", "unresolved_ref": "未找到交叉引用",
                   "empty_label": "请填写引用的显示文字"}[kind]
        lines = result.layout.get("link_lines", {}).get(key)
        if kind == "duplicate_anchor":
            locations = result.layout.get("definition_lines", {}).get(key, [])
            if len(locations) > 1:
                note.update(first_line=locations[0], line=locations[-1])
            elif locations:
                note.update(line=locations[0])
        elif lines:
            note.update(line=lines[0], lines=lines)
        result.issue("E105", f"{problem} #{key}，请核对标识和显示文字。", suggested_fix="核对目标标识、唯一性和显示文字。", **note)
    messages = "\n".join(other)
    result.trace["pandoc"] = dict(returncode=r.returncode, stderr=messages)
    publishing.conversion_errors(messages, r.returncode, result.layout)
    if not r.returncode:
        result.layout["checks_complete"] = True
    if messages and not r.returncode:
        if re.search("Could not fetch resource|Could not convert TeX math|Could not determine image size.*corrupt", messages, re.I):
            raise BuildError("E203", "请检查图片格式、路径或公式语法：" + messages)
        result.issue("W203", "请核对 Pandoc 提示：" + messages)
    if r.returncode != 0:
        raise BuildError("E203", "Pandoc 转换失败，请检查输入、模板和参数：\n" + messages)


# --------------------------------------------------------------------------- #
# 体检
# --------------------------------------------------------------------------- #
def parse_md(md: Path, cfg: dict, result: Result):
    text = result.layout.get("input_text")
    if text is None:
        text = md.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    fences = {}
    original = lines.copy()
    markers = []
    masked = source_checks.mask_blocks(lines, result, fences, markers)
    if markers:
        anchors.normalize(lines, masked, markers, result)
    for line in fences:
        try:
            masked[line-1] = source_checks.diagram_image(lines[line-1], line)
        except ValueError as exc:
            result.issue("E123", str(exc), line=line, subtype="mermaid_attributes")
    headings, captions, images = [], [], []
    caption = re.compile(cfg["table_caption_pattern"])
    for i, line in enumerate(masked, 1):
        text = line.replace("\0", "")
        match = re.match(r"^(#{1,6})\s+(.*)$", text)
        if match:
            headings.append((i, len(match[1]), match[2].strip()))
        t = re.sub(r"^\[(.+)\]\{#[^}]+\}$", r"\1", text.strip())
        if (caption.match(t) and len(t) <= 60 and "。" not in t
                and not re.match(r"^表\s*(?:(?:[A-Za-z]|\d+)[.-])?\d+\s*[与和是]", t)):
            captions.append((i, t))
        for match in source_checks.IMAGE.finditer(text):
            path = re.sub(r"""\s+(?:"[^"]*"|'[^']*')$""", "", match[2].strip()).strip("<>")
            if not re.match(r"(?:https?://|data:)", path, re.I):
                images.append((i, unquote(path)))
    return dict(lines=lines, original=original, masked=masked, headings=headings, captions=captions, images=images, diagrams=fences)


def check_source(md: Path, prof: dict, result: Result):
    result.layout.setdefault("caption_numbering", prof["cfg"].get("numbering", {}).get("captions", "continuous"))
    result.layout.setdefault("caption_number_mode", prof["cfg"].get("numbering", {}).get("caption_number_mode", "keep"))
    info = parse_md(md, prof["cfg"], result)
    if result.layout.get("cover_config") or result.layout.get("cover_enabled"):
        result.layout["review_settings"] = prof["review"]
        cover.configure(md, info, prof, result, DEFAULT_READER)
    lines = info["lines"]
    reader = prof["raw"].get("pandoc", {}).get("from", DEFAULT_READER)
    source_checks.inspect_source(info, prof["cfg"], result, reader)
    anchors.index(info, prof["cfg"], result)
    requests = result.layout["image_requests_all"]
    source_checks.suggest_citations(md, result)
    if result.layout.get("suggest_profiles"):
        candidates = profiles.suggestions(md, result.layout["suggest_profiles"])
        if candidates:
            args = " 或 ".join(f'--profile "{name}"' for name in candidates)
            result.issue("I117", "发现项目模板，未自动应用。可选 " + args, severity="info",
                         profiles=candidates)
    result.layout["shift_headings"] = prof["cfg"].get("shift_headings", True)
    publishing.pandoc_args(lines, result)
    prev = 0
    for ln, lv, txt in info["headings"]:
        if txt and lv > prev + 1 and prev > 0 and not prof["cfg"].get("allow_heading_jump"):
            result.issue("E101", f"标题跳级 {prev} → {lv}，请补齐层级或调整标题（{txt[:24]}）", line=ln, subtype="heading_jump")
        prev = lv

    # 图片路径
    for ln, p in info["images"]:
        if ln in info["diagrams"] or (p.lower().endswith(".mmd") and p.startswith(("//", "\\\\"))):
            continue
        target = (md.parent / p).resolve()
        if not target.is_file():
            result.issue("E101", f"图片缺失，请检查相对路径：{target}", line=ln, subtype="missing_image", suggested_fix="核对图片路径和文件名。")
        elif target.suffix.lower() != ".mmd" and target.stat().st_size < 1024:
            result.issue("W101", f"图片较小（{target.stat().st_size} B），请检查清晰度：{p}", line=ln)

    # 表题与表格一一对应，且在表格上方
    caps = info["captions"]
    ts = info["table_starts"]
    require = prof["cfg"].get("require_caption_above_table", True)
    if require and len(caps) != len(ts):
        result.issue("W101", f"表题 {len(caps)} 个，表格 {len(ts)} 个，请核对编号。清单表可不编号。")
    cap_lines = [c[0] for c in caps]
    for t in ts:
        above = [c for c in cap_lines if 0 < t - c <= 3]
        if require and not above:
            result.issue("W101", "表格上方 3 行内没有表题，需要编号时请补写。", line=t)

    words = len(re.findall(r"[\u4e00-\u9fff]", "".join(lines)))
    result.source = dict(path=str(md), characters=words, headings=len(info["headings"]),
                         tables=len(ts), images=len(info["images"]), captions=len(caps))
    result.layout.setdefault("mermaid_theme", prof["mermaid_theme"])
    diagrams.prepare(md, lines, result)
    if (result.layout.get("edited_lines") or "input_text" in result.layout or result.layout.get("diagram_images") or
            any(source_checks.RELATIVE.intersection(r["attributes"]) for r in requests)):
        result.layout["pandoc_text"] = source_checks.rewrite_images("\n".join(lines), requests)
    ok = not any(d["severity"] == "error" for d in result.diagnostics)
    if not result.trace["publishing"]["pandoc_args"]:
        result.layout["checks_complete"] = True
    elif not ok:
        # Preserve other diagnostics while gathering all unresolved local links.
        run_pandoc(md, None, None, prof["raw"], result)
    return ok


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def validate_docx(path: Path, *, final=False):
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith((".xml", ".rels")):
                ET.fromstring(z.read(name))
        doc = ET.fromstring(z.read("word/document.xml"))
        styles = ET.fromstring(z.read("word/styles.xml"))
        if final:
            w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            for tag, kind in (("pStyle", "paragraph"), ("tblStyle", "table"), ("rStyle", "character")):
                known = {s.get(w + "styleId") for s in styles.iter(w + "style") if s.get(w + "type") == kind}
                missing = {s.get(w + "val", "") for s in doc.iter(w + tag)} - known
                if missing:
                    raise BuildError("E301", "请重新导入样板或补齐所用的 Word 样式。" + ", ".join(sorted(missing)))
            for size in doc.iter("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent"):
                if any(int(size.get(dim, "0")) <= 0 for dim in ("cx", "cy")):
                    raise BuildError("E301", "图片尺寸无效，请核对图片宽高。")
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


def publish_docx(tmp: Path, out: Path, result: Result):
    try:
        os.replace(tmp, out)
        return out
    except PermissionError:
        if not out.is_file():
            raise
        for n in range(1, 101):
            alt = out.with_name(out.stem + "_导出" + (str(n) if n > 1 else "") + ".docx")
            if result.trace.get("pdf_requested") and alt.with_suffix(".pdf").exists():
                continue
            try:
                with alt.open("xb") as dst, tmp.open("rb") as src:
                    shutil.copyfileobj(src, dst)
            except FileExistsError:
                continue
            result.issue("W302", f"目标占用或只读，可能正在 Word 中打开。本次已另存到 {alt}。",
                         priority="P0", requested_output=str(out), output_docx=str(alt))
            return alt
        raise


def fitted_config(tmp, cfg, result):
    if not result.layout.get("fit_title") or cfg.get("title_size_pt") is not None:
        return cfg
    layout = deepcopy(result.layout)
    probe = tmp.with_name("probe.docx")
    docxpost.process(tmp, probe, deepcopy(cfg), verbose=False, layout=layout)
    if not layout.get("report_title"):
        return cfg
    try:
        hint = title_probe(probe, layout)
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        result.issue("W407", f"题目试排失败，保留原字号。{exc}")
        return cfg
    if not hint or "suggested_pt" not in hint:
        return cfg
    result.issue("I313", "题目末行孤字，已由 {current_pt:g} 磅调整为 {suggested_pt:g} 磅。".format(**hint),
                 severity="info", current_pt=hint["current_pt"], suggested_pt=hint["suggested_pt"])
    return dict(cfg, title_size_pt=hint["suggested_pt"])


def build_docx(md, out, prof, result, rebuild):
    if md.suffix.lower() == ".docx":
        raise BuildError("E101", "请提供 Markdown 源文件，转换已有 DOCX 请用 pdf 命令")
    if not check_source(md, prof, result):
        return
    raw = prof["raw"]
    review = dict(prof["review"])
    if "review_quality" in result.layout:
        review["quality"] = result.layout["review_quality"]
    result.layout.update(review_settings=review, page_number_corner=review["page_number_corner"],
                         pages_per_sheet=review["pages_per_sheet"], review_quality=review["quality"])
    result.trace.update(user_config=prof.get("user_config"), review_settings=review)
    for original in (md, raw["reference"]["file"], raw["reference"].get("source")):
        if original and out.resolve() == original.resolve():
            raise BuildError("E300", "请用 -o 指定不同于模板或源文件的输出路径")
    ref = ensure_reference(raw, force=rebuild)
    result.trace["reference"] = str(ref.resolve())
    if result.layout.get("review_requested"):
        optimization.inputs(result, md, prof)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".mdreport-") as work:
        tmp = Path(work) / "report.docx"
        run_pandoc(md, tmp, ref, raw, result)
        if any(d["severity"] == "error" for d in result.diagnostics):
            return
        before = validate_docx(tmp)
        cfg = fitted_config(tmp, prof["cfg"], result)
        result.trace["postprocess"] = docxpost.process(tmp, tmp, cfg, verbose=False,
                                                      layout=result.layout)
        for issue in result.layout.get("diagnostics", []):
            result.issue(**issue)
        for req in result.layout["image_requests"]:
            if req.get("rendered_path"):
                result.issue("E123", "未能在 DOCX 中定位 Mermaid 插图，请核对图片语法和围栏位置。",
                             line=req["line"], subtype="mermaid_embedding")
                return
            if {"height-delta", "height-scale"}.intersection(req["attributes"]):
                result.issue("E101", "未能匹配相对高度的插图，请核对路径和图片语法。", line=req["line"])
                return
        for key in ("tables", "figure_sizes", "formula_cells", "equations", "page_breaks"):
            if key in result.layout:
                result.trace[key] = result.layout[key]
        for row in result.layout.get("equations", []):
            if row["split"]:
                result.issue("I316", f"公式 {row['label']} 较长，编号另起一行右对齐。", severity="info")
        if result.layout.get("toc") or result.trace["postprocess"]["reference_fields"]:
            page_cache.prepare(tmp, result)
        counts = validate_docx(tmp, final=True)
        cover_images = sum(row["type"] == "image" for row in result.layout.get("cover_rows", []))
        if counts != (before[0], before[1] + cover_images, before[2]):
            raise BuildError("E301", "后处理改变了公式、图片或表格数量，请检查模板与源文档")
        result.counts = dict(zip(("equations", "figures", "tables"), counts))
        if result.trace["publishing"]["pandoc_args"] or result.layout.get("toc_depth") or result.layout.get("cover_rows"):
            with zipfile.ZipFile(tmp) as z:
                doc = ET.fromstring(z.read("word/document.xml"))
            links, _, bad = word_fields.references(doc, with_count=True)
            if bad:
                for name in bad:
                    result.issue("E105", f"生成的文档有未解析的书签或引用 {name}。",
                                 identifier=name, subtype="unresolved_ref")
                return
            stats = result.trace["postprocess"]
            result.features = dict(toc_entries=stats["toc_entries"], internal_links=links,
                                   bibliography_entries=stats["bibliography_entries"], sections=stats["sections"])
        result.docx = publish_docx(tmp, out, result)


FILE_ERRORS = (OSError, ValueError, KeyError, TypeError, ET.ParseError, ExpatError, zipfile.BadZipFile, re.error)


def previous_review(md, out, result, stack):
    arg = result.layout.get("review_against")
    if not arg:
        return
    try:
        log, pages = history.baseline(arg, md, out, stack)
        confirmed = result.layout.get("reviewed_pages", set())
        if confirmed != "all" and any(str(n) not in pages for n in confirmed):
            raise ValueError("复核页码超出基准文档范围")
        result.layout.update(previous_review=pages, review_against=log)
        result.trace.update(review_against=str(log.resolve()), reviewed_pages=(
            "all" if confirmed == "all" else sorted(confirmed)))
    except history.INVALID as exc:
        raise BuildError("E111", f"复核基准无效，请核对路径和页码或用 --review 重新生成预览。{exc}") from exc


def cmd_build(md: Path, out: Path, prof=None, do_pdf=False, *, profile_path=DEFAULT_PROFILE,
              review=False, pages=(), mode="text", rebuild=False, bibliography=(), csl=None,
              toc_depth=None, options=None, trial=None) -> int:
    result = Result("build", review)
    result.layout["review_requested"] = review
    result.layout.update(options or {})
    md, out = md.resolve(), out.absolute()
    result.trace["build_options"] = dict(
        options={k: v for k,v in (options or {}).items() if k not in ("review_against", "reviewed_pages", "suggest_profiles", "cover_values")},
        bibliography=list(map(str, bibliography)), csl=str(csl) if csl else None, toc_depth=toc_depth)
    if result.layout.get("cover_values"):
        result.trace["temporary_cover_values"] = True
    if trial:
        result.layout.update(input_text=trial["text"], trial=True)
        result.trace["environment"] = trial["environment"]
    result.trace.update(input=str(md), requested_output=str(out), pdf_requested=do_pdf,
                        review_requested=review, requested_pages=sorted(pages))
    with ExitStack() as stack, TemporaryDirectory(prefix="mdreport-word-") as work:
        if (do_pdf or review) and result.layout.get("renderer") != "libreoffice":
            result.layout["word_pdf"] = Path(work) / "report.pdf"
        try:
            if not trial:
                environment.require(result)
            if (toc_depth and result.layout.get("renderer") == "libreoffice"
                    and result.layout.get("page_cache", "auto") == "auto"
                    and result.layout.get("toc_fallback") == "libreoffice"):
                result.layout["page_cache"] = "libreoffice"
            previous_review(md, out, result, stack)
            publishing.options(md, result, bibliography, csl, toc_depth)
            if prof is None:
                result.trace["profile"] = str(profile_path.resolve())
                prof = configured_profile(profile_path, automatic=result.layout.get("auto_profile"))
            build_docx(md, out, prof, result, rebuild)
        except BuildError as exc:
            result.issue(exc.code, str(exc), **exc.location)
            if exc.code == "E205":
                return result.finish(1, mode)
        except FILE_ERRORS as exc:
            result.issue("E300", f"请检查文件路径、权限、配置和 DOCX 完整性。{exc}")
        if out.parent.is_dir():
            result.start_log(out)
        if not result.docx:
            return result.finish(1, mode)
        if review and not result.log:
            result.review["status"] = "failed"
        code = 0
        if do_pdf or (review and result.log) or result.layout.get("cache_from_pdf"):
            code = render(result, do_pdf, set(pages))
        page_cache.finish(result)
        if result.log and result.trace.get("flow"):
            optimization.record(result, md, do_pdf)
        return result.finish(code, mode)


def cmd_pdf(docx: Path, mode="text", renderer="auto") -> int:
    result = Result("pdf")
    docx = docx.resolve()
    if not docx.is_file() or docx.suffix.lower() != ".docx":
        result.issue("E300", f"请指定已有 DOCX 文件：{docx}")
        return result.finish(1, mode)
    result.docx = docx
    result.layout["renderer"] = renderer
    try:
        environment.require(result)
    except BuildError as exc:
        result.issue(exc.code, str(exc))
        return result.finish(1, mode)
    code = render(result, True, set())
    return result.finish(code, mode)


STYLES = ["Normal", "Body Text", "First Paragraph", "Compact", "Title",
          "heading 1", "heading 2", "heading 3", "caption", "Table Caption",
          "Image Caption", "Captioned Figure", "Source Code", "Table"]


def style_book(ref):
    with zipfile.ZipFile(ref) as z:
        return docxpost.StyleBook(z.read("word/styles.xml").decode("utf-8"))


def cmd_styles(ref: Path):
    book = style_book(ref)
    print(f"参考文档：{ref.name}")
    for name in STYLES:
        sid = book.sid(name)
        print(f"  {'✓' if sid else '✗'} {name:20s} {'styleId=' + sid if sid else '（缺少）'}")
    return 0


def shell_command(args):
    if os.name == "nt":
        return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in args)
    import shlex
    return shlex.join(args)


def cmd_doctor(profile_path, as_json=False, explicit=False, *, selection=None, automatic=False):
    """Verify Office using a disposable document and inspect templates read-only."""
    checks = []
    prof = {}

    def record(name, required, ok, detail, version=None):
        checks.append(dict(name=name, required=required, ok=ok, version=version, detail=detail))
        return ok

    def binary(name, path, required, hint):
        if not path:
            return record(name, required, False, hint)
        try:
            version = tool_version(path)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return record(name, required, False, f"{path}。{hint} {exc}")
        return record(name, required, True, path, version)

    supported = sys.version_info >= (3, 8)
    record("Python", True, supported, sys.executable if supported else "请使用 Python 3.8 或更新版本",
           platform.python_version())
    version = getattr(yaml, "__version__", None)
    yaml_ok = bool(version and version.split(".")[0].isdigit() and int(version.split(".")[0]) >= 6)
    record("PyYAML", True, yaml_ok, yaml.__file__ if yaml_ok else "python -m pip install -U PyYAML", version)
    binary("Pandoc", shutil.which("pandoc"), True, "请安装 Pandoc 并加入 PATH，用 pandoc --version 核对。")
    try:
        prof = configured_profile(profile_path, automatic=automatic)
    except (BuildError, *FILE_ERRORS) as exc:
        record("profile", True, False, f"{profile_path}。{exc}")
        record("template", True, False, "请先修复配置，再检查模板。")
    else:
        record("profile", True, True, str(profile_path.resolve()))
        try:
            ref = ensure_reference(prof["raw"], inspect_only=True)
            validate_docx(ref)
            book = style_book(ref)
            if not book.by_id:
                raise ValueError("未读取到 Word 样式")
            note = str(ref.resolve())
            if ref != prof["raw"]["reference"]["file"]:
                note += "（样板，构建时将自动抽取参考文档）"
            missing = [name for name in STYLES if not book.sid(name)]
            if missing:
                note += "（请核对缺少的样式：" + ", ".join(missing) + "）"
            record("template", True, True, note)
        except (BuildError, *FILE_ERRORS) as exc:
            record("template", True, False, f"请检查参考文档。{exc}")
    status = environment.inspect(inventory=True)
    office = status["selected"]
    for key, label in (("word", "Word"), ("libreoffice", "LibreOffice")):
        item = status["engines"][key]
        record(label, False, item["detected"] and (item["verified"] or bool(office and key != "word")),
               item["detail"] + " " + str(item.get("path", "")), item.get("version"))
    record("Office", True, bool(office), office or "E205 " + environment.failure(status))
    try:
        import page_review
        mupdf = record("PyMuPDF", False, True, page_review.pymupdf.__file__, page_review.pymupdf.VersionBind)
    except (ImportError, OSError, RuntimeError, AttributeError) as exc:
        mupdf = record("PyMuPDF", False, False, f"预览需运行 python -m pip install -U pymupdf。{exc}")
    try:
        node, node_version = diagrams.runtime()
        mermaid = record("Mermaid", False, True, f"Node.js {node_version}，{node}", "13.0.0")
    except ValueError as exc:
        mermaid = record("Mermaid", False, False, str(exc))
    word = office == "word"
    ok = all(x["ok"] for x in checks if x["required"])
    ready = dict(docx=ok, pdf=ok and bool(office), review=ok and office and mupdf, word_page_cache=ok and word,
                 mermaid=ok and mermaid)
    code = 0 if ok else 1
    invocation = []
    repairs = []
    if ready["docx"]:
        invocation = [sys.executable, str(Path(__file__).resolve()), "build", "报告.md"]
        if explicit:
            invocation.extend(["--profile", str(profile_path.resolve())])
        if ready["pdf"]:
            invocation.append("--pdf")
        if ready["review"]:
            invocation.append("--review")
    elif not yaml_ok:
        repairs.append([sys.executable, "-m", "pip", "install", "-U", "PyYAML"])
    if status["engines"]["word"].get("repair_argv"):
        repairs.append(status["engines"]["word"]["repair_argv"])
    if not office:
        repairs.append([sys.executable, str(HERE.parent / "install.py")])
    if as_json:
        print(json.dumps(dict(environment=status, diagnostics=[] if office else [
                              dict(code="E205", severity="error", category="environment", message=environment.failure(status))],
                              command="doctor", profile=selection, status="ok" if ok else "error", exit_code=code,
                              ready=ready, checks=checks, user_config=prof.get("user_config"),
                              mermaid_theme=prof.get("mermaid_theme"), mermaid_themes=diagrams.THEMES,
                              review_settings=prof.get("review"), pagination=prof.get("cfg", {}).get("pagination"),
                              recommended_argv=invocation,
                              repair_argv=repairs), ensure_ascii=False))
    else:
        if selection:
            print("模板", selection["scope"], selection["name"], selection["path"])
        if prof.get("user_config"):
            print("用户配置 " + prof["user_config"])
        if prof.get("mermaid_theme"):
            print("Mermaid 主题 " + prof["mermaid_theme"])
        for item in checks:
            level = "必需" if item["required"] else "可选"
            status = "OK" if item["ok"] else "FAIL" if item["required"] else "未启用"
            print(f"[{level} {status}] {item['name']} {item['version'] or ''}  {item['detail']}")
        print(" | ".join(f"{name}: {'可用' if value else '不可用'}" for name, value in ready.items()))
        if invocation:
            print("替换报告路径后运行 " + shell_command(invocation))
        for repair in repairs:
            print("修复依赖 " + shell_command(repair))
    return code


def page_numbers(value):
    try:
        pages = {int(p) for p in value.split(",")}
        if min(pages) > 0:
            return pages
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("请用逗号分隔从 1 开始的页码，如 1,3")


def trial_profile(folder, mapping):
    """Run the real conversion and validation pipeline entirely in staging."""
    work = folder.parent
    draft = work / "trial.md"
    output = work / "trial.docx"
    draft.write_text("# 试排题目\n\n## 试排标题1\n\n试排正文\n\n连续正文\n\n### 试排标题2\n\n"
                     "#### 试排标题3\n\n表 1 试排表题\n\n|甲|乙|\n|---|---|\n|1|2|\n\n"
                     "- 列表\n\n~~~\n试排代码\n~~~\n\n![图 1 试排图题](trial.png)\n", encoding="utf8")
    import base64
    (work / "trial.png").write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
    result = Result("build")
    publishing.options(draft, result)
    result.layout["page_cache"] = "off"
    build_docx(draft, output, load_profile(folder / "profile.yaml"), result, False)
    if not result.docx:
        raise BuildError("E204", "合成样稿试排失败，请核对样式映射和参考文档。")
    comparison = style_analysis.compare(output, mapping)
    if (folder / "cover.yaml").exists():
        draft_result = Result("cover")
        profile = load_profile(folder / "profile.yaml")
        cover.prepare(dict(enabled=True, mode="blank"), folder, profile, draft_result)
        preview = folder / "cover-preview.docx"
        cover.standalone(folder/"reference.docx", preview, draft_result.layout)
        validate_docx(preview, final=True)
        comparison["cover_diagnostics"] = draft_result.diagnostics
    return comparison


def standalone(args, project, options):
    if args.target or not args.output:
        raise BuildError("E201", "cover 请用 -o 指定输出 DOCX。")
    prof = configured_profile(args.profile, automatic=options.get("auto_profile"))
    ref = ensure_reference(prof["raw"], inspect_only=True)
    output = Path(args.output).resolve().with_suffix(".docx")
    if output == ref.resolve() or output == prof["raw"]["reference"].get("source"):
        raise BuildError("E300", "请使用不同于参考文档的输出路径。")
    result = Result("cover", args.review)
    result.layout.update(options, review_settings=prof["review"])
    settings = cover.read_yaml(Path(options["cover_config"]))["cover"] if "cover_config" in options else {}
    if not isinstance(settings, dict):
        raise BuildError("E201", "cover 需要键值映射。")
    settings = dict(settings, enabled=True)
    if args.template:
        settings["template"] = args.template
    if args.blank:
        settings["mode"] = "blank"
    cover.prepare(settings, project.resolve(), prof, result)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as work:
        tmp = Path(work) / "cover.docx"
        cover.standalone(ref, tmp, result.layout)
        validate_docx(tmp, final=True)
        result.docx = publish_docx(tmp, output, result)
    code = 0
    if args.review or args.pdf:
        result.start_log(output)
        result.layout.update(review_requested=args.review)
        if result.log:
            code = render(result, args.pdf, set())
        else:
            code = 1
    return result.finish(code, "json" if args.json else "agent" if args.agent else "text")


def main():
    ap = argparse.ArgumentParser(prog="mdreport", description="Markdown → Word 报告导出")
    ap.add_argument("--version", action="version", version="%(prog)s 3.0.0")
    ap.add_argument("command", choices=["build", "sync", "optimize", "clean", "check", "pdf", "styles", "doctor", "profiles", "import-template", "set-default", "cover"])
    ap.add_argument("target", nargs="?", help="build/check/sync 传 md，pdf 传 docx，styles 可传模板")
    ap.add_argument("-o", "--output", help="输出 DOCX 路径，sync 用同目录新 Markdown 路径")
    action = ap.add_mutually_exclusive_group()
    action.add_argument("--apply", choices=("A","B","C"), help="试排并应用留白方案")
    action.add_argument("--undo", action="store_true", help="离线恢复优化前的源稿和成品")
    ap.add_argument("--issue", help="留白诊断 ID")
    ap.add_argument("--base-run", help="绑定复核运行 ID")
    ap.add_argument("--keep-runs", type=int, help="clean 保留的最近成功构建数，默认 3")
    ap.add_argument("--dry-run", action="store_true", help="clean 仅列出待清理、保留目录及字节数")
    ap.add_argument("--profile", default=DEFAULT_PROFILE, help="模板名或配置 YAML 路径")
    ap.add_argument("--project", type=Path, help="项目模板所在的项目目录，默认为源文件目录或命令工作目录")
    ap.add_argument("--no-project-config", action="store_true", help="跳过原稿或 --project 目录的 mdreport.yaml")
    ap.add_argument("--scope", choices=("user", "project"))
    ap.add_argument("--mode", choices=("faithful", "enhanced"))
    ap.add_argument("--extract-cover", action="store_true", help="尝试提取规则首页并清空填写值")
    ap.add_argument("--cover", action="store_true", help="本次启用封面")
    ap.add_argument("--no-cover", action="store_true", help="本次关闭封面")
    ap.add_argument("--cover-template", help="本次使用指定布局并启用封面")
    ap.add_argument("--cover-value", action="append", default=[], metavar="key=value", help="覆盖单个封面字段，可重复")
    ap.add_argument("--cover-text", choices=("safe", "faithful"), help="兼容旧命令，两种模式均使用匿名占位文字")
    ap.add_argument("--template", help="独立封面布局名或 YAML 路径")
    ap.add_argument("--blank", action="store_true", help="独立生成空白封面")
    ap.add_argument("--name", help="导入模板的项目名称")
    ap.add_argument("--map", dest="mapping", action="append", default=[], metavar="角色=样式名")
    ap.add_argument("--confirm", action="store_true", help="确认并保存样板的样式映射和参考文档")
    ap.add_argument("--pdf", action="store_true", help="同时交付 PDF")
    ap.add_argument("--toc", action="store_true", help="生成可跳转目录，默认显示三级章节")
    ap.add_argument("--no-toc", action="store_true", help="本次不使用项目配置中的目录")
    ap.add_argument("--toc-depth", type=int, choices=range(1, 7), help="指定目录层级，自动启用目录")
    ap.add_argument("--renderer", choices=("auto", "word", "libreoffice"),
                    help="PDF 和预览默认优先使用 Windows Word，失败时尝试 LibreOffice")
    ap.add_argument("--toc-fallback", choices=("pending", "libreoffice"),
                    help="自动选择引擎回退到 LibreOffice 时保留空目录域或写入兼容目录")
    ap.add_argument("--page-cache", choices=("auto", "word", "libreoffice", "off"),
                    help="原生目录默认由 Word 更新，失败时保留空域；libreoffice 显式启用兼容目录缓存")
    ap.add_argument("--check-captions", action="store_true", help="检查相邻重复题注、重号、乱序和缺号")
    ap.add_argument("--caption-number-mode", choices=("keep", "auto"), help="保留手写编号或按对象顺序编号")
    ap.add_argument("--caption-numbering", choices=("continuous", "chapter"),
                    help="图表题注按全文或按编号的标题一分别计数")
    ap.add_argument("--check-placeholders", action="store_true", help="统计待填项及附图占位")
    ap.add_argument("--check-escaping", action="store_true", help="检查 Markdown 公式分隔符与管线表列数")
    ap.add_argument("--check-language", action="store_true", help="提示中文正文中的交互残留和相邻重复句")
    ap.add_argument("--preflight", action="store_true", help="交付前同时检查题注、占位和转义，不含语言提示")
    ap.add_argument("--bibliography-position", choices=("before_appendix", "end"),
                    help="自动文献放在首个附录前（默认）或文末，显式 #refs 优先")
    ap.add_argument("--bibliography", type=Path, action="append", default=[],
                    help="相对 Markdown 的本地文献库，可重复传入")
    ap.add_argument("--csl", type=Path, help="相对 Markdown 的本地 CSL 样式")
    ap.add_argument("--fit-title", action="store_true", help="试排后仅缩小末行孤字的题目，自动启用预览")
    ap.add_argument("--review", action="store_true", help="生成带页码的 PNG 总览和疑似问题页高清图")
    ap.add_argument("--review-quality", choices=("auto", "low", "standard", "high"),
                    help="总览清晰度，自动启用预览。高清整页和局部图不受影响")
    ap.add_argument("--review-against", type=Path, help="与上次构建的 build.json 或 latest 比较，自动启用预览")
    ap.add_argument("--reviewed-pages", type=lambda s: "all" if s == "all" else page_numbers(s),
                    default=set(), metavar="1,3|all", help="确认基准中已实际查看的页面，只有相同页才复用")
    ap.add_argument("--review-pages", type=page_numbers, default=set(), metavar="1,3",
                    help="额外保留指定页的高清图，自动启用 --review")
    ap.add_argument("--rebuild-ref", action="store_true", help="强制重建参考文档")
    output = ap.add_mutually_exclusive_group()
    output.add_argument("--agent", action="store_true", help="精简构建结果与诊断")
    output.add_argument("--json", action="store_true", help="标准输出只返回一个 JSON 对象")
    a = ap.parse_args()
    markdown = a.command in ("build", "check", "sync") and a.target and Path(a.target).suffix.lower() != ".docx"
    enable = a.cover or a.cover_template is not None or bool(a.cover_value)
    if (enable or a.no_cover) and (not markdown or a.command == "sync"):
        ap.error("本次封面参数仅适用于 Markdown 的 build 或 check")
    if enable and a.no_cover:
        ap.error("--no-cover 与其他封面参数互斥")
    if a.cover_text and not a.extract_cover:
        ap.error("--cover-text 需要 --extract-cover")
    extract_review = a.command == "import-template" and a.extract_cover and a.review
    if a.no_project_config and not markdown and a.command not in ("cover", "profiles", "doctor"):
        ap.error("--no-project-config 可用于 Markdown 的 build、check、sync，以及 cover、doctor 和 profiles")
    if a.no_toc and (a.command != "build" or a.toc or a.toc_depth):
        ap.error("--no-toc 仅用于 build，不能和 --toc 或 --toc-depth 同用")
    if a.command == "optimize":
        if a.profile is not DEFAULT_PROFILE or a.project:
            ap.error("optimize 沿用基准配置，更换模板后请重新 build --review")
        if not a.target or not (a.apply or a.undo) or (a.undo and (a.issue or a.base_run)):
            ap.error("optimize 需要 Markdown 路径，选择 --apply A|B|C 或单独 --undo")
    elif a.apply or a.undo or a.base_run or a.issue:
        ap.error("--apply、--undo、--issue、--base-run 仅用于 optimize")
    options = dict(preflight=a.preflight, check_captions=a.check_captions or a.preflight,
                   check_placeholders=a.check_placeholders or a.preflight,
                   check_escaping=a.check_escaping or a.preflight, check_language=a.check_language)
    if any(options.values()) and (a.command not in ("build", "check")
                                  or (a.target and Path(a.target).suffix.lower() == ".docx")):
        ap.error("--preflight、--check-escaping、--check-language 及题注、占位检查仅用于 Markdown 的 build 或 check")
    if a.caption_numbering or a.caption_number_mode:
        if not markdown:
            ap.error("题注编号策略仅用于 Markdown 的 build、check 或 sync")
        if a.caption_numbering:
            options["caption_numbering"] = a.caption_numbering
        if a.caption_number_mode:
            options["caption_number_mode"] = a.caption_number_mode
    if a.bibliography_position:
        if not markdown:
            ap.error("--bibliography-position 仅用于 Markdown")
        options["bibliography_position"] = a.bibliography_position
    if a.toc_fallback:
        if a.command != "build" or a.page_cache not in (None, "auto"):
            ap.error("--toc-fallback 仅用于 build 的自动页码缓存")
        options["toc_fallback"] = a.toc_fallback
    if a.command != "build" and a.page_cache:
        ap.error("--page-cache 仅用于 build")
    if a.renderer and not extract_review and a.command not in ("build", "pdf", "cover"):
        ap.error("--renderer 仅用于 build、cover、pdf 或提取封面预览")
    if a.page_cache == "word" and a.renderer == "libreoffice":
        ap.error("请在同一引擎上更新页码和渲染")
    if a.page_cache == "libreoffice" and a.renderer == "word":
        ap.error("LibreOffice 兼容页码缓存需要 LibreOffice 渲染")
    options["renderer"] = a.renderer or ("libreoffice" if a.page_cache == "libreoffice" else "auto")
    options["page_cache"] = a.page_cache or "auto"
    if a.fit_title:
        if a.command != "build":
            ap.error("--fit-title 仅用于 build")
        options["fit_title"] = a.review = True
    if a.review_quality:
        a.review = True
        options["review_quality"] = a.review_quality
    if a.command != "build" and a.review_against:
        ap.error("--review-against 仅用于 build")
    if a.reviewed_pages and not a.review_against:
        ap.error("--reviewed-pages 需要 --review-against 指定上次构建日志")
    if a.review_against:
        a.review = True
        options.update(review_against=a.review_against, reviewed_pages=a.reviewed_pages)
    if a.command != "clean" and (a.keep_runs is not None or a.dry_run):
        ap.error("--keep-runs 和 --dry-run 仅用于 clean")
    if a.command != "cover" and (a.template or a.blank):
        ap.error("--template 和 --blank 仅用于 cover")
    if a.command != "build" and ((a.command != "cover" and ((a.review and not extract_review) or a.pdf)) or a.review_pages
                                 or (a.output and a.command not in ("clean", "optimize", "cover", "sync"))
                                 or a.rebuild_ref or a.toc or a.toc_depth):
        ap.error("请检查输出、目录或预览参数。导入时 --review 需要 --extract-cover，sync 只支持 -o 写入新稿。")
    if a.command not in ("build", "check", "sync") and (a.bibliography or a.csl):
        ap.error("--bibliography 和 --csl 仅用于 build、check 或 sync")
    if a.command != "import-template" and (a.name or a.mapping or a.confirm or a.scope or a.mode or a.extract_cover):
        ap.error("--name、--map、--scope、--mode、--extract-cover 和 --confirm 仅用于 import-template")
    explicit_profile = a.profile is not DEFAULT_PROFILE
    project = a.project or (Path(a.target).resolve().parent if a.command in ("build", "check", "sync")
                            and a.target else Path.cwd())
    try:
        if a.command == "set-default":
            location = os.getenv("MDREPORT_CONFIG")
            if location == "off" or not a.target:
                raise BuildError("E201", "请启用个人配置并指定默认模板。")
            config = Path(location).expanduser() if location else Path.home() / ".mdreport/config.yaml"
            prefs = user_preferences(creating=True)
            path = profiles.resolve(a.target, project)
            configured_profile(path, automatic=True, preferences=prefs)
            profiles.set_default(a.target, config, prefs[0])
            return profiles.show(a.command, dict(default_profile=a.target, config=str(config)), a.json)
        if markdown or a.command in ("profiles", "doctor", "cover"):
            project_defaults(a, project, options)
            if a.no_cover:
                options.pop("cover_config", None)
            if enable:
                options.update(cover_enabled=True, cover_root=str(project.resolve()),
                               cover_choice=a.cover_template, cover_values=cover.overrides(a.cover_value))
            if a.profile is DEFAULT_PROFILE and yaml is not None:
                user, _ = user_preferences()
                if "default_profile" in user:
                    a.profile = profiles.resolve(user["default_profile"], project)
                    options["auto_profile"] = True
            if options.get("auto_profile") and a.rebuild_ref:
                raise BuildError("E201", "--rebuild-ref 重建项目模板时请显式指定 --profile。")
        if markdown and not explicit_profile and not options.get("auto_profile"):
            options["suggest_profiles"] = project
        a.profile = profiles.resolve(a.profile, project)
        if markdown or a.command in ("profiles", "doctor", "cover"):
            options["selection"] = profiles.describe(a.profile, project)
        if a.command == "cover":
            return standalone(a, project, options)
        if a.command == "profiles":
            if a.target:
                ap.error("请用 profiles --project 目录 查看指定项目的模板")
            if not a.profile.is_file():
                raise BuildError("E201", f"找不到所选模板 {a.profile}，请检查默认值或显式指定 --profile。")
            items = profiles.available(project)
            return profiles.show(a.command, dict(profiles=items, selected=options["selection"],
                                 entries=[profiles.describe(p, project) for p in items.values()]), a.json)
        if a.command == "import-template":
            if not a.target:
                ap.error("import-template 请指定样板 DOCX")
            data = profiles.import_sample(Path(a.target), project, a.name, a.mapping, a.confirm,
                                          load_profile(DEFAULT_PROFILE)["raw"], validate_docx,
                                          trial=trial_profile, scope=a.scope or "project", mode=a.mode or "faithful",
                                          extract_cover=a.extract_cover, cover_text=a.cover_text or "safe",
                                          review=a.review, renderer=options["renderer"])
            return profiles.show(a.command, data, a.json)
        if a.command == "styles":
            ref = Path(a.target) if a.target else ensure_reference(load_profile(a.profile)["raw"], inspect_only=True)
            if a.json:
                return profiles.show(a.command, profiles.inspect_sample(ref), True)
            return cmd_styles(ref)
    except (BuildError, *FILE_ERRORS) as exc:
        result = Result(a.command)
        result.issue(getattr(exc, "code", "E204"), f"请检查样板、模板名和路径。{exc}")
        return result.finish(1, "json" if a.json else "agent" if a.agent else "text")
    if a.command == "doctor":
        if a.target:
            ap.error("检查指定配置请使用 doctor --profile 配置.yaml")
        return cmd_doctor(a.profile, a.json, explicit_profile, selection=options["selection"],
                          automatic=options.get("auto_profile"))
    mode = "json" if a.json else "agent" if a.agent else "text"
    if not a.target:
        ap.error(f"{a.command} 请给出输入文件路径")
    target = Path(a.target)
    if a.command == "optimize":
        import transactions
        return transactions.execute(a, cmd_build, mode, shell_command)
    if a.command == "clean":
        if (a.keep_runs is not None and a.keep_runs < 0) or not target.is_file():
            ap.error("clean 需要单个源文件，--keep-runs 不能为负")
        out = Path(a.output or target).absolute().with_suffix(".docx")
        try:
            data = history.clean(target.resolve(), out, 3 if a.keep_runs is None else a.keep_runs, a.dry_run)
        except history.INVALID as exc:
            result = Result("clean")
            result.issue("E112", f"清理中止，请核对构建目录及指针。{exc}")
            return result.finish(1, mode)
        if a.json:
            print(json.dumps(data, ensure_ascii=False))
        else:
            for item in data["retained"]:
                print("保留", item["path"], "、".join(item["reasons"]))
            for item in data["candidates"]:
                print("将清理" if a.dry_run else "已清理", item["path"], item["bytes"], "B")
            print("预计释放" if a.dry_run else "已释放",
                  data["estimated_bytes" if a.dry_run else "freed_bytes"], "B")
        return 0
    if a.command == "pdf":
        return cmd_pdf(target, mode, a.renderer or "auto")
    if a.command in ("check", "sync"):
        result = Result(a.command)
        if a.command == "sync":
            if not markdown:
                ap.error("sync 需要 Markdown 原稿")
            options.pop("cover_config", None)
        result.layout.update(options)
        try:
            if target.suffix.lower() == ".docx":
                with zipfile.ZipFile(target) as z:
                    links, fields, missing = word_fields.references(ET.fromstring(z.read("word/document.xml")), with_count=True)
                result.features = dict(internal_links=links, fields=len(fields))
                for name in missing:
                    result.issue("E105", f"Word 域或内部链接指向已失效书签 {name}。", identifier=name, subtype="unresolved_ref")
                return result.finish(int(bool(missing)), mode)
            if a.command == "sync":
                result.layout["input_text"] = target.read_bytes().decode("utf-8-sig")
            prof = configured_profile(a.profile, automatic=options.get("auto_profile"))
            publishing.options(target.resolve(), result, a.bibliography, a.csl)
            if check_source(target.resolve(), prof, result) and result.trace["publishing"]["pandoc_args"]:
                run_pandoc(target.resolve(), None, None, prof["raw"], result)
            if a.command == "sync" and not result.summary()["errors"]:
                anchors.sync(target, a.output, result)
        except BuildError as exc:
            result.issue(exc.code, str(exc))
        except FILE_ERRORS as exc:
            result.issue("E300", f"请检查文件路径、权限和配置。{exc}")
        return result.finish(int(any(d["severity"] == "error" for d in result.diagnostics)), mode)
    out = Path(a.output) if a.output else target.with_suffix(".docx")
    if out.suffix.lower() != ".docx":
        out = out.with_suffix(".docx")
    return cmd_build(target, out, profile_path=a.profile, do_pdf=a.pdf, rebuild=a.rebuild_ref,
                     review=a.review or bool(a.review_pages), pages=a.review_pages, mode=mode,
                     toc_depth=a.toc_depth or (3 if a.toc else None), bibliography=a.bibliography, csl=a.csl,
                     options=options)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except BuildError as exc:
        sys.exit(f"{exc.code} {exc}")
    except FILE_ERRORS as exc:
        sys.exit(f"E300 请检查文件路径、权限、配置和 DOCX 完整性：{exc}")
