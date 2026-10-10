"""第四点审查回归：原始配置差异、非法面板条件和明确离线版本。"""
import pytest

from aoqi_client.extract import (SKILL_DESC_XML, SKILL_EXECUTE_XML,
                                 extract_skill_execute, extract_skill_execute_report)
from aoqi_client.resources import ResourceError, Resources, offline_fetch
from aoqi_client.snapshot import diff_snapshots
from tests.client.build import binary_data, make_swf, symbol_class
from tools.config_diff import build_snapshot_from_swf
from tools.panel_formula_check import build_report, render_markdown


def _execute_swf(extra):
    execute = ('<r><s code="01" nm="ok" eid="002" type="1" unknown="%s"/></r>' % extra).encode()
    return make_swf([binary_data(1, b'<r><s id="1" skillBaseType="normal"/></r>'),
                     binary_data(2, execute),
                     symbol_class([(1, SKILL_DESC_XML), (2, SKILL_EXECUTE_XML)])])


def test_execute_snapshot_retains_raw_attributes_and_detects_unknown_change(tmp_path):
    paths = [tmp_path / 'a.swf', tmp_path / 'b.swf']
    for path, extra in zip(paths, ('A', 'B')):
        path.write_bytes(_execute_swf(extra))
    a, b = [build_snapshot_from_swf(str(path)) for path in paths]
    row = a['tables']['SkillExecuteXML']['rows']['1']
    assert row['raw'] == {'code': '01', 'nm': 'ok', 'eid': '002', 'type': '1', 'unknown': 'A'}
    assert row['normalized'] == {'name': 'ok', 'effect_id': 2, 'type': 1}
    assert extract_skill_execute(_execute_swf('A')) == {'1': row['normalized']}
    assert extract_skill_execute_report(_execute_swf('A')) == {'1': row}
    diff = diff_snapshots(a, b)
    assert not diff['identical']
    assert diff['tables'][0]['changed'] == [
        {'key': '1', 'fields': [{'field': 'raw.unknown', 'a': 'A', 'b': 'B'}]}]


@pytest.mark.parametrize('field', ('stats', 'gifts', 'equip', 'props'))
@pytest.mark.parametrize('value', (42, 'bad', [1]))
def test_invalid_panel_object_produces_report_and_markdown(field, value):
    case = {'level': 100, 'growth': 1, 'stats': {}, 'gifts': {}, 'equip': {}, 'props': {}}
    case[field] = value
    report = build_report([case])
    item = report['cases'][0]
    assert item['status'] == 'invalid_input'
    assert item['variants'] == {} and item['implementation'] is None
    assert any(d['field'] == field for d in item['diagnostics'])
    assert '未生成结果' in render_markdown(report)


def test_start_missing_requested_manifest_does_not_use_another(tmp_path):
    play = tmp_path / 'play'
    play.mkdir()
    (play / 'versiondata~88.swf').write_bytes(b'other manifest')
    with pytest.raises(ResourceError, match='77.*不能改用其他版本'):
        offline_fetch(str(tmp_path), keys=('interfaces',), start='<r><v>77</v></r>',
                      log=lambda text: None)


def test_resources_preserves_three_field_unpack_and_optional_provenance():
    old = Resources({}, '77', {})
    files, version, urls = old
    assert (files, version, urls) == ({}, '77', {})
    assert old.provenance is None
    snap = {'manifest_version': '77'}
    current = Resources(files, version, urls, snap)
    assert tuple(current) == tuple(old) and current.provenance is snap
    assert len(current) == 3
