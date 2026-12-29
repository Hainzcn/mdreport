-- Resolve ordinary Markdown links after Pandoc has parsed code, math and captions.
-- A second pass allows forward references. Pandoc writes the actual Word bookmarks.
function Pandoc(doc)
  local labels, types = {}, {}
  local function note(subtype, id)
    io.stderr:write("MDREPORT_NOTE " .. pandoc.json.encode({subtype=subtype, identifier=id}) .. "\n")
  end
  local function boundary(block)
    return block.t == "Div" and block.classes:includes("mdreport-section")
  end
  -- Only top-level TeX blocks count. Never rewrite text inside math or code.
  local function page_command(block)
    if block.t ~= "RawBlock" or block.format ~= "tex" then return false end
    local seen = false
    for command in block.text:gmatch("%S+") do
      if command ~= "\\newpage" and command ~= "\\pagebreak" then return false end
      seen = true
    end
    return seen
  end
  local previous
  for i, block in ipairs(doc.blocks) do
    if page_command(block) then
      doc.blocks[i] = pandoc.RawBlock("openxml", "<!--mdreport:newpage-->")
    else
      if boundary(block) and (not previous or boundary(previous)) then
        error("MDREPORT_E107 分节标记两侧都需要正文，请移除首尾或连续的空节。")
      end
      previous = block
    end
  end
  if previous and boundary(previous) then
    error("MDREPORT_E107 分节标记后需要正文。")
  end
  local function register(el)
    local id = el.identifier
    if not id or id == "" then return end
    if labels[id] then
      note("duplicate_anchor", id)
      return
    end
    local raw = el.caption and (el.caption.long or el.caption) or el.content
    local label = pandoc.utils.stringify(raw or {})
    local prefix = label:match("^图%s*%d+[%d.%-]*") or label:match("^表%s*%d+[%d.%-]*")
        or label:match("^图%s*%a[.%-]%d+") or label:match("^表%s*%a[.%-]%d+")
    labels[id] = prefix or label
  end
  doc:walk({Header=register, Figure=register, Table=register, Div=register,
            Span=register, Image=register, CodeBlock=register})
  -- Only infer types from standalone objects, never id spelling.
  for i, block in ipairs(doc.blocks) do
    local span = block.t == "Para" and #block.content == 1 and block.content[1]
    if block.t == "Figure" then
      types[block.identifier] = "图"
    elseif span and span.t == "Span" then
      if #span.content == 1 and span.content[1].t == "Math" then
        types[span.identifier] = "eq"
      elseif (doc.blocks[i+1] and doc.blocks[i+1].t == "Table") or
             (doc.blocks[i-1] and doc.blocks[i-1].t == "Table") then
        types[span.identifier] = "表"
      end
    end
  end
  local function decode(el)
    if el.target:sub(1, 1) == "#" then
      el.target = el.target:gsub("%%(%x%x)", function(h) return string.char(tonumber(h,16)) end)
      return el
    end
  end
  doc = doc:walk({Link=decode})
  local function inspect(items)
    for i, el in ipairs(items) do
      if el.t == "Link" and el.target:sub(1, 1) == "#" and #el.content == 0 and
          #el.classes == 0 and i > 1 then
        local id = el.target:sub(2)
        local kind = types[id]
        local left = items[i-1].t == "Str" and items[i-1].text or ""
        local right = items[i+1] and items[i+1].t == "Str" and items[i+1].text or ""
        if kind == "eq" then
          if (left:match("%($") and right:match("^%)")) or
             (left:match("（$") and right:match("^）")) then note("double_parentheses", id) end
        elseif kind and left:sub(-#kind) == kind and labels[id] and
               labels[id]:match("^" .. kind .. "%s*%d+[%d.%-]*$") then
          note("duplicate_label", id)
        end
      end
    end
  end
  doc:walk({Inlines=inspect})
  local function link(el)
    if el.target:sub(1, 1) ~= "#" then return end
    local id = el.target:sub(2)
    if not labels[id] then
      note("unresolved_ref", id)
      return
    end
    local kind = nil
    for _, name in ipairs({"page","number","title","literal"}) do
      if el.classes:includes(name) then kind = name end
    end
    if #el.content == 0 then
      if labels[id] == "" then
        note("empty_label", id)
        return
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
    local before = el.classes:includes("page-before") or el.classes:includes("own-page")
    local after = el.classes:includes("page-after") or el.classes:includes("own-page")
    local skip = el.classes:includes("no-page-break")
    if skip and (before or after) then
      error("MDREPORT_E113 .no-page-break 与其他分页属性冲突。" .. pandoc.utils.stringify(el.content))
    end
    if before or after or skip then
      local mode = skip and "skip" or (before and after and "own") or (before and "before") or "after"
      el.content:insert(1, pandoc.RawInline("openxml", "<!--mdreport:page:" .. mode .. "-->"))
    end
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
  local function table_breaks(el)
    return el:walk({RawInline=function(raw)
      if raw.format == "html" and raw.text:lower():match("^<br%s*/?>$") then return pandoc.LineBreak() end
    end})
  end
  return doc:walk({Link=link, Div=section, Header=heading, Table=table_breaks})
end
