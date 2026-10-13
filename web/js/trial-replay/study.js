// 试用回放研究页：汇总、单场（开战初值差异 + mountReplay）、伤害样本表。
import { api } from "../api.js";
import { el, fill, fmt, pct, rateClass, showError } from "../util.js";
import * as overview from "../overview.js";
import { mountReplay } from "../replay.js";
import { renderSamplesTab } from "./samples.js";

export async function render(c, params) {
  const name = params.get("name");
  if (!name) {
    showError(c, "缺少研究名称参数 name");
    return;
  }

  const base = "sim/web/trial-replays/" + name;
  let activeTab = params.get("tab") || "summary";
  if (!["summary", "battle", "samples"].includes(activeTab)) {
    activeTab = "summary";
  }
  let currentBattle = params.get("battle") || null;

  // 获取研究元数据
  let studyMeta = null;
  try {
    const listRes = await api.trialStudies();
    studyMeta = (listRes.studies || []).find((s) => s.name === name);
  } catch (err) {
    // 允许继续尝试读取 summary
  }
  if (!c.isConnected) return;

  // 顶部信息
  const topNav = el("div", { style: "margin-bottom: 8px;" },
    el("a", { href: "#/trial-replay" }, "← 返回试用回放向导与研究列表"));

  let codeInfo = "代码版本：—";
  if (studyMeta && studyMeta.code) {
    const code = studyMeta.code;
    const parts = [];
    if (code.commit) parts.push(code.commit.slice(0, 7));
    if (code.dirty) parts.push("（含未提交改动）");
    if (code.reason) parts.push(`（${code.reason}）`);
    codeInfo = "代码版本：" + (parts.join(" ") || "未知");
  }

  const metaItems = [
    el("span", { class: "muted" }, codeInfo),
  ];

  if (studyMeta && studyMeta.parent) {
    metaItems.push(el("span", {}, "　父研究：",
      el("a", { href: `#/trial-replay/study?name=${encodeURIComponent(studyMeta.parent)}` }, studyMeta.parent)));
  }

  if (studyMeta && studyMeta.rate && studyMeta.rate.checked) {
    const r = studyMeta.rate;
    metaItems.push(el("span", { class: "chip " + rateClass(r.matched, r.checked), style: "margin-left: 8px;" },
      `总一致率 ${pct(r.matched, r.checked)} (${fmt(r.matched)} / ${fmt(r.checked)})`));
  }

  const header = el("div", { class: "trial-study-header", style: "margin-bottom: 12px;" },
    el("h2", { style: "margin-top: 4px;" }, `试用回放研究：${name}`),
    el("div", {}, metaItems));

  // 失败场次警示
  const failureBox = el("div");
  if (studyMeta && studyMeta.failed > 0) {
    fill(failureBox, el("div", { class: "notice" },
      `本研究中有 ${studyMeta.failed} 场运行失败，失败场次不计入汇总分母。详情见汇总矩阵或单场列表。`));
  }

  // 标签栏
  const tabChips = el("div", { class: "chips", style: "margin: 12px 0 8px;" });
  const contentBox = el("div", { class: "trial-study-content" });

  fill(c, topNav, header, failureBox, tabChips, contentBox);

  // 缓存 summary 数据，供汇总与单场下拉使用
  let summaryData = null;
  async function loadSummary() {
    if (!summaryData) {
      summaryData = await api.summary(base + "/battles");
    }
    return summaryData;
  }

  let renderToken = 0;

  async function switchTab(tab, optBattle = null) {
    activeTab = tab;
    if (optBattle) currentBattle = optBattle;
    const token = ++renderToken;

    // 更新 URL 查询参数，便于复制链接与刷新
    const qParts = [`name=${encodeURIComponent(name)}`, `tab=${activeTab}`];
    if (currentBattle) qParts.push(`battle=${encodeURIComponent(currentBattle)}`);
    try {
      history.replaceState(null, "", `#/trial-replay/study?${qParts.join("&")}`);
    } catch (e) { /* ignore */ }

    // 重新渲染标签按钮
    fill(tabChips,
      el("button", {
        class: `chip ${activeTab === "summary" ? "active" : ""}`,
        onclick: () => switchTab("summary"),
      }, "汇总"),
      el("button", {
        class: `chip ${activeTab === "battle" ? "active" : ""}`,
        onclick: () => switchTab("battle"),
      }, "单场"),
      el("button", {
        class: `chip ${activeTab === "samples" ? "active" : ""}`,
        onclick: () => switchTab("samples"),
      }, "伤害样本"));

    fill(contentBox, el("div", { class: "muted" }, "加载中…"));

    try {
      if (activeTab === "summary") {
        const box = el("div");
        await overview.render(box, new URLSearchParams({ run: base + "/battles" }));
        if (token !== renderToken || !c.isConnected) return;
        fill(contentBox, box);
      } else if (activeTab === "battle") {
        const sum = await loadSummary();
        if (token !== renderToken || !c.isConnected) return;
        const cases = sum.cases || [];

        if (!cases.length) {
          fill(contentBox, el("div", { class: "muted" }, "本研究没有可回放的场次"));
          return;
        }

        if (!currentBattle || !cases.includes(currentBattle)) {
          currentBattle = cases[0];
        }

        const selectorBox = el("div", { style: "margin-bottom: 12px; display: flex; align-items: center; gap: 8px;" });
        const battleSelect = el("select", {
          onchange: (e) => {
            currentBattle = e.target.value;
            switchTab("battle", currentBattle);
          },
        }, cases.map((cs) => el("option", { value: cs, selected: cs === currentBattle }, cs)));

        fill(selectorBox, el("span", {}, "选择场次："), battleSelect);

        const battleBody = el("div");
        fill(contentBox, selectorBox, battleBody);

        fill(battleBody, el("div", { class: "muted" }, "加载单场重放中…"));
        const rep = await api.replay(base + "/battles/" + currentBattle);
        if (token !== renderToken || !c.isConnected) return;

        // 开战初值检查差异单独列出
        const initialDiffBox = el("div");
        const checks = rep.checks || [];
        const initCheck = checks.find((x) => x.key === "initial");
        if (initCheck) {
          const diffs = initCheck.differences || [];
          if (diffs.length > 0) {
            const diffRows = diffs.map((d) => el("tr", {},
              el("td", {}, d.unit),
              el("td", {}, d.field),
              el("td", { class: "num" }, d.expected == null ? "—" : String(d.expected)),
              el("td", { class: "num" }, d.predicted == null ? "—" : String(d.predicted))));

            fill(initialDiffBox, el("div", { class: "notice", style: "margin-bottom: 12px;" },
              el("strong", {}, `开战初值差异（共 ${diffs.length} 项）：`),
              el("table", { style: "margin-top: 6px; width: auto; min-width: 360px;" },
                el("tr", {}, el("th", {}, "单位"), el("th", {}, "字段"), el("th", { class: "num" }, "战报值"), el("th", { class: "num" }, "模拟初值")),
                diffRows)));
          } else {
            fill(initialDiffBox, el("div", { class: "chip rate-good", style: "display: inline-block; margin-bottom: 8px;" }, "开战初值：全部一致"));
          }
        }

        const replayBox = el("div");
        mountReplay(replayBox, rep, { title: currentBattle });
        fill(battleBody, initialDiffBox, replayBox);
      } else if (activeTab === "samples") {
        const samplesRes = await api.trialSamples(name);
        if (token !== renderToken || !c.isConnected) return;
        const box = el("div");
        renderSamplesTab(box, name, samplesRes.samples || []);
        fill(contentBox, box);
      }
    } catch (err) {
      if (token !== renderToken || !c.isConnected) return;
      console.error(err);
      showError(contentBox, err);
    }
  }

  await switchTab(activeTab, currentBattle);
}
