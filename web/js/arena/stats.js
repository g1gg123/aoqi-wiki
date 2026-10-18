// 排行榜守阵：精灵出场统计页（#/arena/stats）。
// 一个任务或「全部任务」范围内的守阵样本 → 每只精灵（按本体或按记录 raceId）的出场次数与出场率；
// 数据来自 `/api/arena/stats`，纯函数（百分数/排序/外观与各任务文案）在 data.js 里。
import { api } from "../api.js";
import { el, fill, fmt, showError } from "../util.js";
import { percentText, skinText, sortStats, taskCountsText } from "./data.js";

const GROUP_LABELS = { base: "按本体", race: "按外观 raceId" };
const COLUMNS = [["精灵", "name"], ["出场次数", "count"], ["出场率", "rate"]];

function buildHash(task, group, file) {
  const search = new URLSearchParams();
  if (task && task !== "all") search.set("task", task);
  if (group === "race") search.set("group", "race");
  if (file) search.set("file", file);
  return "#/arena/stats" + (search.toString() ? "?" + search.toString() : "");
}

/** 页签上的样本数：指定 file 时逐个任务问一次（该文件里没有这个任务就是 0）。 */
async function tasksWithCounts(index, file) {
  const tasks = index.tasks || [];
  if (!file) {
    return tasks.map((task) => ({ key: task.key, name: task.name, count: task.defend_count || 0 }));
  }
  return Promise.all(tasks.map(async (task) => {
    try {
      const view = await api.arenaTask(task.key, file);
      return { key: task.key, name: task.name, count: (view.defends || []).length };
    } catch (err) {
      return { key: task.key, name: task.name, count: 0 };
    }
  }));
}

export async function render(c, query) {
  const params = query || new URLSearchParams();
  const file = params.get("file") || "";
  const task = params.get("task") || "all";
  const group = params.get("group") === "race" ? "race" : "base";

  const backSearch = new URLSearchParams();
  if (task !== "all") backSearch.set("task", task);
  if (file) backSearch.set("file", file);
  const backHref = "#/arena" + (backSearch.toString() ? "?" + backSearch.toString() : "");
  const header = el("h2", {}, "精灵出场统计　",
    el("a", { href: backHref }, "← 返回守阵页"),
    el("span", { class: "muted" }, "　按守阵条数统计：同一条守阵里同一只只算 1 次"));
  fill(c, header, el("p", { class: "muted" }, group === "base"
      ? "统计中…（按本体归组要加载官方资源，服务启动后第一次约需半分钟到一分钟）"
      : "统计中…"));

  let index;
  try { index = await api.arenaIndex(); } catch (err) { showError(c, err); return; }
  const taskNames = {};
  for (const item of index.tasks || []) taskNames[item.key] = item.name;

  let stats;
  try {
    stats = await api.arenaStats(task, group, file || undefined);
  } catch (err) { showError(c, err); return; }

  const counts = await tasksWithCounts(index, file);
  // 样本数与统计口径无关（都是这个范围内的守阵条数）：直接用接口给的 total_defends
  const tabs = el("div", { class: "chips" },
    [["all", "全部任务", stats.total_defends]].concat(
      counts.map((item) => [item.key, item.name, item.count])).map(([key, label, count]) =>
      el("span", {
        class: "chip" + (key === task ? " active" : ""),
        title: "样本 " + count + " 条守阵",
        onclick: () => { location.hash = buildHash(key, group, file); },
      }, label + " " + count)));

  const groups = el("div", { class: "controls" },
    Object.keys(GROUP_LABELS).map((key) => el("span", {
      class: "chip" + (key === group ? " active" : ""),
      title: key === "base" ? "皮肤沿图鉴 groupRaceId 归到本体（需要官方资源）" : "按守阵记录里的 raceId 原样统计",
      onclick: () => { location.hash = buildHash(task, key, file); },
    }, GROUP_LABELS[key])));

  let sortKey = "count";
  let desc = true;
  const summaryBox = el("div", {});
  const notesBox = el("div", { class: "muted" });
  const tableBox = el("div", { class: "scroll" });

  const draw = () => {
    const rows = stats.rows || [];
    const sorted = sortStats(rows, sortKey, desc);
    fill(summaryBox, "样本 " + fmt(stats.total_defends) + " 条守阵、" + fmt(stats.total_pets)
      + " 只精灵记录、" + fmt(stats.distinct) + " 种精灵"
      + "　（口径：" + (GROUP_LABELS[stats.group] || stats.group) + "）"
      + (file ? "　数据源：" + String(file).replace(/^capture\//, "") : "　数据源：合并全部"));
    fill(notesBox, (stats.notes || []).map((note) => el("div", {}, note)));
    fill(tableBox, sorted.length ? el("table", { class: "arena-stats" },
      el("tr", {},
        el("th", { class: "num" }, "名次"),
        COLUMNS.map(([label, key]) => el("th", {
          class: key === "count" || key === "rate" ? "num" : "",
          title: "点击按此列排序",
          style: "cursor:pointer",
          onclick: () => {
            if (sortKey === key) desc = !desc;
            else { sortKey = key; desc = key !== "name"; }
            draw();
          },
        }, label + (sortKey === key ? (desc ? " ▼" : " ▲") : ""))),
        el("th", { class: "num" }, "主精灵"),
        el("th", { class: "num" }, "契约"),
        el("th", { class: "num" }, "附属"),
        task === "all" ? el("th", {}, "各任务") : null),
      sorted.map((row, position) => el("tr", {},
        el("td", { class: "num" }, String(position + 1)),
        el("td", {}, el("div", {}, row.name || String(row.key),
          // 同名外观可能是不同 raceId（皮肤记录），带上编号才分得清
          row.name ? el("span", { class: "muted" }, " #" + row.key) : null,
          row.skins && row.skins.length ? el("div", { class: "skin-note" }, skinText(row.skins)) : null)),
        el("td", { class: "num" }, fmt(row.count)),
        el("td", { class: "num" }, percentText(row.rate)),
        el("td", { class: "num" }, fmt((row.roles || {})["主精灵"] || 0)),
        el("td", { class: "num" }, fmt((row.roles || {})["契约精灵"] || 0)),
        el("td", { class: "num" }, fmt((row.roles || {})["同格附属"] || 0)),
        task === "all" ? el("td", {}, taskCountsText(row.tasks, taskNames)) : null)))
      : el("div", { class: "muted" }, "这个范围里还没有守阵数据（先在守阵页抓取，或换任务/数据源）。"));
  };

  // 统计完成：去掉「统计中…」提示，重建页面
  fill(c, header, tabs, groups, summaryBox, notesBox, tableBox,
    el("div", { class: "muted" },
      "统计范围：", task === "all" ? "全部任务（同一玩家出现在两个任务里算两份）" : (stats.task_name || task),
      "；样本 = 该范围内去重后的守阵条数。"));
  draw();
}
