# mdreport

mdreport 是一款面向智能体的技能，用于程序化生成 Word 报告（DOCX）。**用 Markdown 撰写和维护源稿，一条命令即可按模板生成可编辑的报告。**

智能体可以专注于分析材料、组织论证和核对数据，无需为每份报告编写和维护大段 Python 排版脚本。修改结论、补充图表或调整章节时，只需编辑 `.md` 文件，改动可以逐行对比。换用另一套 Word 模板时，直接用原稿重新生成即可。

## Word 原生功能

- **多级列表与自动目录**　一级至三级标题使用 Word 原生多级列表编号。加上 `--toc` 即可插入目录域，Word 根据标题生成目录并更新页码。
- **题注与交叉引用**　图表题注和公式编号使用原生 `SEQ` 域，正文通过 `REF` 域引用编号。在 Word 中可以跳转到引用目标，也可以更新域刷新编号。
- **可编辑公式**　源稿中的行内和独立 LaTeX 公式经 Pandoc 转换为 Word 原生公式（OMML），交付后仍可用 Word 公式编辑器修改。
- **模板与样式**　标题、正文、题注和表格使用模板中的对应样式。可导入已有 Word 样板，复用字体、页边距和页脚等设置，也可保存为用户预设。
- **报告封面**　支持[独立空白封面和报告装配](skill/references/covers.md)，用 Word 制表位居中填写署名。

## 构建流程

mdreport 提供命令行接口，便于在脚本中批量生成报告。除了 DOCX，还可以导出 PDF 和带页码的 PNG 预览图，用于交付和版式复核。

```
Markdown → 源文件检查 → Pandoc → 样式后处理 → 结构校验 → DOCX
  可选目录 → Word 根据标题生成目录并写入原生域结果
  预览或 PDF → Windows 优先 Word，其他平台用 LibreOffice → 导出一次 PDF → 页面检查、PNG 总览和可选交付 PDF
```

## Mermaid 自动渲染

