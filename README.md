# mdreport

Markdown 报告导出工具。将 Markdown 源文件转换为 Word 文档，按指定模板的样式体系完成语义化排版，并可选导出 PDF。

## 概述

工具以 pandoc 为转换内核，在此基础上增加一层文档结构后处理，解决三件事：

1. **版式与代码分离。** 字体、字号、行距、页边距、页脚等全部来自模板文档抽取生成的参考文档（`reference.docx`），脚本不硬编码任何外观参数。
2. **语义样式而非直接格式。** 标题、正文、题注、表格分别落到模板中对应的语义样式上（`heading N`、`Body Text`、`Table Caption` 等），便于将正文粘贴进其他文档后由目标模板重新适配。
3. **中文报告的表格规范。** Markdown 与 pandoc 无法表达“仅表头下一条横线、无外框竖线、表头加粗、表格占满版心”这类要求，由后处理阶段直接改写文档 XML 实现。

处理流程：

```
Markdown → pandoc（--reference-doc）→ document.xml 后处理 → .docx →（可选）LibreOffice → .pdf
```

## 系统要求

| 依赖 | 版本 | 用途 | 说明 |
|---|---|---|---|
| pandoc | 3.12.1（已验证） | Markdown → docx | 须位于 `PATH` |
| Python | ≥ 3.8（验证于 3.10.11） | 运行脚本 | 无需安装本工具，源码目录直接执行 |
| PyYAML | 6.0.3（已验证） | 读取配置 | `pip install pyyaml` |
| LibreOffice | 26.8（已验证） | docx → PDF | 自动探测常见安装路径，或 `PATH` 中的 `soffice` |
| PyMuPDF | 可选 | 输出 PDF 页数 | `python -m pip install pymupdf`；缺失时仅省略页数信息 |

仅需 docx 时，可不安装 LibreOffice 与 PyMuPDF。

## 安装与部署

命令行工具和默认模板位于 `src/`。安装上表所列的必需依赖后，在仓库根目录生成独立的 Codex Skill 并运行测试。

~~~powershell
python package_skill.py
python -m unittest discover -s tests -v
~~~

打包脚本从 src/ 读取三个 Python 脚本、profile.yaml 和参考文档，合并 skill/ 下的技能说明、界面元数据和参考资料。将生成的 **dist/mdreport** 整个目录放到 Codex 技能目录下，或解压 **dist/mdreport.zip** 到该目录。skill/ 仅含说明源文件，不能单独安装。打包不修改已安装的技能。

默认模板已随包提供。技能内入口为 scripts/mdreport.py，配置为 assets/profiles/default.yaml。下文的命令从仓库根目录执行。参见 [开发计划](docs/开发计划.md) 和 [验证记录](docs/验证记录.md)。

```bash
# 1. 安装 pandoc 并确认可用
pandoc --version

# 2. 安装 Python 依赖
python -m pip install -r requirements.txt  # 必需
python -m pip install pymupdf           # 可选，用于打印 PDF 页数

# 3. 确认模板样式完整
python src/mdreport.py styles
```

`styles` 输出每个必需样式的匹配结果。缺失样式时 pandoc 会静默回退到默认值，因此首次部署与每次更换模板后均应执行该命令。

## 快速开始

```bash
python src/mdreport.py build report.md          # 自动检查源文件并导出 DOCX
python src/mdreport.py build report.md --pdf    # 同时需要 PDF 时选用这条
```

输出文件与源文件同目录、同名，扩展名为 `.docx` / `.pdf`。

## 命令行接口

```
python src/mdreport.py build  <input.md> [-o <output.docx>] [--pdf] [--rebuild-ref] [--profile <yaml>]
python src/mdreport.py check  <input.md> [--profile <yaml>]
python src/mdreport.py pdf    <input.docx>
python src/mdreport.py styles [template.docx]
```

| 子命令 | 功能 | 输出 |
|---|---|---|
| `build` | 转换、样式后处理、XML 合法性校验 | `.docx`；指定 `--pdf` 时附带 PDF |
| `check` | 只读检查，不修改文件 | 汉字数、标题数、表格数、图片数、表题数及问题清单 |
| `pdf` | 已有 docx 转 PDF | `.pdf`，附带页数 |
| `styles` | 检查模板的必需样式 | 逐行输出 `✓/✗ 样式名 styleId` |

| 选项 | 适用命令 | 说明 |
|---|---|---|
| `-o, --output` | `build` | 输出路径；扩展名非 `.docx` 时自动修正。缺省为输入文件同名 `.docx` |
| `--pdf` | `build` | 转换完成后调用 LibreOffice 导出 PDF |
| `--rebuild-ref` | `build` | 强制从 `reference.source` 重新抽取参考文档 |
| `--profile` | build、check、styles | 指定配置文件，缺省为 `src/profile.yaml` |

退出码：`0` 表示成功；`check` 在存在结构性错误时返回 `1`；`build` 失败时返回非零值并输出原因。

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

