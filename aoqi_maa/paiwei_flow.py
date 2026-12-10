# -*- coding: utf-8 -*-
"""排位赛状态机：PaiweiFlow（限时布阵期只走 L1/L2/L3 快算，绝不调 LLM）。

坐标口径（960x560）：基础坐标复用 tools/arena_rank/ui.py 已实机坐标
PAIWEI_OPEN_RANK=(798,279) / PAIWEI_DEFEND_CLOSE=(890,47) /
PAIWEI_DEFEND_BUTTONS=[(780,y) for y in (170,245,320,395)] / PAIWEI_MAIN_CLOSE=(912,40)；
匹配/准备/结算坐标已于 2026-12-10 实机固化（见 output/maa_agent/poc/live_paiwei_coords.json
与 live_paiwei_*.png 像素复核）；仅禁选/挑战/锁阵等排位准备页上不存在的按钮仍为 None。
返回 paiwei_coords_uncalibrated 与待采集清单（见 UNCALIBRATED_COORDS）。
"""
import os
import time

from aoqi_maa.guard import GuardBlockedError
from aoqi_maa.solver_bridge import CounterCache, persist_snapshot, solve_paiwei_timed, summarize_snapshot

# 排位准备页战前门禁像素阈值（与竞技场 VS 同口径，见 inspect_paiwei_prep_preflight）：
# 空槽高饱和占比 <=0.001 且 std≈15；已上阵格占比 >=0.35 且 std>=71（live_paiwei_prep.png 实测）。
PREP_SLOT_SAT_FRAC_MIN = 0.11
PREP_SLOT_STD_MIN = 50.0
# 英雄技栏金色占比（排序通道口径）：排位准备页无英雄技时约 0.17（黄色文字小标签），阈值同 VS 取 0.28。
PREP_HERO_GOLD_FRAC_MIN = 0.28

# 已实机固化坐标（2026-12-10，960x560；中心点均经真实截图二次像素复核）。
PAIWEI_LAYOUT = {
    'viewport': (960, 560),
    'paiwei_open_rank_xy': (798, 279),
    'paiwei_defend_close_xy': (890, 47),
    'paiwei_defend_buttons': [(780, y) for y in (170, 245, 320, 395)],
    'paiwei_main_close_xy': (912, 40),
    # 匹配（主页金字「开始匹配」/ 匹配中同位「取消匹配」，实测点击成功）。
    'start_match_xy': (367, 368),
    'cancel_match_xy': (367, 368),
    'paiwei_match_start_xy': (367, 368),
    'paiwei_match_cancel_xy': (367, 368),
    # 准备页：左下「阵型」入口 / 中央「准备」/ 右上蓝底白叉（勿写成战术页的 (918,32)）。
    'prep_formation_xy': (236, 511),
    'prep_ready_xy': (484, 420),
    'prep_close_xy': (879, 44),
    'prep_countdown_xy': (480, 348),
    'prep_countdown_roi': (430, 332, 100, 32),
    # 战术页导码流（复用竞技场已实机验证坐标）：顶栏战术→导入→输入框→预览确定导入→关闭。
    'prep_tactics_flow': {
        'tactics_top_tab_xy': (837, 22),
        'tactics_import_xy': (325, 518),
        'import_field_xy': (478, 278),
        'import_preview_confirm_xy': (660, 522),
        'tactics_close_xy': (918, 32),
    },
    'paiwei_prep_import_field_xy': (478, 278),
    'paiwei_prep_confirm_xy': (660, 522),
    # 准备页左阵九宫格各格头像内区 ROI（x, y, w, h）：格界 x=144+gx*60、y=190+gy*56，内缩避边框/角标。
    # live_paiwei_prep.png 像素校准：5 只在阵（中行 3 + 底行 2）、右下与顶行 3 格为空。
    'prep_left_slots_rois': tuple(
        (150 + gx * 60, 196 + gy * 56, 48, 44)
        for gy in range(3) for gx in range(3)),
    # 左阵下方英雄技小标签 ROI（无英雄技=黄色「还没有英雄技」文字条）。
    'prep_left_hero_roi': (145, 388, 110, 16),
    # 三段结算（本轮实测逐段点击成功回主页）。
    'result_step1_confirm_xy': (488, 369),
    'result_step2_confirm_xy': (480, 498),
    'result_step3_close_xy': (480, 525),
    'battle_skip_xy': (936, 541),
    # 排位准备页上不存在的按钮：仍 None（诚实透出未校准，绝不盲点）。
    'paiwei_ban_slot_xy': None,
    'paiwei_challenge_xy': None,
    'paiwei_lock_xy': None,
}

# 待实机采集坐标键清单（未校准时在错误响应里如实透出）。
UNCALIBRATED_COORDS = [k for k, v in PAIWEI_LAYOUT.items() if v is None]

