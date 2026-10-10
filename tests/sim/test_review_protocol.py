import copy

from aoqi_client.protocol import effective_super_skill, flag_of, skill_owner
from aoqi_client.panel_check import official_panel
from aoqi_sim.inputs import _identify_clones, _summon_records, from_report
from aoqi_sim.replay import replay
from tests.sim.test_protocol_inputs import clone_owner, unit, two_team_report, battle_of, PLUGINS
from tests.sim.test_replay_observation import with_change
from tests.sim.test_replay import battle, good_records, units
from tests.sim.simbuild import make_input


def test_invalid_flag_does_not_become_true():
    assert flag_of(2) is None
    assert flag_of(-1) is None


def test_invalid_first_unique_skill_does_not_select_second():
    value, problems = effective_super_skill('bad,207580', '307580')
    assert value is None and problems


def test_existing_long_race_is_not_a_skill_number():
    result = skill_owner({'dictionary': {'166645': {}}}, 116664, 166645)
    assert result['candidate_race_id'] == 166645 and result['owned']


def test_multiple_clone_owners_are_not_selected_by_iteration_order():
    first, second = clone_owner(), clone_owner()
    second['uid'], second['fighter_id'] = '0:2', 2
    clone = unit('0:3', 0, 5, 7532, observation={'ias': True})
    linked, warnings = [], []
    _identify_clones([first, second, clone, unit('1:4', 1, 4, 7532)], warnings, linked)
    assert clone['relation'] is None and linked == []
    assert any('主人' in message and '不唯一' in message for message in warnings)


def test_replication_event_cannot_turn_clone_into_contract():
    raw = two_team_report([
        {'id': 1, 'raceId': 6777, 'name': '以撒', 'hp': 100, 'maxHp': 100, 'vigour': 0, 'x': 0, 'y': 0},
        {'id': 2, 'raceId': 7532, 'name': '改名的克隆', 'hp': 100, 'maxHp': 100, 'vigour': 0,
         'x': 1, 'y': 0, 'ias': True}],
        enemy_cts=[{'id': 3, 'raceId': 7532, 'hp': 100, 'maxHp': 100, 'vigour': 0, 'x': 0, 'y': 0}],
        actions=[{'cti': 0, 'cci': 1, 'si': 106777, 'ses': 1, 'csn': 1, 'cn': {},
                  'trl': [{'tti': 0, 'tci': 1, 'tn': {'rl': [{'t': 5, 'ti': 0, 'ci': 2, 'o': 1}]}}]}])
    src = {'dictionary': {'6777': {'raceId': 6777}, '7532': {'raceId': 7532}}, 'skills': {}}
    result, _ = from_report(src, battle_of(raw), {}, plugins=PLUGINS)
    clone = next(u for u in result['units'] if u['uid'] == '0:2')
    assert clone['relation']['kind'] == '克隆'
    assert not result['sources']['contracts']


def test_appearance_matches_explicit_team_with_duplicate_fighter_ids():
    raw = two_team_report([], actions=[{'cti': 1, 'cci': 1, 'cn': {}, 'trl': [
        {'tti': 1, 'tci': 1, 'tn': {'rl': [{'t': 3, 'ti': 1, 'ci': 2}]}}]}])
    indexed = {(team, str(fid)): {'uid': '%d:%d' % (team, fid)} for team in (0, 1) for fid in (1, 2)}
    result = _summon_records(battle_of(raw), indexed)
    assert result[0][0] == '1:1' and result[0][1]['uid'] == '1:2'


def test_target_change_observes_target_instead_of_source():
    records = good_records()
    with_change(records[0], {'t': 6, 'o': 2, 'ca': '26'})
    records[0]['changes'][0]['subject'] = {'team_id': 1, 'fighter_id': 2}
    observed = replay(make_input(units()), battle(records), {})['observation_sync']
    assert observed['events'][0]['unit'] == '1:2'


def test_different_records_do_not_share_a_global_changeset_key():
    records = good_records()
    with_change(records[0], {'t': 1, 'o': 1, 'cr': 7654})
    with_change(records[2], {'t': 1, 'o': 1, 'cr': 7655})
    # 两条记录都是同一个单位，无 changeset；第二次变身不能被吞掉。
    records[2]['changes'][0]['subject'] = copy.deepcopy(records[0]['source'])
    observed = replay(make_input(units()), battle(records), {})['observation_sync']
    assert [e['race_id'] for e in observed['events']] == [7654, 7655]


def test_bytecode_formula_does_not_add_defence_equipment_and_scales_extra_speed():
    panel = official_panel(100, 1, {'超物防种族': 1000}, {},
                           {'超物防': 7000}, {'速度': 200})
    assert panel['超物防'] == 12000
    assert panel['速度'] == 110
    assert '超魔攻' in panel and '超魔防' in panel


def test_only_duplicate_payload_in_same_record_is_suppressed():
    records = good_records()
    with_change(records[0], {'t': 1, 'o': 1, 'cr': 7654})
    records[0]['changes'].append(copy.deepcopy(records[0]['changes'][0]))
    observed = replay(make_input(units()), battle(records), {})['observation_sync']
    assert len(observed['events']) == 1 and observed['duplicate_skipped'] == 1


def test_consecutive_transform_and_restore_preserve_first_origin():
    records = good_records()
    for record, race in zip(records, (7654, 7655, 101)):
        with_change(record, {'t': 1, 'o': 1, 'cr': race})
        record['changes'][0]['subject'] = copy.deepcopy(records[0]['source'])
    observed = replay(make_input(units()), battle(records), {})['observation_sync']
    events = observed['events']
    assert [e['after']['race_id'] for e in events] == [7654, 7655, 101]
    assert events[1]['before']['race_id'] == 7654
    assert len({e['after']['trans_from_race_id'] for e in events}) == 1


def test_unconfirmed_change_does_not_update_observation_state():
    records = good_records()
    with_change(records[0], {'t': 1, 'cr': 7654})
    observed = replay(make_input(units()), battle(records), {})['observation_sync']
    event = observed['events'][0]
    assert event['before'] == event['after']


def test_before_and_after_changes_are_ordered_by_timing():
    from aoqi_client.protocol import normalize_change_record
    records = good_records()
    with_change(records[0], {'t': 6, 'o': 2, 'ca': '26'})
    early = {'t': 6, 'o': 1, 'ca': '24'}
    records[0]['changes'].append({'path': records[0]['path'] + '/cn/rl/1',
                                  'raw': early, 'normalized': normalize_change_record(early)})
    observed = replay(make_input(units()), battle(records), {})['observation_sync']
    assert [e['timing'] for e in observed['events']] == [1, 2]
    assert observed['events'][1]['before']['race_type_ids'] == [24]
    assert observed['events'][1]['after']['race_type_ids'] == [26]
