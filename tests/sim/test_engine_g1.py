import types

import pytest

from aoqi_sim.engine import Engine, _BattleOver
from aoqi_sim.handlers import HandlerAPI
from aoqi_sim.model import InputError, normalize_input
from aoqi_sim.rules.hit import hit_damage
from aoqi_sim.rules import DEFAULT_RULES, RULE_STATUS
from aoqi_sim.status import Status
from tests.sim.simbuild import make_input, make_unit


def duel(**scene):
    return Engine(make_input([make_unit(0, 1, 0, hp=10000000),
                              make_unit(1, 2, 0, hp=10000000)], **scene), {}, handlers={})


def test_scene_load_bind_order_and_context():
    from aoqi_sim.handlers import load_handlers, load_scene_handlers
    assert 'scene:终湮降临' in load_scene_handlers()
    assert all(isinstance(key, int) for key in load_handlers())
    seen = []
    def register(api):
        api.on('完整回合结束', lambda api, ctx: seen.append((api.owner_uid, api.team, ctx)))
    mod = types.SimpleNamespace(register=register)
    inp = make_input([make_unit(0, 1, 0, handlers=['handler:1']), make_unit(1, 2, 0)],
                     handlers={'1': ['scene:b', 'scene:a'], '0': ['scene:a']})
    engine = Engine(inp, {}, handlers={1: mod}, scene_handlers={'scene:a': mod, 'scene:b': mod})
    engine.units['0:1'].alive = False
    engine.end_turn(1)
    assert [(uid, team) for uid, team, ctx in seen] == [(None, 0), (None, 1), (None, 1)]
    assert all(ctx['owner'] is None and ctx['team'] == team and ctx['event_team'] == 1
               for uid, team, ctx in seen)
    assert engine.handler_bindings[0].team == 0


def test_scene_missing_id():
    with pytest.raises(InputError, match='阵营 1 的场景处理器 scene:不存在 不存在'):
        duel(handlers={'1': ['scene:不存在']})


def test_scene_loader_duplicate_id_and_ignores_race(monkeypatch):
    import aoqi_sim.handlers as handlers
    modules = [types.SimpleNamespace(name=name) for name in ('scene_b', 'race_a', 'scene_a')]
    monkeypatch.setattr(handlers.pkgutil, 'iter_modules', lambda path: modules)
    imported = []
    def load(name):
        imported.append(name)
        return types.SimpleNamespace(SCENE_IDS=('scene:重复',))
    monkeypatch.setattr(handlers.importlib, 'import_module', load)
    with pytest.raises(ValueError, match='重复'):
        handlers.load_scene_handlers()
    assert imported == ['aoqi_sim.handlers.scene_a', 'aoqi_sim.handlers.scene_b']


@pytest.mark.parametrize('value', [None, [], {'2': []}, {'0': ['scene:']}, {'0': ['handler:1']},
                                    {'0': [1]}, {'0': 'scene:a'}])
def test_model_rejects_scene_handlers(value):
    with pytest.raises(InputError):
        normalize_input(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], handlers=value))


@pytest.mark.parametrize('job', [None, 22, '38-31'])
def test_model_accepts_job_and_defaults(job):
    inp, _ = normalize_input(make_input([make_unit(0, 1, 0, job=job), make_unit(1, 2, 0)]))
    assert inp['units'][0]['job'] == job and inp['units'][1]['job'] is None
    assert inp['scene']['handlers'] == {'0': [], '1': []}


@pytest.mark.parametrize('job', [True, 2.5, [], {}])
def test_model_rejects_job(job):
    with pytest.raises(InputError, match='job'):
        normalize_input(make_input([make_unit(0, 1, 0, job=job), make_unit(1, 2, 0)]))


def test_end_battle_run_single_event():
    engine = duel()
    api = HandlerAPI(engine, None, team=1)
    api.on('开战', lambda api, ctx: api.end_battle(1, '测试结束'))
    engine.handler_bindings.append(api)
    result = engine.run()
    assert (result['winner'], result['reason']) == (1, '测试结束')
    assert [e['type'] for e in engine.log if e['type'] in ('结束', '战斗结束')] == ['战斗结束']


def test_end_battle_direct_and_replay():
    engine = duel()
    with pytest.raises(_BattleOver) as caught:
        engine.end_battle(0, '测试')
    assert (caught.value.winner, caught.value.reason) == (0, '测试')
    engine = duel()
    engine.halt_on_end = False
    engine.end_battle(1, '测试')
    engine.end_battle(1, '测试')
    assert [e['type'] for e in engine.log] == ['战斗应结束']


def test_critical_flat_and_anti_critical():
    engine = duel()
    a, t = engine.units['0:1'], engine.units['1:2']
    assert not engine.judge.decide(a, t)['critical']
    engine.add_bonus(a.uid, '暴击率', 1, 'flat', '测试')
    assert engine.judge.decide(a, t)['critical']
    engine.add_bonus(t.uid, '防暴率', 1, 'flat', '测试')
    assert not engine.judge.decide(a, t)['critical']


