"""Resolve bundled, personal and project profiles, inspect a sample and save a confirmed mapping."""
import json
import os
import re
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

if __package__:
    from . import build_reference, style_analysis
    from .reporting import BuildError
else:
    import build_reference, style_analysis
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


def user_dir():
    return Path.home() / ".mdreport" / "profiles"


def named(value):
    scope, sep, name = value.partition(":")
    if not sep:
        name, scope = scope, ""
    elif not scope:
        raise BuildError("E204", "请在冒号前填写 project 或 user。")
    if scope not in ("", "project", "user") or not re.fullmatch(r"[\w-]{1,64}", name):
        raise BuildError("E204", "请使用有效的预设名，可加 project: 或 user: 前缀。")
    return scope, name


def describe(path, root):
    path = Path(path).resolve()
    for name, item in BUNDLED.items():
        if path == item.resolve():
            return dict(scope="builtin", name=name, path=str(path))
    if path.name == "profile.yaml":
        for scope, folder in (("user", user_dir()), ("project", project_dir(root))):
            if path.parent.parent == folder.resolve():
                return dict(scope=scope, name=path.parent.name, path=str(path))
    return dict(scope="file", name=path.stem, path=str(path))


def available(root):
    paths = dict(BUNDLED)
    for path in sorted(project_dir(root).glob("*/profile.yaml")):
        if path.is_file() and not path.parent.name.startswith("."):
            paths.setdefault(path.parent.name, path)
    for path in sorted(user_dir().glob("*/profile.yaml")):
        if path.is_file() and not path.parent.name.startswith("."):
            name = path.parent.name
            paths["user:" + name if name in paths else name] = path
    return paths


def suggestions(md, root):
    """Only advertise conventionally named profiles. Never load unselected YAML."""
    folder = project_dir(root)
    names = [name for name, path in available(root).items() if name not in BUNDLED and path.parent.parent == folder]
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
    if not value.startswith(("project:", "user:")) and Path(value).suffix.lower() in (".yaml", ".yml"):
        return Path(value)
    scope, name = named(value)
    local = project_dir(root) / name / "profile.yaml"
    personal = user_dir() / name / "profile.yaml"
    if scope == "user" or (not scope and not local.exists() and personal.is_file()):
        return personal
    return local


def set_default(name, config, previous):
    import yaml
    if name not in BUNDLED and named(name)[0] != "user":
        raise BuildError("E204", "默认模板请指定内置名或 user:名称。")
    updated = dict(previous, default_profile=name)
    text = yaml.safe_dump(updated, allow_unicode=True, sort_keys=False)
    if config.is_file():
        # Keep comments, quoting and line endings in ordinary block mappings.
        original = config.read_bytes().decode("utf8")
        mapping = yaml.compose(original, Loader=yaml.SafeLoader)
        if not mapping.flow_style:
            field = next((v for k, v in mapping.value if k.value == "default_profile"), None)
            quoted = json.dumps(name, ensure_ascii=False)
            if field:
                candidate = original[:field.start_mark.index] + quoted + original[field.end_mark.index:]
            else:
                pos = mapping.start_mark.index
                newline = "\r\n" if "\r\n" in original else "\n"
                indent = " " * mapping.start_mark.column
                candidate = original[:pos] + "default_profile: " + quoted + newline + indent + original[pos:]
            try:
                if yaml.safe_load(candidate) == updated:
                    text = candidate
            except yaml.YAMLError:
                pass
    config.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=config.parent) as tmp:
        draft = Path(tmp) / "config.yaml"
        draft.write_bytes(text.encode("utf8"))
        os.replace(draft, config)


