// 试用主界面：场景、批量参数、左右阵卡片、开始战斗、已存阵容、历次运行
import { api } from "../api.js";
import { el, fmt, shortName, showError } from "../util.js";
import { AFFIXES, TRIAL_SCENE, WHITEBOARD_RACE } from "./consts.js";
import { lineupErrors, normalizeSide, schemeState } from "./side.js";
import { getState, rememberRequest, setSide, setState, sideOf } from "./store.js";
import { renderGrid } from "./grid.js";
import { loadCatalog } from "./library.js";
import { openAffix } from "./affix.js";
import { openOpponentImport } from "./pvp.js";
import { carryResolver, carryWarnings } from "./link.js";

const speedCache = new Map();

// 单只主精灵的面板速度：请求带当前养成方案与覆盖，保证与运行时的输入一致
export async function mainSpeed(team, entry, side, sceneName) {
  if (entry.r === WHITEBOARD_RACE) {
    return { speed: 0, source: "白板面板（后端固定 0）", reason: null };
  }
  const key = "p" + entry.p;
  const extra = side.extras[key] || {};
  const schemeIndex = schemeState(side, key).index;
  // PVP 我方按**手选的背包实例**预览（R11）：与运行的 `pvp.instance_choice` 同一来源（键是本体 raceId，
  // 阵型代码里的 r 就是本体）；没手选时后端按战力最高的默认实例。实例进缓存键，换实例必须重新取。
  const choice = team === 0 && side.pvp && side.pvp.instance_choice ? side.pvp.instance_choice[String(entry.r)] : undefined;
  const instance = choice === undefined || choice === null || choice === "" ? null : Number(choice);
  const cacheKey = [entry.r, team, sceneName, schemeIndex, JSON.stringify(extra), instance].join("|");
  if (speedCache.has(cacheKey)) return speedCache.get(cacheKey);
  let out;
  try {
    // 右阵是对手：预览要带抓包与 UID（后端按对手记录重建面板），不能去我方背包找实例
    const opp = (side.pvp && team === 1)
      ? { pcap: side.pvp.pcap, uid: side.pvp.uid, port: side.pvp.port } : {};
    const preview = await api.unitPreview(Object.assign({ race_id: entry.r, team, slot: entry.p, role: "main",
      scene: sceneName, extras: JSON.stringify(extra), scheme: schemeIndex },
      instance === null ? {} : { instance_id: instance }, opp));
    const panel = preview.overridden || preview.panel || {};
    const value = panel["速度"];
    out = value === null || value === undefined || typeof value !== "number"
      ? { speed: null, reason: (preview.unknown_reasons || {})["速度"] || "预览接口没有返回面板速度", source: preview.panel_source || null }
      : { speed: value, source: preview.panel_source || null, reason: null };
  } catch (err) {
    out = { speed: null, reason: err.message || String(err), source: null };
  }
  speedCache.set(cacheKey, out);
  return out;
}

// P09：全阵速度与先手计算同一口径 —— 只算主体（契约／召唤精灵、神使不参与）；
// 克隆与异灵在战斗开始时才由插件生成，页面不预估，明确标注。
async function teamSpeed(team, side, sceneName) {
  const rows = [];
  let total = 0, unknown = 0;
  for (const entry of side.formation.ps || []) {
    const info = await mainSpeed(team, entry, side, sceneName);
    const name = entry.r === WHITEBOARD_RACE ? "白板精英" : String(entry.r);
    rows.push({ slot: entry.p, race: entry.r, name, speed: info.speed, source: info.source, reason: info.reason });
    if (info.speed === null) unknown += 1; else total += info.speed;
  }
  return { total, unknown, rows, count: (side.formation.ps || []).length };
}

