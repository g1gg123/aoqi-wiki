# -*- coding: utf-8 -*-
"""aoqi_maa.arena_flow 单测：真机帧判页 + 假控制器扫守阵 + 三档护栏（全离线）。"""
import os

import numpy as np
import pytest
from PIL import Image

from aoqi_maa.arena_flow import ARENA_LAYOUT, ArenaFlow, inspect_result_frame, inspect_vs_preflight
from aoqi_maa.guard import GuardState, PermissionMode, SafetyGuard

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAMPLE = os.path.join(REPO, 'output', 'maa_agent', 'poc', 'sample')
GOOD_CODE = 'AQe2ExfQ==LEGEND'


def load_frame(name):
    arr = np.asarray(Image.open(os.path.join(SAMPLE, name)).convert('RGB'))
    return np.ascontiguousarray(arr[:, :, ::-1])  # RGB -> BGR（与驱动截屏同口径）


class FakeController(object):
    driver = None

    def __init__(self, frames):
        self.frames = list(frames)
        self.read_clicks = []
        self.clicks = []
        self.last_error = ''
        self.imported = []

    def screencap(self):
        if len(self.frames) > 1:
            return self.frames.pop(0)
        return self.frames[0]

    def click_read_only(self, x, y):
        self.read_clicks.append((x, y))
        return True

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def input_formation_code(self, xy, code):
        self.imported.append((xy, code))
        return True


def make_guard(mode=PermissionMode.SEMI_AUTO, **kw):
    kw.setdefault('stop_file', None)
    return SafetyGuard(mode=mode, **kw)


def make_flow(controller, guard, live=None, tmp_path=None):
    return ArenaFlow(controller=controller, live_session=live, guard=guard,
                     screens_dir=str(tmp_path) if tmp_path else None,
                     sleep_fn=lambda _t: None)


def make_snapshot(key='snap2'):
    return {'key': key, 'cmd': '16_24_F', 'mode': 'arena', 'uid': 7, 'name': '对手乙',
            "power": 123,
            "item": {"uid": 7, "name": "对手乙", "cmd": "16_24_F",
                     "formation": {"cf": {"ps": "101#0#0#0#0#0#0#0#0", "zdl": 123}},
                     "pets": [{"id": 101, "r": 7580, "n": "终湮神"}]},
            "message": {"_cmd": "16_24_F"}, "names": {}, "warnings": []}


class FakeLive(object):
    # 像真监听：list 初始为空，wait 时才把新快照「到达」并加入列表。
    def __init__(self, snaps=None):
        self._pending = dict(snaps or {})
        self._arrived = {}

    def list_snapshots(self):
        return [{"key": k} for k in self._arrived]

    def wait_new_snapshot(self, prev_keys, timeout=4.0):
        for k, v in self._pending.items():
            if k not in set(prev_keys or ()) :
                self._arrived[k] = v
                return v
        return None


# ---------------------------------------------------------------- 页面识别
def test_detect_arena_home_and_legend_tab(tmp_path):
    frame = load_frame('sample_printwindow.png')
    flow = make_flow(FakeController([frame]), make_guard(), tmp_path=tmp_path)
    state = flow.detect_screen_state(frame=frame)
    assert state['page'] == 'arena_home'
    assert state['arena_submode'] == 'legend'  # 真机帧传奇页签选中更亮


def test_detect_defend_modal(tmp_path):
    frame = load_frame('sample_arena_defend_modal.png')
    flow = make_flow(FakeController([frame]), make_guard(), tmp_path=tmp_path)
    state = flow.detect_screen_state(frame=frame)
    assert state['page'] == 'arena_defend_modal'


def test_ocr_consume_blacklist_pauses_and_saves_screenshot(tmp_path):
    guard = make_guard()
    frame = load_frame('sample_printwindow.png')
    flow = make_flow(FakeController([frame]), guard, tmp_path=tmp_path)
    state = flow.detect_screen_state(frame=frame, ocr_texts=['确认购买钻石礼包'])
    assert state['blocked_by_guard'] is True
    assert state['guard_state'] == 'paused_needs_human'
    assert guard.state is GuardState.PAUSED_NEEDS_HUMAN
    assert state['screenshot_path'] and os.path.exists(state['screenshot_path'])
    # 变异锁：暂停后写操作必拒（input_text/import/start 全拦）。
    from aoqi_maa.guard import GuardBlockedError
    for op in ('click', 'input_text', 'import_formation', 'start_battle'):
        with pytest.raises(GuardBlockedError):
            guard.check_operation(op)


