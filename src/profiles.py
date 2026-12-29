"""Resolve bundled and project profiles, inspect a sample and save a confirmed mapping."""
import json
import re
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

if __package__:
    from . import build_reference
    from .reporting import BuildError
else:
    import build_reference
    from reporting import BuildError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
HERE = Path(__file__).resolve().parent
DEFAULT = HERE / "profile.yaml"
if HERE.name == "scripts" and not DEFAULT.is_file():
    DEFAULT = HERE.parent / "assets/profiles/default.yaml"
BUNDLED = {"default": DEFAULT, "academic": (
    DEFAULT.parent if DEFAULT.name == "default.yaml" else HERE / "profiles") / "academic.yaml"}

# Match by name first. Normal and generic Caption are deliberately last resorts.
ROLES = {
    "title": ("Title", "文档标题", "报告标题", "论文题目", "题目", "标题"),
    "body": ("Body Text", "正文文本", "报告正文", "正文", "Text Body", "Normal"),
    **{f"heading{i}": (f"heading {i}", f"标题{i}", f"{n}级标题")
       for i, n in enumerate("一二三四五六", 1)},
    "figure_caption": ("Image Caption", "Figure Caption", "图片题注", "图题", "图注", "Caption", "题注"),
    "table_caption": ("Table Caption", "表格题注", "表题", "表注", "Caption", "题注"),
    "code": ("Source Code", "代码块", "源代码", "代码", "code-line"),
    "table": ("Table", "报告表格", "三线表", "Table Grid", "网格型", "Normal Table"),
}


def project_dir(root):
    return Path(root).resolve() / ".mdreport" / "profiles"


def available(root):
    paths = dict(BUNDLED)
    for path in sorted(project_dir(root).glob("*/profile.yaml")):
        if path.is_file() and not path.parent.name.startswith("."):
            paths.setdefault(path.parent.name, path)
    return paths


def suggestions(md, root):
    """Only advertise conventionally named profiles. Never load unselected YAML."""
    names = [name for name in available(root) if name not in BUNDLED]
    for path in sorted(md.parent.iterdir()):
        if (path.name.casefold() != "mdreport.yaml" and path.suffix.lower() in (".yaml", ".yml") and path.is_file()
                and (path.stem.casefold() == md.stem.casefold()
                     or re.search(r"(?:^|[._-])(?:mdreport|profile)$", path.stem, re.I))):
            names.append(str(path.resolve()))
    return names


def resolve(value, root):
    if isinstance(value, Path):
        return value
    if value in BUNDLED:
        return BUNDLED[value]
    path = Path(value)
    if path.suffix or path.name != value or path.is_file():
        return path
    if not re.fullmatch(r"[\w-]+", value):
        raise BuildError("E204", "请指定模板名称或 YAML 路径。")
    return project_dir(root) / value / "profile.yaml"


def _key(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def inspect_sample(path, overrides=()):
    with zipfile.ZipFile(path) as z:
        styles = ET.fromstring(z.read("word/styles.xml"))
        doc = ET.fromstring(z.read("word/document.xml"))
        sections = doc.findall(".//" + W + "sectPr")
        notes = build_reference.notes(z, len(sections))
    inventory = []
    for s in styles.findall(W + "style"):
        name = s.find(W + "name")
        if name is None or not name.get(W + "val") or not s.get(W + "styleId"):
            continue
        level = s.find(W + "pPr/" + W + "outlineLvl")
        inventory.append(dict(name=name.get(W + "val"), id=s.get(W + "styleId"),
                              type=s.get(W + "type", "paragraph"),
                              outline=level.get(W + "val") if level is not None else None))
    if not any(s["type"] == "paragraph" for s in inventory):
        raise BuildError("E204", "样板没有可用的段落样式，请选择带命名样式的 DOCX。")
    custom = {}
    for spec in overrides:
        role, sep, name = spec.partition("=")
        if role not in ROLES or not sep or not name.strip():
            raise BuildError("E204", f"样式映射无效 {spec}，请用 --map body=正文 这样的写法。")
        custom[role] = name
    mapping = {}
    for role, names in ROLES.items():
        kind = "table" if role == "table" else "paragraph"
        choices = [s for s in inventory if s["type"] == kind]
        keys = {_key(s["name"]): s for s in choices}
        if role in custom:
            style = keys.get(_key(custom[role]))
            if not style:
                raise BuildError("E204", f"未找到 {kind} 样式 {custom[role]}，请用 styles --json 核对。")
            reason = "manual"
        else:
            style = next((keys[_key(n)] for n in names if _key(n) in keys), None)
            reason = "name"
            if not style and role.startswith("heading"):
                matches = [s for s in choices if s["outline"] == str(int(role[-1]) - 1)]
                if len(matches) == 1:
                    style, reason = matches[0], "outline"
        mapping[role] = dict(name=style["name"] if style else names[0],
                             id=style["id"] if style else None, match=reason if style else "fallback")
    if any(item["match"] == "fallback" for item in mapping.values()):
        notes.append("未匹配项将从默认模板补充标准样式。请核对或用 --map 指定已有样式。")
    return dict(sample=str(path.resolve()), mapping=mapping, notes=notes, styles=inventory)


def import_sample(sample, root, name, overrides, confirm, default_config, validate):
    if not name or not re.fullmatch(r"[\w-]{1,64}", name) or name.casefold() in BUNDLED:
        raise BuildError("E204", "请用 --name 指定新的模板名（1～64 个字母、数字、汉字、下划线或短横线）。")
    dest = project_dir(root) / name
    info = inspect_sample(sample, overrides)
    info.update(name=name, profile=str(dest / "profile.yaml"), saved=False)
    if not confirm:
        return info
    if dest.exists():
        raise BuildError("E204", f"模板已存在，请复用 --profile {name} 或换一个新名称。")
    import yaml
    cfg = {k: dict(v) if isinstance(v, dict) else v for k, v in default_config.items()}
    cfg.pop("mermaid", None)  # Keep imported profiles eligible for personal theme preferences.
    fallback = cfg["reference"]["file"]
    cfg["reference"] = {"file": "reference.docx"}
    for role, item in info["mapping"].items():
        cfg["styles"][role] = item["name"]
    cfg["table"]["cell_style"] = cfg["styles"]["body"]
    # Publish both files together after validating the stripped copy.
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        folder = Path(tmp) / "profile"
        ref = folder / "reference.docx"
        info["extracted"] = build_reference.build(sample, ref, fallback=fallback)
        validate(ref)
        (folder / "profile.yaml").write_text(yaml.safe_dump(
            cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        folder.rename(dest)
    info["saved"] = True
    return info


def show(command, data, as_json):
    if as_json:
        print(json.dumps(dict(command=command, status="ok", **data), ensure_ascii=False, default=str))
    elif command == "profiles":
        for name, path in data["profiles"].items():
            print(f"{name}  {path}")
    else:
        print(data["sample"])
        for role, item in data["mapping"].items():
            print(f"  {role:16}  {item['name']}  ({item['match']})")
        for note in data["notes"]:
            print(note)
        if "saved" in data:
            print("已保存 " + data["profile"] if data["saved"] else "仅预览，核对后加 --confirm 保存。")
    return 0
