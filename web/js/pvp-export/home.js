// PVP 基准导出页（#/pvp-export）：四块功能区（实时采集 / 导入与目录监听 / 统计与同步 / 记录表格与补录）。
// 后端接口见 tools/web_pvp_export.py；本页只读接口、不加载官方资源（名称都来自后端返回的字段）。
// DOM 子节点一律走 util 的 el/fill（原生 append/replaceChildren 会把 null 插成文字）；
// 所有动态文本（玩家名、报错、日志、路径、战报单位名）只经 el 的子节点或 textContent 写入，绝不拼 innerHTML。
import { api } from "../api.js";
import { el, fill, showError } from "../util.js";
import {
  FALLBACK_NOTICES, READY_FILTERS, SCENE_FILTERS, SCENE_OPTIONS, SCENE_PATCH_OPTIONS,
  WINNER_PATCH_OPTIONS, actionRows, activityText, attackerRows, battleSummaryRows,
  captureCandidateText, defenderRows, eventLines, formatTime, importRequest, importSummaryText,
  liveRequest, liveStateRows, missingBadges, patchRequest, pollDelay, recordRows, recordsQuery,
  sceneLabel, statsRows, syncRequest, syncSummaryText, unitRows, viewerLiveHint, watchRequest,
  watchStateRows,
} from "./data.js";

// 轮询句柄与「离开页面就停」的监听都是模块级的：切页面后旧页面不许继续拉接口
let timer = null;
let watch = null;

const message = (err) => (err && err.message ? err.message : err);

function card(title, ...children) {
  return el("div", { class: "data-card" }, el("h3", {}, title), ...children);
}

function field(label, input, extra) {
  return el("label", { class: "pvp-field" + (extra ? " " + extra : "") },
    el("span", {}, label), input);
}

function check(label, input, title) {
  return el("label", { class: "pvp-check", title: title || undefined }, input, el("span", {}, label));
}

function statusTable(rows) {
  return el("table", {}, rows.map((line) => el("tr", {},
    el("th", {}, line.label), el("td", {}, line.value))));
}

function miniTable(rows) {
  if (!rows || !rows.length) return null;
  return el("table", {}, rows.map((row) => el("tr", {},
    el("th", {}, row.label), el("td", {}, row.value))));
}

function logNode(lines) {
  const box = el("div", { class: "pvp-log" });
  fill(box, lines.length
    ? lines.map((line) => el("div", {}, line))
    : el("div", { class: "muted" }, "（还没有事件）"));
  return box;
}

function dataTable(headers, rows, empty) {
  if (!rows.length) return el("div", { class: "muted" }, empty || "没有数据");
  return el("div", { class: "scroll" }, el("table", {},
    el("tr", {}, headers.map((text) => el("th", {}, text))), rows));
}

