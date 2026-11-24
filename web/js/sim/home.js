// 试用主界面：场景、批量参数、左右阵卡片、开始战斗、已存阵容、历次运行
import { api } from "../api.js";
import { pvpLabel } from "../arena/data.js";
import { el, fill, fmt, shortName, showError } from "../util.js";
import { banner, maybeStart, onPageManifestReload } from "../avatar-sync.js";
import { mountModelBanner } from "../model-sync.js";
import { AFFIXES, TRIAL_SCENE, WHITEBOARD_RACE } from "./consts.js";
import { counts, elementOverridesOf, elementSkillOf, gridHighlights, lineupErrors, normalizeSide, psychicOf, schemeState, selfElementSkillsOf } from "./side.js";
import { getState, rememberRequest, setSide, setState, sideOf } from "./store.js";
import { renderGrid } from "./grid.js";
import { loadCatalog } from "./library.js";
import { buildIndex, ensureMeta, racesOfSide } from "./meta.js";
import { quotaFrom } from "./quota.js";
import { openAffix } from "./affix.js";
import { openOpponentImport } from "./pvp.js";
import { carryResolver, carryWarnings } from "./link.js";
import { openModal } from "./unit.js";

const speedCache = new Map();

// 右阵对手来源 → 预览接口查询参数：排行榜守阵（arena）优先，其次抓包（pcap），
// 实时对手（message）没有查询串参数（GET 预览接口不认识整条消息，见最终报告里的后端缺口）。
export function opponentQuery(pvp) {
  if (!pvp) return {};
  if (pvp.arena) {
    const out = { arena_task: pvp.arena.task };
    if (pvp.arena.uid !== null && pvp.arena.uid !== undefined) out.arena_uid = pvp.arena.uid;
    if (pvp.arena.name) out.arena_name = pvp.arena.name;
    if (pvp.arena.file) out.arena_file = pvp.arena.file;
    return out;
  }
  if (pvp.message) return {};
  return { pcap: pvp.pcap, uid: pvp.uid, port: pvp.port };
}

// 右阵来源文案：排行榜/抓包由 arena/data.js 的 pvpLabel 统一，实时对手消息在这里补一条
// （pvpLabel 只认识 arena/pcap；改 arena/data.js 不在 Phase 0 的写面内）。
export function sourceLabel(pvp) {
  if (!pvp) return "";
  if (pvp.message) {
    const label = pvp.label || {};
    const name = label.player || (pvp.message.name ? String(pvp.message.name) : "对手");
    return "实时对手：" + name;
  }
  return pvpLabel(pvp);
}

// 单只主精灵的预览（与运行同一份方案/extras/实例）：缓存键把方案、覆盖与手选实例都算进去。
// 速度与「星灵三颗上限」都读这一份响应，不重复请求。
async function previewOf(team, entry, side, sceneName) {
  // 实时对手（right.pvp.message）只能随 POST /api/simulate 提交：GET /api/unit-preview
  // 没有传整条消息的查询参数，再请求也只会拿到「右阵预览需要对手抓包或排行榜守阵」。
  // 直接给出原因，不制造无用 400；「开始战斗」不受影响（后端 _resolve_opponent 认 message）。
  if (team === 1 && side.pvp && side.pvp.message) {
    return { preview: null, error: "实时对手来源暂不支持单只预览（可直接「开始战斗」）" };
  }
  const key = "p" + entry.p;
  const extra = side.extras[key] || {};
  const schemeIndex = schemeState(side, key).index;
  const choice = team === 0 && side.pvp && side.pvp.instance_choice ? side.pvp.instance_choice[String(entry.r)] : undefined;
  const instance = choice === undefined || choice === null || choice === "" ? null : Number(choice);
  // 右阵是对手：预览要带抓包或排行榜守阵与 UID（后端按对手记录重建面板），不能去我方背包找实例
  const opp = (side.pvp && team === 1) ? opponentQuery(side.pvp) : {};
  const cacheKey = [entry.r, team, sceneName, schemeIndex, JSON.stringify(extra), instance,
    JSON.stringify(opp)].join("|");
  if (speedCache.has(cacheKey)) return speedCache.get(cacheKey);
  let out;
  try {
    const preview = await api.unitPreview(Object.assign({ race_id: entry.r, team, slot: entry.p, role: "main",
      scene: sceneName, extras: JSON.stringify(extra), scheme: schemeIndex },
      instance === null ? {} : { instance_id: instance }, opp));
    out = { preview, error: null };
  } catch (err) {
    out = { preview: null, error: err.message || String(err) };
  }
  speedCache.set(cacheKey, out);
  return out;
}

