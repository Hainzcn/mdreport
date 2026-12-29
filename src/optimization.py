"""Quantify free space and propose bounded, proportional image changes."""
from pathlib import Path
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
import sys

PT = 72/2.54


def allocate(figures, amount, scheme, ratio):
    grow = scheme == "C"
    capacities = []
    for fig in figures:
        old, base = fig["actual_height_cm"], fig["base_height_cm"]
        capacity = (min(fig["max_height_cm"], base*(1+ratio)) - old if grow else old-base*(1-ratio))
        if grow and fig.get("effective_dpi"):
            capacity = min(capacity, old*(fig["effective_dpi"]/96-1))
        if capacity > .0001 and abs(old-base) <= base*ratio+.001:
            capacities.append((fig, capacity))
    total = sum(c for _, c in capacities)
    if amount <= 0 or not capacities or total + 1e-9 < amount or (scheme == "B" and len(capacities)<2):
        return [], total
    single = next(((f,c) for f,c in capacities if c>=amount), None)
    if scheme == "A" and not single:
        return [], max(c for _, c in capacities)
    if single and scheme != "B":
        capacities = [single]
    remaining = amount
    changes = []
    for i, (fig, cap) in enumerate(sorted(capacities, key=lambda pair: pair[1])):
        share = min(cap, remaining/(len(capacities)-i))
        remaining -= share
        delta = share if grow else -share
        old = fig["actual_height_cm"]
        changes.append(dict(id=fig["id"], figure=fig["figure"], line=fig["line"], page=fig["page"],
                            old_height_cm=old, new_height_cm=old+delta, delta_cm=delta,
                            relative_cm=old+delta-fig["base_height_cm"], capacity_cm=cap))
    return sorted(changes, key=lambda c: c["line"]), total


