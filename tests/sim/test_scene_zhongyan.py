import pytest

from aoqi_sim.engine import Engine, _BattleOver
from aoqi_sim.handlers import HandlerAPI
from tests.sim.simbuild import make_input, make_unit


def battle(job=None, enemy_slots=(0, 3, 1), team=1):
    units = [make_unit(1 - team, i + 1, i, hp=10000000, start_vigour=100) for i in range(4)]
    units += [make_unit(team, i + 10, slot, hp=1000000, job=job if i == 0 else None)
              for i, slot in enumerate(enemy_slots)]
    engine = Engine(make_input(units, handlers={str(team): ['scene:终湮降临']},
                               resources={str(1 - team): {'通灵之魂': {'value': 10, 'max': None}}}), {})
    engine.begin()
    return engine, engine.handler_bindings[-1]


def gain(api, uid, n=9):
    from aoqi_sim.handlers.scene_zhongyan import _gain
    _gain(api, uid, n)


def test_start_bonuses_and_unsupported():
    engine, api = battle()
    for u in api.units(1):
        assert u.flat['暴击率'] == .8 and u.flat['防暴率'] == .3
        assert u.max_hp == 1000000
    assert len(engine.unsupported_list) == 3
    assert all(u.flat['暴击率'] == 0 for u in api.units(0))


@pytest.mark.parametrize('team', [0, 1])
def test_complete_turn_only_enemy_and_player_death(team):
    engine, api = battle(team=team)
    engine.end_turn(1 - team)
    assert api.counter('%d:10' % team, '终湮降临') == 0
    engine.end_turn(team)
    assert all(api.counter(u.uid, '终湮降临') == 1 for u in api.units(team))
    engine.destroy('%d:10' % team, '%d:1' % (1 - team), 10000000, '测试')
    assert all(api.counter(u.uid, '终湮降临') == 2 for u in api.units(team))


def test_first_death_settled_at_enemy_turn_end_clears_row_and_bans():
    """首次死亡清点在敌阵完整回合结束时按当时的存活状态结算（10.42.34 记录 28/34 的战报时机）。"""
    engine, api = battle()
    for u in api.units(1):
        gain(api, u.uid, 5)
    engine.units['1:11'].alive = False              # 战报同步里变 0 血的单位同样要被清点到
    engine.destroy('0:1', '1:10', 1000000, '测试')
    assert api.counter('1:10', '终湮封禁') == 0      # 死亡当刻不清点
    engine.end_turn(1)
    assert api.counter('1:10', '终湮封禁') == api.counter('1:11', '终湮封禁') == 1
    assert api.counter('1:10', '终湮降临') == api.counter('1:11', '终湮降临') == 0
    assert api.counter('1:12', '终湮降临') == 6      # 横排（格子 % 3）不同：5 + 本回合加点
    engine.sync_unit('1:10', hp=1000000)            # 清点之后复生：仍封禁
    gain(api, '1:10')
    assert api.counter('1:10', '终湮降临') == 0
    gain(api, '1:11')
    assert api.counter('1:11', '终湮降临') == 0


def test_revived_before_turn_end_is_not_a_first_death():
    """死亡后被（战报同步或复生）救回的单位不算首次死亡：不清点也不封禁（10.42.34 记录 25 的 1:5）。"""
    engine, api = battle()
    for u in api.units(1):
        gain(api, u.uid, 5)
    engine.destroy('0:1', '1:10', 1000000, '测试')
    engine.sync_unit('1:10', hp=1000000)
    engine.end_turn(1)
    assert api.counter('1:10', '终湮封禁') == 0
    assert api.counter('1:10', '终湮降临') == 6
    assert api.counter('1:11', '终湮降临') == 6
    assert api.counter('1:12', '终湮降临') == 6


def test_player_turn_end_does_not_settle():
    engine, api = battle()
    for u in api.units(1):
        gain(api, u.uid, 5)
    engine.destroy('0:1', '1:10', 1000000, '测试')
    engine.end_turn(0)                              # 玩家阵的完整回合结束：不清点也不加点
    assert api.counter('1:10', '终湮封禁') == 0
    assert api.counter('1:11', '终湮降临') == 5


@pytest.mark.parametrize('job,expected', [('38-31', '神速'), (22, '神攻'), ('28', None),
                                         ('29-23-24', '神平衡'), (24, '神盾'), (None, None),
                                         ('19,29-23', '神平衡'), ('坏值', None)])
def test_base_job(job, expected):
    from aoqi_sim.handlers.scene_zhongyan import base_job
    assert base_job(job) == expected


def test_points_capped_at_nine():
    engine, api = battle(28)
    gain(api, '1:10', 12)
    assert api.counter('1:10', '终湮降临') == 9


def test_attack_upgrade_once():
    engine, api = battle(22)
    gain(api, '1:10', 8)
    assert not api.has_status('1:10', '终湮灵力')
    gain(api, '1:10', 1)
    gain(api, '1:10', 3)
    u = api.unit('1:10')
    assert u.flat['暴击率'] == 1.8 and u.flat['暴伤提升'] == 1.5
    assert api.has_status(u.uid, '终湮灵力') and api.counter(u.uid, '终湮强化') == 1
    assert sum('疗愈衰减' in item['message'] for item in engine.unsupported_list) == 1


def test_unknown_job_unsupported_once():
    engine, api = battle()
    gain(api, '1:10')
    gain(api, '1:10', 1)
    assert sum('职业未知' in item['message'] for item in engine.unsupported_list) == 1


