# -*- coding: utf-8 -*-
"""aoqi_maa.paiwei_flow 单测：未校准拒点/消费拦截/三层退避/semi_auto 停手（全离线）。"""
import os

import numpy as np
import pytest

from aoqi_maa.guard import PermissionMode, SafetyGuard
from aoqi_maa.paiwei_flow import PAIWEI_LAYOUT, PaiweiFlow, UNCALIBRATED_COORDS
from aoqi_maa.solver_bridge import CounterCache

GOOD_CODE = 'AQe2ExfQ==LEGEND'


def make_guard(mode=PermissionMode.SEMI_AUTO):
    return SafetyGuard(mode=mode, stop_file=None)


def make_snapshot(key='pk1'):
    return {'key': key, 'cmd': '16_6_11', 'mode': 'paiwei', 'uid': 9, 'name': '匹配对手',
            'message': {'_cmd': '16_6_11', 'bi': 25,
                        'p': {'rival': {'cf': {'ps': '101#102#0#0#0#0#0#0#0'},
                                      'cl': [{'id': 101, 'r': 7580}, {'id': 102, 'r': 7573}]}}},
            'warnings': []}


class FakeController(object):
    driver = None
    last_error = ''
    def __init__(self):
        self.clicks = []
        self.imported = []
    def screencap(self):
        # 彩色噪声帧: 战前门禁判「在阵」需高饱和+高std (黑帧会被门禁拦下, 非本测意图)。
        rng = np.random.default_rng(7)
        return rng.integers(0, 256, size=(560, 960, 3), dtype=np.uint8)
    def click(self, x, y):
        self.clicks.append((x, y))
        return True
    def click_read_only(self, x, y):
        self.clicks.append((x, y))
        return True
    def input_formation_code(self, xy, code):
        self.imported.append((xy, code))
        return True


class FakeLive(object):
    def __init__(self, snap=None):
        self._snap = snap
    def list_snapshots(self):
        return []
    def wait_new_snapshot(self, prev_keys, timeout=4.0):
        return self._snap


def test_layout_calibrated_and_uncalibrated():
    assert PAIWEI_LAYOUT['paiwei_open_rank_xy'] == (798, 279)
    assert PAIWEI_LAYOUT['paiwei_defend_close_xy'] == (890, 47)
    assert PAIWEI_LAYOUT['paiwei_main_close_xy'] == (912, 40)
    assert PAIWEI_LAYOUT['paiwei_defend_buttons'] == [(780, 170), (780, 245), (780, 320), (780, 395)]
    for k in UNCALIBRATED_COORDS:
        assert PAIWEI_LAYOUT[k] is None


def test_match_uncalibrated_rejected_without_clicks(tmp_path):
    # 显式把关键坐标传 None 才触发拒点（默认表已固化, 不再默认未校准）。
    ctrl = FakeController()
    flow = PaiweiFlow(controller=ctrl, live_session=FakeLive(make_snapshot()),
                      guard=make_guard(), counter_cache=CounterCache(path=str(tmp_path / 'c.json')))
    out = flow.match_and_prepare(paiwei_coords={'paiwei_match_start_xy': None,
                                                'paiwei_prep_import_field_xy': None,
                                                'paiwei_prep_confirm_xy': None})
    assert out['ok'] is False and out['error_code'] == 'paiwei_coords_uncalibrated'
    assert out['missing_coords'] and ctrl.clicks == [] and ctrl.imported == []


def test_detect_blacklist_blocks(tmp_path):
    guard = make_guard()
    flow = PaiweiFlow(controller=FakeController(), guard=guard)
    frame = np.zeros((560, 960, 3), dtype=np.uint8) + 120
    state = flow.detect_screen_state(frame=frame, ocr_texts=['钻石购买'])
    assert state['blocked_by_guard'] is True


def test_match_semi_auto_stops_before_battle(tmp_path):
    ctrl = FakeController()
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    cache.put('pk1', {'candidates': [{'formation_code': GOOD_CODE}], 'risk_flags': []})
    flow = PaiweiFlow(controller=ctrl, live_session=FakeLive(make_snapshot()),
                      guard=make_guard(PermissionMode.SEMI_AUTO), counter_cache=cache)
    coords = {'paiwei_match_start_xy': (10, 10), 'paiwei_prep_import_field_xy': (20, 20),
              'paiwei_prep_confirm_xy': (30, 30)}
    import aoqi_maa.paiwei_flow as pf
    orig = pf.persist_snapshot
    pf.persist_snapshot = lambda snap: None
    try:
        out = flow.match_and_prepare(paiwei_coords=coords, navigate_tactics=False, check_backpack=False)
    finally:
        pf.persist_snapshot = orig
    assert out.get('awaiting_human_confirm') is True
    assert out['tier'] == 'L1_cache'
    assert ctrl.imported and ctrl.imported[0][1] == GOOD_CODE


