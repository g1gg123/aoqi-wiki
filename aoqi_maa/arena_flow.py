# -*- coding: utf-8 -*-
"""竞技场 Maa 状态机与视觉感知：ArenaFlow（纯后台、零消耗优先）。

坐标系：960x560 舞台（AirDriver 统一裁剪后的坐标，原点左上角）。
实测依据（output/maa_agent/poc/sample 真机帧，2026-12-10）：
- 5 个对手槽位查看圆按钮与正下方挑战交叉剑按钮坐标见 ARENA_LAYOUT；
- 守阵弹窗关闭 X 在 (883,80)（白色 X 质心；旧参考 (764,60) 点不到已废弃）；
- 守阵弹窗底部挑战按钮文字包围盒中心约 (508,486)，
  按钮语义中心按弹窗底边居中处理为 (480,486)——本模块从不点它，仅登记；
- 顶部页签经典竞技场在 x约15..125、传奇竞技场在 x约128..238（y约18..46），
  选中页签更亮（实测均值约 173 vs 未选中约 143）；暗化帧（弹窗遮罩）两页签都暗，
  此时优先判弹窗而非主页。

安全红线：
- scan_opponents 只点查看与关闭 X（view_defend 属 READ_OPS，observe 档也放行）；
- 绝不点击挑战/交叉剑、开始战斗、刷新对手付费项等消耗按钮；
  recover_or_navigate 的 refresh_opponents 仅指免费刷新且会先过护栏与页面校验；
- apply_and_fight 先过 import_formation，再校验阵型代码合法性；布阵页坐标
  未校准（lineup_coords 为空）时明确返回 lineup_coords_uncalibrated，绝不盲点；
- 开战前强制 check_operation(start_battle)：semi_auto 优雅停在人工确认。
"""
import json
import os
import time

from aoqi_maa.guard import GuardBlockedError, PermissionMode
from aoqi_maa.solver_bridge import persist_snapshot, summarize_snapshot

# 960x560 舞台常量表（真机像素实测）。
ARENA_LAYOUT = {
    'viewport': (960, 560),
    'view_xy': [(148, 320), (283, 193), (469, 133), (660, 192), (802, 319)],
    'challenge_xy': [(147, 356), (283, 230), (469, 171), (660, 229), (802, 357)],
    'defend_modal_close_xy': (883, 80),
    'defend_modal_challenge_xy': (480, 486),
    'tab_classic_xy': (70, 32),
    'tab_legend_xy': (183, 32),
    'tab_classic_roi': (15, 18, 110, 28),
    'tab_legend_roi': (128, 18, 110, 28),
    'refresh_xy': (660, 528),
    'refresh_roi': (600, 512, 140, 36),
    'chances_roi': (360, 512, 180, 36),
    'rank_roi': (20, 95, 180, 26),
    'modal_challenge_roi': (440, 470, 120, 40),
    # --- Step3 实机校准（output/maa_agent/poc/live_battle_coords.json，960x560）---
    'vs_tactics_xy': (269, 488),           # VS 弹窗左下「战术」入口
    'tactics_top_tab_xy': (837, 22),          # 布阵页顶部「战术」阶段，展开底部工具栏
    'tactics_import_xy': (325, 518),          # 底部栏「导入」按钮
    'import_field_xy': (478, 278),            # 导入弹窗输入框中心
    'import_submit_xy': (480, 378),           # 导入弹窗「导入阵型」（自动弹预览时兜底）
    'import_preview_confirm_xy': (660, 522),  # 预览页「确定导入」
    'import_preview_close_xy': (918, 32),     # 预览页关闭 ×（放弃导入）
    'tactics_close_xy': (918, 32),            # 战术页关闭 ×，返回 VS 弹窗
    'vs_challenge_xy': (506, 486),            # VS 弹窗「挑战」开战按钮
    'battle_skip_xy': (936, 541),             # 战斗中右下角跳过
    'result_confirm_xy': (488, 369),          # 结算页「知道了」
    # --- VS 战前门禁实测（live_s2_vs_ready.png / live_defend_modal_loaded.png，960x560）---
    # 「使用系统养成」勾选框：像素复核黑方块中心约 (444,363)（x436..452/y355..371 暗簇）。
    # 任务规格书给 (460,386)，复核帧上该点邻域均值约 232 为白底、非勾选框中心，故以实测为准并在此注明。
    'vs_system_cultivation_checkbox_xy': (444, 363),
    # 左阵九宫格各格头像内区 ROI（x, y, w, h）：格界 x=170+gx*68、y=155+gy*62，内缩避边框/角标。
    'vs_left_slots_rois': tuple(
        (178 + gx * 68, 163 + gy * 62, 44, 39)
        for gy in range(3) for gx in range(3)),
    # 左阵下方英雄技栏 ROI（有英雄技=金底+红色火焰图标；无=金字「还没有英雄技！」文字）。
    'vs_left_hero_roi': (200, 358, 100, 20),
}

# 布阵导入默认坐标表（apply_and_fight 未显式传 lineup_coords 时用此固化表）。
# 键兼容旧单测口径：import_field_xy / confirm_xy（=预览确定导入，
# 实测链路输入后自动弹预览，submit 仅作未自动提交时的兜底）/ battle_xy（=VS 挑战）。
DEFAULT_LINEUP_COORDS = {
    'import_field_xy': ARENA_LAYOUT['import_field_xy'],
    'confirm_xy': ARENA_LAYOUT['import_preview_confirm_xy'],
    'battle_xy': ARENA_LAYOUT['vs_challenge_xy'],
    'vs_tactics_xy': ARENA_LAYOUT['vs_tactics_xy'],
    'tactics_top_tab_xy': ARENA_LAYOUT['tactics_top_tab_xy'],
    'tactics_import_xy': ARENA_LAYOUT['tactics_import_xy'],
    'import_submit_xy': ARENA_LAYOUT['import_submit_xy'],
    'import_preview_confirm_xy': ARENA_LAYOUT['import_preview_confirm_xy'],
    'import_preview_close_xy': ARENA_LAYOUT['import_preview_close_xy'],
    'tactics_close_xy': ARENA_LAYOUT['tactics_close_xy'],
    'vs_challenge_xy': ARENA_LAYOUT['vs_challenge_xy'],
    'battle_skip_xy': ARENA_LAYOUT['battle_skip_xy'],
    'result_confirm_xy': ARENA_LAYOUT['result_confirm_xy'],
}

