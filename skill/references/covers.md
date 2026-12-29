# 生成和复用 Word 封面

需要空白封面时，直接在技能目录运行下列命令。内置 `course` 是通用课程设计报告布局，可自定义学校名称和报告标题。两行固定标题、课题名称和五行署名均可在 Word 编辑。去掉 `--review` 可只生成 DOCX。

~~~powershell
python "./scripts/mdreport.py" cover --template course --blank -o "D:/项目/空白封面.docx" --review --agent
~~~

Word 中打开格式标记后，在每行第二和第三个制表符之间填写内容。替换时只选文字。删除文字后保留三个制表符，填写线会恢复原宽度。

## 装入报告

一次导出可以单独选正文和封面，无须创建项目配置。

~~~powershell
python "./scripts/mdreport.py" check "报告.md" --profile default --cover-template "user:校内" --preflight --json
python "./scripts/mdreport.py" build "报告.md" --profile default --cover-template "user:校内" --cover-value "class=示例班" --review --agent
~~~

`--cover` 采用配置或默认布局。`--cover-template` 和可重复的 `--cover-value key=value` 都启用封面，只覆盖指定项，重复键报错。值按首个等号切分，保留前导零。`blank` 模式不接受临时填写值。`--no-cover` 单独使用，关闭本次封面。`--no-project-config` 跳过项目配置，仍可选 `project:校内`。敏感值宜放在本地配置，避免进入命令历史。临时填写值不会存入构建日志。要执行 `optimize`，先将这些值放入本地配置并重新构建基准。

长期复用可将以下片段写入原稿目录的 `mdreport.yaml`，已有配置只合并需要的字段。示例采用虚构数据。姓名、学号等交给用户填写或按用户给出的信息录入。学号用引号包裹。

~~~yaml
toc: true
cover:
  enabled: true
  template: course
  mode: filled
  title_source: first_h1
  title_part: main
  subtitle_policy: cover
  metadata_policy: warn
  repeat_title: false
  body_page_start: 1
  values:
    college: 示例学院
    major: 示例专业
    class: 示例班
    student_id: "00123456"
    author: 示例姓名
~~~

~~~powershell
python "./scripts/mdreport.py" check "D:/项目/报告.md" --json
python "./scripts/mdreport.py" build "D:/项目/报告.md" --review --agent
~~~

- 项目中用 `enabled: true` 启用报告封面。封面和可选目录各自独立成节，不显示页码。正文与后续附页沿用正文模板。配置 `body_page_start` 可指定正文首节的起始页码，省略时采用正文模板明确指定的起始页码，否则从第 1 页起算。显式 `null` 可沿用物理页序。页脚里的 NUMPAGES 仍表示整份文档的物理总页数。用 LibreOffice 构建带封面、正文重编页码的报告时，若已安装 PyMuPDF，脚本会核对末页的“第 n 页 / 共 m 页”。若总数有误，会在临时副本中替换内置页脚的总页数并重新导出。交付 DOCX 保留原生域。自定义页脚需人工核对。
- 默认用首个文档题目填写课题。显式 `values.project_title` 优先，`title_source: none` 停用推断。采用同一纯文字题目时默认只在封面显示一次，`repeat_title: true` 可保留正文题目。两者不同或正文题目含公式等复杂内容时保留原题。
- `# 正题<br>副题` 默认将正题放入课题栏，副题放入 `subtitle` 或课题下方新增的居中段。`subtitle_policy: body` 保留完整正文题目。`title_part: full` 合并为单行课题。检查 `cover.title_consumed`、`subtitle_destination` 和 `retained_reason`。
- `--preflight` 用 W516 指出标题下的手写信息行，默认保留原文，请核对摘要前是否出现孤页。显式 `metadata_policy: move` 只在整段可解析、字段均存在且没有冲突时迁移，如“班级：示例班 ｜ 学号：00123”。未迁移时检查 `cover.values`，不要擅自删除原文。
- `blank` 仅使用布局固定文字。`filled` 是默认值，缺少必填项留空并提示。`strict` 缺项时中止。仅导出填写版可运行 `cover --project "D:/项目" -o "D:/项目/填写版.docx"`，此时没有 Markdown 题目，请在 `values` 写明 `project_title`。
- `--review` 生成预览，`--pdf` 另存 PDF。打开预览核对标题、填写线、字体、目录和正文首节页码。检查结果中 `cover.verification` 为 `unverified` 表示尚未渲染，`rendered` 仅说明已渲染且可定位文字，`incomplete` 表示存在未定位字段。核对 W511 至 W514 时参见[故障排查](troubleshooting.md)。

## 定制布局

复制 [course.yaml](../assets/covers/course.yaml) 到项目 `.mdreport/covers/学校.yaml` 或个人 `~/.mdreport/covers/学校.yaml`，修改后在项目中写 `template: "project:学校"` 或 `template: "user:学校"`。同名时先查项目，再查个人目录。每个范围内优先查 `covers/名称.yaml`，再查 `profiles/名称/cover.yaml`。指定范围只查该范围。`course` 为内置保留名。命中的配置损坏时需修复，检查 JSON 的 `cover.source` 和 `cover.template`。也可指定相对于项目目录的 YAML 路径。跨机器迁移需一并复制独立布局。省略 `template` 时先查选定正文预设旁的 `cover.yaml`，依次查父预设，最后使用内置 `course`。

页面使用纵向 A4，边距取正文模板。所有块采用居中布局，按 `blocks` 顺序排列。每个填写键须唯一。每份报告可在 `values` 中覆盖 `institution` 和 `report_type`。留空版只显示布局里的 `default` 和字段标签，个人信息不要写进布局。

| 类型 | 用途 | 主要参数 |
|---|---|---|
| `title` | 学校名称或报告主标题 | `key`、`default`、`bold`、`character_spacing_pt` |
| `field` | 单行课题或署名 | `key`、`label`、`required`、`label_bold`、`value_width_cm`、`underline` |
| `field_group` | 多行署名共用制表位 | 在 `layout` 设 `label_width_cm`、`value_width_cm`、`underline`，在 `fields` 列出键、标签和必填状态 |
| `spacer` | 预留空白 | `height_cm` |

文字块可设 `font`、`size_pt`、`line_height_pt`、`space_before_cm` 和 `space_after_cm`。字号用整磅或半磅。长课题可调整字号、列宽或间距，避免手动堆空格。

## 从旧封面起步

按[首次导入](templates.md#首次导入)操作，在预览和保存命令中都加 `--extract-cover`。脚本尝试识别首个分节或分页边界前的居中标题、课题行、署名标签与制表位。首次试运行加 `--review`。核对 `cover.status`、`review_paragraphs` 和 `review_items`。打开 `cover.preview` 和 `cover.review.images` 中的每一页，核实空段、标题字距和署名线。`ready` 表示已出图，`overflow` 表示超过一页，`failed` 时检查 `reason`，可先打开 DOCX。核对后按 `review.directory` 清理本次临时目录。未确认时不会登记预设。

默认 `--cover-text safe` 仅保留已知通用标题。用户指定复用机构和报告类型时才选 `--cover-text faithful`，核对 `retained_fields`，分享前检查来源文字。两种模式都会清空原课题和署名。保存时带上相同的提取参数及 `--confirm`。成功后预设中会多出 `cover.yaml` 和 `cover-preview.docx`。无法确认的标题内容留空，按用户要求补齐布局中的固定文字后用 `cover --profile "user:预设名" --blank -o "空白封面.docx"` 重建。没有明确边界或首页含文本框、图片、表格等复杂对象时只导入正文。
