# 分页检查样例

## 一、正常同页

下图与图题同页，代码块保留原有的缩进和高亮。

![图 1　同页显示的分布图](example.png){width=10cm}

```python
def mean(values):
    return sum(values) / len(values)
```

```{=openxml}
<w:p><w:r><w:br w:type="page"/></w:r></w:p>
```

## 二、图题分离

下图的题注被强制移到下一页。

![](example.png){width=12cm}

```{=openxml}
<w:p><w:r><w:br w:type="page"/></w:r></w:p>
```

图 2　被强制移到下一页的图题

上一页只有图像。下一个标题的正文被强制移到下一页。

## 三、孤立的标题

```{=openxml}
<w:p><w:r><w:br w:type="page"/></w:r></w:p>
```

本段与标题分离。下一行使用负的右缩进，故意超出版心。

```{=openxml}
<w:p><w:pPr><w:ind w:right="-880"/><w:jc w:val="right"/></w:pPr><w:r><w:t>这行文字超出右侧版心</w:t></w:r></w:p>
```

表 1　检查对象与页码

| 项目 | 页码 |
|---|---|
| 图题分离 | 2、3 |
| 孤立标题 | 3 |
| 内容越界 | 4 |

## 四、检查说明

本样例用于验证提示的页码。封装工具不会为了消除警告而修改显式分页或原始文本。
