"""Build the standalone skill from the repository's single implementation."""
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile, ZIP_DEFLATED
import re
import yaml

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"


def package():
    target = ROOT / "dist/mdreport"
    files = {Path("LICENSE"): ROOT / "LICENSE"}
    for item in ("install.py", "requirements.txt", "smoke.md"):
        files[Path(item)] = ROOT / item
    for name in ("a b.png", "big.png", "check.md", "gap.md"):
        files[Path("assets/examples") / name] = ROOT / "docs/verification/v2.11" / name
    source = ROOT / "skill"
    for item in [source / "SKILL.md", source / "agents/openai.yaml", source / "assets/examples/config.yaml",
                 source / "assets/examples/anchors.md", source / "assets/examples/cover.yaml",
                 source / "assets/examples/cover-values.yaml",
                 source / "licenses/Humanizer-zh.txt", source / "licenses/Mermaid.txt", *source.glob("references/*.md")]:
        files[item.relative_to(source)] = item
    for script in ("mdreport.py", "cover.py", "cover_images.py", "style_analysis.py", "docxpost.py", "diagrams.py", "vendor/mermaid.mjs", "build_reference.py", "reporting.py", "history.py",
                   "transactions.py", "optimization.py", "table_review.py", "environment.py", "rendering.py",
                   "page_review.py", "page_breaks.py", "review_config.py", "pagination.py", "profiles.py",
                   "publishing.py", "references.lua", "bibliography.lua", "heading_numbers.py",
                   "anchors.py", "source_checks.py", "markdown_checks.py", "word_fields.py", "page_cache.py", "word_lists.py", "numeric.csl"):
        files[Path("scripts") / script] = SRC / script
    files[Path("assets/covers/course.yaml")] = source / "assets/covers/course.yaml"
    files[Path("assets/profiles/academic.yaml")] = SRC / "profiles/academic.yaml"
    files[Path("assets/templates/academic.docx")] = SRC / "templates/academic.docx"
    for name, src in files.items():
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        copyfile(src, target / name)
    # Older builds put the license among the agent's reference guides.
    (target / "references/humanizer-license.md").unlink(missing_ok=True)

    profile = yaml.safe_load((SRC / "profile.yaml").read_text(encoding="utf-8"))
    template = SRC / profile["reference"]["file"]
    profile["reference"] = {"file": "../templates/reference.docx"}
    config = target / "assets/profiles/default.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(yaml.safe_dump(profile, allow_unicode=True, sort_keys=False), encoding="utf-8")
    ref = target / "assets/templates/reference.docx"
    ref.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(template) as src, ZipFile(ref, "w", ZIP_DEFLATED) as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "docProps/core.xml":
                data = b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"/>'
            # The original extractor removed customXml but retained its references.
            if not any(k.startswith("customXml/") for k in src.namelist()):
                if name == "word/_rels/document.xml.rels":
                    data = re.sub(rb'<Relationship\b[^>]*Target="\.\./customXml/[^"]*"[^>]*/>', b"", data)
                if name == "[Content_Types].xml":
                    data = re.sub(rb'<Override\b[^>]*PartName="/customXml/[^"]*"[^>]*/>', b"", data)
            dst.writestr(name, data)

    with ZipFile(target.with_suffix(".zip"), "w", ZIP_DEFLATED) as archive:
        for path in [*(target / name for name in files), config, ref]:
            archive.write(path, path.relative_to(target.parent))
    print(target)


if __name__ == "__main__":
    package()
