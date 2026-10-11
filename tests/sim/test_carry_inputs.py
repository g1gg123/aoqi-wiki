"""三类携带的输入分流回归。"""
import pytest

from aoqi_sim import lineup
from aoqi_sim.inputs import _assemble
from tests.sim.test_lineup import trial_src, side, raw, opponent


def carry_src(kind):
    src = trial_src()
    src['carry'] = [{'type': kind, 'carriers': [6982], 'carried': [7577],
                     'desc': '生命值与生命上限提升50%'}]
    return src


@pytest.mark.parametrize('kind', ['神使', '天觉召唤', '书灵'])
def test_trial_three_carry_kinds(kind):
    src = carry_src(kind)
    units, codes, warnings, info = lineup.side_build(
        src, side([{'p': 0, 'r': 6982, 'ar': 2, 'a': {'p': 0, 'r': 7577}}],
                  {'a0': {'panel_override': {'生命': 123456}}}), 0)
    owner = units[0]
    assert len(units) == (2 if kind == '神使' else 1)
    if kind == '天觉召唤':
        assert owner['summon']['panel']['生命'] == 123456
        assert owner['summon']['slot'] is None
        assert owner['summon']['relation'] == {'kind': '天觉契约', 'owner': owner['uid']}
        _assemble(src, units, set(), (), codes, {})
        assert owner['summon']['base_race_id'] == 7577
    if kind == '书灵':
        assert owner['book_race'] == 7577
        assert owner['book_effects'] == ['生命值与生命上限提升50%']
    assert '0:200' in info
    assert owner['initial']['computed'] is True


@pytest.mark.parametrize('kind', ['神使', '天觉召唤', '书灵'])
def test_opponent_three_carry_kinds(kind):
    src = carry_src(kind)
    formation, units, codes, extra, warnings = lineup.lineup_from_opponent(
        src, opponent('11#0#0#0#0#0#0#0#0', [raw(11, cepi=12), raw(12, race=7577)]))
    assert len(units) == (2 if kind == '神使' else 1)
    assert formation['ps'][0]['ar'] == 2
    if kind == '天觉召唤':
        assert units[0]['summon']['uid'] == '1:12'
    if kind == '书灵':
        assert units[0]['book_race'] == 7577


def test_opponent_rejects_unmatched_original_race():
    src = carry_src('天觉召唤')
    src['carry'][0]['carriers'] = [9999]
    _, units, _, _, warnings = lineup.lineup_from_opponent(
        src, opponent('11#0#0#0#0#0#0#0#0', [raw(11, cepi=12), raw(12, race=7577)]))
    assert len(units) == 1
    assert any('携带配置' in message for message in warnings)


@pytest.mark.parametrize('kind', ['神使', '天觉召唤', '书灵'])
def test_from_formation_three_carry_kinds(kind):
    from aoqi_sim.inputs import from_formation
    from tests.sim.test_inputs import formation_src, formation_code, ROSTER, LINEUP
    src = formation_src()
    src['carry'] = [{'type': kind, 'carriers': [7580], 'carried': [7573],
                     'desc': '生命值与生命上限提升50%'}]
    inp, warnings = from_formation(src, formation_code('{v0sc{h{i-1}p{i-1}}ps[{p0r7580ar2a{p0r7573}}]}'),
                                  ROSTER, LINEUP, extras={4: {'panel_override': {'生命': 3456789}}})
    mine = [u for u in inp['units'] if u['team'] == 0]
    assert len(mine) == (2 if kind == '神使' else 1)
    assert inp['heroes']['0'] is None
    assert inp['sources']['formation_code']['psychic_skill'] is None
    if kind == '天觉召唤':
        assert mine[0]['summon']['panel']['生命'] == 3456789
        assert mine[0]['summon']['base_race_id'] == 7573
    if kind == '书灵':
        assert mine[0]['book_race'] == 7573


