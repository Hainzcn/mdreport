# 选择与维护模板

## 按名称选择

默认 `default` 保留紧凑正文，11 磅、单倍行距。`academic` 使用 12 磅宋体正文、1.5 倍行距、四边各 2.54 cm 的页边距，代码为 10 磅、关闭语法高亮。两者均为随包示例，不代表特定单位的要求。

| 项目 | default | academic |
|---|---|---|
| 正文 | 宋体 11 磅、单倍 | 宋体 12 磅、1.5 倍 |
| 段落对齐 | 正文和标题 1 至 3 均两端对齐 | 同 default |
| 上、下、左、右边距（cm） | 2.4、2.4、2.6、2.4 | 均为 2.54 |
| 代码 | 9 磅、高亮 | 10 磅、无高亮 |
| 表格 | 三线表、按文本和公式分配版心宽度 | 同 default |
| Mermaid 主题 | `default` | `default` |

两个模板都默认自动分页。交付前核对题目、目录、摘要和文献所在页。

~~~powershell
python "./scripts/mdreport.py" profiles --project "D:/项目"
python "./scripts/mdreport.py" build "D:/项目/报告.md" --profile default
~~~

## 项目导出设置

在原稿目录放置 UTF-8 的 `mdreport.yaml`，即可让多份报告共用导出设置。以下文件名请替换为项目实际文件。所有字段都可省略。

~~~yaml
profile: AGC-profile.yaml
bibliography: AGC-sources.json
csl: AGC-numeric.csl
toc: true
toc_depth: 3
~~~

- Markdown 的 `build` 和 `check` 只查原稿目录。指定 `--project 目录` 后只查该目录。不会向上搜索。`check 报告.docx` 不加载项目设置。命令行和 JSON 中的 `project_config` 会显示已加载的路径。
- `profile` 接受内置名、项目模板名、个人预设名或 YAML 路径。样式、分页、图宽和复核偏好仍放在该模板中。旧版同名文件仅定义排版模板时继续用 `--profile mdreport.yaml` 显式选择。
- `toc_fallback: libreoffice` 在自动页码缓存无法使用 Word 时生成兼容目录，默认 `pending` 保留待更新的空域。`bibliography_position: end` 将文献放在文末，默认 `before_appendix` 放在首个附录前。命令行同名选项优先，参见[目录和文献](publishing.md)。
- `bibliography` 可写单个路径或路径列表。`csl` 需要配套文献库。项目文件中的相对路径从文件所在目录解析。命令行的 `--bibliography` 会替换整个文献库列表，`--csl` 单独覆盖样式，两者仍相对 Markdown 解析。
- `toc_depth` 接受 1～6，单独设置即启用目录，`toc: false` 可关闭。构建时 `--toc` 或 `--toc-depth 2` 可开启目录，`--no-toc` 可关闭。源稿检查不生成目录。
- 跳过本次项目设置用 `--no-project-config`。配置无效时按 E201 修正。自动选用的模板须有现成的参考文档，不会自动执行额外的 Pandoc 参数或自定义读取器。确需这些功能时，检查模板及继承链后显式传入 `--profile`。

- `cover` 用于[装配和定制封面](covers.md)。项目配置用 `enabled: true` 启用，按次选择用 `--cover-template`，本次关闭用 `--no-cover`。

## Mermaid 主题

两个内置模板的初始主题都是 Mermaid 的 `default`。在用户主目录的 `.mdreport/config.yaml` 可按模板分别设置。可复制[用户配置示例](../assets/examples/config.yaml)，已有 `review` 时合并同级的 `mermaid` 段。

~~~yaml
mermaid:
  theme: default
  profiles:
    default: technical
    academic: neutral
~~~

`profiles` 左侧是模板名，右侧是主题名。上例让普通报告使用低饱和蓝，学术报告使用灰度。只保留 `mermaid: {theme: forest}` 可统一使用绿色。自定义模板按 YAML 文件主名匹配，导入的模板按所在目录名匹配。