build 会先执行源文件检查。缺图、标题跳级、表格列数错误或未闭合的代码围栏会阻止导出。表题数量和位置异常只提示复核。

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
| `##` | heading 1（标题 1） | 由 heading 2 上移一级 |
| `###` | heading 2（标题 2） | 由 heading 3 上移一级 |
| 正文段落 | Body Text（正文文本） | 由 First Paragraph / Compact / Text Body 归位；保留首行缩进 |
| 列表项 | Body Text + 保留 `numPr` | 补充悬挂缩进 240 twips |
| `表 N　…` | Table Caption（表题） | 确保位于表格上方 |
| 图片 | Captioned Figure + Image Caption | 居中；超出 15.5 cm 时等比缩放 |
| 表格 | Table | 宽度 100%；无外框与竖线；表头下 1 pt 横线；表头加粗；单元格使用 Body Text 且首行不缩进；行内禁止分页；数据行不超过 10 行的表格整体不跨页 |
| 代码块 | Source Code | 外观由模板定义 |

## 配置

全部规则集中于 `src/profile.yaml`，修改配置无需改动代码。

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
  table_caption: Table Caption
  figure_caption: Image Caption
  code: Source Code
  shift_headings: true      # true：heading N → heading N-1
  title_from_first_h1: true # true：首个 # 视为文档题目
  list_hanging_twips: 240   # 列表悬挂缩进，0 表示沿用编号定义
  info_line_pattern: '^姓名' # 命中的封面信息行居中且不缩进，留空禁用
  info_line_size_hp: 19     # 信息行字号，单位半磅；0 表示沿用正文

table:
  width_pct: 5000           # 5000 = 100%，即“根据窗口自动调整”
  layout: fixed             # fixed：使用本工具计算的列宽；autofit：交由排版软件重算
  borders: none             # none：不写外框与竖线
  header_border: {val: single, sz: 8, color: "000000"}
  cell_style: Body Text
  cell_indent_zero: true    # 单元格首行不缩进
  header_bold: true
  row_cant_split: true
  keep_together: true
  keep_together_max_rows: 10

figure:
  center: true
  max_width_cm: 15.5        # 版心 16.0 cm，预留 0.5 cm

checks:
  table_caption_pattern: '^表\s*\d+'
  require_caption_above_table: true
  allow_heading_jump: false
```

样式一律按**样式名**匹配，不依赖 styleId，因此由 pandoc 生成的模板均可直接使用。

配置中的 reference.file 与 reference.source 均相对 YAML 所在目录解析。旧版配置若写作 tools/templates/reference.docx，请根据配置位置调整为 templates/reference.docx。命令行的 --profile 和 -o 均相对当前工作目录。

## 模板管理

参考文档由 `src/build_reference.py` 从样板文档抽取，仅保留样式表、编号、主题、字体表、页面设置与页脚，剔除正文、图片与多余关系，避免 pandoc 将样板中的图片复制进每份输出。同时为 `firstLineChars` 补充等值 `firstLine` 回退值，使 Word 与 LibreOffice 的首行缩进表现一致。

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
3. **表格规范化。** 从 `sectPr` 的 `pgSz` 与 `pgMar` 计算版心宽度（A4 配合 2.4/2.6 cm 页边距时为 9071 twips，约 16.0 cm），据此分配列宽并写入 `tblGrid`；`tblPr` 设为宽度 100%、无边框，表头行补 `tcBorders` 下框线与 `tblHeader`，行补 `cantSplit`。
4. **列宽分配。** 按字符宽度估算：ASCII 字符计 110 twips，中文与全角字符计 220 twips。短列以内容理想宽度为下限以避免折行，长文本列吸收剩余压缩，确保 `ecapa_int8_dynamic.onnx` 一类不可断词的内容不被拆分。
5. **题注与图片。** 表题识别后挂 `Table Caption`，位于表格下方时与表格交换顺序；图片所在段落居中，`wp:extent` 超过上限时按比例缩放。
6. **校验。** 检查包内 XML 和正文的图片关系，比较后处理前后的数学对象、绘图和表格数量。通过后发布 DOCX，输出实际路径。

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

- **不生成目录。** pandoc 写入的是 TOC 域，Word 首次打开为空白，需手动更新域；目录应由交付模板提供。
- **不处理封面、页眉与页码字段。** 页脚由模板的 `sectPr` 继承，其余部分依赖模板。
- **公式依赖 pandoc 的 OMML 转换**，字体与编号规则由模板决定。
- **不支持单元格合并。** Markdown 表格语法不具备该能力，需要合并时应在 Word 中另行处理。
- **列宽为启发式估算。** 基于字符宽度的近似值，内容极长或中英混排比例特殊时可能仍需人工微调。
- **表格样式依赖模板中的 `Table` 样式存在。** 缺失时 pandoc 回退为默认表格外观。

## 版本

Skill v1.0 首版封装。验证环境：Windows 11、Python 3.10.11、pandoc 3.12.1、LibreOffice 26.8。