// 单只主精灵的面板速度：请求带当前养成方案与覆盖，保证与运行时的输入一致
export async function mainSpeed(team, entry, side, sceneName) {
  if (entry.r === WHITEBOARD_RACE) {
    return { speed: 0, source: "白板面板（后端固定 0）", reason: null };
  }
  const { preview, error } = await previewOf(team, entry, side, sceneName);
  if (!preview) return { speed: null, reason: error, source: null };
  const panel = preview.overridden || preview.panel || {};
  const value = panel["速度"];
  if (value === null || value === undefined || typeof value !== "number") {
    return { speed: null, source: preview.panel_source || null,
      reason: (preview.unknown_reasons || {})["速度"] || "预览接口没有返回面板速度" };
  }
  return { speed: value, source: preview.panel_source || null, reason: null };
}

// 星轮闪耀上限的首页检查：闪耀超过 3 颗（或闪耀未点亮）不能启动模拟——后端也会拒绝，
// 这里提前给出**短**中文原因（完整后端逐条原因仍放在按钮 title 里），不让用户点完才发现；
// 也避免把长文案塞进中间列把左右阵卡挤变形（规格 §1.5/§2）。
async function unitQuota(team, entry, side, sceneName) {
  if (entry.r === WHITEBOARD_RACE) return { quota: null, errors: [] };
  const { preview, error } = await previewOf(team, entry, side, sceneName);
  if (!preview) return { quota: null, errors: [], error };
  const quota = quotaFrom(preview);
  const errors = [];
  if (preview.valid === false) {
    if (quota && quota.used !== null && quota.over) {
      errors.push((entry.p + 1) + " 号格：闪耀星灵超限 " + quota.used + "/" + quota.limit
        + "，请在精灵设置里取消闪耀到 " + quota.limit + " 颗以内");
    } else {
      const first = (preview.errors || [])[0] || "配置无效";
      errors.push((entry.p + 1) + " 号格：" + String(first).slice(0, 60) + "…（详见按钮提示）");
    }
  } else if (quota && quota.over) {
    errors.push((entry.p + 1) + " 号格：闪耀星灵超限 " + quota.used + "/" + quota.limit);
  }
  return { quota, errors, error: null, detail: (preview.errors || []).join("；") };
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

// 技能号 → 名称（阵容卡显示用）：每个技能号只请求一次；查不到或接口不可用时退回显示技能号
const skillNameCache = new Map();

function skillNameOf(id) {
  const key = String(id);
  if (!skillNameCache.has(key)) {
    skillNameCache.set(key, api.skillNames([key])
      .then((res) => ((res && res.names) || {})[key] || null)
      .catch(() => null));
  }
  return skillNameCache.get(key);
}

export function skillLabel(id) {
  if (id === null || id === undefined || id === "" || Number(id) === 0) return el("span", {}, "无");
  const node = el("span", { title: "技能号 " + id }, "…");
  skillNameOf(id).then((name) => { node.textContent = name || ("技能 " + id); });
  return node;
}

export function renderSlotChips(savedLineups, team, onUpdate, onError) {
  const key = team ? "right" : "left";
  return (savedLineups[key] || []).map((s, i) =>
    el("span", { class: "chip", style: "margin-right: 4px;" },
      (i + 1) + "号 " + (s && s.formation && s.formation.ps ? s.formation.ps.length + " 只" : "空") + " ",
      s ? el("a", {
        onclick: () => {
          setSide(team, normalizeSide(s));
          if (onUpdate) onUpdate();
        }
      }, "载入") : null,
      " ",
      el("a", {
        onclick: async () => {
          if (!savedLineups[key]) savedLineups[key] = [];
          savedLineups[key][i] = sideOf(team);
          try {
            await api.saveLineups(savedLineups);
            if (onUpdate) onUpdate();
          } catch (err) {
            if (onError) onError(err);
            else alert("保存失败：" + (err.message || String(err)));
          }
        }
      }, "存到此槽")));
}

export function openLoadSlotModal(team, onLoaded, onError) {
  openModal((team === 0 ? "左阵" : "右阵") + "：从存档槽载入", async (box, close) => {
    let saved = { left: [], right: [] };
    const body = el("div", {}, el("div", { class: "muted" }, "加载存档槽中…"));
    box.append(body);
    try {
      saved = await api.lineups();
    } catch (err) {
      if (onError) onError(err);
      body.replaceChildren(el("div", { class: "error" }, "读取存档失败：" + (err.message || String(err))));
      return;
    }
    const key = team ? "right" : "left";
    const slotList = (saved[key] || []).slice(0, 5);
    while (slotList.length < 5) slotList.push(null);
    const rows = slotList.map((s, i) => {
      const occupied = s && s.formation && Array.isArray(s.formation.ps) && s.formation.ps.length > 0;
      const count = occupied ? s.formation.ps.length : 0;
      const loadBtn = el("button", {
        disabled: !occupied,
        onclick: () => {
          setSide(team, normalizeSide(s));
          close();
          if (onLoaded) onLoaded();
        },
      }, "载入");
      return el("tr", {},
        el("td", {}, (i + 1) + " 号槽"),
        el("td", {}, occupied ? count + " 只精灵" : el("span", { class: "muted" }, "空槽")),
        el("td", {}, loadBtn));
    });
    body.replaceChildren(
      el("table", { style: "width: 100%; margin: 8px 0;" },
        el("tr", {}, el("th", {}, "槽位"), el("th", {}, "阵容内容"), el("th", {}, "操作")),
        rows),
      el("div", { class: "controls" },
        el("button", { onclick: close }, "取消")));
  });
}

export function openSaveSlotModal(team, onSaved, onError) {
  openModal((team === 0 ? "左阵" : "右阵") + "：存到存档槽", async (box, close) => {
    let saved = { left: [], right: [] };
    const body = el("div", {}, el("div", { class: "muted" }, "加载存档槽中…"));
    box.append(body);
    try {
      saved = await api.lineups();
    } catch (err) {
      if (onError) onError(err);
      body.replaceChildren(el("div", { class: "error" }, "读取存档失败：" + (err.message || String(err))));
      return;
    }
    const key = team ? "right" : "left";
    const slotList = (saved[key] || []).slice(0, 5);
    while (slotList.length < 5) slotList.push(null);
    const rows = slotList.map((s, i) => {
      const occupied = s && s.formation && Array.isArray(s.formation.ps) && s.formation.ps.length > 0;
      const count = occupied ? s.formation.ps.length : 0;
      const saveBtn = el("button", {
        onclick: async () => {
          saveBtn.disabled = true;
          saveBtn.textContent = "保存中…";
          try {
            if (!saved[key]) saved[key] = [];
            saved[key][i] = sideOf(team);
            await api.saveLineups(saved);
            close();
            if (onSaved) onSaved();
          } catch (err) {
            saveBtn.disabled = false;
            saveBtn.textContent = "存到此槽";
            if (onError) onError(err);
            else alert("保存失败：" + (err.message || String(err)));
          }
        },
      }, "存到此槽");
      return el("tr", {},
        el("td", {}, (i + 1) + " 号槽"),
        el("td", {}, occupied ? count + " 只精灵（将被覆盖）" : el("span", { class: "muted" }, "空槽")),
        el("td", {}, saveBtn));
    });
    body.replaceChildren(
      el("div", { class: "muted" }, "选择要将当前工作区阵容保存到的存档槽："),
      el("table", { style: "width: 100%; margin: 8px 0;" },
        el("tr", {}, el("th", {}, "槽位"), el("th", {}, "当前内容"), el("th", {}, "操作")),
        rows),
      el("div", { class: "controls" },
        el("button", { onclick: close }, "取消")));
  });
}

export function renderLineupCard(teamOrOpts, names, metaIndex, savedLineups, onUpdate, onError) {
  let opts = {};
  if (typeof teamOrOpts === "object" && teamOrOpts !== null) {
    opts = teamOrOpts;
  } else {
    opts = { team: teamOrOpts, names, metaIndex, savedLineups, onUpdate, onError };
  }
  const team = opts.team === 1 ? 1 : 0;
  const side = opts.side || sideOf(team);
  const cardNames = opts.names || {};
  const cardMeta = opts.metaIndex || opts.meta || {};
  const from = opts.from !== undefined ? opts.from : "trial-replay";
  const title = opts.title || (team === 0 ? "左阵（工作区）" : "右阵（工作区）");
  const onUp = opts.onUpdate;
  const onErr = opts.onError;
  const saved = opts.savedLineups;

  const sideCounts = counts(side);
  const errors = lineupErrors(side, null, { team, pvp: false });

  const buttons = [
    el("a", { href: "#/sim/edit?side=" + team + (from ? "&from=" + encodeURIComponent(from) : ""), class: "btn chip" }, "布阵"),
    el("button", { onclick: () => openLoadSlotModal(team, onUp, onErr) }, "从存档槽载入…"),
    el("button", { onclick: () => openSaveSlotModal(team, onUp, onErr) }, "存到存档槽…"),
    ...(opts.extraButtons || []),
  ];

  const slotChips = saved ? el("div", { style: "margin-top: 8px;" },
    el("div", { class: "muted" }, "存档槽快捷："),
    renderSlotChips(saved, team, onUp, onErr)) : null;

  if (!sideCounts.occupied) {
    return el("div", { class: "sim-card", style: "flex: 1; min-width: 280px;" },
      el("h3", {}, title),
      el("div", { class: "muted", style: "margin: 16px 0;" }, "还没有布阵"),
      el("div", { class: "controls" }, buttons),
      slotChips);
  }

  const elementSkills = opts.elementSkills || [];
  const selfSkills = opts.selfSkills || [];
  const selfSkillIds = opts.selfSkillIds || new Set(selfSkills.map((s) => Number(s.id)));
  const elementOverrides = opts.elementOverrides || elementOverridesOf(side, selfSkillIds, elementSkills, selfSkills);
  const highlights = opts.highlights || gridHighlights(side, selfSkillIds);

  const summaryNodes = [
    el("div", {}, "上阵数量：" + sideCounts.occupied + " 只" + (sideCounts.mains ? "（主精灵 " + sideCounts.mains + (sideCounts.links ? "，契约 " + sideCounts.links : "") + (sideCounts.servants ? "，神使 " + sideCounts.servants : "") + "）" : "")),
    el("div", {}, "英雄技：", skillLabel((side.formation.sc.h || {}).i)),
    el("div", {}, "阵型加成：" + (AFFIXES[side.affix || 0] || "无")),
  ];
  const psychic = psychicOf(side);
  if (psychic) {
    summaryNodes.push(el("div", {}, "通灵技：", skillLabel(psychic)));
  }
  const ele = elementSkillOf(side, selfSkillIds);
  if (ele && ele.skillId) {
    summaryNodes.push(el("div", {}, "元素技：", skillLabel(ele.skillId), (ele.targetSlot != null ? "（目标 " + (ele.targetSlot + 1) + " 号格）" : "")));
  }
  const selfEles = selfElementSkillsOf(side, selfSkillIds);
  if (selfEles.length) {
    for (const seg of selfEles) {
      const ov = elementOverrides[Number(seg.casterSlot)];
      summaryNodes.push(el("div", {}, "幻元技：", skillLabel(seg.skillId),
        (seg.casterSlot != null ? "（" + (seg.casterSlot + 1) + " 号格" + (ov && ov.name ? " → " + ov.name : "") + "）" : "")));
    }
  }

  return el("div", { class: "sim-card", style: "flex: 1; min-width: 280px;" },
    el("h3", {}, title),
    renderGrid(team, side, { size: "small", names: cardNames, meta: cardMeta, elementOverrides, highlights }),
    ...summaryNodes,
    errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
    el("div", { class: "controls" }, buttons),
    slotChips);
}

export async function render(c) {
  let scenes = [{ name: TRIAL_SCENE, lineup: null, plugins: { "0": [], "1": [] } }];
  let names = {};
  let metaIndex = {};
  let elementSkills = [], selfSkills = [];
  const top = el("div", {});
  const syncBar = el("div", {});                  // 头像补齐状态一行（同步中 / 刚完成 / 失败）
  const modelSyncBar = el("div", {});             // 新精灵检测/自动建模一行（运行中 / 刚热加载 / 有缺口）
  c.replaceChildren(el("h2", {}, "试用模拟　", el("a", { href: "#/" }, "← 返回查看器")),
    el("div", { class: "notice" }, "独立运行结果未经整场验证，仅供参考"), syncBar, modelSyncBar, top);
  try {
    const catalog = await loadCatalog();
    scenes = (await api.presets()).scenes;
    names = Object.fromEntries(catalog.map((p) => [p.race_id, p.name]));
    metaIndex = buildIndex(catalog);            // 布阵格元信息（属性／基础职业／全部特殊职业）
  } catch (err) { showError(top, err); return; }
  try {
    const options = await api.elementSkills();
    elementSkills = options.skills || [];
    selfSkills = options.self_skills || [];
  } catch (e) { /* 留空 */ }
  const selfSkillIds = new Set(selfSkills.map((s) => Number(s.id)));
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
    const details = [];                      // 完整逐条原因（按钮 title 用，不塞进中间列）
    const addReason = (short, full) => {
      reasons.push(short);
      if (full) details.push(full);
    };
    const owners = [0, 1].flatMap((team) => sideOf(team).formation.ps.filter((e) => e.a && Number(e.ar) === 2).map((e) => e.r));
    await Promise.all(owners.map((race) => {
      if (!carryCache.has(race)) carryCache.set(race, api.carry(race).catch(() => ({ available: false, candidates: [] }))
        .then((info) => { carryResults.set(race, info); }));
      return carryCache.get(race);
    }));
    if (mySeq !== drawSeq) return;
    // 布阵格元信息：一次补齐缺的 race（皮肤／PVP 对手），再同步渲染两个缩略棋盘
    const races = racesOfSide(sideOf(0)).concat(racesOfSide(sideOf(1)));
    metaIndex = await ensureMeta(metaIndex, races, (miss) => api.catalog({ race: miss.join(",") }));
    if (mySeq !== drawSeq) return;
    for (const team of [0, 1]) lineupErrors(sideOf(team), scene.lineup, { team, pvp, carryKindOf }).forEach((e) => addReason((team ? "右阵：" : "左阵：") + e, null));
    // 星轮闪耀上限：模板／背包／「沿用基础来源」的闪耀超过 3 颗会被后端拒绝，首页提前给**短**中文原因
    for (const team of [0, 1]) {
      for (const entry of sideOf(team).formation.ps || []) {
        const info = await unitQuota(team, entry, sideOf(team), st.scene);
        info.errors.forEach((e) => addReason((team ? "右阵：" : "左阵：") + e, info.detail || null));
      }
    }
    if (mySeq !== drawSeq) return;
    if (pvp && !(sideOf(0).pvp && sideOf(0).pvp.code)) addReason("左阵：先导入我方阵型代码", null);
    const rightPvp = sideOf(1).pvp || {};
    // 右阵来源白名单：抓包（pcap）、排行榜守阵（arena）、实时对手消息（message）。
    // message 由 #/live「载入试用模拟器敌方」写入（后端 /api/simulate 走 opponent_from_message）。
    if (pvp && !(rightPvp.pcap || rightPvp.arena || rightPvp.message)) {
      addReason("右阵：先从抓包、排行榜或实时对手导入对手", null);
    }
    if (!sideOf(0).formation.ps.length || !sideOf(1).formation.ps.length) addReason("双方都要至少上阵 1 只", null);
    const msg = el("div", {});
    const startBtn = el("button", { class: "big-link", disabled: reasons.length > 0,
      title: reasons.concat(details).join("；"), onclick: async () => {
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
      if (pvp && team === 1) {
        buttons.push(el("button", { onclick: () => openOpponentImport(draw) }, "从抓包导入对手"));
        buttons.push(el("button", { onclick: () => { location.hash = "#/arena"; } }, "从排行榜导入"));
      }
      buttons.push(el("button", { onclick: () => openAffix(team, draw) }, "加成设置"));
      const errors = lineupErrors(side, scene.lineup, { team, pvp, carryKindOf });
      errors.push(...carryWarnings(side, carryKindOf));
      const quotas = [];
      for (const entry of side.formation.ps || []) {
        const info = await unitQuota(team, entry, side, st.scene);
        if (info.quota && info.quota.used !== null) {
          quotas.push((entry.p + 1) + " 号格 " + info.quota.used + "/" + info.quota.limit
            + (info.quota.over ? "（超限）" : ""));
        }
      }
      const speed = await teamSpeed(team, side, st.scene);
      const elementOverrides = elementOverridesOf(side, selfSkillIds, elementSkills, selfSkills);
      const highlights = gridHighlights(side, selfSkillIds);
      return el("div", { class: "sim-card" },
        el("h3", {}, team === 0 ? "左阵（我方）" : "右阵（敌方）"),
        renderGrid(team, side, {
          size: "small",
          names: Object.assign({}, names, (side.pvp && side.pvp.names) || {}),
          meta: metaIndex,
          elementOverrides,
          highlights,
        }),
        el("div", {}, "英雄技：", skillLabel((side.formation.sc.h || {}).i)),
        quotas.length ? el("div", { class: "muted" }, "星轮：" + quotas.join("；")
          + "（闪耀上限 3；装备数量不限，核心与连结基座始终计入面板）") : null,
        speedSummaryNode(speed),
        el("div", {}, "阵型加成：" + AFFIXES[side.affix || 0]
          + (side.pvp ? "　" + sourceLabel(side.pvp) : "")),
        errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
        el("div", { class: "controls" }, buttons));
    };
    const [leftCard, rightCard] = [await card(0), await card(1)];
    let saved = { left: [null, null, null, null, null], right: [null, null, null, null, null] };
    try { saved = await api.lineups(); } catch (e) { /* 读不到就显示空槽 */ }
    const slots = (key, team) => el("div", {}, (team ? "右阵" : "左阵") + "：",
      renderSlotChips(saved, team, draw, (err) => showError(msg, err)));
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
      el("div", { class: "sim-sides" }, leftCard,
        el("div", { class: "sim-mid" }, startBtn,
          reasons.length ? el("div", { class: "sim-reasons" },
            reasons.slice(0, 2).map((r) => el("div", { class: "muted" }, r)),
            reasons.length > 2 ? el("div", { class: "muted" }, "…另有 " + (reasons.length - 2) + " 条，详见按钮提示") : null)
            : null),
        rightCard),
      msg,
      el("h3", {}, "已保存阵容"), slots("left", 0), slots("right", 1),
      el("h3", {}, "历次运行"),
      runs.length ? el("table", {}, el("tr", {}, el("th", {}, "运行"), el("th", {}, "场景"), el("th", {}, "场数"), el("th", {}, "左胜 / 右胜")),
        runs.map((r) => el("tr", {}, el("td", {}, el("a", { href: "#/sim/result?run=" + encodeURIComponent(r.run) }, r.run.split("/").pop())),
          el("td", {}, r.scene || "—"), el("td", { class: "num" }, r.n), el("td", { class: "num" }, (r.wins || ["—", "—"]).join(" / "))))) :
        el("div", { class: "muted" }, "还没有运行过"));
  }
  await draw();

  // 新精灵检测/自动建模：首次拉一次状态，任务在跑就每 3 秒跟进度；切页面（hashchange）自动清理定时器。
  // 热重载生效后就地重画两张阵容卡（新精灵插件不必整页刷新）。
  mountModelBanner(modelSyncBar, {
    onReload: async () => {
      try {
        // 重拉一次图鉴（名字与元信息）：新精灵插件生效后，阵容卡与格子显示的就是新数据
        const fresh = await api.catalog();
        if (fresh && Array.isArray(fresh.pets)) {
          names = Object.fromEntries(fresh.pets.map((p) => [p.race_id, p.name]));
          metaIndex = buildIndex(fresh.pets);
        }
      } catch (err) { /* 拉不到就按旧图鉴重画，不影响现有布局 */ }
      draw().catch(() => {});
    },
  });
  // 头像补齐完成 → 清单重新加载 → 同一份 draw() 就地重绘（不刷新页面；格子尺寸写死，布局不跳）
  onPageManifestReload(c, () => { draw().catch(() => {}); });
  // 打开页面时自动查一次「有没有新精灵没有头像」：满足条件才起一次后台补齐（失败不弹错）
  let lastStatus = null;
  maybeStart({
    onTick: (job) => { banner(syncBar, Object.assign({}, lastStatus || {}, { job })); },
    onDone: (info) => {
      const current = info.status || Object.assign({}, lastStatus || {}, { job: info.job });
      lastStatus = current;
      const gap = current && current.gap ? current.gap : null;
      banner(syncBar, current, gap ? { done: gap } : {});
      // 完成后 8 秒淡出这一行（只清内容，不动页面布局）
      if (typeof setTimeout === "function") {
        setTimeout(() => { if (syncBar.isConnected !== false) fill(syncBar); }, 8000);
      }
    },
  }).catch(() => {});
}
