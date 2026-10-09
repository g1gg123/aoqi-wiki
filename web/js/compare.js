// 两次回归对比：只列有变化的场次与模块，退步在前
import { api } from "./api.js";
import { el, fmt, pct } from "./util.js";

function totalsLine(label, t) {
  return el("tr", {}, el("td", {}, label), el("td", {}, t.path),
    el("td", { class: "num" }, t.total === null ? "—" : fmt(t.exact) + " / " + fmt(t.total)),
    el("td", { class: "num" }, t.fit === null ? "—" : fmt(t.fit) + " / " + fmt(t.total)));
}

function signed(n) {
  if (n === null || n === undefined) return el("span", {}, "—");
  return el("span", { class: n > 0 ? "pos" : n < 0 ? "neg" : "" }, (n > 0 ? "+" : "") + fmt(n));
}

export async function render(c, params) {
  const a = params.get("a"), b = params.get("b");
  const r = await api.compare(a, b);
  const diff = (k) => (r.a[k] === null || r.b[k] === null ? null : r.b[k] - r.a[k]);
  c.append(el("h2", {}, "两次回归对比"),
    el("table", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "目录"), el("th", { class: "num" }, "伤害逐点相等"),
      el("th", { class: "num" }, "含随机区间")), totalsLine("A", r.a), totalsLine("B", r.b),
      el("tr", {}, el("td", {}, "B − A"), el("td", {}, ""), el("td", { class: "num" }, signed(diff("exact"))),
        el("td", { class: "num" }, signed(diff("fit"))))));

  if (!r.changes.length) {
    c.append(el("p", {}, "两次回归各模块完全相同"));
  } else {
    const fmtPair = (p) => (p ? p[0] + "/" + p[1] : "—");
    const rows = r.changes.map((x) => {
      const ra = x.a && x.a[1] ? x.a[0] / x.a[1] : null, rb = x.b && x.b[1] ? x.b[0] / x.b[1] : null;
      const cls = ra !== null && rb !== null ? (rb < ra ? "worse" : rb > ra ? "better" : "") : "";
      const go = () => { location.hash = "#/replay?path=" + encodeURIComponent(b + "/" + x.case) + "&module=" + encodeURIComponent(x.key); };
      return el("tr", { class: cls, onclick: go, style: "cursor:pointer" },
        el("td", {}, x.case), el("td", {}, x.name), el("td", { class: "num" }, fmtPair(x.a)),
        el("td", { class: "num" }, fmtPair(x.b)),
        el("td", { class: "num" }, signed((x.b ? x.b[0] : 0) - (x.a ? x.a[0] : 0))),
        el("td", { class: "num" }, ra === null || rb === null ? "—" : ((rb - ra) * 100).toFixed(1) + "%"));
    });
    c.append(el("h2", {}, "有变化的项 ", el("span", { class: "muted" }, "（共 " + r.changes.length + " 项；点一行打开 B 的这一场）")),
      el("div", { class: "scroll" }, el("table", {}, el("tr", {}, el("th", {}, "场次"), el("th", {}, "模块"),
        el("th", { class: "num" }, "A"), el("th", { class: "num" }, "B"), el("th", { class: "num" }, "一致数差"),
        el("th", { class: "num" }, "一致率差")), rows)));
  }
  if (r.only_a.length) c.append(el("p", {}, "只在 A 中的场次：" + r.only_a.join("、")));
  if (r.only_b.length) c.append(el("p", {}, "只在 B 中的场次：" + r.only_b.join("、")));
}
