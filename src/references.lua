-- Resolve ordinary Markdown links after Pandoc has parsed code, math and captions.
-- A second pass allows forward references. Pandoc writes the actual Word bookmarks.
function Pandoc(doc)
  local labels = {}
  local function boundary(block)
    return block.t == "Div" and block.classes:includes("mdreport-section")
  end
  for i, block in ipairs(doc.blocks) do
    if boundary(block) and (i == 1 or i == #doc.blocks or boundary(doc.blocks[i-1])) then
      error("MDREPORT_E107 分节标记两侧都需要正文，请移除首尾或连续的空节。")
    end
  end
  local function register(el)
    local id = el.identifier
    if not id or id == "" then return end
    if labels[id] then
      error("MDREPORT_E105 重复的交叉引用标识 #" .. id .. "，请为每个目标设置唯一标识。")
    end
    local raw = el.caption and (el.caption.long or el.caption) or el.content
    local label = pandoc.utils.stringify(raw or {})
    local prefix = label:match("^图%s*%d+[%d.%-]*") or label:match("^表%s*%d+[%d.%-]*")
        or label:match("^图%s*%a[.%-]%d+") or label:match("^表%s*%a[.%-]%d+")
    labels[id] = prefix or label
  end
  doc:walk({Header=register, Figure=register, Table=register, Div=register,
            Span=register, Image=register, CodeBlock=register})
  local function link(el)
    if el.target:sub(1, 1) ~= "#" then return end
    local id = el.target:sub(2)
    if not labels[id] then
      error("MDREPORT_E105 未找到交叉引用 #" .. id .. "，请核对目标标识。")
    end
    local kind = nil
    for _, name in ipairs({"page","number","title","literal"}) do
      if el.classes:includes(name) then kind = name end
    end
    if #el.content == 0 then
      if labels[id] == "" then
        error("MDREPORT_E105 请为指向 #" .. id .. " 的链接填写显示文字。")
      end
      el.content = pandoc.Inlines({pandoc.Str(labels[id])})
      kind = kind or "auto"
    end
    if kind then
      el.content:insert(1, pandoc.RawInline("openxml", "<!--mdreport:ref:" .. kind .. "-->"))
      return el
    end
  end
  local function section(el)
    if not el.classes:includes("mdreport-section") then return end
    local direction = el.attributes.orientation or "portrait"
    if #el.content > 0 or (direction ~= "landscape" and direction ~= "portrait") then
      error("MDREPORT_E107 分节请使用空的 mdreport-section 区块，orientation 仅支持 portrait 或 landscape。")
    end
    return pandoc.RawBlock("openxml", '<w:p><w:pPr><w:pStyle w:val="MdreportSection_' ..
      direction .. '" /></w:pPr></w:p>')
  end
  -- Pandoc does not keep arbitrary heading attributes in DOCX. Carry an
  -- invisible flag through the writer, after resolving link display text.
  local function heading(el)
    el = el:walk({RawInline=function(raw)
      if raw.format == "html" and raw.text:lower():match("^<br%s*/?>$") then return pandoc.LineBreak() end
    end})
    local value = el.attributes.numbered
    local yes = el.classes:includes("numbered") or value == "true"
    local no = el.classes:includes("unnumbered") or value == "false"
    if (yes and no) or (value and value ~= "true" and value ~= "false") then
      error("MDREPORT_E109 标题编号属性冲突或无效，请只用 .numbered 或 .unnumbered。" ..
            pandoc.utils.stringify(el.content))
    end
    if yes or no then
      local flag = yes and "numbered" or "unnumbered"
      el.content:insert(1, pandoc.RawInline("openxml", "<!--mdreport:" .. flag .. "-->"))
    end
    return el
  end
  return doc:walk({Link=link, Div=section, Header=heading})
end
