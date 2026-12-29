-- Run after citeproc so citation order and entry identifiers stay intact.
function Pandoc(doc)
  local limit = tonumber(pandoc.utils.stringify(doc.meta["mdreport-appendix-level"])) or 0
  local refs, appendix
  for i, block in ipairs(doc.blocks) do
    if block.t == "Div" and block.identifier == "refs" and block.classes:includes("references") then
      refs = i
    elseif not appendix and block.t == "Header" and block.level <= limit then
      local label = pandoc.utils.stringify(block.content):gsub("　", " "):gsub("：", ":"):gsub("（", "(")
      label = label:gsub("^%d+%.%s+", ""):lower()
      -- Lua patterns operate on bytes. Normalize Chinese numerals before
      -- matching an appendix designation, including 附录一 and 一、附录.
      for digit in ("一二三四五六七八九十百千零"):gmatch(utf8.charpattern) do
        label = label:gsub(digit, "0")
      end
      label = label:gsub("^%d+、%s*", "")
      local rest = label:match("^附录[a-z0-9]*(.*)") or label:match("^appendix(.*)")
      if rest and (rest == "" or rest:match("^[%s:(]")) then appendix = i end
    end
  end
  if not refs or #doc.blocks[refs].content == 0 then return doc end
  local heading = doc.blocks[refs-1]
  if not heading or heading.t ~= "Header" or heading.identifier ~= "bibliography" then
    -- An explicit #refs Div suppresses citeproc's automatic heading.
    if not heading or heading.t ~= "Header" or pandoc.utils.stringify(heading.content) ~= "参考文献" then
      table.insert(doc.blocks, refs, pandoc.Header(1, "参考文献", pandoc.Attr("bibliography", {"unnumbered"})))
    end
  elseif appendix and appendix < refs-1 then
    local entries = table.remove(doc.blocks, refs)
    table.remove(doc.blocks, refs-1)
    table.insert(doc.blocks, appendix, heading)
    table.insert(doc.blocks, appendix+1, entries)
  end
  return doc
end