def test_critical_bonus_damage():
    value, notes = hit_damage(600, 100, 2, 0, 0, True, False, DEFAULT_RULES, crit_bonus=1.5)
    assert value == 3500 and any('暴伤提升' in note for note in notes)
    engine = duel()
    engine.add_bonus('0:1', '暴伤提升', 1.5, 'flat', '测试')
    assert engine.strike('0:1', '1:2', 2, '测试', judgment={'critical': True, 'block': False}) == 3500


@pytest.mark.parametrize('value,expected', [(300, 700), (3000, 0)])
def test_solid_defense_fixed(value, expected):
    engine = duel()
    engine.add_status('1:2', Status('坚固防御', '测试', params={'value': value}), '测试')
    assert engine.strike('0:1', '1:2', 2, '测试') == expected
    assert any('坚固防御' in note for note in engine.log[-1]['notes'])


def test_solid_defense_after_fixed_reduction_before_immunity():
    engine = duel()
    for name, value in [('固伤降低', 1), ('坚固防御', 300)]:   # 固伤降低 200 × 1
        engine.add_status('1:2', Status(name, '测试', params={'value': value}), '测试')
    assert engine.strike('0:1', '1:2', 2, '测试') == 500
    engine.add_status('1:2', Status('免疫', '测试'), '测试')
    assert engine.strike('0:1', '1:2', 2, '测试') == 0
    assert [note.split()[0] for note in engine.log[-1]['notes']] == [
        '逐乘区向下取整', '固伤降低', '坚固防御降低定值伤害', '免疫攻击伤害']


def test_zhongyan_power_bypasses_injected_block_and_immunity():
    engine = duel()
    engine.add_status('0:1', Status('终湮灵力', '测试'), '测试')
    engine.add_status('1:2', Status('免疫', '测试', charges=2), '测试')
    assert engine.strike('0:1', '1:2', 2, '测试', judgment={'critical': False, 'block': True}) == 1000
    assert engine.statuses.get('1:2', '免疫').charges == 2
    assert engine.log[-1]['block'] is False
    assert any('终湮灵力' in note for note in engine.log[-1]['notes'])


def test_handler_random_reproducible():
    apis = [HandlerAPI(duel(seed=25), None, team=1) for _ in range(2)]
    assert [apis[0].random() for _ in range(10)] == [apis[1].random() for _ in range(10)]


def test_inputs_write_dictionary_job_both_teams():
    from aoqi_sim.inputs import from_report, from_formation
    from tests.sim.test_inputs import src_stub, battle, formation_src, CODE, ROSTER, LINEUP
    src = src_stub()
    src['dictionary'] = {str(f['race_id']): {'job': '38-31'} for f in battle()['fighters']}
    inp, _ = from_report(src, battle(), {})
    assert all(u['job'] == '38-31' for u in inp['units'])
    src = formation_src()
    src['dictionary'] = {key: dict(pet, job=22) for key, pet in src['dictionary'].items()}
    src['dictionary']['155482'] = {'job': 24}
    inp, _ = from_formation(src, CODE, ROSTER, LINEUP)
    assert all(u['job'] == (22 if u['team'] == 0 else 24) for u in inp['units'])


def test_rule_status_g1():
    assert all(key in RULE_STATUS for key in ('暴伤提升', '坚固防御', '场景处理器'))


def test_zhongyan_power_preserves_immunity_hit_duration():
    engine = duel()
    engine.add_status('0:1', Status('终湮灵力', '测试'), '测试')
    engine.add_status('1:2', Status('免疫', '测试', duration={'unit': '受击', 'left': 1}), '测试')
    engine.add_status('1:2', Status('其他效果', '测试', duration={'unit': '受击', 'left': 1}), '测试')
    engine.strike('0:1', '1:2', 2, '测试')
    assert engine.statuses.has('1:2', '免疫')
    assert engine.statuses.get('1:2', '免疫').duration['left'] == 1
    assert not engine.statuses.has('1:2', '其他效果')
    assert not any(e['type'] == '状态结束' and e['name'] == '免疫' for e in engine.log)


def test_zhongyan_power_unknown_multiplier_replay_block():
    engine = duel()
    engine.add_status('0:1', Status('终湮灵力', '测试'), '测试')
    engine.strike('0:1', '1:2', None, '测试', judgment={'critical': False, 'block': True}, applied_value=30)
    assert engine.log[-1]['block'] is False and engine.units['1:2'].hp == 10000000 - 30


def test_replay_default_loads_scene_handlers():
    from aoqi_sim.replay import replay
    from tests.sim.test_replay import units, battle, good_records
    out = replay(make_input(units(), handlers={'1': ['scene:终湮降临']}), battle(good_records()), {})
    assert out['status'] == '诊断（对照模式）'
    assert any(e['type'] == '效果' and e.get('key') == '暴击率' and e['unit'] == '1:2' for e in out['log'])
    assert any(e['type'] == '计数' and e['name'] == '终湮降临' and e['after'] == 1 for e in out['log'])