function speedSummaryNode(info) {
  const text = fmt(Math.round(info.total)) + "（" + info.count + " 只主精灵）"
    + (info.unknown ? "　未知贡献 " + info.unknown + " 只（缺面板速度，不能据此宣称先手）" : "");
  return el("div", {},
    el("div", {}, "全阵速度：" + text,
      el("span", { class: "muted" }, "　（与先手同一口径：不计契约／召唤精灵、神使、异灵；克隆与异灵在战斗开始时生成，页面不预估）")),
    info.count ? el("details", {}, el("summary", {}, "速度贡献明细（可检查）"),
      el("table", {}, el("tr", {}, el("th", {}, "格号"), el("th", {}, "单位"), el("th", {}, "面板速度"), el("th", {}, "来源／原因")),
        info.rows.map((r) => el("tr", {}, el("td", {}, r.slot + 1), el("td", {}, shortName(r.name || r.race)),
          el("td", { class: "num" }, r.speed === null ? "未知" : fmt(r.speed)),
          el("td", {}, r.speed === null ? (r.reason || "缺速度") : (r.source || "—"))))),
      el("div", { class: "muted" }, "这是开战时的全阵总速度（决定先手）；大回合中的单体速度变化不影响它。")) : null);
}

export async function render(c) {
  let scenes = [{ name: TRIAL_SCENE, lineup: null, plugins: { "0": [], "1": [] } }];
  let names = {};
  const top = el("div", {});
  c.replaceChildren(el("h2", {}, "试用模拟　", el("a", { href: "#/" }, "← 返回查看器")),
    el("div", { class: "notice" }, "独立运行结果未经整场验证，仅供参考"), top);
  try { scenes = (await api.presets()).scenes; names = Object.fromEntries((await loadCatalog()).map((p) => [p.race_id, p.name])); }
  catch (err) { showError(top, err); return; }
  const body = el("div", {});
  top.append(body);

  let drawSeq = 0;
  const carryCache = new Map();
  const carryResults = new Map();
  const carryKindOf = carryResolver(carryResults);
  async function draw() {
    const mySeq = ++drawSeq;                       // 旧的 draw（例如换实例前发出的速度请求）返回后不能覆盖新页面
    const st = getState();
    const scene = scenes.find((s) => s.name === st.scene) || scenes[0];
    const pvp = scene.name !== TRIAL_SCENE;
    const reasons = [];
    const owners = [0, 1].flatMap((team) => sideOf(team).formation.ps.filter((e) => e.a && Number(e.ar) === 2).map((e) => e.r));
    await Promise.all(owners.map((race) => {
      if (!carryCache.has(race)) carryCache.set(race, api.carry(race).catch(() => ({ available: false, candidates: [] }))
        .then((info) => { carryResults.set(race, info); }));
      return carryCache.get(race);
    }));
    if (mySeq !== drawSeq) return;
    for (const team of [0, 1]) lineupErrors(sideOf(team), scene.lineup, { team, pvp, carryKindOf }).forEach((e) => reasons.push((team ? "右阵：" : "左阵：") + e));
    if (pvp && !(sideOf(0).pvp && sideOf(0).pvp.code)) reasons.push("左阵：先导入我方阵型代码");
    if (pvp && !(sideOf(1).pvp && sideOf(1).pvp.pcap)) reasons.push("右阵：先从抓包导入对手");
    if (!sideOf(0).formation.ps.length || !sideOf(1).formation.ps.length) reasons.push("双方都要至少上阵 1 只");
    const msg = el("div", {});
    const startBtn = el("button", { class: "big-link", disabled: reasons.length > 0, title: reasons.join("；"), onclick: async () => {
      const body2 = { scene: st.scene, left: sideOf(0), right: sideOf(1), n: st.n, seed: st.seed };
      startBtn.disabled = true; startBtn.textContent = "运行中…"; msg.replaceChildren();
      try {
        const result = await api.simulate(body2);
        rememberRequest(result.run, body2);
        location.hash = "#/sim/result?run=" + encodeURIComponent(result.run);
      } catch (err) { showError(msg, err); startBtn.disabled = false; startBtn.textContent = "开始战斗"; }
    } }, "开始战斗");
    const card = async (team) => {
      const side = sideOf(team);
      const buttons = [];
      if (!pvp || team === 0) buttons.push(el("button", { onclick: () => { location.hash = "#/sim/edit?side=" + team; } }, "布阵"));
      if (pvp && team === 1) buttons.push(el("button", { onclick: () => openOpponentImport(draw) }, "从抓包导入对手"));
      buttons.push(el("button", { onclick: () => openAffix(team, draw) }, "加成设置"));
      const errors = lineupErrors(side, scene.lineup, { team, pvp, carryKindOf });
      errors.push(...carryWarnings(side, carryKindOf));
      const speed = await teamSpeed(team, side, st.scene);
      return el("div", { class: "sim-card" },
        el("h3", {}, team === 0 ? "左阵（我方）" : "右阵（敌方）"),
        renderGrid(team, side, { size: "small", names: Object.assign({}, names, (side.pvp && side.pvp.names) || {}) }),
        el("div", {}, "英雄技：" + ((side.formation.sc.h || {}).i || "无")),
        speedSummaryNode(speed),
        el("div", {}, "阵型加成：" + AFFIXES[side.affix || 0]
          + (side.pvp && side.pvp.uid ? "　对手 UID " + side.pvp.uid : "")),
        errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
        el("div", { class: "controls" }, buttons));
    };
    const [leftCard, rightCard] = [await card(0), await card(1)];
    let saved = { left: [null, null, null, null, null], right: [null, null, null, null, null] };
    try { saved = await api.lineups(); } catch (e) { /* 读不到就显示空槽 */ }
    const slots = (key, team) => el("div", {}, (team ? "右阵" : "左阵") + "：", saved[key].map((s, i) => el("span", { class: "chip" },
      (i + 1) + "号 " + (s ? s.formation.ps.length + " 只" : "空") + " ",
      s ? el("a", { onclick: () => { setSide(team, normalizeSide(s)); draw(); } }, "载入") : null, " ",
      el("a", { onclick: async () => { saved[key][i] = sideOf(team); try { await api.saveLineups(saved); draw(); } catch (err) { showError(msg, err); } } }, "存到此槽"))));
    let runs = [];
    try { runs = (await api.simRuns()).runs.slice(0, 10); } catch (e) { runs = []; }
    if (mySeq !== drawSeq) return;
    body.replaceChildren(
      el("div", { class: "sim-top" },
        "场景：", el("select", { onchange: (e) => { setState({ scene: e.target.value }); draw(); } },
          scenes.map((s) => el("option", { value: s.name, selected: s.name === st.scene }, s.name))),
        "批量：", el("input", { type: "number", min: 1, max: 200, value: st.n, style: "width:70px",
          onchange: (e) => { const n = Math.min(200, Math.max(1, parseInt(e.target.value, 10) || 10)); setState({ n }); draw(); } }), "场",
        "种子：", el("input", { type: "number", value: st.seed == null ? "" : st.seed, placeholder: "随机", style: "width:110px",
          onchange: (e) => { const v = e.target.value.trim(); setState({ seed: v === "" ? null : parseInt(v, 10) }); } })),
      el("div", { class: "sim-sides" }, leftCard, el("div", { style: "align-self:center;text-align:center" }, startBtn,
        reasons.length ? el("div", { class: "muted" }, reasons.join("；")) : null), rightCard),
      msg,
      el("h3", {}, "已保存阵容"), slots("left", 0), slots("right", 1),
      el("h3", {}, "历次运行"),
      runs.length ? el("table", {}, el("tr", {}, el("th", {}, "运行"), el("th", {}, "场景"), el("th", {}, "场数"), el("th", {}, "左胜 / 右胜")),
        runs.map((r) => el("tr", {}, el("td", {}, el("a", { href: "#/sim/result?run=" + encodeURIComponent(r.run) }, r.run.split("/").pop())),
          el("td", {}, r.scene || "—"), el("td", { class: "num" }, r.n), el("td", { class: "num" }, (r.wins || ["—", "—"]).join(" / "))))) :
        el("div", { class: "muted" }, "还没有运行过"));
  }
  await draw();
}
