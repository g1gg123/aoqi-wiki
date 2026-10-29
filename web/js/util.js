// 通用小工具：建元素、数字格式、一致率着色
export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : String(c));
  }
  return node;
}

export function fmt(n) {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  if (typeof n !== "number") return String(n);
  return Number.isInteger(n) ? n.toLocaleString("zh-CN") : n.toLocaleString("zh-CN", { maximumFractionDigits: 4 });
}

export function pct(m, c) {
  return c ? (m / c * 100).toFixed(1) + "%" : "—";
}

export function rateClass(m, c) {
  if (!c) return "rate-none";
  const r = m / c;
  if (r >= 1) return "rate-full";
  if (r >= 0.95) return "rate-good";
  if (r >= 0.8) return "rate-mid";
  return "rate-bad";
}

export function shortName(name) {
  return String(name || "").replace(/^\[灵初\]/, "");
}

export function showError(container, err) {
  // ApiError 可能带后端的逐条原因（details），一条一行列出，不只显示「布阵不合法」
  const details = err && Array.isArray(err.details) ? err.details : [];
  container.append(el("div", { class: "error" },
    "出错：" + (err && err.message ? err.message : err),
    details.length ? el("ul", {}, details.map((d) => el("li", {}, d))) : null));
}

// 替换子节点：先展平数组、去掉 null/undefined/false（原生 replaceChildren 会把它们插成文字）
export function fill(node, ...children) {
  node.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

/**
 * 让「本来就是鼠标可点」的 div/span 也能用键盘操作：`tabindex=0` + `role=button` + Enter/空格触发。
 * 只**增加**键盘入口，原来的 onclick 语义、类名与 data-* 一个字都不改（设计 §8 键盘增强项）。
 */
export function keyActivate(onActivate, label) {
  return {
    tabindex: "0",
    role: "button",
    ...(label ? { "aria-label": label } : {}),
    onkeydown: (e) => {
      if (e.key !== "Enter" && e.key !== " " && e.key !== "Spacebar") return;
      e.preventDefault();
      onActivate(e);
    },
  };
}
