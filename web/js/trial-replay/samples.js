// 试用回放伤害样本表：纯函数（筛选、分页、导出链接、行转换）与表格渲染。
import { el, fill, fmt } from "../util.js";

export const SAMPLE_HEADERS = [
  "场次", "记录号", "大回合", "攻方", "攻方种族", "受击方", "受击方种族",
  "技能", "技能类别", "段号", "段数", "暴击", "格挡", "截断",
  "战报值", "预测值", "比值", "差值", "区间下限", "区间上限",
  "跳过原因", "备注"
];

function boolStr(val) {
  if (val === true) return "是";
  if (val === false) return "否";
  return val != null ? String(val) : "";
}

export function filterSamples(samples, f = {}) {
  const { actor, target, skill, result, crit, block } = f;
  return (samples || []).filter((s) => {
    if (actor !== undefined && actor !== null && actor !== "" && s.actor !== actor) {
      return false;
    }
    if (target !== undefined && target !== null && target !== "" && s.target !== target) {
      return false;
    }
    if (skill !== undefined && skill !== null && skill !== "" && String(s.skill_id) !== String(skill)) {
      return false;
    }
    if (result !== undefined && result !== null && result !== "") {
      const isSkip = s.skip !== null && s.skip !== undefined;
      const act = s.actual;
      const pred = s.predicted;
      if (result === "match") {
        if (isSkip || pred !== act) return false;
      } else if (result === "mismatch") {
        if (isSkip || pred === act) return false;
      } else if (result === "skip") {
        if (!isSkip) return false;
      }
    }
    if (crit !== undefined && crit !== null && crit !== "") {
      const expCrit = crit === "1" ? true : (crit === "0" ? false : null);
      if (expCrit !== null && Boolean(s.critical) !== expCrit) {
        return false;
      }
    }
    if (block !== undefined && block !== null && block !== "") {
      const expBlock = block === "1" ? true : (block === "0" ? false : null);
      if (expBlock !== null && Boolean(s.block) !== expBlock) {
        return false;
      }
    }
    return true;
  });
}

export function pageOf(rows, page, size = 2000) {
  const list = Array.isArray(rows) ? rows : [];
  const total = list.length;
  const pages = Math.max(1, Math.ceil(total / size));
  const curPage = Math.max(1, Math.min(pages, Math.trunc(Number(page) || 1)));
  const start = (curPage - 1) * size;
  const sliced = list.slice(start, start + size);
  return { rows: sliced, page: curPage, pages };
}

export function exportQuery(name, format, f = {}) {
  let url = "/api/trial-replay/samples?study=" + encodeURIComponent(name) + "&format=" + encodeURIComponent(format);
  const keys = ["actor", "target", "skill", "result", "crit", "block"];
  for (const k of keys) {
    const val = f[k];
    if (val !== undefined && val !== null && val !== "") {
      url += "&" + encodeURIComponent(k) + "=" + encodeURIComponent(String(val));
    }
  }
  return url;
}

export function sampleRow(s) {
  const actual = s.actual;
  const predicted = s.predicted;
  let ratioStr = "";
  if (predicted !== null && predicted !== undefined && predicted !== 0 && actual !== null && actual !== undefined) {
    ratioStr = (Number(actual) / Number(predicted)).toFixed(4);
  }

  let diffVal = "";
  if (actual !== null && actual !== undefined && predicted !== null && predicted !== undefined) {
    diffVal = String(actual - predicted);
  }

  const rng = Array.isArray(s.range) ? s.range : [];
  const lower = rng.length > 0 && rng[0] != null ? String(rng[0]) : "";
  const upper = rng.length > 1 && rng[1] != null ? String(rng[1]) : "";

  const notes = Array.isArray(s.notes) ? s.notes : [];
  const notesStr = notes.map(String).join("；");

  return [
    s.battle_dir != null ? String(s.battle_dir) : "",
    s.action_index != null ? String(s.action_index) : "",
    s.round != null ? String(s.round) : "",
    s.actor_name || (s.actor != null ? String(s.actor) : ""),
    s.actor_race != null ? String(s.actor_race) : "",
    s.target_name || (s.target != null ? String(s.target) : ""),
    s.target_race != null ? String(s.target_race) : "",
    s.skill_id != null ? String(s.skill_id) : "",
    s.skill_kind != null ? String(s.skill_kind) : "",
    s.segment != null ? String(s.segment) : "",
    s.segments != null ? String(s.segments) : "",
    boolStr(s.critical),
    boolStr(s.block),
    boolStr(s.capped),
    actual != null ? String(actual) : "",
    predicted != null ? String(predicted) : "",
    ratioStr,
    diffVal,
    lower,
    upper,
    s.skip != null ? String(s.skip) : "",
    notesStr,
  ];
}

