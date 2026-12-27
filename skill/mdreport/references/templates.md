# 选择与维护模板

默认读取技能内 assets/profiles/default.yaml。显式 --profile 使用指定 YAML，未填项采用脚本内置值。命令行相对路径基于调用目录，配置中的 reference.file 和 reference.source 基于 YAML 所在目录。旧配置若用 tools/templates/... 相对项目根目录定位，应改为相对配置文件的路径。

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

styles 按名称列出匹配情况。重点核对 Title、heading 1、Body Text、Image Caption、Table Caption 和 Table。styles.shift_headings 控制章节升一级，figure.max_width_cm 限制图宽，table.layout 默认 fixed。抽取会移除正文和图片，含图页眉、复杂分节或批注的样板需单独核验。分发前检查文档属性、页脚和其他保留内容。
