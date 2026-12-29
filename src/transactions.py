"""Bounded trial builds and recoverable per-output publication."""
import base64
from collections import Counter
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import tempfile

import environment
import history
import optimization as opt
import source_checks
from reporting import BuildError


def encode(data):
    return json.dumps(data, ensure_ascii=False, default=str, indent=2).encode()


def contents(path):
    if history.linked(path) or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
        raise ValueError(f"路径含链接或类型不符 {path}")
    return path.read_bytes() if path.exists() else None


def signature(value):
    return opt.digest(value) if value is not None else None


def pack(values):
    return {k:base64.b64encode(v).decode() if v is not None else None for k,v in values.items()}


def unpack(values):
    return {k:base64.b64decode(v, validate=True) if v is not None else None for k,v in values.items()}


def replace(path, value):
    if value is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
    try:
        tmp.write_bytes(value)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def recover(parent, paths):
    journal = parent/"publication.json"
    if not journal.exists():
        return
    record = history.read(journal)
    if record["paths"] != {k:str(p) for k,p in paths.items()}:
        raise ValueError("请用原始源稿和输出路径恢复未完成的发布")
    for key, old in reversed(list(unpack(record["before"]).items())):
        current = contents(paths[key])
        if current == old:
            continue
        if signature(current) != record["after"][key]:
            raise ValueError(f"中断后文件被修改，暂停恢复 {paths[key]}")
        replace(paths[key], old)
    journal.unlink()


def commit(parent, paths, before, after):
    # Keys refer only to paths derived from the CLI, never arbitrary log paths.
    for key, path in paths.items():
        if contents(path) != before[key]:
            raise ValueError(f"试排期间文件已变化 {path}")
    journal = parent/"publication.json"
    if journal.exists() or history.linked(journal):
        raise ValueError("存在上次发布记录，请重试恢复")
    history.atomic(journal, dict(paths={k:str(v) for k,v in paths.items()},
                   before=pack({k:before[k] for k in after}), after={k:signature(v) for k,v in after.items()}))
    try:
        for key, value in after.items():
            if before[key] != value:
                if contents(paths[key]) != before[key]:
                    raise ValueError(f"文件已变化 {paths[key]}")
                replace(paths[key], value)
        journal.unlink()
    except BaseException:
        recover(parent, paths)
        raise


def load_run(parent, name, md, out):
    if not history.RUN.fullmatch(name) or history.linked(parent/name):
        raise ValueError("复核运行 ID 无效")
    log = parent/name/"build.json"
    data = history.read(log)
    if not history.owned(log,data,md,out) or data["status"] != "ok" or not history.valid_pages(data):
        raise ValueError("运行记录与当前源稿和成品不符")
    if "source_digest" not in data["trace"]:
        raise ValueError("旧版复核缺少文件摘要，请重新 build --review")
    return data


def verify(data, files, paths, *, dependencies=True):
    trace = data["trace"]
    for key, field in (("md","source_digest"),("docx","output_digest"),("pdf","pdf_digest")):
        if field in trace and trace[field] != signature(files[key]):
            raise ValueError(f"与复核基准不一致，请重新复核 {paths[key]}")
    if dependencies:
        for path, digest in trace["dependencies"].items():
            if opt.fingerprint(Path(path)) != digest:
                raise ValueError(f"依赖已改变，请重新复核 {path}")


def issues(data):
    return {d["issue_id"]:d for d in data["diagnostics"] if d.get("schemes")}


def interval_stats(base, new, issue, changes):
    """Compare continuous body pages. Report intentional breaks separately."""
    before, after = (d["trace"]["flow"] for d in (base, new))
    start = min([issue["page"]] + [c["page"] for c in changes]) - 1
    # Stop at the same section boundary even when a page disappeared.
    def window(rows):
        for i in range(start, len(rows)):
            if rows[i]["protected"]:
                return rows[start:i+1]
        return rows[start:]

    def stats(rows):
        ratios = [r["bottom_blank_ratio"] for r in rows if not r["protected"]
                  and r["bottom_blank_ratio"] is not None]
        return dict(peak=max(ratios, default=0), total=round(sum(ratios), 4))

    old, current = window(before), window(after)
    limit = base["trace"]["review_settings"]["whitespace"]["figure_bottom_blank_ratio"]
    increases, boundaries = [], []
    for i, (a,b) in enumerate(zip(old,current), start+1):
        x, y = a["bottom_blank_ratio"], b["bottom_blank_ratio"]
        if a["protected"] or b["protected"] or x is None or y is None:
            continue
        if y > x:
            increases.append(dict(page=i, before=x, after=y, delta=round(y-x,4)))
    if old and current and old[-1]["protected"] and current[-1]["protected"]:
        boundaries.append(dict(reason=old[-1]["protected"], old_page=start+len(old),
                               page=start+len(current), before=old[-1]["bottom_blank_ratio"],
                               after=current[-1]["bottom_blank_ratio"]))
    return dict(first_page=start+1, old_last_page=start+len(old), last_page=start+len(current),
                before=stats(old), after=stats(current), increases=increases, boundaries=boundaries,
                new_large_gaps=[c["page"] for c in increases if c["before"] <= limit < c["after"] and c["delta"] > .01])