def test_observe_blocked_at_import(tmp_path):
    flow = PaiweiFlow(controller=FakeController(), live_session=FakeLive(make_snapshot()),
                      guard=make_guard(PermissionMode.OBSERVE),
                      counter_cache=CounterCache(path=str(tmp_path / 'c.json')))
    out = flow.match_and_prepare(paiwei_coords={'paiwei_match_start_xy': (1, 1),
                                                'paiwei_prep_import_field_xy': (2, 2),
                                                'paiwei_prep_confirm_xy': (3, 3)})
    assert out['error_code'] == 'guard_blocked'

# ---------------------------------------------------------------- 固化坐标/门禁/三段结算（Step3+4）
def test_layout_solidified_coords():
    assert PAIWEI_LAYOUT['start_match_xy'] == (367, 368)
    assert PAIWEI_LAYOUT['cancel_match_xy'] == (367, 368)
    assert PAIWEI_LAYOUT['paiwei_match_start_xy'] == (367, 368)
    assert PAIWEI_LAYOUT['prep_formation_xy'] == (236, 511)
    assert PAIWEI_LAYOUT['prep_ready_xy'] == (484, 420)
    assert PAIWEI_LAYOUT['prep_close_xy'] == (879, 44)  # 准备页蓝底白叉, 不是战术页 (918,32)
    assert PAIWEI_LAYOUT['prep_countdown_roi'] == (430, 332, 100, 32)
    flow_xy = PAIWEI_LAYOUT['prep_tactics_flow']
    assert flow_xy == {'tactics_top_tab_xy': (837, 22), 'tactics_import_xy': (325, 518),
                       'import_field_xy': (478, 278), 'import_preview_confirm_xy': (660, 522),
                       'tactics_close_xy': (918, 32)}
    assert PAIWEI_LAYOUT['result_step1_confirm_xy'] == (488, 369)
    assert PAIWEI_LAYOUT['result_step2_confirm_xy'] == (480, 498)
    assert PAIWEI_LAYOUT['result_step3_close_xy'] == (480, 525)
    assert PAIWEI_LAYOUT['battle_skip_xy'] == (936, 541)
    assert UNCALIBRATED_COORDS == ['paiwei_ban_slot_xy', 'paiwei_challenge_xy', 'paiwei_lock_xy']
    assert len(PAIWEI_LAYOUT['prep_left_slots_rois']) == 9


def test_deadline_default_is_90_and_accepts_small():
    import inspect as _inspect
    sig = _inspect.signature(PaiweiFlow.match_and_prepare)
    assert sig.parameters['deadline_sec'].default == 90.0
    assert sig.parameters['navigate_tactics'].default is True
    assert sig.parameters['check_backpack'].default is True


def test_preflight_on_real_prep_frame():
    from PIL import Image
    from aoqi_maa.paiwei_flow import inspect_paiwei_prep_preflight
    path = 'output/maa_agent/poc/sample/live_paiwei_prep.png'
    if not os.path.exists(path):
        pytest.skip('实机截图不在本 checkout')
    frame = np.asarray(Image.open(path).convert('RGB'))
    out = inspect_paiwei_prep_preflight(frame)
    assert out['left_unit_count'] == 5
    assert out['has_hero_skill'] is False
    assert out['ok'] is False and out['error_code'] == 'preflight_sanity_failed'
    assert len(out['slots']) == 9


def test_close_result_sequence_clicks_three_steps_in_order(tmp_path):
    ctrl = FakeController()
    flow = PaiweiFlow(controller=ctrl, guard=make_guard(), sleep_fn=lambda _s: None)
    out = flow.close_result_sequence()
    assert out['ok'] is True
    assert [s['xy'] for s in out['steps']] == [[488, 369], [480, 498], [480, 525]]
    assert ctrl.clicks == [(488, 369), (480, 498), (480, 525)]


def test_close_result_sequence_observe_blocked(tmp_path):
    ctrl = FakeController()
    flow = PaiweiFlow(controller=ctrl, guard=make_guard(PermissionMode.OBSERVE))
    out = flow.close_result_sequence()
    assert out['ok'] is False and out['error_code'] == 'guard_blocked'
    assert ctrl.clicks == []


