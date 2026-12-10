// 接口封装：失败时抛 ApiError（带中文原因、HTTP 状态码与后端给出的逐条原因 details）
export class ApiError extends Error {
  constructor(message, status, details) {
    super(message);
    this.status = status;
    this.details = Array.isArray(details) ? details : [];
  }
}

async function parse(res) {
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON 响应 */ }
  if (!res.ok) {
    throw new ApiError((data && data.error) || ("请求失败：HTTP " + res.status), res.status, data && data.details);
  }
  return data;
}

export async function getJSON(path) {
  return parse(await fetch(path, { cache: "no-store" }));
}

export async function postJSON(path, body) {
  return parse(await fetch(path, {
    method: "POST", cache: "no-store",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }));
}

const q = encodeURIComponent;

// 对象 → 查询串（数组用逗号连接；null/undefined/空串跳过；对象值按 JSON 编码）
function query(params) {
  const parts = [];
  for (const [k, v] of Object.entries(params || {})) {
    if (v === null || v === undefined || v === "") continue;
    const text = Array.isArray(v) ? v.join(",") : (typeof v === "object" ? JSON.stringify(v) : String(v));
    if (text === "") continue;
    parts.push(q(k) + "=" + q(text));
  }
  return parts.length ? "?" + parts.join("&") : "";
}