# 战前健全性内置拦截词（VS 就绪帧 OCR 命中任一即拦截开战）。
PREFLIGHT_BLOCK_HINTS = ('还没有英雄技', '无英雄技', '英雄技未配置')

# 战力异常阈值：我方战力 < 对方战力 * 此比例 时拦截（防残阵盲开）。
PREFLIGHT_MIN_POWER_RATIO = 0.5

# VS 门禁像素阈值（两张真实帧实测校准，见 inspect_vs_preflight）：
# 空槽高饱和占比 <=0.068 且 std<=39；已上阵格高饱和占比 >=0.185 且 std>=63。双判据取中间带。
PREFLIGHT_SLOT_SAT_FRAC_MIN = 0.11
PREFLIGHT_SLOT_STD_MIN = 50.0
# 英雄技栏金色像素占比（通道排序口径）：有英雄技约 0.39、无英雄技约 0.23（金字文字）。
PREFLIGHT_HERO_GOLD_FRAC_MIN = 0.28

# recover_or_navigate 白名单动作（其余一律拒绝，绝不给 LLM 裸坐标）。
RECOVER_ACTIONS = ('refresh_opponents', 'close_popup', 'return_mode_home',
                   'switch_classic', 'switch_legend')

# 已知页面枚举（detect_screen_state 返回 page 时只用这些值）。
PAGES = ('minimized', 'arena_home', 'arena_defend_modal', 'arena_lineup',
         'in_battle', 'result', 'popup_unknown')


def _frame_stats(frame):
    '帧 -> (均值, 标准差)；不可读帧给 (0,0)。'
    try:
        import numpy as np
        arr = np.asarray(frame, dtype=float)
        if arr.size == 0:
            return 0.0, 0.0
        return float(arr.mean()), float(arr.std())
    except Exception:
        return 0.0, 0.0


def _roi_mean_gray(frame, roi):
    '指定 ROI 的灰度均值（帧不可读时返回 0）。'
    try:
        import numpy as np
        arr = np.asarray(frame, dtype=float)
        if arr.ndim == 3:
            arr = arr.mean(axis=2)
        h, w = arr.shape[0], arr.shape[1]
        x, y, rw, rh = roi
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(w, int(x) + int(rw)), min(h, int(y) + int(rh))
        if x1 <= x0 or y1 <= y0:
            return 0.0
        return float(arr[y0:y1, x0:x1].mean())
    except Exception:
        return 0.0


def _roi_bright_count(frame, roi, threshold=140.0):
    'ROI 内高于阈值的像素数（弹窗挑战亮字识别用）。'
    try:
        import numpy as np
        arr = np.asarray(frame, dtype=float)
        if arr.ndim == 3:
            arr = arr.mean(axis=2)
        h, w = arr.shape[0], arr.shape[1]
        x, y, rw, rh = roi
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(w, int(x) + int(rw)), min(h, int(y) + int(rh))
        if x1 <= x0 or y1 <= y0:
            return 0
        return int((arr[y0:y1, x0:x1] > threshold).sum())
    except Exception:
        return 0


def _frame_diff_ratio(a, b):
    '两帧变化像素占比（弹窗开/关校验）；形状不一致返回 None。'
    try:
        import numpy as np
        x = np.asarray(a, dtype=float)
        y = np.asarray(b, dtype=float)
        if x.shape != y.shape or x.size == 0:
            return None
        if x.ndim == 3:
            return float(((x - y).max(axis=2) > 12).mean())
        return float(((x - y) > 12).mean())
    except Exception:
        return None


def _roi_slice(arr, roi):
    '按 (x,y,w,h) 裁 ROI（自动夹界）；不足返回 None。'
    h, w = arr.shape[0], arr.shape[1]
    x, y, rw, rh = (int(v) for v in roi)
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + rw), min(h, y + rh)
    if x1 <= x0 or y1 <= y0:
        return None
    return arr[y0:y1, x0:x1]


