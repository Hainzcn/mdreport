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

`--cover` 采用配置或默认布局。`--cover-template` 和可重复的 `--cover-value key=value` 都启用封面，只覆盖指定项，重复键报错。值按首个等号切分，保留前导零。`blank` 模式不接受临时填写值。`--no-cover` 单独使用，关闭本次封面。`--no-project-config` 跳过项目配置，仍可选 `project:校内`。敏感值宜放在本地配置，避免进入命令历史。临时填写值不会存入构建日志。`optimize` 核对基准文件后，从原 DOCX 封面对应段落读取临时值。若旧基准缺少位置记录，重新执行 `build --review`。预览图、成品和可撤回快照均可能含个人信息。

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
- `blank` 显示 `placeholder`，没有占位词时可显示布局中的固定 `default`。正式模式均不会使用占位词补齐缺项。`filled` 是默认值，缺少必填项留空并提示。`strict` 缺项时中止。仅导出填写版可运行 `cover --project "D:/项目" -o "D:/项目/填写版.docx"`，此时没有 Markdown 题目，请在 `values` 写明 `project_title`。
- `--review` 生成预览，`--pdf` 另存 PDF。打开预览核对标题、填写线、字体、目录和正文首节页码。检查结果中 `cover.verification` 为 `unverified` 表示尚未渲染，`rendered` 仅说明已渲染且可定位文字，`incomplete` 表示存在未定位字段。核对 W511 至 W514 时参见[故障排查](troubleshooting.md)。

## 定制布局

复制 [course.yaml](../assets/covers/course.yaml) 到项目 `.mdreport/covers/学校.yaml` 或个人 `~/.mdreport/covers/学校.yaml`，修改后在项目中写 `template: "project:学校"` 或 `template: "user:学校"`。同名时先查项目，再查个人目录。每个范围内优先查 `covers/名称.yaml`，再查 `profiles/名称/cover.yaml`。指定范围只查该范围。`course` 为内置保留名。命中的配置损坏时需修复，检查 JSON 的 `cover.source` 和 `cover.template`。也可指定相对于项目目录的 YAML 路径。跨机器迁移需一并复制独立布局。省略 `template` 时先查选定正文预设旁的 `cover.yaml`，依次查父预设，最后使用内置 `course`。

页面使用纵向 A4，边距取正文模板。按 `blocks` 顺序排列各块，每个填写键须唯一。`title` 和 `image` 可用 `align` 指定左对齐、居中或右对齐。个人信息放在本地填写文件或项目 `cover.values` 中。

| 类型 | 用途 | 主要参数 |
|---|---|---|
| `title` | 独立文本、课题或落款 | `key`、`placeholder`、`default`、`bold`、`character_spacing_pt` |
| `field` | 单行课题或署名 | `key`、`label`、`placeholder`、`default`、`required`、`label_bold`、`value_width_cm`、`underline` |
| `field_group` | 多行署名共用制表位 | 在 `layout` 设 `label_width_cm`、`value_width_cm`、`underline`，在 `fields` 列出键、标签和必填状态 |
| `image` | 内嵌图片 | `path`、`width_cm`、`height_cm`、`align`、`space_before_cm`、`space_after_cm` |
| `spacer` | 预留空白 | `height_cm` |

文字块可设 `font`、`size_pt`、`line_height_pt`、`space_before_cm` 和 `space_after_cm`。字号用整磅或半磅。带填写线的长课题会先按可用宽度缩小填写文字。若需缩至 9 磅以下，改用可自然换行的带下划线文字，避免末尾单独留下一截横线。

## 三行标题和五行署名

将[示例布局](../assets/examples/cover.yaml)和[填写文件](../assets/examples/cover-values.yaml)一起复制到项目的 `封面` 目录。布局中的 `values_file: cover-values.yaml` 相对布局文件解析。保留两份文件的对应关系，直接在填写文件中按注释填值。

~~~yaml
text_1: "示 例 学 校"  # 示例文本1
text_2: "课程设计报告"  # 示例文本2
project_title:         # 示例文本3，留空从 Markdown 取课题
college: 示例学院
major: 示例专业
class: 示例班
student_id: "001234"
author: 示例姓名
~~~

~~~powershell
python "./scripts/mdreport.py" cover --project "D:/项目" --template "封面/cover.yaml" --blank -o "D:/项目/预览.docx"
python "./scripts/mdreport.py" build "D:/项目/报告.md" --cover-template "封面/cover.yaml" --review
~~~

