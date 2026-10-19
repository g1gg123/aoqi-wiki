// 更新数据页的纯函数自检（Node，不连网络、不读真实数据）：node web/js/data/jobs.selftest.mjs
// 只断言纯函数与文案；页面接线由 pages.selftest.mjs 用 DOM 桩跑真实模块。退出码 0 = 全部通过。
import { ARENA_HINT, ROSTER_HINT, TOOLS, doneText, mergeJobs, rosterRequest, runningOf,
  toolText } from "./jobs.js";

const failures = [];
let passed = 0;
function check(name, ok, extra) {
  if (ok) { passed += 1; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual));

const CODE = "AQ" + "合成".repeat(3) + "LEGEND";

// ---- 工具名与文案
eq("工具名 arena", toolText("arena"), "守阵抓取");
eq("工具名 roster", toolText("roster"), "背包更新");
eq("未知工具名原样", toolText("nope"), "nope");
eq("空工具名", toolText(null), "");
eq("TOOLS 两项", Object.keys(TOOLS).sort(), ["arena", "roster"]);
check("守阵提醒含 UAC 与大厅", ARENA_HINT.includes("UAC") && ARENA_HINT.includes("游戏已登录并停在大厅"));
check("守阵提醒含全量时长", ARENA_HINT.includes("35–50 分钟"));
check("背包提醒含 UAC", ROSTER_HINT.includes("UAC"));
check("背包提醒提示按回车", ROSTER_HINT.includes("按回车"));
check("背包提醒提示并入已有导出", ROSTER_HINT.includes("并入已有导出"));
check("背包提醒提示窗口不要关", ROSTER_HINT.includes("不要关掉"));

// ---- rosterRequest
eq("空表单", rosterRequest({}), { kind: "roster" });
eq("null 表单", rosterRequest(null), { kind: "roster" });
eq("只有空白不算代码", rosterRequest({ code: "   " }), { kind: "roster" });
eq("代码两端空白去掉", rosterRequest({ code: "\n " + CODE + " \t" }), { kind: "roster", code: CODE });
check("前缀不对给中文错误", Boolean(rosterRequest({ code: "XX" + CODE.slice(2) }).error));
check("后缀不对给中文错误", Boolean(rosterRequest({ code: CODE.slice(0, -6) }).error));
check("错误里说明可留空", rosterRequest({ code: "nope" }).error.includes("留空"));
check("非字符串代码按文本处理（格式不对就报错）",
  Boolean(rosterRequest({ code: 5 }).error));

// ---- mergeJobs
const ARENA_JOBS = {
  kinds: { pilot: "5 人试点", sweep_all: "全量" },
  jobs: [
    { job_id: "a-2", kind: "pilot", state: "已结束", started: 200, exit_code: 0 },
    { job_id: "a-1", kind: "sweep_all", state: "运行中", started: 100, exit_code: null },
  ],
  running: { job_id: "a-1" },
};
const ROSTER_JOBS = {
  kinds: { roster: "更新背包与仓库灵初精灵" },
  jobs: [{ job_id: "r-1", kind: "roster", state: "失败", started: 300, exit_code: 1,
    args: { kind: "roster", code: CODE } }],
  running: null,
};
const groups = [{ tool: "arena", kinds: ARENA_JOBS.kinds, jobs: ARENA_JOBS.jobs, running: ARENA_JOBS.running },
  { tool: "roster", kinds: ROSTER_JOBS.kinds, jobs: ROSTER_JOBS.jobs, running: null }];
const rows = mergeJobs(groups);
eq("合并后条数", rows.length, 3);
eq("按开始时间倒序", rows.map((row) => row.job.job_id), ["r-1", "a-2", "a-1"]);
eq("带上工具名", rows.map((row) => row.tool), ["roster", "arena", "arena"]);
eq("带上该工具的种类表", rows[0].kinds.roster, "更新背包与仓库灵初精灵");
eq("空输入", mergeJobs([]), []);
eq("null 输入", mergeJobs(null), []);
eq("缺 jobs 的组", mergeJobs([{ tool: "arena" }]), []);
eq("同开始时间按任务 id 稳定排序",
  mergeJobs([{ tool: "arena", jobs: [{ job_id: "b", started: 5 }, { job_id: "a", started: 5 }] }])
    .map((row) => row.job.job_id), ["a", "b"]);
eq("没有 started 的排最后",
  mergeJobs([{ tool: "arena", jobs: [{ job_id: "x" }, { job_id: "y", started: 1 }] }])
    .map((row) => row.job.job_id), ["y", "x"]);

// ---- runningOf
const running = runningOf(groups);
eq("运行中的工具", running && running.tool, "arena");
eq("运行中的任务", running && running.job.job_id, "a-1");
eq("运行中带上种类表", running && running.kinds.pilot, "5 人试点");
eq("都不在跑时返回 null", runningOf([{ tool: "arena", jobs: [], running: null }]), null);
eq("先看守阵再看背包", runningOf([
  { tool: "roster", jobs: [], running: { job_id: "r" } },
  { tool: "arena", jobs: [], running: { job_id: "a" } },
]).job.job_id, "r");
eq("空输入", runningOf([]), null);

// ---- doneText（刚跑完的横幅：只有退出码 0 才算完成）
eq("退出码 0 是完成", doneText({ finished: 1792400600, exit_code: 0 }), "更新完成，");
eq("退出码 2 是失败", doneText({ finished: 1792400600, exit_code: 2 }), "更新失败（退出码 2），");
eq("退出码 -1 是失败", doneText({ finished: 1792400600, exit_code: -1 }), "更新失败（退出码 -1），");
eq("有 finished 但没退出码也当失败", doneText({ finished: 1792400600, exit_code: null }),
  "更新失败（退出码 ?），");
eq("没 finished 是中断", doneText({ finished: null, exit_code: null }).startsWith("更新中断"), true);
eq("空任务是中断", doneText(null).startsWith("更新中断"), true);

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