def inspect_vs_preflight(frame, expected_min_units=5, require_hero_skill=True,
                         ocr_texts=None, own_power=None, opponent_power=None,
                         min_power_ratio=None):
    """VS 战前纯视觉自检（不依赖 OCR 模型）：判左阵已上阵格数 + 是否挂英雄技。

    实测校准（2026-12-10 两张真实帧，960x560）：
    - 空槽是浅灰白渐变：高饱和占比 <=0.068、std<=39；已上阵是高彩色头像：占比 >=0.185、std>=63。
      双判据（占比>0.11 且 std>50）把 5 只与 6 只稳定分开（见单测锁定）。
    - 英雄技栏金色占比（排序通道口径 max>170 且 mid>125 且 min<140）：有约 0.39、无约 0.23，阈值取 0.28。
    返回 dict：{ok, left_unit_count, has_hero_skill, hero_gold_frac, slots[...], reasons, error_code?}。
    ocr_texts 叠加：命中「还没有英雄技」拦截词、或战力比过低时同样拦截（与 _preflight_sanity 同口径）。
    """
    reasons = []
    detail = {"ok": True, "left_unit_count": 0, "has_hero_skill": False,
              "hero_gold_frac": None, "slots": [], "reasons": reasons,
              "expected_min_units": expected_min_units,
              "require_hero_skill": bool(require_hero_skill)}
    try:
        import numpy as np
        arr = np.asarray(frame, dtype=float)
    except Exception as exc:
        reasons.append("VS 帧不可读：%s：%s" % (type(exc).__name__, exc))
        detail["ok"] = False
        detail["error_code"] = "preflight_sanity_failed"
        return detail
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, axis=2)
    if arr.ndim != 3 or arr.size == 0:
        reasons.append("VS 帧形状异常：%r（期望 560x960x3）" % (getattr(arr, 'shape', None),))
        detail["ok"] = False
        detail["error_code"] = "preflight_sanity_failed"
        return detail
    sat = arr.max(axis=2) - arr.min(axis=2)
    filled = 0
    for idx, roi in enumerate(ARENA_LAYOUT['vs_left_slots_rois']):
        cell = _roi_slice(arr, roi)
        cell_sat = _roi_slice(sat, roi)
        if cell is None or cell_sat is None or cell_sat.size == 0:
            detail["slots"].append({"index": idx, "roi": list(roi), "filled": False,
                                    "sat_frac": None, "std": None})
            continue
        sat_frac = float((cell_sat > 50).mean())
        std = float(cell.std())
        is_filled = sat_frac > PREFLIGHT_SLOT_SAT_FRAC_MIN and std > PREFLIGHT_SLOT_STD_MIN
        filled += 1 if is_filled else 0
        detail["slots"].append({"index": idx, "roi": list(roi), "filled": bool(is_filled),
                                "sat_frac": round(sat_frac, 4), "std": round(std, 2)})
    detail["left_unit_count"] = filled
    hero = _roi_slice(arr, ARENA_LAYOUT['vs_left_hero_roi'])
    if hero is not None and hero.size:
        srt = np.sort(hero, axis=2)
        gold_frac = float(((srt[:, :, 2] > 170) & (srt[:, :, 1] > 125) & (srt[:, :, 0] < 140)).mean())
    else:
        gold_frac = 0.0
    detail["hero_gold_frac"] = round(gold_frac, 4)
    detail["has_hero_skill"] = bool(gold_frac >= PREFLIGHT_HERO_GOLD_FRAC_MIN)
    try:
        need = int(expected_min_units)
    except (TypeError, ValueError):
        need = 5
    if filled < need:
        reasons.append("左阵已上阵格数 %d < 期望至少 %d 只（疑似导入丢精灵/残阵）" % (filled, need))
    if require_hero_skill and not detail["has_hero_skill"]:
        reasons.append("左阵未挂英雄技（英雄技栏金色占比 %.3f < %.2f，疑似「还没有英雄技」）"
                       % (gold_frac, PREFLIGHT_HERO_GOLD_FRAC_MIN))
    for text in (ocr_texts or []):
        hay = str(text or "")
        for hint in PREFLIGHT_BLOCK_HINTS:
            if hint in hay:
                reasons.append("VS 就绪帧 OCR 命中拦截词「%s」" % hint)
                break
    if own_power is not None and opponent_power is not None:
        try:
            ratio = float(min_power_ratio) if min_power_ratio is not None else PREFLIGHT_MIN_POWER_RATIO
            own_v, opp_v = float(own_power), float(opponent_power)
            if opp_v > 0 and own_v < opp_v * ratio:
                reasons.append("战力异常过低：我方 %s < 对方 %s * %.2f" % (own_v, opp_v, ratio))
        except (TypeError, ValueError):
            pass
    if reasons:
        detail["ok"] = False
        detail["error_code"] = "preflight_sanity_failed"
    return detail


# 结算页判读阈值（2026-12-10 真机结算帧校准，960x560；见 inspect_result_frame）。
RESULT_BANNER_ROI = (380, 200, 200, 90)
RESULT_TEXT_ROI = (400, 215, 160, 60)
RESULT_BUTTON_ROI = (440, 355, 96, 28)
RESULT_TOPBAR_ROI = (0, 0, 960, 50)
RESULT_BANNER_SAT_MIN = 0.72
RESULT_BUTTON_SAT_MIN = 0.75
RESULT_BLUE_FRAC_MIN = 0.60
RESULT_WARM_FRAC_MIN = 0.60
RESULT_WARM_BLUE_MAX = 0.30
RESULT_TOPBAR_MEAN_MAX = 120.0


def inspect_result_frame(frame):
    """结算页纯视觉判读：判「是否在结果页」+ 胜负（win/lose/unknown）。

    真机校准（live_s3_result / live_paiwei_result 两张「战斗失败」帧，BGR 口径）：
    横幅区 (380,200,200,90) 高饱和占比约 0.75、「知道了」按钮区 (440,355,96,28)
    高饱和占比约 0.82、横幅文字区蓝字占比 (B>R+50 且 B>120) 约 0.73、暖字占比约 0；
    战斗中帧（live_paiwei_in_battle）横幅高饱和仅约 0.43、按钮区约 0.36；
    主页帧横幅高饱和约 0.64~0.70、蓝字约 0.48，均被阈值挡在门外；
    顶部状态栏均值：结果/战斗帧约 45~85，加载页约 235（亮底），据此挡加载页误判。
    判读：蓝字占优（>=0.60）判 lose；暖字占优（>=0.60 且蓝字 <=0.30）判 win
    （胜帧不在样例集内，此支为与败帧对称的保守推定）；都判不出如实给 unknown，
    绝不把 unknown 冒充 win。返回 {is_result, outcome, ...特征..., reasons}。
    """
    detail = {'is_result': False, 'outcome': 'unknown', 'banner_sat_frac': None,
              'button_sat_frac': None, 'blue_frac': None, 'warm_frac': None,
              'topbar_mean': None, 'reasons': []}
    try:
        import numpy as np
        arr = np.asarray(frame, dtype=float)
    except Exception as exc:
        detail['reasons'].append('结算帧不可读：%s：%s' % (type(exc).__name__, exc))
        return detail
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, axis=2)
    if arr.ndim != 3 or arr.size == 0:
        detail['reasons'].append('结算帧形状异常：%r（期望 560x960x3）' % (getattr(arr, 'shape', None),))
        return detail

    def _sat_frac(roi):
        cell = _roi_slice(arr, roi)
        if cell is None or cell.size == 0:
            return 0.0
        sat = cell.max(axis=2) - cell.min(axis=2)
        return float((sat > 60).mean())

    banner_sat = _sat_frac(RESULT_BANNER_ROI)
    button_sat = _sat_frac(RESULT_BUTTON_ROI)
    text_cell = _roi_slice(arr, RESULT_TEXT_ROI)
    if text_cell is not None and text_cell.size:
        flat = text_cell.reshape(-1, 3)
        blue_frac = float(((flat[:, 0] > flat[:, 2] + 50) & (flat[:, 0] > 120)).mean())
        warm_frac = float(((flat[:, 2] > flat[:, 0] + 40) & (flat[:, 2] > 120)).mean())
    else:
        blue_frac = warm_frac = 0.0
    topbar = _roi_slice(arr, RESULT_TOPBAR_ROI)
    topbar_mean = float(topbar.mean()) if topbar is not None and topbar.size else 999.0
    detail.update({'banner_sat_frac': round(banner_sat, 4),
                   'button_sat_frac': round(button_sat, 4),
                   'blue_frac': round(blue_frac, 4), 'warm_frac': round(warm_frac, 4),
                   'topbar_mean': round(topbar_mean, 2)})
    sat_ok = banner_sat >= RESULT_BANNER_SAT_MIN or (button_sat >= RESULT_BUTTON_SAT_MIN and topbar_mean < RESULT_TOPBAR_MEAN_MAX)
    is_result = (sat_ok
                 and button_sat >= RESULT_BUTTON_SAT_MIN
                 and topbar_mean < RESULT_TOPBAR_MEAN_MAX)
    detail['is_result'] = bool(is_result)
    if not is_result:
        detail['reasons'].append('非结算页：横幅高饱和 %.2f / 按钮高饱和 %.2f / 顶栏均值 %.1f 不满足结算特征'
                                 % (banner_sat, button_sat, topbar_mean))
        return detail
    if blue_frac >= RESULT_BLUE_FRAC_MIN and blue_frac > warm_frac:
        detail['outcome'] = 'lose'
    elif warm_frac >= RESULT_WARM_FRAC_MIN and blue_frac <= RESULT_WARM_BLUE_MAX and warm_frac > blue_frac:
        detail['outcome'] = 'win'
    else:
        detail['outcome'] = 'unknown'
        detail['reasons'].append('横幅蓝字 %.2f / 暖字 %.2f 均未占优，如实判 unknown（绝不假报 win）'
                                 % (blue_frac, warm_frac))
    return detail


