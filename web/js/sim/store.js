// 试用模拟器当前状态：内存为准，镜像到 localStorage（读写失败不影响使用）
import { emptySide, normalizeSide } from "./side.js";
import { TRIAL_SCENE } from "./consts.js";

const KEY = "aoqi-sim-state";
const MAX_REQUESTS = 20;
let storage = null;
try { storage = window.localStorage; } catch (e) { storage = null; }
let state = load();

function defaults() {
  return { scene: TRIAL_SCENE, n: 10, seed: null, left: emptySide(), right: emptySide(), lastRequests: {} };
}

function load() {
  const out = defaults();
  let raw = null;
  try { raw = storage ? storage.getItem(KEY) : null; } catch (e) { raw = null; }
  if (!raw) return out;
  let data = null;
  try { data = JSON.parse(raw); } catch (e) { return out; }
  if (!data || typeof data !== "object") return out;
  if (typeof data.scene === "string") out.scene = data.scene;
  if (Number.isInteger(data.n) && data.n >= 1 && data.n <= 200) out.n = data.n;
  if (Number.isInteger(data.seed)) out.seed = data.seed;
  out.left = normalizeSide(data.left);
  out.right = normalizeSide(data.right);
  if (data.lastRequests && typeof data.lastRequests === "object") out.lastRequests = data.lastRequests;
  return out;
}

function save() {
  try { if (storage) storage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* 存不了就只留在内存 */ }
}

export const getState = () => state;

export function setState(patch) {
  const next = Object.assign({}, state, patch);
  if ("left" in patch) next.left = normalizeSide(patch.left);
  if ("right" in patch) next.right = normalizeSide(patch.right);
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
