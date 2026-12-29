"""Copy only embedded cover pictures, never source relationships or file names."""
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote
from xml.dom import minidom
from xml.etree import ElementTree as ET

if __package__:
    from .reporting import BuildError
else:
    from reporting import BuildError

R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC = "http://schemas.openxmlformats.org/drawingml/2006/picture"
RELS = "word/_rels/document.xml.rels"
TYPES = "[Content_Types].xml"
FORMATS = {"png": "png", "jpeg": "jpeg", "jpg": "jpeg", "gif": "gif", "bmp": "bmp",
           "tif": "tiff", "tiff": "tiff", "emf": "x-emf", "wmf": "x-wmf", "webp": "webp"}


def local_file(root, name):
    path = Path(name)
    if path.anchor or ".." in path.parts or ":" in name:
        raise BuildError("E201", "封面资源需要模板目录内的相对路径。")
    full = (root / path).resolve()
    if not full.is_relative_to(root.resolve()) or not full.is_file():
        raise BuildError("E201", "封面资源缺失或位于模板目录外，请检查 " + name)
    return full


def _length(style, key):
    m = re.search(r"(?:^|;)\s*" + key + r"\s*:\s*([\d.]+)(cm|mm|pt|in|px)", style, re.I)
    return float(m[1]) * {"cm": 1, "mm": .1, "pt": 2.54/72, "in": 2.54, "px": 2.54/96}[m[2].lower()] if m else 0


def extract(archive, targets, node, assets):
    blip = node.find(".//{*}blip")
    extent = node.find(".//{%s}extent" % WP)
    if blip is not None and extent is not None:
        rid = blip.get("{%s}embed" % R)
        width, height = (int(extent.get(k, "0")) / 360000 for k in ("cx", "cy"))
    else:
        shape = node.find(".//{*}shape")
        data = node.find(".//{*}imagedata")
        if data is None or shape is None:
            raise ValueError("非普通嵌入图片")
        rid = data.get("{%s}id" % R)
        width, height = (_length(shape.get("style", ""), k) for k in ("width", "height"))
    target = posixpath.normpath(posixpath.join("word", unquote(targets.get(rid, "")))).lstrip("/")
    ext = Path(target).suffix[1:].lower()
    if not target.startswith("word/media/") or ext not in FORMATS or target not in archive.namelist():
        raise ValueError("图片未内嵌、关系缺失或格式不支持")
    if not (.001 <= width <= 55 and .001 <= height <= 55):
        raise ValueError("图片尺寸无效")
    binary = archive.read(target)
    if not binary:
        raise ValueError("图片为空")
    name = f"assets/image-{len(assets)+1:03d}.{ext}"
    assets[name] = binary
    return dict(type="image", path=name, width_cm=round(width, 6), height_cm=round(height, 6))


def register(parts, rows):
    """Use fresh IDs even when the report already contains Pandoc drawings."""
    pictures = [row for row in rows if row["type"] == "image"]
    if not pictures:
        return iter(())
    # Keep OPC manifests in the default namespace for Writer's package reader.
    def append(manifest, name, **attrs):
        root = manifest.documentElement
        tag = f"{root.prefix}:{name}" if root.prefix else name
        child = manifest.createElementNS(root.namespaceURI, tag)
        for attr, value in attrs.items():
            child.setAttribute(attr, value)
        root.appendChild(child)

    rels, types = (minidom.parseString(parts[key]) for key in (RELS, TYPES))
    ids = {rel.getAttribute("Id") for rel in rels.getElementsByTagNameNS("*", "Relationship")}
    doc = ET.fromstring(parts["word/document.xml"])
    number = max((int(el.get("id", 0)) for el in doc.iter("{%s}docPr" % WP)), default=0)
    drawings = []
    for row in pictures:
        ext = row["_file"].suffix[1:].lower()
        while True:
            number += 1
            rid, name = f"rIdCover{number}", f"media/cover-{number}.{ext}"
            if rid not in ids and "word/" + name not in parts:
                break
        parts["word/" + name] = row["_file"].read_bytes()
        if not parts["word/" + name]:
            raise BuildError("E201", "封面图片为空。")
        append(rels, "Relationship", Id=rid, Type=R+"/image", Target=name)
        append(types, "Override", PartName="/word/"+name, ContentType="image/"+FORMATS[ext])
        cx, cy = (round(row[key]*360000) for key in ("width_cm", "height_cm"))
        drawings.append(
            f'<w:r><w:drawing xmlns:wp="{WP}" xmlns:a="{A}" xmlns:pic="{PIC}" xmlns:r="{R}">'
            f'<wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/>'
            f'<wp:docPr id="{number}" name="Cover {number}"/><a:graphic><a:graphicData uri="{PIC}">'
            f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{number}" name="Cover {number}"/><pic:cNvPicPr/>'
            f'</pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch>'
            f'</pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/>'
            '</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
            '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')
    for key, root in ((RELS, rels), (TYPES, types)):
        parts[key] = root.toxml(encoding="utf-8")
    return iter(drawings)
