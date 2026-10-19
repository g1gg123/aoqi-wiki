# -*- coding: utf-8 -*-
"""技能原文里的方括号词条 → 可高亮的词条表（规格 2026-10-19 第 2 节）。

官方词条说明来自 battleconfig 内嵌的 `EntryConfigXML`（`aoqi_client.extract.extract_entries`）：
`{词条名: {"desc", "type"}}`，`type` 原值里 `"2"` 是通用词条、`"1"` 是精灵专属词条。技能写法里的
「[词条·参数]」由 `aoqi_client.lingchu.lookup_term` 拆成「基础名 + 参数」，说明里的 `ARG` 用参数代入。

词条表里没有、但官方状态表（`src["buffer_catalog"]`，`{id: {name, desc, ...}}`）里有同名状态的，
用状态说明兜底（`source="状态"`）；再没有、但词条表里有「写法·…」同族变体的（如「[集中]」只有
「集中·横向/纵向/全体」），列出各变体（`source="同族"`，变体可再点开）；都没有的写进 `missing`，
**不伪造说明**（前端按其他词条说明里的引用给出「出现在」）。说明里再引用的词条递归展开（深度上限
`max_depth`；已在表里的不重复展开，除非这次从更浅处遇到，防环）。

只依赖标准库与 `aoqi_client.lingchu`，Python 3.8 兼容。
"""
from aoqi_client.lingchu import clean_desc, lookup_term, referenced_terms

# 官方 EntryConfigXML 的 type 原值 → 界面标签；不认识的原样保留
TYPE_LABELS = {"2": "通用", "1": "专属"}
STATUS_TYPE = "状态说明"
FAMILY_TYPE = "同族词条"
# 状态说明里的占位符：`#pet#` 指精灵本身
STATUS_PET_PLACEHOLDER = "#pet#"


def _type_label(raw):
    """EntryConfigXML 的 type 原值 → 中文标签；缺失或不认识时保留原值。"""
    text = "" if raw is None else str(raw)
    if not text:
        return ""
    return TYPE_LABELS.get(text, text)


def _status_table(buffer_catalog):
    """官方状态表 → {状态名: 说明}；同名取第一条非空 desc（保持表内顺序）。"""
    table = {}
    for item in (buffer_catalog or {}).values():
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("nm")
        desc = item.get("desc")
        if not name or not desc:
            continue
        if str(name) in table:
            continue
        table[str(name)] = str(desc)
    return table


def _status_desc(text):
    """状态说明：去标签、保留换行，`#pet#` 换成「精灵」。"""
    return clean_desc(text).replace(STATUS_PET_PLACEHOLDER, "精灵")


def term_table(texts, entries, buffer_catalog=None, max_depth=4):
    """若干段技能原文 → (词条表, 缺失写法列表)。

    `texts` 是原文（可含 `<br>`、`<font>` 标签）；返回的 `terms` 以**技能里的写法**为键：

    `{"text": 写法, "base": 基础名, "arg": 参数或 "", "type": 通用/专属/状态说明, "source": 词条/状态,
      "desc": 说明（ARG 已代入、去标签）, "refs": [说明里再引用的写法...]}`

    `missing` 是词条表与状态表都没有的写法（去重、保持出现顺序），不伪造说明。
    """
    entry_table = entries or {}
    status_table = _status_table(buffer_catalog)
    depth_limit = max_depth if isinstance(max_depth, int) and max_depth > 0 else 0
    terms, missing, missing_seen = {}, [], set()

    def resolve(written):
        """写法 → 词条条目；词条表、状态表都没有时返回 None（不伪造）。"""
        base, arg = lookup_term(written, entry_table)
        if base is not None:
            item = entry_table.get(base) or {}
            desc = item.get("desc") or ""
            if arg:
                desc = desc.replace("ARG", arg)
            return {"text": written, "base": base, "arg": arg or "",
                    "type": _type_label(item.get("type")), "source": "词条",
                    "desc": clean_desc(desc), "refs": []}
        if status_table:
            base, arg = lookup_term(written, status_table)
            if base is not None:
                return {"text": written, "base": base, "arg": arg or "", "type": STATUS_TYPE,
                        "source": "状态", "desc": _status_desc(status_table[base]), "refs": []}
        return family(written)

    def family(written):
        """「[集中]」这类族名：官方表只有「集中·横向/纵向/全体」等变体时，列出各变体（可再点开）。"""
        prefix = written + "·"
        variants = [name for name in entry_table if name.startswith(prefix)]
        if not variants:
            return None
        lines = ["官方词条表没有「%s」的单独说明，只有以下同族词条：" % written]
        lines.extend("[%s]" % name for name in variants)
        return {"text": written, "base": written, "arg": "", "type": FAMILY_TYPE,
                "source": "同族", "desc": "\n".join(lines), "refs": []}

    depth_of = {}

    def visit(written, depth):
        if written in terms:
            # 先在深处遇到、没展开下一层的，后来从更浅处再遇到时补展开
            if depth >= depth_of[written]:
                return terms[written]
            depth_of[written] = depth
            item = terms[written]
            for sub in item["refs"]:
                if depth < depth_limit:
                    visit(sub, depth + 1)
            return item
        item = resolve(written)
        if item is None:
            if written not in missing_seen:
                missing_seen.add(written)
                missing.append(written)
            return None
        terms[written] = item
        depth_of[written] = depth
        # refs 一律照记（说明里引用到的写法都列出来）；只在深度上限内继续展开下一层
        for sub in referenced_terms(item["desc"]):
            if sub not in item["refs"]:
                item["refs"].append(sub)
            if depth < depth_limit:
                visit(sub, depth + 1)
        return item

    for text in texts or ():
        for written in referenced_terms(str(text or "")):
            visit(written, 1)
    return terms, missing