| 主题 | 用途 |
|---|---|
| `default`、`classic`、`forest`、`neutral`、`base` | 靛蓝、经典淡紫、绿色、灰度、基础调色板 |
| `neo`、`redux`、`redux-color` | 现代边框、单色、多色分类。不同图表类型用色有区别，`neo` 系列导出 PNG 时使用纯色边框 |
| `dark`、`classic-dark`、`neo-dark`、`redux-dark`、`redux-dark-color` | 深色背景 |
| `auto` | 静态 PNG 使用浅色，导出后不会随界面切换 |
| `academic`、`technical`、`colorful`、`presentation` | mdreport 预设，依次为灰度、工程蓝、多色、黄底深色字。主题名 `academic` 等同于 `neutral`，与同名模板分开选择 |

只改一个项目时，在 `mdreport.yaml` 中写 `mermaid: {theme: colorful}`。维护自定义模板时也可在模板 YAML 中用同一写法。优先级从高到低为单图指定的官方主题、项目设置、当前自定义模板显式设置、用户对该模板的偏好、父模板的生效设置。内置模板独立读取各自的用户偏好，再回退到用户统一主题和内置默认值。

用 `doctor --profile academic --json` 查看模板的 `mermaid_theme` 和可选的 `mermaid_themes`。核对项目及单张图时运行 `check 报告.md --json`，查看 `mermaid.theme` 和各项 `mermaid.diagrams[].theme`。配置中拼错主题名会报告 E201。

## 自动分页

项目 YAML 的 `pagination` 控制报告结构。`default` 和 `academic` 默认开启 `enabled` 和 `toc_own_page`，让 `--toc` 生成的目录独立排版。普通章节自然续排。以下示例继承学术模板，并额外让题目与紧随的信息行单独放在首页，每章另起一页。

~~~yaml
extends: academic
pagination:
  title_page: true
  chapter_page_before: true
~~~