def _key(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def inspect_sample(path, overrides=()):
    with zipfile.ZipFile(path) as z:
        styles = ET.fromstring(z.read("word/styles.xml"))
        doc = ET.fromstring(z.read("word/document.xml"))
        sections = doc.findall(".//" + W + "sectPr")
        notes = build_reference.notes(z, len(sections))
    counts = style_analysis.usage(doc, styles, notes)
    effective = style_analysis.formats(styles, notes)
    diagnostics = []
    inventory = []
    for s in styles.findall(W + "style"):
        name = s.find(W + "name")
        if name is None or not name.get(W + "val") or not s.get(W + "styleId"):
            continue
        sid = s.get(W + "styleId")
        inventory.append(dict(name=name.get(W + "val"), id=s.get(W + "styleId"),
                              type=s.get(W + "type", "paragraph"),
                              outline=effective[sid].get("outlineLvl"), usage=dict(counts[sid]),
                              effective=effective[sid]))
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
        pool = [keys[_key(n)] for n in names if _key(n) in keys]
        category = {"table": "tables", "figure_caption": role, "table_caption": role}.get(role, "body")
        if role.startswith("heading"):
            pool.extend(s for s in choices if s["outline"] == str(int(role[-1]) - 1) and s not in pool)
        elif role == "body":
            pool.extend(s for s in choices if s not in pool and s["usage"].get("body")
                        and re.search("正文|body", s["name"], re.I) and s["outline"] is None)
        pool.sort(key=lambda s: -s["usage"].get(category, 0))
        if role in custom:
            style = keys.get(_key(custom[role]))
            if not style:
                raise BuildError("E204", f"未找到 {kind} 样式 {custom[role]}，请用 styles --json 核对。")
            reason = "manual"
        else:
            style = pool[0] if pool else None
            reason = "name"
            if style and _key(style["name"]) not in map(_key, names):
                reason = "outline" if role.startswith("heading") else "usage"
            if len(pool) > 1 and pool[0]["usage"].get(category):
                reason = "usage"
            if (role == "body" or role.startswith("heading")) and len(pool) > 1 and (
                    pool[1]["usage"].get(category) or reason == "outline"):
                diagnostics.append(dict(code="W501", role=role, message=f"{role} 有多个候选，请核对引用次数或用 --map 指定。"))
        mapping[role] = dict(name=style["name"] if style else names[0],
                             id=style["id"] if style else None, match=reason if style else "fallback",
                             candidates=pool, effective=style["effective"] if style else {})
        if not style:
            mapping[role]["fallback"] = "default"
    if any(item["match"] == "fallback" for item in mapping.values()):
        notes.append("未匹配项将从默认模板补充标准样式。请核对或用 --map 指定已有样式。")
    styles = [{k: v for k, v in item.items() if k != "effective"} for item in inventory]
    return dict(sample=str(path.resolve()), mapping=mapping, notes=notes, styles=styles, diagnostics=diagnostics)


def import_sample(sample, root, name, overrides, confirm, default_config, validate,
                  *, trial, scope="project", mode="faithful", extract_cover=False, cover_text="safe", review=False, renderer="auto"):
    if not name or not re.fullmatch(r"[\w-]{1,64}", name) or name.casefold() in BUNDLED:
        raise BuildError("E204", "请用 --name 指定新的模板名（1～64 个字母、数字、汉字、下划线或短横线）。")
    dest = (user_dir() if scope == "user" else project_dir(root)) / name
    info = inspect_sample(sample, overrides)
    info.update(name=name, profile=str(dest / "profile.yaml"), saved=False)
    info.update(scope=scope, mode=mode)
    if scope == "user":
        info["notes"] = [n for n in info["notes"] if not n.startswith("保留最后一节")]
        info["notes"].append("用户预设清除页眉页脚文字，仅重建安全页码域。")
    if confirm and (dest.exists() or dest.is_symlink()):
        raise BuildError("E204", f"模板已存在，请复用 --profile {name} 或换一个新名称。")
    import yaml
    cfg = {k: dict(v) if isinstance(v, dict) else v for k, v in default_config.items()}
    cfg.pop("mermaid", None)  # Keep imported profiles eligible for personal theme preferences.
    fallback = cfg["reference"]["file"]
    cfg["reference"] = {"file": "reference.docx"}
    for role, item in info["mapping"].items():
        cfg["styles"][role] = item["name"]
    cfg["table"]["cell_style"] = cfg["styles"]["body"]
    if mode == "faithful":
        cfg["mode"] = mode
        cfg["numbering"]["enabled"] = False
        cfg["styles"].pop("info_line_pattern", None)
        cfg["table"] = {"borders": "style", "cell_indent_zero": False, "header_bold": False}
        cfg["code"] = {"highlight": False}
        if not any(info["mapping"][f"heading{i}"]["effective"].get("numId") for i in range(1, 4)):
            info["notes"].append("未检测到标题样式绑定的编号，忠实模式不额外编号。")
    # Publish both files together after validating the stripped copy.
    if confirm:
        dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent if confirm else None) as tmp:
        folder = Path(tmp) / "profile"
        ref = folder / "reference.docx"
        info["extracted"] = build_reference.build(sample, ref, fallback=fallback, private=scope == "user",
                                                  faithful=mode == "faithful")
        validate(ref)
        (folder / "profile.yaml").write_text(yaml.safe_dump(
            cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        if extract_cover:
            if __package__:
                from . import cover
            else:
                import cover
            info["cover"] = cover.extract(sample, folder, cover_text)
        info["trial"] = trial(folder, info["mapping"])
        if "cover" in info and info["cover"]["status"] == "extracted":
            item = info["cover"]
            info["diagnostics"].extend(info["trial"].get("cover_diagnostics", []))
            item["preview"] = str((dest/"cover-preview.docx").resolve()) if confirm else None
            if review:
                cover.preview(folder/"cover-preview.docx", item, renderer)
                if item["review"]["status"] == "overflow" and not any(d["code"] == "W512" for d in info["diagnostics"]):
                    info["diagnostics"].append(dict(code="W512", message="封面占用多页，请核对所有预览图。"))
        if extract_cover:
            item = info["cover"]
            ready = item["status"] == "extracted"
            info["status"] = "ok" if ready else "partial"
            info["summary"] = dict(cover_status=item["status"], cover_ready=ready,
                                   cover_saved=ready and confirm, reason=item.get("reason"))
            if not ready:
                info["diagnostics"].append(dict(code="W517", message="封面未就绪，仅处理正文模板。" + item["reason"]))
        if info["trial"]["differences"]:
            info["diagnostics"].append(dict(code="W502", message="试排有效格式存在差异，请查看 trial.differences。"))
        if confirm:
            folder.rename(dest)
            info["saved"] = True
    return info


def show(command, data, as_json):
    if as_json:
        print(json.dumps({"command": command, "status": "ok", **data}, ensure_ascii=False, default=str))
    elif command == "set-default":
        print("默认模板已更新", data["default_profile"], data["config"])
    elif command == "profiles":
        print("当前模板", data["selected"]["scope"], data["selected"]["name"], data["selected"]["path"])
        for name, path in data["profiles"].items():
            print(f"{name}  {path}")
    else:
        print(data["sample"])
        for role, item in data["mapping"].items():
            print(f"  {role:16}  {item['name']}  ({item['match']})")
        for issue in data["diagnostics"]:
            print(issue["code"], issue["message"])
        if "cover" in data:
            print("封面", data["cover"])
            if data.get("status") == "partial":
                print("封面未就绪，仅处理正文模板。")
        for note in data["notes"]:
            print(note)
        if "saved" in data:
            print("已保存 " + data["profile"] if data["saved"] else "仅预览，核对后加 --confirm 保存。")
    return 0