def test_pipeline_nodes_and_templates_exist():
    import json as _json
    import aoqi_maa.paiwei_flow as _pf
    base = os.path.join(os.path.dirname(os.path.abspath(_pf.__file__)), 'resources')
    data = _json.load(open(os.path.join(base, 'pipeline', 'paiwei.json'), encoding='utf-8'))
    assert data['paiwei_home']['target'] == [367, 368]
    assert data['paiwei_result_step1']['next'] == 'paiwei_result_step2'
    assert data['paiwei_result_step2']['next'] == 'paiwei_result_step3'
    assert data['paiwei_result_step3']['next'] == 'paiwei_home'
    assert 'paiwei_consume_block' in data
    for img in ('paiwei_start_match.png', 'paiwei_prep_ready.png', 'paiwei_prep_close.png'):
        assert os.path.exists(os.path.join(base, 'image', img)), img



# ---------------------------------------------------------------- 完整导航一条龙（规格书 §2.2）
def _seed_cache(cache):
    cache.put('pk1', {'candidates': [{'formation_code': GOOD_CODE}], 'risk_flags': []})


def test_match_default_nav_semi_stops_at_prep(tmp_path, monkeypatch):
    import aoqi_maa.paiwei_flow as pf
    monkeypatch.setattr(pf, 'persist_snapshot', lambda snap: None)
    ctrl = FakeController()
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    _seed_cache(cache)
    flow = PaiweiFlow(controller=ctrl, live_session=FakeLive(make_snapshot()),
                      guard=make_guard(PermissionMode.SEMI_AUTO), counter_cache=cache,
                      sleep_fn=lambda _s: None)
    out = flow.match_and_prepare(check_backpack=False)
    assert out['ok'] is True
    assert out['awaiting_human_confirm'] is True
    assert out['import_verified'] is True
    assert out['preflight_ok'] is True
    assert (484, 420) not in ctrl.clicks  # semi_auto 停准备页，绝不点准备
    assert (236, 511) in ctrl.clicks  # 完整导航从阵型入口进战术页
    assert [s['name'] for s in out['import_steps']][0] == 'enter_tactics_from_prep'


def test_match_default_nav_full_clicks_ready(tmp_path, monkeypatch):
    import aoqi_maa.paiwei_flow as pf
    monkeypatch.setattr(pf, 'persist_snapshot', lambda snap: None)
    ctrl = FakeController()
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    _seed_cache(cache)
    flow = PaiweiFlow(controller=ctrl, live_session=FakeLive(make_snapshot()),
                      guard=make_guard(PermissionMode.FULL_AUTO), counter_cache=cache,
                      sleep_fn=lambda _s: None)
    out = flow.match_and_prepare(check_backpack=False, wait_result=False)
    assert out['ok'] is True and out['started'] is True
    assert (484, 420) in ctrl.clicks  # full_auto 真正点准备开战


def test_match_timeout_clicks_cancel_and_reports(tmp_path):
    ctrl = FakeController()
    flow = PaiweiFlow(controller=ctrl, live_session=FakeLive(None),
                      guard=make_guard(), counter_cache=CounterCache(path=str(tmp_path / 'c.json')),
                      sleep_fn=lambda _s: None)
    out = flow.match_and_prepare(match_wait_sec=1.0, check_backpack=False)
    assert out['ok'] is False and out['error_code'] == 'match_timeout'
    assert out['cancel_match_clicked'] is True
    assert (367, 368) in ctrl.clicks
    assert ctrl.imported == []


def test_match_wait_defaults_to_45s(tmp_path):
    import inspect as _inspect
    sig = _inspect.signature(PaiweiFlow.match_and_prepare)
    # 默认等待走 45.0（不再是旧 min(6.0, ...)）；签名层以 match_wait_sec 默认透出。
    assert sig.parameters['match_wait_sec'].default is None
    assert sig.parameters['wait_result'].default is True
    # 无快照时 result 应记录实际等待秒数 45.0。
    ctrl = FakeController()
    flow = PaiweiFlow(controller=ctrl, live_session=FakeLive(None),
                      guard=make_guard(), counter_cache=CounterCache(path=str(tmp_path / 'c.json')),
                      sleep_fn=lambda _s: None)
    out = flow.match_and_prepare(check_backpack=False)
    assert out.get('match_wait_sec') == 45.0


# ---------------------------------------------------------------- 页面真实识别（对抗审查修复 2）
def _load_paiwei_frame_bgr(name):
    from PIL import Image
    path = os.path.join('output', 'maa_agent', 'poc', 'sample', name)
    if not os.path.exists(path):
        pytest.skip('实机截图不在本 checkout：' + name)
    rgb = np.asarray(Image.open(path).convert('RGB'))
    return np.ascontiguousarray(rgb[:, :, ::-1])  # RGB -> BGR（与驱动截屏同口径）


