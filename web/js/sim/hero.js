// 英雄技候选缓存与「改阵容后清除失效英雄技」的异步一致性（R10）。
// 纯逻辑、不碰 DOM：editor.js 注入取数、读写阵容与重绘；Node 自检（fix.selftest.mjs）直接驱动它，
// 用乱序返回的假请求复现「旧响应清掉新阵容合法英雄技 / 把阵容改回旧状态」。

// 候选缓存：按阵容键（PVP 用代码，否则用 formation）各存一份；乱序返回的旧响应只写回它自己的键。
// fetchCandidates(params) → Promise<{list, unqualified}>；keyOf(side) → 字符串；
// paramsOf(key, side) → 请求参数；onReady(entry) 在**该键仍是当前阵容**时调用（用来重绘）。
export function createHeroTracker({ fetchCandidates, keyOf, paramsOf, currentKey, onReady }) {
  const cache = new Map();
  function refresh(side) {
    const key = keyOf(side);
    const known = cache.get(key);
    if (known && !known.error) return known.loading ? known.promise : Promise.resolve(known);
    const entry = { key, list: [], unqualified: [], loading: true, error: null, promise: null };
    entry.promise = (async () => {
      try {
        const data = await fetchCandidates(paramsOf(key, side));
        entry.list = (data && data.list) || [];
        entry.unqualified = (data && data.unqualified) || [];
      } catch (err) {
        entry.error = (err && err.message) || String(err);
      }
      entry.loading = false;
      if (onReady && currentKey() === key) onReady(entry);
      return entry;
    })();
    cache.set(key, entry);
    return entry.promise;
  }
  // 同步读：没有缓存时后台去取，并返回「加载中」（未知 ≠ 无资格）
  function candidates(side) {
    const entry = cache.get(keyOf(side));
    if (!entry) {
      refresh(side);
      return { list: [], loading: true, error: null };
    }
    return { list: entry.list, loading: entry.loading, error: entry.error };
  }
  // 只读已经取到的结果（不发请求）；还没取到返回 null
  function known(side) {
    const entry = cache.get(keyOf(side));
    return entry && !entry.loading && !entry.error ? entry : null;
  }
  return { refresh, candidates, known, cache };
}

const hasHero = (list, id) => (list || []).some((h) => Number(h.id) === Number(id));

// 阵容改动：**立即**原子保存并重绘；改之前是否合法只看已取到的候选（取不到 = 未知，不自动清除）；
// 新候选返回时，只有「这次操作仍是最新、当前阵容仍是本次保存的阵容」才可能清除失效英雄技。
export function createHeroChange({ tracker, getSide, setSide, heroOf, setHero, redraw, info }) {
  let seq = 0;
  return async function change(side) {
    const mine = ++seq;
    const prevSide = getSide();
    const prevHero = heroOf(prevSide);
    const prevInfo = tracker.known(prevSide);
    const prevOk = !!prevHero && !!prevInfo && hasHero(prevInfo.list, prevHero);
    setSide(side);
    const saved = JSON.stringify(getSide());
    if (redraw) redraw();
    const cur = heroOf(getSide());
    const nextInfo = await tracker.refresh(getSide());
    if (mine !== seq || JSON.stringify(getSide()) !== saved) return false;     // 已有更新的操作，丢弃本次结果
    let cleared = false;
    if (cur && prevOk && !nextInfo.error && !hasHero(nextInfo.list, cur)) {
      setSide(setHero(getSide(), null));
      cleared = true;
      if (info) info("英雄技 " + cur + " 已失效：没有上阵的超级英雄再授予这个技能，已清除该选择。");
    }
    if (redraw) redraw();
    return cleared;
  };
}