class ArenaFlow(object):
    """竞技场状态机：页面识别、0 消耗扫守阵、半自动布阵开战、确定性恢复。

    依赖全部可注入：controller（AirCustomController 或假控制器）、
    live_session（LiveSession 或假会话）、guard（SafetyGuard）。
    截图落盘目录默认 output/maa_agent/screens/，可用 screens_dir 覆写（单测隔离）。
    """

    def __init__(self, controller=None, live_session=None, guard=None,
                 screens_dir=None, sleep_fn=None, clock_fn=None,
                 snapshot_timeout=4.0, popup_wait=2.0):
        self.controller = controller
        self.live = live_session
        self.guard = guard
        self.screens_dir = screens_dir or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'output', 'maa_agent', 'screens')
        self._sleep = sleep_fn if callable(sleep_fn) else time.sleep
        self._clock = clock_fn if callable(clock_fn) else time.time
        self.snapshot_timeout = float(snapshot_timeout)
        self.popup_wait = float(popup_wait)

    def _minimized(self):
        '窗口是否最小化（驱动说最小化就认）。'
        driver = getattr(self.controller, 'driver', None) if self.controller else None
        backend = getattr(driver, 'backend', None) if driver else None
        top = getattr(driver, 'top_hwnd', None) if driver else None
        if backend is not None and top is not None:
            try:
                return bool(backend.is_minimized(top))
            except Exception:
                pass
        last_error = getattr(self.controller, "last_error", "") if self.controller else ""
        return "最小化" in str(last_error or "")

    def _grab(self):
        '截一帧（走控制器入口，过护栏 STOPPED 拦截）；失败返回 None。'
        if self.controller is None:
            return None
        try:
            return self.controller.screencap()
        except Exception:
            return None

    def _save_shot(self, frame):
        try:
            os.makedirs(self.screens_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self._clock()))
            path = os.path.join(self.screens_dir, "%s-%d.png" % (stamp, int(self._clock() * 1000) % 100000))
            from PIL import Image
            import numpy as np
            arr = np.asarray(frame)
            rgb = arr[:, :, ::-1] if arr.ndim == 3 and arr.shape[2] == 3 else arr
            Image.fromarray(np.ascontiguousarray(rgb, dtype=np.uint8)).save(path)
            return os.path.abspath(path)
        except Exception:
            return None

    def _guard_state_text(self):
        if self.guard is None:
            return None
        st = getattr(self.guard, 'state', None)
        return getattr(st, 'value', None) or str(st)

    def detect_screen_state(self, frame=None, *, save_screenshot=False, ocr_texts=None):
        '识别当前页面（只读：截屏 + 像素特征 + OCR 黑名单扫描）。'
        result = {"page": "popup_unknown", "arena_submode": None,
                  "blocked_by_guard": False, "guard_state": None,
                  "ocr_fields": {}, "frame_stats": None,
                  "screenshot_path": None, "minimized": False}
        if self._minimized():
            result.update({"page": "minimized", "minimized": True})
            return result
        cur = frame
        if cur is None:
            cur = self._grab()
        if cur is None:
            result["notes"] = "无帧可识别：控制器未连接或截屏失败（见 session_status）"
            return result
        mean, std = _frame_stats(cur)
        result["frame_stats"] = {"mean": round(mean, 2), "std": round(std, 2)}
        texts = list(ocr_texts or [])
        blocked = False
        if self.guard is not None and texts:
            try:
                blocked = bool(self.guard.check_ocr_texts(texts))
            except Exception:
                blocked = False
        result["ocr_fields"] = {"texts": texts}
        if blocked:
            result.update({"blocked_by_guard": True,
                         "guard_state": "paused_needs_human"})
            shot = self._save_shot(cur)
            if shot:
                result["screenshot_path"] = shot
            return result
        classic_mean = _roi_mean_gray(cur, ARENA_LAYOUT['tab_classic_roi'])
        legend_mean = _roi_mean_gray(cur, ARENA_LAYOUT['tab_legend_roi'])
        challenge_bright = _roi_bright_count(cur, ARENA_LAYOUT['modal_challenge_roi'])
        refresh_mean = _roi_mean_gray(cur, ARENA_LAYOUT['refresh_roi'])
        result["tab_means"] = {"classic": round(classic_mean, 1),
                              "legend": round(legend_mean, 1)}
        result["modal_challenge_bright"] = int(challenge_bright)
        if mean >= 15 and classic_mean < 95 and legend_mean < 95 and challenge_bright >= 80:
            result["page"] = "arena_defend_modal"
            if save_screenshot:
                result["screenshot_path"] = self._save_shot(cur)
            return result
        if classic_mean >= 100 and legend_mean >= 100 and refresh_mean >= 60:
            result["page"] = "arena_home"
            result["arena_submode"] = "legend" if legend_mean >= classic_mean else "classic"
            if save_screenshot:
                result["screenshot_path"] = self._save_shot(cur)
            return result
        if save_screenshot:
            result["screenshot_path"] = self._save_shot(cur)
        return result

    def scan_opponents(self, mode='arena', max_targets=5, slots=None):
        '扫描当前页对手守阵（只点查看与关闭 X，0 消耗）。'
        if str(mode or "arena").lower() not in ("arena", "classic", "legend"):
            return {"ok": False, "error_code": "unsupported_mode",
                    "error": "scan_opponents 当前只支持竞技场（收到 %r）" % mode,
                    "targets": []}
        try:
            if slots is not None:
                want = [int(s) for s in slots]
            else:
                want = list(range(min(5, max(0, int(max_targets or 0)))))
        except (TypeError, ValueError):
            return {"ok": False, "error_code": "invalid_slots",
                    "error": "slots 必须是槽位序号列表", "targets": []}
        for s in want:
            if s < 0 or s > 4:
                return {"ok": False, "error_code": "invalid_slots",
                        "error": "槽位序号须在 0..4（收到 %r）" % s, "targets": []}
        if self.guard is not None:
            try:
                self.guard.check_operation("view_defend")
            except GuardBlockedError as exc:
                return {"ok": False, "error_code": "guard_blocked",
                        "error": str(exc), "guard_reason": getattr(exc, "reason_code", None),
                        "targets": []}
        state = self.detect_screen_state()
        if state.get("page") != "arena_home":
            return {"ok": False, "error_code": "not_on_arena_home",
                    "error": "当前不在竞技场主页（page=%s），已拒绝乱点" % state.get("page"),
                    "page": state.get("page"), "targets": []}
        if self.live is None:
            return {"ok": False, "error_code": "live_unavailable",
                    "error": "LiveSession 未注入，无法关联内存守阵快照", "targets": []}
        click_read = getattr(self.controller, "click_read_only", None) if self.controller else None
        if not callable(click_read):
            return {"ok": False, "error_code": "controller_unavailable",
                    "error": "控制器未提供 click_read_only()（只读查看点击入口）", "targets": []}
        targets = []
        stopped_early = False
        for slot in want:
            entry = {"slot_idx": slot, "snapshot_key": None, "summary": None,
                     "popup_opened": False, "modal_closed": False, "warning": None}
            prev_keys = set()
            try:
                for pub in self.live.list_snapshots():
                    if isinstance(pub, dict) and pub.get("key"):
                        prev_keys.add(pub["key"])
            except Exception:
                pass
            before = self._grab()
            vx, vy = ARENA_LAYOUT["view_xy"][slot]
            clicked = False
            try:
                clicked = bool(click_read(vx, vy))
            except Exception as exc:
                entry["warning"] = "点查看失败：%s" % exc
            if not clicked:
                targets.append(entry)
                continue
            self._sleep(0.8)
            after_view = self._grab()
            ratio = _frame_diff_ratio(before, after_view) if before is not None else None
            entry["popup_opened"] = bool(ratio is not None and ratio > 0.02)
            raw = self.live.wait_new_snapshot(prev_keys, timeout=self.snapshot_timeout)
            if raw is None:
                entry["warning"] = "查看后 %ss 内没有新的守阵快照（弹窗可能未打开或监听未就绪）" % self.snapshot_timeout
            else:
                key = raw.get("key") or raw.get("snapshot_key")
                entry["snapshot_key"] = key
                entry["summary"] = summarize_snapshot(raw)
                try:
                    persist_snapshot(raw)
                except Exception as exc:
                    if not entry["warning"]:
                        entry["warning"] = "快照已抓到但落盘失败：%s" % exc
            closed = False
            if entry["popup_opened"] or raw is not None:
                cx, cy = ARENA_LAYOUT["defend_modal_close_xy"]
                for _attempt in range(2):
                    try:
                        ok_click = bool(click_read(cx, cy))
                    except Exception:
                        ok_click = False
                    if not ok_click:
                        break
                    self._sleep(1.0)
                    now_state = self.detect_screen_state()
                    if now_state.get("page") == "arena_home":
                        closed = True
                        break
                entry["modal_closed"] = closed
                if not closed:
                    tail = "守阵弹窗关闭 X 两次后仍未回主页，已停止继续点后续槽位"
                    entry["warning"] = (entry["warning"] + "；" + tail) if entry["warning"] else tail
                    if self.guard is not None:
                        try:
                            self.guard.record_ui_error()
                        except Exception:
                            pass
                    targets.append(entry)
                    stopped_early = True
                    break
            targets.append(entry)
        out = {"ok": True, "mode": "arena", "arena_submode": state.get("arena_submode"),
               "targets": targets}
        if stopped_early:
            out["stopped_early"] = True
            out["warning"] = "守阵弹窗未能关闭，已停止扫描后续槽位（请人工点关闭 X 后重试）"
        return out

    def _valid_formation_code(self, code):
        '校验阵型代码合法性（委托 aoqi_client.formation_code.decode）。'
        if not isinstance(code, str) or not code.strip():
            return False, "阵型代码为空"
        try:
            from aoqi_client.formation_code import decode
            decode(code)
            return True, None
        except Exception as exc:
            return False, "阵型代码不合法：%s" % exc


    def _preflight_sanity(self, *, preflight_check_fn=None, preflight_ocr_texts=None,
                          own_power=None, opponent_power=None, min_power_ratio=None,
                          frame=None, expected_min_units=5, require_hero_skill=True,
                          vs_preflight=None):
        """战前健全性检查：返回 (ok, 原因列表)。绝不盲点挑战。

        默认内置纯视觉门禁 inspect_vs_preflight：截当前帧判左阵格数+英雄技。
        frame 显式传入时用传入帧（单测/VS 帧）；否则经控制器截一帧。
        vs_preflight=False 可关内置视觉门禁（旧调用方注入口径不变）；
        preflight_check_fn 保留覆盖入口：调用方自带判定仍叠加生效。
        """
        reasons = []
        if vs_preflight is not False:
            cur = frame if frame is not None else self._grab()
            if cur is not None:
                verdict = inspect_vs_preflight(
                    cur, expected_min_units=expected_min_units,
                    require_hero_skill=require_hero_skill,
                    ocr_texts=preflight_ocr_texts,
                    own_power=own_power, opponent_power=opponent_power,
                    min_power_ratio=min_power_ratio)
                self.last_preflight = verdict
                reasons.extend(verdict.get("reasons") or [])
            else:
                reasons.append("战前门禁无帧可判：控制器未连接或截屏失败，保守拦截开战")
        try:
            ratio = float(min_power_ratio) if min_power_ratio is not None else PREFLIGHT_MIN_POWER_RATIO
        except (TypeError, ValueError):
            ratio = PREFLIGHT_MIN_POWER_RATIO
        if own_power is not None and opponent_power is not None:
            try:
                own_v, opp_v = float(own_power), float(opponent_power)
            except (TypeError, ValueError):
                own_v = opp_v = None
            if own_v is not None and opp_v and opp_v > 0 and own_v < opp_v * ratio:
                reasons.append("战力异常过低：我方 %s < 对方 %s * %.2f" % (own_v, opp_v, ratio))
        for text in (preflight_ocr_texts or []):
            hay = str(text or "")
            for hint in PREFLIGHT_BLOCK_HINTS:
                if hint in hay:
                    reasons.append("VS 就绪帧 OCR 命中拦截词「%s」" % hint)
                    break
        if callable(preflight_check_fn):
            try:
                verdict = preflight_check_fn()
            except Exception as exc:
                reasons.append("preflight_check_fn 抛错：%s：%s" % (type(exc).__name__, exc))
                verdict = None
            if verdict is False:
                reasons.append("preflight_check_fn 返回失败")
            elif isinstance(verdict, dict):
                if verdict.get("ok") is False or verdict.get("passed") is False:
                    msg = verdict.get("error") or verdict.get("reason") or verdict.get("error_code")
                    reasons.append("preflight_check_fn 未通过：%s" % (msg or "未知原因"))
            elif isinstance(verdict, str) and verdict.strip() and verdict.strip().lower() not in ("ok", "pass", "passed", "true"):
                reasons.append("preflight_check_fn 返回拦截原因：%s" % verdict.strip())
        return (not reasons), reasons

    def apply_and_fight(self, slot_idx, formation_code, *, wait_result=True, lineup_coords=None,
                        preflight_check_fn=None, preflight_ocr_texts=None,
                        own_power=None, opponent_power=None, min_power_ratio=None,
                        preflight_frame=None, expected_min_units=5,
                        require_hero_skill=True, vs_preflight=None,
                        navigate_tactics=True, check_backpack=True, roster_path=None):
        '布阵导入 + 开战：严格串行过护栏（import_formation -> start_battle）。'
        result = {"slot_idx": slot_idx, "import_verified": False,
                  "started": False, "awaiting_human_confirm": False,
                  "outcome": None, "reason": None, "elapsed_sec": 0.0}
        started_at = self._clock()
        # 人工确认：solo 档 guard 可能为 None（无护栏注入时按 semi 语义保守停手）
        if self.guard is not None:
            try:
                self.guard.check_operation("import_formation")
            except GuardBlockedError as exc:
                result["reason"] = "guard_blocked_import"
                result["guard_reason"] = getattr(exc, "reason_code", None)
                result["guard_message"] = str(exc)
                result["elapsed_sec"] = round(self._clock() - started_at, 3)
                return result
        _preflight_cache = {}
        ok_code, code_err = self._valid_formation_code(formation_code)
        if not ok_code:
            result["reason"] = "invalid_formation_code"
            result["error"] = code_err
            result["elapsed_sec"] = round(self._clock() - started_at, 3)
            return result
        # 坐标解析与导入分支：
        # - 默认（lineup_coords=None 且 navigate_tactics=True）：完整 6 步导航导入
        #   （tactics_import 引擎，自动判当前页选 arena_vs/arena_home 入口）；
        # - 显式传非空 lineup_coords（旧单测口径）或 navigate_tactics=False：
        #   保留旧两步导入（输码 + 点确认）向后兼容；
        # - 显式空 dict {}：保留未校准拒绝语义（绝不盲点）。
        explicit_coords = isinstance(lineup_coords, dict) and bool(lineup_coords)
        use_nav = lineup_coords is None and bool(navigate_tactics)
        if use_nav:
            coords = dict(DEFAULT_LINEUP_COORDS)
            result['lineup_coords'] = coords
            state = self.detect_screen_state()
            page = state.get('page')
            if page == 'arena_defend_modal':
                nav_entry = 'arena_vs'
            elif page == 'arena_home':
                nav_entry = 'arena_home'
            else:
                # 非竞技场页面（最小化/未知弹窗/排位页/战斗中/结算页）绝不盲点导码：直接拒绝（此时尚未点任何按钮）。
                result.update({"ok": False, "error_code": "unexpected_page", "reason": "unexpected_page", "current_page": page, "error": "当前不在竞技场主页或守阵弹窗（page=%s），拒绝盲点导码" % page})
                result.setdefault('ok', False)
                result["elapsed_sec"] = round(self._clock() - started_at, 3)
                return result
            result['nav_entry'] = nav_entry
            from aoqi_maa.tactics_import import import_formation_via_tactics
            imp = import_formation_via_tactics(
                self.controller, self.guard, formation_code,
                entry=nav_entry, slot_idx=slot_idx,
                check_backpack=bool(check_backpack), roster_path=roster_path,
                sleep_fn=self._sleep, clock_fn=self._clock,
                verify_preflight=False)
            result['import_steps'] = imp.get('steps') or []
            result['import_detail'] = imp
            imp_code = imp.get('error_code')
            if imp_code == 'guard_blocked':
                result['reason'] = 'guard_blocked_import'
                result['guard_reason'] = imp.get('guard_reason')
                result['guard_message'] = imp.get('error')
                result['error'] = imp.get('error')
                result['elapsed_sec'] = round(self._clock() - started_at, 3)
                return result
            if imp_code == 'pets_not_in_backpack':
                result['reason'] = 'pets_not_in_backpack'
                result['error_code'] = 'pets_not_in_backpack'
                result['error'] = imp.get('error')
                result['missing_pets'] = imp.get('missing_pets')
                result['backpack_check'] = imp.get('backpack_check')
                result['elapsed_sec'] = round(self._clock() - started_at, 3)
                return result
            if not imp.get('ok'):
                result['reason'] = imp_code or 'import_failed'
                if imp_code:
                    result['error_code'] = imp_code
                result['error'] = imp.get('error') or '导码导航导入失败（见 import_steps 明细）'
                result['elapsed_sec'] = round(self._clock() - started_at, 3)
                return result
            result['import_verified'] = True
        else:
            if lineup_coords is None:
                coords = dict(DEFAULT_LINEUP_COORDS)
            elif isinstance(lineup_coords, dict) and lineup_coords:
                coords = dict(DEFAULT_LINEUP_COORDS)
                coords.update(lineup_coords)
            elif isinstance(lineup_coords, dict):
                coords = {}
            else:
                coords = None
            result['lineup_coords'] = coords
            needed = ('import_field_xy', 'confirm_xy')
            if not coords or any(k not in coords for k in needed):
                result["reason"] = "lineup_coords_uncalibrated"
                result["error"] = "布阵页内导入框/确认按钮坐标尚未校准，拒绝盲点（等待半自动实战时采集）"
                result["missing_coords"] = [k for k in needed if not coords or not coords.get(k)]
                result["elapsed_sec"] = round(self._clock() - started_at, 3)
                return result
            importer = getattr(self.controller, 'input_formation_code', None) if self.controller else None
            if not callable(importer):
                result["reason"] = "controller_no_import"
                result["error"] = "控制器不支持 input_formation_code()"
                result["elapsed_sec"] = round(self._clock() - started_at, 3)
                return result
            try:
                imported = bool(importer(coords['import_field_xy'], formation_code))
            except Exception as exc:
                imported = False
                result["error"] = "导入阵型失败：%s" % exc
            if not imported:
                result.setdefault("reason", "import_failed")
                result["elapsed_sec"] = round(self._clock() - started_at, 3)
                return result
            result["import_verified"] = True
            confirm_click = getattr(self.controller, 'click', None) if self.controller else None
            try:
                if callable(confirm_click):
                    confirm_click(coords['confirm_xy'][0], coords['confirm_xy'][1])
            except Exception:
                pass
        # 开战前视觉门禁先行（规格 §2.1：门禁放到开战前，
        # semi_auto 停在 VS 弹窗时也返回 preflight_detail 供操作者确认）。
        preflight_already = _preflight_cache.get('ok') if isinstance(_preflight_cache, dict) else None
        if preflight_already is None:
            _pf_ok, _pf_reasons = self._preflight_sanity(
                preflight_check_fn=preflight_check_fn,
                preflight_ocr_texts=preflight_ocr_texts,
                own_power=own_power, opponent_power=opponent_power,
                min_power_ratio=min_power_ratio, frame=preflight_frame,
                expected_min_units=expected_min_units,
                require_hero_skill=require_hero_skill, vs_preflight=vs_preflight)
            _preflight_cache['ok'] = _pf_ok
            _preflight_cache['reasons'] = _pf_reasons
        else:
            _pf_ok, _pf_reasons = preflight_already, (_preflight_cache.get('reasons') or [])
        if not _pf_ok:
            result["error_code"] = "preflight_sanity_failed"
            result["reason"] = "preflight_sanity_failed"
            result["preflight_reasons"] = _pf_reasons
            result["preflight_detail"] = getattr(self, 'last_preflight', None)
            result["error"] = "战前健全性检查未通过，已拦截开战：" + "；".join(_pf_reasons)
            result["elapsed_sec"] = round(self._clock() - started_at, 3)
            return result
        result["preflight_ok"] = True
        result["preflight_detail"] = getattr(self, 'last_preflight', None)
        # 开战前强制确认（与规格一致）。
        if self.guard is not None:
            try:
                self.guard.check_operation("start_battle")
            except GuardBlockedError as exc:
                reason_code = getattr(exc, "reason_code", None)
                if reason_code == "needs_human_confirm":
                    result["awaiting_human_confirm"] = True
                    result["reason"] = "semi_auto 档需人工确认开战"
                    result["outcome"] = "awaiting_human"
                else:
                    result["reason"] = "guard_blocked_start"
                    result["guard_reason"] = reason_code
                    result["guard_message"] = str(exc)
                result["elapsed_sec"] = round(self._clock() - started_at, 3)
                return result
        else:
            result["awaiting_human_confirm"] = True
            result["reason"] = "未注入护栏，按 semi_auto 保守停在人工确认"
            result["elapsed_sec"] = round(self._clock() - started_at, 3)
            return result
        # 门禁已在 guard 之前判定并登记（见上），下方直接校验开战坐标。
        battle_xy = coords.get('battle_xy')
        if not battle_xy:
            result["reason"] = "battle_xy_uncalibrated"
            result["error"] = "布阵页开战按钮坐标尚未校准，拒绝盲点开战"
            result["elapsed_sec"] = round(self._clock() - started_at, 3)
            return result
        starter = getattr(self.controller, 'click', None) if self.controller else None
        try:
            started = bool(starter(battle_xy[0], battle_xy[1])) if callable(starter) else False
        except Exception:
            started = False
        result["started"] = started
        if not started:
            result["reason"] = "start_click_failed"
            result["elapsed_sec"] = round(self._clock() - started_at, 3)
            return result
        if wait_result:
            outcome = self._wait_battle_result(secs=120)
            result["outcome"] = outcome
            if outcome in ('win', 'lose') and self.guard is not None:
                try:
                    self.guard.record_battle_result(outcome == "win")
                except Exception:
                    pass
        result["elapsed_sec"] = round(self._clock() - started_at, 3)
        return result

    def _wait_battle_result(self, secs=120, *, close_result=True):
        '轮询等结算页并视觉判读胜负；判不出胜负如实返回 unknown（绝不假报 win）。'
        deadline = self._clock() + float(secs)
        saw_result = False
        while self._clock() < deadline:
            frame = self._grab()
            if frame is not None:
                verdict = inspect_result_frame(frame)
                self.last_result_verdict = verdict
                if verdict.get('is_result'):
                    saw_result = True
                    outcome = verdict.get('outcome') or 'unknown'
                    if close_result:
                        self._close_result_page()
                    return outcome
            self._sleep(2.0)
        return 'unknown' if saw_result else 'timeout'

    def _close_result_page(self):
        '点结算页「知道了」(488,369) 关闭结算回竞技场主页；失败只记 lastIoresult_close 不抛错。'
        click = getattr(self.controller, 'click', None) if self.controller else None
        self.last_result_close = None
        if not callable(click):
            self.last_result_close = {'ok': False, 'error_code': 'controller_unavailable',
                                      'error': '控制器未提供 click()，无法关闭结算页'}
            return self.last_result_close
        xy = ARENA_LAYOUT.get('result_confirm_xy')
        try:
            clicked = bool(click(xy[0], xy[1]))
        except Exception as exc:
            clicked = False
            self.last_result_close = {'ok': False, 'error_code': 'result_close_failed',
                                      'error': '%s: %s' % (type(exc).__name__, exc)}
            return self.last_result_close
        if clicked:
            self._sleep(1.5)
        self.last_result_close = {'ok': clicked, 'xy': list(xy) if xy else None}
        return self.last_result_close

    def recover_or_navigate(self, action):
        '确定性恢复/跳转（白名单动作，先过黑名单与护栏）。'
        if str(action or "") not in RECOVER_ACTIONS:
            return {"ok": False, "error_code": "unknown_action",
                    "error": "未知恢复动作 %r（白名单：%s）" % (action, "、".join(RECOVER_ACTIONS)),
                    "action": action}
        before = self.detect_screen_state()
        before_page = before.get("page")
        blocked = {"ok": False, "action": action, "before_page": before_page,
                   "after_page": before_page, "blocked_by_guard": True,
                   "guard_state": self._guard_state_text()}
        if before.get('blocked_by_guard'):
            out = dict(blocked)
            out["error"] = "当前画面命中消费黑名单，已暂停并拒绝点击"
            return out
        # 先过写护栏（close_popup 属只读关闭也走 view_defend 专用通道，其余走 click）。
        click = getattr(self.controller, 'click', None) if self.controller else None
        click_read = getattr(self.controller, 'click_read_only', None) if self.controller else None
        def _do_click(xy, read_only=False):
            fn = click_read if read_only else click
            if not callable(fn):
                return False
            try:
                if read_only:
                    return bool(fn(xy[0], xy[1]))
                return bool(fn(xy[0], xy[1]))
            except Exception:
                return False
        ok = False
        note = None
        if action == "close_popup":
            if before_page == "arena_defend_modal":
                if self.guard is not None:
                    try:
                        self.guard.check_operation("view_defend")
                    except GuardBlockedError as exc:
                        out = dict(blocked)
                        out["error"] = str(exc)
                        return out
                ok = _do_click(ARENA_LAYOUT["defend_modal_close_xy"], read_only=True)
            else:
                note = "当前不在守阵弹窗，没有可关的弹窗"
        elif action in ("refresh_opponents", "return_mode_home", "switch_classic", "switch_legend"):
            if before_page != 'arena_home':
                note = "当前不在竞技场主页（page=%s），该动作不执行" % before_page
            else:
                if self.guard is not None:
                    try:
                        self.guard.check_operation("click")
                    except GuardBlockedError as exc:
                        out = dict(blocked)
                        out["error"] = str(exc)
                        out["guard_reason"] = getattr(exc, "reason_code", None)
                        return out
                if action == "refresh_opponents":
                    # 免费刷新对手：底部刷新按钮。付费刷新（钻石）弹窗由上方黑名单预检拦截。
                    ok = _do_click(ARENA_LAYOUT["refresh_xy"])
                elif action == "switch_classic":
                    ok = _do_click(ARENA_LAYOUT["tab_classic_xy"])
                elif action == "switch_legend":
                    ok = _do_click(ARENA_LAYOUT["tab_legend_xy"])
                elif action == "return_mode_home":
                    note = "已在竞技场主页，无需跳转"
                    ok = True
        after = self.detect_screen_state()
        out = {"ok": bool(ok), "action": action, "before_page": before_page,
               "after_page": after.get("page"), "blocked_by_guard": False,
               "guard_state": self._guard_state_text()}
        if note:
            out["note"] = note
        return out


__all__ = ['ARENA_LAYOUT', 'DEFAULT_LINEUP_COORDS', 'PREFLIGHT_BLOCK_HINTS',
           'PREFLIGHT_HERO_GOLD_FRAC_MIN', 'PREFLIGHT_MIN_POWER_RATIO',
           'PREFLIGHT_SLOT_SAT_FRAC_MIN', 'PREFLIGHT_SLOT_STD_MIN',
           'ArenaFlow', 'PAGES', 'RECOVER_ACTIONS', 'inspect_result_frame',
           'inspect_vs_preflight']
