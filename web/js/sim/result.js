// 结果页：汇总、不支持、单位统计、各场列表与回放、复制试用实验单
import { api } from "../api.js";
import { el, fmt, pct, shortName, showError } from "../util.js";
import { mountReplay, unitMetaIndex } from "../replay.js";
import { AFFIXES, ELEMENTS, WHITEBOARD_RACE } from "./consts.js";
import { occupantsAt, schemeState } from "./side.js";
import { requestOf } from "./store.js";
import { loadCatalog } from "./library.js";

// P09：全阵速度明细（batch.summary.speed，口径与引擎判先手一致）
function speedNode(sp) {
  if (!sp) return el("div", { class: "muted" }, "全阵速度：本次运行没有返回 speed 明细（后端未接线或旧运行结果）。");
  if (!sp.available) {
    return el("div", { class: "muted" }, "全阵速度：取不到明细（" + (sp.reason || "原因未知") + "）。" + (sp.note || ""));
  }
  const teamItem = (team) => (sp.teams || {})[String(team)] || {};
  const total = (team) => {
    const item = teamItem(team);
    return fmt(item.total === null || item.total === undefined ? 0 : item.total) + "（" + ((item.contributors || []).length) + " 只）";
  };
  const unknownAll = [].concat(teamItem(0).unknown || [], teamItem(1).unknown || []);
  const rows = [];
  for (const team of [0, 1]) {
    const item = teamItem(team);
    (item.contributors || []).forEach((c) => rows.push(el("tr", {}, el("td", {}, team ? "右" : "左"),
      el("td", {}, shortName(c.name || c.uid)), el("td", { class: "num" }, c.slot == null ? "—" : c.slot + 1),
      el("td", {}, c.relation || "主体"), el("td", { class: "num" }, fmt(c.speed)))));
    (item.unknown || []).forEach((c) => rows.push(el("tr", {}, el("td", {}, team ? "右" : "左"),
      el("td", {}, shortName(c.name || c.uid)), el("td", { class: "num" }, c.slot == null ? "—" : c.slot + 1),
      el("td", {}, c.relation || "主体"), el("td", {}, "未知：" + (c.reason || "缺面板速度")))));
  }
  return el("div", { class: "sim-card" },
    "全阵速度（与先手同一口径，不计契约／召唤精灵、神使、异灵）：左 " + total(0) + "　右 " + total(1)
      + "　先手：" + (sp.first_team === 0 ? "左" : sp.first_team === 1 ? "右" : "—（未判定）"),
    unknownAll.length ? el("span", { class: "sim-warn" }, "　未知贡献 " + unknownAll.length + " 只：不能据此宣称确定先手") : null,
    el("details", {}, el("summary", {}, "贡献明细（取自第 " + ((sp.sample_i == null ? 0 : sp.sample_i) + 1) + " 场，" + (sp.phase || "—") + "）"),
      el("table", {}, el("tr", {}, ["阵营", "单位", "格号", "关系", "速度"].map((h) => el("th", {}, h))), rows),
      el("div", { class: "muted" }, sp.note || ""),
      el("div", { class: "muted" }, "口径来源：" + (sp.basis || "—"))));
}

async function experimentText(req, seed) {
  const catalog = await loadCatalog();
  const names = Object.fromEntries(catalog.map((p) => [p.race_id, shortName(p.name)]));
  // 多形态精灵：实验单里带上形态名（否则同名形态无法区分）
  const formNames = Object.fromEntries(catalog.filter((p) => p.form && Array.isArray(p.forms) && p.forms.length > 1)
    .map((p) => [p.race_id, p.form]));
  const lines = ["场景：" + req.scene + "　场数：" + req.n + "　种子：" + (seed == null ? "随机" : seed)];
  for (const [team, side] of [[0, req.left], [1, req.right]]) {
    lines.push("", (team ? "右阵（敌方）" : "左阵（我方）") + "　阵型加成：" + AFFIXES[side.affix || 0]);
    for (let slot = 0; slot < 9; slot++) {
      occupantsAt(side, slot).forEach((o) => {
        const extra = side.extras[o.key] || {};
        const pvpNames = (side.pvp && side.pvp.names) || {};
        let line = "  " + (slot + 1) + " 号格：" + (o.race === WHITEBOARD_RACE ? "白板精英" : shortName(names[o.race] || pvpNames[o.race] || o.race))
          + (formNames[o.race] ? "（形态 " + formNames[o.race] + "）" : "") + (o.role === "link" ? "（" + o.kind + "）" : "");
        if (o.race === WHITEBOARD_RACE && extra.whiteboard) {
          const w = extra.whiteboard;
          line += "　生命 " + fmt(w["生命"]) + "，物攻 " + fmt(w["超物攻"]) + "，魔攻 " + fmt(w["超魔攻"]) + "，物防 " + fmt(w["超物防"]) + "，魔防 " + fmt(w["超魔防"])
            + "，" + (ELEMENTS[w.element] || "神无极") + "，" + (w.attack_kind === "物" ? "物理" : "魔法");
        }
        // 自定义养成方案与手工覆盖必须写进实验单，否则重跑复现不了（V17）
        const st = schemeState(side, o.key);
        if (st.schemes[st.index]) {
          line += "　方案" + (st.index + 1) + "「" + st.names[st.index] + "」=" + JSON.stringify(st.schemes[st.index]);
        }
        const override = extra.panel_override || {};
        const overrideKeys = Object.keys(override);
        if (overrideKeys.length) line += "　手工覆盖 " + overrideKeys.map((k) => k + "=" + override[k]).join("、");
        const saved = st.schemes.map((s, i) => (s && i !== st.index ? i + 1 : null)).filter(Boolean);
        if (saved.length) line += "　（另有已保存方案：" + saved.join("、") + "）";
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
    try {
      const data = await api.encodeCode(side.formation, side.affix);
      // game_code 是游戏能导入的官方算法版本（旧 code 只在内部用）
      lines.push("  阵型代码：" + (data.game_code || data.code || "") + "（待游戏验证；不含自定义养成方案与手工覆盖）");
      if ((data.game_warnings || []).length) lines.push("  阵型代码提示：" + data.game_warnings.join("；"));
    } catch (e) { lines.push("  阵型代码：无法导出"); }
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
    c.append(speedNode(s.speed));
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
      const meta = await unitMetaIndex(b.units);       // 属性/职业图标：拿不到就不显示，不影响回放
      mountReplay(replayBox, { units: b.units, log: b.log, checks: [], damage_samples: [],
        sim_records: b.sim_records || null, sim_records_note: b.sim_records_note || null,
        sim_records_skill_names: b.sim_records_skill_names || null,
        battle_id: "第 " + (i + 1) + " 场", status: (b.winner === 0 ? "左胜" : b.winner === 1 ? "右胜" : "—") + "（" + (b.reason || "") + "）" },
        { module: null, title: "回放", simulated: true, meta });
      replayBox.scrollIntoView({ behavior: "smooth" });
    } catch (err) { replayBox.replaceChildren(); showError(replayBox, err); }
  }
}
