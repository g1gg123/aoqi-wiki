// 只读接口封装：失败时抛出带中文原因的错误
export async function getJSON(path) {
  const res = await fetch(path, { cache: "no-store" });
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON 响应 */ }
  if (!res.ok) throw new Error((data && data.error) || ("请求失败：HTTP " + res.status));
  return data;
}

export const api = {
  runs: () => getJSON("/api/runs"),
  summary: (run) => getJSON("/api/summary?run=" + encodeURIComponent(run)),
  compare: (a, b) => getJSON("/api/compare?a=" + encodeURIComponent(a) + "&b=" + encodeURIComponent(b)),
  replay: (path) => getJSON("/api/replay?path=" + encodeURIComponent(path)),
};
