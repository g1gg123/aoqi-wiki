// 排行榜守阵：纯函数（棋盘、覆盖率文案、榜单行、详情摘要、载入模拟器敌方）。
// #/arena 页面与 Node 自检共用；**不加载官方资源**（名称只来自守阵记录里的 n 字段）。
export const DISPLAY_SLOTS = [0, 3, 6, 1, 4, 7, 2, 5, 8];   // 敌方视角：第 1 纵列在最左，行内 slot % 3

export function nameOf(names, race) {
  const table = names || {};
  return table[String(race)] || String(race);
}

/** 轻量阵型 + 名字 → 九宫格单元（按 DISPLAY_SLOTS 顺序，空格 empty=true）。 */
export function boardCells(formation, names) {
  const bySlot = new Map();
  for (const entry of (formation && formation.ps) || []) {
    if (!entry || !Number.isInteger(entry.p)) continue;
    bySlot.set(entry.p, entry);
  }
  return DISPLAY_SLOTS.map((slot) => {
    const entry = bySlot.get(slot);
    if (!entry) return { slot, empty: true };
    const companion = entry.a && Number(entry.ar) === 2 ? entry.a : null;
    return { slot, empty: false, race: entry.r, name: nameOf(names, entry.r),
      companion: companion ? { race: companion.r, name: nameOf(names, companion.r) } : null };
  });
}

/** 覆盖率人读文案：「已抓 14/50，缺名次 2、4…」/「已抓 50/50，完整」。 */
export function coverageText(coverage) {
  if (!coverage) return "";
  const got = coverage.got || 0;
  const top = coverage.top || 0;
  const missing = coverage.missing || [];
  if (!missing.length) return "已抓 " + got + "/" + top + "，完整";
  const shown = missing.slice(0, 12).join("、");
  return "已抓 " + got + "/" + top + "，缺名次 " + shown
    + (missing.length > 12 ? " 等 " + missing.length + " 个" : "");
}

export function coverageShort(coverage) {
  if (!coverage) return "";
  return (coverage.got || 0) + "/" + (coverage.top || 0);
}

/** 榜单行：先按榜单名次，守阵按 rank 关联；榜单没抓到就从守阵 rank 列出（rank 为空的排最后）。 */
export function rankRows(task) {
  const ranks = (task && task.ranks) || [];
  const defends = (task && task.defends) || [];
  const used = new Set();
  const rows = [];
  const take = (rank, username) => {
    let found = defends.find((item) => item.rank !== null && item.rank !== undefined && item.rank === rank);
    if (!found && username) {
      found = defends.find((item) => item.rank === null || item.rank === undefined);
      if (found && found.name !== username) found = null;
    }
    if (found) used.add(found);
    return found || null;
  };
  for (const entry of ranks) {
    const rank = entry.rank;
    const defend = take(rank, entry.username);
    rows.push({ rank, username: entry.username || "", nick_name: entry.nick_name || "",
      display: entry.nick_name || entry.username || "—", power: entry.ever_max_zdl,
      defend, missing: !defend });
  }
  for (const defend of defends) {
    if (used.has(defend)) continue;
    rows.push({ rank: defend.rank === undefined ? null : defend.rank,
      username: defend.name || "", nick_name: "", display: defend.name || "—",
      power: defend.power, defend, missing: false, only_defend: true });
  }
  const key = (row) => (row.rank === null || row.rank === undefined ? 1e9 : row.rank);
  return rows.sort((a, b) => key(a) - key(b));
}

/** 守阵详情里的精灵身份。 */
export function roleOf(pet) {
  if (!pet) return "";
  if (pet.companion_to !== null && pet.companion_to !== undefined) return "同格附属";
  return pet.contract ? "契约精灵" : "主精灵";
}

/** 详情里的技能/加成行（只显示技能号，页面不加载官方资源）。 */
export function extraLines(extra) {
  const out = [];
  if (!extra) return out;
  if (extra.affix) out.push(["阵型加成", String(extra.affix) + " 档"]);
  if (extra.hero_skill) out.push(["英雄技", String(extra.hero_skill)]);
  if (extra.psychic_skill) out.push(["通灵技", String(extra.psychic_skill)]);
  if (extra.element_skill_id) out.push(["元素技", String(extra.element_skill_id)]);
  if (extra.tsd && !extra.element_skill_id) out.push(["元能技", extra.tsd]);
  return out;
}

/** 采集时间：取文件清单里最新的修改时间。 */
export function collectTime(files) {
  let latest = 0;
  for (const file of files || []) latest = Math.max(latest, file.mtime || 0);
  return latest;
}

export function formatTime(seconds) {
  if (!seconds) return "—";
  const date = new Date(seconds * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate())
    + " " + pad(date.getHours()) + ":" + pad(date.getMinutes());
}

/** 数据源下拉项：合并全部 + 每个文件（去掉 capture/ 前缀）。

 *  `total` 是任务里实际可用的守阵条数（合并/去重后）；不传时退回按文件统计，
 *  页面上应与「N 条守阵」汇总口径一致。 */
export function sourceOptions(files, total) {
  const list = files || [];
  const count = total === undefined || total === null
    ? list.reduce((n, file) => n + ((file.stats && file.stats.defends) || 0), 0)
    : total;
  const options = [{ value: "", label: "合并全部（" + list.length + " 个文件，" + count + " 条守阵）" }];
  for (const file of list) {
    const short = String(file.name || "").replace(/^capture\//, "");
    options.push({ value: file.name, label: short + "（" + ((file.stats && file.stats.defends) || 0) + " 条）" });
  }
  return options;
}

/** 右阵来源的显示文案（模拟器首页与守阵页共用）。 */
export function pvpLabel(pvp) {
  if (!pvp) return "";
  if (pvp.arena) {
    const label = pvp.label || {};
    const parts = ["排行榜：" + (label.task || pvp.arena.task || "")];
    if (label.rank !== null && label.rank !== undefined) parts.push("第 " + label.rank + " 名");
    const player = label.player || pvp.arena.name;
    if (player) parts.push(player);
    return parts.join(" ");
  }
  if (pvp.pcap) return "抓包：" + pvp.pcap + (pvp.uid !== null && pvp.uid !== undefined ? "　对手 UID " + pvp.uid : "");
  return "";
}

/** 详情 → 试用模拟器右阵 Side（与 store.setSide / normalizeSide 的结构一致）。 */
export function arenaSide(detail, task) {
  return {
    formation: detail.formation,
    affix: (detail.extra && detail.extra.affix) || 0,
    scene_plugins_off: [],
    scene_plugins_add: [],
    extras: {},
    pvp: {
      arena: { task: task.key, uid: detail.uid, name: detail.name, file: detail.file || null },
      names: detail.names || {},
      label: { player: detail.name, rank: detail.rank, task: task.name, scene: task.scene },
    },
  };
}

/** 下载守阵原始 JSON 的文件名。 */
export function downloadName(task, detail) {
  const rank = detail && detail.rank !== null && detail.rank !== undefined ? "rank" + detail.rank : "unranked";
  const name = detail && detail.name ? String(detail.name) : "defend";
  return "arena-" + (task && task.key ? task.key : "task") + "-" + rank + "-" + name + ".json";
}
