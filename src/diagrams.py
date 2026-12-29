"""Offline Mermaid rendering. Only doctor and documents with diagrams need Node."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from xml.etree import ElementTree as ET

if __package__:
    from .rendering import tool_version
else:
    from rendering import tool_version

BUNDLE = Path(__file__).resolve().parent / "vendor/mermaid.mjs"
TYPES = "flowchart、sequenceDiagram、classDiagram、stateDiagram、erDiagram、gantt、pie、mindmap"
THEMES = ("default", "neutral", "classic", "forest", "base", "dark", "neo", "redux-color",
          "redux", "classic-dark", "neo-dark", "redux-dark", "redux-dark-color", "auto",
          "academic", "technical", "colorful", "presentation")


def settings(value, *, personal=False):
    """Validate only theme names. Never pass arbitrary YAML options to Node."""
    allowed = {"theme", "profiles"} if personal else {"theme"}
    if not isinstance(value, dict) or not set(value) <= allowed:
        raise ValueError("mermaid 仅支持 " + "、".join(sorted(allowed)))
    profiles = value.get("profiles", {})
    if not isinstance(profiles, dict) or any(not isinstance(k, str) or not k.strip() for k in profiles):
        raise ValueError("mermaid.profiles 需要模板名到主题名的映射")
    choices = {"mermaid.profiles." + key: theme for key, theme in profiles.items()}
    if "theme" in value:
        choices["mermaid.theme"] = value["theme"]
    for key, theme in choices.items():
        if theme not in THEMES:
            raise ValueError(f"{key} 的主题 {theme!r} 无效，可选 " + "、".join(THEMES))
    return value


def runtime():
    if not BUNDLE.is_file():
        raise ValueError("缺少 vendor/mermaid.mjs，请重新安装完整的 mdreport 技能包")
    node = shutil.which("node")
    hint = "Mermaid 需要 Node.js 20 或更高版本，请安装后将 node 加入 PATH"
    if not node:
        raise ValueError(hint)
    try:
        version = tool_version(node)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        raise ValueError(hint) from exc
    if int(version.split(".")[0]) < 20:
        raise ValueError(f"{hint}，当前为 {version}")
    try:
        import pymupdf
    except (ImportError, OSError, RuntimeError, AttributeError) as exc:
        raise ValueError("Mermaid 需要 PyMuPDF，请运行 python -m pip install -U pymupdf") from exc
    return node, version


def png(svg, theme="default"):
    import pymupdf

    root = ET.fromstring(svg)
    x, y, width, height = map(float, root.get("viewBox", "").replace(",", " ").split())
    if not all(math.isfinite(n) and 0 < n <= 50000 for n in (width, height)):
        raise ValueError("图表尺寸异常，请简化图表")
    # A percentage width gives MuPDF a default paper-sized viewport and clips
    # wide graphs. Retain the viewBox origin (often negative for sequences).
    header, body = svg.split(">", 1)
    header = re.sub(r' (?:width|height)="[^"]*"', "", header)
    if "dark" in theme:
        # Dark Mermaid themes expect the host page to supply a dark background.
        body = (f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="#14172a"/>' + body)
    data = f'{header} width="{width}" height="{height}">{body}'
    scale = min(4, 4096 / max(width, height), math.sqrt(9000000 / (width * height)))
    with pymupdf.open(stream=data.encode(), filetype="svg") as doc:
        pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        dpi = max(1, round(96 * scale))
        pix.set_dpi(dpi, dpi)
        # Estimate the typical label height relative to the entire diagram.
        sizes = sorted(float(size) for label in root.findall(".//{*}text")
                       for size in [label.get("font-size", root.get("font-size", ""))]
                       if re.fullmatch(r"\d+(?:\.\d+)?", size))
        ratio = sizes[len(sizes)//2] / height if sizes else None
        return pix.tobytes("png"), ratio


def render(node, source, theme="default"):
    try:
        proc = subprocess.run([node, "--max-old-space-size=256", str(BUNDLE), theme],
                              input=source, capture_output=True, timeout=20, cwd=BUNDLE.parent,
                              env={k: v for k, v in os.environ.items() if k.upper() != "NODE_OPTIONS"})
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Mermaid 渲染超过 20 秒，请简化图表") from exc
    if proc.returncode:
        raise ValueError(f"Mermaid 渲染器异常退出（{proc.returncode}），请运行 doctor 检查依赖")
    data = json.loads(proc.stdout)
    if "error" in data:
        return data
    image, ratio = png(data["svg"], data["theme"])
    return dict(png=image, kind=data["diagramType"], label_ratio=ratio, theme=data["theme"])


def prepare(md, lines, result):
    requests = [r for r in result.layout["image_requests_all"] if r["path"].lower().endswith(".mmd")]
    if not requests:
        return
    try:
        node, version = runtime()
    except ValueError as exc:
        result.issue("E123", str(exc), line=requests[0]["line"], subtype="mermaid_dependency")
        return
    cache = {}
    images = result.layout["diagram_images"] = {}
    theme = result.layout["mermaid_theme"]
    result.trace["mermaid"] = dict(node=version, theme=theme, diagrams=[])
    for item in requests:
        line, path = item["line"], item["path"]
        inline = "fence" in item
        try:
            if inline:
                source = "\n".join(lines[line:item["end_line"]-1])
            else:
                if re.match(r"^(?:[a-z][\w+.-]*://|data:|[/\\]{2})", path, re.I):
                    raise ValueError("仅支持本地 .mmd 文件")
                target = md.parent / path
                if not target.is_file():
                    continue  # The ordinary missing_image diagnostic includes the path.
                source = target.read_text(encoding="utf-8-sig")
            if not source.strip():
                raise ValueError("图表源码为空")
            payload = source.encode()
            name = "mdreport-" + hashlib.sha256(theme.encode() + b"\0" + payload).hexdigest() + ".png"
            if name not in cache:
                cache[name] = render(node, payload, theme)
            data = cache[name]
            if "error" in data:
                row = data.get("line") or 1
                where = "" if inline else f"{path} 第 {row} 行，"
                reason = data["error"][:300]
                if data.get("code") == "UNSUPPORTED_DIAGRAM":
                    reason = "未识别图表类型，轻量版支持 " + TYPES
                result.issue("E123", f"Mermaid {where}{reason}", line=line + row if inline else line,
                             subtype="mermaid_syntax", diagram_line=row, column=data.get("column"))
                continue
            images[name] = data["png"]
            item["rendered_path"] = name
            item["label_ratio"] = data.get("label_ratio")
            result.trace["mermaid"]["diagrams"].append(dict(line=line, kind=data["kind"], image=name,
                                                           theme=data.get("theme", theme)))
        except (OSError, ValueError, RuntimeError, ET.ParseError) as exc:
            label = "" if inline else path + " "
            result.issue("E123", f"Mermaid {label}渲染失败。{exc}", line=line, subtype="mermaid_render")
    result.source["mermaid"] = len(result.trace["mermaid"]["diagrams"])
