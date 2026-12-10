# -*- coding: utf-8 -*-
"""阶段二回归：单/多目标全链路（RC-1~RC-8）+ 性能一致性（A1~A4）。"""
import os, sys
import pytest
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from aoqi_sim import recommend_jobs as jobs_mod
from aoqi_sim.solver import runner as runner_mod
from aoqi_sim.solver import scorer as scorer_mod
from aoqi_sim import recommend_eval as ev_mod


# ---------------------------------------------------------------- 单/多目标元数据

def test_normalize_solver_strict():
    assert runner_mod.normalize_solver('pymoo_ga') == 'pymoo_ga'
    assert runner_mod.normalize_solver('pymoo') == 'pymoo'
    assert runner_mod.normalize_solver('pymoo_nsga2') == 'pymoo_nsga2'
    assert runner_mod.normalize_solver('') == 'pymoo'
    with pytest.raises(ValueError):
        runner_mod.normalize_solver('bogus_backend')


def test_objective_meta_ga_vs_nsga2():
    ga = runner_mod._objective_meta('pymoo_ga', pool=False)
    ns = runner_mod._objective_meta('pymoo', pool=False)
    assert ga['algorithm'] == 'ga' and ga['objective_mode'] == 'single_objective' and ga['n_obj'] == 1
    assert ns['algorithm'] == 'nsga2' and ns['objective_mode'] == 'multi_objective' and ns['n_obj'] == 2
    assert ga['objectives'][0]['key'] == 'f1' and len(ns['objectives']) == 2
    pool_ga = runner_mod._objective_meta('pymoo_ga', pool=True)
    pool_ns = runner_mod._objective_meta('pymoo_nsga2', pool=True)
    assert pool_ga['n_obj'] == 1 and pool_ns['objectives'][1]['key'] == 'quality'


# ---------------------------------------------------------------- B3 排序存活

def test_pareto_ranking_prefers_robust_in_multi():
    items = [
        {'signature': 'A', 'f1': 0.800, 'f2': 0.20},
        {'signature': 'B', 'f1': 0.785, 'f2': 0.85},
        {'signature': 'C', 'f1': 0.500, 'f2': 0.10},
    ]
    runner_mod._apply_pareto_ranking(items, lambda it: (it['f1'], it['f2']))
    order = [it['signature'] for it in items]
    assert order[0] == 'B', order
    b = [it for it in items if it['signature'] == 'B'][0]
    assert b['is_pareto_front'] is True and b['pareto_tag']
    a = [it for it in items if it['signature'] == 'A'][0]
    assert a['is_pareto_front'] is True


def test_single_objective_order_is_pure_f1():
    items = [
        {'signature': 'A', 'f1': 0.800, 'f2': 0.20},
        {'signature': 'B', 'f1': 0.785, 'f2': 0.85},
    ]
    ordered = sorted(items, key=lambda it: -it['f1'])
    assert [it['signature'] for it in ordered] == ['A', 'B']


# ---------------------------------------------------------------- A2 workers

def test_default_workers_env_override(monkeypatch):
    monkeypatch.setenv('AOQI_SOLVER_DEFAULT_WORKERS', '3')
    assert jobs_mod.default_workers() == 3
    assert jobs_mod.resolve_workers(None) == 3
    assert jobs_mod.resolve_workers(1) == 1
    assert jobs_mod.resolve_workers(0) == 3


def test_workers_zero_means_adaptive_in_payloads():
    p = jobs_mod.validate_recommend_payload({'workers': 0})
    assert p['workers'] is None
    p2 = jobs_mod.validate_recommend_payload({'workers': 1})
    assert p2['workers'] == 1


# ---------------------------------------------------------------- A3 早停判定