def propose(issue, trace):
    rows = trace["flow"]
    config = trace["review_settings"]["optimization"]
    n = issue["page"]
    last = issue["code"] == "W301"
    page = n-1 if last and n>1 else n
    row = rows[page-1]
    nxt = rows[page] if page < len(rows) else None
    issue.update(schemes=[], context_pages=sorted({n, page, min(page+1,len(rows))}))
    if issue["code"] == "W303":
        issue.update(status="unavailable", unavailable_reason="空白页缺少可验证的图文锚点，请核对分节、主动换页和缺图。")
        return
    if row["protected"] or issue.get("reason") or row["bottom_blank_ratio"] is None:
        issue.update(status="unavailable", unavailable_reason="保留主动分页、章节或特殊页面")
        return
    figures = trace.get("figure_sizes", [])
    usable = [f for f in figures if f["adjustable"] and f.get("page")]
    issue["skipped"] = [dict(figure=f["figure"], reason=f.get("unavailable_reason","尺寸锁定或非独立插图"))
                        for f in figures if f not in usable]
    prior = [f for f in reversed(usable) if f["page"] == page]
    after = [f for f in usable if f["page"] == page+1]
    target = None
    missing = 0
    free = row["bottom_blank_ratio"]*(row["body_pt"][3]-row["body_pt"][1])
    safety = config["safety_pt"]
    if nxt and nxt["bottom_blank_ratio"] is not None:
        top = nxt["body_pt"][1]
        end = None
        if last:
            if after:
                target = after[0]
            end = top+(1-nxt["bottom_blank_ratio"])*(nxt["body_pt"][3]-top)
        elif after and nxt["first"] in ("figure","heading"):
            candidate = after[0]
            above = [b for b,_ in nxt["lines"] if b[1] < candidate["bbox_pt"][1]-2]
            if (not above and candidate["bbox_pt"][1] < top+35) or (nxt["first"]=="heading" and len(above)<=3):
                target = candidate
                end = candidate["block_bottom_pt"]
        elif nxt["first"] == "table":
            for table in trace.get("tables", []):
                cells = table.get("region_pt", {})
                if table.get("keep_together") and str(page+1) in cells and cells[str(page+1)][1]<top+45:
                    end = cells[str(page+1)][3]
                    break
        if end:
            block = end-top
            missing = max(0, block+safety-free)/PT
            issue.update(free_pt=free, block_pt=block, safety_pt=safety, shortage_cm=missing)
    if target:
        issue["anchor_id"] = target["id"]
    fill = (issue["bottom_blank_ratio"]-issue["threshold"])*(rows[n-1]["body_pt"][3]-rows[n-1]["body_pt"][1])/PT
    # Growth must start on the page to fill.
    def growth_group(local):
        group = list(local)
        if not group or not fill:
            return group
        for previous in range(n-1,0,-1):
            if allocate(group,fill,"C",config["max_change_ratio"])[0]:
                break
            if rows[previous-1]["protected"] or rows[previous-1]["bottom_blank_ratio"] is None:
                break
            group.extend(f for f in reversed(usable) if f["page"] == previous
                         and f["section"] == group[0]["section"])
        return group

    # Include the incoming anchor even when the gap ends with prose. Allow
    # two preceding figures to share the displacement across paragraph breaks.
    joint = [target] if target else []
    if missing:
        by_page = {}
        for fig in reversed(usable):
            by_page.setdefault(fig["page"], []).append(fig)
        for p in range(page, 0, -1):
            if rows[p-1]["protected"] or rows[p-1]["bottom_blank_ratio"] is None:
                break
            for fig in by_page.get(p, []):
                if not joint or fig.get("section") == joint[0].get("section"):
                    joint.append(fig)
            if p in by_page and len(joint) >= (3 if target else 2) and allocate(joint, missing, "B", config["max_change_ratio"])[0]:
                break

    current = [f for f in reversed(usable) if f["page"]==n]
    for name, group, amount in [("A", ([target] if target else [])+prior, missing),
                                ("B", joint, missing),
                                ("C", growth_group(current), fill)]:
        changes, capacity = allocate(group, amount, name, config["max_change_ratio"])
        if not changes:
            continue
        issue["schemes"].append(dict(scheme=name, changes=changes, expected_gain_cm=amount,
            capacity_cm=capacity, status="estimated", reason="按同一引擎试排后确认"))
    issue["schemes"].sort(key=lambda s: (s["scheme"] == "C", max(abs(c["delta_cm"])/c["old_height_cm"]
                              for c in s["changes"]), len(s["changes"])))
    issue["recommended_order"] = [s["scheme"] for s in issue["schemes"]]
    if not issue["schemes"]:
        issue["status"] = "unavailable"
        issue["unavailable_reason"] = "没有可靠的整体块测量，或可调图的尺寸、清晰度及同页空间不足"


def extend_joint(base, new, issue, changes):
    """A trial can expose the next page-top figure. Rebase its plan on the original."""
    flow = new["trace"]["flow"]
    n = issue["page"]
    if n >= len(flow) or flow[n-1]["protected"] or flow[n-1]["bottom_blank_ratio"] is None:
        return
    if flow[n-1]["bottom_blank_ratio"] > issue["threshold"]:
        return
    following = next((d for d in new["diagnostics"] if d["code"] == "W320" and
                      d.get("page") == n+1 and d.get("next_object_type") == "figure"), None)
    if not following:
        return
    probe = dict(following)
    propose(probe, new["trace"])
    plan = next((s for s in probe["schemes"] if s["scheme"] == "B"), None)
    ids = {c["id"] for c in changes}
    if not plan or probe.get("anchor_id") in ids:
        return
    ids.update(c["id"] for c in plan["changes"])
    figures = [f for f in base["trace"]["figure_sizes"] if f["id"] in ids and f["adjustable"]]
    if len(figures) != len(ids) or len({f["section"] for f in figures}) != 1:
        return
    amount = sum(abs(c["delta_cm"]) for c in changes) + plan["expected_gain_cm"]
    ratio = base["trace"]["review_settings"]["optimization"]["max_change_ratio"]
    return allocate(figures, amount, "B", ratio)[0]


