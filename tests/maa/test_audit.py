# -*- coding: utf-8 -*-
"""aoqi_maa.audit 单测：无战报降级、翻车阈值与归档落盘。"""
import json
import os

from aoqi_maa.audit import audit_last_battle


def test_no_report_file_when_no_id(tmp_path):
    out = audit_last_battle(out_dir=str(tmp_path))
    assert out['status'] == 'no_report_file'
    assert out['replay_consistency'] is None  # 不捏造一致率
    assert out['is_upset'] is False
    assert out['diff_report_path'] is None


def test_no_report_file_when_id_unknown(tmp_path):
    out = audit_last_battle(battle_capture_id='no-such-battle-xyz', out_dir=str(tmp_path))
    assert out['status'] == 'no_report_file'
    assert out['replay_consistency'] is None


def test_upset_archives_when_high_winrate_loses(tmp_path):
    out = audit_last_battle(battle_capture_id='cap-1', expected_win_rate=0.8,
                            actual_outcome='lose', out_dir=str(tmp_path))
    assert out['is_upset'] is True
    assert out['status'] == 'upset_archived'
    assert out['diff_report_path'] and os.path.exists(out['diff_report_path'])
    with open(out['diff_report_path'], encoding='utf-8') as fh:
        saved = json.load(fh)
    assert saved['is_upset'] is True
    assert saved['expected_win_rate'] == 0.8


def test_no_upset_below_threshold(tmp_path):
    out = audit_last_battle(battle_capture_id='cap-2', expected_win_rate=0.74,
                            actual_outcome='lose', out_dir=str(tmp_path))
    assert out['is_upset'] is False
    assert out['diff_report_path'] is None
    assert os.listdir(str(tmp_path)) == []  # 不落盘


def test_no_upset_when_actually_won(tmp_path):
    out = audit_last_battle(battle_capture_id='cap-3', expected_win_rate=0.95,
                            actual_outcome='win', out_dir=str(tmp_path))
    assert out['is_upset'] is False


def test_report_json_found_but_consistency_honest(tmp_path):
    report = tmp_path / 'battle.json'
    report.write_text(json.dumps({'battles': []}), encoding='utf-8')
    out = audit_last_battle(battle_capture_id=str(report), out_dir=str(tmp_path))
    assert out['status'] == 'report_found'
    assert out['report_kind'] == 'json'
    # 本模块不内嵌重放：一致率保持 None 并在 notes 说明（不编造）。
    assert out['replay_consistency'] is None
    assert out['notes']


def test_chinese_outcome_normalized(tmp_path):
    out = audit_last_battle(battle_capture_id='cap-4', expected_win_rate=0.9,
                            actual_outcome='失败', out_dir=str(tmp_path))
    assert out['actual_outcome'] == 'lose'
    assert out['is_upset'] is True