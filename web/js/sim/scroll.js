// 配置弹窗重绘时的滚动保持。
//
// unit.js 的 drawWhiteboard.draw / drawSpirit.render 会在每次配置修改、方案切换、装备编辑后
// 整块重绘 `body`。原生 `fill`/`replaceChildren` 一换节点，`.sim-modal` 的 scrollTop 就归 0，
// 用户滚到面板中下部改一项装备就被弹回顶部。
//
// 这个助手只做一件事：重绘前记录最近 `.sim-modal` 的 scrollTop，重绘后恢复。
// - 同一单位/同一面板内的重绘：保持位置。
// - 新打开另一个单位：新弹窗的 scrollTop 本来就是 0，不会继承旧面板的位置。
// - 改变搜索/翻页等弹窗外的逻辑不经过这里，行为不变。
// 不碰 DOM 结构、配置写入或异步预览，只恢复滚动条。
export function withPreservedScroll(body, redraw) {
  const modal = body && typeof body.closest === "function" ? body.closest(".sim-modal") : null;
  const top = modal ? Number(modal.scrollTop) || 0 : 0;
  try {
    return redraw();
  } finally {
    if (modal) modal.scrollTop = top;
  }
}

// 兼容常见别名（调用方只认 withPreservedScroll；别名方便自检/未来复用）。
export const preserveScroll = withPreservedScroll;