export const api = {
  runs: () => getJSON("/api/runs"),
  summary: (run) => getJSON("/api/summary?run=" + q(run)),
  compare: (a, b) => getJSON("/api/compare?a=" + q(a) + "&b=" + q(b)),
  replay: (path) => getJSON("/api/replay?path=" + q(path)),
  catalog: (params) => getJSON("/api/catalog" + query(params)),
  presets: () => getJSON("/api/presets"),
  plugins: (kind) => getJSON("/api/plugins?kind=" + q(kind)),
  heroSkills: () => getJSON("/api/hero-skills"),
  skillNames: (ids) => getJSON("/api/skill-names?ids=" + q(ids.join(","))),
  // 当前上阵的合法英雄技候选（后端按 lineup.hero_candidates 从整个图鉴判定，不限 [灵初] 记录）
  heroCandidates: (params) => getJSON("/api/hero-candidates" + query(params)),
  elementSkills: () => getJSON("/api/element-skills"),
  summon: (owner) => getJSON("/api/summon?owner=" + q(owner)),
  carry: (owner) => getJSON("/api/carry?owner=" + q(owner)),
  progression: (raceId, params) => getJSON("/api/progression" + query(Object.assign({ race_id: raceId }, params || {}))),
  // 兼容旧调用 unitPreview(raceId)，也接受完整单位上下文对象（race_id/team/slot/role/base_race_id/progression/scheme/extras）
  unitPreview: (params) => (params && typeof params === "object"
    ? getJSON("/api/unit-preview" + query(params))
    : getJSON("/api/unit-preview?race_id=" + q(params))),
  roster: () => getJSON("/api/roster"),
  captures: () => getJSON("/api/captures"),
  arenaIndex: () => getJSON("/api/arena/index"),
  arenaTask: (task, file) => getJSON("/api/arena/task" + query(Object.assign({ task }, file ? { file } : {}))),
  arenaDefend: (task, params) => getJSON("/api/arena/defend" + query(Object.assign({ task }, params || {}))),
  // 守阵详情的官方配置（加成文字/技能名称/逐只配置）：只在需要时按需加载官方资源
  arenaDefendConfig: (task, params) => getJSON("/api/arena/defend-config" + query(Object.assign({ task }, params || {}))),
  // 排位防御之力名称表（榜单「防御之力」列）：按需加载官方资源，不可用时 503
  arenaQcBuffs: () => getJSON("/api/arena/qc-buffs"),
  // 抓取任务：网页发起（会弹 UAC）→ 提权跑 run_job.py → 状态与日志尾部
  arenaJobs: () => getJSON("/api/arena/jobs"),
  arenaJobLog: (id, lines) => getJSON("/api/arena/jobs/log" + query({ id, lines })),
  arenaJobStart: (body) => postJSON("/api/arena/jobs/start", body),
  // 背包与仓库更新任务（更新数据页的工具卡 2）：提权跑 tools/roster/run_job.py，窗口可见
  rosterJobs: () => getJSON("/api/roster/jobs"),
  rosterJobLog: (id, lines) => getJSON("/api/roster/jobs/log" + query({ id, lines })),
  rosterJobStart: (body) => postJSON("/api/roster/jobs/start", body),
  // 背包与仓库内存自动同步（方案 C）：只读内存、免管理员；state 不触发扫描，scan 带 3 秒硬超时
  rosterLive: () => getJSON("/api/roster/live"),
  rosterLiveStart: (body) => postJSON("/api/roster/live/start", body || {}),
  rosterLiveStop: (body) => postJSON("/api/roster/live/stop", body || {}),
  rosterLiveScan: (body) => postJSON("/api/roster/live/scan", body || {}),
  // 新精灵头像：status 只读文件（不加载官方资源、绝不触发同步）；sync 查运行状态；start 起后台补齐
  avatarStatus: () => getJSON("/api/avatar/status"),
  avatarSync: (id) => getJSON("/api/avatar/sync" + query({ job: id })),
  avatarSyncLog: (id, lines) => getJSON("/api/avatar/sync/log" + query({ id, lines })),
  avatarSyncStart: (body) => postJSON("/api/avatar/sync/start", body || {}),
  // 新精灵检测与一键自动建模（档位 A）：status 只读文件（不加载官方资源、绝不启动任务）；
  // modelJob/modelLog 是任务状态与日志尾部；scan/build 起后台任务（不需要管理员）；
  // reload 清缓存并重载插件注册表（自动建模后的手动按钮）
  modelStatus: () => getJSON("/api/model/status"),
  modelJob: (jobId) => getJSON("/api/model/sync" + query({ job: jobId })),
  modelLog: (id, lines) => getJSON("/api/model/sync/log" + query({ id, lines })),
  startModelScan: (body) => postJSON("/api/model/scan/start", body || {}),
  startModelBuild: (body) => postJSON("/api/model/build/start", body || {}),
  reloadModel: () => postJSON("/api/model/reload", {}),
  // 守阵精灵出场统计：task = 7 个任务之一或 all；group = base（按本体）/ race（按记录 raceId）
  arenaStats: (task, group, file) => getJSON("/api/arena/stats" + query(Object.assign({ task, group },
    file ? { file } : {}))),
  // 实时对手（#/live）：只读采集游戏下行的对手阵容消息；开始/停止监听、单条详情与逐只配置
  liveState: () => getJSON("/api/live/state"),
  liveStart: (body) => postJSON("/api/live/start", body || {}),
  liveStop: (body) => postJSON("/api/live/stop", body || {}),
  liveDetail: (key) => getJSON("/api/live/detail?key=" + q(key)),
  liveConfig: (key) => getJSON("/api/live/config?key=" + q(key)),
  opponents: (pcap, port) => getJSON("/api/opponents?pcap=" + q(pcap) + (port ? "&port=" + q(port) : "")),
  simBattle: (run, i) => getJSON("/api/sim-battle?run=" + q(run) + "&i=" + q(i)),
  simRuns: () => getJSON("/api/sim-runs"),
  simSummary: (run) => getJSON("/api/sim-summary?run=" + q(run)),
  lineups: () => getJSON("/api/lineups"),
  saveLineups: (data) => postJSON("/api/lineups", data),
  decodeCode: (code) => postJSON("/api/formation/decode", { code }),
  // affix：阵型加成档位（该方 side.affix）；给了就用它，没给就用 formation.a
  encodeCode: (formation, affix) => postJSON("/api/formation/encode",
    affix === undefined || affix === null ? { formation } : { formation, affix }),
  simulate: (body) => postJSON("/api/simulate", body),
  trialInspect: (body) => postJSON("/api/trial-replay/inspect", body),
  trialMatch: (body) => postJSON("/api/trial-replay/match", body),
  trialRun: (body) => postJSON("/api/trial-replay/run", body),
  trialRerun: (body) => postJSON("/api/trial-replay/rerun", body),
  trialStudies: () => getJSON("/api/trial-replays"),
  trialSamples: (study, params) => getJSON("/api/trial-replay/samples" + query(Object.assign({ study, format: "json" }, params || {}))),
  trialLineup: (study) => getJSON("/api/trial-replay/lineup?study=" + q(study)),
  // PVP 基准导出（#/pvp-export）：状态、记录列表/详情/人工补录、live/watch 控制、导入、同步校准、守阵候选
  pvpStatus: () => getJSON("/api/pvp-export/status"),
  pvpRecords: (params) => getJSON("/api/pvp-export/records" + query(params)),
  pvpRecord: (key, params) => getJSON("/api/pvp-export/records/" + q(key) + query(params)),
  pvpRecordPatch: (key, body) => postJSON("/api/pvp-export/records/" + q(key) + "/patch", body || {}),
  pvpLiveStart: (body) => postJSON("/api/pvp-export/live/start", body || {}),
  pvpLiveStop: () => postJSON("/api/pvp-export/live/stop", {}),
  pvpWatchStart: (body) => postJSON("/api/pvp-export/watch/start", body || {}),
  pvpWatchStop: () => postJSON("/api/pvp-export/watch/stop", {}),
  pvpImport: (body) => postJSON("/api/pvp-export/import", body || {}),
  pvpSyncCalibration: (body) => postJSON("/api/pvp-export/sync-calibration", body || {}),
  pvpCaptureDefenders: (params) => getJSON("/api/pvp-export/capture-defenders" + query(params)),
  // 我方出战阵型码（推荐页「复制阵型代码」/ 布阵器「导入」时静默上报；live 采集据此核验后自动绑定）
  reportActiveAttackCode: (body) => postJSON("/api/pvp/active-attack-code", body || {}),
  activeAttackCode: () => getJSON("/api/pvp/active-attack-code"),
};