def test_save_screenshot_writes_file(tmp_path):
    frame = load_frame('sample_printwindow.png')
    flow = make_flow(FakeController([frame]), make_guard(), tmp_path=tmp_path)
    state = flow.detect_screen_state(frame=frame, save_screenshot=True)
    assert state['screenshot_path'] and os.path.exists(state['screenshot_path'])


# ---------------------------------------------------------------- 扫守阵
def test_scan_single_slot_view_and_close(tmp_path, monkeypatch):
    home = load_frame('sample_printwindow.png')
    modal = load_frame('sample_arena_defend_modal.png')
    # 帧序：主页(识别) -> 主页(before) -> 弹窗(after view) -> 主页(close 校验)
    ctrl = FakeController([home, home, modal, home])
    guard = make_guard(PermissionMode.OBSERVE)  # observe 也允许 view_defend 只读查看
    live = FakeLive({'snap2': make_snapshot()})
    flow = make_flow(ctrl, guard, live=live, tmp_path=tmp_path)
    # 快照落盘目录隔离到 tmp（persist_snapshot 默认目录，patch 掉）。
    import aoqi_maa.solver_bridge as bridge
    monkeypatch.setattr(bridge, 'DEFAULT_SNAPSHOTS_DIR', str(tmp_path))
    out = flow.scan_opponents(slots=[2])
    assert out['ok'] is True
    assert len(out['targets']) == 1
    target = out['targets'][0]
    assert target['slot_idx'] == 2
    assert target['snapshot_key'] == 'snap2'
    assert target['popup_opened'] is True
    assert target['modal_closed'] is True
    assert target['summary']['name'] == '对手乙'
    # 只点查看与关闭，坐标精确（中间槽查看 + 关闭 X），绝不点挑战/交叉剑。
    assert ctrl.read_clicks == [(469, 133), (883, 80)]
    assert ctrl.clicks == []  # 普通 click 通道零调用
    assert all((x, y) not in ARENA_LAYOUT['challenge_xy'] for (x, y) in ctrl.read_clicks)


def test_scan_rejects_when_not_on_arena_home(tmp_path):
    modal = load_frame('sample_arena_defend_modal.png')
    ctrl = FakeController([modal])
    flow = make_flow(ctrl, make_guard(), live=FakeLive({}), tmp_path=tmp_path)
    out = flow.scan_opponents(slots=[0])
    assert out['ok'] is False
    assert out['error_code'] == 'not_on_arena_home'
    assert ctrl.read_clicks == []  # 不在主页绝不乱点


def test_scan_invalid_slot(tmp_path):
    flow = make_flow(FakeController([load_frame('sample_printwindow.png')]), make_guard(),
                     live=FakeLive({}), tmp_path=tmp_path)
    out = flow.scan_opponents(slots=[9])
    assert out['ok'] is False
    assert out['error_code'] == 'invalid_slots'


# ---------------------------------------------------------------- 布阵开战
def test_apply_observe_blocked_at_import(tmp_path):
    guard = make_guard(PermissionMode.OBSERVE)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE)
    assert out['import_verified'] is False
    assert out['reason'] == 'guard_blocked_import'
    assert out['guard_reason'] == 'observe_mode'
    assert ctrl.imported == []


def test_apply_uncalibrated_coords_rejected(tmp_path):
    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords={})  # 显式空表 = 旧未校准场景
    assert out['reason'] == 'lineup_coords_uncalibrated'
    assert ctrl.imported == []  # 绝不盲点导入框


def test_apply_semi_auto_stops_before_battle(tmp_path):
    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    coords = {'import_field_xy': (100, 100), 'confirm_xy': (200, 200), 'battle_xy': (300, 300)}
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords=coords, vs_preflight=False)
    assert out['import_verified'] is True
    assert out['started'] is False
    assert out['awaiting_human_confirm'] is True
    assert out['reason'] == 'semi_auto 档需人工确认开战'
    assert ctrl.imported == [((100, 100), GOOD_CODE)]
    assert (300, 300) not in ctrl.clicks  # 开战按钮绝不被点


