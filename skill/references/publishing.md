# 长报告

## 目录

目录显示与正文一致的章节号。带 `{.unnumbered}` 或 `{-}` 的标题保留目录项。用 [标题编号规则](syntax.md) 控制单个标题。

`build 报告.md --toc` 在题目与信息行后插入可跳转的目录，默认显示三级章节。也可只传 `--toc-depth 2`，深度可取 1～6，按模板调整后的章节层级计算。标题文字在构建时写入，页码使用 Word 的 PAGEREF 域。修改 Markdown 后重新构建。直接在 Word 修改分页时可更新域，章节增删或改名后需重新构建目录。不会更新域的阅读器可能不显示目录页码，请核对实际交付格式。

## 交叉引用

使用 Pandoc 标识与文档内链接。可先引用、后定义。图号和表号由作者维护。空链接读取标题文字，或取图题、表题开头的图号和表号。复杂编号和公式推荐直接给出链接文字。修改标识后同步修改引用。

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

交叉引用在输出中为 Word 书签和内部链接。标识在文档中应唯一。链接文本由本次构建生成。

## 参考文献

只使用已核实的本地文献库。正文按 Pandoc 引用语法写 `[@key]` 或 `[@first; @second]`。用 `--bibliography sources.bib` 指定 BibTeX 或 CSL JSON 文件，可重复指定。可选 `--csl style.csl` 指定本地样式。这些路径相对 Markdown 所在目录解析，支持绝对路径。请将示例中的键和文件名替换为实际条目。

~~~powershell
python "./scripts/mdreport.py" build "D:/项目/报告.md" --toc --bibliography "资料/文献.bib" --agent --review
~~~

Pandoc citeproc 处理引用并在末尾生成“参考文献”。缺失的键要向来源核实。命令行不指定文献库时不自动检索或补造文献。需要单独检查时用 `check` 并带上相同的文献库和 CSL 参数。交付时保留复现所需的 Markdown、图表、文献库、样式和项目模板。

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