def regressions(base, new, issue, scheme, changes, interval):
    reasons = []
    if new["renderer"] != base["renderer"]:
        reasons.append("引擎变化")
    if new["pages"] > base["pages"]:
        reasons.append("新增分页")
    if any(new.get(k) != base.get(k) for k in ("counts","features")):
        reasons.append("图表、公式、目录或引用数量变化")
    for key in ("page_breaks","dependencies","review_settings"):
        if new["trace"].get(key) != base["trace"].get(key):
            reasons.append(key+" 已改变")
    if base.get("page_cache",{}).get("status")=="cached" and new.get("page_cache",{}).get("status")!="cached":
        reasons.append("丢失目录或页码缓存")
    def risks(data):
        return Counter(tuple((k,str(v)) for k,v in d.items() if k != "page")
                       for d in data["trace"]["quality_issues"] if d["code"] not in ("W301","W320"))
    def gaps(data):
        rows = data["trace"]["flow"]
        return sum(d["code"] in ("W301","W320") and not rows[d["page"]-1]["protected"]
                   for d in data["trace"]["quality_issues"])
    if gaps(new) >= gaps(base):
        reasons.append("留白问题未减少")
    # Allow for raster rounding of a few rows, not a moved paragraph.
    if interval["after"]["peak"] > interval["before"]["peak"] + .01:
        reasons.append("区间最大留白增加")
    if interval["after"]["total"] > interval["before"]["total"] + .01:
        reasons.append("区间累计留白增加")
    if interval["new_large_gaps"]:
        reasons.append("相邻页新增大块留白")
    if risks(new)-risks(base):
        reasons.append("新增排版、裁切或表格风险")
    if any(row.get("crop_fallback") for row in new["review"]["page_map"].values()):
        reasons.append("局部复核图不完整")
    figures = {f["id"]:f for f in new["trace"]["figure_sizes"]}
    for change in changes:
        fig = figures.get(change["id"])
        if not fig or not fig.get("adjustable") or abs(fig["actual_height_cm"]-change["new_height_cm"]) > .001:
            reasons.append(f"{change['figure']} 高度受限或题注位置不确定")
        else:
            change.update(actual_height_cm=fig["actual_height_cm"], actual_delta_cm=fig["actual_height_cm"]-change["old_height_cm"])
    n = issue["page"]
    rows = new["trace"]["flow"]
    last = issue["code"] == "W301"
    if n <= len(rows):
        ratio = rows[n-1]["bottom_blank_ratio"]
        if ratio is None or ratio > issue["threshold"]:
            reasons.append("仍超过留白阈值")
    if scheme == "C":
        if new["pages"] != base["pages"] or (n < len(rows) and rows[n]["start"] != base["trace"]["flow"][n]["start"]):
            reasons.append("下页起点变化")
    elif last and new["pages"] >= base["pages"]:
        reasons.append("末页未回流")
    elif issue.get("anchor_id") and figures.get(issue["anchor_id"],{}).get("page") != n:
        reasons.append("目标图未回流")
    for i, row in enumerate(base["trace"]["flow"][:-1]):
        if row["protected"] and not any(r["protected"] == row["protected"] and
                rows[j+1]["start"] == base["trace"]["flow"][i+1]["start"] for j,r in enumerate(rows[:-1])):
            reasons.append("原有分页边界变化")
    return reasons