def test_apply_invalid_code_rejected(tmp_path):
    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    coords = {'import_field_xy': (100, 100), 'confirm_xy': (200, 200)}
    out = flow.apply_and_fight(2, 'NOT_A_CODE', lineup_coords=coords)
    assert out['reason'] == 'invalid_formation_code'
    assert ctrl.imported == []


# Step4 起 battle_xy 有固化默认（VS 挑战），显式置 None 仍应拒绝盲点开战（保留旧锁）。
def test_apply_full_auto_uncalibrated_battle_xy(tmp_path):
    guard = make_guard(PermissionMode.FULL_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    coords = {'import_field_xy': (100, 100), 'confirm_xy': (200, 200), 'battle_xy': None}  # Step4: 显式置空才测未校准
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords=coords, vs_preflight=False)
    assert out['import_verified'] is True
    assert out['started'] is False
    assert out['reason'] == 'battle_xy_uncalibrated'


# ---------------------------------------------------------------- 恢复导航
def test_recover_unknown_action_rejected(tmp_path):
    flow = make_flow(FakeController([load_frame('sample_printwindow.png')]), make_guard(), tmp_path=tmp_path)
    out = flow.recover_or_navigate('buy_stuff')
    assert out['ok'] is False
    assert out['error_code'] == 'unknown_action'


def test_recover_close_popup_when_modal(tmp_path):
    modal = load_frame('sample_arena_defend_modal.png')
    home = load_frame('sample_printwindow.png')
    ctrl = FakeController([modal, home])
    flow = make_flow(ctrl, make_guard(), tmp_path=tmp_path)
    out = flow.recover_or_navigate('close_popup')
    assert out['ok'] is True
    assert out['before_page'] == 'arena_defend_modal'
    assert (883, 80) in ctrl.read_clicks




# ---------------------------------------------------------------- Step4 固化与战前检查
def test_layout_step4_coords_pinned():
    assert ARENA_LAYOUT['vs_tactics_xy'] == (269, 488)
    assert ARENA_LAYOUT['tactics_top_tab_xy'] == (837, 22)
    assert ARENA_LAYOUT['tactics_import_xy'] == (325, 518)
    assert ARENA_LAYOUT['import_field_xy'] == (478, 278)
    assert ARENA_LAYOUT['import_submit_xy'] == (480, 378)
    assert ARENA_LAYOUT['import_preview_confirm_xy'] == (660, 522)
    assert ARENA_LAYOUT['import_preview_close_xy'] == (918, 32)
    assert ARENA_LAYOUT['tactics_close_xy'] == (918, 32)
    assert ARENA_LAYOUT['vs_challenge_xy'] == (506, 486)
    assert ARENA_LAYOUT['battle_skip_xy'] == (936, 541)
    assert ARENA_LAYOUT['result_confirm_xy'] == (488, 369)


def test_apply_default_coords_no_uncalibrated(tmp_path):
    # 默认（lineup_coords=None）走固化坐标表，不再卡 lineup_coords_uncalibrated；
    # semi_auto 应正常导入并停在人工确认（不点挑战）。
    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(4, GOOD_CODE, check_backpack=False, vs_preflight=False)
    assert out['reason'] != 'lineup_coords_uncalibrated'
    assert out['import_verified'] is True
    assert out['awaiting_human_confirm'] is True
    assert ctrl.imported == [((478, 278), GOOD_CODE)]  # 固化 import_field
    # 默认完整导航：主页点查看(802,319) -> VS战术 -> 展开 -> 导入 -> 输码 -> 确定 -> 关闭回 VS
    assert out['nav_entry'] == 'arena_home'
    assert [tuple(s['xy']) for s in out['import_steps']] == [(802, 319), (269, 488), (837, 22), (325, 518), (478, 278), (660, 522), (918, 32)]
    assert (506, 486) not in ctrl.clicks  # VS 挑战绝不盲点


def test_apply_explicit_empty_coords_still_uncalibrated(tmp_path):
    # 显式传 lineup_coords={} 保留旧单测/覆盖语义：按空表校验 → 未校准拒绝。
    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords={})
    assert out['reason'] == 'lineup_coords_uncalibrated'
    assert ctrl.imported == []


