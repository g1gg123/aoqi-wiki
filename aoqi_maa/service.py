# -*- coding: utf-8 -*-
"""统一服务层 AoqiMaaService：MCP Server 与 CLI 共用，零重复逻辑。

组装 AirDriver + AirCustomController + SafetyGuard + LiveSession + ArenaFlow
+ solver_bridge + audit。权限档位只在服务构造时由人类 CLI 参数指定，
对外只允许收紧（emergency_stop），绝不提供任何提权/解除暂停的入口。
"""
import os
import time

from aoqi_maa.audit import audit_last_battle as _audit_last_battle
from aoqi_maa.guard import GuardBlockedError, PermissionMode, SafetyGuard
from aoqi_maa.precompute import FallbackLineupStore, precompute_counter_cache
from aoqi_maa.solver_bridge import CounterCache, LiveSession, solve_counter, solve_paiwei_timed


def _guard_state_text(guard):
    if guard is None:
        return None
    st = getattr(guard, 'state', None)
    return getattr(st, 'value', None) or str(st)


class AoqiMaaService(object):
    """规格书 §6.1 的 7 个核心方法 + emergency_stop（只允许收紧）。"""

    def __init__(self, driver=None, controller=None, live_session=None,
                 guard=None, arena_flow=None, counter_cache=None,
                 mode='semi_auto', max_battles=5, max_losses=2,
                 stop_file=None, roster_path=None, snapshots_dir=None,
                 start_live=True, connect_driver=True, solver_fn=None):
        self._solver_fn = solver_fn
        self.roster_path = roster_path
        # 护栏：档位只认构造参数（人类启动服务时指定），硬上限在 guard 构造期校验。
        self.guard = guard if guard is not None else SafetyGuard(
            mode=PermissionMode(mode), max_battles_per_run=int(max_battles),
            max_consecutive_losses=int(max_losses),
            stop_file=stop_file) if stop_file is not None else SafetyGuard(
            mode=PermissionMode(mode), max_battles_per_run=int(max_battles),
            max_consecutive_losses=int(max_losses))
        self.mode = self.guard.mode.value if hasattr(self.guard.mode, 'value') else str(self.guard.mode)
        # 驱动与控制器（可注入假件供单测）。
        if controller is not None:
            self.controller = controller
            self.driver = getattr(controller, 'driver', driver)
        else:
            if driver is None:
                from aoqi_maa.air_driver import AirDriver
                driver = AirDriver()
            self.driver = driver
            from aoqi_maa.controller import AirCustomController
            self.controller = AirCustomController(driver=driver, guard=self.guard)
        self._driver_error = None
        # controller 注入时 driver 局部变量仍为 None（真实驱动在 controller.driver 上），按 self.driver 判定。
        _bind_driver = self.driver if driver is None else driver
        if connect_driver and _bind_driver is not None:
            try:
                _bind_driver.bind()
            except Exception as exc:
                self._driver_error = '%s: %s' % (type(exc).__name__, exc)
        # 实时监听（可注入假 watcher 的 LiveSession）。
        if live_session is not None:
            self.live = live_session
        else:
            self.live = LiveSession(roster_path=roster_path, snapshots_dir=snapshots_dir)
        self._live_started = False
        if start_live:
            try:
                self.live.start()
                self._live_started = True
            except Exception:
                self._live_started = False
        # 记下构造意图：start_live=True 时即使启动时拉起失败，窗口出现后 _ensure_runtime_ready 也会重试。
        self._want_live = bool(start_live)
        self.counter_cache = counter_cache if counter_cache is not None else CounterCache()
        self.fallback_store = FallbackLineupStore(counter_cache=self.counter_cache)
        if arena_flow is not None:
            self.arena = arena_flow
        else:
            from aoqi_maa.arena_flow import ArenaFlow
            self.arena = ArenaFlow(controller=self.controller, live_session=self.live, guard=self.guard)
        from aoqi_maa.paiwei_flow import PaiweiFlow
        self.paiwei = PaiweiFlow(controller=self.controller, live_session=self.live,
                                 guard=self.guard, counter_cache=self.counter_cache,
                                 fallback_store=self.fallback_store, solver_fn=self._solver_fn)

    # ---------------------------------------------------------------- 状态
    def session_status(self):
        """体检：窗口/监听/背包/护栏（规格书 §6.1 aoqi_session_status）。"""
        self._ensure_runtime_ready()
        window_found = False
        minimized = False
        backend = None
        try:
            top = self.driver.find_top_window() if self.driver is not None else None
            window_found = top is not None
            if top is not None and self.driver is not None:
                minimized = bool(self.driver.backend.is_minimized(top))
                backend = getattr(self.driver, 'last_backend_used', None)
        except Exception:
            window_found = False
        live_status = {}
        try:
            live_status = self.live.status() if self.live is not None else {}
        except Exception as exc:
            live_status = {"error": "%s: %s" % (type(exc).__name__, exc)}
        return {
            "window_found": window_found,
            "minimized": minimized,
            "occluded": None,
            "screencap_backend": backend,
            "driver_error": self._driver_error,
            "live_watcher_running": bool(live_status.get("live_watcher_running")),
            "live_phase": live_status.get("phase"),
            "live_pid": live_status.get("pid"),
            "live_error": live_status.get("error"),
            "snapshot_count": live_status.get("snapshot_count"),
            "roster_synced_at": (live_status.get("roster") or {}).get("generated_at"),
            "roster": live_status.get("roster"),
            "mode": self.mode,
            "guard_state": _guard_state_text(self.guard),
            "guard": {
                "battles_done": getattr(self.guard, "battles_done", None),
                "max_battles_per_run": getattr(self.guard, "max_battles_per_run", None),
                "consecutive_losses": getattr(self.guard, "consecutive_losses", None),
                "max_consecutive_losses": getattr(self.guard, "max_consecutive_losses", None),
                "consecutive_ui_errors": getattr(self.guard, "consecutive_ui_errors", None),
                "trip_reason": getattr(self.guard, "trip_reason", None),
                "last_blacklist_hit": getattr(self.guard, "last_blacklist_hit", None),
            } if self.guard is not None else None,
        }

    def _ensure_runtime_ready(self):
        """长驻 MCP 进程后开游戏自愈（幂等）：有可见窗口且未最小化就 ensure_bound 并清旧报错；
        构造时要起监听（_want_live）而当前未运行时自动拉起。窗口没出现/仍最小化时只尝试拉起监听、
        不清 driver_error（错误信息对用户仍有诊断价值）。"""
        try:
            if self.driver is not None:
                top = self.driver.find_top_window()
                if top is not None:
                    minimized = False
                    try:
                        minimized = bool(self.driver.backend.is_minimized(top))
                    except Exception:
                        minimized = False
                    if not minimized:
                        ensure = getattr(self.driver, 'ensure_bound', None)
                        if callable(ensure):
                            ensure()
                        self._driver_error = None
        except Exception:
            pass
        try:
            if getattr(self, '_want_live', False) and self.live is not None:
                running = False
                status_fn = getattr(self.live, 'status', None)
                if callable(status_fn):
                    try:
                        running = bool((status_fn() or {}).get('live_watcher_running'))
                    except Exception:
                        running = False
                if not running:
                    start_fn = getattr(self.live, 'start', None)
                    if callable(start_fn):
                        start_fn()
                        self._live_started = True
        except Exception:
            pass

    def get_screen_state(self, save_screenshot=False):
        """感知当前界面（规格书 §6.1 aoqi_get_screen_state）：只截一次帧，先判竞技场，
        若为 popup_unknown 且未最小化/未命中护栏，再用同一帧判排位（paiwei_*/result 合并返回）。
        例外：排位主页/准备帧竞技场粗判会误落 arena_home（顶部页签均值在该两帧上同样 >=100），
        故竞技场已命中非未知页时仍须问一次排位模板——排位强命中才覆盖，无命中保留竞技场结果。"""
        # 只截一次帧：经 controller 截帧喂给两边。若截不到帧，退回 arena 自行截屏（兼容无控制器假件）。
        frame = None
        if self.controller is not None:
            grab = getattr(self.controller, 'screencap', None)
            if callable(grab):
                try:
                    frame = grab()
                except Exception:
                    frame = None
        if frame is None:
            state = self.arena.detect_screen_state(save_screenshot=bool(save_screenshot))
            return state
        state = self.arena.detect_screen_state(frame=frame, save_screenshot=bool(save_screenshot))
        if not isinstance(state, dict):
            return state
        # 最小化/护栏命中/无帧三类结果直接返回，不再问排位（排位侧对同帧也只会给同类保守结果）。
        if state.get('minimized') or state.get('blocked_by_guard'):
            return state
        if state.get('notes') and '无帧可识别' in str(state.get('notes') or ''):
            return state
        paiwei = getattr(self, 'paiwei', None)
        if paiwei is not None:
            try:
                pstate = paiwei.detect_screen_state(frame=frame)
            except Exception:
                pstate = None
            if isinstance(pstate, dict) and pstate.get('page') in ('paiwei_home', 'paiwei_matching', 'paiwei_prep', 'result'):
                merged = dict(state)
                merged.update(pstate)
                # 截图落盘由 arena 侧在本次调用内统一负责（带 screenshot_path）；排位侧无该字段时保留 arena 的。
                if not merged.get('screenshot_path'):
                    merged['screenshot_path'] = state.get('screenshot_path')
                merged['source'] = 'paiwei_flow'
                return merged
        return state

    def scan_opponents(self, mode='arena', max_targets=5, slots=None):
        """扫守阵：arena 走 ArenaFlow；paiwei 走 PaiweiFlow 只读传说榜。"""
        self._ensure_runtime_ready()
        m = str(mode or 'arena').strip().lower()
        if m in ('paiwei', 'ranked', 'rank'):
            flow = getattr(self, 'paiwei', None)
            if flow is None:
                from aoqi_maa.paiwei_flow import PaiweiFlow
                flow = PaiweiFlow(controller=self.controller, live_session=self.live,
                                  guard=self.guard, counter_cache=self.counter_cache,
                                  fallback_store=getattr(self, 'fallback_store', None),
                                  solver_fn=self._solver_fn)
                self.paiwei = flow
            return flow.scan_rank_defends(max_targets=max_targets)
        return self.arena.scan_opponents(mode=mode, max_targets=max_targets, slots=slots)

    def solve_counter(self, snapshot_key, mode='arena', arena_submode='legend', budget='fast',
                      top_k=3, deadline_sec=None):
        """算破阵：内存快照优先，落盘兜底；paiwei+instant（或带 deadline）走 L1/L2/L3。"""
        snap = None
        if self.live is not None:
            try:
                snap = self.live.get_snapshot(snapshot_key)
            except Exception:
                snap = None
        if snap is None:
            from aoqi_maa.solver_bridge import load_snapshot_from_disk
            snap = load_snapshot_from_disk(snapshot_key)
        if snap is None:
            return {"ok": False, "error_code": "snapshot_not_found",
                    "error": "找不到 snapshot_key=%r 对应的守阵快照（内存与落盘都没有）" % snapshot_key,
                    "snapshot_key": snapshot_key, "candidates": [], "risk_flags": [],
                    "disclaimer": "模拟参考（Wilson 95% 区间 + 相对排序），不承诺真实胜率"}
        _m = str(mode or '').strip().lower()
        if _m in ('paiwei', 'ranked', 'rank') and (str(budget or '').strip().lower() == 'instant' or deadline_sec is not None):
            return solve_paiwei_timed(snap, deadline_sec=float(deadline_sec) if deadline_sec is not None else 12.0,
                                      top_k=top_k, counter_cache=self.counter_cache,
                                      fallback_store=getattr(self, 'fallback_store', None),
                                      solver_fn=self._solver_fn, roster_path=self.roster_path)
        return solve_counter(snap, mode=mode, arena_submode=arena_submode, budget=budget,
                             top_k=top_k, counter_cache=self.counter_cache,
                             roster_path=self.roster_path, solver_fn=self._solver_fn)

    def precompute_cache(self, task='paiwei', max_opponents=5, budget='instant', top_k=3):
        """局间离线预热克制缓存（纯离线计算，不占局内读秒；供 dsh 在排位局间调用）。"""
        return precompute_counter_cache(task=task, max_opponents=max_opponents,
                                        budget=budget, top_k=top_k,
                                        counter_cache=self.counter_cache,
                                        roster_path=self.roster_path,
                                        solver_fn=self._solver_fn)

    def apply_and_fight(self, slot_idx, formation_code, wait_result=True):
        """布阵并开战（规格书 §6.1 aoqi_apply_and_fight）：三档护栏串行拦截。"""
        return self.arena.apply_and_fight(slot_idx, formation_code, wait_result=wait_result)

    def import_formation(self, formation_code, entry='arena_vs', slot_idx=None,
                         check_backpack=True):
        """任意合法 AQ...LEGEND 纯后台 6 步导码导入阵容并验阵（规格书 §3.1）。"""
        from aoqi_maa.tactics_import import import_formation_via_tactics
        return import_formation_via_tactics(
            self.controller, self.guard, formation_code,
            entry=entry, slot_idx=slot_idx,
            check_backpack=bool(check_backpack), roster_path=self.roster_path)

    def paiwei_match_and_prepare(self, deadline_sec=90.0, match_wait_sec=45.0,
                                 top_k=3, wait_result=True):
        """排位一条龙：匹配 -> 抓 16_6_11 -> 限时求解 -> 导码进阵容 -> 验阵
        -> semi_auto 停准备页 / full_auto 点准备并三段结算回主页（规格书 §3.1）。"""
        self._ensure_runtime_ready()
        flow = getattr(self, 'paiwei', None)
        if flow is None:
            from aoqi_maa.paiwei_flow import PaiweiFlow
            flow = PaiweiFlow(controller=self.controller, live_session=self.live,
                              guard=self.guard, counter_cache=self.counter_cache,
                              fallback_store=getattr(self, 'fallback_store', None),
                              solver_fn=self._solver_fn)
            self.paiwei = flow
        return flow.match_and_prepare(
            deadline_sec=deadline_sec, match_wait_sec=match_wait_sec,
            top_k=top_k, wait_result=bool(wait_result), roster_path=self.roster_path)

    def recover_or_navigate(self, action):
        """确定性跳转/清弹窗（规格书 §6.1 aoqi_recover_or_navigate）。"""
        return self.arena.recover_or_navigate(action)

    def audit_last_battle(self, battle_capture_id=None, expected_win_rate=None, actual_outcome=None):
        """战后审计（规格书 §6.1 aoqi_audit_last_battle）。"""
        return _audit_last_battle(battle_capture_id=battle_capture_id,
                                  expected_win_rate=expected_win_rate,
                                  actual_outcome=actual_outcome)

    def emergency_stop(self, reason='agent_requested'):
        """只允许收紧的急停：内存停止 + 尽力写哨兵文件（不回滚、不提权）。"""
        wrote = None
        try:
            if self.guard is not None:
                self.guard.stop()
        except Exception:
            pass
        stop_file = getattr(self.guard, 'stop_file', None) if self.guard is not None else None
        if stop_file:
            try:
                directory = os.path.dirname(os.path.abspath(stop_file))
                if directory:
                    os.makedirs(directory, exist_ok=True)
                with open(stop_file, "w", encoding="utf-8") as stream:
                    stream.write("emergency_stop reason=%s at=%s\n" % (reason, time.strftime("%Y-%m-%dT%H:%M:%S")))
                wrote = os.path.abspath(stop_file)
            except Exception:
                wrote = None
        return {"ok": True, "stopped": True, "reason": reason,
                "guard_state": _guard_state_text(self.guard),
                "stop_file": wrote,
                "note": "急停已生效（内存标志 + 哨兵文件）；重启服务或人工删除哨兵后才能恢复，Agent 无法自行解除"}

    def close(self):
        """收尾：停监听（幂等）。"""
        try:
            if self.live is not None:
                self.live.stop()
        except Exception:
            pass


__all__ = ['AoqiMaaService']
