// 试用回放首页：向导（选战报、选布阵与检查对号、运行）与已有研究列表。
import { api } from "../api.js";
import { el, fill, fmt, pct, rateClass, showError } from "../util.js";

const MAX_UPLOAD_FILES = 20;
const MAX_UPLOAD_BYTES = 32 * 1024 * 1024;
const NAME_RE = /^[一-龥A-Za-z0-9_-]{1,60}$/;

function defaultStudyName() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`;
}

function readBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = String(reader.result || "");
      const comma = res.indexOf(",");
      resolve(comma >= 0 ? res.slice(comma + 1) : res);
    };
    reader.onerror = () => reject(new Error("读取本地文件失败：" + file.name));
    reader.readAsDataURL(file);
  });
}

function roleLabel(role) {
  if (role === "main") return "主精灵";
  if (role === "link") return "契约召唤";
  if (role === "servant") return "神使";
  if (role === "companion") return "伴生";
  return role || "—";
}

export async function render(c) {
  let stagingToken = null;
  let inspectedFiles = [];
  let selectedBattleKeys = new Set();
  let lineupsData = null;
  let matchResults = null;
  let hasMatchProblems = false;

  const msgBox = el("div");

  // 向导容器
  const wizardBox = el("div", { class: "trial-wizard", style: "background: var(--panel); border: 1px solid var(--line); padding: 16px; margin-bottom: 24px;" });
  const step1Box = el("div", { class: "trial-step" });
  const step2Box = el("div", { class: "trial-step", style: "margin-top: 16px;" });
  const step3Box = el("div", { class: "trial-step", style: "margin-top: 16px;" });

  fill(wizardBox,
    el("h2", { style: "margin-top: 0;" }, "新建试用回放研究"),
    step1Box, step2Box, step3Box);

  // 研究列表容器
  const studiesBox = el("div", { class: "trial-studies-list" });

  fill(c, msgBox, wizardBox, studiesBox);

  // ----------------------------------------------------
  // 读取已保存阵容数据与 capture 列表
  let captureList = [];
  try {
    const caps = await api.captures();
    captureList = caps.files || [];
  } catch (err) {
    // 抓包目录不可用时保持空数组
  }
  if (!c.isConnected) return;

  try {
    lineupsData = await api.lineups();
  } catch (err) {
    lineupsData = { left: [null, null, null, null, null], right: [null, null, null, null, null] };
  }
  if (!c.isConnected) return;

  // ----------------------------------------------------
  // 第 1 步：选择战报文件
  const fileInput = el("input", { type: "file", multiple: true, accept: ".json,.pcapng" });
  const captureSelectBox = el("div", { class: "chips", style: "margin: 6px 0;" });
  const selectedCaptures = new Set();

  captureList.forEach((cap) => {
    const chip = el("span", {
      class: "chip",
      onclick: () => {
        if (selectedCaptures.has(cap.name)) {
          selectedCaptures.delete(cap.name);
          chip.classList.remove("active");
        } else {
          selectedCaptures.add(cap.name);
          chip.classList.add("active");
        }
      },
    }, cap.name);
    captureSelectBox.append(chip);
  });

  const inspectBtn = el("button", {
    onclick: async () => {
      fill(msgBox);
      const files = Array.from(fileInput.files || []);
      const captures = Array.from(selectedCaptures);
      const totalCount = files.length + captures.length;

      if (totalCount === 0) {
        showError(msgBox, "请至少选择一个本地战报文件（JSON/pcapng）或抓包文件");
        return;
      }
      if (totalCount > MAX_UPLOAD_FILES) {
        showError(msgBox, `每次最多上传或选择 ${MAX_UPLOAD_FILES} 个文件（当前选了 ${totalCount} 个）`);
        return;
      }

      let totalBytes = 0;
      for (const f of files) totalBytes += f.size;
      if (totalBytes > MAX_UPLOAD_BYTES) {
        const mb = (totalBytes / 1024 / 1024).toFixed(1);
        showError(msgBox, `上传文件总大小不能超过 32 MB（当前为 ${mb} MB）`);
        return;
      }

      inspectBtn.disabled = true;
      inspectBtn.textContent = "正在读取战报…";
      try {
        const filePayloads = [];
        for (const f of files) {
          const b64 = await readBase64(f);
          filePayloads.push({ name: f.name, data: b64 });
        }
        const res = await api.trialInspect({ files: filePayloads, captures });
        stagingToken = res.token;
        inspectedFiles = res.files || [];
        selectedBattleKeys.clear();

        // 默认勾选所有可用的场次
        for (const f of inspectedFiles) {
          for (const b of f.battles || []) {
            if (b.selectable) {
              selectedBattleKeys.add(b.key);
            }
          }
        }
        renderStep1();
        renderStep2();
      } catch (err) {
        showError(msgBox, err);
      } finally {
        inspectBtn.disabled = false;
        inspectBtn.textContent = "读取战报";
      }
    },
  }, "读取战报");

  const battlesTableBox = el("div", { class: "scroll", style: "margin-top: 8px;" });

  function renderStep1() {
    const rows = [];
    let fileIdx = 0;
    for (const f of inspectedFiles) {
      if (f.error) {
        rows.push(el("tr", { class: "rate-bad" },
          el("td", {}, "—"),
          el("td", {}, f.name),
          el("td", { colspan: 4 }, `文件错误：${f.error}`)));
        continue;
      }
      for (const b of f.battles || []) {
        const isChecked = selectedBattleKeys.has(b.key);
        const cb = el("input", {
          type: "checkbox",
          checked: isChecked,
          disabled: !b.selectable,
          onchange: (e) => {
            if (e.target.checked) selectedBattleKeys.add(b.key);
            else selectedBattleKeys.delete(b.key);
            renderStep2();
          },
        });
        rows.push(el("tr", {},
          el("td", {}, cb),
          el("td", {}, f.name),
          el("td", {}, b.battle_id || `第 ${b.index} 场`),
          el("td", { class: "num" }, fmt(b.units)),
          el("td", { class: "num" }, fmt(b.records)),
          el("td", {}, b.selectable ? el("span", { class: "pos" }, "可用") : el("span", { class: "neg" }, b.reason || "不可用"))));
      }
      fileIdx++;
    }

    if (rows.length) {
      fill(battlesTableBox, el("table", {},
        el("tr", {},
          el("th", {}, "选"), el("th", {}, "文件"), el("th", {}, "战报 ID / 序号"),
          el("th", { class: "num" }, "初始单位数"), el("th", { class: "num" }, "行动记录数"), el("th", {}, "状态")),
        rows));
    } else {
      fill(battlesTableBox);
    }

    fill(step1Box,
      el("h3", {}, "第 1 步：选择战报文件"),
      el("div", {}, "本地文件（.json / .pcapng）：", fileInput),
      captureList.length ? el("div", { style: "margin-top: 6px;" },
        el("span", { class: "muted" }, "或从 capture/ 目录选择抓包："), captureSelectBox) : null,
      el("div", { style: "margin-top: 8px;" }, inspectBtn),
      battlesTableBox);
  }

  // ----------------------------------------------------
  // 第 2 步：选择布阵与检查对号
  let leftSlotIdx = 0;
  let rightSlotIdx = 0;
  let swapSides = false;

  // 查找第一个非空槽
  if (lineupsData) {
    const lFirst = (lineupsData.left || []).findIndex((s) => s && s.formation && s.formation.ps && s.formation.ps.length > 0);
    if (lFirst >= 0) leftSlotIdx = lFirst;
    const rFirst = (lineupsData.right || []).findIndex((s) => s && s.formation && s.formation.ps && s.formation.ps.length > 0);
    if (rFirst >= 0) rightSlotIdx = rFirst;
  }

  const matchTableBox = el("div", { style: "margin-top: 8px;" });

  function renderStep2() {
    if (!stagingToken || selectedBattleKeys.size === 0) {
      fill(step2Box,
        el("h3", {}, "第 2 步：选择布阵并检查对号"),
        el("div", { class: "muted" }, "请先在第 1 步读取战报并勾选至少一场有效战报。"));
      renderStep3();
      return;
    }

    const leftOptions = (lineupsData.left || []).map((s, i) => {
      const isEmpty = !s || !s.formation || !s.formation.ps || s.formation.ps.length === 0;
      const label = isEmpty ? `空槽 ${i + 1}` : `${i + 1} 号槽（${s.formation.ps.length} 只精灵）`;
      return el("option", { value: i, disabled: isEmpty, selected: i === leftSlotIdx }, label);
    });

    const rightOptions = (lineupsData.right || []).map((s, i) => {
      const isEmpty = !s || !s.formation || !s.formation.ps || s.formation.ps.length === 0;
      const label = isEmpty ? `空槽 ${i + 1}` : `${i + 1} 号槽（${s.formation.ps.length} 只精灵）`;
      return el("option", { value: i, disabled: isEmpty, selected: i === rightSlotIdx }, label);
    });

    const leftSelect = el("select", {
      onchange: (e) => {
        leftSlotIdx = parseInt(e.target.value, 10);
        matchResults = null;
        renderStep2();
      },
    }, leftOptions);

    const rightSelect = el("select", {
      onchange: (e) => {
        rightSlotIdx = parseInt(e.target.value, 10);
        matchResults = null;
        renderStep2();
      },
    }, rightOptions);

    const swapCheckbox = el("input", {
      type: "checkbox",
      checked: swapSides,
      onchange: (e) => {
        swapSides = e.target.checked;
        matchResults = null;
        renderStep2();
      },
    });

    const matchBtn = el("button", {
      onclick: async () => {
        fill(msgBox);
        const keys = Array.from(selectedBattleKeys);
        if (!keys.length) {
          showError(msgBox, "请勾选至少一场战报");
          return;
        }
        const leftSide = lineupsData.left[leftSlotIdx];
        const rightSide = lineupsData.right[rightSlotIdx];
        if (!leftSide || !rightSide) {
          showError(msgBox, "所选布阵槽为空，请先在布阵器中布阵保存");
          return;
        }

        matchBtn.disabled = true;
        matchBtn.textContent = "正在检查对号…";
        try {
          const res = await api.trialMatch({
            token: stagingToken,
            keys,
            left: leftSide,
            right: rightSide,
            swap: swapSides,
          });
          matchResults = res.battles || [];
          hasMatchProblems = matchResults.some((b) => (b.problems && b.problems.length > 0) || b.error);
          drawMatchTables();
          renderStep3();
        } catch (err) {
          showError(msgBox, err);
        } finally {
          matchBtn.disabled = false;
          matchBtn.textContent = "检查对号";
        }
      },
    }, "检查对号");

    fill(step2Box,
      el("h3", {}, "第 2 步：选择布阵并检查对号"),
      el("div", { style: "display: flex; flex-wrap: wrap; gap: 12px; align-items: center;" },
        el("label", {}, "左阵：", leftSelect),
        el("label", {}, "右阵：", rightSelect),
        el("label", {}, swapCheckbox, " 交换左右（战报队 0 ↔ 右阵，队 1 ↔ 左阵）"),
        matchBtn),
      matchTableBox);

    drawMatchTables();
    renderStep3();
  }

  function drawMatchTables() {
    if (!matchResults) {
      fill(matchTableBox);
      return;
    }

    const battleBlocks = [];
    for (const b of matchResults) {
      const bHead = el("h4", { style: "margin: 8px 0 4px;" }, `战报：${b.battle_id || b.key}`);
      const errsBox = el("div");
      if (b.error) {
        fill(errsBox, el("div", { class: "error" }, b.error));
      }

      if (b.problems && b.problems.length) {
        fill(errsBox, el("div", { class: "error" },
          el("strong", {}, "对号发现问题（需在布阵器中修改一致后方可运行）："),
          el("ul", {}, b.problems.map((p) => el("li", {}, p))),
          el("div", { style: "margin-top: 6px;" },
            el("a", { href: "#/sim/edit?side=0", class: "btn chip" }, "去左阵修改"), " ",
            el("a", { href: "#/sim/edit?side=1", class: "btn chip" }, "去右阵修改"))));
      }

      const rows = (b.rows || []).map((r) => {
        let cls = "rate-none";
        if (r.status === "一致") cls = "rate-good";
        else if (r.status === "伴生") cls = "rate-mid";
        else if (["缺少", "多余", "冲突"].includes(r.status)) cls = "rate-bad";

        return el("tr", { class: cls },
          el("td", {}, r.status),
          el("td", {}, r.team === 0 ? "左队 (0)" : (r.team === 1 ? "右队 (1)" : String(r.team))),
          el("td", { class: "num" }, r.slot != null ? `${r.slot} 号格` : "—"),
          el("td", {}, roleLabel(r.role)),
          el("td", {}, r.name || "—"),
          el("td", {}, r.lineup_race != null ? String(r.lineup_race) : "—"),
          el("td", {}, r.report_race != null ? String(r.report_race) : "—"),
          el("td", {}, r.reason || "—"));
      });

      const table = el("div", { class: "scroll" },
        el("table", {},
          el("tr", {},
            el("th", {}, "状态"), el("th", {}, "阵营"), el("th", { class: "num" }, "格子"),
            el("th", {}, "角色"), el("th", {}, "名称"), el("th", {}, "布阵种族"),
            el("th", {}, "战报种族"), el("th", {}, "原因/说明")),
          rows.length ? rows : el("tr", {}, el("td", { colspan: 8, class: "muted" }, "暂无单位对号明细"))));

      battleBlocks.push(el("div", { style: "margin-top: 10px; border-top: 1px dashed var(--line); padding-top: 6px;" },
        bHead, errsBox, table));
    }

    fill(matchTableBox, battleBlocks);
  }

  // ----------------------------------------------------
  // 第 3 步：运行
  const nameInput = el("input", {
    type: "text",
    value: defaultStudyName(),
    style: "width: 220px;",
    placeholder: "研究名称",
  });

  const runBtn = el("button", {
    disabled: true,
    onclick: async () => {
      fill(msgBox);
      const name = nameInput.value.trim();
      if (!name) {
        showError(msgBox, "请填写研究名称");
        return;
      }
      if (!NAME_RE.test(name) || name.startsWith("_")) {
        showError(msgBox, "研究名只允许中文、字母、数字、-、_（1–60 个字符，且首字符不能是 _）");
        return;
      }

      runBtn.disabled = true;
      runBtn.textContent = "正在构建并重放…";
      try {
        const res = await api.trialRun({
          token: stagingToken,
          keys: Array.from(selectedBattleKeys),
          left: lineupsData.left[leftSlotIdx],
          right: lineupsData.right[rightSlotIdx],
          swap: swapSides,
          name,
        });
        location.hash = `#/trial-replay/study?name=${encodeURIComponent(res.study.name)}`;
      } catch (err) {
        showError(msgBox, err);
        runBtn.disabled = false;
        runBtn.textContent = "运行";
      }
    },
  }, "运行");

  function renderStep3() {
    const canRun = stagingToken && selectedBattleKeys.size > 0 && matchResults && !hasMatchProblems;
    runBtn.disabled = !canRun;

    fill(step3Box,
      el("h3", {}, "第 3 步：填写研究名称并运行"),
      el("div", { style: "display: flex; gap: 8px; align-items: center;" },
        "研究名称：", nameInput, runBtn,
        !canRun ? el("span", { class: "muted" }, "（对号全部一致且无冲突后方可运行）") : null));
  }

  renderStep1();
  renderStep2();

  // ----------------------------------------------------
  // 已有研究列表
  async function loadStudies() {
    fill(studiesBox, el("h2", {}, "已有试用回放研究"), el("div", { class: "muted" }, "加载研究列表中…"));
    try {
      const res = await api.trialStudies();
      const studies = res.studies || [];
      const pickedStudies = [];

      const compareBtn = el("button", {
        disabled: true,
        onclick: () => {
          if (pickedStudies.length === 2) {
            location.hash = `#/compare?a=${encodeURIComponent(`sim/web/trial-replays/${pickedStudies[0]}/battles`)}&b=${encodeURIComponent(`sim/web/trial-replays/${pickedStudies[1]}/battles`)}`;
          }
        },
      }, "对比所选两个研究");

      const updateCompareBtn = () => {
        compareBtn.disabled = pickedStudies.length !== 2;
      };

      const rows = studies.map((s) => {
        let codeStr = "—";
        if (s.code) {
          const parts = [];
          if (s.code.commit) parts.push(s.code.commit.slice(0, 7));
          if (s.code.dirty) parts.push("（含未提交改动）");
          if (s.code.reason) parts.push(`（${s.code.reason}）`);
          codeStr = parts.join(" ") || "—";
        }

        const cb = el("input", {
          type: "checkbox",
          onchange: (e) => {
            if (e.target.checked) pickedStudies.push(s.name);
            else {
              const idx = pickedStudies.indexOf(s.name);
              if (idx >= 0) pickedStudies.splice(idx, 1);
            }
            updateCompareBtn();
          },
        });

        // 重跑操作
        const rerunCodeBtn = el("button", {
          onclick: async () => {
            fill(msgBox);
            const newName = `${s.name}-重跑`;
            try {
              rerunCodeBtn.disabled = true;
              const res = await api.trialRerun({
                study: s.name,
                mode: "code",
                name: newName,
              });
              location.hash = `#/trial-replay/study?name=${encodeURIComponent(res.study.name)}`;
            } catch (err) {
              showError(msgBox, err);
              rerunCodeBtn.disabled = false;
            }
          },
        }, "用当前代码重跑");

        const rerunLineupBtn = el("button", {
          onclick: () => {
            // 弹出换布阵重跑的配置栏
            modalRow.style.display = modalRow.style.display === "none" ? "table-row" : "none";
          },
        }, "换布阵重跑");

        // 换布阵重跑内嵌表单
        const mLeftSelect = el("select", {},
          (lineupsData.left || []).map((x, i) =>
            el("option", { value: i, disabled: !x }, !x ? `空槽 ${i + 1}` : `${i + 1} 号槽`)));
        const mRightSelect = el("select", {},
          (lineupsData.right || []).map((x, i) =>
            el("option", { value: i, disabled: !x }, !x ? `空槽 ${i + 1}` : `${i + 1} 号槽`)));
        const mSwap = el("input", { type: "checkbox" });
        const mName = el("input", { type: "text", value: `${s.name}-换布阵`, style: "width: 180px;" });
        const mConfirmBtn = el("button", {
          onclick: async () => {
            fill(msgBox);
            const lIdx = parseInt(mLeftSelect.value, 10);
            const rIdx = parseInt(mRightSelect.value, 10);
            const lSide = (lineupsData.left || [])[lIdx];
            const rSide = (lineupsData.right || [])[rIdx];
            if (!lSide || !rSide) {
              showError(msgBox, "所选布阵槽为空");
              return;
            }
            try {
              mConfirmBtn.disabled = true;
              const res = await api.trialRerun({
                study: s.name,
                mode: "lineup",
                name: mName.value.trim(),
                left: lSide,
                right: rSide,
                swap: mSwap.checked,
              });
              location.hash = `#/trial-replay/study?name=${encodeURIComponent(res.study.name)}`;
            } catch (err) {
              showError(msgBox, err);
              mConfirmBtn.disabled = false;
            }
          },
        }, "确认重跑");

        const modalRow = el("tr", { style: "display: none; background: var(--bg);" },
          el("td", { colspan: 7, style: "padding: 8px 12px;" },
            el("div", { style: "display: flex; gap: 8px; align-items: center; flex-wrap: wrap;" },
              el("strong", {}, "换布阵重跑："),
              el("label", {}, "左阵：", mLeftSelect),
              el("label", {}, "右阵：", mRightSelect),
              el("label", {}, mSwap, " 交换左右"),
              el("label", {}, "新研究名：", mName),
              mConfirmBtn)));

        const mainTr = el("tr", {},
          el("td", {}, cb),
          el("td", {}, el("a", { href: `#/trial-replay/study?name=${encodeURIComponent(s.name)}` }, s.name)),
          el("td", { class: "num" }, fmt(s.battles) + (s.failed > 0 ? ` (失败 ${s.failed})` : "")),
          el("td", {}, s.created ? new Date(s.created).toLocaleString("zh-CN", { hour12: false }) : "—"),
          el("td", {}, codeStr),
          el("td", { class: "num " + (s.rate ? rateClass(s.rate.matched, s.rate.checked) : "rate-none") },
            s.rate && s.rate.checked ? pct(s.rate.matched, s.rate.checked) : "—"),
          el("td", { style: "display: flex; gap: 6px;" },
            el("a", { href: `#/trial-replay/study?name=${encodeURIComponent(s.name)}`, class: "btn chip" }, "查看"),
            rerunCodeBtn,
            rerunLineupBtn));

        return [mainTr, modalRow];
      });

      fill(studiesBox,
        el("div", { style: "display: flex; justify-content: space-between; align-items: baseline; margin: 18px 0 8px;" },
          el("h2", { style: "margin: 0;" }, "已有试用回放研究 ", el("span", { class: "muted" }, "（勾选两个后对比）")),
          compareBtn),
        el("div", { class: "scroll" },
          el("table", {},
            el("tr", {},
              el("th", {}, "选"), el("th", {}, "研究名称"), el("th", { class: "num" }, "场数"),
              el("th", {}, "创建时间"), el("th", {}, "代码版本"), el("th", { class: "num" }, "总一致率"),
              el("th", {}, "操作")),
            rows.length ? rows.flat() : el("tr", {}, el("td", { colspan: 7, class: "muted" }, "暂无保存的研究")))));
    } catch (err) {
      showError(studiesBox, err);
    }
  }

  await loadStudies();
}