`own_page_titles` 包含摘要和 Abstract，各自独立排版。`page_before_titles` 包含参考文献、附录、致谢及英文名称，自动生成的参考文献也会另起一页。按 Word 标题一匹配，忽略空白与英文大小写，附录可带序号或说明。覆盖名单时填写完整列表。用 `pagination: {enabled: false}` 关闭自动分页，源稿[分页属性与指令](publishing.md#分页)仍生效。用 `doctor --profile 项目.yaml --json` 核对。

## 个人复核偏好

用户主目录的 `.mdreport/config.yaml` 支持 `review`、`mermaid` 和 `default_profile`，可只写其中一项。`MDREPORT_CONFIG` 指定其他用户文件，值为 `off` 时忽略用户文件。用户未要求修改个人偏好时，只为当前项目使用 `--profile`。项目 YAML 逐字段覆盖用户偏好，可用 `doctor --profile 项目.yaml --json` 核对 `user_config` 和 `review_settings`。以下示例将非末页留白阈值调到 45%，其余阈值保持默认。放到用户文件时去掉 `extends`。

~~~yaml
extends: default
review:
  whitespace:
    bottom_blank_ratio: 0.45
    figure_bottom_blank_ratio: 0.25
    severe_blank_ratio: 0.75
    last_page_blank_ratio: 0.75
  optimization: {max_change_ratio: 0.25, max_trials: 5, safety_pt: 8}
  equations: {center_offset_pt: 5, right_offset_pt: 3, min_gap_pt: 5}
  overflow: {text_pt: 4, libreoffice_text_pt: 6, object_pt: 2}
~~~

默认非末页阈值是 0.55。下一页顶部能定位到插图时，额外检查超过 0.25 的留白。旧配置若只设 `bottom_blank_ratio` 或 `text_pt`，图片或 LibreOffice 分别沿用该值。需要两种阈值时如上显式写出。

`review.optimization.max_change_ratio` 默认允许在图片基准高度的 ±25% 内等比调整，图高已有改动时按累计值计算。`max_trials` 默认最多试排 5 次，`safety_pt` 默认预留 8 磅。方案 B 可跨纯正文页向前寻找同节插图，与下一页首图共同调整。逐次记录见 `attempts`，选中序号见 `optimization.selected_attempt`。连续正文最大留白和累计留白见 `optimization.interval`。分节页另列在 `boundaries`，请结合预览判断是否保留。

`review.table.relax_two_line_prose` 默认为 `true`。自然折成两行、至少含六个汉字且未发现末行碎片的格子仍计入统计，免计入大量折行的格数阈值。设为 `false` 可恢复严格计数。可单独设置 `warning_lines: 3`，未指定的 `severe_lines` 自动提高至 4。末行碎片单独判定。

留白比例取 0～1，严重阈值不得低于普通阈值。`whitespace.enabled: false` 关闭 W320 和 W301，仍检查 W303。默认检查多页稿首页 `check_first_page`，跳过单页稿 `check_single_page: false`、可识别的封面 `ignore_cover` 和独立目录 `ignore_toc`，主动分页或分节按 `downgrade_explicit_breaks` 降为信息。`equations`、`overflow` 的单位均为磅。按告警码设 `review.severity`，如 `severity: {W320: info}`，可选 `default`、`warning`、`info`、`"off"`。仅支持版式告警，不通过降低级别代替实际复核。

## 首次导入

先查看建议，核对题目、标题层级、正文、题注、表格和代码样式。按样式名、大纲级别和实际引用次数匹配，表格、已识别的封面和目录单独统计。查看 `mapping` 的 `candidates`、`usage` 和 `effective`。`fallback` 表示将使用标准样式。需要替换时带上一个或多个 `--map 角色=样式名`，可用 `styles 样板.docx --json` 查看全部候选。

~~~powershell
python "./scripts/mdreport.py" import-template "D:/项目/样板.docx" --project "D:/项目" --name 校内
python "./scripts/mdreport.py" import-template "D:/项目/样板.docx" --project "D:/项目" --name 校内 --confirm
python "./scripts/mdreport.py" build "D:/项目/报告.md" --profile 校内 --agent --review
~~~

仅确认时保存，已存在的名称不会覆盖。核对映射时使用的 `--map` 在确认命令中也要保留，例如 `--map "heading1=章题" --map "body=实验正文"`。模板位于项目的 `.mdreport/profiles/校内/`，包含完整配置和参考文档。迁移时一起复制。构建默认在源文件同级查找项目模板，子目录中的报告可用 `--project` 指定根目录。其他命令默认使用工作目录。

导入提取命名样式、最后一节页面设置和简单页眉页脚，不复制样板正文、批注、图片或文档属性。项目模板保留简单页眉页脚中的文字，含图片或外部关系的复杂页眉页脚会跳过。导入后核对预览。仅靠局部直接格式排版的样板需要先建立对应样式。

## 跨项目复用

若用户希望以后在不同项目复用，选择 `--scope user`。预览与确认都会在临时目录中用匿名短稿试排。核对 `trial.differences`，尤其注意 W501 的样式歧义和 W502 的格式差异。预览不会发布预设。用户指定提取时，核对通过即可加 `--confirm` 保存。模板名只能含汉字、字母、数字、下划线和短横线。

~~~powershell
python "./scripts/mdreport.py" import-template "D:/样板/旧报告.docx" --name 校内 --scope user --mode faithful --extract-cover --review --json
python "./scripts/mdreport.py" import-template "D:/样板/旧报告.docx" --name 校内 --scope user --mode faithful --extract-cover --confirm --json
python "./scripts/mdreport.py" build "D:/新项目/报告.md" --profile default --cover-template "user:校内" --review --agent
~~~

- 新导入默认 `faithful`，保留命名样式、样式绑定的编号及表格样式，缺失编号不会自动补上。仍由导出器处理表格宽度、图片尺寸和分页。`--mode enhanced` 使用原有增强规则，如三级编号、列表缩进和三线表。旧预设沿用原配置。
- 个人预设存放在 `~/.mdreport/profiles/校内/`，仅重建简单页眉页脚中的页码域。自定义样式名、编号文字仍需在共享前核查。示例用内置正文搭配个人封面。要同时复用正文，改用 `--profile "user:校内" --cover`。仅要正文时省略 `--extract-cover`，提取规则首页见[封面指南](covers.md#从旧封面起步)。
- 优先级为命令行 `--profile`、项目 `profile`、个人 `default_profile`、内置 `default`。内置名保留。普通名称优先选择项目模板，再查个人目录。同名时用 `project:校内` 或 `user:校内` 明确选择。`profiles --project "D:/项目" --json` 显示选中项和路径。
- 仅在用户要求设为个人默认时执行 `python "./scripts/mdreport.py" set-default "user:校内"`。恢复内置默认用 `set-default default`。保留复核和主题设置，行内映射等特殊写法可能被重新排版。单个项目只需在 `mdreport.yaml` 指定 `profile`。

## 直接使用 YAML

显式 `--profile` 支持 YAML 路径。`extends` 可用 `default`、`academic` 或另一个 YAML 的相对路径。继承链不能成环。命令行相对路径基于调用目录，模板文件和父配置路径相对定义它们的 YAML 定位。横向页需要 19.5 cm 的图片时，Markdown 指定 `width=19.5cm`，项目配置只需覆盖图宽上限。

~~~yaml
extends: default
styles:
  title_size_pt: 20
figure:
  landscape_max_width_cm: 19.5
~~~

两项覆盖均可单独使用。题目字号允许半磅，省略时沿用模板。横向节和纵向节分别用 `landscape_max_width_cm` 和 `portrait_max_width_cm`，省略时使用 `max_width_cm`。实际图宽还受当前节版心及可用高度限制。W312 给出请求宽度、最终宽度和限制来源。

默认使用三线表。`table.outer_border.sz` 为 12（顶线和底线各 1.5 磅），`table.header_border.sz` 为 6（表头下 0.75 磅）。不画竖线和数据行分隔线。旧项目可设 `table.borders: none` 使用内部横线模式，再用 `table.row_border` 调整行间线。有序列表左侧和首行各缩进 1 字符。无序列表使用仿宋，正文及续行左缩进 2 字符，圆点悬挂 1 字符，嵌套每级增加 2 字符。标题一段后 0.5 行。正文及表格内的 Ω、Ω 单独使用 Times New Roman，公式保留数学字体。文献列表采用独立悬挂缩进。

已有参考文档时，将默认配置复制到项目并修改 reference.file。若只有样板，在项目内指定两个不同路径。

~~~yaml
reference:
  file: templates/reference.docx
  source: 样板.docx
~~~

从技能目录执行下列命令，替换项目路径。参考文档存在时优先复用，缺失时从 source 抽取。仅在需要刷新时给 build 加 --rebuild-ref，会重写 file。

~~~powershell
python "./scripts/mdreport.py" styles --profile "D:/项目/profile.yaml"
python "./scripts/mdreport.py" build "D:/项目/报告.md" --profile "D:/项目/profile.yaml"
~~~

styles 按名称列出匹配情况。重点核对 Title、heading 1、Body Text、Caption 和 Table，导入模板可另映射图题和表题。styles.shift_headings 控制章节升一级，figure.max_width_cm 限制图宽，table.layout 默认 fixed。抽取会移除正文和图片，含图页眉、复杂分节或批注的样板需单独核验。分发前检查文档属性、页脚和其他保留内容。

## 标题编号

按调整后的 Word 层级进行编号。要保留既有手写章节号，可在项目 YAML 中将 `numbering.enabled` 改为 `false`。显式的标题属性优先。自定义 `unnumbered_titles` 时写出完整名单，空列表表示只按 Markdown 的显式免编号属性处理。名单只匹配标题一，附录后可带序号和说明。

~~~yaml
extends: default
numbering:
  enabled: true
  unnumbered_titles: [摘要, Abstract, 前言, 附录, Appendix, 参考文献, References, 致谢, 目录]
~~~

## 代码与预览

以下是随包配置的可调部分。保留项目配置中的 reference 部分。字号单位为磅，可按 0.5 磅调整。长代码允许跨页，使用估计折行数决定短代码是否整段保留。预览页码可以移到右上角，不影响交付文档。

~~~yaml
code:
  font: Consolas
  east_asia_font: 宋体
  size_pt: 9
  background: "F2F4F7"
  highlight: true
  keep_together_max_lines: 6
review:
  page_number_corner: left  # 右上角用 right
  pages_per_sheet: 8        # 1～8，满 8 页按 4 列 × 2 行排列
  quality: auto             # auto / low / standard / high
~~~

总览按页序从左到右、从上到下排列。末张不足 8 页自动紧凑分行，页间距为 4 像素。命令行的 `--review-quality` 优先于 `review.quality`。自动模式下同一张总览有任意未确认页或新增页时使用标准清晰度，其余用低清。指定页和问题页仍分别生成高清图。

## 首页信息行

默认按 `^姓名` 识别。信息行位于标题后时，可在项目 YAML 中把课程也加入前缀。只有首页匹配的段落参与信息行孤字检查，检查结果不会自动缩小字号。

~~~yaml
extends: default
styles:
  info_line_pattern: '^(姓名|课程)[：:]'
~~~
