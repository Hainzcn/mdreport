# 长报告

## 目录

目录显示与正文一致的章节号。带 `{.unnumbered}` 或 `{-}` 的标题保留目录项。用 [标题编号规则](syntax.md) 控制单个标题。

`build 报告.md --toc` 在题目与信息行后插入一个空的 Word 目录域，域代码为 `TOC \o "1-3" \h \z \u`。Word 读取标题和大纲，更新整个目录并重新分页。默认收录三级章节，可用 `--toc-depth 2` 调整，范围 1～6。目录标题及报告题目不参与。正文引用与目录分别使用独立书签。

默认 `--page-cache auto` 或 `--page-cache word` 使用 Windows 上的 Word 和 pywin32 更新目录。检查 `page_cache.toc`。

- `word` 表示已从 Word 的临时副本取回目录域结果并核对书签及页码。
- `pending` 表示域尚未填充，包括指定 `off` 或 Word 不可用的情况。W409 时在 Word 中按 Ctrl+A、F9，选择更新整个目录并保存。此时请从 Markdown 用 `build --toc --pdf` 输出 PDF，不要单独转换空域 DOCX。
- `compatibility` 表示使用兼容目录项。可显式指定 `--page-cache libreoffice`，也可保留自动缓存并加 `--toc-fallback libreoffice`，在环境检测选中 LibreOffice 或自动模式下 Word 填充失败时启用。默认回退策略为 `pending`。页码测量可能失败，请检查 `summary.toc_populated`。

Windows 默认复用更新目录及页码的 Word 实例，重新打开回填后的 DOCX，以打印质量导出带标题书签的 PDF。预览和交付共用这份 PDF。独立 pdf 命令只读打开临时副本。自动模式下 Word 不可用时尝试 LibreOffice。用 `--renderer` 控制 PDF 引擎，用 `--page-cache` 控制 DOCX 页码来源。显式使用 `--page-cache libreoffice` 时同步使用 LibreOffice 渲染，不能与 `--renderer word` 合用。即使 PDF 目录完整，也须单独确认 DOCX 的目录状态。

## 交叉引用

新稿采用[整句示例](syntax.md)的稳定标识。正文写 `[图 1](#速度曲线)`，对象写 `![图 1　速度变化](speed.png)<!--mdr:id=速度曲线 width=11cm-->`。标识决定目标，允许前向引用。换图、改路径和调序时保留同一标识。裸 `[图 1]` 按普通 Markdown 解析。旧稿中的 `{#id}` 与 `[](#id)` 仍支持，注意 `图[](#id)` 会重复“图”。

- `--caption-number-mode keep` 为默认值。连续编号时保留原稿跳号。新稿建议使用 `auto`，图、表、公式各自按顺序计数。模板可写 `numbering: {caption_number_mode: auto, captions: continuous}`。命令行优先。
- 改动后用相同编号参数依次运行 `check`、`sync` 和 `build`。`sync` 默认仅列出差异，`-o` 只写同目录新副本，不覆盖已有文件。只同步能确定归属的编号和编号型链接，保留路径、注释、字面链接和普通文字。W124 表示显示号落后于目标。重复、缺失或类别不符的标识会阻止写出。不要按编号猜测目标。

~~~powershell
python ./scripts/mdreport.py sync 报告.md --caption-number-mode auto --json
python ./scripts/mdreport.py sync 报告.md --caption-number-mode auto -o 报告-同步.md
~~~

- 需要“图 5-1”“表 5-1”时，用 `--caption-numbering chapter`，或在正文模板 YAML 中写 `numbering: {captions: chapter}`。命令行优先。标题一仍显示“五、”。每个有编号的标题一携带一个隐藏的 `SEQ mdrChapter \h` 域。题注读取当前章号的阿拉伯数字，图和表各自按标题一级重置。子节不重置。摘要和其他免编号标题一不消耗章号。字母附录如“表 A.1”保留独立序列。
- 在 Word 中按“图”“表”查交叉引用。个人题注下拉列表与文档内的序列相互独立。手动续排章节题注时，复制同类题注段落并替换说明，再更新域。Word 自带的“包含章节号”可能插入中文章号或重复前缀。新增章时复制带计数域的标题一，或从 Markdown 重新构建。仅把普通段落改为标题一不会添加隐藏域。不要擅自更改用户的 Word 个人设置。