内置 `default` 和 `academic` 两个模板均使用 Mermaid 的 `default` 主题。用户配置、模板和项目支持 14 个官方主题选项，以及灰度 `academic`、工程蓝 `technical`、多色 `colorful` 和高对比 `presentation` 四种报告预设。可查看[主题效果对照图](docs/verification/v2.13/mermaid-themes.png)和[主题列表及优先级](skill/references/templates.md#mermaid-主题)。

可将[示例配置](skill/assets/examples/config.yaml)复制到用户主目录的 `.mdreport/config.yaml`。例如下列个人设置只改变学术模板的主题。

~~~yaml
mermaid:
  profiles:
    academic: neutral
~~~

仅为一个项目换色可在 `mdreport.yaml` 中写 `mermaid: {theme: technical}`。单图的 `config.theme` 仍可覆盖报告主题。用 `doctor --profile academic --json` 核对模板的 `mermaid_theme`，用 `check 报告.md --json` 查看每张图实际使用的主题。

`check` 验证图表，`build` 离线渲染并把 PNG 嵌入 DOCX。同一份源码在一次构建中只渲染一次。Markdown 和外置 `.mmd` 保持原样，源稿目录不会多出 PNG 文件。

~~~markdown
```mermaid
flowchart LR
    A[信号输入] --> B[放大] --> C[输出]
    C -. 电平反馈 .-> B
```
~~~

也可使用 `![图 1　信号通路](AGC-feedback.mmd)<!--mdr:id=信号通路 width=15cm-->`。代码块加题注、图宽和交叉引用的写法见[输入约定](skill/references/syntax.md#mermaid-图)。轻量版内置 Mermaid.js 13.0.0 的流程图、时序图、类图、状态图、实体关系图、甘特图、饼图和思维导图插件。

运行 `doctor` 核对可选依赖。用户无需安装 npm 包、浏览器或 Mermaid CLI。缺少依赖、图表类型不支持或语法有误时，E123 会指出位置，已有成品保持不变。若只需展示代码，请用 `text` 围栏。构建时图内典型字号估计小于 6 磅会报告 W323，建议对照预览核实。

开发者更新渲染器时，在 [tools/mermaid](tools/mermaid) 下依次执行 `npm ci --ignore-scripts` 和 `npm run build`，同步提交生成的 `src/vendor/mermaid.mjs` 和[第三方许可](skill/licenses/Mermaid.txt)。常规打包直接复用预构建文件。

## 相对图高和可撤回的留白优化

用 `![图 1 实验结果](a.png){#fig-a width=12cm height-delta=-1cm}` 相对基准高度等比缩小。也可写 `height-delta=+5mm` 或 `height-scale=90%`，二选一。增减量支持 cm、mm、pt、in。默认 `fit=contain`，显式 `fit=stretch` 固定宽度，会改变纵横比。每次从未调整的受限尺寸计算。详见日志 `trace.figure_sizes`。

~~~powershell
python src/mdreport.py build 报告.md --review --pdf --agent
python src/mdreport.py optimize 报告.md --issue gap-01 --apply A --agent
python src/mdreport.py optimize 报告.md --issue gap-01 --apply B --agent
python src/mdreport.py optimize 报告.md --undo --agent
~~~

使用实际诊断的 `schemes[].apply_argv` 绑定运行 ID 和输出路径。A 缩小一图，B 联合调整同节前序图片与下页目标图，C 放大填补留白。无可靠锚点、保护分页或空间不足时不提供对应命令。仅在获准修改源稿时执行。试排会检查同一引擎下的留白率、页数、图题、越界和表格风险，通过后回写图片属性、成品和日志，并推荐一张低清区间图。预览不会自动标为已确认。

每张图的自动调整默认限于基准高度的 ±25%，扣除已用额度，仍受版心、清晰度和锁定尺寸约束。B 可从纯正文页向前找图。试排中若下一页又出现图片留白，可把新目标图一起纳入。默认最多试排 5 次，在已通过的候选中保留总调整量最小的一次。`optimization.selected_attempt` 从 1 开始计数。

`optimization.interval` 对比最早调整页至下一个受保护分页之间的连续正文。检查最大留白、累计留白和各页增量。正文新增长段留白或区间指标变差时拒绝该次结果，允许 1 个百分点的测量误差。分节等受保护页单列在 `boundaries` 中，不计入正文指标。重点查看这些页是否出现可接受的留白，再决定是否保留。

同一问题切换始终取原稿，重复应用不叠加。多处优化按后进先出撤回。快照含原稿和成品，保存在输出目录的 `.mdreport` 内，请按原文档的保密要求管理。切勿编辑快照。文件冲突时先检查差异，再重新复核。中断后用相同路径重新运行优化命令恢复。仅要求预览时保持原 PDF 不变。

~~~yaml
review:
  table: {enabled: true, warning_lines: 2, severe_lines: 3, severe_wrapped_cells: 3, ignore_manual_breaks: true}
  optimization: {max_change_ratio: 0.25, max_trials: 5, safety_pt: 8}
~~~

## 系统要求

| 依赖 | 版本 | 用途 | 说明 |
|---|---|---|---|
| pandoc | 3.12.1（已验证） | Markdown → docx | 须位于 `PATH` |
| Python | ≥ 3.8（验证于 3.10.11） | 运行脚本 | 无需安装本工具，源码目录直接执行 |
| PyYAML | 6.0.3（已验证） | 读取配置 | `pip install pyyaml` |
| LibreOffice | 26.8（已验证） | Word 不可用时必需 | 自动探测常见安装路径，或 `PATH` 中的 `soffice` |
| PyMuPDF | 1.28.2（已验证） | 读取页数、生成预览、页面提示和 Mermaid 插图 | `python -m pip install pymupdf`，导出 PDF 本身无需它 |
| Node.js | ≥ 20（验证于 24.13.0） | 仅 Mermaid 图表需要 | 运行 `node --version`，确保位于 `PATH` |
| Microsoft Word 和 pywin32 | Windows 首选 | 更新目录、页码并原生导出 PDF | 安装 Word，在同一 Python 执行 `python -m pip install pywin32` |

不需要页码缓存时可用 `--page-cache off` 跳过页码计算。[语义分页](#语义分页)规则仍会写入 DOCX。导出 DOCX 或 PDF 均须有可用的 Word 或 LibreOffice。Windows 首选 Word。两者都不可用时 E205 在转换前停止，已有成品保持不变。Microsoft Print to PDF 无法代替排版引擎。

## 安装与部署

直接安装 Codex 技能可从 [最新发布页](https://github.com/Hainzcn/mdreport/releases/latest) 下载带版本号的 mdreport 技能包，解压到 Codex 技能目录。确认存在 `mdreport/SKILL.md`，再运行 `python mdreport/scripts/mdreport.py doctor` 检查依赖。

命令行工具和默认模板位于 `src/`。安装上表所列的必需依赖后，在仓库根目录生成独立的 Codex Skill 并运行测试。

~~~powershell
python package_skill.py
python -m unittest discover -s tests -v
~~~

打包脚本从 src/ 读取运行脚本、profile.yaml 和参考文档，合并 skill/ 下的技能说明、界面元数据和参考资料。将生成的 **dist/mdreport** 整个目录放到 Codex 技能目录下，或解压 **dist/mdreport.zip** 到该目录。skill/ 仅含说明源文件，不能单独安装。打包不修改已安装的技能。

默认模板已随包提供。技能内入口为 scripts/mdreport.py，配置为 assets/profiles/default.yaml。下文的命令从仓库根目录执行。参见 [开发计划](docs/开发计划.md) 和 [验证记录](docs/验证记录.md)。

先准备 Python ≥ 3.8 和至少一个 Office 引擎。在仓库或技能解压根目录执行一条命令。

~~~powershell
python install.py
~~~

入口使用当前解释器安装 PyYAML、PyMuPDF 和 Word 自动化所需的 pywin32。缺少 Pandoc 时 Windows 可通过 winget 安装。不会安装 Office。随后自动运行环境自检和 [DOCX、PDF、预览冒烟样稿](smoke.md)。仅导出 DOCX 或 PDF 可单独安装 PyYAML 和对应的引擎依赖。

`doctor --json` 通过 `environment.engines` 区分发现与验证。用临时 DOCX 独立试导出 PDF，优先使用验证通过的 Word，必要时验证 LibreOffice。可查看 `ready`、`recommended_argv` 和 `repair_argv`。检查源码、查询模板、清理和撤回无需启动 Office。

## 快速开始

```bash
python src/mdreport.py build report.md                    # 快速导出 DOCX
python src/mdreport.py build report.md --agent --review   # 同时生成待查看的预览
python src/mdreport.py build report.md --pdf --review --json  # 交付两种格式并返回 JSON
```

输出文件默认与源文件同目录、同名。只需其中一种工作流时执行对应的一条命令。

### 撰写、润色、转换与检查

[技能入口](skill/SKILL.md)按任务分流。仅转换时直接构建原稿，仅检查时执行 `check`。局部润色只处理指定范围，按需查[中文表达](skill/references/language.md)。短稿动笔前读一份[写作速查](skill/references/writing-checklist.md)即可，不需要另写提纲或进度文件。

涉及大量分析、绘图或多份报告时，按[分阶段工作流](skill/references/workflow.md)先明确图表用途，再分析和写作。绘图后或上下文压缩后回到正文前，重读速查并核对当前报告的证据。需要跨阶段恢复时优先复用已有项目笔记，必要时在源稿旁用 `.mdreport/work/<源稿主名>.md` 分别记录进度、证据和下一步。工作记录由智能体维护，CLI 不会自动创建、读取或要求它。

下面的[合成样稿](tests/fixtures/writing-valid.md)自带含空格路径的图片、公式和引用。在仓库根目录运行以下命令。安装后将 `src/mdreport.py` 换成技能目录下的 `scripts/mdreport.py`，输入路径换成实际稿件。

~~~powershell
python -B src/mdreport.py check tests/fixtures/writing-valid.md --check-escaping --check-language --json
python -B src/mdreport.py build tests/fixtures/writing-valid.md -o dist/示例.docx --preflight --check-language --agent
python -B src/mdreport.py check dist/示例.docx --agent
~~~

`check` 与 `build` 共用只读检查。`--preflight` 检查题注、占位和转义。`--check-language` 仅提示部分聊天残留和相邻重复句。随包的中文表达规范保留 Humanizer-zh 的六组 31 条规则和对照示例，供撰写与润色时参考。程序不会按词表替换专业术语。打包和运行无需安装 Humanizer-zh，详见[来源与版本](skill/references/language.md#来源与维护)和[MIT 许可](skill/licenses/Humanizer-zh.txt)。

可用 `python -B src/mdreport.py check tests/fixtures/writing-errors.md --preflight --check-language --agent` 观察诊断。第 11 行多出一列，原有 E101 仍使命令返回 1。第 13 行的 W118、第三行的 I120 和第五行的 I121 分别定位疑似未闭合公式、交互残留和重复句。新增提示本身不阻止导出。复杂嵌套、非默认 reader 或未标明的引文可能漏报或误报。请用相同配置核对导出件中的字符、列数、公式和跳转，回到材料核实结论。

### 多级标题编号

Word 标题一到三级共用一套原生多级列表。正文中的有序列表和项目符号独立计数。Markdown 只需写标题，默认按下表排版。

| Markdown | Word 样式 | 显示结果 |
|---|---|---|
| `# 测量报告` | 文档题目 | 测量报告 |
| `## 摘要 {.unnumbered}` | 标题一 | 摘要 |
| `## 测量方法` | 标题一 | 一、测量方法 |
| `## 数据分析` | 标题一 | 二、数据分析 |
| `### 原始读数` | 标题二 | 2.1 原始读数 |
| `### 速度核对 {#speed}` | 标题二 | 2.2 速度核对 |
| `#### 全程计算` | 标题三 | 2.2.1 全程计算 |
| `## 附录 A　复算步骤 {-}` | 标题一 | 附录 A　复算步骤 |

模板设置 `numbering: {level1_style: arabic}` 时，标题一使用“1. 标题”，二、三级仍使用“1.1”和“1.1.1”。默认 `chinese` 使用“一、标题”。

用 `{.unnumbered}` 或简写 `{-}` 让当前标题免编号。它保留标题样式、书签和目录项，不消耗同级序号，下级标题也不会误接上一章的编号。摘要、附录、参考文献、致谢和目录等标题一默认免编号，可用 `{.numbered}` 覆盖。编号子标题需要有编号的上级。详见 [输入约定](skill/references/syntax.md)。

旧稿中符合当前序号的“一、”“1.”等手写前缀可自动迁移为列表编号。例如第二章下的“1. 采集”会显示为“2.1 采集”。免编号名单中的标题一会去掉可识别的旧序号。如果要保留手写编号，给该标题加 `{-}`，或在项目中设置 `numbering.enabled: false`。源文件保持原样。

~~~powershell
python src/mdreport.py build tests/fixtures/numbering.md --toc --pdf --agent --review -o dist/numbering.docx
~~~

### 语义分页

从 v2.10.0 起，`default` 和 `academic` 都默认自动分页。`--toc` 生成的目录、中文摘要和英文摘要各自独立排版，参考文献、附录和致谢另起一页。普通章节自然续排。题目和姓名行留在目录之前，因此启用目录时通常会有一张题目页。

沿用旧版的连续排版时，在项目 YAML 中继承所选模板并设置 `pagination: {enabled: false}`。只想让目录与正文连续排版时，改用 `pagination: {toc_own_page: false}`，摘要等章节仍按各自的规则分页。

要让下一段换页，在正文顶层独占一段写 `\newpage` 或 `\pagebreak`，前后留空行。只需分页时无需分节。普通段落和标题使用 Word 原生“段前分页”，新页不增加空行，页码连续。已在页首的段落不会再多翻一页。

~~~markdown
## 摘要 {.own-page}

摘要可自然跨页。

## 测量方法 {#method}

这里开始正文。

\newpage

第二组测量记录。
~~~

| 标题属性 | 行为 |
|---|---|
| `.page-before` | 标题从新页开始 |
| `.page-after` | 章节结束后换页，下级小节仍属于本章 |
| `.own-page` | 相当于同时设置前两项，可占多页 |
| `.no-page-break` | 取消该标题的自动分页，保留显式指令及已有分节 |

属性可以和书签及编号属性合写，如 `## 前言 {#intro .unnumbered .page-before}`。章节在下一个同级或更高级标题前结束。文首、文末和重复的分页请求会合并或略过，已有分节处不重复换页。使用 `--bibliography` 时，自动生成的参考文献也算后续内容。分页示例见[样稿](tests/fixtures/page-breaks.md)。

~~~powershell
python src/mdreport.py build tests/fixtures/page-breaks.md --toc --bibliography sources.bib --review -o dist/pages.docx
~~~

以下项目配置适合需要题目独占首页、每章另起一页的长报告。自动规则匹配 Word 标题一，标题名单忽略空格和英文大小写，附录可以带序号和说明。可用 `doctor --profile 项目.yaml --json` 检查 `pagination`。

~~~yaml
extends: default
pagination:
  title_page: true
  chapter_page_before: true
~~~

`title_page` 将题目与紧随的信息行放在一起。`toc_own_page` 仅在生成目录时生效。`own_page_titles` 指定独立排版的章节，`page_before_titles` 指定另起一页的标题。自定义名单会替换[默认名单](src/profile.yaml)，写 `[]` 可清空。关闭 `enabled` 只停用模板自动规则。标题属性优先于本标题的模板规则，显式换页与分节始终有效。`.no-page-break` 与同一标题的其他分页属性冲突时报告 E113。

有分页请求时，`build.json` 的 `trace.page_breaks` 记录原因、目标标题和是否合并到已有分节。`--review` 在能确认分页意图时将 W320 和 W301 降为信息，独立章节仅在末页豁免留白比例检查。`review.page_map` 的 `whitespace_exemption` 可为 `cover`、`toc` 或 `independent`。重复标题和复杂排版可能使识别失效。疑似空白页仍检查 W303。

### 长报告示例

下面的命令用仓库内的 [模拟测量报告](tests/fixtures/publishing.md) 和 [演示文献库](tests/fixtures/sources.bib) 生成三节文档。第二节横排宽表，第三节恢复纵向。示例数据和文献均为虚构。

~~~powershell
python src/mdreport.py build tests/fixtures/publishing.md --profile academic --toc --bibliography sources.bib --review --pdf --agent -o dist/demo.docx
~~~

- `--toc` 插入一个空的原生 `TOC \o "1-3" \h \z \u` 域。`--toc-depth 2` 只收录前两级。默认由 Microsoft Word 更新整个目录并重新分页。工具核对目标后，从临时副本取回 Word 生成的显示内容、目录书签和页码域，保留原稿中的公式、图表、样式和其他引用。
- `page_cache.toc` 为 `word` 表示 Word 已生成目录，`pending` 表示空域待更新。若 Word 不可用或核对失败，报告 W409。请在 Word 中按 Ctrl+A、F9，选择更新整个目录并保存。此时仍可用 `build --toc --pdf` 生成带目录的 PDF，PDF 预览不能证明 Word 目录已填充。
- `summary.toc_state` 表示目录模式。启用目录时检查 `summary.toc_populated`，缺少目录或页码缓存时 `summary.docx_ready_as_is` 为假。`--toc-fallback libreoffice` 可让自动页码缓存优先尝试 Word，失败后用兼容目录。缺少 pywin32 时，`doctor --json` 提供当前解释器的 `repair_argv`。
- 显式选择 `--page-cache libreoffice` 时保留旧的兼容方式，脚本预填目录项，LibreOffice 提供页码，标记为 `compatibility`。需要原生 Word 结果时请使用默认模式或 `--page-cache word`。
- `## 实验结果 {#results}` 可用 `[](#results)` 引用标题文字、`[](#results){.number}` 引用章节编号、`[](#results){.page}` 引用页码。`[4.5 节](#results)` 这类过期编号由 W124 提示，`sync` 可同步，导出使用当前实际编号。图表和带标识的独立公式使用 SEQ 计数，正文通过 REF 跳转并更新。自定文字可用 `[指定文字](#results){.literal}` 固定。
- 在 Word 中修改后，全选更新域、更新整个目录，再检查前向引用。需要时再次更新域。保存重开后可用 `check 报告.docx` 检查失效书签。
- `[@key]`、`[@first; @second]` 使用本地文献库。默认顺序编码 CSL 配合 Word 原生 `[1]` 列表与正文 REF。支持自定义 CSL，作者年份制保持原有格式。文献库和 CSL 相对 Markdown 文件解析。文献默认放在首个附录前，可用 `--bibliography-position end` 指定文末，或用独立的 `::: {#refs}` 空块指定位置。
- `features` 给出目录项、文档内链接、参考文献段落和节数。详见 [长报告语法](skill/references/publishing.md)。

## 视觉复核

预览和交付 PDF 共用一次 PDF 导出。Windows 默认复用更新目录和页码的 Word 实例，Word 不可用时尝试 LibreOffice。PyMuPDF 从同一份 PDF 读取文字、图片和线条的坐标，检查分页并绘制预览。只加 `--review` 时临时 PDF 会自动清理。`page_cache.renderer` 和 `renderer.name` 分别记录页码来源和 PDF 渲染引擎。交付 DOCX 时请在 Word 核对关键页。两种引擎的实测差异见[验证记录](docs/验证记录.md)。

用 `--agent --review` 构建后，打开每个 `preview` 路径。总览根据纸张宽高自动分行，页间距为 4 像素，按从左到右、从上到下的顺序阅读。保留整页和页边距。默认每张 8 页，按 4 列 × 2 行排列。横向页保留比例，最后一张不足 8 页自动紧凑分行。可用 `review.pages_per_sheet` 设为 1～8 页。长文档的文件名标明页段。

总览和高清图在每页左上角显示常规字重的页码。**绿色数字**表示该页没有触发自动分页警告，**红底白字**表示需重点查看。两种标记均只写入 PNG，交付文件不加标记。要额外查看某几页的高清图，可用 `--review-pages 1,3`。

- **W320** 普通非末页留白超过 55% 时提示，下页顶部有可定位插图时默认降至 25%，同时给出剩余高度、图块高度、缺口和预计缩放比例，超过 75% 提高优先级。对照 `page` 和 `related_page` 检查下页开头的图片、表格和段落。识别到主动分页或分节时默认降为信息，独立封面与目录页可识别时跳过。见[调整留白与告警](#调整留白与告警)。
- **W301** 在多页文档的末页版心底部留白超过 75% 时提示。单页短稿默认跳过。对照前一页和末页总览，识别到文献自然续排、主动分页或分节时降为信息。
- **W303** 提示正文区域疑似空白。优先使用模板页边距，纸张尺寸无法对应时忽略顶部和底部各约 7.5%。
- **W305** 提示图与图题跨页。对照 `page` 和 `related_page`，两页都生成高清图。通过 DOCX 的题注文字匹配下一页页首和上一页的图像位置。
- **W306 / W308** 提示页尾标题或表题下未发现正文、图片或表格。使用 DOCX 段落样式、PDF 书签和渲染位置，排除页脚页码。
- **W309 / W307** 分别表示超出纸面和超出版心，预览使用红框和橙框。先排查疑似裁切的 W309。同页多处越界分别输出局部图。文字越界附 `tail_text`、末尾字体推断的 `span_type` 及 `trailing_space_trimmed`。普通文字默认容差 4 pt，LibreOffice 默认 6 pt。W307 局部图中蓝色虚线标出版心边界，W309 红线标出纸面边界。JSON 给出 `priority`、`kind`、`region`、`edge`、`excess_pt` 和 `bbox_pt`。坐标原点为左上角，单位为磅。可定位时附附近文字和源行。
- **W310** 表示公式预计无法放入单元格，提供表号、行列、所需与分配宽度。公式文字可唯一定位时裁剪所在行与相邻行。仅定位到页时回退至高清整页。没有可靠页码时按表号查总览，再用 `--review-pages` 放大。
- **公式编号** 将 `$v=s/t$<!--mdr:id=速度公式-->` 独占一段，正文写 `[式(1)](#速度公式)` 或 `[速度公式](#速度公式)`。公式使用当前节的居中制表位，编号使用右对齐制表位，长公式预留不足时另行排号。编号使用 SEQ，引用使用带 `\h` 的 REF 域，正文中的编号可跳转并保持正文样式。按章编号与图表共用 `--caption-numbering chapter`。`--review` 在 `review.equations` 返回实测偏差，W314 附局部图，W315 表示无法定位。
- **内部链接** 由 `build` 和 `check 成品.docx` 共用同一统计逻辑。统计正文 XML 中的书签超链接及 REF、PAGEREF 域。目录内的页码域随目录链接只计一次，仍检查目标书签。`fields` 包含其他域，不能当作链接数。
- **原稿与版式** 通过 JSON 的 `diagnostics[].category` 区分（`source`、`layout`）。W115 保留行号、数量和提示，级别为 `info`，不会单独触发 `WITH WARNINGS`。
- **题目试排** 可用 `python src/mdreport.py build report.md --fit-title --agent`。额外调用一次所选渲染引擎 并用 PyMuPDF 检测孤字，按半磅调整，最多缩小 2 磅。显式字号和手动换行优先。自动开启最终预览，仍有孤字时保留 W311。试排失败时保留原字号并提示 W407。
- **配置建议** W311 可测得字号时、W312 受可放宽的配置上限限制时，输出可合并的 `suggested_yaml` 片段。I117 列出项目模板、同名 YAML 和以 profile 或 mdreport 为独立后缀的配置候选。传入 `--profile` 后不再推荐。
- **W311** 提示题目末行孤立的汉字，排除显式换行。可在继承 `default` 的项目配置里设置 `styles.title_size_pt: 20`，允许半磅值。省略时保留模板字号。
- **W321 / W322** 按 Word 表格渲染后的自然折行判级。两行说明文字通常只提示。任一格至少三行、同表至少三格数据折行或检测到单位等末行碎片，须查看独立高清图，按权限精简和复核。行列从 1 开始，含表头。两行黄框，三行及以上红框。W317 紫色 F 表示短公式同排风险。同表同页的 W317 和 W322 共享高清图，按 `review.table_review.tables[].pages` 逐页核对，未定位的风险格见 `unlocated`。主动断行按最长一段计算。相邻单元格在 PDF 中被拼接时，结合字形坐标、列界和原文拆分。行内公式随正文统计，堆叠公式和行界不清的多行内容保留人工核对。见 `review.table_review` 的测量覆盖率和未知原因。合并格、复杂公式或文本无法对应时请人工核对。
- **W312** 提示图片受限，提供图号、源行、请求和实际宽度以及限制来源。`figure.landscape_max_width_cm` 和 `figure.portrait_max_width_cm` 分别覆盖横向节与纵向节的上限，默认沿用 `figure.max_width_cm`。
- **W116** 表示有引用键但未指定文献库。检查同目录的 BibTeX、CSL JSON 匹配数量和 CSL 候选，按需指定 `--bibliography` 和 `--csl`。不会自动选取或加载候选文件用于排版。
- 同页可有多条诊断。`review.flagged_pages` 列出红底页码，`review.details[].codes` 给出高清页对应的编号。自定义页框、特别浅的内容、多栏、分节或 PDF 文字无法提取时可能误报或漏报。
- `review: ready` 和 `review: warnings` 表示预览可查看。仍需实际检查分页、图题分离、表格越界等问题。LibreOffice 和 Word 的分页可能不同。普通构建不改源稿。

本次预览和详细日志位于请求路径旁的 `.mdreport/<请求主名>/run-<唯一标识>/`。W302 占用另存时 `summary.output_redirected` 为真，`requested_output` 记录请求路径，`output_docx` 和 `output_pdf` 记录本次成品。后续复核、优化和清理沿用原 `-o`。每次构建使用独立目录，保留 `build.json` 和本次生成的 PNG。临时 PDF 和渲染器工作目录会被清理。只认本次输出的路径，旧成品不会被当作转换结果。日志和图片可能含原文与本机路径，交付时按需选择。

### 增量复核

`--review-quality auto|low|standard|high` 自动开启预览，优先于项目配置 `review.quality`。默认 `auto` 使用标准总览，整组页码都有已确认的基准时使用低清。混合组含未确认页、新增页或基准局部图缺失时使用标准清晰度。低清、标准、高清的 A4 纵向页宽约为 300、600、900 像素。页面比较始终使用固定倍率的无标记像素。总览档位不影响高清整页和局部图。

`review.overviews[]` 的 `quality` 和 `reason` 记录实际档位与选择原因。`review.page_map["5"].crops` 每项包含 `code`、`path`、原框 `bbox_pt` 与裁剪范围 `crop_pt`。局部图不可用时查看 `detail`。`review.context_pages` 记录需一并查看的前页。`pending_images`、`pending_pixels` 统计本轮给出的待看总览、局部及高清整页入口，`elapsed_seconds` 为预览生成时间。

`review.page_map["18"]` 直接定位第 18 页所在总览和高清图，附未加标记页面的像素 SHA-256 及告警摘要。用 `--review-against 上次的build.json` 对照同一源文件，`changed_pages` 包含画面或警告变化的页，`removed_pages` 列出移除页。`--reviewed-pages 1,3` 表示已实际查看基准的第 1、3 页。只有已确认、画面和警告均相同的页面才计入 `reused_pages`。其余页面列在 `pending_pages`。未确认的页面即使没变也需复核。只有确实看过全部基准页才用 `all`。

### 跨页比较

先核对同一页码的完整画面与告警，再查找唯一、顺序一致的移页。跨页复用仍需旧页已确认、相关页一起平移、裁剪证据可用。只消除诊断中的页码平移，位置、偏差和净间距仍须相同。页脚页码也计入画面。插删页时重复画面、顺序冲突、仅文字相同的换图或缺少证据都会保留待审。旧日志沿用同页校验，缺少相对诊断摘要时仅在无告警时尝试跨页复用。

`review.page_shift` 用旧页码字符串映射新页码，例如 `{"2":3,"3":4}`。`removed_pages` 使用旧页码。`new_pages`、`changed_pages`、`reused_pages` 和 `pending_pages` 使用新页码。新增、移除根据可靠匹配之间的页数差推算，混合重排时无法唯一确定插删位置。最终以 `pending_pages` 和 `recommended_images_to_view` 为准。

### 标题和表格诊断

`--review` 的 W311 检查题目、各级标题、图表题注与可识别的首页信息行。手动断行后仅检查各段内部的自然折行。`--fit-title` 不缩小显式字号或手动断行的题目，也不修改章节标题和题注。表格给短公式与括号说明预留同排空间，W317 表示同排空间不足，W310 表示公式本身过宽。能根据列宽和唯一行内容定位时才报告单元格末行残片 W318 和续页疑似缺表头 W319。复杂公式、合并单元格、重复数据和 PDF 文字提取异常都可能漏检。

### 最近预览与清理

~~~powershell
python src/mdreport.py build report.md --review --json
# 实际看过上次的第 1 页后
python src/mdreport.py build report.md --review-against latest --reviewed-pages 1 --json
python src/mdreport.py clean report.md --keep-runs 3 --dry-run
python src/mdreport.py clean report.md --keep-runs 3
~~~

指定过 `-o` 时在重建和清理时使用相同输出路径。每次成功构建原子更新 `.mdreport/<输出主名>/latest_build.json`，有效预览另更新 `latest_review.json`。`latest` 读取后者指向的原始日志，不推定已查看。普通构建和失败构建不会覆盖有效预览。基准不存在、损坏或来源不符时，去掉复核基准参数，使用 `--review` 重建。显式日志路径仍可用。

`clean` 只处理指定源稿与输出位置的完整记录。默认保留最近 3 次成功构建、指针目标和正在使用的基准。活动目录、未知文件、链接和损坏记录跳过，指针异常时中止。先用 `--dry-run` 查看保留原因、候选路径和预计释放字节数。没有自动清理。项目模板在 `.mdreport/profiles`，请勿删除整个 `.mdreport`。

### 机器可读诊断

`build.json` 和构建、检查 JSON 采用 `schema_version: 1`。`summary` 汇总 `errors`、`warnings`、`infos`、`actionable_warnings`。缺图、重复标识和未解析引用分别计入 `missing_images`、`duplicate_anchors`、`unresolved_refs`，按出现次数统计。仅在 `checks_complete` 为真时把这些数值当作本次 Markdown 检查的完整结果。诊断按 `severity` 和 `actionable` 筛选，E101、E105 用 `subtype` 细分。需要定位时读取 `suggested_fix`、`artifact_path`（如有）。W314 的 `triggered_by` 列出越过阈值的测量项。`review.recommended_images_to_view` 优先保留总览和点名页，其余按每页每种诊断选代表图，常规上限为 20 张。`summary.recommended_truncated` 表示有省略，`all_issue_images_count` 统计高清页与裁剪图总数，所有图仍可从 `review.page_map` 找到。请单独核对 `review.status`。

## 命令行接口

```
python src/mdreport.py clean  <input.md> [-o <output.docx>] [--keep-runs 3] [--dry-run] [--json]
python src/mdreport.py build  <input.md> [-o <output.docx>] [--preflight] [--check-escaping] [--check-language] [--pdf] [--review] [--review-quality auto|low|standard|high] [--review-pages 1,3] [--agent | --json] [--rebuild-ref] [--profile <name|yaml>] [--toc] [--toc-depth N] [--bibliography <file>] [--csl <file>]
python src/mdreport.py doctor [--profile <name|yaml>] [--json]
python src/mdreport.py check  <input.md> [--preflight] [--check-escaping] [--check-language] [--profile <name|yaml>] [--bibliography <file>] [--csl <file>] [--agent | --json]
python src/mdreport.py check  <input.docx> [--agent | --json]
python src/mdreport.py pdf    <input.docx> [--agent | --json]
python src/mdreport.py styles [template.docx] [--profile <name|yaml>] [--json]
python src/mdreport.py profiles [--project <dir>] [--json]
python src/mdreport.py import-template <sample.docx> --name <name> [--project <dir>] [--scope project|user] [--mode faithful|enhanced] [--map role=style] [--extract-cover] [--confirm] [--json]
python src/mdreport.py set-default <user:name|default|academic> [--json]
python src/mdreport.py cover [--project <dir>] [--template course] [--blank] -o <cover.docx> [--pdf] [--review] [--json]
```

| 子命令 | 功能 | 输出 |
|---|---|---|
| `optimize` | 选用或撤回留白方案 | `--issue`、`--apply A/B/C` 或 `--undo` |
| `doctor` | 环境试导出 | 必需项、可选项和可用能力 |
| `build` | 转换、样式后处理、XML 合法性校验 | `.docx`；指定 `--pdf` 时附带 PDF |
| `check` | 只读检查 Markdown 或 Word 文件 | 返回 Markdown 摘要与诊断，或 DOCX 中的失效书签与引用 |
| `pdf` | 已有 docx 转 PDF | `.pdf`，附带页数 |
| `styles` | 检查模板的常用样式 | 文本列出匹配情况，JSON 给出候选与角色映射 |
| `profiles` | 列出内置、项目和用户模板 | 名称、作用域、配置路径 |
| `set-default` | 修改用户默认模板 | 内置名或 `user:名称` |
| `sync` | 预览题注和编号链接的同步差异 | 可用 `-o` 写同目录新 Markdown 副本 |
| `cover` | 导出可编辑的独立封面 | DOCX，可选 PDF 和预览 |
| `import-template` | 识别样式并按需保存 | 映射及注意事项，确认后输出配置路径 |

| 选项 | 适用命令 | 说明 |
|---|---|---|
| `-o, --output` | `build` | 输出路径；扩展名非 `.docx` 时自动修正。缺省为输入文件同名 `.docx` |
| `--pdf` | `build` | 转换完成后导出 PDF |
| `--renderer auto/word/libreoffice` | `build`、`pdf` | 默认自动选择，指定引擎时不回退。兼容页码模式需使用 LibreOffice |
| `--review` | `build` | 生成总览、可疑页提示和对应的高清图。单独使用时不发布 PDF |
| `--review-quality` | build | 总览清晰度，可用 `auto`、`low`、`standard`、`high`，自动启用预览 |
| `--review-pages` | build | 指定高清页，页码从 1 开始，逗号分隔，自动启用预览 |
| `--review-against`、`--reviewed-pages` | build | 基准日志与已实际复核的基准页码 |
| `--cover`、`--cover-template`、`--cover-value` | build、check | 本次启用封面、选择布局或覆盖单个 `key=value`，可用 `--no-cover` 单独关闭 |
| `--cover-text` | import-template | 配合 `--extract-cover`，兼容旧命令，`safe` 和 `faithful` 均按原顺序生成占位词。加 `--review` 查看预览 |
| `--caption-number-mode` | build、check、sync | `keep` 默认保留手写跳号，`auto` 按对象顺序编号 |
| `--caption-numbering` | build、check、sync | `continuous` 默认连续编号，`chapter` 按有编号的标题一重新计数，覆盖 `numbering.captions` |
| `--preflight` | Markdown 的 build、check | 同时检查题注、占位和转义，可分别用 `--check-captions`、`--check-placeholders`、`--check-escaping` |
| `--check-escaping` | Markdown 的 build、check | 按原行提示公式分隔符和管线表疑点。可与 `--preflight` 合用，不重复报告 |
| `--check-language` | Markdown 的 build、check | 只提示可见中文正文中的部分交互残留和相邻重复句 |
| `--toc-fallback` | build | `pending` 保留空域，`libreoffice` 在自动缓存回退时写兼容目录 |
| `--bibliography-position` | build、check、sync | `before_appendix` 默认放到附录前，`end` 放在文末，显式空块优先 |
| `--page-cache` | build | `auto` 优先 Word，也可选 `word`、`libreoffice`、`off` |
| `--agent` | build、check、pdf | 精简文本。构建时若同类源文件诊断超过 5 条，可在日志中查看完整列表 |
| `--json` | 所有子命令 | 标准输出只返回一个 JSON 对象。与 `--agent` 互斥 |
| `--rebuild-ref` | `build` | 强制从 `reference.source` 重新抽取参考文档 |
| `--profile` | build、doctor、check、styles | 命令行模板名或配置文件优先，其次为项目模板、用户默认值和内置 default |
| `--project` | 模板相关命令、build、check | 指定查找或导入项目模板及读取 mdreport.yaml 的项目根目录 |
| `--no-project-config` | Markdown 的 build、check | 本次跳过 mdreport.yaml |
| `--no-toc` | build | 本次取消报告的自动目录，不能与 --toc 或 --toc-depth 同用 |
| `--toc`、`--toc-depth` | build | 生成可跳转目录，默认三级，深度范围 1～6 |
| `--bibliography`、`--csl` | build、check | 本地文献库和可选 CSL 样式，可重复指定文献库 |

构建返回 0 表示所需交付件已生成，预览可能有警告或不可用。1 表示源文件、配置或 DOCX 构建失败。2 表示已保留 DOCX 但未交付所需 PDF，或命令行参数有误。

自动化调用可读取 `build --json` 的 `status`（ok、partial、error）、`exit_code`、`docx`、`pdf`、`pages`、`counts`、`renderer`、`diagnostics`、`log`。未生成的文件路径为 null。诊断含 severity、code、message，有可靠位置时附 line 或 page。独立查看 `review.status` 判断预览状态，`review.overviews` 按页段列出路径，`review.details` 按页列出高清图。状态和编号详见 [故障排查](skill/references/troubleshooting.md)。

`build` 的行为约定：

- 中间文件在输出目录的独立临时目录中生成，流程结束后自动清理。
- 目标被占用时尝试另存为“名称_导出.docx”，已有另存文件时追加数字。以实际输出路径为准。
- 发布前解析 DOCX 包内 XML、检查内嵌图片关系，并核对后处理前后的公式、绘图和表格数量。PDF 失败时返回 2，保留 DOCX。结构检查不包含页面视觉复核。

工具以脚本自身位置定位配置与模板，可在任意工作目录调用：

```bash
cd /path/to/anywhere
python /path/to/src/mdreport.py build report.md
```

## 输入约定

build 会先执行源文件检查。缺图、标题跳级、标准管线表数据行列数错误或未闭合的代码围栏会阻止导出。表题数量和位置异常只提示复核。

| 元素 | 写作要求 | 违反后果 |
|---|---|---|
| 文档题目 | 首个 `#` 标题，全文仅一处 | 可能被误判为章节标题 |
| 章节标题 | 一级用 `##`，二级用 `###`，以此类推 | 样式层级与模板编号错位 |
| 正文 | 普通段落 | — |
| 表题 | 独立一行，以 `表 N` 开头，≤ 60 字，不含句号，紧邻表格上方 | 按普通正文处理；写在表格下方时由后处理自动上移 |
| 图题 | 写入图片替代文本，且图片独占一段：`![图 N　说明](path.png)` | 不生成题注样式，仅插入图片 |
| 图片 | 路径相对 Markdown 文件所在目录 | 转换失败或图片缺失 |
| 列表 | `-` 或 `1.` 标准语法 | — |

表题判定规则见 `src/profile.yaml` 的 `checks.table_caption_pattern`，`check` 子命令按同一规则校验。

## 样式映射

| Markdown 元素 | 目标样式 | 附加处理 |
|---|---|---|
| 首个 `#` | Title（标题） | 不参与章节编号 |
| `##` | heading 1（标题 1） | 中文序号和顿号，段后 0.5 行 |
| `###` | heading 2（标题 2） | 章号与节号用阿拉伯数字，如 2.2 |
| `####` | heading 3（标题 3） | 如 2.2.1，切换上级后从 1 开始 |
| 正文段落 | Body Text（正文文本） | 保留首行缩进，正文及表格中的 Ω、Ω 使用 Times New Roman |
| 有序列表 | Body Text + 原生编号 | 左侧和首行各缩进 1 字符，嵌套层级相对缩进 |
| 无序列表 | 无序列表正文 + 原生项目符号 | 仿宋，圆点缩进 1 字符，正文和续行缩进 2 字符，嵌套每级增加 2 字符 |
| `表 N　…` | Caption（表题） | 放在表格上方，随首行分页 |
| 图片 | Captioned Figure + Caption | 居中，限制版心宽高，预留紧邻标题与图题的空间，图片跟随下方图题 |
| 表格 | Table | 默认三线表，顶线和底线各 1.5 磅，表头下方 0.75 磅，无竖线和数据行分隔线。跨页重复表头。普通行避免拆分，过高行允许跨页。小表尽量同页 |
| 代码块 | Source Code | 保留缩进、换行与语法标识，短块尽量同页，长块允许跨页 |

标题 1～3 与多级列表双向关联。常规图题与表题使用内置 Caption 样式和 `SEQ 图`、`SEQ 表` 短标签序列，正文通过 REF 引用。单条数字引文的方括号和数字都在同一个编号项交叉引用域中。

### 稳定引用和原稿同步

新稿推荐用 `![图 1　测量曲线](curve.png)<!--mdr:id=测量曲线 width=9cm-->` 定义插图，在正文写 `[图 1](#测量曲线)`。调序时保留标识，旧式属性和空链接仍可用。图、表、公式和前向引用见[完整示例](skill/assets/examples/anchors.md)。

~~~powershell
python src/mdreport.py check 报告.md --preflight --caption-number-mode auto --json
python src/mdreport.py sync 报告.md --caption-number-mode auto
python src/mdreport.py sync 报告.md --caption-number-mode auto -o 报告-同步.md
python src/mdreport.py build 报告-同步.md --caption-number-mode auto --review --agent
~~~

`check`、`build` 和不带输出路径的 `sync` 均保留原稿。W124 给出目标定义行及建议文字。E105 表示标识重复、失效、类别冲突或注释格式有误，请按行核对。可在正文模板设置 `numbering.caption_number_mode`。默认 `keep`，命令行优先。图、表、公式独立计数，附录可用“附录 A”作为标题。

用 `--caption-numbering chapter` 或在 YAML 中配置 `numbering: {captions: chapter}`，可将“五、”下的题注按顺序排成“图 5-1”“图 5-2”“表 5-1”。章节数字由有编号的标题一中的隐藏计数域提供。摘要、附录等免编号标题不占章号。复制已有题注或章节时保留域并按 F9 更新。Word 个人题注列表可能与文档不同，手工添加新章节或题注前请看[题注与交叉引用](skill/references/publishing.md#交叉引用)。

标题、图片段和表题使用 Word 原生 `keepNext`，题注和短代码块使用 `keepLines`。代码允许长标识符在字符间折行，不向源代码插入额外字符。参见 [Microsoft 的 WordWrap 属性说明](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.wordwrap?view=openxml-3.0.1)。显式分页和复杂模板仍需用渲染结果复核。

## 配置

Markdown 的 `build` 和 `check` 自动读取原稿同目录的 `mdreport.yaml`。指定 `--project` 后只查指定目录。以下示例让导出和检查共用项目模板和文献库，并在构建时生成目录。

~~~yaml
profile: AGC-profile.yaml
bibliography: AGC-sources.json
csl: AGC-numeric.csl
toc: true
~~~

各项可独立省略或由命令行覆盖。文件内路径相对该文件，`bibliography` 支持路径列表，`toc_depth` 支持 1～6。用 `--no-project-config` 跳过本次加载，或用 `--no-toc` 仅关闭目录。其他模板和文献候选仍须显式选择。自动模板不会执行额外 Pandoc 参数、自定义读取器或重建参考文档。详见[项目导出设置](skill/references/templates.md#项目导出设置)。

### 调整留白与告警

要让一个项目在正文页底部留白超过 45% 时告警，可保存以下 `report.yaml`。

~~~yaml
extends: default
review:
  whitespace:
    bottom_blank_ratio: 0.45
~~~

~~~powershell
python src/mdreport.py doctor --profile report.yaml --json
python src/mdreport.py build report.md --profile report.yaml --review --agent
~~~

要让个人偏好用于所有报告，可把上例的 `review` 部分保存到用户主目录的 `.mdreport/config.yaml`（Windows 为 `$HOME\.mdreport\config.yaml`），去掉 `extends`。文件可选，程序不会替你创建。环境变量 `MDREPORT_CONFIG` 可指定其他用户配置路径，设为 `off` 可跳过用户配置。用户文件接受 `review` 和 `mermaid`，与原稿目录的 `mdreport.yaml` 分开处理。

同一字段依次采用内置默认值、用户偏好、显式 `--profile` 的父配置和子配置、命令行覆盖值（如 `--review-quality`）。`review` 下的各组按字段合并。`doctor --json` 的 `user_config` 和 `review_settings` 显示实际来源与合并结果，构建日志在 `trace` 中记录本次生效值。配置错误请核对 E201 和具体字段名。

留白率按最后可见内容到版心下边界的距离除以版心高度估算，包含文字、图形和表格的渲染结果，忽略上下页边距。`review.page_map["2"].bottom_blank_ratio` 可查第 2 页实测值，未发现可见内容时为 `null`，独立检查 W303。像素取样、图片内边距、页眉页脚侵入版心都会影响结果。单页短稿、封面和目录豁免仅适用于留白比例。W320 和 W301 不会自动修改稿件或强制压缩图片。

| `review.whitespace` 字段 | 默认值 | 作用 |
|---|---|---|
| `enabled` | `true` | 控制 W320 与 W301，保留 W303 |
| `bottom_blank_ratio` | `0.55` | 非末页超过此值触发 W320 |
| `figure_bottom_blank_ratio` | `0.25` | 下页首图可定位时额外检查。仅指定旧阈值时沿用旧阈值 |
| `severe_blank_ratio` | `0.75` | 超过此值从 P2 提升为 P1，不能低于普通阈值 |
| `last_page_blank_ratio` | `0.75` | 末页超过此值触发 W301 |
| `check_first_page` / `check_single_page` | `true` / `false` | 分别检查多页文档首页和单页稿，单页稿沿用末页阈值 |
| `ignore_cover` / `ignore_toc` | 均为 `true` | 跳过能识别的纯封面和独立目录页 |
| `downgrade_explicit_breaks` | `true` | 检测到分页或分节边界时降为信息 |

比例范围为 0～1，恰好等于阈值时不触发。需要调整公式和越界容差或单独降级一条告警时，可在同一 `review` 下添加以下配置。示例中的磅数为默认值。

~~~yaml
review:
  equations: {center_offset_pt: 5, right_offset_pt: 3, min_gap_pt: 5}
  overflow: {text_pt: 4, object_pt: 2}
  severity: {W320: info, W301: "off"}
~~~

表题 `表 1　结果<!--mdr:id=结果 cols=1,2-->` 将两列按 1 比 2 分配。默认 `review.table.relax_two_line_prose: true` 将至少六个汉字且无碎片的自然两行说明排除在严重折行格数之外。仅指定 `warning_lines: 3` 时自动采用 `severe_lines: 4`。

`equations` 控制 W314 的公式中心偏差、编号右缘偏差和最小同排间距。`overflow` 控制 W307 的文字与其他对象越界容差，纸面裁切 W309 仍单独判断。磅数必须是非负有限数。`severity` 可逐项设为 `warning`、`info`、`"off"` 或 `default`，分别表示强制告警、仅提示、关闭、恢复内置判断。仅支持版式告警 W301、W303、W305～W312、W314、W315、W317～W323。W322 降为提示时仍保留高清证据。源文件错误和渲染失败仍会报告。

### 模板与排版

默认规则见 `src/profile.yaml`。项目 YAML 可继承 `default`、`academic` 或另一个 YAML，未覆盖的模板路径相对定义它们的文件解析。循环继承报告 E201。

```yaml
reference:
  file: templates/reference.docx   # 参考文档，缺失时自动从 source 生成
  # source: 样板.docx   # 仅重建时需要

pandoc:
  from: markdown+pipe_tables+tex_math_dollars+implicit_figures+footnotes+task_lists
  wrap: none
  extra_args: []            # 追加 pandoc 参数，如 ["--citeproc"]

styles:
  title: Title              # 文档题目样式
  body: Body Text           # 正文样式
  body_from: [Body Text, First Paragraph, Compact, Text Body]
  table_caption: Caption
  figure_caption: Caption
  code: Source Code
  shift_headings: true      # true：heading N → heading N-1
  title_from_first_h1: true # true：首个 # 视为文档题目
  # list_hanging_twips: 240  # 旧项目可显式恢复固定悬挂缩进
  info_line_pattern: '^姓名' # 命中的封面信息行居中且不缩进，留空禁用
  info_line_size_hp: 19     # 信息行字号，单位半磅；0 表示沿用正文

numbering:
  enabled: true
  unnumbered_titles: [摘要, Abstract, 附录, Appendix, 参考文献, References, 致谢, 目录]

table:
  width_pct: 5000           # 5000 = 100%，即“根据窗口自动调整”
  layout: fixed             # fixed：使用本工具计算的列宽；autofit：交由排版软件重算
  borders: three_line       # none 可恢复旧版内部横线模式
  outer_border: {val: single, sz: 12, color: "000000"}
  header_border: {val: single, sz: 6, color: "000000"}
  row_border: {val: single, sz: 4, color: "000000"}
  cell_style: Body Text
  cell_indent_zero: true    # 单元格首行不缩进
  header_bold: true
  row_cant_split: true
  keep_together: true
  keep_together_max_rows: 10

figure:
  center: true
  max_width_cm: 15.5        # 版心 16.0 cm，预留 0.5 cm
  # landscape_max_width_cm: 19.5  # 仅放宽横向页

code:
  font: Consolas
  east_asia_font: 宋体
  size_pt: 9                # 可按 0.5 磅调整
  background: "F2F4F7"
  highlight: true           # 保留 Pandoc 的高亮，false 关闭
  keep_together_max_lines: 6  # 计入预估折行，0 允许所有代码块跨页

review:
  page_number_corner: left  # 左上角，改为 right 则放到右上角
  pages_per_sheet: 8        # 每张总览最多 1～8 页
  quality: auto             # 只影响总览图

checks:
  table_caption_pattern: '^表\s*\d+'
  require_caption_above_table: true
  allow_heading_jump: false
```

样式一律按**样式名**匹配，不依赖 styleId，因此由 pandoc 生成的模板均可直接使用。

配置中的 reference.file 与 reference.source 均相对 YAML 所在目录解析。旧版配置若写作 tools/templates/reference.docx，请根据配置位置调整为 templates/reference.docx。命令行的 --profile 和 -o 均相对当前工作目录。

## 模板管理

随包提供通用模板 `default` 和学术模板 `academic`。默认模板保留 11 磅、单倍行距的紧凑正文。仅调整图宽时可继承 `default`。`academic` 使用 12 磅宋体正文、1.5 倍行距和四边各 2.54 cm 的页边距。输入已有样板时，先预览识别结果，核对后再保存到项目。

~~~powershell
python src/mdreport.py import-template 样板.docx --name 校内 --project 项目
python src/mdreport.py import-template 样板.docx --name 校内 --project 项目 --confirm
python src/mdreport.py build 项目/报告.md --profile 校内 --agent --review
~~~

按样式名、大纲级别、实际使用次数匹配。用 `--map "body=实验正文"` 等手动指定。导入时保留已有定义，从默认模板补充缺失的标准样式，处理样式编号冲突。保存的 `项目/.mdreport/profiles/校内/` 可独立迁移。技能目录无需写入。详见 [模板维护](skill/references/templates.md)。

新导入默认使用忠实模式 `faithful`。希望应用技能的标题编号、三线表等规则时传入 `--mode enhanced`。跨项目保存用 `--scope user`，预设位于 `~/.mdreport/profiles/`。保存预设不会改变用户默认值。以下命令演示导入和单独生成封面。

~~~powershell
python src/mdreport.py import-template 样板.docx --name 课程设计 --scope user --extract-cover --review --json
python src/mdreport.py import-template 样板.docx --name 课程设计 --scope user --extract-cover --confirm --json
python src/mdreport.py cover --template course --blank -o 空白封面.docx --review
python src/mdreport.py build 报告.md --profile default --cover-template "user:课程设计" --review --agent
~~~

确认前检查 `summary.cover_ready`。封面提取成功后，`cover.yaml` 保存版式，`cover-values.yaml` 按占位词注释填写正式值。`--blank` 显示占位词，正式导出不会回填占位词。按 `cover.signature_fields` 核对署名条目和顺序。脚本统一设置署名组的位置、行距、标签宽度和填写线，日期也可与姓名、学号一起排版。普通内嵌图片保存在 `assets/`，共享前检查图片和填写内容。署名缺失或无法处理封面时，顶层返回 `partial`，确认只保存正文预设。另有可直接复制的[三行标题、五行署名布局](skill/assets/examples/cover.yaml)和[配套填写文件](skill/assets/examples/cover-values.yaml)。

最后一条命令直接组合内置正文和个人封面。正文页码默认从 1 开始，模板中已有起始页码时沿用该值，项目可用 `cover.body_page_start` 覆盖。试运行预览保存在独立临时目录，查看 `cover.preview`、`cover.review.images` 和 `review_items`。核对后可删除预览目录。标题中的 `<br>` 默认分隔课题与副标题。W516 提示封面后可能残留手写信息，默认不会删除。

需要长期复用时，在项目的 `mdreport.yaml` 写入下列配置。课题默认取文档题目。省略 `template` 时优先使用随预设保存的封面。详见[封面配置](skill/references/covers.md)。

~~~yaml
profile: "user:课程设计"
cover:
  enabled: true
  template: course
  mode: filled
  body_page_start: 1
  values:
    student_id: "00123456"
    author: 示例姓名
~~~

参考文档由 `src/build_reference.py` 从样板文档抽取，仅保留样式表、编号、主题、字体表、页面设置与页脚，剔除正文、图片与多余关系，避免 pandoc 将样板中的图片复制进每份输出。增强模式还为 `firstLineChars` 补充等值 `firstLine` 回退值，使 Word 与 LibreOffice 的首行缩进表现一致。

更换模板：

```bash
# 复制配置到项目目录，设置 reference.source 和独立的 reference.file，再重建
python src/mdreport.py build report.md --profile 项目配置.yaml --rebuild-ref

# 确认必需样式齐全
python src/mdreport.py styles --profile 项目配置.yaml
```

单独生成参考文档：

```bash
python src/build_reference.py 样板.docx 参考.docx
```

## 处理流程

`build` 的各个阶段及关键实现：

1. **转换。** 以参考文档作为 pandoc `--reference-doc`，保留 `pipe_tables`、`tex_math_dollars` 等扩展；`--wrap=none` 避免 pandoc 重排段落；`--resource-path` 指向源文件目录以解析图片。
2. **样式归位。** pandoc 对首段与表格单元格分别输出 `First Paragraph`、`Compact`，后处理统一归位到 `Body Text`；标题按 `shift_headings` 整体上移一级；首个 `#` 映射为 Title。
3. **表格规范化。** 按当前节的纸张和边距计算版心宽度，据此分配列宽。表头重复，普通行避免拆分，超高行允许跨页。
4. **列宽分配。** 用正文字符、不可断词和可编辑 OMML 公式的估算宽度分配各列。先为公式留出空间，再在允许折行的列间调整。未修改公式表达式。详细日志 `trace.formula_cells` 和 `trace.figure_sizes` 分别记录单元格和分节图片测量值。
5. **题注与图片。** 识别表题并移至表格上方。图片与下方图题绑定，预留标题和题注高度，按版心宽高等比缩放。
6. **校验。** 检查包内 XML、所用样式、图片尺寸和资源关系，比较后处理前后的数学对象、绘图和表格数量。使用文档内链接时核对目标书签。通过后发布 DOCX，输出实际路径。

## 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `pandoc 失败` 或找不到命令 | 未安装 pandoc 或不在 `PATH` | 安装后执行 `pandoc --version` 验证 |
| `缺少 pyyaml` | 未安装依赖 | `pip install pyyaml` |
| 输出文件名为 `*_导出.docx` | 目标文件正被 Word 打开 | 关闭 Word 后重新导出 |
| 标题层级与预期不符 | 源文档未按 `#` / `##` 约定书写 | 调整源文档，或将 `shift_headings` 设为 `false` |
| 表题未应用题注样式 | 非独立短行、含句号或超过 60 字 | 按 `表 N　标题` 格式独立成行，紧邻表格 |
| 图题未应用题注样式 | 题注未写入图片替代文本，或图片与文字同段 | 改为独占一段的 `![图 N　说明](path)` |
| LibreOffice 中表格列宽被重排、表头文字被拆分 | `layout: autofit` 触发排版软件重算 | 使用 `layout: fixed` |
| PDF 中正文首行缩进缺失 | LibreOffice 不识别 `firstLineChars` | 参考文档已补 `firstLine` 回退值；更换模板后执行 `--rebuild-ref` |
| `check` 报告表格上方无表题 | 该表为无编号的清单表 | 属预期提示；需要编号时补写表题 |
| `styles` 提示缺少某样式 | 模板不含该语义样式 | 更换模板，或在样板文档中补齐同名样式后重建参考文档 |

## 已知限制

- **目录和交叉引用。** Word 与 LibreOffice 可按不同方式分页。使用 `--page-cache word` 时若 Word 无法测量页码，会明确报告 W409。文档仍含可更新的目录。交付前核对目标应用中的实际分页。
- **样板和分节。** 导入仅采用最后一节的页面设置与简单页眉页脚，页眉页脚中的文字需自行核对。含图片或外部关系的复杂页眉页脚会跳过。用户级预设会清除旧页眉页脚文字并重建页码域。规则首页可选提取，支持普通内嵌图片，含文本框或表格的复杂封面会提示跳过。
- **公式依赖 pandoc 的 OMML 转换**，字体与编号规则由模板决定。
- **不支持单元格合并。** Markdown 表格语法不具备该能力，需要合并时应在 Word 中另行处理。
- **列宽为启发式估算。** 基于字符宽度的近似值，内容极长或中英混排比例特殊时可能仍需人工微调。
- **直接指定旧参考文档。** 所用样式缺失时会阻止发布。建议通过 `import-template` 导入并复核样式映射。

## 分页回归

默认 unittest 覆盖 XML、模拟 PDF、诊断、预览标注、模板导入和长报告。开启 LibreOffice 实测需要 PyMuPDF。可另设 `$env:MDREPORT_WORD_TESTS = "1"` 在安装 Word 和 pywin32 的 Windows 上，用独立 Word 实例运行临时副本的编辑与保存重开测试。

~~~powershell
$env:MDREPORT_RENDER_TESTS = "1"
python -m unittest discover -s tests -v
~~~

测试在临时目录生成图像，用 [分页样例](tests/fixtures/pagination.md) 验证故意插入的分页和负缩进，另用高图、长代码和长表验证自动预防。测试不依赖个人报告文件。

## 版本

Skill v3.0.0。验证环境为 Windows、Python 3.10.11、Pandoc 3.12.1、Microsoft Word 16.0、LibreOffice 26.8.3.1 和 PyMuPDF 1.28.2。

## 许可证

mdreport 的原创代码和文档采用 [MIT 许可证](LICENSE)，版权归 Hainzcn 所有。允许商用、修改和再分发，分发副本或实质性部分时须保留版权和许可声明。

[中文表达规范](skill/references/language.md)包含改编自 Humanizer-zh 的内容，保留[原作者的版权和 MIT 许可声明](skill/licenses/Humanizer-zh.txt)。安装包分别提供 `LICENSE` 和 `licenses/Humanizer-zh.txt`。
