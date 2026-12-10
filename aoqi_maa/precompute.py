# -*- coding: utf-8 -*-
"""排位 L1 离线预热与 L3 保底阵存储（局间离线跑，绝不占局内读秒时间）。

口径：
- precompute_counter_cache 复用 aoqi_sim.arena.load(capture_dir) 取守阵（保留 defense_buff/buff_id），
  按精确指纹+结构指纹双键查 CounterCache，未命中才 solve_counter(instant) 并原子落盘；
- FallbackLineupStore 按模式存经 formation_code.decode 校验的阵型代码；
  文件不存在时从 CounterCache 按最高 Wilson 下界自动挑稳健兜底（无数据如实 no_fallback_available）。
"""
import os
import time

from aoqi_maa.solver_bridge import (
    CounterCache, _atomic_write_json, _as_int, defender_fingerprint,
    solve_counter, structural_fingerprint,
)

DEFAULT_FALLBACK_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'output', 'maa_agent', 'fallback_lineups.json')

# 模式别名 -> 保底存储键（与 service/mcp 的 mode 口径统一）。
MODE_KEYS = {'paiwei': 'paiwei', 'ranked': 'paiwei', 'rank': 'paiwei',
             'arena_legend': 'arena_legend', 'legend': 'arena_legend',
             'arena_classic': 'arena_classic', 'classic': 'arena_classic',
             'arena': 'arena_legend'}


def _mode_key(mode):
    return MODE_KEYS.get(str(mode or '').strip().lower(), str(mode or '').strip().lower())


def _valid_code(code):
    '阵型代码合法性（委托 aoqi_client.formation_code.decode）；不合法返回 False。'
    if not isinstance(code, str) or not code.strip():
        return False
    try:
        from aoqi_client.formation_code import decode
        decode(code.strip())
        return True
    except Exception:
        return False


class FallbackLineupStore(object):
    'L3 保底阵存储：{mode_key: [entry,...]}，entry 必带经 decode 校验的 formation_code。'

    def __init__(self, path=None, counter_cache=None):
        self.path = path or DEFAULT_FALLBACK_PATH
        self.counter_cache = counter_cache
        self._data = None

    def _load(self):
        if self._data is not None:
            return self._data
        data = {'version': 1, 'lineups': {}}
        try:
            import json
            with open(self.path, encoding='utf-8') as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict) and isinstance(loaded.get('lineups'), dict):
                data = loaded
        except Exception:
            pass
        self._data = data
        return data

    def reload(self):
        self._data = None
        return self._load()

    def entries(self, mode='paiwei'):
        return list((self._load().get('lineups') or {}).get(_mode_key(mode)) or [])

    def add(self, mode, formation_code, *, source=None, wilson_lower=None,
            wilson_upper=None, win_rate=None, stability=None):
        '登记一条保底阵：先 decode 校验，非法代码直接拒绝（不编造）。'
        code = str(formation_code or '').strip()
        if not _valid_code(code):
            return None
        entry = {'formation_code': code, 'source': source,
                 'wilson_lower': wilson_lower, 'wilson_upper': wilson_upper,
                 'win_rate': win_rate, 'stability': stability,
                 'saved_at': time.strftime('%Y-%m-%dT%H:%M:%S')}
        data = self._load()
        bucket = data.setdefault('lineups', {}).setdefault(_mode_key(mode), [])
        if not any(e.get('formation_code') == code for e in bucket if isinstance(e, dict)):
            bucket.append(entry)
        _atomic_write_json(self.path, data)
        return entry

    def pick(self, mode='paiwei'):
        '挑最稳健保底阵：文件内按 wilson_lower 降序；文件空时从 CounterCache 自动挑。'
        rows = [e for e in self.entries(mode) if isinstance(e, dict) and _valid_code(e.get('formation_code'))]
        if rows:
            def _score(e):
                v = e.get('wilson_lower')
                return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else -1.0
            rows.sort(key=_score, reverse=True)
            picked = dict(rows[0])
            picked.setdefault('source', 'fallback_file')
            return picked
        return self._pick_from_cache(mode)

    def _pick_from_cache(self, mode):
        cache = self.counter_cache
        if cache is None:
            try:
                cache = CounterCache()
                self.counter_cache = cache
            except Exception:
                return None
        best, best_lower = None, None
        try:
            entries = (cache._load().get('entries') or {}).values()
        except Exception:
            return None
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            emode = str(entry.get('mode') or '').strip().lower()
            if emode and _mode_key(emode) != _mode_key(mode) and mode not in ('paiwei', 'ranked'):
                continue
            for cand in entry.get('candidates') or []:
                if not isinstance(cand, dict) or not _valid_code(cand.get('formation_code')):
                    continue
                ci = cand.get('wilson_ci_95')
                lower = ci[0] if isinstance(ci, (list, tuple)) and ci else cand.get('wilson_lower')
                score = float(lower) if isinstance(lower, (int, float)) and not isinstance(lower, bool) else -1.0
                if best is None or score > best_lower:
                    best_lower = score
                    best = {'formation_code': str(cand.get('formation_code')).strip(),
                            'win_rate': cand.get('win_rate'), 'wilson_lower': lower,
                            'wilson_upper': ci[1] if isinstance(ci, (list, tuple)) and len(ci) > 1 else None,
                            'stability': cand.get('stability'),
                            'source': 'counter_cache_auto'}
        return best

    def pick_or_none(self, mode='paiwei'):
        '无保底时如实返回 no_fallback_available 结构（绝不编造假代码）。'
        picked = self.pick(mode)
        if picked:
            return {'ok': True, 'fallback': picked}
        return {'ok': False, 'error_code': 'no_fallback_available',
                'error': '无可用保底阵：请先跑 precompute 预热缓存或登记保底阵',
                'fallback': None}