def recommend(data):
    trace = data["trace"]
    if not trace.get("flow"):
        return
    run = Path(data["log"]).parent.name
    for issue in data["diagnostics"]:
        if issue["code"] not in ("W301","W303","W320"):
            continue
        ident = "gap-%02d" % issue["page"]
        issue.update(issue_id=ident, base_run=run)
        if trace.get("temporary_cover_values") and not trace.get("cover_positions"):
            issue.update(status="unavailable", schemes=[],
                         unavailable_reason="未能核对临时封面值，请检查封面并按原参数重新 build --review 后试排。")
            continue
        propose(issue, trace)
        if issue.get("schemes"):
            issue["status"] = "estimated"
        for plan in issue["schemes"]:
            plan["apply_argv"] = argv(trace["input"], trace.get("requested_output", data["docx"])) + [
                "--base-run", run, "--issue", ident, "--apply", plan["scheme"], "--agent"]


def argv(md, out):
    return [sys.executable, str(Path(__file__).with_name("mdreport.py").resolve()), "optimize", str(md), "-o", str(out)]


def digest(content):
    import hashlib
    return hashlib.sha256(content).hexdigest()


def fingerprint(path):
    return digest(path.read_bytes()) if path.is_file() else None


def inputs(result, md, prof):
    trace = result.trace
    paths = [*prof.get("chain", []), trace["reference"], prof.get("user_config"),
             result.layout.get("project_config"), result.layout.get("cover_template"),
             *result.layout.get("cover_resources", [])]
    args = result.layout.get("citation_args", [])
    paths += [args[i+1] for i, flag in enumerate(args) if flag in ("--bibliography","--csl")]
    paths += [md.parent / item["path"] for item in result.layout["image_requests_all"]
              if "fence" not in item and not item["path"].lower().startswith(("http:", "https:", "data:"))]
    if result.layout.get("diagram_images"):
        paths.append(Path(__file__).resolve().parent / "vendor/mermaid.mjs")
    trace["dependencies"] = {str(Path(p).resolve()): fingerprint(Path(p)) for p in paths if p}
    trace["source_digest"] = fingerprint(md)


def cover_values(content, positions):
    """Read only the final text run of each recorded cover row in a verified DOCX."""
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with ZipFile(BytesIO(content)) as archive:
            body = ET.fromstring(archive.read("word/document.xml")).find(w+"body")
    except (BadZipFile, KeyError, ET.ParseError) as exc:
        raise ValueError("无法解析基准封面，请重新构建。") from exc
    if body is None:
        raise ValueError("基准成品缺少正文。")
    fields = []
    for p in body:
        style = p.find(f"{w}pPr/{w}pStyle")
        if style is None or not style.get(w+"val", "").startswith("MdrCover"):
            break
        texts = p.findall(f"{w}r/{w}t")
        if texts:
            fields.append(texts[-1].text or "")
    if any(type(i) is not int or not 0 <= i < len(fields) for i in positions.values()):
        raise ValueError("无法从基准成品安全读取临时封面值，请重新构建。")
    return {key: fields[i] for key, i in positions.items()}


def record(result, md, do_pdf):
    t = result.trace
    t["output_digest"] = fingerprint(result.docx)
    if t.get("temporary_cover_values"):
        # Keep only row indices in history. Never serialize temporary values in argv or logs.
        values = result.layout["cover_values"]
        keys = [row["key"] for row in result.layout.get("cover_rows", []) if "key" in row]
        positions = {k:i for i,k in enumerate(keys) if k in values}
        try:
            if cover_values(result.docx.read_bytes(), positions) == values:
                t["cover_positions"] = positions
        except (ValueError, OSError):
            # An unverifiable cover disables trials without invalidating the build.
            pass
    if do_pdf:
        t["pdf_digest"] = fingerprint(result.pdf) if result.pdf else None
    if not result.layout.get("trial"):
        recommend(dict(trace=t, log=result.log, diagnostics=result.diagnostics, docx=result.docx))
