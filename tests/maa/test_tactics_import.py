# -*- coding: utf-8 -*-
"""aoqi_maa.tactics_import 单测：四入口点击序 + 背包拦截 + 护栏中断 + 门禁拦截（全离线）。"""
import numpy as np
import pytest

from aoqi_maa.guard import GuardBlockedError, GuardState, PermissionMode, SafetyGuard
from aoqi_maa.tactics_import import import_formation_via_tactics

GOOD_CODE = 'AQe2ExfQ==LEGEND'


class FakeController(object):
    driver = None
    last_error = ''

    def __init__(self, frame=None, click_ok=None):
        self.clicks = []
        self.imported = []
        self._frame = frame
        self._click_ok = click_ok

    def click(self, x, y):
        self.clicks.append((x, y))
        return True if self._click_ok is None else self._click_ok((x, y))

    def input_formation_code(self, xy, code):
        self.imported.append((xy, code))
        return True

    def screencap(self):
        return self._frame


def make_guard(mode=PermissionMode.SEMI_AUTO, **kw):
    kw.setdefault('stop_file', None)
    return SafetyGuard(mode=mode, **kw)


def _run(ctrl, guard=None, **kw):
    kw.setdefault('sleep_fn', lambda _t: None)
    kw.setdefault('verify_preflight', False)
    return import_formation_via_tactics(ctrl, guard, GOOD_CODE, **kw)


# ---------------------------------------------------------------- 四入口精确点击序
def test_arena_vs_entry_click_order_and_coords():
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='arena_vs')
    assert out['ok'] is True and out['import_verified'] is True
    # 默认 submit_fallback=False：输码自动弹预览，不再多点 (480,378)。
    assert [s['name'] for s in out['steps']] == [
        'enter_tactics_from_vs', 'expand_bottom_toolbar', 'open_import_modal',
        'input_formation_code', 'confirm_import_preview',
        'close_tactics_page']
    assert [tuple(s['xy']) for s in out['steps']] == [
        (269, 488), (837, 22), (325, 518), (478, 278), (660, 522), (918, 32)]
    assert ctrl.imported == [((478, 278), GOOD_CODE)]
    assert ctrl.clicks == [(269, 488), (837, 22), (325, 518), (660, 522), (918, 32)]


def test_arena_home_entry_starts_with_view_slot():
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='arena_home', slot_idx=2)
    assert out['ok'] is True
    assert out['steps'][0]['name'] == 'open_vs_popup'
    assert tuple(out['steps'][0]['xy']) == (469, 133)
    assert out['steps'][1]['name'] == 'enter_tactics_from_vs'
    assert [s['name'] for s in out['steps']][-1] == 'close_tactics_page'


def test_arena_home_requires_valid_slot():
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='arena_home')
    assert out['ok'] is False and out['error_code'] == 'invalid_slot'
    assert ctrl.clicks == [] and ctrl.imported == []


def test_paiwei_prep_entry_click_order():
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='paiwei_prep')
    assert out['ok'] is True
    assert [s['name'] for s in out['steps']] == [
        'enter_tactics_from_prep', 'expand_bottom_toolbar', 'open_import_modal',
        'input_formation_code', 'confirm_import_preview',
        'close_tactics_page']
    assert tuple(out['steps'][0]['xy']) == (236, 511)


def test_tactics_page_entry_close_after_flag():
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='tactics_page', close_after=False)
    assert out['ok'] is True
    assert out['steps'][0]['name'] == 'expand_bottom_toolbar'
    assert [s['name'] for s in out['steps']][-1] == 'confirm_import_preview'
    assert (918, 32) not in ctrl.clicks
    ctrl2 = FakeController()
    out2 = _run(ctrl2, make_guard(), entry='tactics_page', close_after=True)
    assert out2['steps'][-1]['name'] == 'close_tactics_page'


def test_submit_fallback_can_be_disabled():
    # 默认即 False（不再多点）；显式 False 同样不出现该步。
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='arena_vs', submit_fallback=False)
    assert out['ok'] is True
    assert 'import_submit_fallback' not in [s['name'] for s in out['steps']]
    assert (480, 378) not in ctrl.clicks


def test_submit_fallback_explicit_true_keeps_fallback_click():
    # 显式兜底仍保留：预览未自动弹出时才补点 (480,378)。
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='arena_vs', submit_fallback=True)
    assert out['ok'] is True
    assert [s['name'] for s in out['steps']] == [
        'enter_tactics_from_vs', 'expand_bottom_toolbar', 'open_import_modal',
        'input_formation_code', 'import_submit_fallback', 'confirm_import_preview',
        'close_tactics_page']
    assert [tuple(s['xy']) for s in out['steps']] == [
        (269, 488), (837, 22), (325, 518), (478, 278), (480, 378), (660, 522), (918, 32)]
    assert (480, 378) in ctrl.clicks


