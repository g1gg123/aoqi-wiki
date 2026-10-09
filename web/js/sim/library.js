// 精灵库：灵初图鉴（含白板）或 PVP 背包；搜索、属性/职业筛选、翻页
import { api } from "../api.js";
import { el, shortName } from "../util.js";
import { ELEMENTS, jobLabel } from "./consts.js";

const PAGE = 20;
let catalogCache = null;

export async function loadCatalog() {
  if (!catalogCache) catalogCache = (await api.catalog()).pets;
  return catalogCache;
}

export async function createLibrary(container, opts) {
  const o = opts || {};
  const pets = o.roster ? null : await loadCatalog();
  const st = { text: "", element: "", job: "", whiteboardOnly: false, hideNoTemplate: true, page: 0 };
  const listBox = el("div", { class: "sim-lib-list" });
  const pager = el("div", { class: "controls" });

  const jobs = pets ? [...new Set(pets.map((p) => p.job).filter(Boolean))].sort() : [];
  const search = el("input", { type: "search", placeholder: "输入汉字搜索精灵", oninput: (e) => { st.text = e.target.value.trim(); st.page = 0; draw(); } });
  const filters = pets ? el("div", { class: "controls" },
    el("select", { onchange: (e) => { st.element = e.target.value; st.page = 0; draw(); } },
      el("option", { value: "" }, "全部属性"), Object.entries(ELEMENTS).map(([k, v]) => el("option", { value: k }, v))),
    el("select", { onchange: (e) => { st.job = e.target.value; st.page = 0; draw(); } },
      el("option", { value: "" }, "全部职业"), jobs.map((j) => el("option", { value: j }, jobLabel(j)))),
    el("label", {}, el("input", { type: "checkbox", onchange: (e) => { st.whiteboardOnly = e.target.checked; st.page = 0; draw(); } }), "只看白板"),
    el("label", {}, el("input", { type: "checkbox", checked: true, onchange: (e) => { st.hideNoTemplate = e.target.checked; st.page = 0; draw(); } }), "隐藏无模板")) : null;

  function items() {
    if (o.roster) {
      return o.roster.filter((p) => !st.text || String(p.name || "").includes(st.text))
        .map((p) => ({ key: p.instance_id, label: shortName(p.name), sub: "战斗力 " + (p.power_max || "—"), pick: { race_id: p.race_id, instance_id: p.instance_id, name: p.name } }));
    }
    return pets.filter((p) => (!st.text || shortName(p.name).includes(st.text))
        && (!st.element || p.element === st.element) && (!st.job || p.job === st.job)
        && (!st.whiteboardOnly || p.is_whiteboard) && (!st.hideNoTemplate || p.has_template5 || p.is_whiteboard))
      .map((p) => ({ key: p.race_id, label: p.is_whiteboard ? "白板精英" : shortName(p.name), sub: (ELEMENTS[p.element] || "") + " " + jobLabel(p.job),
        noTemplate: !p.has_template5 && !p.is_whiteboard, pick: p }));
  }

  function draw() {
    const all = items();
    const pages = Math.max(1, Math.ceil(all.length / PAGE));
    st.page = Math.min(st.page, pages - 1);
    listBox.replaceChildren(...all.slice(st.page * PAGE, st.page * PAGE + PAGE).map((it) =>
      el("div", { class: "sim-lib-item", title: String(it.key), onclick: () => o.onPick && o.onPick(it.pick) },
        el("div", {}, it.label, it.noTemplate ? el("span", { class: "badge" }, "无模板") : null),
        el("div", { class: "muted" }, it.sub))));
    if (!all.length) listBox.append(el("div", { class: "muted" }, "没有符合条件的精灵"));
    pager.replaceChildren(
      el("button", { onclick: () => { if (st.page > 0) { st.page -= 1; draw(); } } }, "◀"),
      el("span", {}, (st.page + 1) + " / " + pages + "（共 " + all.length + " 只）"),
      el("button", { onclick: () => { if (st.page < pages - 1) { st.page += 1; draw(); } } }, "▶"));
  }

  container.replaceChildren(...[search, filters, listBox, pager].filter(Boolean));
  draw();
  return { refresh: draw };
}
