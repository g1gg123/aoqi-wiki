// 结果页：汇总、不支持、单位统计、各场列表与回放、复制试用实验单
import { api } from "../api.js";
import { el, fmt, pct, shortName, showError } from "../util.js";
import { mountReplay } from "../replay.js";
import { AFFIXES, ELEMENTS, WHITEBOARD_RACE } from "./consts.js";
import { occupantsAt } from "./side.js";
import { requestOf } from "./store.js";
import { loadCatalog } from "./library.js";

async function experimentText(req, seed) {
  const names = Object.fromEntries((await loadCatalog()).map((p) => [p.race_id, shortName(p.name)]));
  const lines = ["场景：" + req.scene + "　场数：" + req.n + "　种子：" + (seed == null ? "随机" : seed)];
  for (const [team, side] of [[0, req.left], [1, req.right]]) {
    lines.push("", (team ? "右阵（敌方）" : "左阵（我方）") + "　阵型加成：" + AFFIXES[side.affix || 0]);
    for (let slot = 0; slot < 9; slot++) {
      occupantsAt(side, slot).forEach((o) => {
        const extra = side.extras[o.key] || {};
        const pvpNames = (side.pvp && side.pvp.names) || {};
        let line = "  " + (slot + 1) + " 号格：" + (o.race === WHITEBOARD_RACE ? "白板精英" : shortName(names[o.race] || pvpNames[o.race] || o.race)) + (o.role === "link" ? "（" + o.kind + "）" : "");
        if (o.race === WHITEBOARD_RACE && extra.whiteboard) {
          const w = extra.whiteboard;
          line += "　生命 " + fmt(w["生命"]) + "，物攻 " + fmt(w["超物攻"]) + "，魔攻 " + fmt(w["超魔攻"]) + "，物防 " + fmt(w["超物防"]) + "，魔防 " + fmt(w["超魔防"])
            + "，" + (ELEMENTS[w.element] || "神无极") + "，" + (w.attack_kind === "物" ? "物理" : "魔法");
        }
        if ((extra.plugins_add || []).length) line += "　加插件 " + extra.plugins_add.join("、");
        if ((extra.plugins_remove || []).length) line += "　去插件 " + extra.plugins_remove.join("、");
        lines.push(line);
      });
    }
    const sc = side.formation.sc || {};
    lines.push("  英雄技 " + ((sc.h || {}).i || "无") + "　通灵技 " + ((sc.p || {}).i || "不指定")
      + "　元能技 " + (((sc.ts || {}).s || [])[0] ? sc.ts.s[0].i + "（目标 " + (sc.ts.s[0].s[0].p + 1) + " 号格）" : "无"));
    if (side.scene_plugins_off.length) lines.push("  关闭场景插件：" + side.scene_plugins_off.join("、"));
    if (side.scene_plugins_add.length) lines.push("  追加场景插件：" + side.scene_plugins_add.join("、"));
    try { lines.push("  阵型代码：" + (await api.encodeCode(side.formation)).code + "（待游戏验证）"); }
    catch (e) { lines.push("  阵型代码：无法导出"); }
  }
  return lines.join("\n");
}