def trial_build(build, md, out, source, base, issue, plan, work, status, attempts, base_docx=None):
    trace = base["trace"]
    cfg = trace["review_settings"]["optimization"]
    args = trace["build_options"]
    options = dict(args["options"],renderer=status["selected"])
    if trace.get("cover_positions"):
        options["cover_values"] = opt.cover_values(base_docx, trace["cover_positions"])
    requests = [f["request"] for f in trace["figure_sizes"] if f.get("request")]
    changes = plan["changes"]
    joint = plan["scheme"] == "B"
    best = None
    low, high = 0., 1.

    def fraction(group):
        return sum(abs(c["delta_cm"]) for c in group)/sum(c["capacity_cm"] for c in group)

    position = fraction(changes) if joint else 0
    retryable = {"留白问题未减少", "仍超过留白阈值", "目标图未回流", "末页未回流",
                 "区间累计留白增加", "区间最大留白增加", "相邻页新增大块留白"}
    bom = b"\xef\xbb\xbf" if source.startswith(b"\xef\xbb\xbf") else b""
    for i in range(cfg["max_trials"]):
        # Keep earlier successes intact while probing a smaller displacement.
        folder = work/str(i)
        folder.mkdir()
        delta = {c["id"]:c["relative_cm"] for c in changes}
        text = source_checks.rewrite_images(source.decode("utf-8-sig"),requests,delta)
        with redirect_stdout(io.StringIO()) as stream:
            code = build(md, folder/out.name, profile_path=Path(trace["profile"]), do_pdf=True, review=True,
                         mode="json", options=options, toc_depth=args["toc_depth"], pages=trace["requested_pages"],
                         bibliography=args["bibliography"], csl=args["csl"], trial=dict(text=text, environment=status))
        data = json.loads(stream.getvalue())
        if code or not data.get("log") or not history.valid_pages(data):
            raise ValueError("试排构建或预览失败 " + str(data["diagnostics"])[:600])
        new = history.read(Path(data["log"]))
        interval = interval_stats(base, new, issue, changes)
        problems = regressions(base,new,issue,plan["scheme"],changes,interval)
        attempts.append(dict(changes=changes,pages=new["pages"],reasons=problems,interval=interval,
                             blank=[r["bottom_blank_ratio"] for r in new["trace"]["flow"]]))
        if not problems:
            best = new, bom+text.encode(), changes
            if not joint:
                break
        if set(problems) - retryable:
            break
        if joint:
            if problems and not best:
                extended = opt.extend_joint(base, new, issue, changes)
                if extended:
                    changes = extended
                    low, high = 0., 1.
                    position = fraction(changes)
                    continue
            if problems:
                low = position
            else:
                high = position
            if high-low < .005 or i+1 == cfg["max_trials"]:
                break
            # Probe halfway to the cap, then bisect the last failure/success bracket.
            position = high if not best and i >= cfg["max_trials"]-2 else (low+high)/2
            amount = position * sum(c["capacity_cm"] for c in changes)
            ids = {c["id"] for c in changes}
            group = [f for f in trace["figure_sizes"] if f["id"] in ids]
            changes, _ = opt.allocate(group, amount, "B", cfg["max_change_ratio"])
            if not changes:
                break
            continue
        if "相邻页新增大块留白" in problems:
            break
        # Grow the requested displacement in small steps up to each individual cap.
        sign = 1 if plan["scheme"] == "C" else -1
        increased = []
        for change in changes:
            step = min(change["capacity_cm"]-abs(change["delta_cm"]), .32/len(changes))
            increased.append(dict(change, delta_cm=change["delta_cm"]+sign*step,
                                  relative_cm=change["relative_cm"]+sign*step,
                                  new_height_cm=change["new_height_cm"]+sign*step))
        if all(abs(a["delta_cm"]-b["delta_cm"]) < .00001 for a,b in zip(changes,increased)):
            break
        changes = increased
    if best:
        return best
    raise ValueError("试排未通过，保留原版。" + "、".join(attempts[-1]["reasons"]))