def test_detect_paiwei_home_on_real_frame():
    flow = PaiweiFlow(controller=FakeController(), guard=make_guard())
    state = flow.detect_screen_state(frame=_load_paiwei_frame_bgr('live_paiwei_home.png'))
    assert state['page'] == 'paiwei_home', state
    assert state['template_scores']['paiwei_start_match']['hit'] is True


def test_detect_paiwei_after_home_on_real_frame():
    flow = PaiweiFlow(controller=FakeController(), guard=make_guard())
    state = flow.detect_screen_state(frame=_load_paiwei_frame_bgr('live_paiwei_after_home.png'))
    assert state['page'] == 'paiwei_home', state


def test_detect_paiwei_matching_on_real_frame():
    flow = PaiweiFlow(controller=FakeController(), guard=make_guard())
    state = flow.detect_screen_state(frame=_load_paiwei_frame_bgr('live_paiwei_matching.png'))
    assert state['page'] == 'paiwei_matching', state
    assert state['template_scores']['paiwei_start_match']['hit'] is True
    assert state.get('matching_top_bright_frac', 0) >= 0.03


def test_detect_paiwei_prep_on_real_frame():
    flow = PaiweiFlow(controller=FakeController(), guard=make_guard())
    state = flow.detect_screen_state(frame=_load_paiwei_frame_bgr('live_paiwei_prep.png'))
    assert state['page'] == 'paiwei_prep', state
    assert state['template_scores']['paiwei_prep_ready']['hit'] is True
    assert state['template_scores']['paiwei_prep_close']['hit'] is True


def test_detect_paiwei_result_on_real_frame():
    flow = PaiweiFlow(controller=FakeController(), guard=make_guard())
    state = flow.detect_screen_state(frame=_load_paiwei_frame_bgr('live_paiwei_result.png'))
    assert state['page'] == 'result', state
    assert state.get('outcome') == 'lose'


def test_detect_paiwei_never_misjudges_arena_home_frame():
    # 竞技场主页帧在排位期望位置无一模板命中：绝不误判为排位页。
    flow = PaiweiFlow(controller=FakeController(), guard=make_guard())
    state = flow.detect_screen_state(frame=_load_paiwei_frame_bgr('sample_printwindow.png'))
    assert state['page'] == 'popup_unknown', state
    for score in state['template_scores'].values():
        assert score['hit'] is False, score


# ---------------------------------------------------------------- 准备倒计时起点（对抗审查修复 4）
def test_match_prep_countdown_starts_after_snapshot(tmp_path, monkeypatch):
    # 匹配等 30 秒、准备段求解等耗时都从收到快照起算：deadline=90 不应被匹配等待吃掉。把假时钟推到 +30s 再给快照，断言求解剩余预算按准备起点结算（>=89 而非 <=60），且结果带 match/prep 两段耗时。
    import aoqi_maa.paiwei_flow as pf
    monkeypatch.setattr(pf, 'persist_snapshot', lambda snap: None)
    captured = {}

    def fake_solve(snapshot, *, deadline_sec=12.0, top_k=3, counter_cache=None, fallback_store=None, solver_fn=None, roster_path=None):
        captured['deadline_sec'] = deadline_sec
        return {'ok': True, 'tier': 'L1_cache', 'snapshot_key': 'pk1',
                'candidates': [{'formation_code': GOOD_CODE}], 'risk_flags': []}

    monkeypatch.setattr(pf, 'solve_paiwei_timed', fake_solve)
    now = [1000.0]

    def fake_clock():
        return now[0]

    class ClockLive(object):
        def list_snapshots(self):
            return []

        def wait_new_snapshot(self, prev_keys, timeout=4.0):
            now[0] += 30.0  # 模拟匹配等待 30 秒后快照到达
            return make_snapshot()

    ctrl = FakeController()
    cache = CounterCache(path=str(tmp_path / 'c.json'))
    cache.put('pk1', {'candidates': [{'formation_code': GOOD_CODE}], 'risk_flags': []})
    flow = PaiweiFlow(controller=ctrl, live_session=ClockLive(),
                      guard=make_guard(PermissionMode.SEMI_AUTO), counter_cache=cache,
                      sleep_fn=lambda _s: None, clock_fn=fake_clock)
    out = flow.match_and_prepare(deadline_sec=90.0, check_backpack=False)
    assert captured['deadline_sec'] >= 89.0, captured  # 不被 30 秒匹配等待扣减
    assert out.get('match_elapsed_sec') == 30.0, out
    assert 'prep_elapsed_sec' in out and out['prep_elapsed_sec'] >= 0.0
    assert out.get('elapsed_sec', 0) >= 30.0  # 整场耗时仍如实记录