export async function render(c, params) {
  const run = params.get("run");
  c.replaceChildren(el("h2", {}, "模拟结果　", el("a", { href: "#/sim" }, "← 返回试用模拟")),
    el("div", { class: "notice" }, "独立运行结果未经整场验证，仅供参考"));
  let data;
  try { data = await api.simSummary(run); } catch (err) { showError(c, err); return; }
  const s = data.summary;
  {
    const n = data.n - s.failed;
    c.append(el("div", { class: "sim-card" },
      "场景 " + data.scene + "　共 " + data.n + " 场　种子 " + data.seed + "　左胜 " + s.wins[0] + "（" + pct(s.wins[0], n) + "）　右胜 " + s.wins[1]
        + "（" + pct(s.wins[1], n) + "）　平均回合 " + fmt(s.avg_rounds) + "　平均存活 " + (s.avg_alive || []).map(fmt).join(" : ")
        + (s.failed ? "　失败 " + s.failed + " 场" : "")));
    if (s.unsupported_total > 0) {
      c.append(el("details", { class: "sim-warn" }, el("summary", {}, "有 " + s.unsupported_total + " 处「不支持」的机制，结果可能失真（点开查看）"),
        el("ul", {}, Object.entries(s.unsupported_by_unit).map(([k, v]) => el("li", {}, k + "：" + v + " 次")))));
    }
    if ((data.warnings || []).length) {
      c.append(el("details", {}, el("summary", {}, "构建输入时的警告 " + data.warnings.length + " 条"), el("ul", {}, data.warnings.map((w) => el("li", {}, w)))));
    }
    const cols = [["team", "阵营"], ["name", "单位"], ["alive_rate", "存活率"], ["avg_damage_dealt", "平均输出"], ["avg_damage_taken", "平均承伤"],
      ["avg_actions", "平均出手"], ["avg_death_round", "平均死亡回合"]];
    let sortKey = null, desc = true;
    const tableBox = el("div", { class: "scroll" });
    const drawTable = () => {
      const rows = data.units.slice();
      if (sortKey) rows.sort((a, b) => ((a[sortKey] ?? -1) - (b[sortKey] ?? -1)) * (desc ? -1 : 1));
      tableBox.replaceChildren(el("table", {}, el("tr", {}, cols.map(([k, label]) => el("th", { class: "num", style: "cursor:pointer",
        onclick: () => { desc = sortKey === k ? !desc : true; sortKey = k; drawTable(); } }, label))),
        rows.map((u) => el("tr", {}, el("td", {}, u.team ? "右" : "左"), el("td", {}, shortName(u.name)),
          el("td", { class: "num" }, u.alive_rate == null ? "—" : (u.alive_rate * 100).toFixed(0) + "%"),
          el("td", { class: "num" }, fmt(Math.round(u.avg_damage_dealt || 0))), el("td", { class: "num" }, fmt(Math.round(u.avg_damage_taken || 0))),
          el("td", { class: "num" }, fmt(u.avg_actions)), el("td", { class: "num" }, fmt(u.avg_death_round))))));
    };
    c.append(el("h3", {}, "单位统计（成功场次平均）"), tableBox);
    drawTable();
  }
  const replayBox = el("div", {});
  const battles = data.battles || [];
  {
    c.append(el("h3", {}, "各场"), el("table", {}, el("tr", {}, ["#", "种子", "胜方", "原因", "回合", "存活", "不支持", ""].map((h) => el("th", {}, h))),
      battles.map((b) => el("tr", {}, el("td", {}, b.i + 1), el("td", {}, b.seed), el("td", {}, b.winner === 0 ? "左" : b.winner === 1 ? "右" : "—"),
        el("td", {}, b.error || b.reason || "—"), el("td", { class: "num" }, b.rounds ?? "—"), el("td", {}, b.alive ? b.alive.join(" : ") : "—"),
        el("td", { class: "num" }, b.unsupported), el("td", {}, b.error ? null : el("button", { onclick: () => showBattle(b.i) }, "回放"))))));
  }
  const req = requestOf(run);
  c.append(el("div", { class: "controls" }, el("button", { disabled: !req, title: req ? "" : "原始布阵不可用（只在本浏览器运行过的结果可复制）",
    onclick: async () => {
      const text = await experimentText(req, data.seed);
      try { await navigator.clipboard.writeText(text); alert("已复制试用实验单"); }
      catch (e) { const ta = el("textarea", { rows: 12, style: "width:100%" }, text); c.append(ta); ta.select(); }
    } }, "复制为试用实验单")), replayBox);

  async function showBattle(i) {
    replayBox.replaceChildren(el("div", { class: "muted" }, "加载第 " + (i + 1) + " 场…"));
    try {
      const b = await api.simBattle(run, i);
      replayBox.replaceChildren();
      mountReplay(replayBox, { units: b.units, log: b.log, checks: [], damage_samples: [],
        battle_id: "第 " + (i + 1) + " 场", status: (b.winner === 0 ? "左胜" : b.winner === 1 ? "右胜" : "—") + "（" + (b.reason || "") + "）" },
        { module: null, title: "回放", simulated: true });
      replayBox.scrollIntoView({ behavior: "smooth" });
    } catch (err) { replayBox.replaceChildren(); showError(replayBox, err); }
  }
}