def run(args, build, stack, result):
    md = Path(args.target).absolute()
    out = Path(args.output or md).absolute().with_suffix(".docx")
    if md.suffix.lower() in (".docx",".pdf") or md.resolve()!=md or out.resolve()!=out:
        raise ValueError("请使用非链接的源稿和输出路径")
    parent = history.root(out)
    if not parent.is_dir():
        raise ValueError("没有可用复核，请先使用相同输出路径执行 build --review")
    paths = dict(md=md,docx=out,pdf=out.with_suffix(".pdf"),state=parent/"optimization.json",
                 build=parent/history.POINTERS[0],review=parent/history.POINTERS[1])
    with history.locked(parent):
        # Recover and publish against the verified sibling, never the locked original.
        journal = parent/"publication.json"
        if journal.exists():
            actual = history.delivery(out, history.read(journal)["paths"]["docx"])
            paths.update(docx=actual, pdf=actual.with_suffix(".pdf"))
            recover(parent,paths)
        if paths["review"].exists():
            actual = history.delivery(out, history.read(paths["review"]).get("actual_output", out))
            paths.update(docx=actual, pdf=actual.with_suffix(".pdf"))
        files = {key:contents(path) for key,path in paths.items()}
        state = json.loads(files["state"]) if files["state"] else dict(stack=[])
        records = state["stack"]
        top = records[-1] if records else None
        if not files["review"]:
            raise ValueError("缺少复核，请先执行 build --review")
        latest = history.pointer_run(paths["review"], md, out).name
        if latest != history.pointer_run(paths["build"],md,out).name:
            raise ValueError("成品已重建，请先 build --review")
        current = load_run(parent,latest,md,out)
        result.update(requested_output=str(out), output_docx=str(paths["docx"]),
                      output_pdf=current["pdf"], output_redirected=paths["docx"] != out)
        if Path(current["docx"]) != paths["docx"]:
            raise ValueError("另存路径与复核基准不一致")
        verify(current,files,paths,dependencies=not args.undo)
        active = top and latest == top["active"]
        if args.undo:
            if not active:
                raise ValueError("没有可撤回的当前方案，或成品已经重建")
            base = load_run(parent,top["base"],md,out)
            saved = unpack(top["original"])
            verify(base,saved,paths,dependencies=False)
            if set(saved) != {"md","docx","build","review"} | ({"pdf"} if base["pdf"] else set()):
                raise ValueError("快照范围无效")
            for key in ("build","review"):
                if json.loads(saved[key])["run"] != top["base"]:
                    raise ValueError("快照指针无效")
            records.pop()
            preview = current["optimization"]["restore"]
            image = Path(preview["path"])
            if (image.parent != parent/latest or not history.IMAGE.fullmatch(image.name)
                    or history.linked(image) or not image.is_file()):
                raise ValueError("恢复预览已丢失")
            commit(parent,paths,files,dict(saved,state=encode(state) if records else None))
            return dict(status="restored",preview=preview,scheme=top["scheme"],pages=base["pages"])
        switch = active and (args.issue is None or top["issue"] == args.issue) and args.base_run != latest
        original = top["base"] if switch else latest
        if args.base_run and args.base_run != original:
            raise ValueError("过期的 --base-run，请使用最新复核命令")
        base = load_run(parent,original,md,out)
        if base["trace"].get("temporary_cover_values") and not base["trace"].get("cover_positions"):
            raise ValueError("基准缺少临时封面值的对应位置，沿用原参数重新 build --review 后试排")
        candidates = issues(base)
        key = args.issue or (top["issue"] if switch else next(iter(candidates)) if len(candidates)==1 else None)
        if key not in candidates:
            raise ValueError("请用 --issue 指定可处理的留白 " + ", ".join(candidates))
        issue = candidates[key]
        result["alternatives"] = [s["apply_argv"] for s in issue["schemes"] if s["scheme"]!=args.apply]
        plan = next((s for s in issue["schemes"] if s["scheme"]==args.apply), None)
        if not plan:
            raise ValueError("该方案不可用，未修改文件")
        if switch and top["scheme"] == args.apply:
            image = Path(current["optimization"]["preview"]["path"])
            if (image.parent == parent/latest and history.IMAGE.fullmatch(image.name)
                    and not history.linked(image) and image.is_file()):
                return dict(current["optimization"],reused=True)
        saved = unpack(top["original"]) if switch else {k:v for k,v in files.items()
                 if k in ("md","docx","build","review") or (k=="pdf" and base["pdf"])}
        verify(base,saved,paths)
        stack.enter_context(tempfile.NamedTemporaryFile(dir=parent/latest,prefix=".review-"))
    engine = base["renderer"]["name"].lower()
    status = environment.inspect(engine)
    if not status["selected"]:
        raise BuildError("E205",environment.failure(status))
    import page_review
    with tempfile.TemporaryDirectory(dir=parent,prefix="trial-") as folder:
        data, source, changes = trial_build(build, md, out, saved["md"], base, issue, plan,
                                             Path(folder), status, result["attempts"], saved["docx"])
        # Stage previews outside the run namespace until the commit lock is held.
        staged = Path(folder)/"images"
        staged.mkdir()
        newdir = parent/("run-" + Path(folder).name[len("trial-"):])
        olddir = Path(data["log"]).parent
        after = dict(md=source,docx=Path(data["docx"]).read_bytes())
        if base["pdf"]:
            after["pdf"] = Path(data["pdf"]).read_bytes()
        boundary = issue["context_pages"] + [c["page"] for c in changes]
        preview = page_review.interval(current,data,boundary,staged,data["pdf"])
        restore = page_review.interval(data,base,boundary,staged)
        for image in olddir.glob("*.png"):
            shutil.copyfile(image,staged/image.name)
        for interval in (preview,restore):
            interval["path"] = str(newdir/Path(interval["path"]).name)
        # Replace only managed image paths, leaving source strings untouched.
        def relocate(obj):
            if isinstance(obj,list):
                return [relocate(v) for v in obj]
            if isinstance(obj,dict):
                return {k:relocate(v) for k,v in obj.items()}
            if isinstance(obj,str) and obj.startswith(str(olddir)+os.sep):
                return str(newdir/Path(obj).name)
            return obj
        data = relocate(data)
        data["summary"].update(requested_output=str(out), output_redirected=paths["docx"] != out,
                               output_docx=str(paths["docx"]), output_pdf=base["pdf"])
        data.update(docx=str(paths["docx"]),pdf=base["pdf"],log=str(newdir/"build.json"),
                    optimization_images=[preview["path"],restore["path"]])
        trace = data["trace"]
        trace.update(source_digest=signature(source),requested_output=str(out),pdf_requested=bool(base["pdf"]))
        if not base["pdf"]:
            trace.pop("pdf_digest",None)
        opt.recommend(data)
        n = issue["page"]
        summary = data["optimization"] = dict(status="verified",scheme=args.apply,issue=key,
            changes=changes,preview=preview,restore=restore,base_run=original,active_run=newdir.name,
            before_pages=base["pages"],pages=data["pages"],before_ratio=issue["bottom_blank_ratio"],
            after_ratio=trace["flow"][min(n,data["pages"])-1]["bottom_blank_ratio"],
            undo_argv=opt.argv(md,out)+["--undo","--agent"],switch_argv=result["alternatives"],
            interval=interval_stats(base,data,issue,changes),
            selected_attempt=next(i for i,a in enumerate(result["attempts"],1) if a["changes"] is changes),
            attempts=result["attempts"])
        history.atomic(staged/"build.json",data)
        if switch:
            records.pop()
        records.append(dict(base=original,active=newdir.name,issue=key,scheme=args.apply,original=pack(saved)))
        pointer = encode(dict(run=newdir.name,source=str(md),output=str(out),actual_output=str(paths["docx"])))
        after.update(build=pointer,review=pointer,state=encode(state))
        with history.locked(parent):
            verify(base,saved,paths)
            if newdir.exists() or history.linked(newdir):
                raise ValueError("运行目录已存在，请重试")
            staged.rename(newdir)
            try:
                commit(parent,paths,files,after)
            except BaseException:
                if not (parent/"publication.json").exists():
                    newdir.rename(staged)
                raise
        return summary


