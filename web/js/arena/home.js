// 排行榜守阵页（#/arena）：按战区浏览榜单与守阵，载入试用模拟器作为敌方阵容。
// 不加载官方资源（不调 catalog/buildIndex）：棋盘与详情只用后端给的轻量阵型与记录里的名字。
import { api } from "../api.js";
import { el, fill, fmt, shortName, showError } from "../util.js";
import { normalizeSide } from "../sim/side.js";
import { setSide, setState } from "../sim/store.js";
import {
  arenaSide, boardCells, collectTime, coverageShort, coverageText, downloadName, extraLines,
  formatTime, rankRows, roleOf, sourceOptions,
} from "./data.js";

function warnBox(warnings, limit) {
  const list = (warnings || []).filter(Boolean);
  if (!list.length) return null;
  const shown = list.slice(0, limit || 5);
  return el("div", { class: "arena-warn" },
    shown.map((text) => el("div", {}, text)),
    list.length > shown.length ? el("div", { class: "muted" }, "…另有 " + (list.length - shown.length) + " 条警告") : null);
}

function emptyGuide() {
  return el("div", { class: "notice" },
    el("div", {}, "capture/ 下还没有排行榜守阵数据。"),
    el("div", {}, "先双击 tools\\arena_rank\\pilot_run.cmd（管理员试点，约 1 分钟）或 "
      + "sweep_all_run.cmd（全量 6 战区前 50 + 排位前 100，约 35–50 分钟），数据会落在 capture/。"),
    el("div", { class: "muted" }, "内存采集（pilot_run_mem.cmd）只作应急；完整数据必须用管理员抓包。"));
}

function boardNode(detail) {
  const cells = boardCells(detail.formation, detail.names);
  return el("div", { class: "arena-board" },
    cells.map((cell) => el("div", {
      class: "arena-cell" + (cell.empty ? " empty" : ""),
      title: cell.empty ? "空格" : shortName(cell.name) + "（格 " + (cell.slot + 1) + "）",
    },
    el("span", { class: "slotno" }, String(cell.slot + 1)),
    cell.empty ? "—" : el("div", { class: "arena-unit" },
      el("div", {}, shortName(cell.name)),
      cell.companion ? el("div", { class: "muted" }, "附属：" + shortName(cell.companion.name)) : null),
    )));
}