def test_from_report_identifies_summon_with_own_record():
    from aoqi_sim.inputs import from_report
    from tests.sim.test_inputs import src_stub, fighter
    src = src_stub()
    src['dictionary'] = {'7580': {'groupRaceId': 0}, '7573': {'groupRaceId': 0}}
    src['carry'] = [{'type': '天觉召唤', 'carriers': [7580], 'carried': [7573], 'desc': ''}]
    owner = fighter(0, 11, 0, 0, 3708082, 107580, 207580)
    linked = fighter(0, 12, 2, 2, 8029272, 107573, 207573)
    owner['race_id'], linked['race_id'] = 7580, 7573
    linked['identity_flags'] = {'ibs': True}
    inp, _ = from_report(src, {'fighters': [owner, linked], 'actions': []}, {})
    assert inp['units'][1]['relation'] == {'kind': '天觉契约', 'owner': '0:11'}
    assert 'computed' not in inp['units'][1]['initial']


def test_almighty_skin_keeps_its_form_skills():
    src = carry_src('天觉召唤')
    src['dictionary']['7588'] = {'groupRaceId': 7580}
    src['dictionary']['7580'] = {'groupRaceId': 0}
    src['dictionary']['7589'] = {'norSkillNo': 107589, 'ultSkillNo': 207589}
    src['almighty'] = {7588: {'hero': '增加生命50000点', 'summon': '召唤', 'psychic': '龙形态', 'form': 7589}}
    unit = {'uid': '0:1', 'race_id': 7588, 'name': '龙尊皮肤', 'plugins': [],
            'skills': {'normal': {'clauses': []}, 'ultimate': {'clauses': []}}, 'tags': []}
    _assemble(src, [unit], set(), (), {}, {})
    assert unit['almighty']['form'] == 7589
    assert unit['form_skills']['normal']['id'] == 107589


def test_computed_initial_defers_hero_and_anti_crit_after_book():
    src = carry_src('书灵')
    unit = {'uid': '0:1', 'race_id': 6982, 'panel': {'生命': 101, '防暴率': 2.0,
            '超物攻': 1, '超魔攻': 1, '超物防': 1, '超魔防': 1}, 'initial': None,
            'book_race': 7577, 'book_effects': ['生命值与生命上限提升50%']}
    lineup.fill_initial(src, [unit], {'hp': 50, 'stats': 25})
    assert unit['initial']['max_hp'] == 251   # floor((floor(101×1.5)+50)×1.25)
    assert unit['initial']['runtime_max_hp'] == 101
    assert unit['initial']['runtime_hp'] == 101
    assert unit['initial']['defer_hp'] is True
    assert unit['initial']['hero_hp'] == 50
    assert unit['initial']['anti_crit_hp_rate'] == 0.25


def test_display_initial_matches_three_dragon_life_numbers():
    src = {'dictionary': {'7580': {}, '7573': {'legendSkillNo': 927573}},
           'skills': {'927573': {'desc': '进入战斗时，若己阵使用了灵初路因加德，则获得生命与生命上限提升100%'}},
           'almighty': {7580: {'hero': '基础效果：己阵精灵增加生命50000点'}}}
    def unit(uid, race, hp):
        return {'uid': uid, 'race_id': race, 'initial': None,
                'panel': {'生命': hp, '超物攻': 1, '超魔攻': 1, '超物防': 1, '超魔防': 1}}
    owner = unit('0:1', 7580, 3658082)
    child = unit('0:2', 7573, 3964636)
    manual = unit('0:3', 7573, 3964636)
    child['relation'] = {'kind': '天觉契约', 'owner': owner['uid']}
    owner['summon'] = child
    lineup.fill_initial(src, [owner, manual], None)
    assert owner['initial']['max_hp'] == 3708082
    assert child['initial']['max_hp'] == 8029272
    assert manual['initial']['max_hp'] == 7979272
    assert child['initial']['runtime_max_hp'] == 3964636