export function renderSamplesTab(container, studyName, samples) {
  let filters = { actor: "", target: "", skill: "", result: "", crit: "", block: "" };
  let currentPage = 1;
  let expandedIdx = null;

  // 提取去重候选选项
  const actorsMap = new Map();
  const targetsMap = new Map();
  const skillsMap = new Map();
  for (const s of samples) {
    if (s.actor) actorsMap.set(s.actor, s.actor_name || s.actor);
    if (s.target) targetsMap.set(s.target, s.target_name || s.target);
    if (s.skill_id != null) skillsMap.set(String(s.skill_id), (s.skill_kind ? `[${s.skill_kind}] ` : "") + s.skill_id);
  }

  const controlsBox = el("div", { class: "trial-samples-controls" });
  const tableBox = el("div", { class: "scroll", style: "max-height: 72vh; margin-top: 8px;" });
  const paginationBox = el("div", { class: "trial-pagination", style: "margin: 8px 0; display: flex; gap: 8px; align-items: center;" });

  function draw() {
    const filtered = filterSamples(samples, filters);
    const { rows, page, pages } = pageOf(filtered, currentPage, 2000);
    currentPage = page;

    // 筛选栏与导出按钮
    const exportCsvLink = el("a", {
      href: exportQuery(studyName, "csv", filters),
      download: `${studyName}-samples.csv`,
      class: "btn chip",
    }, "导出 CSV");

    const exportJsonlLink = el("a", {
      href: exportQuery(studyName, "jsonl", filters),
      download: `${studyName}-samples.jsonl`,
      class: "btn chip",
    }, "导出 JSONL");

    const actorSelect = el("select", {
      onchange: (e) => { filters.actor = e.target.value; currentPage = 1; expandedIdx = null; draw(); },
    }, el("option", { value: "" }, "全部攻方"),
      [...actorsMap.entries()].map(([k, label]) =>
        el("option", { value: k, selected: filters.actor === k }, `${label} (${k})`)));

    const targetSelect = el("select", {
      onchange: (e) => { filters.target = e.target.value; currentPage = 1; expandedIdx = null; draw(); },
    }, el("option", { value: "" }, "全部受击方"),
      [...targetsMap.entries()].map(([k, label]) =>
        el("option", { value: k, selected: filters.target === k }, `${label} (${k})`)));

    const skillSelect = el("select", {
      onchange: (e) => { filters.skill = e.target.value; currentPage = 1; expandedIdx = null; draw(); },
    }, el("option", { value: "" }, "全部技能"),
      [...skillsMap.entries()].map(([k, label]) =>
        el("option", { value: k, selected: filters.skill === k }, label)));

    const resultSelect = el("select", {
      onchange: (e) => { filters.result = e.target.value; currentPage = 1; expandedIdx = null; draw(); },
    },
      el("option", { value: "", selected: filters.result === "" }, "全部结果"),
      el("option", { value: "match", selected: filters.result === "match" }, "一致"),
      el("option", { value: "mismatch", selected: filters.result === "mismatch" }, "不一致"),
      el("option", { value: "skip", selected: filters.result === "skip" }, "跳过"));

    const critSelect = el("select", {
      onchange: (e) => { filters.crit = e.target.value; currentPage = 1; expandedIdx = null; draw(); },
    },
      el("option", { value: "", selected: filters.crit === "" }, "暴击：全部"),
      el("option", { value: "1", selected: filters.crit === "1" }, "暴击：是"),
      el("option", { value: "0", selected: filters.crit === "0" }, "暴击：否"));

    const blockSelect = el("select", {
      onchange: (e) => { filters.block = e.target.value; currentPage = 1; expandedIdx = null; draw(); },
    },
      el("option", { value: "", selected: filters.block === "" }, "格挡：全部"),
      el("option", { value: "1", selected: filters.block === "1" }, "格挡：是"),
      el("option", { value: "0", selected: filters.block === "0" }, "格挡：否"));

    const resetBtn = el("button", {
      onclick: () => {
        filters = { actor: "", target: "", skill: "", result: "", crit: "", block: "" };
        currentPage = 1;
        expandedIdx = null;
        draw();
      },
    }, "重置筛选");

    fill(controlsBox,
      el("div", { class: "chips", style: "align-items: center;" },
        el("span", { class: "muted" }, "筛选："),
        actorSelect, targetSelect, skillSelect, resultSelect, critSelect, blockSelect, resetBtn,
        el("span", { style: "margin-left: auto; display: flex; gap: 8px;" }, exportCsvLink, exportJsonlLink)));

    // 分页栏
    const prevBtn = el("button", {
      disabled: currentPage <= 1,
      onclick: () => { if (currentPage > 1) { currentPage--; expandedIdx = null; draw(); } },
    }, "上一页");

    const nextBtn = el("button", {
      disabled: currentPage >= pages,
      onclick: () => { if (currentPage < pages) { currentPage++; expandedIdx = null; draw(); } },
    }, "下一页");

    fill(paginationBox,
      prevBtn,
      el("span", {}, `第 ${currentPage} / ${pages} 页（共 ${fmt(filtered.length)} 条样本）`),
      nextBtn);

    // 表格内容
    const headerRow = el("tr", {}, SAMPLE_HEADERS.map((h, i) =>
      el("th", { class: [1, 2, 4, 6, 7, 9, 10, 14, 15, 16, 17, 18, 19].includes(i) ? "num" : "" }, h)));

    const tableRows = [];
    rows.forEach((s, idx) => {
      const cells = sampleRow(s);
      const isExpanded = expandedIdx === idx;
      let rowCls = "";
      if (s.skip) rowCls = "rate-none";
      else if (s.predicted != null && s.actual === s.predicted) rowCls = "rate-good";
      else if (s.predicted != null && s.actual !== s.predicted) rowCls = "rate-bad";

      const tr = el("tr", {
        class: rowCls,
        style: "cursor: pointer;",
        onclick: () => {
          expandedIdx = expandedIdx === idx ? null : idx;
          draw();
        },
      }, cells.map((c, ci) => el("td", { class: [1, 2, 4, 6, 7, 9, 10, 14, 15, 16, 17, 18, 19].includes(ci) ? "num" : "" }, c)));
      tableRows.push(tr);

      if (isExpanded) {
        const comps = s.components && typeof s.components === "object" ? s.components : {};
        const compEntries = Object.entries(comps);
        const compRows = compEntries.length
          ? compEntries.map(([k, v]) => el("tr", {}, el("td", {}, k), el("td", { class: "num" }, typeof v === "object" ? JSON.stringify(v) : String(v))))
          : [el("tr", {}, el("td", { colspan: 2, class: "muted" }, "无乘区明细"))];

        const openBattleLink = el("a", {
          href: `#/trial-replay/study?name=${encodeURIComponent(studyName)}&tab=battle&battle=${encodeURIComponent(s.battle_dir || "")}`,
          class: "big-link",
        }, "打开该场重放");

        const detailTd = el("td", { colspan: SAMPLE_HEADERS.length, style: "background: var(--panel); padding: 12px;" },
          el("div", { style: "display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px;" },
            el("strong", {}, `乘区明细（${s.battle_dir || "—"} / 记录 ${s.action_index ?? "—"}）`),
            openBattleLink),
          el("table", { style: "width: auto; min-width: 320px;" },
            el("tr", {}, el("th", {}, "乘区"), el("th", { class: "num" }, "数值")),
            compRows));
        tableRows.push(el("tr", { class: "sample-detail-row" }, detailTd));
      }
    });

    fill(tableBox, el("table", {}, headerRow, tableRows.length ? tableRows : el("tr", {}, el("td", { colspan: SAMPLE_HEADERS.length, class: "muted" }, "没有符合条件的伤害样本"))));
  }

  fill(container, controlsBox, paginationBox, tableBox);
  draw();
}