def test_balance_upgrade_once():
    engine, api = battle(23)
    gain(api, '1:10')
    gain(api, '1:10', 1)
    assert all(u.flat['超物攻'] == u.flat['超魔攻'] == 200000 for u in api.units(1))
    assert all(u.flat['超物攻'] == 0 for u in api.units(0))
    assert sum('75%吸血' in item['message'] for item in engine.unsupported_list) == 1


def test_shield_distribution_and_death_removes_defense():
    engine, api = battle(24)
    gain(api, '1:10')
    assert all(u.shield == 1666666 and api.status(u.uid, '坚固防御').params['value'] == 300000
               for u in api.units(1))
    gain(api, '1:10', 1)
    assert api.unit('1:10').shield == 1666666
    engine.destroy('0:1', '1:10', 10000000, '测试')
    engine.end_turn(1)                              # 清点结算时才移除最后一位神盾的强化
    assert all(not api.has_status(u.uid, '坚固防御') for u in api.units(1, alive=False))


def test_other_living_shield_holder_preserves_defense():
    engine, api = battle(24)
    api.unit('1:11').spec['job'] = 24
    gain(api, '1:10')
    gain(api, '1:11')
    assert api.status('1:12', '坚固防御').stacks == 1
    engine.destroy('0:1', '1:10', 10000000, '测试')
    engine.end_turn(1)
    assert api.has_status('1:12', '坚固防御')
    engine.destroy('0:1', '1:11', 10000000, '测试')
    engine.end_turn(1)
    assert not api.has_status('1:12', '坚固防御')


def speed_action(engine, api, values, target='0:1'):
    draws = iter(values)
    api.random = lambda: next(draws)
    engine.fire('出手后', actor=api.unit('1:10'), target=api.unit(target) if target else None)


def test_speed_vigour_random_three_without_replacement_resistance_and_cap():
    engine, api = battle(31)
    gain(api, '1:10')
    api.unit('0:1').panel['抵抗之力'] = 165
    engine.round = 1
    speed_action(engine, api, [0, 0, 0, 0])
    assert [api.unit('0:%d' % i).vigour for i in range(1, 5)] == [150, 50, 50, 150]
    speed_action(engine, api, [0, 0, 0, 0])
    speed_action(engine, api, [])
    assert api.counter('1:10', '终湮神速次数:1') == 2
    assert sum('抵抗之力是否被消耗待验证' == item['message'] for item in engine.unsupported_list) == 1
    engine.round = 2
    speed_action(engine, api, [0, .99, .99, .99])
    assert api.counter('1:10', '终湮神速次数:2') == 1


def test_speed_lock_resistance_and_next_action_duration():
    engine, api = battle(31)
    gain(api, '1:10')
    api.unit('0:1').panel['抵抗之力'] = 264
    speed_action(engine, api, [.5])
    assert not api.has_status('0:1', '灵力枷锁')
    speed_action(engine, api, [.5], target='0:2')
    assert api.status('0:2', '灵力枷锁').duration == {'unit': '出手', 'left': 1}
    assert engine._skip_action('0:2')
    assert not api.has_status('0:2', '灵力枷锁')


@pytest.mark.parametrize('target', [None, '0:1'])
def test_speed_lock_missing_or_dead_target(target):
    engine, api = battle(31)
    gain(api, '1:10')
    api.unit('0:1').alive = False
    speed_action(engine, api, [.5], target=target)
    assert not api.has_status('0:1', '灵力枷锁')


def test_speed_souls_and_absent_resource():
    engine, api = battle(31)
    gain(api, '1:10')
    speed_action(engine, api, [.9])
    assert api.resource(0, '通灵之魂') == 4
    speed_action(engine, api, [.9])
    assert api.resource(0, '通灵之魂') == 0
    assert any('抵抗之力的判定对象不明' in item['message'] for item in engine.unsupported_list)
    engine.round = 2
    del engine.resources[0]['通灵之魂']
    speed_action(engine, api, [.9])
    assert '通灵之魂' not in engine.resources[0]


@pytest.mark.parametrize('count,draw_count', [(2, 1), (3, 4)])
def test_speed_three_targets_draws_and_fewer_take_all(count, draw_count):
    engine, api = battle(31)
    gain(api, '1:10')
    for i in range(count + 1, 5):
        api.unit('0:%d' % i).alive = False
    draws = []
    def random():
        draws.append(0)
        return 0
    api.random = random
    engine.fire('出手后', actor=api.unit('1:10'))
    assert len(draws) == draw_count
    assert all(u.vigour == 50 for u in api.units(0))


def test_scene_replay_total_end_emitted_once_and_continues():
    engine, api = battle(22)
    engine.halt_on_end = False
    api.add_counter('1:11', '终湮降临', 46, '测试')
    gain(api, '1:10')
    gain(api, '1:10', 1)
    engine.end_turn(1)
    ends = [e for e in engine.log if e['type'] == '战斗应结束']
    assert len(ends) == 1 and ends[0]['winner'] == 1 and ends[0]['reason'] == '终湮降临累计55点'
    assert api.counter('1:10', '终湮降临') == 9          # 每位精灵最多 9 点


def test_total_55_ends_and_counts_dead_units():
    engine, api = battle(22)
    api.add_counter('1:11', '终湮降临', 46, '测试')
    api.unit('1:11').alive = False
    with pytest.raises(_BattleOver) as caught:
        gain(api, '1:10')
    assert (caught.value.winner, caught.value.reason) == (1, '终湮降临累计55点')
    assert engine.log[-1]['type'] == '战斗结束'
