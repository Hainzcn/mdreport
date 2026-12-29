---
name: mdreport
description: 用 Markdown 撰写和维护中文报告，按模板程序化生成可编辑的 Word 文档（DOCX），无需为每份报告编写 Python 排版脚本。可从旧 DOCX 提取样式预设，生成空白或填写版封面。适用于根据材料起草、续写、润色、检查或转换已有稿件。支持 Word 原生多级列表、自动目录、题注与交叉引用域，可将 LaTeX 转为可编辑公式，另可导出 PDF 和预览图。处理已有 Word 文档中的修订或批注时改用文档编辑流程。
---

# 用 Markdown 撰写和生成 Word 报告

## 先按任务选入口

- **复用旧报告的样式**按[模板维护](references/templates.md#首次导入)预览映射和匿名试排，区分项目模板与个人预设。仅用户要求设为常用默认时运行 `set-default`。
- **空白封面或带封面报告**按[封面指南](references/covers.md)操作。独立空白封面用 `cover --template course --blank -o "封面.docx"`。按次装入报告用 `--cover` 或 `--cover-template "user:校内"`，也可在项目中配置 `cover`。复用旧报告的封面时先用 `import-template --extract-cover --review` 查看留存预览。检查 `summary.cover_ready`，按 `cover.signature_fields` 核对署名条目和顺序。导入成功后按 `cover-values.yaml` 的占位词注释填写，分享前检查图片和填写内容。
- **仅转换**直接 `build`，保留原文和资源。影响导出的语法问题另行说明。
- **仅检查**用 `check` 报告位置和原因，不改稿、不导出。
- **局部修改或润色**只处理指定范围，按需查[中文表达](references/language.md)的相关段落，保留事实、限定条件、数据、单位、公式、引用和结构。
- **新写、续写或大幅重写**在动笔前读[写作速查](references/writing-checklist.md)。只需 Markdown 时交付 UTF-8 源稿和所用资源。

简单任务不建工作记录，短稿直接写。专项文档按需查阅。

**多轮分析、绘图或分批撰写**按[分阶段工作流](references/workflow.md)先定提纲与图表用途，沿用已有项目笔记。

**绘图规范**

- 图中仅保留必要的题注和标注，尽量精简。禁止在图中展开说明，解释与分析写在图后的正文中。
- 绘制时尽量让图表主体尽量占满画布，或是导出时裁去四周空白，不留白边。

**绘图后、切换报告或上下文压缩后**，核对最新要求、当前源稿和进度（如有，见 `.mdreport/work/<源稿主名>.md`）。回到正文前重读写作速查，只取本节材料。仅剩导出或复核时直接继续。

## 导出和检查

在技能目录运行，替换为报告绝对路径。默认在原稿旁生成同名 DOCX，通常会覆盖已有成品。另存用 `-o "目标路径.docx"`。

Markdown 的 `build` 和 `check` 自动读取原稿同目录的 [mdreport.yaml](references/templates.md#项目导出设置)，可指定模板、文献库、引文样式和目录。指定 `--project` 时只查该目录。命令行参数优先，`--no-project-config` 跳过项目设置，`--no-toc` 取消本次目录。其余候选文件只提示，勿自动套用。

~~~powershell
python "./scripts/mdreport.py" build "报告.md" --agent
~~~

需要 PDF 加 `--pdf`，生成版式预览加 `--review`。用 `--preflight` 检查占位、题注和[转义](references/escaping.md)，单查转义用 `--check-escaping`。`--check-language` 只提示部分聊天残留和相邻重复句。

~~~powershell
python "./scripts/mdreport.py" check "报告.md" --preflight --check-language --agent
python "./scripts/mdreport.py" build "报告.md" --pdf --review --preflight --agent
python "./scripts/mdreport.py" check "报告.docx" --agent
~~~

自动化用 `--json` 替换 `--agent`，先看 `summary.output_docx`、`output_pdf` 和 `docx_ready_as_is`。发生 W302 另存时只核对实际路径，复核基准和优化命令沿用原 `-o`。DOCX 仅查书签和引用。

原稿中的 [Mermaid 图](references/syntax.md#mermaid-图)会自动转为内嵌 PNG。直接使用 `mermaid` 围栏或引用本地 `.mmd`，保留可编辑源码。渲染这些图需要 Node.js 20+ 和 PyMuPDF。E123 时按行号排查，勿将源码当成成图交付。

两个内置模板的 Mermaid 主题均为 `default`。按[主题设置](references/templates.md#mermaid-主题)读取个人偏好与项目配置，保留单图指定的主题。仅本项目换色时可在 `mdreport.yaml` 写 `mermaid: {theme: technical}`，不要改动其他项目的偏好。

## 最小示例

首个 `#` 是题目。`##` 至 `####` 对应 Word 标题一至三级，不手写章号。表题独立成段放在表格上方。下例可直接构建，详见[输入约定](references/syntax.md)。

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

Markdown 表格最终会转换为可编辑的 Word 表格。表题标记可用 `<!--mdr:id=测量数据 cols=1,2,2-->` 指定三列的相对宽度。保持表头和单元格精简可读，按导出后的实际版面复核。未经用户明确要求，不得自行改用横向页面。

新稿用中文稳定标识和可读链接。插图、换路径或调序时保留标识，`check` 和 `build` 均建议加 `--caption-number-mode auto`。旧稿默认保留手写编号。遇到 W124 时先核对目标，再按[长报告](references/publishing.md#交叉引用)用 `sync` 预览改动。不要按当前图号猜测缺失的目标。

| 独立对象 | 正文引用 |
|---|---|
| `![图 1　速度曲线](曲线.png)<!--mdr:id=速度曲线 width=11cm-->` | `如[图 1](#速度曲线)所示` |
| `表 1　测量结果<!--mdr:id=测量数据-->` | `见[表 1](#测量数据)` |
| `$v=s/t$<!--mdr:id=速度公式-->` | `按[式(1)](#速度公式)计算` |

- **标题**默认显示“一、”“1.1”“1.1.1”。摘要、附录、参考文献等默认免编号。模板可设 `numbering.level1_style: arabic`。用 `[](#原理){.number}` 引用章号或节号。标题末尾加 `{.unnumbered}` 或 `{-}` 免编号，加 `{.numbered}` 强制编号。
- **公式**用 `$x$` 写行内公式，用 `$$` 包围独立公式。需编号时把公式单独成段，写法见上表。导出后 Ctrl 单击编号可跳转。
- **图片**独占一段，路径相对 Markdown 文件，含空格时用尖括号包住路径。分章编号另加 `--caption-numbering chapter`。旧式 `{#id}` 和 `[](#id)` 可继续使用。
- **特殊字符**按[转义规则](references/escaping.md)处理。例如表格单元格中的 `A|B` 写成 `A\|B`。代码用围栏并保留语言标识。
- **分页**。`default` 和 `academic` 均让自动目录、中英文摘要各自独立排版，参考文献、附录和致谢另起一页。其他章节可写 `## 实验记录 {.own-page}` 独立排版。手动换页时在顶层单独一段写 `\newpage`。
- **目录和文献**用 `--toc` 生成 Word 原生目录，用 `--bibliography sources.bib` 指定文献库，正文写 `[@key]`。默认将文献放到首个附录前，也可用 `--bibliography-position end` 放在文末。交叉引用、横向分节和更新域见[长报告](references/publishing.md)。

## 模板和环境

默认模板 `default` 使用 11 磅正文、单倍行距和三线表。指定模板用 `--profile 模板名` 或 YAML 路径。用户或样板要求小四、1.5 倍行距时可选 `academic`。仅调整图宽时继承 `default`。导入 DOCX 样板、修改样式见[模板维护](references/templates.md)。

构建会检查源稿和 DOCX 结构。环境排查用 `python "./scripts/mdreport.py" doctor`，复制推荐命令后替换路径。安装用 `python install.py`。DOCX 需 Python、PyYAML、Pandoc 和至少一个可用的 Word 或 LibreOffice。E205 时停止导出。预览另需 PyMuPDF。

PDF 在 Windows 优先用 Word 和 pywin32，失败时回退到 LibreOffice。其他平台用 LibreOffice。`--renderer word` 或 `--renderer libreoffice` 固定引擎。仅用 `--review` 时清理临时 PDF。已有文档用 `python "./scripts/mdreport.py" pdf "报告.docx"` 导出。

## 核对与交付

- W321 时核对两行说明，精简数据格。W322 标有 `fragment` 时优先处理单位或括号断行。W322 须查看每张独立高清局部图。允许改写时须精简并重建，必要保留时说明原因。仅转换原稿时保留原文并报告问题。同表同页的 W317 和 W322 共用一张图，紫色 F 表示同排风险。若 `review.table_review.status` 为 `partial`，按 `unknown` 核对未测格，不能据此判定原文缺失或没有折行。
- 获准调整版式时，可直接运行留白诊断给出的方案命令。A 缩小单图，B 联合缩小同节前序图和下页目标图，C 放大填补。每图相对基准默认最多调整 25%。查看区间图并核对 `optimization.interval.boundaries` 中的分节页留白变化，再决定保留、切换或 `optimize 报告.md --undo`。切换和撤回沿用原输出路径。

- 构建摘要列出公式、图片和表格数量。诊断中的 `line` 指向源文件，`page` 指向渲染页。按编号查[故障排查](references/troubleshooting.md)。允许缩小题目时可用 `--fit-title` 试排，最多缩小 2 磅。
- 使用 `--toc` 时确认 `summary.toc_populated` 为真。`toc_state` 为 `word` 或 `compatibility` 时分别核对 Word 或 LibreOffice 页码。`pending` 表示空域，需在 Word 更新整个目录并保存。PDF 中有目录不能证明 DOCX 目录已填充。允许使用兼容目录时可加 `--toc-fallback libreoffice`。
- `review` 为 `ready` 或 `warnings` 时逐张查看 `preview`，红底页码对应诊断页。`review.recommended_images_to_view` 优先列总览与代表图。若 `summary.recommended_truncated` 为真，按需从 `page_map` 放大其余问题，W322 仍按表核对。用 `review.page_map["2"]` 查第 2 页的总览、整页和局部图，用 `--review-pages 2,4` 额外放大指定页。
- 重建用 `--review-against latest --reviewed-pages 1,2`，只填基准中实际看过的页码。仅复用画面和告警均未变的已确认页。按 `pending_pages` 看待审页，`page_shift` 对照新旧页码。
- 只交付本次生成的文件。PDF 导出失败时交付 DOCX 并说明原因。未查看预览时说明尚未复核版式。

清理前用 `clean 报告.md --keep-runs 3 --dry-run` 预演，保持原 `-o` 路径。实际清理去掉 `--dry-run`。
