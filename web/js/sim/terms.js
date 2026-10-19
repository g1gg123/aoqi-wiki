// 技能原文里的方括号词条：切分与说明（纯函数，无 DOM 依赖；规格 2026-10-19 第 2 节）。
//
// 词条表由后端 `/api/unit-preview` 的 `terms` 给出（`aoqi_sim/terms.py` 从官方 EntryConfigXML 与状态表
// 生成，键是技能里的写法，如「死亡复生·50%」「连携储备」）。这里只做展示用的切分：
// 方括号写法本身保留在 term 片段的显示文字里，`terms` 里查得到才算 known（可点开说明）。
//
// Node 自检：node web/js/sim/terms.selftest.mjs
const TERM = /\[([^\[\]]+)\]/g;
const SOURCE_LABELS = { "词条": "官方词条表", "状态": "官方状态表", "同族": "官方词条表（同族）" };

/**
 * 原文 → 片段数组。
 * `[{kind:"text", text}]` / `[{kind:"term", text:"[写法]", written:"写法", known:true|false, listed:bool}]`
 * `listed` = 该写法在后端给的 `missing` 列表里（当前 UI 不区分，留作诊断）。
 */
export function splitTerms(text, terms, missing) {
  const raw = text === null || text === undefined ? "" : String(text);
  if (!raw) return [];
  const table = terms && typeof terms === "object" ? terms : {};
  const missingList = Array.isArray(missing) ? missing : [];
  const out = [];
  let last = 0;
  TERM.lastIndex = 0;
  let m = TERM.exec(raw);
  while (m) {
    if (m.index > last) out.push({ kind: "text", text: raw.slice(last, m.index) });
    const written = String(m[1]).trim();
    const known = !!table[written];
    out.push({ kind: "term", text: m[0], written, known, listed: !known && missingList.includes(written) });
    last = m.index + m[0].length;
    m = TERM.exec(raw);
  }
  if (last < raw.length) out.push({ kind: "text", text: raw.slice(last) });
  return out;
}

/**
 * 写法 → 说明框内容 `{title, typeLabel, sourceLabel, desc, refs}`；词条表里没有时返回 null（不伪造）。
 */
export function termDetail(written, terms) {
  const table = terms && typeof terms === "object" ? terms : {};
  const item = table[written];
  if (!item || typeof item !== "object") return null;
  return {
    title: item.text || written,
    typeLabel: item.type || "",
    sourceLabel: SOURCE_LABELS[item.source] || "官方词条表",
    desc: item.desc || "",
    refs: Array.isArray(item.refs) ? item.refs.slice() : [],
  };
}

/**
 * 官方两张表都没有说明的写法 → 「出现在哪些词条说明里」的说明框内容（引用方可再点开）；
 * 没有任何词条引用它时返回 null（仍不可点，不伪造说明）。
 */
export function missingDetail(written, terms) {
  const table = terms && typeof terms === "object" ? terms : {};
  if (table[written]) return null;
  const referrers = Object.keys(table).filter((key) => {
    const refs = table[key] && Array.isArray(table[key].refs) ? table[key].refs : [];
    return key !== written && refs.includes(written);
  });
  if (!referrers.length) return null;
  return {
    title: written,
    typeLabel: "无单独说明",
    sourceLabel: "",
    desc: "官方词条表和状态表都没有「" + written + "」的单独说明，它出现在以下词条的说明里：\n"
      + referrers.map((key) => "[" + key + "]").join("\n"),
    refs: referrers,
  };
}