def test_early_stop_predicate():
    good = scorer_mod.ScoreResult(stats={'valid': 1, 'wins': 1, 'total': 2, 'wipe_rate': 0.0, 'avg_alive': 3.0})
    bad = scorer_mod.ScoreResult(stats={'valid': 1, 'wins': 0, 'total': 2, 'wipe_rate': 1.0, 'avg_alive': 0.0})
    slow_draw = scorer_mod.ScoreResult(stats={'valid': 1, 'wins': 0, 'draws': 2, 'losses': 0, 'total': 2, 'wipe_rate': 0.0, 'avg_alive': 2.0})
    assert scorer_mod._should_early_stop(good) is False
    assert scorer_mod._should_early_stop(bad) is True
    assert scorer_mod._should_early_stop(slow_draw) is False


# ---------------------------------------------------------------- A4 LRU

def test_sim_cache_clear_and_info():
    ev_mod.clear_sim_cache()
    info = ev_mod.sim_cache_info()
    assert info['size'] == 0 and info['maxsize'] == 20000
    key = (1, 'CODE', 0, 'e', 0, '排位赛', 'ranked', '', 0, None)
    ev_mod._sim_cache_put(key, {'seed': 0, 'winner': 0})
    hit = ev_mod._sim_cache_get(key)
    assert hit == {'seed': 0, 'winner': 0}
    hit['winner'] = 99
    assert ev_mod._sim_cache_get(key)['winner'] == 0
    ev_mod.clear_sim_cache()
    assert ev_mod._sim_cache_get(key) is None


# ---------------------------------------------------------------- RC-2 扫榜后端

def test_sweep_solvers_include_ga_and_nsga2():
    assert 'pymoo_ga' in jobs_mod.SWEEP_SOLVERS
    assert 'pymoo' in jobs_mod.SWEEP_SOLVERS
    assert 'map_elites' in jobs_mod.SWEEP_SOLVERS
    body = jobs_mod.validate_sweep_payload({'solver': 'pymoo_ga'})
    assert body['solver'] == 'pymoo_ga'
    with pytest.raises(jobs_mod.JobError):
        jobs_mod.validate_sweep_payload({'solver': 'bogus'})


# ---------------------------------------------------------------- solve_single 多守阵报错

def test_solve_single_rejects_multiple_defenders():
    from aoqi_sim.solver.objectives import DefenderSpec
    d1 = DefenderSpec.from_opponent({'uid': 1, 'cf': {}, 'records': {}}, scene_name='排位赛')
    d2 = DefenderSpec.from_opponent({'uid': 2, 'cf': {}, 'records': {}}, scene_name='排位赛')
    with pytest.raises(ValueError):
        runner_mod.solve_single(defenders=[d1, d2], solver='pymoo')


# ---------------------------------------------------------------- 真实小预算 GA vs NSGA-II（资源可用时）

def _have_solver():
    try:
        import pymoo  # noqa
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _have_solver(), reason='缺少 pymoo')
def test_real_ga_vs_nsga2_metadata():
    ctx = None
    try:
        ctx = ev_mod.load_context(offline=True)
    except Exception as exc:
        pytest.skip('缺少官方资源：%s' % (exc,))
    cap = os.path.join(ROOT, 'capture')
    if not os.path.isdir(cap):
        pytest.skip('没有 capture 目录')
    common = dict(context=ctx, capture_dir=cap, task='paiwei', capture_index=0,
                  preset='fast', workers=1, top=2, max_sim_calls=40,
                  pop_size=6, n_gen=1, coarse_seeds=2, fine_top_k=2,
                  fine_seeds=2, refine_top_k=1, refine_seeds=0)
    ga = runner_mod.solve_single(solver='pymoo_ga', **common)
    ns = runner_mod.solve_single(solver='pymoo', **common)
    assert ga['evaluation']['solver_backend'] == 'pymoo_ga'
    assert ga['evaluation']['algorithm'] == 'ga'
    assert ga['evaluation']['objective_mode'] == 'single_objective'
    assert ga['evaluation']['n_obj'] == 1
    assert ga['pareto_front'] == []
    assert ns['evaluation']['objective_mode'] == 'multi_objective'
    assert ns['evaluation']['n_obj'] == 2
    assert len(ns['pareto_front']) >= 1

    for row in ga.get('top') or []:
        assert row.get('is_pareto_front') is False
        assert row.get('pareto_tag') == ''

    for row in ns.get('top') or []:
        assert 'robustness' in row
