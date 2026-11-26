// 实时对手页（#/live）：打竞技场 / 排位时**只读**采集游戏下行的对手阵容消息，
// 实时显示对手阵容、逐只配置与可导入游戏的阵型代码。
// 采集由后端 LiveWatcher 做（`/api/live/*`）：本页只读接口、不点击游戏、不发上行包。
// 页面**不加载官方资源**（不调 catalog/buildIndex）：名称、技能名与逐只配置都由
// `/api/live/config` 按需返回，拿不到就退回只显示编号（与排行榜守阵页同一口径）。
// DOM 子节点一律走 util 的 el/fill（原生 append/replaceChildren 会把 null 插成文字）。
import { api } from "../api.js";
import { el, fill, fmt, shortName, showError } from "../util.js";
import { avatar } from "../assets.js";
import { AFFIXES } from "../sim/consts.js";
import { normalizeSide } from "../sim/side.js";
import { getState, setSide, setState } from "../sim/store.js";
import { HANDOFF_KEY, encodeHandoff, makeHandoff, modeForScene } from "../recommend/data.js";
import {
  autoKeyOf, boardCells, clockText, cmdLabel, codeRows, configLines, downloadName, equipmentRows, isRunning,
  liveSide, modeLabel, opponentRows, panelRows, phaseHint, phaseText, pollDelay, sceneFor, skillRows, stateLines,
  unknownText,
} from "./data.js";

// 轮询句柄与「离开页面就停」的监听都是模块级的：切页面后旧页面不许继续拉接口
let timer = null;
let watch = null;
// 「切回标签页立刻补一拍」的监听（同样模块级，离开页面要摘掉）
let visibility = null;

// 客户端快捷下拉框：[值, 显示文字]；空串 = 自动识别（后端同时找 Air 与 My 两套窗口标题）
const CLIENT_OPTIONS = [["", "自动识别（My/Air）"], ["Air奥奇传说", "Air奥奇传说"],
  ["My奥奇传说Pro", "My奥奇传说Pro"]];

function stopPolling() {
  if (timer) { clearTimeout(timer); timer = null; }
  if (watch) { window.removeEventListener("hashchange", watch); watch = null; }
  if (visibility && typeof document !== "undefined" && document.removeEventListener) {
    document.removeEventListener("visibilitychange", visibility);
  }
  visibility = null;
}

const message = (err) => (err && err.message ? err.message : err);

/**
 * 空状态指引：说明去游戏里做什么，以及本页只读。
 * 口径同 `data.js` 的 `phaseHint`：竞技场必须点「查看守阵」才有 `16_24_F`（不会主动下发），
 * 排位赛是匹配成功后的推送；并且只统计「开始监听之后」收到的消息。
 */
function emptyGuide(state) {
  return el("div", { class: "notice" },
    el("div", {}, "还没有收到对手阵容消息。"),
    el("div", {}, "竞技场：请在游戏里点开对手 / 挑战列表里的「查看守阵」，收到这条下行消息后才会出现"
      + "（竞技场不会主动下发对手阵容）。"),
    el("div", {}, "排位赛：匹配成功后由服务器推送，对手阵容会自动出现。"),
    el("div", { class: "muted" }, "只统计开始监听之后新收到的消息；点了没反应，请再点一次「查看守阵」或重新匹配。"),
    el("div", { class: "muted" }, phaseHint(state)),
    el("div", { class: "muted" }, "本页只读：不点击游戏、不发送上行包、不改任何游戏数据。"));
}

function warnBox(warnings, limit) {
  const list = (warnings || []).filter(Boolean);
  if (!list.length) return null;
  const shown = list.slice(0, limit || 5);
  return el("div", { class: "arena-warn" },
    shown.map((text) => el("div", {}, text)),
    list.length > shown.length
      ? el("div", { class: "muted" }, "…另有 " + (list.length - shown.length) + " 条警告") : null);
}