def test_apply_preflight_ocr_blocks_battle(tmp_path):
    guard = make_guard(PermissionMode.FULL_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords=None, check_backpack=False,
                               preflight_ocr_texts=['还没有英雄技'])
    assert out['error_code'] == 'preflight_sanity_failed'
    assert out['reason'] == 'preflight_sanity_failed'
    assert out['preflight_reasons']
    assert out['started'] is False
    assert (506, 486) not in ctrl.clicks  # 拦截后绝不点挑战


def test_apply_preflight_check_fn_and_power_block(tmp_path):
    guard = make_guard(PermissionMode.FULL_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords=None, check_backpack=False,
                               preflight_check_fn=lambda: {"ok": False, "error": "左阵缺 7213"})
    assert out['error_code'] == 'preflight_sanity_failed'
    assert any('7213' in r for r in out['preflight_reasons'])
    ctrl2 = FakeController([load_frame('sample_printwindow.png')])
    flow2 = make_flow(ctrl2, make_guard(PermissionMode.FULL_AUTO), tmp_path=tmp_path)
    out2 = flow2.apply_and_fight(2, GOOD_CODE, lineup_coords=None, check_backpack=False,
                                 own_power=120000, opponent_power=346125)
    assert out2['error_code'] == 'preflight_sanity_failed'
    assert out2['started'] is False


def test_apply_semi_default_nav_returns_preflight_detail(tmp_path):
    # 默认完整导航 + semi_auto：门禁先行，停在 VS 弹窗时也返回 preflight_detail。
    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png'), load_frame('live_s2_vs_after_import.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, check_backpack=False)
    assert out['awaiting_human_confirm'] is True
    assert out['import_verified'] is True
    assert out.get('preflight_detail') is not None
    assert 'left_unit_count' in out['preflight_detail']
    assert (506, 486) not in ctrl.clicks  # semi_auto 绝不点挑战


def test_apply_nav_from_vs_modal_entry(tmp_path):
    # 已在 VS 弹窗时（arena_defend_modal）应走 arena_vs 入口（不重点击查看槽位）。
    modal = load_frame('sample_arena_defend_modal.png')
    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([modal])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, check_backpack=False, vs_preflight=False)
    assert out['nav_entry'] == 'arena_vs'
    assert out['import_steps'][0]['name'] == 'enter_tactics_from_vs'
    assert (469, 133) not in ctrl.clicks  # 不重点击查看槽位


def test_apply_preflight_pass_then_full_auto_fights(tmp_path):
    guard = make_guard(PermissionMode.FULL_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png'), load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords=None, wait_result=False, vs_preflight=False, check_backpack=False,
                               preflight_check_fn=lambda: {"ok": True},
                               own_power=346125, opponent_power=181088)
    assert out.get('preflight_ok') is True
    assert out['started'] is True
    assert (506, 486) in ctrl.clicks  # 通过后才点 VS 挑战


def test_layout_constants_match_measured():
    assert ARENA_LAYOUT['view_xy'] == [(148, 320), (283, 193), (469, 133), (660, 192), (802, 319)]
    assert ARENA_LAYOUT['challenge_xy'] == [(147, 356), (283, 230), (469, 171), (660, 229), (802, 357)]
    assert ARENA_LAYOUT['defend_modal_close_xy'] == (883, 80)


# ---------------------------------------------------------------- VS 战前门禁（真实帧校准）
def test_vs_preflight_good_frame_passes():
    frame = load_frame('live_defend_modal_loaded.png')
    out = inspect_vs_preflight(frame)
    assert out['ok'] is True
    assert out['left_unit_count'] == 6
    assert out['has_hero_skill'] is True
    assert out['reasons'] == []


def test_vs_preflight_bad_frame_blocked():
    frame = load_frame('live_s2_vs_ready.png')
    out = inspect_vs_preflight(frame)
    assert out['ok'] is False
    assert out['error_code'] == 'preflight_sanity_failed'
    assert out['left_unit_count'] == 5
    assert out['has_hero_skill'] is False
    assert any('英雄技' in r for r in out['reasons'])