PAIWEI_PAGES = ('paiwei_home', 'paiwei_matching', 'paiwei_prep',
                'in_battle', 'result', 'popup_unknown', 'minimized')


def _sig(frame):
    '帧 -> (均值, 标准差)；不可读帧给 (0,0)。'
    try:
        import numpy as np
        arr = np.asarray(frame, dtype=float)
        if arr.size == 0:
            return 0.0, 0.0
        return float(arr.mean()), float(arr.std())
    except Exception:
        return 0.0, 0.0


def _roi_slice(arr, roi):
    '按 (x, y, w, h) 切 ROI；越界自动截断，空给 None。'
    try:
        x, y, w, h = [int(v) for v in roi]
        cell = arr[y:y + h, x:x + w]
        return cell if cell.size else None
    except Exception:
        return None


def inspect_paiwei_prep_preflight(frame, expected_min_units=5, require_hero_skill=True):
    """排位准备页纯视觉战前门禁（不依赖 OCR 模型）：判左阵已上阵格数 + 是否挂英雄技。

    像素校准（2026-12-10，live_paiwei_prep.png，960x560）：左阵 5 只在阵
    （中行 3 只 + 底行 2 只，顶行 3 格与右下 1 格为空槽），英雄技小标签显示
    「还没有英雄技」黄色文字（金色占比约 0.171 < 0.28）→ 判
    left_unit_count=5、has_hero_skill=False、ok=False、error_code=preflight_sanity_failed。
    判据与竞技场 inspect_vs_preflight 同口径（高饱和占比 >0.11 且 std>50 判已上阵；
    金色占比 >=0.28 判有英雄技），仅 ROI 按排位准备页布局（PAIWEI_LAYOUT）走。
    返回 {ok, left_unit_count, has_hero_skill, hero_gold_frac, slots, reasons, error_code?}。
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
        reasons.append("排位准备页帧不可读：%s：%s" % (type(exc).__name__, exc))
        detail["ok"] = False
        detail["error_code"] = "preflight_sanity_failed"
        return detail
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, axis=2)
    if arr.ndim != 3 or arr.size == 0:
        reasons.append("排位准备页帧形状异常：%r（期望 560x960x3）" % (getattr(arr, 'shape', None),))
        detail["ok"] = False
        detail["error_code"] = "preflight_sanity_failed"
        return detail
    sat = arr.max(axis=2) - arr.min(axis=2)
    filled = 0
    for idx, roi in enumerate(PAIWEI_LAYOUT['prep_left_slots_rois']):
        cell = _roi_slice(arr, roi)
        cell_sat = _roi_slice(sat, roi)
        if cell is None or cell_sat is None or cell_sat.size == 0:
            detail["slots"].append({"index": idx, "roi": list(roi), "filled": False,
                                    "sat_frac": None, "std": None})
            continue
        sat_frac = float((cell_sat > 50).mean())
        std = float(cell.std())
        is_filled = sat_frac > PREP_SLOT_SAT_FRAC_MIN and std > PREP_SLOT_STD_MIN
        filled += 1 if is_filled else 0
        detail["slots"].append({"index": idx, "roi": list(roi), "filled": bool(is_filled),
                                "sat_frac": round(sat_frac, 4), "std": round(std, 2)})
    detail["left_unit_count"] = filled
    hero = _roi_slice(arr, PAIWEI_LAYOUT['prep_left_hero_roi'])
    if hero is not None and hero.size:
        srt = np.sort(hero, axis=2)
        gold_frac = float(((srt[:, :, 2] > 170) & (srt[:, :, 1] > 125) & (srt[:, :, 0] < 140)).mean())
    else:
        gold_frac = 0.0
    detail["hero_gold_frac"] = round(gold_frac, 4)
    detail["has_hero_skill"] = bool(gold_frac >= PREP_HERO_GOLD_FRAC_MIN)
    try:
        need = int(expected_min_units)
    except (TypeError, ValueError):
        need = 5
    if filled < need:
        reasons.append("左阵已上阵格数 %d < 期望至少 %d 只（疑似导入丢精灵/残阵）" % (filled, need))
    if require_hero_skill and not detail["has_hero_skill"]:
        reasons.append("左阵未挂英雄技（英雄技栏金色占比 %.3f < %.2f，疑似「还没有英雄技」）"
                       % (gold_frac, PREP_HERO_GOLD_FRAC_MIN))
    if reasons:
        detail["ok"] = False
        detail["error_code"] = "preflight_sanity_failed"
    return detail


# 排位页面识别模板（resources/image 三张实测模板，期望左上角位置为真机帧像素复核结果）：
# - paiwei_start_match.png（175x70「开始匹配」金按钮）在主页帧 (280,335) 局部 NCC=1.0、灰度 MAD=0；
#   匹配中同位变「取消匹配」NCC约0.923 + 顶部「正在匹配」条亮字占比约0.09（主页约0.001）据此区分。
# - paiwei_prep_ready.png（120x60「准备」灰按钮）在准备页帧 (425,390) NCC=1.0、MAD=0；
#   paiwei_prep_close.png（40x40 右上蓝底白叉）在准备页帧 (860,25) NCC=1.0、MAD=0。
# 非排位帧（竞技场主页/守阵弹窗/战斗中）在上述期望位置的局部 NCC 最高仅约 0.27、
# 灰度 MAD 均 >48，故阈值取 NCC>=0.85 且灰度 MAD<=30（真机截屏有轻微压缩噪声时仍留足余量）。
PAIWEI_TEMPLATE_SPECS = {
    'paiwei_start_match': (280, 335),
    'paiwei_prep_ready': (425, 390),
    'paiwei_prep_close': (860, 25),
}
PAIWEI_TEMPLATE_NCC_MIN = 0.85
PAIWEI_TEMPLATE_GRAY_MAD_MAX = 30.0
PAIWEI_TEMPLATE_SEARCH_PX = 8
# 匹配中顶部横幅 ROI（x,y,w,h）：「正在匹配： 00:01」亮字在此区，亮像素（灰度>180）占比
# 主页约 0.001、匹配中约 0.09（阈值 0.03 分开）；竞技场主页此区近全亮（约0.96）但模板不命中。
PAIWEI_MATCHING_TOP_ROI = (300, 0, 360, 45)
PAIWEI_MATCHING_BRIGHT_MIN = 0.03

_PAIWEI_TEMPLATE_CACHE = {}


def _load_paiwei_template_gray(name):
    '加载排位识别模板并转灰度（与帧灰度同口径：三通道均值）；失败缓存 None。'
    if name in _PAIWEI_TEMPLATE_CACHE:
        return _PAIWEI_TEMPLATE_CACHE[name]
    arr = None
    try:
        import numpy as np
        from PIL import Image
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            'resources', 'image', name + '.png')
        rgb = np.asarray(Image.open(path).convert('RGB'), dtype=float)
        arr = rgb.mean(axis=2) if rgb.ndim == 3 else rgb
    except Exception:
        arr = None
    _PAIWEI_TEMPLATE_CACHE[name] = arr
    return arr


def _local_template_score(gray, tmpl_gray, topleft, search=PAIWEI_TEMPLATE_SEARCH_PX):
    '在期望位置正负 search 像素内扫灰度归一化相关（NCC），返回 (best_ncc, gray_mad, best_pos)。'
    try:
        import numpy as np
        th, tw = tmpl_gray.shape
        t0 = tmpl_gray - tmpl_gray.mean()
        tnorm = float(np.sqrt((t0 * t0).sum()))
        x0, y0 = int(topleft[0]), int(topleft[1])
        best_ncc, best_pos = -2.0, None
        for dy in range(-search, search + 1):
            for dx in range(-search, search + 1):
                x, y = x0 + dx, y0 + dy
                if x < 0 or y < 0 or y + th > gray.shape[0] or x + tw > gray.shape[1]:
                    continue
                cell = gray[y:y + th, x:x + tw]
                c0 = cell - cell.mean()
                denom = float(np.sqrt((c0 * c0).sum())) * tnorm
                value = float((c0 * t0).sum() / denom) if denom > 1e-9 else 0.0
                if value > best_ncc:
                    best_ncc, best_pos = value, (x, y)
        if best_pos is None:
            return None, None, None
        bx, by = best_pos
        mad = float(np.abs(gray[by:by + th, bx:bx + tw] - tmpl_gray).mean())
        return best_ncc, mad, best_pos
    except Exception:
        return None, None, None


class PaiweiFlow(object):
    '排位赛状态机：页面识别、限时匹配布阵、只读扫传说榜守阵。'

    def __init__(self, controller=None, live_session=None, guard=None,
                 counter_cache=None, fallback_store=None, solver_fn=None,
                 sleep_fn=None, clock_fn=None,
                 snapshot_timeout=6.0, screens_dir=None):
        self.controller = controller
        self.live = live_session
        self.guard = guard
        self.counter_cache = counter_cache if counter_cache is not None else CounterCache()
        self.fallback_store = fallback_store
        self._solver_fn = solver_fn
        self._sleep = sleep_fn if callable(sleep_fn) else time.sleep
        self._clock = clock_fn if callable(clock_fn) else time.time
        self.snapshot_timeout = float(snapshot_timeout)
        self.screens_dir = screens_dir
        self.last_preflight = None

    def _minimized(self):
        driver = getattr(self.controller, 'driver', None) if self.controller else None
        backend = getattr(driver, 'backend', None) if driver else None
        top = getattr(driver, 'top_hwnd', None) if driver else None
        if backend is not None and top is not None:
            try:
                return bool(backend.is_minimized(top))
            except Exception:
                pass
        last_error = getattr(self.controller, 'last_error', '') if self.controller else ''
        return '最小化' in str(last_error or '')

    def _grab(self):
        if self.controller is None:
            return None
        try:
            return self.controller.screencap()
        except Exception:
            return None

    def detect_screen_state(self, frame=None, ocr_texts=None):
        '识别排位页面（只读：截屏像素特征 + OCR 消费黑名单一票否决）。'
        result = {'page': 'popup_unknown', 'blocked_by_guard': False,
                  'guard_state': None, 'frame_stats': None, 'minimized': False}
        if self._minimized():
            result.update({'page': 'minimized', 'minimized': True})
            return result
        cur = frame if frame is not None else self._grab()
        if cur is None:
            result['notes'] = '无帧可识别：控制器未连接或截屏失败'
            return result
        mean, std = _sig(cur)
        result['frame_stats'] = {'mean': round(mean, 2), 'std': round(std, 2)}
        texts = list(ocr_texts or [])
        blocked = False
        if self.guard is not None and texts:
            try:
                blocked = bool(self.guard.check_ocr_texts(texts))
            except Exception:
                blocked = False
        if blocked:
            st = getattr(self.guard, 'state', None)
            result.update({'blocked_by_guard': True,
                           'guard_state': getattr(st, 'value', None) or str(st)})
            return result
        # 全黑近似最小化后帧（与上文 _minimized 同口径的保守兜底）。
        if mean < 8 and std < 8:
            result['page'] = 'minimized'
            result['minimized'] = True
            result['notes'] = '近全黑帧，按最小化保守处理'
            return result
        # --- 真实页面识别（2026-12-10 真机帧校准）：期望位置局部模板 + 结算判读 ---
        # 顺序：先判结算（横幅/按钮特征与排位页不重叠），再判准备页（双模板强证据），
        # 最后判主页/匹配中（开始匹配模板命中后按顶部横幅亮字区分）。任一帧都不命中时
        # 如实归 popup_unknown（竞技场主页帧至少在期望位置无一模板命中，绝不误判）。
        try:
            import numpy as np
            arr = np.asarray(cur, dtype=float)
            if arr.ndim == 3:
                gray = arr.mean(axis=2)
            elif arr.ndim == 2:
                gray = arr
            else:
                gray = None
        except Exception:
            gray = None
        if gray is None:
            result['notes'] = '帧形状异常无法识别：%r' % (getattr(cur, 'shape', None),)
            return result
        scores = {}
        for tname, topleft in PAIWEI_TEMPLATE_SPECS.items():
            tmpl = _load_paiwei_template_gray(tname)
            if tmpl is None:
                scores[tname] = {'ncc': None, 'gray_mad': None, 'pos': None, 'hit': False}
                continue
            ncc, mad, pos = _local_template_score(gray, tmpl, topleft)
            hit = (ncc is not None and mad is not None
                   and ncc >= PAIWEI_TEMPLATE_NCC_MIN and mad <= PAIWEI_TEMPLATE_GRAY_MAD_MAX)
            scores[tname] = {'ncc': round(ncc, 4) if ncc is not None else None,
                             'gray_mad': round(mad, 2) if mad is not None else None,
                             'pos': list(pos) if pos else None, 'hit': bool(hit)}
        result['template_scores'] = scores
        # 结算页：复用竞技场 inspect_result_frame（排位结算与竞技场同横幅/按钮特征）。
        try:
            from aoqi_maa.arena_flow import inspect_result_frame
            verdict = inspect_result_frame(cur)
        except Exception:
            verdict = {'is_result': False}
        result['result_verdict'] = verdict
        if verdict.get('is_result'):
            result['page'] = 'result'
            result['outcome'] = verdict.get('outcome') or 'unknown'
            result['notes'] = '结算横幅/按钮特征命中，判 result（胜负=%s）' % result['outcome']
            return result
        # 准备页：双模板同命中才判（真机帧两者均为 NCC=1.0/MAD=0；竞技场弹窗帧准备模板最高仅约 0.77 且在全帧扫位、期望位仅约 0.04，期望位双命中可排除误判）。
        prep_hit = bool(scores.get('paiwei_prep_ready', {}).get('hit')
                        and scores.get('paiwei_prep_close', {}).get('hit'))
        if prep_hit:
            result['page'] = 'paiwei_prep'
            result['notes'] = '准备页双模板（准备按钮+右上关闭叉）期望位置同命中'
            return result
        # 主页/匹配中：开始匹配模板命中（匹配中同位为取消匹配，模板灰度仍高度相关）。
        if scores.get('paiwei_start_match', {}).get('hit'):
            tx, ty, tw, th = PAIWEI_MATCHING_TOP_ROI
            h, w = gray.shape[0], gray.shape[1]
            x0, y0 = max(0, tx), max(0, ty)
            x1, y1 = min(w, tx + tw), min(h, ty + th)
            top_cell = gray[y0:y1, x0:x1]
            bright = float((top_cell > 180).mean()) if top_cell.size else 0.0
            result['matching_top_bright_frac'] = round(bright, 4)
            if bright >= PAIWEI_MATCHING_BRIGHT_MIN:
                result['page'] = 'paiwei_matching'
                result['notes'] = '开始匹配模板命中且顶部「正在匹配」横幅亮字占比 %.3f >= %.2f，判匹配中' % (bright, PAIWEI_MATCHING_BRIGHT_MIN)
            else:
                result['page'] = 'paiwei_home'
                result['notes'] = '开始匹配模板期望位置命中且无匹配横幅，判排位主页'
            return result
        result['notes'] = '排位模板均未在期望位置命中：保守归 popup_unknown'
        return result

    def _coords_ready(self, paiwei_coords):
        '合并坐标：显式传 dict 覆盖默认表；返回 (coords, missing_keys)。'
        coords = dict(PAIWEI_LAYOUT)
        if isinstance(paiwei_coords, dict) and paiwei_coords:
            coords.update(paiwei_coords)
        missing = [k for k in UNCALIBRATED_COORDS if not coords.get(k)]
        return coords, missing

    def scan_rank_defends(self, max_targets=4):
        '只读查看传说榜守阵（view_defend 护栏；点开守阵按钮+关闭 X，0 消耗）。'
        if self.guard is not None:
            try:
                self.guard.check_operation('view_defend')
            except GuardBlockedError as exc:
                return {'ok': False, 'error_code': 'guard_blocked', 'error': str(exc),
                        'guard_reason': getattr(exc, 'reason_code', None), 'targets': []}
        if self.live is None:
            return {'ok': False, 'error_code': 'live_unavailable',
                    'error': 'LiveSession 未注入，无法关联守阵快照', 'targets': []}
        click_read = getattr(self.controller, 'click_read_only', None) if self.controller else None
        if not callable(click_read):
            return {'ok': False, 'error_code': 'controller_unavailable',
                    'error': '控制器未提供 click_read_only()', 'targets': []}
        try:
            want = list(range(min(4, max(0, int(max_targets or 0)))))
        except (TypeError, ValueError):
            return {'ok': False, 'error_code': 'invalid_slots', 'error': 'max_targets 不合法', 'targets': []}
        targets = []
        for idx in want:
            entry = {'rank_idx': idx, 'snapshot_key': None, 'summary': None, 'warning': None}
            prev_keys = set()
            try:
                for pub in self.live.list_snapshots():
                    if isinstance(pub, dict) and pub.get('key'):
                        prev_keys.add(pub['key'])
            except Exception:
                pass
            bx, by = PAIWEI_LAYOUT['paiwei_defend_buttons'][idx]
            clicked = False
            try:
                clicked = bool(click_read(bx, by))
            except Exception as exc:
                entry['warning'] = '点守阵失败：%s' % exc
            if clicked:
                self._sleep(0.8)
                raw = self.live.wait_new_snapshot(prev_keys, timeout=self.snapshot_timeout)
                if raw is None:
                    entry['warning'] = '查看后 %.1fs 内没有新的排位守阵快照' % self.snapshot_timeout
                else:
                    entry['snapshot_key'] = raw.get('key') or raw.get('snapshot_key')
                    entry['summary'] = summarize_snapshot(raw)
                    try:
                        persist_snapshot(raw)
                    except Exception:
                        pass
                cx, cy = PAIWEI_LAYOUT['paiwei_defend_close_xy']
                try:
                    click_read(cx, cy)
                except Exception:
                    pass
            targets.append(entry)
        return {'ok': True, 'mode': 'paiwei', 'targets': targets}

    def close_result_sequence(self, *, paiwei_coords=None, sleep_sec=0.8):
        '三段结算关闭：按序点知道了→确定→关闭，回 paiwei_home（2026-12-10 实测逐段成功）。'
        result = {'ok': False, 'steps': [], 'page': None}
        if self.guard is not None:
            try:
                self.guard.check_operation('click')
            except GuardBlockedError as exc:
                result.update({'error_code': 'guard_blocked', 'error': str(exc),
                               'guard_reason': getattr(exc, 'reason_code', None)})
                return result
        coords, _missing = self._coords_ready(paiwei_coords)
        steps = [('result_step1_confirm_xy', coords.get('result_step1_confirm_xy')),
                 ('result_step2_confirm_xy', coords.get('result_step2_confirm_xy')),
                 ('result_step3_close_xy', coords.get('result_step3_close_xy'))]
        missing = [name for name, xy in steps if not xy]
        if missing:
            result.update({'error_code': 'paiwei_coords_uncalibrated',
                           'error': '三段结算坐标尚未校准，拒绝盲点（待采集：%s）' % '、'.join(missing),
                           'missing_required': missing})
            return result
        click = getattr(self.controller, 'click', None) if self.controller else None
        if not callable(click):
            result.update({'error_code': 'controller_unavailable',
                           'error': '控制器未提供 click()，无法关闭结算'})
            return result
        for name, xy in steps:
            try:
                clicked = bool(click(xy[0], xy[1]))
            except Exception as exc:
                result['steps'].append({'name': name, 'xy': list(xy), 'clicked': False,
                                        'error': '%s: %s' % (type(exc).__name__, exc)})
                continue
            result['steps'].append({'name': name, 'xy': list(xy), 'clicked': clicked})
            if clicked:
                self._sleep(sleep_sec)
        result['ok'] = all(s.get('clicked') for s in result['steps']) and len(result['steps']) == 3
        state = self.detect_screen_state()
        result['page'] = state.get('page')
        result['final_state'] = state
        if not result['ok']:
            result['error_code'] = 'result_close_failed'
            result['error'] = '三段结算未全部点中（见 steps 明细）'
        return result

    def match_and_prepare(self, *, deadline_sec=90.0, paiwei_coords=None,
                          wait_snapshot_sec=None, top_k=3, match_wait_sec=None,
                          navigate_tactics=True, check_backpack=True, roster_path=None,
                          wait_result=True):
        '排位限时流程：护栏串行 -> 等对手快照 -> L1/L2/L3 快算 -> 后台导码校验 -> 战前视觉门禁。默认 90 秒（实测 120 秒倒计时留 30 秒余量），可传更小值测 L3 退避。'
        result = {'ok': False, 'tier': None, 'started': False}
        started_at = self._clock()
        prep_started_at = None

        def _stamp_elapsed():
            '盖耗时戳：整场 elapsed_sec + 匹配段/准备段拆分（准备段起点为收到对手快照那刻）。'
            now = self._clock()
            result['elapsed_sec'] = round(now - started_at, 3)
            if prep_started_at is not None:
                result['match_elapsed_sec'] = round(prep_started_at - started_at, 3)
                result['prep_elapsed_sec'] = round(now - prep_started_at, 3)
            return result
        coords, missing = self._coords_ready(paiwei_coords)
        result['missing_coords'] = list(missing)
        result['uncalibrated_coords'] = list(UNCALIBRATED_COORDS)
        # 1) 时间预算与护栏前置（observe 禁点；semi_auto 后面停在开战/锁阵前）。
        if self.guard is not None:
            try:
                self.guard.check_operation('import_formation')
            except GuardBlockedError as exc:
                result.update({'error_code': 'guard_blocked', 'error': str(exc),
                               'guard_reason': getattr(exc, 'reason_code', None)})
                _stamp_elapsed()
                return result
        # 2) 未校准坐标安全拒点：缺匹配/布阵关键坐标时绝不盲点。
        need = ('paiwei_match_start_xy', 'paiwei_prep_import_field_xy', 'paiwei_prep_confirm_xy')
        missing_need = [k for k in need if not coords.get(k)]
        if missing_need:
            result.update({'error_code': 'paiwei_coords_uncalibrated',
                           'error': '排位匹配/限时布阵坐标尚未实机校准，拒绝盲点（待采集：%s）' % '、'.join(missing_need),
                           'missing_required': missing_need})
            _stamp_elapsed()
            return result
        if self.live is None:
            result.update({'error_code': 'live_unavailable', 'error': 'LiveSession 未注入，无法捕获匹配对手'})
            _stamp_elapsed()
            return result
        # 3) 点匹配（已校准才走到这里）-> 等对手快照（16_6_11 优先，任意新快照亦可）。
        click = getattr(self.controller, 'click', None) if self.controller else None
        if callable(click):
            try:
                click(coords['paiwei_match_start_xy'][0], coords['paiwei_match_start_xy'][1])
            except Exception:
                pass
        prev_keys = set()
        try:
            for pub in self.live.list_snapshots():
                if isinstance(pub, dict) and pub.get('key'):
                    prev_keys.add(pub['key'])
        except Exception:
            pass
        # 等匹配快照时长：显式 wait_snapshot_sec 优先，其次 match_wait_sec，默认 45.0
        # （实测匹配约 12 秒；旧 min(6.0, ...) 口径比实测还短会误判超时）。
        if wait_snapshot_sec is not None:
            wait_sec = float(wait_snapshot_sec)
        elif match_wait_sec is not None:
            wait_sec = float(match_wait_sec)
        else:
            wait_sec = 45.0
        result['match_wait_sec'] = wait_sec
        snapshot = self.live.wait_new_snapshot(prev_keys, timeout=wait_sec)
        # 准备倒计时起点：收到对手快照（16_6_11）那刻才开始扣 deadline，
        # 匹配等待（实测 12~40 秒）不计入 120 秒准备页预算（elapsed 仍记整场）。
        if snapshot is not None:
            prep_started_at = self._clock()  # noqa: F824 闭包变量由 _stamp_elapsed 读取（Python 按名绑定）
            result['match_elapsed_sec'] = round(prep_started_at - started_at, 3)
        if snapshot is None:
            # 超时未匹到人：后台点「取消匹配」(367,368) 安全取消再如实返回 match_timeout。
            cancel_xy = coords.get('cancel_match_xy') or PAIWEI_LAYOUT.get('cancel_match_xy')
            cancel_clicked = False
            if callable(click) and cancel_xy:
                try:
                    cancel_clicked = bool(click(cancel_xy[0], cancel_xy[1]))
                except Exception:
                    cancel_clicked = False
            result['cancel_match_clicked'] = cancel_clicked
            result['cancel_match_xy'] = list(cancel_xy) if cancel_xy else None
            result.update({'error_code': 'match_timeout',
                           'error': '匹配等待 %.1fs 未捕获到对手快照（16_6_11 未到），已点取消匹配（点击成功=%s）' % (wait_sec, cancel_clicked)})
            _stamp_elapsed()
            return result
        try:
            persist_snapshot(snapshot)
        except Exception:
            pass
        # 4) 限时快算（L1/L2/L3，不经过 LLM）。
        _remain_from = prep_started_at if prep_started_at is not None else started_at
        remaining = max(1.0, float(deadline_sec) - (self._clock() - _remain_from))
        solved = solve_paiwei_timed(snapshot, deadline_sec=remaining, top_k=top_k,
                                     counter_cache=self.counter_cache,
                                     fallback_store=self.fallback_store,
                                     solver_fn=self._solver_fn)
        result['solved'] = solved
        result['tier'] = solved.get('tier')
        if not solved.get('ok') or not solved.get('candidates'):
            result.update({'error_code': solved.get('error_code') or 'solve_failed',
                           'error': solved.get('error') or '限时求解没有合法候选'})
            _stamp_elapsed()
            return result
        code = (solved.get('candidates') or [{}])[0].get('formation_code')
        result['formation_code'] = code
        result['snapshot_key'] = solved.get('snapshot_key') or snapshot.get('key') or snapshot.get('snapshot_key')
        # 5) 把 Top-1 破阵代码导入排位阵容：
        # 默认 navigate_tactics=True 走完整 6 步导航（阵型入口 -> 战术页导码 -> 回准备页，
        # 并在引擎内跑准备页视觉门禁）；navigate_tactics=False 保留旧两步兼容口径。
        imported = False
        imp_detail = None
        if navigate_tactics:
            from aoqi_maa.tactics_import import import_formation_via_tactics
            imp_detail = import_formation_via_tactics(
                self.controller, self.guard, code,
                entry='paiwei_prep', check_backpack=bool(check_backpack),
                roster_path=roster_path, sleep_fn=self._sleep, clock_fn=self._clock)
            result['import_detail'] = imp_detail
            result['import_steps'] = imp_detail.get('steps') or []
            result['backpack_check'] = imp_detail.get('backpack_check')
            imported = bool(imp_detail.get('import_verified'))
            result['import_verified'] = imported
            if imp_detail.get('error_code') == 'pets_not_in_backpack':
                result.update({'ok': False, 'error_code': 'pets_not_in_backpack',
                               'error': imp_detail.get('error'),
                               'missing_pets': imp_detail.get('missing_pets')})
                _stamp_elapsed()
                return result
            if imp_detail.get('error_code') == 'guard_blocked':
                result.update({'ok': False, 'error_code': 'guard_blocked',
                               'error': imp_detail.get('error'),
                               'guard_reason': imp_detail.get('guard_reason')})
                _stamp_elapsed()
                return result
            if not imported:
                result.update({'ok': False,
                               'error_code': imp_detail.get('error_code') or 'import_failed',
                               'error': imp_detail.get('error') or '战术页导码导入失败（见 import_steps）'})
                _stamp_elapsed()
                return result
            # 引擎内门禁已跑（回准备页截帧）；同步到 result 并在不过时直接拦截。
            engine_preflight = imp_detail.get('preflight')
            if isinstance(engine_preflight, dict):
                self.last_preflight = engine_preflight
                result['preflight'] = engine_preflight
                result['preflight_ok'] = bool(engine_preflight.get('ok'))
                if not engine_preflight.get('ok'):
                    result.update({'ok': False, 'error_code': 'preflight_sanity_failed',
                                   'error': '排位战前视觉门禁未通过，已拦截开战：' + '；'.join(engine_preflight.get('reasons') or []),
                                   'preflight_reasons': list(engine_preflight.get('reasons') or [])})
                    _stamp_elapsed()
                    return result
        else:
            importer = getattr(self.controller, 'input_formation_code', None) if self.controller else None
            if callable(importer) and code:
                try:
                    imported = bool(importer(coords['paiwei_prep_import_field_xy'], code))
                except Exception:
                    imported = False
            result['import_verified'] = imported
            if callable(click) and imported:
                try:
                    click(coords['paiwei_prep_confirm_xy'][0], coords['paiwei_prep_confirm_xy'][1])
                except Exception:
                    pass
        # 5.5) 战前纯视觉门禁（排位准备页）：完整导航分支已在引擎内跑过门禁，
        # 这里仅在关闭导航的兼容分支补跑；不过绝不点「准备」开战。
        frame = None if navigate_tactics else self._grab()
        if frame is not None:
            verdict = inspect_paiwei_prep_preflight(frame)
            self.last_preflight = verdict
            result['preflight'] = verdict
            if not verdict.get('ok'):
                result.update({'ok': False, 'error_code': 'preflight_sanity_failed',
                               'error': '排位战前视觉门禁未通过，已拦截开战：' + '；'.join(verdict.get('reasons') or []),
                               'preflight_reasons': list(verdict.get('reasons') or [])})
                _stamp_elapsed()
                return result
            result['preflight_ok'] = True
        # 6) 开战/锁阵前确认：semi_auto 优雅停手；full_auto 再过 start_battle 配额门禁。
        if self.guard is not None:
            try:
                self.guard.check_operation('start_battle')
            except GuardBlockedError as exc:
                if getattr(exc, 'reason_code', None) == 'needs_human_confirm':
                    result.update({'ok': True, 'awaiting_human_confirm': True,
                                   'error_code': 'needs_human_confirm',
                                   'error': 'semi_auto 档停在开战/锁阵前，请人工确认'})
                else:
                    result.update({'error_code': 'guard_blocked', 'error': str(exc),
                                   'guard_reason': getattr(exc, 'reason_code', None)})
                _stamp_elapsed()
                return result
        else:
            result.update({'ok': True, 'awaiting_human_confirm': True})
            _stamp_elapsed()
            return result
        # full_auto 门禁已过：真正点击「准备」(484,420) 开战。
        result['ok'] = True
        result['started'] = False
        ready_xy = coords.get('prep_ready_xy') or PAIWEI_LAYOUT.get('prep_ready_xy')
        if callable(click) and ready_xy:
            try:
                result['started'] = bool(click(ready_xy[0], ready_xy[1]))
            except Exception:
                result['started'] = False
            result['ready_xy'] = list(ready_xy)
        if not result['started']:
            result.update({'error_code': 'start_click_failed',
                           'error': '点击排位「准备」开战失败（见 ready_xy），未进入战斗'})
            _stamp_elapsed()
            return result
        if wait_result:
            self._wait_paiwei_result()
            try:
                closed = self.close_result_sequence()
            except Exception as exc:
                closed = {'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)}
            result['result_close'] = closed
            outcome = getattr(self, 'last_battle_outcome', None)
            result['outcome'] = outcome
            if outcome in ('win', 'lose') and self.guard is not None:
                try:
                    self.guard.record_battle_result(outcome == 'win')
                except Exception:
                    pass
        _stamp_elapsed()
        return result

    def _wait_paiwei_result(self, secs=180):
        '轮询等排位结算页并视觉判读胜负（判不出如实 unknown）；返回 outcome 并存 last_battle_outcome。'
        from aoqi_maa.arena_flow import inspect_result_frame
        deadline = self._clock() + float(secs)
        saw_result = False
        while self._clock() < deadline:
            frame = self._grab()
            if frame is not None:
                verdict = inspect_result_frame(frame)
                self.last_result_verdict = verdict
                if verdict.get('is_result'):
                    saw_result = True
                    self.last_battle_outcome = verdict.get('outcome') or 'unknown'
                    return self.last_battle_outcome
            self._sleep(2.0)
        self.last_battle_outcome = 'unknown' if saw_result else 'timeout'
        return self.last_battle_outcome


RESULT_SEQUENCE_XYS = (PAIWEI_LAYOUT['result_step1_confirm_xy'],
                       PAIWEI_LAYOUT['result_step2_confirm_xy'],
                       PAIWEI_LAYOUT['result_step3_close_xy'])

__all__ = ['PAIWEI_LAYOUT', 'PAIWEI_PAGES', 'RESULT_SEQUENCE_XYS', 'UNCALIBRATED_COORDS',
           'PREP_HERO_GOLD_FRAC_MIN', 'PREP_SLOT_SAT_FRAC_MIN', 'PREP_SLOT_STD_MIN',
           'PAIWEI_TEMPLATE_SPECS', 'PAIWEI_TEMPLATE_NCC_MIN', 'PAIWEI_TEMPLATE_GRAY_MAD_MAX',
           'PAIWEI_MATCHING_TOP_ROI', 'PAIWEI_MATCHING_BRIGHT_MIN',
           'PaiweiFlow', 'inspect_paiwei_prep_preflight']
