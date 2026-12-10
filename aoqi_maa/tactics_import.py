# -*- coding: utf-8 -*-
"""统一 6 步纯后台导码引擎（竞技场与排位赛共用）。

把 2026-12-10 Air奥奇真机实测通过的导码链路抽成独立、可单测的
import_formation_via_tactics(...)：从主页/VS 弹窗/排位准备页/战术页进入，
点击战术入口 -> 展开底部工具栏 -> 打开导入弹窗 -> WM_CHAR 输码 ->
输码后默认直接点「确定导入」（实测输完 AQ...LEGEND 自动弹预览框，默认不再补点「导入阵型」(480,378)；submit_fallback=True 仅作显式兜底）-> 关闭回上一页，全程纯后台点击。

安全口径：入口先过 guard.check_operation("import_formation")；校验阵型代码
合法性（aoqi_client.formation_code.decode）；check_backpack=True 且 roster
可读时先核对背包，代码精灵在仓库/未拥有则直接拦截 pets_not_in_backpack，
绝不把残阵导进游戏；每步点击前复查 guard 急停/熔断（STOPPED/TRIPPED 时
check_operation 抛 GuardBlockedError），命中即中止并保留已完成步骤明细。
导入完成后回到 VS/排位准备页时自动跑视觉战前门禁（可关闭供假帧单测）。
坐标统一取自 ARENA_LAYOUT / PAIWEI_LAYOUT 的实机固化表（960x560）。
"""
import time

from aoqi_maa.guard import GuardBlockedError

# 支持的入口枚举。
ENTRIES = ('arena_home', 'arena_vs', 'paiwei_prep', 'tactics_page')
_NEED_VS_VERIFY = ('arena_home', 'arena_vs')
_NEED_PREP_VERIFY = ('paiwei_prep',)


def _valid_formation_code(code):
    '校验阵型代码合法性（委托 aoqi_client.formation_code.decode）。'
    if not isinstance(code, str) or not code.strip():
        return False, '阵型代码为空'
    try:
        from aoqi_client.formation_code import decode
        decode(code)
        return True, None
    except Exception as exc:
        return False, '阵型代码不合法：%s' % exc


def _now_clock(clock_fn):
    try:
        return float(clock_fn())
    except Exception:
        return time.time()