export async function render(c, query) {
  stopPolling();
  const params = query || new URLSearchParams();
  let pendingKey = String(params.get("key") || "");

  c.append(el("h2", {}, "PVP 基准导出　",
    el("a", { href: "#/" }, "← 返回查看器"),
    el("span", { class: "muted" }, "　只读内存扫描 · 战报只存本机 data/pvp_benchmarks/")));

  const noticeBox = el("div", { class: "notice" });
  fill(noticeBox, FALLBACK_NOTICES.map((text) => el("div", {}, text)));
  const topStatus = el("div", { class: "pvp-hint" }, "正在读取基准库...");
  const topError = el("div", {});
  c.append(noticeBox, el("div", { class: "controls" }, topStatus), topError);

  let lastStatus = null;
  let selectedKey = "";
  let detailPayload = null;
  let listPayload = null;
  let busyStatus = false;
  let busyList = false;

  // ================================================================ 区 A：实时只读采集
  const liveTitle = el("input", { type: "text", size: "18", value: "Air奥奇传说" });
  const livePid = el("input", { type: "text", size: "8", placeholder: "可选 PID" });
  const livePoll = el("input", { type: "number", min: "0.2", max: "60", step: "0.2", value: "1.0", size: "5" });
  const liveScene = el("select", {}, SCENE_OPTIONS.map(([value, label]) => el("option", { value }, label)));
  const liveCode = el("input", { type: "text", size: "26", placeholder: "可选：AQ…LEGEND 我方进攻阵型码" });
  const liveAutoSync = el("input", { type: "checkbox" });
  const liveFallback = el("input", { type: "checkbox", checked: true });
  const liveNoWarmup = el("input", { type: "checkbox" });
  const liveChip = el("span", { class: "chip" }, "未运行");
  const liveStartBtn = el("button", { class: "primary" }, "启动实时采集");
  const liveStopBtn = el("button", {}, "停止采集");
  const liveMsg = el("div", {});
  const liveTableBox = el("div", {});
  const liveLogBox = el("div", {});

  c.append(card("A · 实时只读采集（live）",
    el("div", { class: "pvp-hint" }, "打竞技场/排位时被动读游戏内存里的下行帧，自动配对守阵并落盘；"
      + "只读 PROCESS_VM_READ，不点游戏、不发上行包。"),
    el("div", { class: "pvp-grid" },
      field("窗口标题", liveTitle),
      field("进程 PID", livePid),
      field("轮询秒", livePoll),
      field("默认场景", liveScene),
      field("我方阵型码", liveCode, "pvp-field-wide")),
    el("div", { class: "pvp-inline" },
      liveChip, liveStartBtn, liveStopBtn,
      check("就绪自动同步校准集", liveAutoSync, "记录校准就绪时立刻写进校准集（默认关，建议先手动预演）"),
      check("capture/ 守阵兜底", liveFallback, "用 capture/ 里已抓到的守阵补配对（默认开）"),
      check("跳过预热", liveNoWarmup, "不把内存里已有的旧帧登记为见过（调试用）")),
    liveMsg, liveTableBox, el("div", { class: "pvp-hint" }, "最近事件（新的在上，运行中每 2 秒刷新）："), liveLogBox));

  // ================================================================ 区 B：导入 + 目录监听
  const fileInput = el("input", { type: "file", multiple: true,
    accept: ".json,.aoqireplay,.pcapng,.pcap", title: "支持一次多选；也支持 Air 面板导出的 .aoqireplay" });
  const localPath = el("input", { type: "text", size: "40", placeholder: "或填本机路径（.json / .aoqireplay / .pcapng）" });
  const importScene = el("select", {}, SCENE_OPTIONS.map(([value, label]) => el("option", { value }, label)));
  const importCode = el("input", { type: "text", size: "24", placeholder: "可选：AQ…LEGEND" });
  const importFallback = el("input", { type: "checkbox", checked: true });
  const importSync = el("input", { type: "checkbox" });
  const importBtn = el("button", { class: "primary" }, "导入到基准库");
  const importMsg = el("div", {});
  const importResultBox = el("div", {});

  const watchDir = el("input", { type: "text", size: "40", placeholder: "例如 C:\\Users\\你\\Downloads 或 bench-inbox" });
  const watchPoll = el("input", { type: "number", min: "0.5", max: "300", step: "0.5", value: "2.0", size: "5" });
  const watchScene = el("select", {}, SCENE_OPTIONS.map(([value, label]) => el("option", { value }, label)));
  const watchCode = el("input", { type: "text", size: "24", placeholder: "可选：AQ…LEGEND" });
  const watchAutoSync = el("input", { type: "checkbox" });
  const watchFallback = el("input", { type: "checkbox", checked: true });
  const watchChip = el("span", { class: "chip" }, "未运行");
  const watchStartBtn = el("button", { class: "primary" }, "启动目录监听");
  const watchStopBtn = el("button", {}, "停止监听");
  const watchMsg = el("div", {});
  const watchTableBox = el("div", {});
  const watchLogBox = el("div", {});

  c.append(el("div", { class: "data-cards" },
    card("B1 · 手动导入（import）",
      el("div", { class: "pvp-hint" }, "支持 Air 面板「战斗记录 → 导出选中」的 .json / .aoqireplay、"
        + "原始下行消息 JSON、.pcapng 抓包（端口 8000/8001 都解析）、已解析的 battle-inspection.json。"),
      el("div", { class: "pvp-grid" }, field("选择文件", fileInput, "pvp-field-wide")),
      el("div", { class: "pvp-grid" }, field("本地路径", localPath, "pvp-field-wide")),
      el("div", { class: "pvp-grid" },
        field("场景", importScene), field("我方阵型码", importCode)),
      el("div", { class: "pvp-inline" },
        importBtn,
        check("capture/ 守阵兜底", importFallback),
        check("就绪自动同步校准集", importSync)),
      importMsg, importResultBox),
    card("B2 · 目录监听（watch-dir）",
      el("div", { class: "pvp-hint" }, "盯住 Air 的导出目录：面板一点「导出」，新文件就自动入库并配对守阵。"),
      el("div", { class: "pvp-grid" }, field("导出目录", watchDir, "pvp-field-wide")),
      el("div", { class: "pvp-grid" },
        field("轮询秒", watchPoll), field("默认场景", watchScene), field("我方阵型码", watchCode)),
      el("div", { class: "pvp-inline" },
        watchChip, watchStartBtn, watchStopBtn,
        check("就绪自动同步校准集", watchAutoSync),
        check("capture/ 守阵兜底", watchFallback)),
      watchMsg, watchTableBox,
      el("div", { class: "pvp-hint" }, "最近事件（新的在上）："), watchLogBox)));

  // ================================================================ 区 C：统计 + 同步校准集
  const statsBox = el("div", {});
  const syncScene = el("select", {}, [["all", "全部场景"]]
    .concat(SCENE_OPTIONS.filter(([value]) => value !== "auto"))
    .map(([value, label]) => el("option", { value }, label)));
  const syncPreviewBtn = el("button", { class: "primary" }, "预演同步（Dry-Run）");
  const syncRealBtn = el("button", {}, "正式同步到校准集");
  const syncConfirm = el("input", { type: "checkbox" });
  const syncMsg = el("div", {});
  const syncResultBox = el("div", {});

  c.append(card("C · 基准库总览与一键同步校准集",
    statsBox,
    el("div", { class: "pvp-grid" }, field("只同步该场景", syncScene)),
    el("div", { class: "pvp-inline" },
      syncPreviewBtn, syncRealBtn,
      check("我已确认要写入校准集目录", syncConfirm,
        "正式同步会写 data/pvp_calibration/samples/<指纹>.json；不确定时先预演")),
    el("div", { class: "pvp-hint", id: "pvp-sync-target" }, "落盘目录：（状态回来后显示）"),
    syncMsg, syncResultBox));

  // ================================================================ 区 D：记录表格 + 补录
  const filterScene = el("select", {}, SCENE_FILTERS.map(([value, label]) => el("option", { value }, label)));
  const filterReady = el("select", {}, READY_FILTERS.map(([value, label]) => el("option", { value }, label)));
  const filterQ = el("input", { type: "search", size: "26", placeholder: "record_key / battle_id / 对手名 / 玩家名" });
  const refreshBtn = el("button", {}, "刷新列表");
  const listInfo = el("div", { class: "pvp-hint" });
  const tableBox = el("div", {});
  const detailBox = el("div", { class: "pvp-detail" });
  // 补录反馈放在 detailBox 外面：保存后会整块重画详情，放在里面会被一起换掉
  const detailMsg = el("div", {});
  fill(detailBox, el("div", { class: "muted" }, "点表格里的「详情/补录」查看战报概览并人工补录。"));

  c.append(card("D · 已导出战报与人工补录",
    el("div", { class: "pvp-grid" },
      field("场景", filterScene), field("就绪状态", filterReady),
      field("关键词", filterQ, "pvp-field-wide")),
    el("div", { class: "pvp-inline" }, refreshBtn),
    listInfo, tableBox, detailBox, detailMsg));

  // ================================================================ 状态绘制
  function applyStatus(status) {
    if (!status) return;
    lastStatus = status;
    const notices = Array.isArray(status.notices) && status.notices.length
      ? status.notices : FALLBACK_NOTICES;
    const hint = viewerLiveHint(status);
    fill(noticeBox, notices.map((text) => el("div", {}, String(text))),
      hint ? el("div", { class: "pvp-hint" }, hint) : null);
    fill(topStatus, activityText(status));
    const live = status.live || {};
    liveChip.textContent = live.running ? "采集中" : "未运行";
    liveChip.className = "chip" + (live.running ? " active" : "");
    fill(liveTableBox, statusTable(liveStateRows(live)));
    fill(liveLogBox, logNode(eventLines(live, 20)));
    const watchSt = status.watch || {};
    watchChip.textContent = watchSt.running ? "监听中" : "未运行";
    watchChip.className = "chip" + (watchSt.running ? " active" : "");
    fill(watchTableBox, statusTable(watchStateRows(watchSt)));
    fill(watchLogBox, logNode(eventLines(watchSt, 20)));
    // 按钮禁用态跟着状态走（不要在请求里永久禁用）
    liveStartBtn.disabled = Boolean(live.running);
    liveStopBtn.disabled = !live.running;
    liveTitle.disabled = Boolean(live.running);
    livePid.disabled = Boolean(live.running);
    livePoll.disabled = Boolean(live.running);
    liveScene.disabled = Boolean(live.running);
    liveCode.disabled = Boolean(live.running);
    liveAutoSync.disabled = Boolean(live.running);
    liveFallback.disabled = Boolean(live.running);
    liveNoWarmup.disabled = Boolean(live.running);
    watchStartBtn.disabled = Boolean(watchSt.running);
    watchStopBtn.disabled = !watchSt.running;
    watchDir.disabled = Boolean(watchSt.running);
    watchPoll.disabled = Boolean(watchSt.running);
    // 统计卡
    const summary = status.summary || {};
    const blocks = statsRows(summary).map((row) => el("div", { class: "pvp-stat" },
      el("b", {}, String(row.value)), el("span", {}, row.label)));
    const badges = missingBadges(summary).map((item) => el("span", { class: "chip" },
      "缺" + item.label + " " + item.count));
    fill(statsBox,
      el("div", { class: "pvp-stat-grid" }, blocks),
      el("div", { class: "chips" }, badges.length ? badges
        : el("span", { class: "pvp-ready" }, "没有缺失字段（全部就绪）")),
      (summary.warnings || []).length
        ? el("div", { class: "arena-warn" }, summary.warnings.map((text) => el("div", {}, text)))
        : null,
      el("div", { class: "pvp-hint" }, "基准目录：" + status.benchmark_dir
        + "；索引：" + (summary.index_present ? "有" : "无") + (summary.index_stale ? "（与 battles/ 不一致，下次导入会重建）" : "")));
    const target = document.getElementById ? document.getElementById("pvp-sync-target") : null;
    if (target) target.textContent = "落盘目录：" + status.calibration_dir + "（预演不写任何文件）";
    syncRealBtn.disabled = !syncConfirm.checked || !(summary.calibration_ready > 0);
    syncRealBtn.title = summary.calibration_ready > 0
      ? "会把 " + summary.calibration_ready + " 条就绪记录写进校准集"
      : "没有就绪记录：先补录守阵/阵型码/场景";
  }

  // ================================================================ 记录表格
  function drawRecords(payload) {
    listPayload = payload;
    const rows = recordRows(payload);
    const total = payload ? payload.total : 0;
    fill(listInfo, "匹配 " + total + " 条，显示 " + rows.length + " 条，按捕获时间倒序"
      + (total > rows.length ? "（只显示前 200 条，可加关键词缩小范围）" : ""));
    if (!rows.length) {
      fill(tableBox, el("div", { class: "muted" },
        "没有匹配的战报：先在上面导入文件、启动实时采集或目录监听。"));
      return;
    }
    fill(tableBox, el("div", { class: "scroll" }, el("table", {},
      el("tr", {}, ["记录键", "捕获时间", "场景（来源）", "对手", "胜负", "守阵配对", "阵型码", "就绪状态", "操作"]
        .map((text) => el("th", {}, text))),
      rows.map((row) => el("tr", { class: selectedKey === row.key ? "pvp-active" : "" },
        el("td", {},
          el("div", {}, row.key),
          el("div", { class: "muted" }, "battle " + row.battleId)),
        el("td", {}, row.createdAt),
        el("td", {},
          el("div", {}, row.sceneText),
          el("div", { class: "muted" }, row.sceneSource + " · " + row.sourceText)),
        el("td", {}, row.opponent || "—"),
        el("td", {}, row.winner),
        el("td", {}, row.defenderText),
        el("td", {}, row.codeText.length > 20 ? row.codeText.slice(0, 20) + "…" : row.codeText),
        el("td", {},
          el("span", { class: row.ready ? "pvp-ready" : "pvp-blocked" }, row.readyText),
          row.missingText ? el("div", { class: "muted" }, row.missingText) : null),
        el("td", {}, el("div", { class: "pvp-actions" },
          el("button", { onclick: () => openDetail(row.key) }, "详情/补录"))))))));
  }

  // ================================================================ 详情 / 补录
  async function openDetail(key) {
    if (!key) return;
    selectedKey = key;
    if (listPayload) drawRecords(listPayload);
    fill(detailMsg);
    fill(detailBox, el("div", { class: "muted" }, "正在读取 " + key + " ..."));
    let payload = null;
    try {
      payload = await api.pvpRecord(key);
    } catch (err) {
      fill(detailBox);
      showError(detailBox, err);
      return;
    }
    if (selectedKey !== key) return;          // 期间切到别的记录：丢掉这次结果
    detailPayload = payload;
    drawDetail(payload);
  }

  function drawDetail(payload) {
    const record = payload.record || {};
    const summary = payload.battle_summary || {};
    const defender = payload.defender || null;
    const attacker = payload.attacker_summary || {};
    const key = payload.record_key;
    selectedKey = key;

    const infoTable = miniTable([
      { label: "记录键", value: key },
      { label: "battle_id", value: record.battle_id === null || record.battle_id === undefined ? "—" : String(record.battle_id) },
      { label: "场景", value: sceneLabel(record.scene) + "（" + (record.scene_source || "unknown") + "）" },
      { label: "胜负", value: (record.winner === 0 ? "我方胜" : record.winner === 1 ? "敌方胜" : "未判定") },
      { label: "来源", value: String((record.source_info || {}).kind || "未知")
        + "（命令 " + String((record.source_info || {}).command || "无") + "）" },
      { label: "协议实证", value: (record.source_info || {}).protocol_verified ? "已实证" : "待实机抓包复验" },
      { label: "捕获时间", value: formatTime(record.created_at) },
      { label: "更新时间", value: formatTime(record.updated_at) + "（第 " + (record.update_count || 0) + " 次更新）" },
      { label: "就绪", value: record.calibration_ready ? "就绪" : "待补：" + ((record.missing_fields || []).join("、") || "—") },
    ]);

    const units = unitRows(summary);
    const actions = actionRows(summary);
    const own = attackerRows(attacker);

    // —— 补录表单（每次重画都从当前记录取值，保存后整体重画） ——
    const sceneSelect = el("select", {}, SCENE_PATCH_OPTIONS.map(([value, label]) => el("option", { value }, label)));
    const codeInput = el("input", { type: "text", size: "30",
      value: record.attacker_formation_code || "",
      placeholder: "AQ…LEGEND（服务端会严格解码校验）" });
    const clearCode = el("input", { type: "checkbox" });
    const winnerSelect = el("select", {}, WINNER_PATCH_OPTIONS.map(([value, label]) => el("option", { value }, label)));
    const buffInput = el("input", { type: "number", min: "1", max: "9999", step: "1", size: "6",
      value: defender && defender.defense_buff ? String(defender.defense_buff) : "",
      placeholder: "排位防御之力" });
    const clearBuff = el("input", { type: "checkbox" });
    const notesInput = el("input", { type: "text", size: "36", placeholder: "可选：人工补录备注（会追加到 notes）" });
    const tagsInput = el("input", { type: "text", size: "24", placeholder: "可选：标签，用逗号分隔" });
    const saveBtn = el("button", { class: "primary" }, "保存补录");

    const capQ = el("input", { type: "search", size: "20", placeholder: "按玩家名或 UID 搜 capture/ 守阵" });
    const capSearchBtn = el("button", {}, "搜索守阵");
    const capSelect = el("select", {});
    const capLinkBtn = el("button", {}, "关联所选守阵");
    const capMsg = el("div", { class: "pvp-hint" });
    let capRows = [];

    capSearchBtn.addEventListener("click", async () => {
      capSearchBtn.disabled = true;
      fill(capMsg, "正在读取 capture/ ...");
      try {
        const result = await api.pvpCaptureDefenders({ q: capQ.value, limit: 30 });
        capRows = Array.isArray(result.items) ? result.items : [];
        fill(capSelect, capRows.length
          ? capRows.map((row, index) => el("option", { value: String(index) }, captureCandidateText(row)))
          : el("option", { value: "" }, "没有匹配的守阵"));
        fill(capMsg, "共 " + (result.total || 0) + " 条候选，显示 " + (result.shown || 0) + " 条"
          + (result.warnings && result.warnings.length ? "（含 " + result.warnings.length + " 条提示）" : ""));
      } catch (err) {
        fill(capMsg, el("div", { class: "error" }, "搜索失败：" + message(err)));
      } finally {
        capSearchBtn.disabled = false;
      }
    });

    capLinkBtn.addEventListener("click", async () => {
      const index = Number(capSelect.value);
      const row = capRows[index];
      if (!row) {
        fill(capMsg, el("div", { class: "error" }, "先搜索并选中一条守阵"));
        return;
      }
      capLinkBtn.disabled = true;
      try {
        const body = row.uid !== null && row.uid !== undefined
          ? { capture_defender_uid: row.uid } : { capture_defender_name: row.name };
        await api.pvpRecordPatch(key, body);
        await openDetail(key);
        await refreshList();
        fill(detailMsg, el("div", { class: "muted" },
          "已关联 capture 守阵：" + captureCandidateText(row)));
        await refreshStatus();
      } catch (err) {
        fill(capMsg, el("div", { class: "error" }, "关联失败：" + message(err)));
      } finally {
        capLinkBtn.disabled = false;
      }
    });

    saveBtn.addEventListener("click", async () => {
      const built = patchRequest({
        scene: sceneSelect.value,
        code: codeInput.value,
        clearCode: clearCode.checked,
        actualWinner: winnerSelect.value,
        defenseBuff: buffInput.value,
        clearBuff: clearBuff.checked,
        notes: notesInput.value,
        tags: tagsInput.value,
      });
      if (built.error) {
        fill(detailMsg, el("div", { class: "error" }, built.error));
        return;
      }
      saveBtn.disabled = true;
      fill(detailMsg, el("div", { class: "muted" }, "保存中..."));
      try {
        const updated = await api.pvpRecordPatch(key, built.body);
        await openDetail(key);
        await refreshList();
        fill(detailMsg, el("div", { class: "muted" },
          "已保存：" + (built.changes || []).join("、") + "；当前"
          + ((updated.patch || {}).calibration_ready ? "校准就绪" : "仍待补")));
        await refreshStatus();
      } catch (err) {
        fill(detailMsg);
        showError(detailMsg, err);
      } finally {
        saveBtn.disabled = false;
      }
    });

    const fullLink = "/api/pvp-export/records/" + encodeURIComponent(key) + "?include_inspection=1";
    fill(detailBox,
      el("h3", {}, "记录详情 ", el("span", { class: "muted" }, key)),
      infoTable,
      el("h4", {}, "战报概览（battle-inspection.json）"),
      miniTable(battleSummaryRows(summary)),
      summary.note ? el("div", { class: "pvp-hint" }, String(summary.note)) : null,
      el("h4", {}, "参战单位（" + (summary.unit_total === null || summary.unit_total === undefined
        ? units.length : summary.unit_total) + " 只，显示前 40）"),
      dataTable(["#", "单位", "种族", "队伍", "格", "生命", "上限"],
        units.map((row) => el("tr", {},
          el("td", { class: "num" }, row.fighter), el("td", {}, row.name),
          el("td", { class: "num" }, row.race), el("td", { class: "num" }, row.team),
          el("td", { class: "num" }, row.slot), el("td", { class: "num" }, row.hp),
          el("td", { class: "num" }, row.maxHp))), "没有参战单位信息（缺 battle-inspection.json）"),
      el("h4", {}, "行动概览（" + (summary.action_preview_total || 0) + " 条，显示前 40）"),
      dataTable(["#", "类型", "队伍", "出手者", "技能号", "回合", "目标数"],
        actions.map((row) => el("tr", {},
          el("td", { class: "num" }, row.index), el("td", {}, row.kind),
          el("td", { class: "num" }, row.team), el("td", {}, row.player),
          el("td", { class: "num" }, row.skill), el("td", { class: "num" }, row.round),
          el("td", { class: "num" }, row.targets))), "没有行动概览"),
      el("div", { class: "pvp-hint" },
        "查看器没有直接打开 battle-inspection.json 的重放路由；完整文件可 ",
        el("a", { href: fullLink, target: "_blank", rel: "noreferrer" }, "在新标签页打开完整 JSON"),
        "（可能数 MB）。"),
      el("h4", {}, "守阵"),
      defender ? miniTable(defenderRows(defender)) : el("div", { class: "muted" },
        "还没有配对到守阵：可以用下面的「搜索 capture/ 守阵」关联，或在导入时给 defender_json。"),
      el("h4", {}, "己方上阵摘要（战报提取，不是阵型码）"),
      dataTable(["单位", "种族", "格", "生命", "上限"],
        own.map((row) => el("tr", {},
          el("td", {}, row.name), el("td", { class: "num" }, row.race),
          el("td", { class: "num" }, row.slot), el("td", { class: "num" }, row.hp),
          el("td", { class: "num" }, row.maxHp))), "没有己方上阵信息"),
      (record.notes || []).length
        ? el("div", { class: "pvp-hint" }, "备注：", (record.notes || []).map((text) => el("div", {}, text)))
        : null,
      (record.missing_notes || []).length
        ? el("div", { class: "arena-warn" }, (record.missing_notes || []).map((text) => el("div", {}, text)))
        : null,
      el("h4", {}, "人工补录"),
      el("div", { class: "pvp-grid" },
        field("场景", sceneSelect),
        field("胜负", winnerSelect),
        field("我方阵型码", codeInput, "pvp-field-wide"),
        field("排位防御之力", buffInput)),
      el("div", { class: "pvp-inline" },
        check("清空阵型码", clearCode), check("清空防御之力", clearBuff)),
      el("div", { class: "pvp-grid" },
        field("备注", notesInput, "pvp-field-wide"),
        field("标签", tagsInput)),
      el("div", { class: "pvp-inline" }, saveBtn),
      el("h4", {}, "从 capture/ 关联历史守阵"),
      el("div", { class: "pvp-inline" }, capQ, capSearchBtn),
      el("div", { class: "pvp-inline" }, capSelect, capLinkBtn),
      capMsg,
      el("div", { class: "pvp-hint" },
        "阵型码必须能被 formation_code.decode 解出（AQ…LEGEND），服务端校验失败会原样回显错误；"
        + "补录后会自动重算 calibration_ready 与缺失项，并原子写回 record.json / defender.json / index.json。"));
  }

  // ================================================================ 拉取与轮询
  async function refreshStatus() {
    if (busyStatus) return lastStatus;
    busyStatus = true;
    try {
      const status = await api.pvpStatus();
      applyStatus(status);
      fill(topError);
      return status;
    } catch (err) {
      fill(topError, el("div", { class: "error" }, "读取状态失败：" + message(err)));
      return lastStatus;
    } finally {
      busyStatus = false;
    }
  }

  async function refreshList() {
    if (busyList) return listPayload;
    busyList = true;
    try {
      const payload = await api.pvpRecords(recordsQuery({
        scene: filterScene.value, ready: filterReady.value, q: filterQ.value,
      }));
      drawRecords(payload);
      return payload;
    } catch (err) {
      fill(listInfo, el("div", { class: "error" }, "读取记录列表失败：" + message(err)));
      return listPayload;
    } finally {
      busyList = false;
    }
  }

  async function refreshAll() {
    await refreshStatus();
    await refreshList();
  }

  function scheduleNext() {
    if (!watch) return;                 // 已经离开页面：不再排下一拍
    if (timer) { clearTimeout(timer); timer = null; }
    timer = setTimeout(poll, pollDelay(lastStatus));
  }

  async function poll() {
    timer = null;
    await refreshStatus();
    scheduleNext();
  }

  // ================================================================ 各按钮接线
  liveStartBtn.addEventListener("click", async () => {
    const built = liveRequest({
      title: liveTitle.value, pid: livePid.value, poll: livePoll.value, scene: liveScene.value,
      code: liveCode.value, autoSync: liveAutoSync.checked,
      captureFallback: liveFallback.checked, noWarmup: liveNoWarmup.checked,
    });
    if (built.error) {
      fill(liveMsg, el("div", { class: "error" }, built.error));
      return;
    }
    liveStartBtn.disabled = true;
    fill(liveMsg, "正在启动（会先找窗口/进程，可能有一两秒）...");
    try {
      await api.pvpLiveStart(built.body);
      fill(liveMsg, el("div", { class: "muted" }, "已请求启动实时采集；日志与计数会自动刷新。"));
      await refreshStatus();
      scheduleNext();
    } catch (err) {
      fill(liveMsg);
      showError(liveMsg, err);
      await refreshStatus();
    }
  });

  liveStopBtn.addEventListener("click", async () => {
    liveStopBtn.disabled = true;
    fill(liveMsg, "正在停止...");
    try {
      await api.pvpLiveStop();
      fill(liveMsg, el("div", { class: "muted" }, "已停止实时采集。"));
      await refreshStatus();
      scheduleNext();
    } catch (err) {
      fill(liveMsg);
      showError(liveMsg, err);
      await refreshStatus();          // 停止失败也按真实状态恢复按钮，别等到下一拍
    }
  });

  watchStartBtn.addEventListener("click", async () => {
    const built = watchRequest({
      watchDir: watchDir.value, poll: watchPoll.value, scene: watchScene.value,
      code: watchCode.value, autoSync: watchAutoSync.checked,
      captureFallback: watchFallback.checked,
    });
    if (built.error) {
      fill(watchMsg, el("div", { class: "error" }, built.error));
      return;
    }
    watchStartBtn.disabled = true;
    fill(watchMsg, "正在启动目录监听...");
    try {
      await api.pvpWatchStart(built.body);
      fill(watchMsg, el("div", { class: "muted" }, "已开始监听；新文件会自动入库。"));
      await refreshStatus();
      scheduleNext();
    } catch (err) {
      fill(watchMsg);
      showError(watchMsg, err);
      await refreshStatus();
    }
  });

  watchStopBtn.addEventListener("click", async () => {
    watchStopBtn.disabled = true;
    fill(watchMsg, "正在停止...");
    try {
      await api.pvpWatchStop();
      fill(watchMsg, el("div", { class: "muted" }, "已停止目录监听。"));
      await refreshStatus();
      scheduleNext();
    } catch (err) {
      fill(watchMsg);
      showError(watchMsg, err);
      await refreshStatus();          // 停止失败也按真实状态恢复按钮，别等到下一拍
    }
  });

  function readFilesAsBase64(files) {
    const list = Array.from(files || []);
    return Promise.all(list.map(async (file) => {
      if (file.size > 32 * 1024 * 1024) {
        throw new Error("文件 " + file.name + " 超过 32 MB 上限");
      }
      const buffer = await file.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      let binary = "";
      const chunk = 0x8000;
      for (let index = 0; index < bytes.length; index += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(index, index + chunk));
      }
      return { name: file.name, content_base64: btoa(binary) };
    }));
  }

  importBtn.addEventListener("click", async () => {
    importBtn.disabled = true;
    fill(importMsg, "正在读取文件并导入...");
    fill(importResultBox);
    try {
      const body = importRequest({
        scene: importScene.value, code: importCode.value,
        captureFallback: importFallback.checked, syncCalibration: importSync.checked,
      });
      const files = fileInput.files && fileInput.files.length ? await readFilesAsBase64(fileInput.files) : [];
      const path = String(localPath.value || "").trim();
      if (files.length) body.files = files;
      if (path) body.local_path = path;
      if (!files.length && !path) {
        fill(importMsg, el("div", { class: "error" }, "请先选择文件，或填写本机路径"));
        return;
      }
      const result = await api.pvpImport(body);
      fill(importMsg, el("div", { class: "muted" }, importSummaryText(result)));
      fill(importResultBox,
        (result.records || []).length
          ? dataTable(["记录键", "动作", "就绪", "缺失项"], (result.records || []).map((row) => el("tr", {},
            el("td", {}, String(row.record_key || "")), el("td", {}, String(row.action || "")),
            el("td", {}, row.calibration_ready ? "就绪" : "待补"),
            el("td", {}, (row.missing_fields || []).join("、") || "—"))))
          : el("div", { class: "muted" }, "这次没有新增/补全记录（可能都是重复导入）。"),
        (result.errors || []).length
          ? el("div", { class: "arena-warn" }, result.errors.map((text) => el("div", {}, text)))
          : null,
        (result.warnings || []).length
          ? el("details", {}, el("summary", {}, "导入提示 " + result.warnings.length + " 条"),
            result.warnings.map((text) => el("div", { class: "pvp-hint" }, text)))
          : null);
      await refreshAll();
      scheduleNext();
    } catch (err) {
      fill(importMsg);
      showError(importMsg, err);
    } finally {
      importBtn.disabled = false;
    }
  });

  syncPreviewBtn.addEventListener("click", async () => {
    await runSync(true);
  });
  syncRealBtn.addEventListener("click", async () => {
    await runSync(false);
  });
  syncConfirm.addEventListener("change", () => {
    if (lastStatus) applyStatus(lastStatus);
  });

  async function runSync(dryRun) {
    const scene = syncScene.value;
    if (!dryRun && !syncConfirm.checked) {
      fill(syncMsg, el("div", { class: "error" }, "正式同步前请先勾选「我已确认要写入校准集目录」"));
      return;
    }
    syncPreviewBtn.disabled = true;
    syncRealBtn.disabled = true;
    fill(syncMsg, dryRun ? "正在预演（不写任何文件）..." : "正在写入校准集...");
    fill(syncResultBox);
    try {
      const result = await api.pvpSyncCalibration(syncRequest(dryRun, scene));
      fill(syncMsg, el("div", { class: dryRun ? "muted" : "muted" }, syncSummaryText(result)));
      fill(syncResultBox,
        el("div", { class: "pvp-hint" }, String(result.note || "")),
        el("div", { class: "pvp-hint" }, "校准目录：" + String(result.calibration_dir || "")),
        ((result.details || {}).samples || []).length
          ? dataTable(["记录键", "结果", "样本 id", "指纹"],
            ((result.details || {}).samples || []).map((row) => el("tr", {},
              el("td", {}, String(row.record_key || "")), el("td", {}, String(row.status || "")),
              el("td", {}, String(row.sample_id || "—")), el("td", {}, String(row.fingerprint || "—")))))
          : el("div", { class: "muted" }, "没有可同步的就绪记录。"),
        ((result.details || {}).errors || []).length
          ? el("div", { class: "arena-warn" }, (result.details.errors || []).map((text) => el("div", {}, text)))
          : null);
      await refreshStatus();
      scheduleNext();
    } catch (err) {
      fill(syncMsg);
      showError(syncMsg, err);
    } finally {
      syncPreviewBtn.disabled = false;
      if (lastStatus) applyStatus(lastStatus);
    }
  }

  refreshBtn.addEventListener("click", () => { refreshList(); refreshStatus(); });
  filterScene.addEventListener("change", () => refreshList());
  filterReady.addEventListener("change", () => refreshList());
  filterQ.addEventListener("keydown", (event) => {
    if (event.key === "Enter") refreshList();
  });

  // 先挂「离开页面就停」：首次 refresh 还没回来就切走时，定时器不会再被起起来
  watch = () => stopPolling();
  window.addEventListener("hashchange", watch);

  await refreshStatus();
  if (!watch) { stopPolling(); return; }
  await refreshList();
  if (!watch) { stopPolling(); return; }
  if (pendingKey) {
    const key = pendingKey;
    pendingKey = "";
    await openDetail(key);
  }
  scheduleNext();
}

function stopPolling() {
  if (timer) { clearTimeout(timer); timer = null; }
  if (watch) { window.removeEventListener("hashchange", watch); watch = null; }
}
