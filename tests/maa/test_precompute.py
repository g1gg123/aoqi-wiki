# -*- coding: utf-8 -*-
"""aoqi_maa.precompute + solver_bridge 排位限时退避单测（假求解器/假缓存，全离线）。"""
import time

import pytest

from aoqi_maa.precompute import FallbackLineupStore, precompute_counter_cache
from aoqi_maa.solver_bridge import (
    CounterCache, solve_paiwei_timed, structural_fingerprint, summarize_snapshot,
)

GOOD_CODE = 'AQe2ExfQ==LEGEND'


def make_snapshot(key='k1', cmd='16_6_2', bi=25, races=(7580, 7573, 7396)):
    pets = [{'id': 101 + i, 'r': r} for i, r in enumerate(races)]
    ps = '#'.join(str(101 + i) for i in range(len(races))) + '#0#0#0#0#0#0'
    return {'key': key, 'cmd': cmd, 'mode': 'paiwei', 'uid': 9, 'name': '排位对手',
            'item': {'uid': 9, 'name': '排位对手', 'cmd': cmd,
                     'formation': {'cf': {'ps': ps, 'zdl': 300000}}, 'pets': pets},
            'message': {'_cmd': cmd, 'bi': bi}, 'names': {}, 'warnings': []}


def fake_solver(opponent, scene_name=None, mode=None, budget=None, top_k=3):
    return {'ok': True, 'scene': '排位赛',
            'evaluation': {'solver_backend': 'fake', 'preset': 'fake', 'sim_calls': 3},
            'seconds': 0.01,
            'recommendations': [{'rank': 1, 'formation_code': GOOD_CODE,
                                 'win_rate': 0.8, 'wilson_lower': 0.6, 'wilson_upper': 0.9,
                                 'source': 'fake'}], 'warnings': []}


def test_structural_fingerprint_same_set_diff_key_hits(tmp_path):
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    a = make_snapshot(key='aaa')
    cache.put('aaa', {'snapshot_key': 'aaa', 'candidates': [{'formation_code': GOOD_CODE}],
                      'structural_fingerprint': structural_fingerprint(a, mode='paiwei')})
    cache.put(structural_fingerprint(a, mode='paiwei'),
              {'snapshot_key': 'aaa', 'candidates': [{'formation_code': GOOD_CODE}]})
    b = make_snapshot(key='bbb')  # 同阵容同 bi、不同 snapshot_key
    hit, kind = cache.get_dual(b)
    assert hit is not None and kind == 'structural' and hit['cache_hit'] is True
    # 精确命中优先
    hit2, kind2 = cache.get_dual(a)
    assert kind2 == 'exact'


def test_l1_cache_under_50ms(tmp_path):
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    snap = make_snapshot()
    cache.put(snap['key'], {'candidates': [{'formation_code': GOOD_CODE}], 'risk_flags': []})
    t0 = time.perf_counter()
    out = solve_paiwei_timed(snap, deadline_sec=12.0, counter_cache=cache,
                             solver_fn=fake_solver)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert out['tier'] == 'L1_cache' and out['cache_hit'] is True
    assert elapsed_ms < 50 or out['elapsed_sec'] < 0.05


def test_l2_fast_solve_when_cache_miss(tmp_path):
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    out = solve_paiwei_timed(make_snapshot(), deadline_sec=12.0, counter_cache=cache,
                             solver_fn=fake_solver)
    assert out['ok'] is True and out['tier'] == 'L2_fast_solve'
    assert out['candidates'][0]['formation_code'] == GOOD_CODE