def import_formation_via_tactics(controller=None, guard=None, formation_code=None,
                                 *, entry='arena_vs', slot_idx=None,
                                 check_backpack=True, roster_path=None,
                                 sleep_fn=None, clock_fn=None,
                                 grab_fn=None, close_after=True,
                                 verify_preflight=True, submit_fallback=False,
                                 backpack_check_fn=None):
    """走完 6 步纯后台导码链，把 AQ...LEGEND 导入游戏阵容。返回 steps 明细。"""
    sleep = sleep_fn if callable(sleep_fn) else time.sleep
    clock = clock_fn if callable(clock_fn) else time.time
    started_at = _now_clock(clock)
    result = {'ok': False, 'entry': entry, 'slot_idx': slot_idx,
              'import_verified': False, 'steps': [], 'elapsed_sec': 0.0}

    def _finish():
        result['elapsed_sec'] = round(max(0.0, _now_clock(clock) - started_at), 3)
        return result

    if entry not in ENTRIES:
        result.update({'error_code': 'invalid_entry',
                       'error': '未知导码入口 %r（支持：%s）' % (entry, '、'.join(ENTRIES))})
        return _finish()
    from aoqi_maa.arena_flow import ARENA_LAYOUT
    from aoqi_maa.paiwei_flow import PAIWEI_LAYOUT
    plan = []
    if entry == 'arena_home':
        try:
            idx = int(slot_idx)
        except (TypeError, ValueError):
            result.update({'error_code': 'invalid_slot',
                           'error': 'arena_home 入口必须提供合法 slot_idx（0..4），收到 %r' % (slot_idx,)})
            return _finish()
        if idx < 0 or idx > 4:
            result.update({'error_code': 'invalid_slot',
                           'error': 'slot_idx 须在 0..4（收到 %r）' % (slot_idx,)})
            return _finish()
        plan.append(('open_vs_popup', tuple(ARENA_LAYOUT['view_xy'][idx]), 2.5))
        plan.append(('enter_tactics_from_vs', tuple(ARENA_LAYOUT['vs_tactics_xy']), 2.0))
    elif entry == 'arena_vs':
        plan.append(('enter_tactics_from_vs', tuple(ARENA_LAYOUT['vs_tactics_xy']), 2.0))
    elif entry == 'paiwei_prep':
        plan.append(('enter_tactics_from_prep', tuple(PAIWEI_LAYOUT['prep_formation_xy']), 2.0))
    plan.append(('expand_bottom_toolbar', tuple(ARENA_LAYOUT['tactics_top_tab_xy']), 1.0))
    plan.append(('open_import_modal', tuple(ARENA_LAYOUT['tactics_import_xy']), 1.2))
    input_step = ('input_formation_code', tuple(ARENA_LAYOUT['import_field_xy']), 1.2)
    submit_step = ('import_submit_fallback', tuple(ARENA_LAYOUT['import_submit_xy']), 1.2) if submit_fallback else None
    confirm_step = ('confirm_import_preview', tuple(ARENA_LAYOUT['import_preview_confirm_xy']), 1.5)
    want_close = bool(close_after) if entry == 'tactics_page' else True
    close_step = ('close_tactics_page', tuple(ARENA_LAYOUT['tactics_close_xy']), 1.5) if want_close else None

    if guard is not None:
        try:
            guard.check_operation('import_formation')
        except GuardBlockedError as exc:
            result.update({'ok': False, 'error_code': 'guard_blocked',
                           'error': str(exc),
                           'guard_reason': getattr(exc, 'reason_code', None)})
            return _finish()
    ok_code, code_err = _valid_formation_code(formation_code)
    if not ok_code:
        result.update({'error_code': 'invalid_formation_code', 'error': code_err})
        return _finish()

    if check_backpack:
        checker = backpack_check_fn
        if not callable(checker):
            try:
                from aoqi_maa.solver_bridge import check_code_in_backpack
                checker = check_code_in_backpack
            except Exception:
                checker = None
        if callable(checker):
            try:
                verdict = checker(formation_code, roster_path) if roster_path is not None else checker(formation_code)
            except TypeError:
                verdict = checker(formation_code)
            except Exception as exc:
                verdict = {'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)}
            result['backpack_check'] = verdict
            pets = verdict.get('pets') or [] if isinstance(verdict, dict) else []
            not_ready = [p for p in pets if isinstance(p, dict) and p.get('status') in ('仓库', '未拥有')]
            summary = verdict.get('summary') or {} if isinstance(verdict, dict) else {}
            if not not_ready and isinstance(summary, dict):
                if int(summary.get('仓库', 0) or 0) + int(summary.get('未拥有', 0) or 0) > 0:
                    not_ready = [{'status': '仓库/未拥有', 'base_race_id': b} for b in (verdict.get('missing_in_backpack') or [])]
            if not_ready:
                def _label(p):
                    race = p.get('base_race_id') or p.get('race_id')
                    name = p.get('name')
                    status = p.get('status')
                    return ('%s(%s)%s' % (name, race, status)) if name else ('%s%s' % (race, status))
                result.update({
                    'error_code': 'pets_not_in_backpack',
                    'error': '攻阵代码含不在背包的精灵，已拒绝导入残阵：' + '、'.join(_label(p) for p in not_ready),
                    'missing_pets': [{'race_id': p.get('race_id'), 'base_race_id': p.get('base_race_id'),
                                      'name': p.get('name'), 'status': p.get('status')} for p in not_ready],
                })
                return _finish()

    click = getattr(controller, 'click', None) if controller is not None else None
    importer = getattr(controller, 'input_formation_code', None) if controller is not None else None
    if not callable(click):
        result.update({'error_code': 'controller_unavailable',
                       'error': '控制器未提供 click()（纯后台点击入口），拒绝盲点'})
        return _finish()
    if not callable(importer):
        result.update({'error_code': 'controller_unavailable',
                       'error': '控制器未提供 input_formation_code()（WM_CHAR 输码入口），拒绝处理'})
        return _finish()

    def _guard_abort(step_name):
        if guard is None:
            return None
        try:
            guard.check_operation('import_formation')
        except GuardBlockedError as exc:
            result.update({'ok': False, 'error_code': 'guard_blocked',
                           'failed_step': step_name,
                           'error': '导码第 %s 步前护栏拦截（急停/熔断/暂停），已中止：%s' % (step_name, exc),
                           'guard_reason': getattr(exc, 'reason_code', None)})
            return _finish()
        return None

    def _do_click(name, xy, wait):
        aborted = _guard_abort(name)
        if aborted is not None:
            result['_aborted'] = True
            return False
        try:
            clicked = bool(click(xy[0], xy[1]))
        except Exception as exc:
            result['steps'].append({'name': name, 'xy': list(xy), 'ok': False,
                                    'error': '%s: %s' % (type(exc).__name__, exc)})
            return False
        result['steps'].append({'name': name, 'xy': list(xy), 'ok': clicked})
        if clicked:
            sleep(wait)
        return clicked

    for name, xy, wait in plan:
        if not _do_click(name, xy, wait):
            if result.get('_aborted'):
                result.pop('_aborted', None)
                return result
            result.update({'error_code': 'step_click_failed', 'failed_step': name,
                           'error': '导码步骤 %s 点击失败（xy=%s），已中止后续步骤' % (name, list(xy))})
            return _finish()

    aborted = _guard_abort('input_formation_code')
    if aborted is not None:
        return aborted
    try:
        typed = bool(importer(input_step[1], formation_code))
    except Exception as exc:
        result['steps'].append({'name': input_step[0], 'xy': list(input_step[1]), 'ok': False,
                                'error': '%s: %s' % (type(exc).__name__, exc)})
        result.update({'error_code': 'import_failed', 'failed_step': input_step[0],
                       'error': '纯后台输码失败'})
        return _finish()
    result['steps'].append({'name': input_step[0], 'xy': list(input_step[1]), 'ok': typed})
    if not typed:
        result.update({'error_code': 'import_failed', 'failed_step': input_step[0],
                       'error': '纯后台输码未成功（控制器返回失败），已中止'})
        return _finish()
    result['import_verified'] = True
    sleep(input_step[2])

    if submit_step is not None:
        _do_click(submit_step[0], submit_step[1], submit_step[2])
        if result.get('_aborted'):
            result.pop('_aborted', None)
            result['ok'] = False
            return _finish()
    if not _do_click(confirm_step[0], confirm_step[1], confirm_step[2]):
        if result.get('_aborted'):
            result.pop('_aborted', None)
            result['ok'] = False
            return _finish()
        result.update({'error_code': 'step_click_failed', 'failed_step': confirm_step[0],
                       'error': '「确定导入」点击失败，已中止'})
        return _finish()
    if close_step is not None:
        if not _do_click(close_step[0], close_step[1], close_step[2]):
            if result.get('_aborted'):
                result.pop('_aborted', None)
                result['ok'] = False
                return _finish()
            result.update({'error_code': 'step_click_failed', 'failed_step': close_step[0],
                           'error': '关闭战术页点击失败，已中止（阵已导入、页面未回）'})
            return _finish()
    result['ok'] = True

    if verify_preflight and entry in (_NEED_VS_VERIFY + _NEED_PREP_VERIFY):
        frame = None
        if callable(grab_fn):
            try:
                frame = grab_fn()
            except Exception:
                frame = None
        if frame is None and controller is not None:
            screencap = getattr(controller, 'screencap', None)
            if callable(screencap):
                try:
                    frame = screencap()
                except Exception:
                    frame = None
        if entry in _NEED_PREP_VERIFY:
            from aoqi_maa.paiwei_flow import inspect_paiwei_prep_preflight
            verdict = inspect_paiwei_prep_preflight(frame) if frame is not None else {
                'ok': False, 'error_code': 'preflight_sanity_failed',
                'reasons': ['排位准备页无帧可判：控制器未连接或截屏失败，保守拦截']}
        else:
            from aoqi_maa.arena_flow import inspect_vs_preflight
            verdict = inspect_vs_preflight(frame) if frame is not None else {
                'ok': False, 'error_code': 'preflight_sanity_failed',
                'reasons': ['VS 页无帧可判：控制器未连接或截屏失败，保守拦截']}
        result['preflight'] = verdict
        result['preflight_ok'] = bool(verdict.get('ok'))
        if not verdict.get('ok'):
            result['ok'] = False
            result['error_code'] = 'preflight_sanity_failed'
            result['preflight_reasons'] = list(verdict.get('reasons') or [])
            result['error'] = '导入后视觉战前门禁未通过（阵已导入，拦截开战）：' + '；'.join(result['preflight_reasons'])
    return _finish()


__all__ = ['ENTRIES', 'import_formation_via_tactics']