def _task_mode(task_key):
    '守阵任务 key -> 求解模式口径（paiwei / arena_classic / arena_legend）。'
    key = str(task_key or '').strip().lower()
    if key == 'paiwei':
        return 'paiwei'
    if key.startswith('legend') or key == 'legend':
        return 'arena_legend'
    if key.startswith('classic') or key == 'classic':
        return 'arena_classic'
    return key or 'paiwei'


def _defend_to_snapshot(task_key, defend, mode):
    'arena 守阵（defend 原始条目）-> solve_counter 认的 opponent 形态快照（保留 defense_buff）。'
    snap = {'cmd': defend.get('cmd') or ('16_6_2' if mode == 'paiwei' else '16_24_F'),
            'mode': mode, 'uid': defend.get('uid'), 'name': defend.get('name') or '',
            'power': defend.get('power'),
            'cf': defend.get('formation') if isinstance(defend.get('formation'), dict) else {},
            'cl': defend.get('pets') if isinstance(defend.get('pets'), list) else []}
    buff = defend.get('buff_id', defend.get('defense_buff'))
    if buff is not None:
        snap['defense_buff'] = _as_int(buff)
        snap['message'] = {'_cmd': snap['cmd'], 'bi': _as_int(buff)}
    return snap


def precompute_counter_cache(capture_dir='capture', task='paiwei', max_opponents=5,
                             budget='instant', top_k=3, cache_path=None, solver_fn=None,
                             *, counter_cache=None, roster_path=None, timeout_sec=900):
    'L1 离线预热：对目标任务守阵按双键查缓存，未命中调用 solve_counter 并原子落盘。'
    started = time.time()
    cache = counter_cache if counter_cache is not None else CounterCache(path=cache_path)
    mode = _task_mode(task)
    stats = {'total': 0, 'skipped_cached': 0, 'solved_ok': 0, 'failed': 0,
             'cache_path': os.path.abspath(cache.path), 'elapsed_sec': 0.0,
             'task': task, 'mode': mode, 'budget': budget, 'details': []}
    try:
        from aoqi_sim.arena import load
        data = load(capture_dir)
    except Exception as exc:
        stats['error'] = '读取 capture 守阵失败：%s：%s' % (type(exc).__name__, exc)
        stats['elapsed_sec'] = round(time.time() - started, 3)
        return stats
    task_obj = None
    for item in data.get('tasks') or []:
        if isinstance(item, dict) and item.get('key') == task:
            task_obj = item
            break
    defends = list(task_obj.get('defends') or []) if task_obj else []
    try:
        limit = max(0, int(max_opponents))
    except (TypeError, ValueError):
        limit = 5
    for defend in defends[:limit]:
        if not isinstance(defend, dict):
            continue
        stats['total'] += 1
        snap = _defend_to_snapshot(task, defend, mode)
        detail = {'name': defend.get('name'), 'uid': defend.get('uid'),
                  'defense_buff': snap.get('defense_buff'),
                  'exact_key': defender_fingerprint(snap),
                  'structural_fingerprint': structural_fingerprint(snap, mode=mode)}
        hit, kind = None, None
        try:
            hit, kind = cache.get_dual(snap, exact_key=detail['exact_key'],
                                       structural_key=detail['structural_fingerprint'])
            if hit is None:
                hit = cache.find_by_structural(detail['structural_fingerprint'])
                kind = 'structural' if hit else None
        except Exception:
            hit = None
        if isinstance(hit, dict) and hit.get('candidates'):
            stats['skipped_cached'] += 1
            detail.update({'status': 'cached', 'cache_match_kind': kind,
                           'formation_code': (hit.get('candidates') or [{}])[0].get('formation_code')})
            stats['details'].append(detail)
            continue
        res = solve_counter(snap, mode=mode, budget=budget, top_k=top_k,
                            counter_cache=cache, roster_path=roster_path,
                            solver_fn=solver_fn, timeout_sec=timeout_sec)
        if isinstance(res, dict) and res.get('ok') and res.get('candidates'):
            stats['solved_ok'] += 1
            codes = [c.get('formation_code') for c in res.get('candidates') or [] if isinstance(c, dict)]
            detail.update({'status': 'solved', 'formation_code': codes[0] if codes else None,
                           'cache_match_kind': res.get('cache_match_kind')})
        else:
            stats['failed'] += 1
            detail.update({'status': 'failed',
                           'error_code': res.get('error_code') if isinstance(res, dict) else None,
                           'error': res.get('error') if isinstance(res, dict) else '求解无结果'})
        stats['details'].append(detail)
    stats['elapsed_sec'] = round(time.time() - started, 3)
    return stats


__all__ = ['DEFAULT_FALLBACK_PATH', 'FallbackLineupStore', 'MODE_KEYS',
           'precompute_counter_cache']