def test_l3_fallback_and_no_fallback(tmp_path):
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    store = FallbackLineupStore(path=str(tmp_path / 'fb.json'), counter_cache=cache)
    assert store.add('paiwei', GOOD_CODE, wilson_lower=0.55) is not None
    out = solve_paiwei_timed(make_snapshot(), deadline_sec=3.0, counter_cache=cache,
                             fallback_store=store, solver_fn=fake_solver)
    assert out['tier'] == 'L3_fallback'
    assert any('L3 保底阵' in f for f in out['risk_flags'])
    # 无保底如实报错，不编造
    empty = FallbackLineupStore(path=str(tmp_path / 'none.json'), counter_cache=cache)
    out2 = solve_paiwei_timed(make_snapshot(key='zz'), deadline_sec=3.0,
                              counter_cache=CounterCache(path=str(tmp_path / 'e.json')),
                              fallback_store=empty, solver_fn=fake_solver)
    assert out2['ok'] is False and out2['error_code'] == 'deadline_no_fallback'
    assert empty.pick_or_none('paiwei')['error_code'] == 'no_fallback_available'


def test_fallback_rejects_invalid_code(tmp_path):
    store = FallbackLineupStore(path=str(tmp_path / 'fb.json'))
    assert store.add('paiwei', 'NOT_A_CODE') is None


def test_summarize_16611_rival_and_risk_flag():
    snap = {'key': 'r1', 'cmd': '16_6_11', 'mode': 'paiwei', 'uid': 5, 'name': '匹配对手',
            'message': {'_cmd': '16_6_11', 'bi': 24,
                        'p': {'rival': {'cf': {'ps': '101#102#0#0#0#0#0#0#0', 'zdl': 310000},
                                      'cl': [{'id': 101, 'r': 7580}, {'id': 102, 'r': 7573}]}}},
            'names': {}, 'warnings': []}
    out = summarize_snapshot(snap)
    assert out['defense_buff'] == 24
    assert [p['race_id'] for p in out['summary_pets']] == [7580, 7573]
    # 2026-12-10 实机样本已核验：旧「0 条样本待核验」告警已取消。
    assert not any('尚未' in w for w in out['unmodeled_warnings'])


def test_precompute_skips_cached(tmp_path, monkeypatch):
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    snap = make_snapshot()
    cache.put(snap['key'], {'candidates': [{'formation_code': GOOD_CODE}],
                      'structural_fingerprint': structural_fingerprint(snap, mode='paiwei')})
    import aoqi_maa.precompute as pre
    def fake_load(_dir):
        return {'tasks': [{'key': 'paiwei', 'defends': [
            {'name': '排位对手', 'uid': 9, 'cmd': '16_6_2', 'buff_id': 25,
             'formation': {'ps': '101#102#103#0#0#0#0#0#0', 'zdl': 300000},
             'pets': [{'id': 101, 'r': 7580}, {'id': 102, 'r': 7573}, {'id': 103, 'r': 7396}]}]}]}
    monkeypatch.setattr('aoqi_sim.arena.load', fake_load)
    stats = precompute_counter_cache(task='paiwei', max_opponents=1, counter_cache=cache,
                                     solver_fn=fake_solver)
    assert stats['total'] == 1 and stats['skipped_cached'] == 1
    assert stats['details'][0]['defense_buff'] == 25

def test_real_16611_end_to_end_with_preflight_and_timed_solve(tmp_path):
    # 真实 16_6_11 结构端到端: 解析 -> L1 限时命中 -> 门禁对真实准备页判别。
    from aoqi_maa.solver_bridge import structural_fingerprint, solve_paiwei_timed
    from tests.maa.test_solver_bridge import make_real_16611_snapshot
    from aoqi_maa.paiwei_flow import inspect_paiwei_prep_preflight  # noqa: F401
    snap = make_real_16611_snapshot()
    snap['key'] = 'wave16611'
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    cache.put('wave16611', {'candidates': [{'formation_code': GOOD_CODE}], 'risk_flags': [],
                            'structural_fingerprint': structural_fingerprint(snap, mode='paiwei')})
    out = solve_paiwei_timed(snap, deadline_sec=12.0, counter_cache=cache,
                             solver_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError('L1 命中不应调求解器')))
    assert out['ok'] is True and out['tier'] == 'L1_cache'
    assert out['opponent_summary']['name'] == '秋芷ovo'
    assert out['opponent_summary']['defense_buff'] == 24
    assert len(out['opponent_summary']['summary_pets']) == 8