/** 九宫格：名字只显示本体名（后端按图鉴 groupRaceId 换算过），附属行照常显示。 */
function boardNode(detail) {
  const cells = boardCells(detail.formation, detail.names);
  return el("div", { class: "arena-board" },
    cells.map((cell) => el("div", {
      class: "arena-cell" + (cell.empty ? " empty" : ""),
      title: cell.empty ? "空格" : shortName(cell.name) + "（格 " + (cell.slot + 1) + "）",
    },
    el("span", { class: "slotno" }, String(cell.slot + 1)),
    cell.empty ? "—" : el("div", { class: "arena-unit" },
      avatar({ raceId: cell.race, name: cell.name, size: "small" }),
      el("div", { class: "arena-unit-name" },
        el("div", {}, shortName(cell.name)),
        cell.companion ? el("div", { class: "muted" }, "附属：" + shortName(cell.companion.name)) : null)))));
}

function miniTable(title, rows) {
  if (!rows || !rows.length) return null;
  return el("div", { class: "arena-mini" },
    el("div", { class: "muted" }, title),
    el("table", {}, rows.map(([label, value, hint]) => el("tr", {},
      el("th", {}, label), el("td", { title: hint || undefined }, value)))));
}

/** 一只精灵的折叠配置：面板 / 养成 / 技能 + 未知字段（没有就不显示）。 */
function configDetails(pet) {
  const unknown = unknownText(pet.unknown);
  return el("details", {},
    el("summary", {}, "配置"),
    miniTable("面板", panelRows(pet.panel)),
    miniTable("养成", equipmentRows(pet.equipment)),
    miniTable("技能", skillRows(pet.skills)),
    unknown.length ? el("div", { class: "muted" }, "未知字段：", unknown.map((line) => el("div", {}, line))) : null);
}

function petRows(pets, config) {
  const rows = [];
  for (const pet of pets) {
    const conf = config ? (config.pets || {})[String(pet.instance_id)] : null;
    const slot = String((pet.slot === null || pet.slot === undefined ? 0 : pet.slot) + 1);
    const name = shortName(pet.name || String(pet.race_id));
    if (!config) {
      rows.push(el("tr", {},
        el("td", { class: "num" }, slot),
        el("td", {}, name),
        el("td", { class: "num" }, fmt(pet.level)),
        el("td", { class: "num" }, fmt(pet.power)),
        el("td", {}, pet.contract ? "契约精灵" : (pet.companion_to !== null && pet.companion_to !== undefined ? "同格附属" : "主精灵"))));
      continue;
    }
    const role = conf ? conf.role : "未知";
    const jobs = conf ? ([conf.element_name, conf.jobs].filter(Boolean).join(" · ") || "未知") : "未知";
    const shown = (conf && conf.base_name ? conf.base_name : name)
      + (conf && conf.custom_name ? "（昵称 " + conf.custom_name + "）" : "");
    rows.push(el("tr", {},
      el("td", { class: "num" }, slot),
      el("td", {}, shown),
      el("td", {}, role + (conf && conf.carry_kind ? "·" + conf.carry_kind : "")),
      el("td", {}, jobs),
      el("td", { class: "num" }, fmt(pet.level)),
      el("td", { class: "num" }, fmt(pet.power))));
    rows.push(el("tr", { class: "arena-config-row" },
      el("td", { colspan: "6" },
        conf ? configDetails(conf) : el("div", { class: "muted" }, "接口没有返回该只的配置"))));
  }
  return rows;
}

/** 复制按钮：写剪贴板成功/失败都换成中文文字（失败不弹异常，让用户手动全选复制）。 */
function copyButton(text, label) {
  const btn = el("button", {}, label);
  btn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(String(text === null || text === undefined ? "" : text));
      btn.textContent = "已复制";
    } catch (err) {
      btn.textContent = "复制失败（浏览器不允许写剪贴板，请手动全选复制）";
    }
  });
  return btn;
}