@pytest.mark.parametrize('normal_hp', [0, 12345])
def test_whiteboard_receives_superhero_once_in_preview_and_runtime(monkeypatch, normal_hp):
    import copy
    from aoqi_sim.engine import Engine
    from tests.sim.test_lineup import WB
    from tests.sim.test_carry_runtime import owner as runtime_owner
    from tests.sim.simbuild import make_input, make_unit
    src = trial_src()
    src['dictionary']['7580'] = dict(src['dictionary']['6982'], raceId=7580)
    src['base'][7580] = copy.deepcopy(src['base'][6982])
    src['ideals']['PET_CONFIGS']['7580'] = src['ideals']['PET_CONFIGS']['6982']
    src['almighty'] = {7580: runtime_owner()['almighty']}
    hero = {'hp': normal_hp, 'stats': 0, 'skill_id': 306486}
    monkeypatch.setattr(lineup, 'hero_entry', lambda *_args: hero)
    units, _, _, _ = lineup.side_build(src, side(
        [{'p': 0, 'r': 7580}, {'p': 1, 'r': 166645}], {'p1': WB},
        sc={'h': {'i': 306486}}), 0)
    whiteboard = units[1]
    expected = 10000000 + lineup.WHITEBOARD_HP_BASE + normal_hp + 50000
    assert whiteboard['initial']['max_hp'] == expected
    lineup.fill_initial(src, units, hero)
    assert whiteboard['initial']['max_hp'] == expected
    _assemble(src, units, set(), (), {}, {})
    engine = Engine(make_input(units + [make_unit(1, 9, 0)], heroes={'0': hero, '1': None}), {}, handlers={}, scene_handlers={})
    engine.begin()
    assert engine.units[whiteboard['uid']].max_hp == expected
    assert engine.units[whiteboard['uid']].hp == expected


@pytest.mark.parametrize('team', [0, 1])
def test_report_clone_flag_precedes_summon_appearance(team):
    from aoqi_sim.inputs import from_report
    from tests.sim.test_inputs import src_stub, fighter
    src = src_stub()
    src['dictionary'] = {'7580': {'groupRaceId': 0}, '7573': {'groupRaceId': 0}}
    src['carry'] = [{'type': '天觉召唤', 'carriers': [7580], 'carried': [7573], 'desc': ''}]
    owner = fighter(team, 11, 0, 0, 3708082, 107580, 207580)
    clone = fighter(team, 12, 2, 2, 8029272, 107573, 207573)
    owner['race_id'], clone['race_id'] = 7580, 7573
    clone['identity_flags'] = {'ias': True, 'ibs': True}
    inp, _ = from_report(src, {'fighters': [owner, clone], 'actions': []}, {})
    assert (inp['units'][1].get('relation') or {}).get('kind') != '天觉契约'


def test_report_appearance_does_not_replace_another_contract_owner():
    from aoqi_sim.inputs import from_report
    from tests.sim.test_inputs import src_stub, fighter
    src = src_stub()
    src['dictionary'] = {'7580': {'groupRaceId': 0}, '7573': {'groupRaceId': 0}, '6982': {}}
    src['carry'] = [{'type': '天觉召唤', 'carriers': [7580], 'carried': [7573], 'desc': ''}]
    dragon = fighter(0, 11, 0, 0, 3708082, 107580, 207580)
    linked = fighter(0, 12, 2, 2, 8029272, 107573, 207573)
    actual_owner = fighter(0, 13, 1, 1, 100, 106982, 206982)
    dragon['race_id'], linked['race_id'] = 7580, 7573
    linked['identity_flags'] = {'ias': False, 'ibs': True}
    inp, _ = from_report(src, {'fighters': [dragon, linked, actual_owner], 'actions': []},
                         {13: raw(13, sppl={'id': 12})})
    assert inp['units'][1]['relation'] == {'kind': '契约', 'owner': '0:13'}