def test_invalid_entry_and_code_rejected_without_clicks():
    ctrl = FakeController()
    out = _run(ctrl, make_guard(), entry='nowhere')
    assert out['ok'] is False and out['error_code'] == 'invalid_entry'
    out2 = import_formation_via_tactics(ctrl, make_guard(), 'BAD', entry='arena_vs',
                                        sleep_fn=lambda _t: None, verify_preflight=False)
    assert out2['ok'] is False and out2['error_code'] == 'invalid_formation_code'
    assert ctrl.clicks == [] and ctrl.imported == []


# ---------------------------------------------------------------- 背包前置拦截
def test_backpack_missing_pets_blocks_import():
    ctrl = FakeController()
    verdict = {'ok': False, 'pets': [
        {'race_id': 7580, 'base_race_id': 7580, 'name': '终湮神', 'status': '背包'},
        {'race_id': 7573, 'base_race_id': 7573, 'name': '终湮魔誓', 'status': '仓库'},
        {'race_id': 9999, 'base_race_id': 9999, 'name': None, 'status': '未拥有'}],
        'summary': {'背包': 1, '仓库': 1, '未拥有': 1}}
    out = _run(ctrl, make_guard(), entry='arena_vs', check_backpack=True,
               backpack_check_fn=lambda code, path=None: verdict)
    assert out['ok'] is False and out['error_code'] == 'pets_not_in_backpack'
    assert {m['status'] for m in out['missing_pets']} == {'仓库', '未拥有'}
    assert ctrl.clicks == [] and ctrl.imported == []  # 残阵绝不导入


def test_backpack_all_in_bag_passes():
    ctrl = FakeController()
    verdict = {'ok': True, 'pets': [{'race_id': 7580, 'base_race_id': 7580, 'name': 'x', 'status': '背包'}],
               'summary': {'背包': 1, '仓库': 0, '未拥有': 0}}
    out = _run(ctrl, make_guard(), entry='arena_vs', check_backpack=True,
               backpack_check_fn=lambda code, path=None: verdict)
    assert out['ok'] is True


def test_backpack_unavailable_only_records():
    # roster 不可读时只记录 backpack_check，不误判缺精灵、不拦导入。
    ctrl = FakeController()
    verdict = {'ok': False, 'error': 'roster.json 读取失败', 'pets': [], 'summary': {}}
    out = _run(ctrl, make_guard(), entry='arena_vs', check_backpack=True,
               backpack_check_fn=lambda code, path=None: verdict)
    assert out['backpack_check']['error'] == 'roster.json 读取失败'
    assert out['ok'] is True


# ---------------------------------------------------------------- 护栏中断
def test_observe_guard_blocks_at_entry():
    ctrl = FakeController()
    out = _run(ctrl, make_guard(PermissionMode.OBSERVE), entry='arena_vs')
    assert out['ok'] is False and out['error_code'] == 'guard_blocked'
    assert out.get('guard_reason') == 'observe_mode'
    assert ctrl.clicks == [] and ctrl.imported == []


def test_stop_midway_aborts_before_next_click():
    guard = make_guard()
    ctrl = FakeController()
    orig_click = ctrl.click
    state = {'n': 0}
    def clicking(x, y):
        state['n'] += 1
        if state['n'] == 2:
            guard.stop()  # 第二步后急停，第三步前必拦
        return orig_click(x, y)
    ctrl.click = clicking
    out = _run(ctrl, guard, entry='arena_vs')
    assert out['ok'] is False and out['error_code'] == 'guard_blocked'
    assert out.get('failed_step') == 'open_import_modal'
    assert [s['name'] for s in out['steps']] == ['enter_tactics_from_vs', 'expand_bottom_toolbar']
    assert ctrl.imported == []


def test_step_click_failure_aborts():
    ctrl = FakeController(click_ok=lambda xy: xy != (837, 22))
    out = _run(ctrl, make_guard(), entry='arena_vs')
    assert out['ok'] is False and out['error_code'] == 'step_click_failed'
    assert out.get('failed_step') == 'expand_bottom_toolbar'
    assert ctrl.imported == []


# ---------------------------------------------------------------- 视觉门禁
def _colorful_frame():
    rng = np.random.default_rng(3)
    return rng.integers(0, 256, size=(560, 960, 3), dtype=np.uint8)


def test_preflight_passes_with_colorful_frame():
    ctrl = FakeController(frame=_colorful_frame())
    out = _run(ctrl, make_guard(), entry='arena_vs', verify_preflight=True)
    assert out['ok'] is True and out['preflight_ok'] is True


def test_preflight_failure_blocks_with_detail():
    ctrl = FakeController(frame=np.zeros((560, 960, 3), dtype=np.uint8))
    out = _run(ctrl, make_guard(), entry='arena_vs', verify_preflight=True)
    assert out['ok'] is False and out['error_code'] == 'preflight_sanity_failed'
    assert out['import_verified'] is True  # 阵已导入、门禁拦截开战
    assert out['preflight_reasons']


def test_preflight_paiwei_prep_entry_uses_prep_gate():
    ctrl = FakeController(frame=_colorful_frame())
    out = _run(ctrl, make_guard(), entry='paiwei_prep', verify_preflight=True)
    assert out['ok'] is True and out['preflight_ok'] is True
    assert out['preflight'].get('left_unit_count', 0) >= 5

