---
name: mdreport
description: 撰写、续写、润色或检查中文 Markdown 报告，按模板导出 Word DOCX、PDF 和预览图。支持可编辑公式、图表、代码、目录、交叉引用、参考文献、横向页面及导入 Word 样板。直接修改已有 Word 的修订或批注时改用文档编辑流程。
---

# Markdown 报告撰写与导出

- **新写或续写**时，按[输入约定](references/syntax.md)和[中文表达](references/language.md)生成可直接导出的 UTF-8 Markdown。只需 Markdown 时交付源稿和所用资源。
- **润色**时，按[中文表达](references/language.md)只改指定正文，保留数据、单位、公式、引用和 Markdown 结构。
- **仅转换**时，直接构建原稿，保留原文和资源。影响导出的[语法问题](references/syntax.md)另行说明。
- **仅检查**时，用 `check` 报告位置和原因，不修改原稿或导出文档。

## 导出和检查

以下命令在技能目录运行，报告路径换成实际文件的绝对路径。默认在源文件旁生成同名 DOCX，已有同名成品通常会被替换。另存用 `-o "目标路径.docx"`。

~~~powershell
python "./scripts/mdreport.py" build "报告.md" --agent
~~~

需要 PDF 加 `--pdf`，生成版式预览加 `--review`。用 `--preflight` 检查占位、题注和[转义](references/escaping.md)，单查转义用 `--check-escaping`。`--check-language` 只提示部分聊天残留和相邻重复句。

~~~powershell
python "./scripts/mdreport.py" check "报告.md" --preflight --check-language --agent
python "./scripts/mdreport.py" build "报告.md" --pdf --review --preflight --agent
python "./scripts/mdreport.py" check "报告.docx" --agent
~~~

自动化调用用 `--json` 替换 `--agent`。检查 DOCX 时只核对书签和引用。

## 最小示例

首个 `#` 是报告题目。`##`、`###`、`####` 对应 Word 标题一至三级，默认自动编号，标题中无需手写章号。表题单独成段，放在表格上方。以下 Markdown 可直接构建。

~~~markdown
# 匀速运动测量示例

## 摘要 {.unnumbered}

本例用一组模拟读数计算小车的平均速度。

## 计算方法

根据路程 $s$ 与时间 $t$ 计算平均速度。

$$
v = \frac{s}{t}
$$

## 示例结果

表 1　平均速度计算

| 路程（m） | 时间（s） | 速度（m/s） |
|---:|---:|---:|
| 12 | 3 | 4 |
~~~

## 常用写法

题注写作“图 1　测量曲线”“表 1　实验数据”时，引用自带标签，编号后的空格由正文提供。连续编号保留“表1”或“表 1”的原有间隔。

| Markdown | 正文显示 |
|---|---|
| `如[](#fig-a) 所示` | 如图 1 所示 |
| `见[](#tbl-a)。` | 见表 1。 |
| `式[](#eq-a)` | 式(1) |
| `[增益公式](#eq-a)` | 增益公式(1) |

- **标题**默认显示“一、”“1.1”“1.1.1”。摘要、附录、参考文献等默认免编号。标题末尾加 `{.unnumbered}` 或 `{-}` 免编号，加 `{.numbered}` 强制编号。
- **公式**用 `$x$` 写行内公式，用 `$$` 包围独立公式。需编号时单独成段写 `[$v=s/t$]{#eq-speed}`，用 `式[](#eq-speed)` 引用，导出后 Ctrl 单击编号可跳转。
- **图片**独占一段，路径相对 Markdown 文件。如 `![图 1　速度曲线](<图片/速度 曲线.png>){#fig-speed width=11cm}`，正文用 `[](#fig-speed)` 引用。图表默认连续编号，按章编号加 `--caption-numbering chapter`。
- **特殊字符**按[转义规则](references/escaping.md)处理。例如表格单元格中的 `A|B` 写成 `A\|B`。代码用围栏并保留语言标识。
- **目录和文献**用 `--toc` 生成 Word 原生目录，用 `--bibliography sources.bib` 指定文献库，正文写 `[@key]`。交叉引用、横向分节和更新域见[长报告](references/publishing.md)。

## 模板和环境

默认模板 `default` 使用 11 磅正文、单倍行距和三线表。指定模板用 `--profile 模板名` 或 YAML 路径。用户或样板要求小四、1.5 倍行距时可选 `academic`。仅调整图宽时继承 `default`。导入 DOCX 样板、修改样式见[模板维护](references/templates.md)。

构建自带源文件和 DOCX 结构检查，直接使用随包模板。初次排查环境或缺少依赖时运行 `python "./scripts/mdreport.py" doctor`。可复制推荐命令并替换报告路径。DOCX 需要 Python、PyYAML 和 Pandoc，Windows 导出 PDF 优先使用桌面版 Microsoft Word 和 pywin32，LibreOffice 为可选后备引擎。其他平台使用 LibreOffice。页面预览另需 PyMuPDF。

`build` 和 `pdf` 默认使用 `--renderer auto`。用 `--renderer word` 或 `--renderer libreoffice` 固定引擎，失败时不切换。构建时复用更新目录和页码的 Word 实例导出 PDF，预览读取同一份 PDF。仅用 `--review` 时自动清理临时 PDF。已有文档可用 `python "./scripts/mdreport.py" pdf "报告.docx" --renderer word` 导出。

## 核对与交付

- 构建摘要列出公式、图片和表格数量。诊断中的 `line` 指向源文件，`page` 指向渲染页。按编号查[故障排查](references/troubleshooting.md)。允许缩小题目时可用 `--fit-title` 试排，最多缩小 2 磅。
- 使用 `--toc` 时，`page_cache.toc` 为 `word` 表示 Word 已填充目录。`pending` 表示空域，需在 Word 更新整个目录并保存。PDF 中有目录不能证明 DOCX 目录已填充。
- `review` 为 `ready` 或 `warnings` 时逐张查看 `preview`，红底页码对应诊断页。用 `review.page_map["2"]` 查第 2 页的总览、整页和局部图，用 `--review-pages 2,4` 额外放大指定页。
- 重建时用 `--review-against latest --reviewed-pages 1,2`（也可指定上次的 build.json） 指定上次实际看过的页码。仅复用画面和告警均未变且已确认的页面。`page_shift` 列出旧页码到新页码的对应关系，按 `pending_pages` 查看本次待审页。`--review-quality high` 提高总览清晰度。
- 只交付本次生成的文件。PDF 导出失败时交付 DOCX 并说明原因。未查看预览时说明尚未复核版式。

自动化复核看 `review.recommended_images_to_view` 和 `summary`。清理前用 `clean 报告.md --keep-runs 3 --dry-run` 查看保留原因和预计释放空间，实际清理去掉 `--dry-run`。如构建指定过 `-o`，保持相同输出路径。
