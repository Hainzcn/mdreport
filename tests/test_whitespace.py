"""Review defaults, threshold boundaries, page pairs and diagnostic levels."""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src import mdreport, review_config

try:
    import pymupdf
except ImportError:
    pymupdf = None
else:
    from src import page_review, pagination


class Preferences(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.user = self.root / "个人.yaml"
        env = patch.dict(os.environ, MDREPORT_CONFIG=str(self.user))
        env.start()
        self.addCleanup(env.stop)

    def test_nested_overrides_and_defaults(self):
        self.user.write_text("review:\n  pages_per_sheet: 5\n  whitespace: {check_first_page: false}\n"
                             "  severity: {W307: info, W320: off}", encoding="utf8")
        (self.root/"base.yaml").write_text("extends: academic\nreview:\n  whitespace: {bottom_blank_ratio: 0.42}\n"
                                           "  severity: {W320: default}", encoding="utf8")
        project = self.root/"custom.yaml"
        project.write_text("extends: base.yaml\nreview:\n  whitespace: {severe_blank_ratio: 0.65}\n"
                           "  severity: {W303: info}", encoding="utf8")
        profile = mdreport.configured_profile(project)
        cfg = profile["review"]
        self.assertEqual(cfg["pages_per_sheet"], 5)
        self.assertEqual(cfg["whitespace"], dict(review_config.DEFAULTS["whitespace"], check_first_page=False,
                                                 bottom_blank_ratio=.42, figure_bottom_blank_ratio=.42, severe_blank_ratio=.65))
        self.assertEqual(cfg["severity"], {"W320":"default", "W307":"info", "W303":"info"})
        self.assertEqual(profile["user_config"], str(self.user.resolve()))
        self.assertEqual(profile["raw"]["reference"]["file"].name, "academic.docx")
        self.assertEqual(mdreport.configured_profile(mdreport.DEFAULT_PROFILE)["review"]["severity"]["W320"], "off")
        with patch.dict(os.environ, MDREPORT_CONFIG="off"):
            self.assertEqual(mdreport.configured_profile(mdreport.DEFAULT_PROFILE)["review"], review_config.DEFAULTS)

    def test_doctor_resolves_effective_values(self):
        self.user.write_text("review: {overflow: {object_pt: 6}}\nmermaid: {profiles: {default: forest}}", encoding="utf8")
        with redirect_stdout(io.StringIO()) as stream:
            status = mdreport.cmd_doctor(mdreport.DEFAULT_PROFILE, as_json=True)
        data = json.loads(stream.getvalue())
        self.assertEqual(status, 0)
        self.assertEqual(data["user_config"], str(self.user.resolve()))
        self.assertEqual(data["review_settings"]["overflow"], {"object_pt": 6, "text_pt": 4, "libreoffice_text_pt": 6})
        self.assertEqual(data["mermaid_theme"], "forest")
        self.assertIn("colorful", data["mermaid_themes"])

    def test_implicit_user_file_only(self):
        with patch.object(Path, "home", return_value=self.root), patch.dict(os.environ, MDREPORT_CONFIG=""):
            path = self.root/".mdreport/config.yaml"
            self.assertIsNone(mdreport.configured_profile(mdreport.DEFAULT_PROFILE)["user_config"])
            self.assertFalse(path.parent.exists())
            path.parent.mkdir()
            path.write_text("review: {quality: low}", encoding="utf8")
            self.assertEqual(mdreport.configured_profile(mdreport.DEFAULT_PROFILE)["review"]["quality"], "low")

    def test_invalid_user_and_project(self):
        for bad in ("pandoc: {extra_args: []}", "review: []", "review: {unknown: 2}",
                    "review: {equations: {min_gap_pt: .inf}}", "review: {overflow: {text_pt: -1}}",
                    "review: {severity: {E201: off}}", "review: {severity: {W320: error}}"):
            with self.subTest(bad=bad), self.assertRaises(mdreport.BuildError) as ctx:
                self.user.write_text(bad, encoding="utf8")
                mdreport.configured_profile(mdreport.DEFAULT_PROFILE)
            self.assertEqual(ctx.exception.code, "E201")
        for bad in ("enabled: 1", "bottom_blank_ratio: true", "bottom_blank_ratio: .nan",
                    "bottom_blank_ratio: 55", "severe_blank_ratio: 0.2", "last_page_blank_ratio: -1",
                    "ignore_cover: 'false'", "bad_key: true"):
            with self.subTest(bad=bad), self.assertRaises(mdreport.BuildError) as ctx:
                self.user.write_text("extends: default\nreview: {whitespace: {" + bad + "}}", encoding="utf8")
                mdreport.load_profile(self.user)
            self.assertEqual(ctx.exception.code, "E201")

    def test_only_layout_warnings_can_be_overridden(self):
        result = mdreport.Result("build")
        result.layout["review_settings"] = review_config.resolve({"severity": {"W310": "info", "W312": "off"}})
        for code in ("W310", "W312", "W315", "E101"):
            result.issue(code, "test")
        self.assertEqual([(d["code"], d["severity"], d["actionable"]) for d in result.diagnostics],
                         [("W310","info",False), ("W315","warning",True), ("E101","error",True)])


@unittest.skipUnless(pymupdf, "Requires PyMuPDF")
class Space(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.layout = dict(margins=(50,50,50,50))

    @staticmethod
    def pages(ratios):
        doc = pymupdf.open()
        for n, ratio in enumerate(ratios):
            page = doc.new_page(width=400, height=600)
            page.insert_text((200,585), f"Page {n+1}")
            if ratio is not None:
                page.draw_rect((70,60,310,550-ratio*500), color=None, fill=(0,0,0))
        return doc

    def test_exact_boundary_severe_and_blank(self):
        ratios = [.55, .552, .75, .752, None, .75]
        with self.pages(ratios) as doc:
            hits = pagination.inspect_pages(doc, self.layout)
            self.assertEqual(self.layout["bottom_blank_ratios"], ratios)
            self.assertEqual({(i["code"], i["page"]) for i in hits},
                             {("W320",2), ("W320",3), ("W320",4), ("W303",5)})
            self.assertEqual([i["page"] for i in hits if i.get("severe")], [4])
            self.assertEqual([i["priority"] for i in hits if i["code"]=="W320"], ["P1","P2","P2"])
            self.layout["review_settings"] = review_config.resolve({"whitespace": {"enabled": False}})
            self.assertEqual([i["code"] for i in pagination.inspect_pages(doc,self.layout)], ["W303"])

    def test_single_first_last_and_thresholds(self):
        with self.pages([.82]) as doc:
            self.assertFalse(pagination.inspect_pages(doc, self.layout))
            self.layout["review_settings"] = review_config.resolve({"whitespace":{"check_single_page":True}})
            hit, = pagination.inspect_pages(doc, self.layout)
            self.assertEqual(hit["code"], "W301")
            self.assertNotIn("context_page", hit)
        with self.pages([.85, .48, .74]) as doc:
            self.layout["review_settings"] = review_config.resolve({"whitespace":dict(
                check_first_page=False, bottom_blank_ratio=.45, last_page_blank_ratio=.72)})
            middle, last = pagination.inspect_pages(doc, self.layout)
            self.assertEqual((middle["page"],middle["related_page"],middle["threshold"]), (2,3,.45))
            self.assertEqual((last["code"], last["threshold"], last["context_page"]), ("W301",.72,2))

    def test_cover_and_toc_require_evidence(self):
        with self.pages([None,None,None,.2]) as doc:
            doc[0].insert_text((70,80), "My Report\nAuthor: Test")
            doc[1].insert_text((70,80), "目录", fontname="china-s")
            doc[1].insert_text((70,110), "Methods .... 3")
            doc[2].insert_text((70,80), "Methods .... 3\nActual body text")
            self.layout.update(report_title="My Report", paragraphs=[dict(kind="title",text="My Report"),
                               dict(kind="info",text="Author: Test")], toc=[(1,"Methods","x")])
            self.assertEqual([i["page"] for i in pagination.inspect_pages(doc,self.layout)], [3])
            self.layout["review_settings"] = review_config.resolve({"whitespace":dict(ignore_cover=False,ignore_toc=False)})
            self.assertEqual([i["page"] for i in pagination.inspect_pages(doc,self.layout)], [1,2,3])

    def test_explicit_breaks_and_sections(self):
        with self.pages([None,None,.2]) as doc:
            doc[0].insert_text((70,80), "first paragraph")
            doc[1].insert_text((70,80), "second paragraph")
            doc[2].set_rotation(90)
            self.layout.update(explicit_breaks=[("first paragraph","second paragraph")])
            issues = pagination.inspect_pages(doc, self.layout)
            self.assertEqual([(d["reason"],d["severity"]) for d in issues if d["code"]=="W320"],
                             [("explicit_break","info"),("section","info")])
            self.layout["review_settings"] = review_config.resolve({"whitespace":{"downgrade_explicit_breaks":False}})
            self.assertFalse(any(d.get("severity")=="info" for d in pagination.inspect_pages(doc,self.layout)))

    def test_repeated_boundary_text_does_not_silence_other_pages(self):
        with self.pages([None,None,None,.1]) as doc:
            for i in (0,1):
                doc[i].insert_text((70,80), "Repeated label")
            doc[2].insert_text((70,80), "After break")
            self.layout.update(explicit_breaks=[("Repeated label","After break")])
            hits = pagination.inspect_pages(doc, self.layout)
            self.assertEqual([i["page"] for i in hits if i.get("reason")=="explicit_break"], [2])

    def test_paired_evidence_and_severity_changes(self):
        with self.pages([.6,.2]) as doc:
            index = {}
            _, details, hits = page_review.make_previews(doc,self.root,[], self.layout,index=index)
            hit, = hits
            self.assertEqual(hit["next_object_type"],"figure")
            self.assertEqual(index["page_map"]["1"]["bottom_blank_ratio"], .6)
            self.assertEqual([d["page"] for d in details], [1,2])
            self.assertTrue(all(d["path"] in index["recommended_images_to_view"] for d in details))
            self.layout.update(previous_review=index["page_map"],reviewed_pages="all")
            for level in ("info","off"):
                self.layout["review_settings"] = review_config.resolve({"severity":{"W320":level}})
                _, details, hits = page_review.make_previews(doc,self.root,[],self.layout,index=index)
                self.assertFalse(details)
                self.assertEqual(len(hits),int(level=="info"))
                self.assertEqual(index["pending_pages"], [1,2])

    def test_changed_neighbour_keeps_both_images_visible(self):
        with self.pages([.63, .2]) as doc:
            index = {}
            page_review.make_previews(doc, self.root, [], self.layout, index=index)
            self.layout.update(previous_review=index["page_map"], reviewed_pages="all")
            doc[1].insert_text((90, 120), "updated chart", color=(1,1,1))
            _, details, _ = page_review.make_previews(doc, self.root, [], self.layout, index=index)
            self.assertEqual(index["pending_pages"], [2])
            self.assertEqual(index["context_pages"], [1])
            self.assertTrue(all(d["path"] in index["recommended_images_to_view"] for d in details))

    def test_table_cue_and_first_page_override(self):
        with self.pages([.67, None]) as doc:
            doc[1].insert_text((80, 90), "Table 1. Values")
            doc[1].draw_rect((70, 100, 310, 450))
            self.layout["table_captions"] = ["Table 1. Values"]
            hit, = pagination.inspect_pages(doc, self.layout)
            self.assertEqual(hit["next_object_type"], "table")
            self.assertIn("表格", hit["suggested_fix"])
            self.layout["review_settings"] = review_config.resolve({"whitespace": {"check_first_page": False}})
            self.assertFalse(pagination.inspect_pages(doc, self.layout))

    def test_quarter_page_threshold_and_section(self):
        settings = review_config.resolve()
        rows = [dict(body_pt=[0,0,500,700], skip=None, landscape=False, heading="",
                     first=first, bottom_blank_ratio=.25) for first in ("unknown","figure")]
        fig = dict(page=2, bbox_pt=[0,0,300,300], block_bottom_pt=315,
                   actual_height_cm=10, base_height_cm=10, adjustable=True)
        def check():
            return list(pagination._spacing_issues(rows,{"figure_sizes":[fig]},settings["whitespace"]))
        self.assertFalse(check())
        for value in (.254,.2937):
            rows[0]["bottom_blank_ratio"] = value
            hit, = check()
            self.assertEqual((hit["code"],hit["page"],hit["threshold"]), ("W320",1,.25))
        rows[1]["landscape"] = True
        self.assertFalse(check())

    def test_figure_gap_and_compatibility(self):
        from src import optimization
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=600)
            page.draw_rect((70,60,330,375),color=None,fill=(0,0,0))
            pix = page.get_pixmap(clip=(70,60,330,245))
            second = doc.new_page(width=400,height=600)
            second.insert_image((70,50,330,235),pixmap=pix)
            second.insert_text((80,440),"Text")
            fig = dict(id="f",line=5,figure="f",adjustable=True,section=1,
                       actual_width_cm=260/optimization.PT,actual_height_cm=185/optimization.PT,
                       base_height_cm=185/optimization.PT,max_height_cm=12)
            self.layout.update(figure_sizes=[fig], review_settings=review_config.resolve())
            issue, = pagination.inspect_pages(doc,self.layout)
            self.assertEqual((issue["threshold"],issue["deficit_pt"]),(.25,10))
            optimization.propose(issue,self.layout)
            self.assertEqual(issue["recommended_order"],["A"])
            self.assertAlmostEqual(issue["suggested_scale_ratio"],1-18/185,places=4)
            self.layout["review_settings"] = review_config.resolve({"whitespace":{"bottom_blank_ratio":.55}})
            self.assertEqual(pagination.inspect_pages(doc,self.layout),[])

    def test_overflow_context_and_bounded_images(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=600)
            text = "tail" * 7
            width = pymupdf.get_text_length(text)
            page.insert_text((349-width,80),text+"      ")
            page.insert_text((355-width,100),text+"   ")
            issue, = pagination.inspect_pages(doc,self.layout)
            self.assertEqual((issue["tail_text"],issue["span_type"]),(text[-22:],"text"))
            self.assertTrue(issue["trailing_space_trimmed"])
            self.layout["render_engine"] = "LibreOffice"
            self.assertEqual(pagination.inspect_pages(doc,self.layout),[])
            for i in range(23):
                page.insert_text((366-width,120+15*i),text)
            index = {}
            _,details,_ = page_review.make_previews(doc,self.root,[],self.layout,index=index)
            self.assertTrue(index["recommended_truncated"])
            self.assertEqual(len(details[0]["crops"]),23)
            self.assertEqual(len(index["recommended_images_to_view"]),3)
            self.assertEqual(index["all_issue_images_count"],24)

    def test_equation_and_overflow_limits(self):
        with self.pages([.3]) as doc:
            doc[0].insert_text((43,180), "near margin")
            self.assertEqual([i["code"] for i in pagination.inspect_pages(doc,self.layout)], ["W307"])
            limits = review_config.resolve({"overflow":{"text_pt":8}, "equations":{"center_offset_pt":10}})
            self.layout["review_settings"] = limits
            self.assertFalse(pagination.inspect_pages(doc,self.layout))
        lines = [(pymupdf.Rect(157,100,257,120),"y=2"),(pymupdf.Rect(330,100,350,120),"(1)")]
        for setting, expected in ((review_config.DEFAULTS,1),(limits,0)):
            results = pagination._equation_rows(lines,pymupdf.Rect(50,50,350,550),1,
                      {"(1)":dict(label="(1)",split=False)},[],setting["equations"])
            self.assertEqual(len(list(results)),expected)

    def test_build_with_profile_and_log(self):
        md = self.root/"test.md"
        md.write_text("# Test\n\nParagraph",encoding="utf8")
        profile = self.root/"custom.yaml"
        profile.write_text("extends: default\nreview: {quality: low, whitespace: {bottom_blank_ratio: 0.42}}",
                           encoding="utf8")
        def render(result, work):
            with self.pages([.48,.15]) as doc:
                doc.save(work/"preview.pdf")
            return work/"preview.pdf"
        for level in ("warning","info","off"):
            user = self.root/"user.yaml"
            user.write_text("review: {severity: {W320: "+level+"}}",encoding="utf8")
            with patch.dict(os.environ,MDREPORT_CONFIG=str(user)), patch("rendering._choose_pdf",side_effect=render), \
                    redirect_stdout(io.StringIO()) as stream:
                status = mdreport.cmd_build(md,md.with_suffix(".docx"),profile_path=profile,review=True,mode="json",
                                            options={"review_quality":"standard"})
            self.assertEqual(status,0)
            data = json.loads(stream.getvalue())
            log = json.loads(Path(data["log"]).read_text(encoding="utf8"))
            self.assertEqual(log["trace"]["review_settings"]["quality"],"standard")
            self.assertEqual(data["review"]["status"],"warnings" if level=="warning" else "ready")
            self.assertEqual(data["review"]["flagged_pages"],[1,2] if level=="warning" else [])
            self.assertEqual(data["summary"]["actionable_warnings"],int(level=="warning"))
            if level != "off":
                item, = data["diagnostics"]
                self.assertEqual((item["category"],item["threshold"],item["severity"]),("layout",.42,level))
                self.assertTrue(Path(item["artifact_path"]).is_file())
            else:
                self.assertFalse(data["diagnostics"])