export async function render(c, query) {
  stopPolling();
  const params = query || new URLSearchParams();

  c.append(el("h2", {}, "实时对手　", el("a", { href: "#/" }, "← 返回查看器"),
    el("span", { class: "muted" }, "　只读：只看游戏下行的对手阵容消息，不点击、不发送上行包"),
    "　", el("a", { href: "#/pvp-export", title: "把这局的战报与守阵同步到 PVP 基准库" },
      "PVP 基准导出 →")));

  const titleInput = el("input", { type: "text", size: "24",
    placeholder: "窗口标题（可留空，自动识别 Air/My 奥奇）" });
  // 快捷下拉框：只负责把值写进 titleInput（真正发出去的仍是 titleInput.value.trim()）
  const clientSelect = el("select", { title: "客户端：选 Air奥奇传说 / My奥奇传说Pro，或留空自动识别" },
    CLIENT_OPTIONS.map(([value, label]) => el("option", { value }, label)));
  clientSelect.addEventListener("change", () => { titleInput.value = clientSelect.value; });
  const startBtn = el("button", { class: "primary" }, "开始监听");
  const stopBtn = el("button", {}, "停止监听");
  const phaseChip = el("span", { class: "chip" }, "读取中…");
  const hintBox = el("div", { class: "muted" });
  const statsBox = el("div", {});
  const notesBox = el("div", {});
  const errorBox = el("div", {});
  const listBox = el("div", { class: "arena-list" });
  const detailBox = el("div", { class: "arena-detail" });

  c.append(
    el("div", { class: "live-status" },
      el("div", { class: "controls" }, phaseChip, startBtn, stopBtn, clientSelect, titleInput),
      hintBox, statsBox, notesBox, errorBox),
    el("div", { class: "arena-body" },
      el("div", {}, el("h3", {}, "对手"), listBox),
      detailBox));

  let state = null;
  let busy = false;                     // 上一拍还没回来：跳过这一拍，别叠请求
  let selectedKey = "";                 // 用户手动选中的那条（空 = 跟着最新走）
  let pendingKey = String(params.get("key") || "");
  let detailPayload = null;
  let detailSeq = 0;                    // 详情是异步返回的：切人后丢弃旧响应
  let conf = { key: "", status: "idle", data: null, error: "" };

  // ---------------------------------------------------------------- 状态卡
  const drawStatus = (st) => {
    const running = isRunning(st);
    phaseChip.textContent = phaseText(st && st.phase);
    phaseChip.className = "chip" + (running ? " active" : "");
    startBtn.disabled = running || Boolean(st && st.phase === "unsupported");
    stopBtn.disabled = !running;
    titleInput.disabled = running;             // 监听开始后标题只在「开始监听」时生效
    clientSelect.disabled = running;           // 快捷下拉框与标题输入框一起锁
    fill(hintBox, phaseHint(st));
    fill(statsBox, el("table", {}, stateLines(st).map((line) => el("tr", {},
      el("th", {}, line.label), el("td", { title: line.title || undefined }, line.value)))));
    fill(notesBox, (st && Array.isArray(st.notes) ? st.notes : []).filter(Boolean)
      .map((text) => el("div", { class: "muted" }, text)));
    if (st && st.error) fill(errorBox, el("div", { class: "error" }, "采集出错：" + st.error));
    else fill(errorBox);
  };

  // ---------------------------------------------------------------- 对手列表
  const drawList = () => {
    const rows = opponentRows(state);
    if (!rows.length) {
      fill(listBox, emptyGuide(state));
      return null;
    }
    fill(listBox,
      el("div", { class: "muted" }, "共 " + rows.length + " 条（新到在前），点一行看阵容"),
      el("div", { class: "scroll" }, el("table", {},
        el("tr", {}, el("th", {}, "时间"), el("th", {}, "玩家"), el("th", { class: "num" }, "UID"),
          el("th", {}, "场景"), el("th", {}, "命令"), el("th", { class: "num" }, "战力")),
        rows.map((row) => el("tr", {
          class: row.key === selectedKey ? "arena-active" : "",
          title: cmdLabel(row.cmd) + "（" + (row.cmd || "无命令号") + "）：点这一行看对手阵容",
          onclick: () => select(row),
        },
        el("td", {}, row.time_text),
        el("td", {}, row.name || "—"),
        el("td", { class: "num" }, row.uid === null ? "—" : String(row.uid)),
        el("td", {}, row.mode_text),
        el("td", { title: row.cmd || undefined }, row.cmd_text),
        el("td", { class: "num" }, fmt(row.power)))))));
    // 新快照到达且当前没有选中（或选中的那条已不在列表里）才自动选最新的；
    // 用户手动点过一行后就不再打断他（`#/live?key=…` 可以直选某一条）
    let target = null;
    if (pendingKey) {
      target = rows.find((row) => row.key === pendingKey) || null;
      pendingKey = "";
    }
    if (!target) {
      const autoKey = autoKeyOf(rows, selectedKey);
      if (autoKey) target = rows.find((row) => row.key === autoKey) || null;
    }
    return target ? select(target) : null;
  };

  // ---------------------------------------------------------------- 详情（点选或自动选中）
  async function select(row) {
    if (!row || !row.key) return;
    selectedKey = row.key;
    conf = { key: row.key, status: "idle", data: null, error: "" };
    detailPayload = null;
    const token = ++detailSeq;
    fill(detailBox, el("div", { class: "muted" }, "正在读取 " + (row.name || row.key) + " 的阵容…"));
    drawList();                                   // 高亮跟着走（selectedKey 已设置，不会递归自动选）
    let payload = null;
    try {
      payload = await api.liveDetail(row.key);
    } catch (err) {
      if (token !== detailSeq) return;
      fill(detailBox);
      showError(detailBox, err);
      return;
    }
    if (token !== detailSeq) return;
    detailPayload = payload;
    drawDetail();
  }

  /** 懒加载官方配置：只在用户点「加载官方配置」时请求，503/失败给中文提示并保留编号显示。 */
  async function loadConfig(key) {
    if (!key || conf.status === "loading") return;
    conf = { key, status: "loading", data: null, error: "" };
    drawDetail();
    let data = null;
    let error = "";
    try {
      data = await api.liveConfig(key);
    } catch (err) {
      error = message(err);
    }
    if (conf.key !== key || selectedKey !== key) return;      // 期间切到别的对手：丢掉这次结果
    conf = { key, status: error ? "error" : "ok", data, error };
    drawDetail();
  }

  function drawDetail() {
    const payload = detailPayload;
    const detail = (payload && payload.detail) || null;
    const snap = (payload && payload.snapshot) || null;
    const msg = (payload && payload.message) || null;
    if (!detail) {
      fill(detailBox, el("div", { class: "muted" },
        "接口没有返回这只对手的阵容（可以再点一次列表里的那一行）。"));
      return;
    }
    const pets = detail.pets || [];
    const config = conf.data;
    const lines = configLines(detail.extra, config, AFFIXES);
    const configUnknown = config ? unknownText(config.unknown) : [];
    const key = selectedKey;

    const loadBtn = el("button", {}, conf.status === "loading" ? "加载官方配置（加载中…）" : "加载官方配置");
    loadBtn.disabled = conf.status === "loading";
    loadBtn.addEventListener("click", () => loadConfig(key));

    const codes = codeRows(detail, config);
    const codeBlock = codes.length
      ? el("div", { class: "scroll" }, el("table", {}, codes.map((row) => el("tr", {},
        el("th", {}, row.label),
        el("td", {},
          el("code", { class: "live-code" }, row.code),
          row.note ? el("div", { class: "muted" }, row.note) : null,
          copyButton(row.code, "复制" + (row.label.indexOf("本体") >= 0 ? "本体代码" : "阵型代码")))))))
      : el("div", { class: "muted" }, "这条消息里没有阵型代码。");

    // 载入模拟：右阵 + 场景（排位赛/竞技场）+ 防御之力一次带过去。防御之力已由 liveSide 补进
    // pvp.message.defense_buff（/api/live/detail 的 message 不带 16_6_2 顶层 bi），后端
    // opponent_from_message → pvp_input 会原样接住；左阵（我方阵型代码）仍须用户自己导入。
    const scene = sceneFor(snap && snap.mode, getState().scene);
    const simBtn = el("button", { title: scene
      ? "把这只对手设为试用模拟器右阵，并自动选好场景「" + scene + "」与排位防御之力"
      : "把这只对手设为试用模拟器右阵（敌方）" }, "载入试用模拟器敌方");
    simBtn.addEventListener("click", () => {
      // 先规范化再写右阵：normalizeSide 会原样保留 pvp（含 message/names/label）
      const loaded = normalizeSide(liveSide(detail, msg));
      // 有场景时**一次**写入场景 + 右阵（先跳转再设场景会让模拟首页按旧场景校验）；
      // 没有场景（其他命令）时只写右阵，保持旧行为。
      if (scene) setState({ scene, right: loaded });
      else setSide(1, normalizeSide(liveSide(detail, msg)));
      location.hash = "#/sim";
    });
    // 一键推荐攻阵（Phase 4）：把当前实时守阵、推断的模式与场景、排位防御之力 bi 一起
    // 交给 #/recommend（守阵通过 sessionStorage 传递，URL 只带 mode/bi，避免把长 JSON 塞进 hash）。
    const recommendBtn = el("button", {
      title: "把当前实时守阵、推断的模式与排位防御之力带到「推荐攻阵」页",
    }, "一键推荐攻阵");
    recommendBtn.addEventListener("click", () => {
      const bi = detail.extra && detail.extra.defense_buff !== undefined
        && detail.extra.defense_buff !== null ? Number(detail.extra.defense_buff) : null;
      const inferredScene = scene || sceneFor(snap && snap.mode, getState().scene) || "";
      const mode = modeForScene(inferredScene) || (snap && snap.mode === "paiwei"
        ? "ranked" : "arena_classic");
      const message = Object.assign({}, msg || {});
      if (bi && message.defense_buff === undefined && message.bi === undefined) {
        message.defense_buff = bi;
      }
      const handoff = makeHandoff({
        source: "live", mode, scene: inferredScene || "经典竞技场", bi,
        name: detail.name || (snap && snap.name) || "", uid: detail.uid,
        formation: detail.formation || { ps: [], sc: {} },
        names: detail.names || {}, opponent: message,
      });
      try { window.sessionStorage.setItem(HANDOFF_KEY, encodeHandoff(handoff)); }
      catch (err) { /* 存不了也只影响交接参数，页面仍可手动选守阵 */ }
      location.hash = "#/recommend?mode=" + encodeURIComponent(mode)
        + (bi ? "&bi=" + encodeURIComponent(String(bi)) : "");
    });
    const leftPvp = getState().left.pvp;
    const leftHint = leftPvp && leftPvp.code
      ? null
      : el("div", { class: "muted" }, "左阵（我方）还需要导入阵型代码；载入后「开始战斗」才能在模拟器里直接运行。");
    // 下载原始详情（含上行消息原文），方便离线分析；Blob 不可用时给中文提示
    const payloadText = JSON.stringify({ snapshot: snap, detail, message: msg }, null, 1);
    let downloadNode = el("span", { class: "muted" }, "这个浏览器不支持 Blob 下载，请手动复制详情");
    try {
      const blob = new Blob([payloadText], { type: "application/json" });
      downloadNode = el("a", { href: URL.createObjectURL(blob), download: downloadName(snap || detail) },
        "下载对手 JSON");
    } catch (err) {
      downloadNode = el("span", { class: "muted" }, "这个浏览器不支持 Blob 下载，请手动复制详情");
    }

    // 布阵信息：官方资源回来前只显示技能号（悬停有说明）
    const skillTable = lines.length
      ? el("table", {}, lines.map((line) => el("tr", {},
        el("th", {}, line.label), el("td", { title: line.title || undefined }, line.value))))
      : el("div", { class: "muted" }, "没有额外技能/加成信息");
    const confHint = conf.status === "error"
      ? el("div", { class: "muted" }, "官方资源不可用（" + conf.error + "），只显示编号")
      : (config ? el("div", { class: "muted" }, "名称来自官方资源；悬停看说明。")
        : el("div", { class: "muted" }, "技能中只显示技能号；点「加载官方配置」看名称与逐只配置。"));

    fill(detailBox,
      el("h3", {}, (detail.name || (snap && snap.name) || "—"), "　",
        el("span", { class: "muted" }, "UID " + (detail.uid === null || detail.uid === undefined ? "—" : detail.uid)
          + " · 战力 " + fmt(detail.power) + " · 速度 " + fmt(detail.speed))),
      el("div", { class: "muted" }, "命令：" + cmdLabel(snap && snap.cmd)
        + "（" + (snap && snap.cmd ? snap.cmd : "无命令号") + "）· 场景：" + modeLabel(snap && snap.mode)
        + " · 收到 " + clockText(snap && snap.found_at)),
      el("div", { class: "arena-detail-body" },
        el("div", {}, boardNode(detail)),
        el("div", {},
          el("h4", {}, "布阵信息"),
          skillTable, confHint,
          configUnknown.length
            ? el("div", { class: "muted" }, "未知：", configUnknown.map((line) => el("div", {}, line))) : null,
          el("div", { class: "controls" }, loadBtn))),
      el("h4", {}, "阵型代码"),
      codeBlock,
      el("h4", {}, "精灵（" + pets.length + " 只）"),
      el("div", { class: "scroll" }, el("table", {},
        config
          ? el("tr", {}, el("th", {}, "格号"), el("th", {}, "名称"), el("th", {}, "身份"),
            el("th", {}, "属性/职业"), el("th", { class: "num" }, "等级"), el("th", { class: "num" }, "战力"))
          : el("tr", {}, el("th", {}, "格号"), el("th", {}, "名称"), el("th", { class: "num" }, "等级"),
            el("th", { class: "num" }, "战力"), el("th", {}, "身份")),
        petRows(pets, config))),
      warnBox([].concat(detail.warnings || [], config ? config.warnings || [] : [])),
      el("div", { class: "controls" }, simBtn, recommendBtn, downloadNode),
      leftHint,
      el("div", { class: "muted" }, "游戏导入时按本体匹配你的背包精灵；没有的精灵会空着。"
        + "实时对手只作敌方阵容来源，不是伤害公式依据。"));
  }

  // ---------------------------------------------------------------- 状态拉取与轮询
  async function applyState(st) {
    if (!st) return null;
    state = st;
    drawStatus(st);
    const pending = drawList();
    if (pending) await pending;         // 自动选中：等详情画完再返回，页面渲染完就是完整的
    return st;
  }

  async function refresh() {
    if (busy) return state;             // 上一拍还没回来就跳过这一拍
    busy = true;
    try {
      const st = await api.liveState();
      return await applyState(st);
    } catch (err) {
      fill(errorBox, el("div", { class: "error" }, "读取监听状态失败：" + message(err)));
      return state;
    } finally {
      busy = false;
    }
  }

  async function poll() {
    timer = null;
    const st = await refresh();
    scheduleNext(st);
  }

  function scheduleNext(st) {
    if (!watch) return;                 // 已经离开页面：不再排下一拍
    if (timer) { clearTimeout(timer); timer = null; }
    timer = setTimeout(poll, pollDelay(st));
  }

  // ---------------------------------------------------------------- 开始 / 停止监听
  startBtn.addEventListener("click", async () => {
    startBtn.disabled = true;
    stopBtn.disabled = true;
    fill(errorBox);
    const title = String(titleInput.value === undefined || titleInput.value === null ? "" : titleInput.value).trim();
    try {
      const st = await api.liveStart(title ? { title } : {});
      await applyState(st);
      scheduleNext(st);
    } catch (err) {
      fill(errorBox, el("div", { class: "error" }, "开始监听失败：" + message(err)));
      startBtn.disabled = false;
      stopBtn.disabled = false;
    }
  });

  stopBtn.addEventListener("click", async () => {
    stopBtn.disabled = true;
    startBtn.disabled = true;
    fill(errorBox);
    try {
      const st = await api.liveStop({});
      await applyState(st);
      scheduleNext(st);
    } catch (err) {
      fill(errorBox, el("div", { class: "error" }, "停止监听失败：" + message(err)));
      startBtn.disabled = false;
      stopBtn.disabled = false;
    }
  });

  // 先挂「离开页面就停」：首次 refresh 还没回来就切走时，定时器不会再被起起来
  watch = () => stopPolling();
  window.addEventListener("hashchange", watch);

  // 从游戏 Alt+Tab 切回浏览器时立刻补一拍：后台标签页的 setTimeout 会被浏览器压到
  // 约 1 分钟一拍，只等下一拍会一直看到旧快照（只影响观感，不影响后端采集）。
  // 无 DOM 环境（Node 自检）没有 addEventListener，这段整体跳过。
  if (typeof document !== "undefined" && document.addEventListener) {
    visibility = () => {
      if (document.hidden || !watch) return;
      if (timer) { clearTimeout(timer); timer = null; }   // 取消挂起的那一拍，避免双链
      poll();
    };
    document.addEventListener("visibilitychange", visibility);
  }
  const first = await refresh();
  if (!watch) return;                   // 首次 refresh 期间已经离开页面
  scheduleNext(first);
}