def execute(args,build,mode,shell):
    result = dict(command="optimize",attempts=[],diagnostics=[])
    try:
        with ExitStack() as stack:
            summary = run(args,build,stack,result)
        result.update(status="ok",exit_code=0,optimization=summary,
                      review=dict(status="pending",recommended_images_to_view=[summary["preview"]["path"]]))
    except (BuildError,ImportError,RuntimeError,*history.INVALID) as exc:
        code = getattr(exc,"code","E114")
        result.update(status="error",exit_code=1,diagnostics=[dict(code=code,severity="error",
                      category="environment" if code=="E205" else "optimization",message=str(exc))])
    if mode=="json":
        print(json.dumps(result,ensure_ascii=False,default=str))
    elif result["exit_code"]:
        print(code,str(result["diagnostics"][0]["message"]))
        for argv in result.get("alternatives",[]):
            print(shell(argv))
    else:
        if result.get("output_redirected"):
            print("实际输出（已另存）", result["output_docx"], result["output_pdf"] or "")
        print("方案",summary["scheme"],"已撤回" if args.undo else "已验证","共",summary["pages"],"页")
        if not args.undo:
            for change in summary["changes"]:
                print(f"{change['figure']} 高度 {change['actual_delta_cm']:+.3f} cm")
            print(f"原稿 {summary['before_pages']} 页，留白 {summary['before_ratio']:.1%} → {summary['after_ratio']:.1%}")
            span = summary.get("interval")
            if span:
                a, b = span["before"], span["after"]
                print(f"连续正文最大留白 {a['peak']:.1%} → {b['peak']:.1%}，累计 {a['total']:.2f} → {b['total']:.2f} 页")
                for edge in span["boundaries"]:
                    if edge["before"] != edge["after"] and None not in (edge["before"], edge["after"]):
                        print(f"保留分页 P{edge['old_page']} → P{edge['page']}，留白 {edge['before']:.1%} → {edge['after']:.1%}，请复核")
        print("待复核",summary["preview"]["path"])
        for argv in summary.get("switch_argv",[]):
            print("切换",shell(argv))
        if summary.get("undo_argv"):
            print("撤回",shell(summary["undo_argv"]))
    return result["exit_code"]
