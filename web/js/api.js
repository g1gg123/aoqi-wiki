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

export const api = {
  runs: () => getJSON("/api/runs"),
  summary: (run) => getJSON("/api/summary?run=" + q(run)),
  compare: (a, b) => getJSON("/api/compare?a=" + q(a) + "&b=" + q(b)),
  replay: (path) => getJSON("/api/replay?path=" + q(path)),
  catalog: () => getJSON("/api/catalog"),
  presets: () => getJSON("/api/presets"),
  plugins: (kind) => getJSON("/api/plugins?kind=" + q(kind)),
  heroSkills: () => getJSON("/api/hero-skills"),
  elementSkills: () => getJSON("/api/element-skills"),
  summon: (owner) => getJSON("/api/summon?owner=" + q(owner)),
  unitPreview: (raceId) => getJSON("/api/unit-preview?race_id=" + q(raceId)),
  roster: () => getJSON("/api/roster"),
  captures: () => getJSON("/api/captures"),
  opponents: (pcap, port) => getJSON("/api/opponents?pcap=" + q(pcap) + (port ? "&port=" + q(port) : "")),
  simBattle: (run, i) => getJSON("/api/sim-battle?run=" + q(run) + "&i=" + q(i)),
  simRuns: () => getJSON("/api/sim-runs"),
  simSummary: (run) => getJSON("/api/sim-summary?run=" + q(run)),
  lineups: () => getJSON("/api/lineups"),
  saveLineups: (data) => postJSON("/api/lineups", data),
  decodeCode: (code) => postJSON("/api/formation/decode", { code }),
  encodeCode: (formation) => postJSON("/api/formation/encode", { formation }),
  simulate: (body) => postJSON("/api/simulate", body),
};
