"""Regression cases for the environment gate, physical rows and reversible trial builds."""
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from src import mdreport
import environment
import history
import optimization
import review_config
import source_checks
import transactions
import install

try:
    import pymupdf
    import page_review
except ImportError:
    pymupdf = None


class Workspace(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory(prefix="mdr 测试 ")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.md = self.root/"报告.md"
        self.out = self.md.with_suffix(".docx")
        self.md.write_text("# 报告", encoding="utf8")


class Gate(Workspace):
    def test_no_office(self):
        self.out.write_bytes(b"existing")
        with patch("page_cache.word_available", return_value=False), patch("environment.word_registered",return_value=False), \
             patch("rendering.find_soffice",return_value=None), patch.object(mdreport,"run_pandoc") as pandoc:
            for kwargs in [{},dict(do_pdf=True),dict(review=True,options=dict(page_cache="off"))]:
                with redirect_stdout(io.StringIO()) as stream:
                    self.assertEqual(mdreport.cmd_build(self.md,self.out,mode="json",**kwargs),1)
                issue = json.loads(stream.getvalue())["diagnostics"][0]
                self.assertEqual((issue["code"],issue["category"]),("E205","environment"))
                self.assertEqual(self.out.read_bytes(),b"existing")
                self.assertFalse((history.root(self.out)/"latest_build.json").exists())
            pandoc.assert_not_called()
            with self.assertRaisesRegex(RuntimeError,"E205"), patch("install.command") as cmd:
                install.main()
            cmd.assert_not_called()
            with redirect_stdout(io.StringIO()) as stream:
                self.assertEqual(mdreport.cmd_doctor(mdreport.DEFAULT_PROFILE,True),1)
            self.assertFalse(any(json.loads(stream.getvalue())["ready"].values()))

    def test_missing_pywin32_and_toc_summary(self):
        import sys
        with patch("page_cache.word_available", return_value=False), patch("environment.word_registered",return_value=True), \
             patch("rendering.find_soffice",return_value="soffice"), patch("environment.probe",return_value={}), \
             redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(mdreport.cmd_doctor(mdreport.DEFAULT_PROFILE,True),0)
            data = json.loads(stream.getvalue())
            self.assertTrue(data["environment"]["engines"]["word"]["detected"])
            self.assertIn([sys.executable,"-m","pip","install","pywin32"],data["repair_argv"])
            self.md.write_text("# 测试\n\n## 结果\n\n内容",encoding="utf8")
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(mdreport.cmd_build(self.md,self.out,mode="agent",toc_depth=2),0)
            self.assertIn("DOCX 目录为空域",output.getvalue().splitlines()[0])
            self.assertIn(sys.executable,output.getvalue())
            with patch.object(mdreport, "render",return_value=0),redirect_stdout(io.StringIO()) as output:
                self.assertEqual(mdreport.cmd_build(self.md,self.out,mode="json",toc_depth=2,
                                                    options=dict(toc_fallback="libreoffice")),0)
            summary = json.loads(output.getvalue())["summary"]
            self.assertEqual(summary["toc_state"],"compatibility")
            self.assertFalse(summary["docx_ready_as_is"])

    def test_word_cache_failure_after_probe(self):
        self.md.write_text("# 文稿\n\n## 原理\n\n示例", encoding="utf8")
        with patch("environment.require"), patch("page_cache.word_available", return_value=True), \
             patch("page_cache.run_word",side_effect=RuntimeError("word")), \
             patch.object(mdreport, "render", return_value=0),redirect_stdout(io.StringIO()) as output:
            self.assertEqual(mdreport.cmd_build(self.md,self.out,mode="json",toc_depth=2,
                                                options=dict(toc_fallback="libreoffice")),0)
        self.assertEqual(json.loads(output.getvalue())["page_cache"]["toc"],"compatibility")
        with ZipFile(self.out) as doc:
            self.assertIn(b"PAGEREF ", doc.read("word/document.xml"))

    def test_cover_trial_values_are_read_from_verified_docx(self):
        self.md.write_text("# 标题\n\n## 结果\n\n示例",encoding="utf8")
        values = dict(author="Anon=Example", student_id="000012")
        def render(result, *args):
            result.trace["flow"] = [dict(page=1)]
            return 0
        with patch("environment.require"), patch.object(mdreport, "render", side_effect=render), \
             redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(mdreport.cmd_build(self.md,self.out,mode="json",review=True,
                options=dict(cover_enabled=True,cover_values=values)),0)
        result = json.loads(stream.getvalue())
        trace = history.read(Path(result["log"]))["trace"]
        self.assertNotIn(values["author"],json.dumps(trace))
        self.assertNotIn("cover_values", trace["build_options"]["options"])
        self.assertEqual(optimization.cover_values(self.out.read_bytes(), trace["cover_positions"]), values)

    def test_priority_explicit_and_timeout(self):
        with patch("page_cache.word_available",return_value=True),patch("rendering.find_soffice",return_value="soffice"), \
             patch("environment.probe",return_value={}) as probe:
            self.assertEqual(environment.inspect()["selected"],"word")
            probe.assert_called_once()
            self.assertEqual(environment.inspect("libreoffice")["selected"],"libreoffice")
            probe.side_effect = [TimeoutError("timeout"),{},TimeoutError("timeout")]
            self.assertEqual(environment.inspect()["selected"],"libreoffice")
            self.assertIsNone(environment.inspect("word")["selected"])

    def test_settings(self):
        self.assertEqual(review_config.resolve({"table":dict(warning_lines=3)})["table"]["severe_lines"], 4)
        for invalid in (dict(warning_lines=3,severe_lines=3),dict(severe_wrapped_cells=0),dict(severe_lines=True),
                        dict(enabled=1),dict(warning_lines=1)):
            with self.assertRaises(ValueError):
                review_config.resolve({"table":invalid})


@unittest.skipUnless(pymupdf,"Requires PyMuPDF")
class TableReview(Workspace):
    def test_joined_text_and_inline_math(self):
        # A single PDF text run spans two Word cells, then one mixed cell wraps.
        import pagination
        import table_review
        table = dict(number=1, widths=[2000, 2000, 2000],
                     rows=[["ID", "Col2", "Col3"], ["A", "Left", "Right"],
                           ["B", "valueH=0end", "ok"]],
                     cells=[[{}, {}, {}], [{}, {}, {}],
                            [{}, dict(formula=True, stacked_math=False), {}]])
        with pymupdf.open() as doc:
            page = doc.new_page(width=400, height=400)
            for x, y, value in [(55, 80, "ID"), (155, 80, "Col2"), (255, 80, "Col3"),
                                (55, 110, "A"), (226, 110, "Left     Right"),
                                (55, 160, "B"), (155, 140, "value"), (155, 160, "H=0"),
                                (155, 180, "end"), (255, 160, "ok")]:
                page.insert_text((x, y), value, fontsize=10)
            body = pymupdf.Rect(50, 50, 350, 350)
            lines = pagination._scan(page, body)[0]
            self.assertTrue(any(pagination._key(t) == "LeftRight" for _, t in lines))
            def run():
                layout = dict(tables=[table])
                issues = list(table_review.inspect(layout, {1: (body, lines)},
                              review_config.DEFAULTS["table"], pagination._key, doc))
                return layout["table_review"]["tables"][0], issues
            stats, issues = run()
            self.assertEqual((stats["measured_cells"], stats["unknown"]), (9, []))
            self.assertEqual([(i["code"], i["max_lines"]) for i in issues], [("W322", 3)])
            boxes = {c["column"]: c["boxes"]["1"] for c in stats["cells"] if c["row"] == 2}
            self.assertLess(boxes[2][2], 250)
            self.assertGreater(boxes[3][0], 250)
            table["cells"][2][1]["stacked_math"] = True
            stats, issues = run()
            self.assertEqual((stats["measured_cells"], issues), (8, []))
            self.assertIn("第 3 行第 2 列", stats["unknown"][0])
            # Even with identical concatenated text, the grid must agree.
            table["rows"][1] = ["A", "LeftR", "ight"]
            self.assertEqual(run()[0]["measured_cells"], 5)

    def sample(self, rows, manual=False, fallback=False):
        table = dict(number=1,widths=[3600,3600],line=4,rows=[["ID","Value"]],cells=[[{},{}]])
        with pymupdf.open() as doc:
            page = doc.new_page(width=460,height=580)
            for i,n in enumerate([1]+rows):
                key = "ID" if not i else "Row"+str(i)
                words = ["Value"] if not i else [f"text{i}-{j}" for j in range(n)]
                page.insert_text((60,80+i*80), key)
                page.insert_text((240,80+i*80), "\n".join(words))
                if i:
                    table["rows"].append([key,"".join(words)])
                    table["cells"].append([{},dict(segments=words if manual else [])])
            index = {}
            layout = dict(tables=[table],page_size=(460,580),margins=(50,50,50,50))
            with patch("page_review._crop",side_effect=RuntimeError() if fallback else page_review._crop):
                _,_,issues = page_review.make_previews(doc,self.root,[],layout,index=index)
            return [i for i in issues if i["code"] in ("W321","W322")],index

    def test_table_fragments_and_prose(self):
        import table_review, pagination
        opts = review_config.DEFAULTS["table"]
        key = pagination._key
        for left, right, expected in [("各100","nF","unit"),("设计（约","11 倍）","parenthesis"),
                                      ("模式","）","punctuation"),("控制电","路","single_character"),
                                      ("是否","否",None)]:
            parts = [(1,None,key(left)), (1,None,key(right))]
            hit = table_review._fragment(parts,{},opts,key)
            self.assertEqual(hit and hit["kind"],expected)
            self.assertIsNone(table_review._fragment(parts,dict(segments=[left,right]),opts,key))
        table = dict(number=1,widths=[2000,3000],rows=[["ID","Value"]])
        with pymupdf.open() as doc:
            page = doc.new_page(width=350,height=500)
            for i in range(4):
                page.insert_text((60,90+i*65),str(i) if i else "ID")
                page.insert_text((155,90+i*65),"普通说明\n自然换行" if i else "Value", fontname="china-s")
                if i:
                    table["rows"].append([str(i),"普通说明自然换行"])
            opts = dict(tables=[table],margins=(50,50,50,50))
            issue, = [d for d in pagination.inspect_pages(doc,opts) if d["code"]=="W321"]
            self.assertEqual(issue["severity"],"info")
            table["rows"].append(["4","100 nF"])
            page.insert_text((60,350),"4")
            page.insert_text((155,350),"100\nnF")
            issue, = [d for d in pagination.inspect_pages(doc,opts) if d["code"]=="W322"]
            self.assertEqual(issue["triggered_by"],["fragment"])
            self.assertIn("nF",issue["message"])

    def test_thresholds(self):
        for counts,code in [([1],None),([2],"W321"),([2,2],"W321"),([2,2,2],"W322"),
                            ([3],"W322"),([2,3,2],"W322")]:
            with self.subTest(counts=counts):
                issues,index = self.sample(counts)
                self.assertEqual([i["code"] for i in issues],[code] if code else [])
                self.assertEqual(index["table_review"]["status"],"measured")
                if code == "W322":
                    issue, = issues
                    self.assertEqual(issue["line"],6)
                    self.assertEqual(issue["measured_cells"],(len(counts)+1)*2)
                    self.assertGreater(issue["cells"][0]["boxes"]["1"][0],200)
                    self.assertIn(issue["artifact_path"],index["recommended_images_to_view"])
                    self.assertTrue(Path(issue["artifact_path"]).is_file())
                    self.assertEqual(len(issue["triggered_by"]),int(max(counts)>=3)+int(len(counts)>=3))

    def test_breaks_and_missing_crop(self):
        issues,index = self.sample([3],manual=True)
        self.assertEqual(issues,[])
        cell = index["table_review"]["tables"][0]["cells"][-1]
        self.assertEqual((cell["lines"],cell["total_lines"]),(1,3))
        issues,index = self.sample([3],fallback=True)
        self.assertTrue(issues[0]["evidence_incomplete"])
        self.assertEqual(issues[0]["artifact_path"],index["page_map"]["1"]["detail"])

    def test_repeated_header_on_two_pages(self):
        table = dict(number=1,widths=[3600,3600],line=4,rows=[
            ["ID","Value"],["one","aaabbbccc"],["two","aaabbbccc"]])
        with pymupdf.open() as doc:
            for label in ("one","two"):
                page = doc.new_page(width=460,height=580)
                page.insert_text((60,80),"ID")
                page.insert_text((240,80),"Value")
                page.insert_text((60,130),label)
                page.insert_text((240,115),"aaa\nbbb\nccc")
            layout = dict(tables=[table],page_size=(460,580),margins=(50,50,50,50))
            index = {}
            _,_,warnings = page_review.make_previews(doc,self.root,[],layout,index=index)
            issue, = [i for i in warnings if i["code"]=="W322"]
            self.assertEqual(issue["affected_pages"],[1,2])
            self.assertEqual(issue["measured_cells"],6)
            self.assertEqual(issue["wrapped_cells"],2)
            self.assertEqual(len(set(issue["artifact_paths"])),2)
            for n in ("1","2"):
                self.assertIn("W322",index["page_map"][n]["codes"])

    def test_shared_risk_crops(self):
        for wrap in (True,False):
            with pymupdf.open() as doc:
                page = doc.new_page(width=520,height=800)
                table = dict(number=1,line=2,widths=[2800]*3,rows=[])
                risks = []
                for i in range(7):
                    row = []
                    for j in range(3):
                        value = f"v{i}-{j}"
                        if wrap and i==2:
                            value += ["\nx","\nx\ny","\nx"][j]
                        row.append(value.replace("\n",""))
                        page.insert_text((60+140*j,80+i*90),value)
                        if i:
                            risks.append(dict(code="W317",table=1,row=i+1,column=j+1,line=i+3,message="核对"))
                    table["rows"].append(row)
                layout = dict(tables=[table],diagnostics=risks,margins=(50,50,50,50))
                index = {}
                _,details,issues = page_review.make_previews(doc,self.root,[],layout,index=index)
                risk = [r for r in issues if r["code"]=="W317"]
                self.assertEqual(len(risk),18)
                crop, = [c for c in details[0]["crops"] if c.get("table")]
                self.assertEqual({r["artifact_path"] for r in risk},{crop["path"]})
                self.assertEqual(len(crop["marks"]),21 if wrap else 18)
                self.assertEqual(index["table_review"]["tables"][0]["risk_cells"],18)
                self.assertEqual(index["recommended_images_to_view"].count(crop["path"]),1)
                Path(crop["path"]).unlink()
                layout.update(previous_review=index["page_map"],reviewed_pages="all")
                again = {}
                page_review.make_previews(doc,self.root,[],layout,index=again)
                self.assertEqual(again["pending_pages"],[1])

    def test_large_interval(self):
        with patch("page_review._partitions",side_effect=AssertionError):
            w,h,tiles = page_review._overview_layout([pymupdf.Rect(0,0,600,842)]*60,"low")
            self.assertEqual(len(tiles),60)
            self.assertLess(w*h,2000000)


class Safety(Workspace):
    def test_transaction_recovers(self):
        paths = dict(md=self.md,docx=self.out)
        before = dict(md=self.md.read_bytes(),docx=None)
        after = dict(md=b"updated",docx=b"doc")
        def fault(path,value):
            if path == self.out:
                raise PermissionError("locked")
            path.write_bytes(value)
        with patch("transactions.replace",side_effect=fault),self.assertRaises(PermissionError):
            transactions.commit(self.root,paths,before,after)
        self.assertEqual(self.md.read_bytes(),before["md"])
        self.assertFalse(self.out.exists())
        self.assertFalse((self.root/"publication.json").exists())
        self.md.write_bytes(b"external")
        with self.assertRaises(ValueError):
            transactions.commit(self.root,paths,before,after)
        self.assertEqual(self.md.read_bytes(),b"external")

    def test_capacity_and_split(self):
        figs = [dict(id=i,figure=str(i),page=1,line=i,base_height_cm=h,actual_height_cm=h,max_height_cm=20)
                for i,h in enumerate([2,6,10])]
        for scheme in "ABC":
            changes,_ = optimization.allocate(figs,1.2,scheme,.15)
            self.assertEqual(len(changes),3 if scheme=="B" else 1)
            self.assertAlmostEqual(sum(c["delta_cm"] for c in changes),1.2 if scheme=="C" else -1.2)
            if scheme=="B":
                self.assertAlmostEqual(changes[0]["delta_cm"],-.3)
        self.assertFalse(optimization.allocate(figs,5,"B",.15)[0])

    def test_joint_across_prose_and_protected_boundary(self):
        rows = [dict(protected=None, body_pt=[0,0,500,700], bottom_blank_ratio=x,
                     first="unknown", lines=[]) for x in (.02,.01,.2937,.02,.29)]
        rows[3]["first"] = "figure"
        figs = [dict(id=i, figure=str(i), page=p, line=i, section=1, adjustable=True,
                     base_height_cm=h, actual_height_cm=h, max_height_cm=h,
                     bbox_pt=[0,0,300,300], block_bottom_pt=315)
                for i,(p,h) in enumerate([(1,8.72),(2,8.72),(4,10.71)],1)]
        figs[1]["actual_height_cm"] -= .52
        trace = dict(flow=rows, figure_sizes=figs, review_settings=review_config.resolve())
        issue = dict(page=3, code="W320", bottom_blank_ratio=.2937, threshold=.25)
        optimization.propose(issue, trace)
        plan, = issue["schemes"]
        self.assertEqual(plan["scheme"], "B")
        self.assertEqual([c["page"] for c in plan["changes"]], [1,2,4])
        self.assertAlmostEqual(plan["changes"][1]["capacity_cm"], 8.72*.25-.52)
        rows[1]["protected"] = "section"
        optimization.propose(issue, trace)
        self.assertFalse(issue["schemes"])
        rows[1]["protected"] = None
        figs[0]["section"] = figs[1]["section"] = 0
        optimization.propose(issue, trace)
        self.assertFalse(issue["schemes"])
        for fig in figs:
            fig["section"] = 1
        trace["review_settings"] = review_config.resolve({"optimization":{"max_change_ratio":.15}})
        optimization.propose(issue, trace)
        self.assertFalse(issue["schemes"])

    def test_extend_joint_rebases_after_moving_the_first_figure(self):
        rows = [dict(protected=None, body_pt=[0,0,500,700], bottom_blank_ratio=x,
                     first="unknown", lines=[]) for x in (.05,.04,.29,.02)]
        rows[-1]["first"] = "figure"
        figs = [dict(id=i, figure=str(i), page=p, line=i, section=1, adjustable=True,
                     base_height_cm=h, actual_height_cm=h, max_height_cm=h,
                     bbox_pt=[0,0,300,300], block_bottom_pt=315)
                for i,(p,h) in enumerate([(1,9),(3,9),(4,11)],1)]
        changes, _ = optimization.allocate(figs[:2],2.4,"B",.25)
        original = dict(trace=dict(figure_sizes=figs, review_settings=review_config.DEFAULTS))
        moved = [dict(fig,actual_height_cm=7.8) for fig in figs[:2]] + [figs[-1]]
        moved[1]["page"] = 2
        trial = dict(trace=dict(flow=rows, figure_sizes=moved, review_settings=review_config.DEFAULTS),
                     diagnostics=[dict(page=3, code="W320", bottom_blank_ratio=.29, threshold=.25,
                                       next_object_type="figure")])
        issue = dict(page=2,threshold=.25)
        extra = optimization.extend_joint(original,trial,issue,changes)
        self.assertEqual([c["id"] for c in extra],[1,2,3])
        self.assertEqual([c["old_height_cm"] for c in extra],[9,9,11])
        self.assertAlmostEqual(-sum(c["delta_cm"] for c in extra),2.4+(315+8-203)/optimization.PT)
        self.assertFalse(optimization.extend_joint(original,trial,issue,extra))
        rows[2]["protected"] = "section"
        self.assertFalse(optimization.extend_joint(original,trial,issue,changes))

    def test_interval_tracks_transfers_and_section_tail(self):
        def report(ratios):
            rows = [dict(bottom_blank_ratio=x, protected=None) for x in ratios]
            rows[-2]["protected"] = "section"
            return dict(trace=dict(flow=rows, review_settings=review_config.DEFAULTS))
        base = report([.01,.36,.02,.02,.19,.18])
        new = report([.01,.01,.26,.02,.29,.18])
        stats = transactions.interval_stats(base,new,{"page":2},[{"page":1}])
        self.assertEqual(stats["new_large_gaps"], [3])
        self.assertEqual(stats["before"], {"peak":.36,"total":.41})
        self.assertEqual(stats["after"], {"peak":.26,"total":.30})
        clean = report([.01,.02,.01,.01,.754,.18])
        stats = transactions.interval_stats(base,clean,{"page":2},[{"page":1}])
        self.assertEqual(stats["after"]["peak"], .02)
        self.assertFalse(stats["new_large_gaps"])
        self.assertEqual(stats["boundaries"][0]["after"], .754)

    def test_protection_and_last_page(self):
        rows = [dict(protected=None,body_pt=[0,0,500,700],bottom_blank_ratio=free) for free in (.16,.8)]
        fig = dict(id="anchor",figure="图 3",page=2,line=5,adjustable=True,
                   base_height_cm=4,actual_height_cm=4,max_height_cm=5)
        trace = dict(flow=rows,figure_sizes=[fig],review_settings=review_config.DEFAULTS)
        issue = dict(code="W301",page=2,bottom_blank_ratio=.8,threshold=.75)
        optimization.propose(issue,trace)
        self.assertEqual(issue["anchor_id"],"anchor")
        rows[0]["protected"] = "explicit_break"
        optimization.propose(issue,trace)
        self.assertEqual(issue["schemes"],[])
        blank = dict(code="W303",page=1)
        optimization.propose(blank,trace)
        self.assertIn("unavailable_reason",blank)

    def test_source_offsets(self):
        raw = '  ![图](<a b.png>){#fig-one width=12cm height-scale=90%}\r\n'
        img = source_checks.IMAGE.search(raw)
        item = source_checks.image_request(img,1,"a b.png",1,True)
        self.assertEqual(source_checks.rewrite_images(raw,[item],{"fig-one":-1}),
                         raw.replace("height-scale=90%","height-delta=-1.00000cm"))
        for value in ["height=-1cm","height=90%","height-delta=1cm","height-scale=0%","height-scale=NaN%",
                      "height-delta=-1cm height-scale=90%","width=1cm width=1cm","height-delta=+2px"]:
            with self.assertRaises(ValueError):
                source_checks.image_request(source_checks.IMAGE.search("![a](a.png){"+value+"}"),1,"a.png",1,True)

    @unittest.skipUnless(pymupdf,"Requires PyMuPDF")
    def test_emu_and_round_trip(self):
        with pymupdf.open() as doc:
            page = doc.new_page(width=600,height=400)
            page.insert_text((50,120),"test")
            page.get_pixmap().save(self.root/"a b.png")
        specs = ["height-delta=-1cm","height-delta=+5mm","height-scale=90%","height-delta=-1cm fit=stretch"]
        text = "\n\n".join(f"![图 {i} 数据](<a b.png>){{width=12cm {s}}}" for i,s in enumerate(specs,1))
        self.md.write_text(text,encoding="utf8")
        with patch("environment.inspect",return_value=dict(selected="word")):
            for _ in range(2):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(mdreport.cmd_build(self.md,self.out),0)
                with ZipFile(self.out) as doc:
                    xml = ET.fromstring(doc.read("word/document.xml"))
                expected = [(10.5,7),(12.75,8.5),(10.8,7.2),(12,7)]
                for xpath in [".//{*}extent",".//{*}xfrm/{*}ext"]:
                    values = [(round(int(m.get("cx"))/360000,3),round(int(m.get("cy"))/360000,3)) for m in xml.findall(xpath)]
                    self.assertEqual(values,expected)
                self.assertEqual(self.md.read_text(encoding="utf8"),text)


@unittest.skipUnless(pymupdf, "Requires PyMuPDF")
class EndToEnd(Workspace):
    """Use Pandoc and simulate only the Office pagination on a known two-page document."""
    def setUp(self):
        super().setUp()
        self.image = self.root/"插图.png"
        with pymupdf.open() as doc:
            page = doc.new_page(width=400,height=600)
            page.draw_rect((1,1,398,598),fill=(.8,.88,.9))
            page.get_pixmap(matrix=pymupdf.Matrix(3,3)).save(self.image)
        self.md.write_bytes(b"\xef\xbb\xbf"+ "\r\n\r\n".join(
            f"![](插图.png){{#img{i} width={width}cm}}" for i,width in enumerate([3.1,3.1,9.55])).encode())
        self.out = self.root/"output"/"定制.docx"
        self.parent = history.root(self.out)
        self.out.parent.mkdir()
        self.out.with_suffix(".pdf").write_bytes(b"unmanaged")
        self.files = [self.md,self.out,self.out.with_suffix(".pdf")]+[self.parent/name for name in history.POINTERS]
        self.stuck = False
        for mock in (patch("rendering._choose_pdf",side_effect=self.render),
                     patch("environment.inspect",return_value=dict(selected="word"))):
            mock.start()
            self.addCleanup(mock.stop)

    def render(self,result,work):
        result.renderer = dict(name="Word",version="test",path="test")
        figures = result.layout["figure_sizes"]
        with pymupdf.open() as doc:
            page = doc.new_page(width=595.32,height=841.92)
            y = 68.05
            for i,figure in enumerate(figures):
                width = figure["actual_width_cm"]*optimization.PT
                height = figure["actual_height_cm"]*optimization.PT
                if i == 2 and (self.stuck or y+height>754):
                    page = doc.new_page(width=595.32,height=841.92)
                    y = 68.05
                page.insert_image((120,y,120+width,y+height),filename=str(self.image),keep_proportion=False)
                page.insert_text((120,y+height+14),figure.get("caption") or f"Figure {i+1}",
                                 fontsize=9, fontname="china-s" if figure.get("caption") else "helv")
                y += height+19
            doc.save(work/"mock.pdf")
        return work/"mock.pdf"

    def command(self,*args,status=0):
        import sys
        argv = ["mdreport",args[0],str(self.md),"-o",str(self.out),"--json",*args[1:]]
        with patch.object(sys,"argv",argv), redirect_stdout(io.StringIO()) as stream:
            code = mdreport.main()
        self.assertEqual(code,status,stream.getvalue()[:1000])
        return json.loads(stream.getvalue())

    def snapshot(self):
        return [p.read_bytes() for p in self.files]

    @unittest.skipUnless(os.name == "nt", "Windows file sharing")
    def test_redirected_history_and_trials(self):
        self.out.write_bytes(b"held")
        with self.out.open("rb"):
            first = self.command("build","--review","--pdf")
            actual = Path(first["docx"])
            self.assertTrue(first["summary"]["output_redirected"])
            self.assertEqual(first["summary"]["requested_output"],str(self.out))
            self.assertEqual(first["summary"]["output_pdf"],str(actual.with_suffix(".pdf")))
            self.assertEqual(Path(first["log"]).parent.parent,self.parent)
            self.assertIn(str(actual),next(d["message"] for d in first["diagnostics"] if d["code"]=="W302"))
            second = self.command("build","--review-against","latest","--pdf")
            alt = Path(second["docx"])
            self.assertEqual(alt.stem, self.out.stem+"_导出2")
            before = alt.read_bytes()
            issue = next(d for d in second["diagnostics"] if d.get("schemes"))
            self.assertIn(str(self.out), issue["schemes"][0]["apply_argv"])
            self.command("optimize","--issue",issue["issue_id"],"--apply","A")
            self.assertNotEqual(before,alt.read_bytes())
            self.command("optimize","--undo")
            self.assertEqual(before,alt.read_bytes())
            self.assertEqual(self.out.read_bytes(),b"held")
            self.assertEqual(self.out.with_suffix(".pdf").read_bytes(),b"unmanaged")

    def test_marker_optimization(self):
        self.md.write_bytes(b"\xef\xbb\xbf"+ "\r\n\r\n".join(
            f"![图 {i}　示例](插图.png)<!--mdr:id=图片{i} width={width}cm-->"
            for i,width in enumerate([3.1,3.1,9.55],1)).encode())
        data = self.command("build","--review")
        issue = next(d for d in data["diagnostics"] if d["code"]=="W320")
        before = self.snapshot()
        self.command("optimize","--base-run",issue["base_run"],"--issue",issue["issue_id"],"--apply","A")
        after = self.md.read_text(encoding="utf8")
        self.assertIn("height-delta=", after)
        self.assertEqual(after.count("<!--mdr:id=图片"),3)
        self.command("optimize","--undo")
        self.assertEqual(before,self.snapshot())

    def test_project_settings_are_trial_dependencies(self):
        config = self.root / "mdreport.yaml"
        config.write_text("profile: default\n", encoding="utf8")
        data = self.command("build", "--review")
        issue = next(d for d in data["diagnostics"] if d["code"] == "W320")
        args = ("optimize", "--base-run", issue["base_run"], "--issue", issue["issue_id"], "--apply", "A")
        before = self.snapshot()
        config.write_text("profile: academic\n", encoding="utf8")
        self.assertIn("mdreport.yaml", str(self.command(*args, status=1)["diagnostics"]))
        self.assertEqual(before, self.snapshot())
        config.write_text("profile: default\n", encoding="utf8")
        self.command(*args)
        self.command("optimize", "--undo")
        self.assertEqual(before, self.snapshot())

    def test_default_figure_threshold_schemes(self):
        # The first two pictures can grow enough to fill the gap to 25%.
        self.md.write_bytes(self.md.read_bytes().replace(b"3.1cm",b"5cm").replace(b"9.55cm",b"5.92cm"))
        data = self.command("build","--review")
        issue = next(d for d in data["diagnostics"] if d["code"]=="W320")
        self.assertEqual(issue["threshold"],.25)
        self.assertEqual({s["scheme"] for s in issue["schemes"]}, set("ABC"))
        before = self.snapshot()
        for letter in "ABC":
            result = self.command("optimize","--base-run",issue["base_run"],"--issue",issue["issue_id"],"--apply",letter)
            if letter == "B":
                attempts = result["attempts"]
                self.assertGreater(len(attempts),1)
                self.assertLessEqual(len(attempts),5)
                selected = attempts[result["optimization"]["selected_attempt"]-1]
                self.assertEqual(selected["reasons"],[])
                def cost(a):
                    return sum(abs(c["delta_cm"]) for c in a["changes"])
                self.assertEqual(cost(selected),min(cost(a) for a in attempts if not a["reasons"]))
        self.command("optimize","--undo")
        self.assertEqual(before,self.snapshot())

    def test_switch_rollback_and_conflicts(self):
        # This geometry admits C only under the original, explicit 55% policy.
        (self.root/"legacy.yaml").write_text("extends: default\nreview: {whitespace: {bottom_blank_ratio: 0.55}}",encoding="utf8")
        (self.root/"mdreport.yaml").write_text("profile: legacy.yaml",encoding="utf8")
        data = self.command("build","--review")
        issue = next(d for d in data["diagnostics"] if d["code"]=="W320")
        self.assertEqual({s["scheme"] for s in issue["schemes"]},set("ABC"))
        before = self.snapshot()
        def apply(letter,status=0):
            result = self.command("optimize","--base-run",issue["base_run"],"--issue",issue["issue_id"],
                                  "--apply",letter,status=status)
            if not status:
                image, = result["review"]["recommended_images_to_view"]
                self.assertTrue(Path(image).is_file())
                self.assertTrue(self.md.read_bytes().startswith(b"\xef\xbb\xbf"))
                self.assertIn(b"\r\n",self.md.read_bytes())
                self.assertEqual(self.out.with_suffix(".pdf").read_bytes(),b"unmanaged")
            return result
        apply("A")
        active = self.snapshot()
        self.stuck = True
        self.assertTrue(apply("B",1)["attempts"])
        self.assertEqual(active,self.snapshot())
        self.stuck = False
        apply("B")
        self.assertEqual(self.md.read_bytes().count(b"height-delta"),3)
        self.assertTrue(apply("B")["optimization"]["reused"])
        apply("C")
        self.assertNotIn(b"height-delta=-",self.md.read_bytes())
        self.command("clean","--keep-runs","0")
        prior = self.md.read_bytes()
        self.md.write_bytes(prior+b"change")
        self.command("optimize","--undo",status=1)
        self.assertEqual(self.md.read_bytes(),prior+b"change")
        self.md.write_bytes(prior)
        with patch("environment.inspect",side_effect=AssertionError):
            self.command("optimize","--undo")
        self.assertEqual(before,self.snapshot())