`blank` 忽略填写文件和项目中的填写值。正式导出时，`--cover-value` 优先于 `cover.values`，其次读取填写文件。填写文件中只写键名和冒号表示未指定，显式 `""` 表示填写空字符串。`project_title` 可用于 `title` 或 `field`。未指定课题时，默认取首个一级标题的主标题。其余缺项仅可取固定 `default`，`required: true` 仍会检查空值。使用模板中的 `character_spacing_pt` 时，先检查实际效果再决定是否手动加空格。

## 署名组的识别与排版

脚本按封面中的出现顺序提取署名标签，统一生成一个 `field_group`。首次导入时核对 `cover.signature_fields` 中的有序键名和标签。源稿的填写内容、署名字体、缩进、空行和制表位均不带入。封面其余文本块、普通图片和底部落款仍按各自的规则处理。

标签允许字间空格、全角或半角冒号及制表符，优先识别较长的名称。同一行可写“姓名：示例甲　学号：0012”，也可用竖线分隔。重复的同类字段依次生成 `members`、`members_2` 等独立键。识别范围限定为已知标签，未识别的普通文字仍用占位词。带课题标签的行单独映射到 `project_title`。

| 类别 | 可识别的标签示例 |
|---|---|
| 学生信息 | 学院、专业、专业班级、年级、班级、学生姓名、学生学号 |
| 教学人员 | 指导老师、校外导师、导师职称、任课教师、助教、评阅教师 |
| 课程与实验 | 课程名称、课程号、学期、实验名称、实验编号、实验地点、台号 |
| 小组信息 | 组别、组长、组员、同组人员 |
| 时间与评价 | 日期、完成日期、实验时间、成绩 |

署名组默认采用 14 磅宋体，按页面剩余空间安排在封面下部。每行使用相同的制表位，短标签的首尾与组内最长标签对齐，填写线默认宽 7.5 厘米。生成后可在 `cover.yaml` 调整 `fields` 的顺序、`line_height_pt`、`space_before_cm` 和 `layout.value_width_cm`。`label_width_cm` 指标签列宽，标签过长时会自动扩大到能容纳文字和间距的宽度。

## 从旧封面起步

按[首次导入](templates.md#首次导入)操作，在预览和保存命令中都加 `--extract-cover`。先用 `--review`，打开 `cover.preview` 和 `cover.review.images`，核对标题、署名线、图片和底部信息。`review.status` 为 `overflow` 时需查看每一页，为 `failed` 时可先打开 DOCX 并检查 `reason`。未确认时不会登记预设，核对后可删除 `review.directory`。

- 脚本按首个分页或分节边界内的顺序保留文字块及手动换行。普通文字依次替换成“示例文本1”“示例文本2”等。带课题标签的行使用同一编号序列，键为 `project_title`。未标明课题的普通文本用 `text_N`，如需从正文取题目，可将对应键在布局和填写文件中同时改为 `project_title`。旧参数 `--cover-text safe` 和 `faithful` 均使用占位词。
- 先看 `summary.cover_ready` 和 `cover.status`。检测到姓名及学号，或至少三种不同的个人信息项才可保存封面。缺项或图片无法提取返回 `partial`，无边界或含表格、文本框等复杂对象返回 `skipped`。图片作为文本框背景也属于此类，若要导入请在样板副本中改为普通内嵌图片。这两种情况顶层均为 `partial`，附 W517。此时 `--confirm` 只保存正文预设，`saved` 不能单独证明已保存封面。
- `extracted` 时核对 `cover.placeholders`、`review_paragraphs` 与 `review_items`，确认后加 `--confirm`。预设目录包含 `cover.yaml`、`cover-values.yaml` 和 `cover-preview.docx`。按上面的填写方式配置，空白预览可随时用 `cover --profile "user:预设名" --blank -o "空白封面.docx"` 重建。
- 图片从 DOCX 内部关系读取，保存在预设的 `assets/`，迁移时一并复制。支持常见内嵌图片和有尺寸的 VML 图片。浮动图会转为行内图，环绕、裁剪和旋转效果需人工核对。不会下载外链。原始图片字节保留，图中文字、标识和元数据可能含个人信息。共享模板前请检查图片并清空填写文件。
