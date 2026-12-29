"""One build result for the terminal, agent, JSON output and detailed log."""
import json
import sys
import tempfile
import time
from pathlib import Path


if __package__:
    from . import history, review_config
else:
    import history
    import review_config


class BuildError(Exception):
    def __init__(self, code, message, **location):
        self.location = location
        super().__init__(message)
        self.code = code


class Result:
    def __init__(self, command, review=False):
        self.command = command
        self.docx = self.pdf = self.pages = self.renderer = None
        self.source = {}
        self.counts = {}
        self.features = {}
        self.cache = {}
        self.review = {"status": "not_run" if review else "not_requested",
                       "overviews": [], "details": [], "flagged_pages": [], "recommended_images_to_view": []}
        self.diagnostics = []
        self.log = None
        self.trace = {}
        self.layout = {}  # Only used to match semantic paragraphs in the PDF.
        self.started = time.monotonic()

    def issue(self, code, message, severity=None, **location):
        severity = review_config.level(self.layout, code, severity)
        if severity == "off":
            return
        severity = severity or ("error" if code.startswith("E") else "warning")
        category = {"1": "source", "2": "profile", "4": "render"}.get(code[1:2], "build")
        if code == "E205":
            category = "environment"
        if code == "I117":
            category = "profile"
        if code in ("I313", "I316") or code in review_config.LAYOUT_WARNINGS:
            category = "layout"
        if code in ("E101", "E105"):
            location.setdefault("subtype", "invalid_input" if code == "E101" else "invalid_reference")
        location.setdefault("actionable", severity != "info" or code == "W115")
        self.diagnostics.append(dict(severity=severity, code=code, category=category, message=message, **location))

    def start_log(self, output):
        # An old or concurrent run must never supply this run's previews.
        try:
            parent = history.root(output)
            history.check_root(parent)
            parent.mkdir(parents=True, exist_ok=True)
            self.log = Path(tempfile.mkdtemp(dir=parent, prefix="run-")) / "build.json"
        except OSError as exc:
            self.issue("W304", f"无法创建构建目录，请检查输出目录权限。{exc}")

    def summary(self):
        items = self.diagnostics
        counts = {level + "s": sum(d["severity"] == level for d in items)
                  for level in ("error", "warning", "info")}
        counts["actionable_warnings"] = sum(d["severity"] == "warning" and d["actionable"] for d in items)
        counts.update(checks_complete=self.layout.get("checks_complete", False),
                      missing_images=sum(d.get("subtype") == "missing_image" for d in items),
                      duplicate_anchors=sum(d.get("subtype") == "duplicate_anchor" for d in items),
                      unresolved_refs=sum(d.get("subtype") == "unresolved_ref" for d in items))
        if self.command == "build":
            requested = self.trace.get("requested_output")
            state = self.cache.get("toc", "none")
            populated = state in ("word", "compatibility") and self.cache.get("status") == "cached"
            counts.update(toc_state=state, toc_populated=populated,
                          docx_ready_as_is=bool(self.docx and not counts["errors"] and
                              self.cache.get("status") != "uncached" and (state == "none" or populated)),
                          requested_output=requested, output_docx=self.docx, output_pdf=self.pdf,
                          output_redirected=bool(self.docx and requested and Path(requested) != self.docx))
        for key in ("recommended_truncated", "all_issue_images_count"):
            if key in self.review:
                counts[key] = self.review[key]
        return counts

    def finish(self, code, mode="text"):
        status = "ok" if code == 0 else "error"
        if code and self.command == "build" and self.docx:
            status = "partial"
        self.diagnostics.sort(key=lambda d: (d["severity"] != "error", d["severity"] == "info",
                                             d.get("priority", "P1"), d["code"] != "W309"))
        page_map = self.review.get("page_map", {})
        for issue in self.diagnostics:
            page = page_map.get(str(issue.get("page")), {})
            if page:
                crop = next((c for c in page["crops"] if c["code"] == issue["code"]
                             and c["bbox_pt"] == issue.get("bbox_pt")), None)
                path = crop["path"] if crop else page.get("detail") or page.get("overview")
                if path:
                    issue.setdefault("artifact_path", path)
            if issue["actionable"] and ("page" in issue or "line" in issue):
                issue.setdefault("suggested_fix", issue["message"].rstrip("。").rsplit("。", 1)[-1] + "。")
        data = dict(schema_version=1, command=self.command, status=status, exit_code=code,
                    summary=self.summary(), diagnostics=self.diagnostics)
        if self.layout.get("objects"):
            data["objects"] = self.layout["objects"]
        if self.command == "sync":
            data.update(changes=self.layout.get("changes", []), output=self.layout.get("sync_output"))
        if self.layout.get("project_config"):
            data["project_config"] = self.layout["project_config"]
        if self.layout.get("selection"):
            data["profile"] = self.layout["selection"]
        if self.layout.get("cover_summary"):
            data["cover"] = self.layout["cover_summary"]
        if self.source:
            data["source"] = self.source
        if "mermaid" in self.trace:
            data["mermaid"] = self.trace["mermaid"]
        if self.features:
            data["features"] = self.features
        if self.cache:
            data["page_cache"] = self.cache
        self.review.setdefault("table_review", dict(status="not_run"))
        if self.command == "check":
            data["table_review"] = self.review["table_review"]
        if self.command not in ("check", "sync"):
            data.update(docx=self.docx, pdf=self.pdf, pages=self.pages, counts=self.counts,
                        renderer=self.renderer, review=self.review, log=self.log)
        if self.log:
            self.trace["elapsed_seconds"] = round(time.monotonic() - self.started, 3)
            try:
                history.publish(self.log, dict(data, trace=self.trace))
            except OSError as exc:
                if not self.log.is_file():
                    self.log = data["log"] = None
                self.issue("W304", f"无法写入日志或最新指针，请检查权限和剩余空间。{exc}")
                data["summary"] = self.summary()
        if mode == "json":
            print(json.dumps(data, ensure_ascii=False, default=str))
        else:
            self._print(status, mode == "agent")
        return code

    def _print(self, status, agent):
        if self.command == "build" and self.docx:
            if self.summary()["output_redirected"]:
                print("实际输出（已另存）", self.docx, self.pdf or "")
            if self.cache.get("toc") == "pending":
                print("注意　DOCX 目录为空域。请在 Word 中按 F9 更新整个目录并保存，或用 --page-cache libreoffice 重建。")
            elif self.cache.get("toc") == "compatibility" and not self.summary()["toc_populated"]:
                print("注意　DOCX 兼容目录的页码未填充，请更新域并保存。")
        if agent:
            suffix = " WITH WARNINGS" if status == "ok" and any(
                d["severity"] == "warning" for d in self.diagnostics) else ""
            print(f"{self.command.upper()} {status.upper()}{suffix}")
            stats = self.summary()
            print("errors={errors} warnings={warnings} infos={infos} actionable_warnings={actionable_warnings}".format(**stats))
        elif self.source:
            print("文件：{path}　汉字 {characters} 字　标题 {headings} 个　表格 {tables} 个　"
                  "图片 {images} 张　表题 {captions} 个".format(**self.source))
        if self.layout.get("project_config"):
            print("项目配置：", self.layout["project_config"])
        if self.layout.get("selection"):
            print("模板", self.layout["selection"]["scope"], self.layout["selection"]["name"], self.layout["selection"]["path"])
        if self.command == "sync":
            for change in self.layout.get("changes", []):
                print("第 {line} 行第 {column} 列　{before} → {after}".format(**change))
            if self.layout.get("sync_output"):
                print("已保存", self.layout["sync_output"])
            else:
                print("未写入文件。")
        if self.docx and self.command == "cover":
            print("DOCX", self.docx)
        if self.docx and self.command == "build":
            if not agent:
                print("DOCX 结构检查通过，数学对象 {equations}，绘图 {figures}，表格 {tables}".format(**self.counts))
            print(f"DOCX: {self.docx}")
        if self.pdf:
            print(f"PDF: {self.pdf}")
        summary = []
        if self.source.get("mermaid"):
            themes = dict.fromkeys(row["theme"] for row in self.trace["mermaid"]["diagrams"])
            summary.append(f"Mermaid: {self.source['mermaid']} ({', '.join(themes)})")
        if self.pages is not None:
            summary.append(f"pages: {self.pages}")
        if agent:
            summary.extend(f"{key}: {value}" for key, value in self.counts.items())
            summary.extend(f"{key}: {value}" for key, value in self.features.items() if value)
        if self.renderer:
            summary.append("renderer: {name} {version}".format(**self.renderer))
        if self.cache:
            summary.append(f"page_cache: {self.cache.get('renderer', 'uncached')} {self.cache['count']}")
        if summary:
            print(" | ".join(summary))
        if self.docx and self.command in ("build", "cover"):
            state = self.review["status"]
            note = "待查看" if state in ("ready", "warnings") else "未执行页面视觉复核"
            if self.review.get("reused_pages") and not self.review.get("pending_pages"):
                note = "所有页面均沿用已确认的复核"
            print(f"review: {state} ({note})")
        coverage = self.review.get("table_review") or {}
        if coverage.get("status") == "partial":
            for table in coverage["tables"]:
                if table["unknown"]:
                    print(f"表 {table['table']} 实测 {table['measured_cells']}/{table['total_cells']} 格，"
                          f"{'、'.join(table['unknown'][:3])}，请人工核对。")
        reused = set(self.review.get("reused_pages", ()))
        requested = set(self.trace.get("requested_pages", ()))
        if "previous_review" in self.layout and "pending_pages" in self.review:
            print("changed: {} | reused: {} | pending: {} | removed: {}".format(
                self.review["changed_pages"], len(reused), self.review["pending_pages"], self.review["removed_pages"]))
            if self.review.get("page_shift") or self.review.get("new_pages"):
                print("new: {} | page_shift: {}".format(self.review["new_pages"], self.review["page_shift"]))
        context = set(self.review.get("context_pages", []))
        hidden_pages = reused - context
        for item in self.review["overviews"]:
            if all(n in hidden_pages for n in range(item["first_page"], item["last_page"] + 1)):
                continue
            print(f"preview: {item['path']}")
        limited = agent and self.review.get("recommended_truncated")
        recommended = set(self.review["recommended_images_to_view"])
        if limited:
            print("已选取代表图，完整问题图见日志 review.page_map。")
        for item in self.review["details"]:
            if limited and item["path"] not in recommended:
                continue
            if item["page"] in hidden_pages and item["page"] not in requested:
                continue
            print("page {page}: {path}".format(**item))
        grouped = set()
        printed = {d["path"] for d in self.review["details"]}
        unlocated = set()
        if agent and self.review["overviews"]:
            print("图例　红底页码有关联诊断，绿字页码未标记，均需核对。橙框为诊断范围，蓝虚线为版心，纸边红框提示裁切。"
                  "表内黄框 2 行、红框至少 3 行，紫色 F 为短公式同排风险。")
            for issue in self.diagnostics:
                if "fragment" in issue.get("triggered_by", []):
                    print(issue["code"], issue["message"])
            for table in coverage.get("tables", []):
                num = table["table"]
                missing = table.get("unlocated", [])
                if missing:
                    unlocated.add(num)
                    cells = "、".join(f"第 {m['row']} 行第 {m['column']} 列" for m in missing[:3])
                    print(f"表 {num}  W317 未定位 {len(missing)} 格，{cells}。请按日志逐格复核。")
                for page, row in table.get("pages", {}).items():
                    grouped.add(num)
                    if int(page) in hidden_pages:
                        continue
                    print(f"表 {num}  第 {page} 页  全表已测 {table['measured_cells']}/{table['total_cells']} 格"
                          f"  未测 {table['total_cells']-table['measured_cells']} 格")
                    counts = row["line_counts"]
                    if counts:
                        dist = "，".join(f"{k} 行 {counts[k]} 格" for k in sorted(counts, key=int))
                        print(f"W322  本页自然折行 {sum(counts.values())} 格，{dist}。请查看高清图，允许改写时精简并重建。")
                    if row["risk_cells"]:
                        print(f"W317  本页短公式与说明同排风险 {row['risk_cells']} 格")
                    if row["path"] not in printed:
                        print("待查看 ", row["path"])
                        printed.add(row["path"])
                    if row["crop_fallback"]:
                        print("裁剪失败，请查看高清整页。")
        # Limit repeated source diagnostics, but always locate every flagged page.
        repeated = {}
        hidden = 0
        for issue in self.diagnostics:
            if issue.get("table") in unlocated and issue["code"] == "W317" and not issue.get("page"):
                continue
            if issue.get("table") in grouped and issue["code"] in ("W317", "W322") and issue.get("artifact_paths"):
                continue
            if agent and issue.get("page") in hidden_pages and issue["code"] in review_config.LAYOUT_WARNINGS:
                continue
            if agent and self.log and issue["code"] in ("W101", "E101"):
                key = issue["code"]
                repeated[key] = repeated.get(key, 0) + 1
                if repeated[key] > 5:
                    hidden += 1
                    continue
            location = "".join(f" | {key} {issue[key]}" for key in ("line", "page") if key in issue)
            msg = issue["message"]
            if issue.get("tail_text") and issue.get("edge") == "右":
                msg += f" 行尾“{issue['tail_text']}”"
            elif issue.get("nearby"):
                nearby = issue["nearby"]
                if len(nearby) > 38:
                    nearby = "…" + nearby[-38:] if issue.get("edge") == "右" else nearby[:38] + "…"
                msg += f" 附近文字“{nearby}”"
            if agent and self.log:
                msg = " ".join(msg.split())
                if len(msg) > 220:
                    msg = msg[:217] + "..."
            stream = sys.stderr if issue["severity"] == "error" and not agent else sys.stdout
            level = "提示 " if issue["severity"] == "info" else ""
            if issue["category"] in ("source", "layout"):
                level = ("原稿" if issue["category"] == "source" else "版式") + level.strip() + " "
            print(f"{issue['code']}{location} | {level}{msg}", file=stream)
            if issue.get("schemes"):
                from mdreport import shell_command
                for plan in issue["schemes"]:
                    changes = "、".join(f"{c['figure']} {c['delta_cm']:+.2f} cm" for c in plan["changes"])
                    print(f"方案 {plan['scheme']} 估算 {changes}", file=stream)
                    print(shell_command(plan["apply_argv"]), file=stream)
            elif issue.get("unavailable_reason"):
                print(issue["unavailable_reason"], file=stream)
            if issue.get("suggested_yaml"):
                print("建议合并到项目配置：\n" + issue["suggested_yaml"], file=stream)
            for path in issue.get("artifact_paths", []):
                if path not in printed:
                    print(f"crop: {path}", file=stream)
                    printed.add(path)
            if "bbox_pt" in issue:
                record = self.review.get("page_map", {}).get(str(issue["page"]), {})
                for crop in record.get("crops", []):
                    if crop["code"] == issue["code"] and crop["bbox_pt"] == issue["bbox_pt"]:
                        if crop["path"] not in printed and (not limited or crop["path"] in recommended):
                            print(f"crop: {crop['path']}", file=stream)
                            printed.add(crop["path"])
                        break
        if hidden:
            print(f"另有 {hidden} 条源文件诊断，详见日志。")
        if self.log and (not agent or self.diagnostics or self.review.get("page_map")):
            print(f"log: {self.log}")
