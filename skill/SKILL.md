---
name: mdreport
description: 从材料撰写 Markdown 报告或将已有 Markdown 按模板导出为 Word DOCX，可生成 PDF 和带页码的预览图供视觉复核。适合含中文标题、可编辑公式、图表、代码、目录、交叉引用、参考文献或横向页面的实验报告、课程作业及技术报告。支持从 Word 样板导入模板。直接修改已有 Word 的修订或批注时改用文档编辑流程。
---

# Markdown 报告导出

先确认交付格式和用户指定的模板。已有 Markdown 直接使用，保留原文与配套资源。新建报告时，在项目目录写 UTF-8 Markdown，核实数据、单位和结论，不补造缺失的实验结果。章节结构以任务为准。

## 一次构建

以当前 SKILL.md 所在目录定位脚本。以下示例在技能目录运行，替换报告路径即可。也可从项目目录用脚本绝对路径调用。

~~~powershell
python "./scripts/mdreport.py" build "D:/课程 项目/报告.md" --agent --review
~~~

交付前加 `--preflight --review` 检查占位、题注和版式。仅需快速导出时去掉这两个选项。交付 PDF 请加 `--pdf`。默认在源文件旁生成同名 DOCX，已有同名成品通常会被替换，可用 `-o "目标路径.docx"` 改名。

构建自带源文件和 DOCX 结构检查，直接使用随包模板。初次排查环境或缺少依赖时运行 `python "./scripts/mdreport.py" doctor`。DOCX 需要 Python、PyYAML 和 Pandoc，PDF 另需 LibreOffice，页面预览还需 PyMuPDF。自动化调用用 `--json` 替换 `--agent`。

## 最小示例

首个 `#` 是报告题目。`##`、`###`、`####` 对应 Word 标题一至三级，自动显示“一、”“1.1”“1.1.1”。新写 Markdown 时只写标题文字，不手填章节号。摘要、附录、参考文献等保留标题一样式，默认不编号。标题末尾可加 `{.unnumbered}` 或 `{-}` 免编号，用 `{.numbered}` 强制编号。

表题单独成段，紧贴表格上方。行内公式用单美元符号，独立公式用双美元符号。下面的示例可直接构建。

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

图片相对源文件定位，独占一段，如 `![图 1　速度曲线](speed.png){width=11cm}`。代码使用围栏并保留语言标识。图片路径含空格、附录或特殊语法见 [输入约定](references/syntax.md)。

默认使用 `default` 的紧凑正文（11 磅、单倍行距）和三线表。只在用户或样板明确要求时选 `academic`（小四、1.5 倍行距）。不要因报告属于课程或科研项目就切换模板。仅调整图宽时继承 `default`。指定项目模板时用 `--profile 模板名` 或 YAML 路径。首次导入用户的 DOCX 样板时按 [模板维护](references/templates.md) 核对样式映射和页眉页脚，保存后按名称复用。

标题 1～3 与同一多级列表的各级关联。题注使用内置 Caption 样式，在简体中文 Word 选择“图表”或“表格”添加同序列题注。文献单引使用完整编号项的 REF 域。需要 Word 原生目录时加 `--toc`。先查看 `page_cache`，交付 Word 时优先确认按 Word 分页缓存成功。W409 表示尚未写入页码，W410 表示使用 LibreOffice 分页。直接编辑 DOCX 后，在 Word 更新域和整个目录，必要时重复更新前向引用。用 `check 成品.docx` 检查失效书签。参见 [长报告](references/publishing.md) 中的动态题注、章节及公式引用、数字文献和横向分节。文献库使用 `--bibliography sources.bib` 指定，不虚构条目。

## 核对与交付

1. 核对摘要中的公式、图片和表格数量。按 `line` 定位源文件，按 `page` 定位渲染页。异常时读 [故障排查](references/troubleshooting.md)。
2. 当 `review` 为 `ready` 或 `warnings` 时逐张打开 `preview`。总览默认每张最多四页。左上角绿色数字表示未触发页面警告，红底白字表示需查看 `page N` 高清图。先看红框标出的纸面裁切和 W310 表格公式，再看橙框标出的版心越界、图题和标题。可用 `--review-pages 2,4` 额外放大指定页。
3. 按诊断修正 Markdown 或项目配置，保留原始数据。重建时用 `--review-against 上次的build.json --reviewed-pages 1,2` 指定**上次已实际查看**的页码。只复用图像和警告都未变的已复核页。用 `review.page_map["2"]` 读取第 2 页的路径。未查看的页面不可标为已复核。

只交付本次输出中列出的实际文件。若 PDF 导出失败，交付 DOCX 并说明原因。生成预览后仍须实际查看才能声称完成视觉复核。未查看时明确说明，LibreOffice 与 Word 的分页可能不同。按要求附上源文件与所需资源。