def test_vs_preflight_layout_pinned():
    assert ARENA_LAYOUT['vs_system_cultivation_checkbox_xy'] == (444, 363)
    assert len(ARENA_LAYOUT['vs_left_slots_rois']) == 9
    assert ARENA_LAYOUT['vs_left_hero_roi'] == (200, 358, 100, 20)


def test_apply_vs_gate_blocks_residual_frame():
    # 默认视觉门禁：5 只+无英雄技真实帧必须拦截开战（绝不点挑战）。
    guard = make_guard(PermissionMode.FULL_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    flow = make_flow(ctrl, guard, tmp_path=None)
    out = flow.apply_and_fight(2, GOOD_CODE, lineup_coords=None,
                               preflight_frame=load_frame('live_s2_vs_ready.png'))
    assert out['error_code'] == 'preflight_sanity_failed'
    assert out['started'] is False
    assert (506, 486) not in ctrl.clicks


# ---------------------------------------------------------------- 结算页视觉判读
def test_inspect_result_frame_lose_and_non_result():
    lose = load_frame('live_s3_result.png')
    verdict = inspect_result_frame(lose)
    assert verdict['is_result'] is True
    assert verdict['outcome'] == 'lose'
    battle = load_frame('live_paiwei_in_battle.png')
    verdict2 = inspect_result_frame(battle)
    assert verdict2['is_result'] is False
    assert verdict2['outcome'] == 'unknown'


def test_inspect_result_frame_warm_banner_is_win():
    frame = load_frame('live_s3_result.png').copy()
    # 把横幅文字区换成暖色（胜横幅对称推定）：蓝字占比应被暖字占比压过。
    frame[215:275, 400:560] = (70, 80, 230)
    verdict = inspect_result_frame(frame)
    assert verdict['is_result'] is True
    assert verdict['outcome'] == 'win'


def test_inspect_result_frame_ambiguous_is_unknown(tmp_path):
    frame = load_frame('live_s3_result.png').copy()
    frame[215:275, 400:560] = (180, 180, 180)  # 灰字：蓝/暖都不占优
    verdict = inspect_result_frame(frame)
    assert verdict['is_result'] is True
    assert verdict['outcome'] == 'unknown'  # 判不出如实 unknown，绝不假报 win


def test_wait_battle_result_closes_page_and_never_fakes_win(tmp_path):
    lose = load_frame('live_s3_result.png')
    guard = make_guard(PermissionMode.FULL_AUTO)
    ctrl = FakeController([lose])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    outcome = flow._wait_battle_result(secs=5)
    assert outcome == 'lose'
    assert (488, 369) in ctrl.clicks  # 已点「知道了」关闭结算回主页


# ---------------------------------------------------------------- 非竞技场页面防盲点（对抗审查修复 5）
def test_apply_rejects_popup_unknown_without_clicks(tmp_path):
    # 灰帧（均值 30，页签区不达 arena_home 阈值）识别归 popup_unknown：必须零点击拒绝。
    guard = make_guard(PermissionMode.SEMI_AUTO)
    gray = np.full((560, 960, 3), 30, dtype=np.uint8)
    ctrl = FakeController([gray])
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, check_backpack=False)
    assert out['ok'] is False
    assert out['error_code'] == 'unexpected_page'
    assert out['reason'] == 'unexpected_page'
    assert out['current_page'] == 'popup_unknown'
    assert ctrl.clicks == [] and ctrl.imported == [] and ctrl.read_clicks == []


def test_apply_rejects_minimized_without_clicks(tmp_path):
    # 驱动报最小化时页面为 minimized，同样零点击拒绝。
    class MinBackend(object):
        def is_minimized(self, hwnd):
            return True

    class MinDriver(object):
        backend = MinBackend()
        top_hwnd = 123

    guard = make_guard(PermissionMode.SEMI_AUTO)
    ctrl = FakeController([load_frame('sample_printwindow.png')])
    ctrl.driver = MinDriver()
    flow = make_flow(ctrl, guard, tmp_path=tmp_path)
    out = flow.apply_and_fight(2, GOOD_CODE, check_backpack=False)
    assert out['ok'] is False and out['error_code'] == 'unexpected_page'
    assert out['current_page'] == 'minimized'
    assert ctrl.clicks == [] and ctrl.imported == []
