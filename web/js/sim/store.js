// 试用模拟器当前状态：内存为准，镜像到 localStorage（读写失败不影响使用）
// 兼容策略（P08/V23）：缺新字段按旧版本默认处理；未知字段原样保留；坏数据留下可见诊断，不静默丢精灵或字段。
import { emptySide, normalizeSide, syncPvpCode } from "./side.js";
import { TRIAL_SCENE } from "./consts.js";

const KEY = "aoqi-sim-state";
const MAX_REQUESTS = 20;
let storage = null;
try { storage = window.localStorage; } catch (e) { storage = null; }
let loadWarnings = [];
let state = load();

function defaults() {
  return { scene: TRIAL_SCENE, n: 10, seed: null, left: emptySide(), right: emptySide(), lastRequests: {} };
}

function load() {
  const out = defaults();
  loadWarnings = [];
  let raw = null;
  try { raw = storage ? storage.getItem(KEY) : null; } catch (e) { raw = null; loadWarnings.push("读不到 localStorage（" + (e && e.message ? e.message : e) + "），本次改动只留在内存"); }
  if (!raw) return out;
  let data = null;
  try { data = JSON.parse(raw); } catch (e) {
    loadWarnings.push("localStorage 里的存档不是合法 JSON，已按默认状态处理（旧内容保留在浏览器里，未被覆盖）");
    return out;
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    loadWarnings.push("localStorage 里的存档不是对象，已按默认状态处理");
    return out;
  }
  // 未知顶层字段原样保留
  for (const [k, v] of Object.entries(data)) if (!(k in out)) out[k] = v;
  if (typeof data.scene === "string") out.scene = data.scene;
  if (Number.isInteger(data.n) && data.n >= 1 && data.n <= 200) out.n = data.n;
  if (Number.isInteger(data.seed)) out.seed = data.seed;
  const bad = [];
  for (const key of ["left", "right"]) {
    if (data[key] !== undefined && (!data[key] || typeof data[key] !== "object")) bad.push(key === "left" ? "左阵" : "右阵");
    out[key] = syncPvpCode(normalizeSide(data[key]));
  }
  if (bad.length) loadWarnings.push(bad.join("、") + "的存档结构不合法，已按空阵容处理（其余字段保留）");
  if (data.lastRequests && typeof data.lastRequests === "object") out.lastRequests = data.lastRequests;
  return out;
}

function save() {
  try { if (storage) storage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* 存不了就只留在内存 */ }
}

export const getState = () => state;
export const getLoadWarnings = () => loadWarnings.slice();

export function setState(patch) {
  const next = Object.assign({}, state, patch);
  // PVP 阵容：`pvp.code` 始终镜像当前 formation，运行按代码解码时不会用到过期布阵（F01）
  if ("left" in patch) next.left = syncPvpCode(normalizeSide(patch.left));
  if ("right" in patch) next.right = syncPvpCode(normalizeSide(patch.right));
  state = next;
  save();
}

export const sideOf = (team) => (team === 0 ? state.left : state.right);
export const setSide = (team, side) => setState(team === 0 ? { left: side } : { right: side });

export function rememberRequest(run, body) {
  const entries = Object.entries(state.lastRequests).concat([[run, body]]).slice(-MAX_REQUESTS);
  setState({ lastRequests: Object.fromEntries(entries) });
}

export const requestOf = (run) => state.lastRequests[run] || null;

export function _resetForTest(fake) {
  storage = fake;
  state = load();
}