~~~markdown
见 [](#sec-result) 中的[图 1](#速度曲线)和[表 1](#测量结果)，计算用[式(1)](#速度公式)。

## 实验结果 {#sec-result}

![图 1　速度变化](speed.png)<!--mdr:id=速度曲线 width=11cm-->

表 1　测量结果<!--mdr:id=测量结果-->

| 路程（m） | 时间（s） |
|---:|---:|
| 12 | 3 |

$v=s/t$<!--mdr:id=速度公式-->
~~~

- `[](#sec-result)` 引用标题文字，`[](#sec-result){.number}` 引用章节编号，`[](#sec-result){.page}` 引用页码。编号章节也可用 `[4.7 节](#sec-result)`，`[4.7](#sec-result)` 也可。`check` 对过期编号报 W124，`sync` 可同步。导出时按实际编号生成 Word 全上下文编号域 `REF … \w \h`，保留“节”或“章”。用 `.literal` 保留固定文字。
- `[图 1](#速度曲线)` 和 `[表 1](#测量结果)` 生成带跳转的 REF 域。图表指定文字通常保留超链接。
- 独占一段的 `$v=s/t$<!--mdr:id=速度公式-->` 使用可编辑公式和带括号的 `SEQ 公式` 编号。默认连续编号，`--caption-numbering chapter` 在编号章内生成 (1-1)、(1-2)、(2-1)。未标识的独立公式不编号。
- `[式(1)](#速度公式)` 显示“式(1)”，`[速度公式](#速度公式)` 显示“速度公式(1)”。括号和数字来自指向编号书签的原生 REF 域，带 `\h` 开关并保持正文样式。按住 Ctrl 单击正文中的编号可跳转，说明文字和公式右侧的编号不作为跳转入口。需要固定文字链接时显式使用 `[自定文字](#目标){.literal}`。Word 中改动顺序后全选并更新域，前向引用可能需要再更新一次。
- 公式按当前节版心居中，编号在右边界对齐。预计同排空间不足时，编号另起一行并与公式保持同页。`--review` 在 `review.equations` 记录中心、右边缘偏差及净间距，单位为磅。
- 编辑 Word 后先全选更新域，再右键更新整个目录。前向引用如仍显示旧值，再更新一次域。保存、重新打开，检查引用目标与页码。`check 报告.docx` 会报告已删除或缺失的目标。

## 参考文献

只使用已核实的本地文献库。正文按 Pandoc 引用语法写 `[@key]` 或 `[@first; @second]`。用 `--bibliography sources.bib` 指定 BibTeX 或 CSL JSON 文件，可重复指定。可选 `--csl style.csl` 指定本地样式。这些路径相对 Markdown 所在目录解析，支持绝对路径。请将示例中的键和文件名替换为实际条目。

~~~powershell
python "./scripts/mdreport.py" build "D:/项目/报告.md" --toc --bibliography "资料/文献.bib" --agent --review
~~~

默认将文献和标题一起放到首个一级附录前，未找到附录时置于文末。`--bibliography-position end` 可指定文末，项目 `mdreport.yaml` 也可设 `bibliography_position: end` 或 `before_appendix`。如需精确定位，可单独写一次以下空块，优先于位置设置，标题自动生成。

~~~markdown
::: {#refs}
:::
~~~

Pandoc citeproc 决定条目、内容与顺序。默认采用随包的顺序编码 CSL，文献使用独立的 Word `[1]` 列表，单引用“编号项 → 段落编号”对应的 `REF _Ref… \r \h` 域，含方括号，可 Ctrl+单击跳转。合引 `[2, 3]` 共享一对括号，各数字使用独立 REF 域。复引指向原条目。另行指定作者年份制 CSL 时保留原有格式。数值 CSL 应输出连续的 `[1] ` 或 `1. ` 前缀与逐条可跳转的引文数字，避免压缩成无独立链接的范围。

缺失的键要向来源核实。未指定文献库时不检索或补造文献。用 `check` 并带上相同文献参数检查，交付时保留原始文献库和自定义 CSL。

## 分页

普通换页用独立段落 `\newpage` 或 `\pagebreak`，前后留空行。保留当前节方向和连续页码。模板可自动处理目录、摘要和参考文献，见[模板维护](templates.md#自动分页)。引用文献时不要为了分页重复写一个参考文献标题。

- `## 结论 {.page-before}` 将标题放到下一页。`.page-after` 到下一个同级或更高级标题前才生效，不拆开本章与下级小节。
- `## 摘要 {.own-page}` 相当于前后都分页，允许摘要跨页。与编号、书签合写为 `## 前言 {#intro .unnumbered .own-page}`。
- `.no-page-break` 取消本标题的自动分页，不覆盖单独的换页指令、前章显式要求的章后分页或分节。不要与其他分页属性合写。
- 位于开头或结尾且没有前后内容的换页指令不产生空页，重复请求会合并。文末的自动参考文献也算后续内容。`--review` 保留 W303 检查。核对独立页和下章开头，不为减少留白破坏指定分页。

## 分节

在顶层独立写空的分节块。它从下一页开始新的节，方向持续到下一个分节块或文末，页码连续。保留模板的纸张尺寸和边距，横向时互换纸张宽高。单纯换页优先用 `\newpage`。不要在文件首尾或连续放置空节。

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