function detailPanel(container, detail, task) {
  if (!detail) {
    container.replaceChildren(el("div", { class: "muted" },
      "还没有抓到该名次的守阵（" + coverageText(task.coverage) + "）。"));
    return;
  }
  const pets = detail.pets || [];
  const skillLines = extraLines(detail.extra);
  const copyBtn = el("button", { onclick: async () => {
    try {
      await navigator.clipboard.writeText(detail.code || "");
      copyBtn.textContent = "已复制阵型代码";
    } catch (err) {
      copyBtn.textContent = "复制失败（请手动下载 JSON）";
    }
  }, title: detail.code || "没有阵型代码" }, "复制阵型代码");
  if (!detail.code) copyBtn.disabled = true;
  const loadBtn = el("button", { onclick: () => {
    setState({ scene: task.scene });
    setSide(1, normalizeSide(arenaSide(detail, task)));
    location.hash = "#/sim";
  }, title: "把该玩家守阵设为试用模拟器右阵（敌方）" }, "载入试用模拟器敌方");
  const blob = new Blob([JSON.stringify(detail, null, 1)], { type: "application/json" });
  // replaceChildren/append 会把 null 插成文字「null」：统一走 fill（展平并滤掉空项）
  fill(container,
    el("h3", {}, (detail.name || "—") + "　",
      el("span", { class: "muted" }, "第 " + (detail.rank === null || detail.rank === undefined ? "?" : detail.rank)
        + " 名 · 战力 " + fmt(detail.power) + " · 速度 " + fmt(detail.speed)
        + (detail.uid !== null && detail.uid !== undefined ? " · UID " + detail.uid : ""))),
    el("div", { class: "muted" }, "来源：" + String(detail.file || "").replace(/^capture\//, "")),
    el("div", { class: "arena-detail-body" },
      el("div", {}, boardNode(detail)),
      el("div", {},
        el("h4", {}, "布阵信息"),
        skillLines.length ? el("table", {},
          skillLines.map(([label, value]) => el("tr", {}, el("th", {}, label), el("td", {}, value))))
          : el("div", { class: "muted" }, "没有额外技能/加成信息"),
        el("div", { class: "muted" }, "技能中只显示技能号（本页不加载官方资源）；"
          + "属性与职业在试用模拟器里查看。"))),
    el("h4", {}, "精灵（" + pets.length + " 只）"),
    el("div", { class: "scroll" }, el("table", {},
      el("tr", {}, el("th", {}, "格号"), el("th", {}, "名称"), el("th", { class: "num" }, "等级"),
        el("th", { class: "num" }, "战力"), el("th", {}, "身份")),
      pets.map((pet) => el("tr", {},
        el("td", { class: "num" }, String((pet.slot === null ? 0 : pet.slot) + 1)),
        el("td", {}, shortName(pet.name || String(pet.race_id))),
        el("td", { class: "num" }, fmt(pet.level)),
        el("td", { class: "num" }, fmt(pet.power)),
        el("td", {}, roleOf(pet)))))),
    warnBox(detail.warnings),
    el("div", { class: "controls" }, loadBtn, copyBtn,
      el("a", { href: URL.createObjectURL(blob), download: downloadName(task, detail) }, "下载守阵 JSON")));
}

export async function render(c, query) {
  const params = query || new URLSearchParams();
  const file = params.get("file") || "";
  fill(c, el("h2", {}, "排行榜守阵　", el("a", { href: "#/" }, "← 返回查看器"),
    el("span", { class: "muted" }, "　从 capture/ 读取采集结果；逐人守阵由管理员抓包脚本产出")));
  let index;
  try { index = await api.arenaIndex(); } catch (err) { showError(c, err); return; }
  const files = index.files || [];
  const tasks = index.tasks || [];
  if (!files.length) { fill(c, c.children[0], emptyGuide(), warnBox(index.warnings)); return; }

  const go = (nextTask, nextFile) => {
    const next = new URLSearchParams();
    if (nextTask) next.set("task", nextTask);
    if (nextFile) next.set("file", nextFile);
    location.hash = "#/arena" + (next.toString() ? "?" + next.toString() : "");
  };
  const totalDefends = tasks.reduce((sum, task) => sum + (task.defend_count || 0), 0);
  const select = el("select", { onchange: (e) => go(taskKey, e.target.value) },
    sourceOptions(files, totalDefends).map((option) => el("option", {
      value: option.value, selected: option.value === file,
    }, option.label)));
  let taskKey = params.get("task") || "";
  if (!taskKey || !tasks.some((task) => task.key === taskKey)) {
    const withData = tasks.find((task) => (task.defend_count || 0) > 0);
    taskKey = (withData || tasks[0] || {}).key || "";
  }

  c.append(
    el("div", { class: "arena-toolbar" },
      "数据源：", select,
      el("span", { class: "muted" }, "　" + files.length + " 个文件 / " + fmt(totalDefends)
        + " 条守阵 / 采集时间 " + formatTime(collectTime(files)))),
    el("div", { class: "chips" }, tasks.map((task) => el("span", {
      class: "chip" + (task.key === taskKey ? " active" : ""),
      title: coverageText(task.coverage) + "（" + (task.scene || "") + "）",
      onclick: () => go(task.key, file),
    }, task.name + " " + coverageShort(task.coverage)))));
  const indexWarn = warnBox(index.warnings);
  if (indexWarn) c.append(indexWarn);

  const listBox = el("div", { class: "arena-list" });
  const detailBox = el("div", { class: "arena-detail" });
  c.append(el("div", { class: "arena-body" }, el("div", {}, el("h3", {}, "榜单"), listBox), detailBox));

  let taskData;
  try {
    taskData = await api.arenaTask(taskKey, file || undefined);
  } catch (err) {
    showError(listBox, err);
    return;
  }
  const task = taskData.task;
  const rows = rankRows(taskData);
  let selectedUid = null;
  const loadDetail = async (row) => {
    if (!row || !row.defend) {
      selectedUid = null;
      detailPanel(detailBox, null, task);
      return;
    }
    selectedUid = row.defend.uid;
    renderRows();
    try {
      const detail = await api.arenaDefend(task.key, { uid: row.defend.uid, file: file || undefined });
      detailPanel(detailBox, detail, task);
    } catch (err) {
      detailBox.replaceChildren();
      showError(detailBox, err);
    }
  };
  const renderRows = () => {
    listBox.replaceChildren(el("div", { class: "scroll" }, el("table", {},
      el("tr", {}, el("th", { class: "num" }, "名次"), el("th", {}, "玩家"),
        el("th", { class: "num" }, "历史最高战力"), el("th", {}, "守阵")),
      rows.map((row) => {
        const active = row.defend && row.defend.uid !== null && row.defend.uid !== undefined
          && row.defend.uid === selectedUid;
        return el("tr", {
          class: [row.missing ? "arena-missing" : "", active ? "arena-active" : ""].filter(Boolean).join(" "),
          title: row.defend ? "查看守阵" : "该名次还没有抓到守阵",
          onclick: () => loadDetail(row),
        },
        el("td", { class: "num" }, row.rank === null || row.rank === undefined ? "—" : String(row.rank)),
        el("td", {}, row.display),
        el("td", { class: "num" }, fmt(row.power)),
        el("td", {}, row.defend ? "有" : "缺"));
      }))));
  };
  renderRows();
  const first = rows.find((row) => row.defend);
  detailPanel(detailBox, null, task);
  if (first) await loadDetail(first);
}
