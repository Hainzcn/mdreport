# 长报告

## 目录

目录显示与正文一致的章节号。带 `{.unnumbered}` 或 `{-}` 的标题保留目录项。用 [标题编号规则](syntax.md) 控制单个标题。

`build 报告.md --toc` 在题目与信息行后插入一个空的 Word 目录域，域代码为 `TOC \o "1-3" \h \z \u`。Word 读取标题和大纲，更新整个目录并重新分页。默认收录三级章节，可用 `--toc-depth 2` 调整，范围 1～6。目录标题及报告题目不参与。正文引用与目录分别使用独立书签。

默认 `--page-cache auto` 或 `--page-cache word` 使用 Windows 上的 Word 和 pywin32 更新目录。检查 `page_cache.toc`。

- `word` 表示已从 Word 的临时副本取回目录域结果并核对书签及页码。
- `pending` 表示域尚未填充，包括指定 `off` 或 Word 不可用的情况。W409 时在 Word 中按 Ctrl+A、F9，选择更新整个目录并保存。此时请从 Markdown 用 `build --toc --pdf` 输出 PDF，不要单独转换空域 DOCX。
- `compatibility` 仅在显式选用 `--page-cache libreoffice` 时出现。脚本生成兼容目录项，页码由 LibreOffice 测量。未获用户要求时不要切换到此模式。

预览和交付 PDF 使用独立的 LibreOffice 临时副本。即使 PDF 目录完整，也须单独确认 DOCX 的目录状态。

## 交叉引用

每个 `{#id}` 在全文唯一。先写后引、先引后写都可以。Markdown 中图题和表题建议按顺序写明标签与数字，用 `--preflight` 核对。转换时，普通图题、表题和带书签的独立公式分别使用原生 SEQ 自动编号。简体中文 Word 的“引用 → 交叉引用”中，选择“图表”或“表格”即可列出常规题注。文中仍显示“图 1”“表 1”。手动插入新题注时选择同一内置标签，若要匹配短标签，仅改编号前的显示文字。带章节或附录前缀的题注使用独立序列。跳号时以原稿序号为准，并在该点重设计数。

~~~markdown
见 [](#sec-result) 中的 [](#fig-speed) 和 [](#tbl-speed)，计算用 [速度公式](#eq-speed)。

## 实验结果 {#sec-result}

![图 1　速度变化](speed.png){#fig-speed width=11cm}

[表 1　测量结果]{#tbl-speed}

| 路程（m） | 时间（s） |
|---:|---:|
| 12 | 3 |

[$v=s/t$]{#eq-speed}
~~~

- `[](#sec-result)` 引用标题文字，`[](#sec-result){.number}` 引用章节编号，`[](#sec-result){.page}` 引用页码。编号章节也可用 `[4.7 节](#sec-result)`，与目标编号一致时编号随目标更新。
- `[](#fig-speed)`、`[](#tbl-speed)` 和 `[](#eq-speed)` 生成带跳转的 REF 域，分别显示图号、表号和带括号的公式号。公式对象保留编辑能力。指定文字通常保留超链接，需要固定显示文字时用 `[自定文字](#目标){.literal}`。
- 编辑 Word 后先全选更新域，再右键更新整个目录。前向引用如仍显示旧值，再更新一次域。保存、重新打开，检查引用目标与页码。`check 报告.docx` 会报告已删除或缺失的目标。

## 参考文献

只使用已核实的本地文献库。正文按 Pandoc 引用语法写 `[@key]` 或 `[@first; @second]`。用 `--bibliography sources.bib` 指定 BibTeX 或 CSL JSON 文件，可重复指定。可选 `--csl style.csl` 指定本地样式。这些路径相对 Markdown 所在目录解析，支持绝对路径。请将示例中的键和文件名替换为实际条目。

~~~powershell
python "./scripts/mdreport.py" build "D:/项目/报告.md" --toc --bibliography "资料/文献.bib" --agent --review
~~~

Pandoc citeproc 决定条目、内容与顺序。默认采用随包的顺序编码 CSL，文末使用独立的 Word `[1]` 列表，单引用“编号项 → 段落编号”对应的 `REF _Ref… \r \h` 域，含方括号，可 Ctrl+单击跳转。合引 `[2, 3]` 共享一对括号，各数字使用独立 REF 域。复引指向原条目。另行指定作者年份制 CSL 时保留原有格式。数值 CSL 应输出连续的 `[1] ` 或 `1. ` 前缀与逐条可跳转的引文数字，避免压缩成无独立链接的范围。

缺失的键要向来源核实。未指定文献库时不检索或补造文献。用 `check` 并带上相同文献参数检查，交付时保留原始文献库和自定义 CSL。

## 分节

在顶层独立写空的分节块。它从下一页开始新的节，方向持续到下一个分节块或文末，页码连续。保留模板的纸张尺寸和边距，横向时互换纸张宽高。单纯换页也可使用相同方向的分节。不要在文件首尾或连续放置空节。

~~~markdown
## 正文

先说明口径。

::: {.mdreport-section orientation=landscape}
:::

## 宽表

在此放置表题和数据表。

::: {.mdreport-section orientation=portrait}
:::

## 结论

此处恢复纵向。
~~~

构建摘要中的 `toc_entries` 是目录项数，`internal_links` 包括目录、交叉引用和引文链接，`bibliography_entries` 按文献段落统计，`sections` 包括第一节。页码标签仅出现在预览图片中。
