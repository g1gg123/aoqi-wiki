// 回归总览：模块失分排序 + 场次 × 模块矩阵
import { api } from "./api.js";
import { el, fmt, pct, rateClass } from "./util.js";

function replayLink(run, cs, key) {
  return "#/replay?path=" + encodeURIComponent(run + "/" + cs) + (key ? "&module=" + encodeURIComponent(key) : "");
}

export async function render(c, params) {
  const run = params.get("run");
  const s = await api.summary(run);
  const t = s.totals;
  c.append(el("h2", {}, run),
    el("div", {}, "场次 " + s.cases.length + "　伤害逐点相等 " + (t.total === null ? "—" : fmt(t.exact) + " / " + fmt(t.total)) +
      "　含随机区间 " + (t.fit === null ? "—" : fmt(t.fit) + " / " + fmt(t.total))));
  const errs = Object.entries(s.errors || {});
  if (errs.length) c.append(el("div", { class: "error" }, "读取失败的场次：" + errs.map(([k, v]) => k + "（" + v + "）").join("；")));

  let sortKey = null;
  const matrixBox = el("div", { class: "scroll", style: "max-height:60vh" });
  const drawMatrix = () => {
    const cases = s.cases.slice();
    if (sortKey) {
      const lost = (cs) => { const p = (s.matrix[cs] || {})[sortKey]; return p ? p[1] - p[0] : 0; };
      cases.sort((a, b) => lost(b) - lost(a) || a.localeCompare(b));
    }
    const head = el("tr", {}, el("th", {}, "场次"), s.modules.map((m) =>
      el("th", { class: "num", style: m.key === sortKey ? "outline:2px solid var(--accent)" : null }, m.name)));
    const rows = cases.map((cs) => el("tr", {},
      el("td", {}, el("a", { href: replayLink(run, cs) }, cs)),
      s.modules.map((m) => {
        const p = (s.matrix[cs] || {})[m.key];
        if (!p || !p[1]) return el("td", { class: "num rate-none" }, "—");
        return el("td", { class: "num " + rateClass(p[0], p[1]) },
          el("a", { href: replayLink(run, cs, m.key), style: "color:inherit" }, p[0] + "/" + p[1]));
      })));
    matrixBox.replaceChildren(el("table", {}, head, rows));
  };

  const modRows = s.modules.map((m) => el("tr", {},
    el("td", {}, el("a", { onclick: () => { sortKey = m.key; drawMatrix(); } }, m.name)),
    el("td", { class: "num" }, fmt(m.matched)), el("td", { class: "num" }, fmt(m.checked)),
    el("td", { class: "num" }, fmt(m.lost)),
    el("td", { class: "num" }, pct(m.matched, m.checked), " ",
      el("span", { class: "bar", style: "width:" + (m.checked ? Math.round(m.matched / m.checked * 80) : 0) + "px" }))));
  c.append(el("h2", {}, "各模块失分 ", el("span", { class: "muted" }, "（点模块名，下表按该模块失分排序）")),
    el("table", {}, el("tr", {}, el("th", {}, "模块"), el("th", { class: "num" }, "一致"), el("th", { class: "num" }, "检验"),
      el("th", { class: "num" }, "失分"), el("th", { class: "num" }, "一致率")), modRows));
  c.append(el("h2", {}, "场次 × 模块"), matrixBox);
  drawMatrix();
}
