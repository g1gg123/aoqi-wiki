// 首页：回归输出与单份重放列表；勾选两个回归可对比
import { api } from "./api.js";
import { el, fmt } from "./util.js";

function when(t) {
  return new Date(t * 1000).toLocaleString("zh-CN", { hour12: false });
}

export async function render(c) {
  const data = await api.runs();
  const picked = [];
  const btn = el("button", { disabled: true, onclick: () => {
    location.hash = "#/compare?a=" + encodeURIComponent(picked[0]) + "&b=" + encodeURIComponent(picked[1]);
  } }, "对比所选两个回归");
  const update = () => { btn.disabled = picked.length !== 2; };

  c.append(
    el("p", {}, el("a", { href: "#/trial-replay", class: "big-link" }, "▶ 试用回放"),
      el("span", { class: "muted" }, "　导入战报对号，套用布阵跑引擎重放，多场汇总与伤害样本")),
    el("p", {}, el("a", { href: "#/arena", class: "big-link" }, "▶ 排行榜守阵"),
      el("span", { class: "muted" }, "　浏览 6 战区前 50 / 排位前 100 的守阵，一键载入模拟器敌方")),
    el("p", {}, el("a", { href: "#/sim", class: "big-link" }, "▶ 试用模拟"),
      el("span", { class: "muted" }, "　摆阵容、开关规则，批量运行并回放（结果仅供参考）")),
    el("p", {}, el("a", { href: "#/data", class: "big-link" }, "▶ 更新数据"),
      el("span", { class: "muted" }, "　触发本机抓包：更新排行榜守阵、更新背包与仓库灵初精灵")));
  c.append(el("h2", {}, "回归输出 ", el("span", { class: "muted" }, "（勾选两个后对比；先勾的作为 A）")), btn);
  const rows = data.regressions.map((r) => el("tr", {},
    el("td", {}, el("input", { type: "checkbox", onchange: (e) => {
      if (e.target.checked) picked.push(r.path); else picked.splice(picked.indexOf(r.path), 1);
      update();
    } })),
    el("td", {}, el("a", { href: "#/run?run=" + encodeURIComponent(r.path) }, r.path)),
    el("td", {}, when(r.mtime)),
    el("td", { class: "num" }, fmt(r.cases)),
    el("td", { class: "num" }, r.total === null ? "—" : fmt(r.exact) + " / " + fmt(r.total)),
    el("td", { class: "num" }, r.fit === null ? "—" : fmt(r.fit) + " / " + fmt(r.total))));
  c.append(el("div", { class: "scroll" }, el("table", {},
    el("tr", {}, el("th", {}, ""), el("th", {}, "目录"), el("th", {}, "时间"), el("th", { class: "num" }, "场次"),
      el("th", { class: "num" }, "伤害逐点相等"), el("th", { class: "num" }, "含随机区间")),
    rows.length ? rows : el("tr", {}, el("td", { colspan: 6, class: "muted" }, "没有找到回归输出")))));

  c.append(el("h2", {}, "单份重放"));
  const singles = data.replays.map((r) => el("tr", {},
    el("td", {}, el("a", { href: "#/replay?path=" + encodeURIComponent(r.path) }, r.path)),
    el("td", {}, when(r.mtime))));
  c.append(el("div", { class: "scroll" }, el("table", {},
    el("tr", {}, el("th", {}, "目录"), el("th", {}, "时间")),
    singles.length ? singles : el("tr", {}, el("td", { colspan: 2, class: "muted" }, "没有找到单份重放")))));
}
