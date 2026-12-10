# -*- coding: utf-8 -*-
"""面向 dsh 的标准 stdio MCP Server（mcp 2.3.0 实测 API：MCPServer）。

实测（D:\aoqi-envs\maa-agent\Scripts\python.exe，mcp 2.3.0）：
- from mcp.server.mcpserver import MCPServer（旧名 FastMCP 在 2.x 已更名）；
- @server.tool(name=...) 注册工具，server.list_tools()/call_tool() 可离线校验；
- server.run(transport='stdio') 阻塞跑 stdio 服务。

注册 11 个工具：规格书 §6.1 的 7 个原语 + aoqi_emergency_stop（只允许收紧）+ aoqi_precompute_cache（纯只读/离线）
+ aoqi_import_formation / aoqi_paiwei_match_and_prepare（纯后台导码一条龙）。
严禁暴露任何提权工具：mode 只能由人类启动服务时经 --mode 指定，
MCP 面上没有改档、没有 resume、没有解除消费暂停的入口。
启动参数：--mode observe|semi_auto|full_auto（默认 semi_auto）、
--max-battles（默认 5，硬上限 20）、--max-losses（默认 2）。
所有工具返回纯 JSON dict；异常一律转结构化错误字段，不打崩 stdio 进程。
"""
import argparse
import json
import sys
import traceback
from typing import Any, List, Optional

from aoqi_maa.guard import MAX_BATTLES_PER_RUN_HARD_CAP, PermissionMode

# 工具名清单（与服务层方法一一对应；单测锁定此表，防误增提权工具）。
TOOL_NAMES = (
    "aoqi_session_status",
    "aoqi_get_screen_state",
    "aoqi_scan_opponents",
    "aoqi_solve_counter",
    "aoqi_apply_and_fight",
    "aoqi_recover_or_navigate",
    "aoqi_audit_last_battle",
    "aoqi_emergency_stop",
    "aoqi_precompute_cache",
    "aoqi_import_formation",
    "aoqi_paiwei_match_and_prepare",
)


def _safe(fn):
    '把工具异常转成结构化错误 dict（绝不抛穿 stdio）。'
    try:
        out = fn()
        return out if isinstance(out, dict) else {"ok": True, "result": out}
    except Exception as exc:
        return {"ok": False, "error_code": "tool_error",
                "error": "%s: %s" % (type(exc).__name__, exc),
                "traceback": traceback.format_exc(limit=3)}


def build_server(service=None, mode='semi_auto', max_battles=5, max_losses=2,
                 start_live=True, connect_driver=True):
    """构造 MCPServer 并注册 11 个工具；service 可注入（单测假服务）。"""
    from mcp.server.mcpserver import MCPServer

    if service is None:
        from aoqi_maa.service import AoqiMaaService
        service = AoqiMaaService(mode=mode, max_battles=max_battles,
                                 max_losses=max_losses, start_live=start_live,
                                 connect_driver=connect_driver)
    server = MCPServer('aoqi-maa-agent',
                       instructions=('Air奥奇纯后台 Agent 网关（0 消耗扫守阵优先）。'
                                     '竞技场标准链：aoqi_scan_opponents 扫守阵 -> aoqi_solve_counter 算破阵 -> '
                                     'aoqi_apply_and_fight 一键导码开战（或单步 aoqi_import_formation 只导码验阵）。'
                                     '排位赛标准链：局间 aoqi_precompute_cache 预热缓存，开打调 '
                                     'aoqi_paiwei_match_and_prepare 一键匹配+抓 16_6_11+求解+自动导入攻阵到阵容。'))

    @server.tool(name='aoqi_session_status')
    def aoqi_session_status() -> dict:
        '体检与全局状态：窗口/监听/背包/护栏三档与熔断。'
        return _safe(lambda: service.session_status())

    @server.tool(name='aoqi_get_screen_state')
    def aoqi_get_screen_state(save_screenshot: bool = False) -> dict:
        '感知当前界面（arena_home/arena_defend_modal/...），可另存截图。'
        return _safe(lambda: service.get_screen_state(save_screenshot=bool(save_screenshot)))

    @server.tool(name='aoqi_scan_opponents')
    def aoqi_scan_opponents(mode: str = 'arena', max_targets: int = 5, slots: Optional[List[int]] = None) -> dict:
        '扫当前可打目标：只点查看与关闭（0 消耗），返回守阵摘要与快照 key。slots=[2] 只扫中间一名。'
        return _safe(lambda: service.scan_opponents(mode=mode, max_targets=max_targets, slots=slots))

    @server.tool(name='aoqi_solve_counter')
    def aoqi_solve_counter(snapshot_key: str, mode: str = 'arena', arena_submode: str = 'legend', budget: str = 'fast', top_k: int = 3, deadline_sec: Optional[float] = None) -> dict:
        '调用求解器算破阵：排位 instant/deadline 走 L1/L2/L3 限时退避并返回 tier。'
        return _safe(lambda: service.solve_counter(snapshot_key, mode=mode, arena_submode=arena_submode, budget=budget, top_k=top_k, deadline_sec=deadline_sec))

    @server.tool(name='aoqi_apply_and_fight')
    def aoqi_apply_and_fight(slot_idx: int, formation_code: str, wait_result: bool = True) -> dict:
        '布阵导入并开战：先过 import_formation 护栏；semi_auto 在开战前停人工确认。'
        return _safe(lambda: service.apply_and_fight(slot_idx, formation_code, wait_result=bool(wait_result)))

    @server.tool(name='aoqi_recover_or_navigate')
    def aoqi_recover_or_navigate(action: str) -> dict:
        '确定性跳转/清弹窗（白名单动作）；命中消费黑名单绝不点击。'
        return _safe(lambda: service.recover_or_navigate(action))

    @server.tool(name='aoqi_audit_last_battle')
    def aoqi_audit_last_battle(battle_capture_id: Optional[str] = None, expected_win_rate: Optional[float] = None, actual_outcome: Optional[str] = None) -> dict:
        '战后审计：无战报如实降级；高预测翻车自动归档。'
        return _safe(lambda: service.audit_last_battle(battle_capture_id=battle_capture_id, expected_win_rate=expected_win_rate, actual_outcome=actual_outcome))

    @server.tool(name='aoqi_emergency_stop')
    def aoqi_emergency_stop(reason: str = 'agent_requested') -> dict:
        '急停（只允许收紧）：停一切写入；无法经 MCP 解除（防自我提权）。'
        return _safe(lambda: service.emergency_stop(reason=reason))

    @server.tool(name='aoqi_precompute_cache')
    def aoqi_precompute_cache(task: str = 'paiwei', max_opponents: int = 5, budget: str = 'instant') -> dict:
        '局间离线预热排位克制缓存（纯离线计算，不碰窗口、不占局内读秒）。'
        return _safe(lambda: service.precompute_cache(task=task, max_opponents=max_opponents, budget=budget))

    @server.tool(name='aoqi_import_formation')
    def aoqi_import_formation(formation_code: str, entry: str = 'arena_vs', slot_idx: Optional[int] = None, check_backpack: bool = True) -> dict:
        '纯后台 6 步导码把 AQ...LEGEND 导入阵容并验阵（entry=arena_home/arena_vs/paiwei_prep/tactics_page）。'
        return _safe(lambda: service.import_formation(formation_code, entry=entry, slot_idx=slot_idx, check_backpack=bool(check_backpack)))

    @server.tool(name='aoqi_paiwei_match_and_prepare')
    def aoqi_paiwei_match_and_prepare(deadline_sec: float = 90.0, match_wait_sec: float = 45.0, top_k: int = 3, wait_result: bool = True) -> dict:
        '排位一条龙：点匹配->抓 16_6_11->实时求解->6步导码进阵容->验阵->semi_auto停准备页/full_auto开打结算回主页。'
        return _safe(lambda: service.paiwei_match_and_prepare(deadline_sec=float(deadline_sec), match_wait_sec=float(match_wait_sec), top_k=int(top_k), wait_result=bool(wait_result)))

    return server


def parse_args(argv=None):
    parser = argparse.ArgumentParser(prog='aoqi_mcp_server', description='Air奥奇 Maa Agent MCP 网关（stdio）')
    parser.add_argument('--mode', default='semi_auto', choices=['observe', 'semi_auto', 'full_auto'],
                        help='权限档位（仅人类启动时可指定，MCP 面上不可改档）')
    parser.add_argument('--max-battles', type=int, default=5, help='单次运行场次上限（默认 5，硬上限 20）')
    parser.add_argument('--max-losses', type=int, default=2, help='连败熔断阈值（默认 2）')
    parser.add_argument('--no-live', action='store_true', help='不启动实时内存监听')
    parser.add_argument('--no-connect', action='store_true', help='不绑定 Air 窗口（离线调试用）')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    if args.max_battles < 1 or args.max_battles > MAX_BATTLES_PER_RUN_HARD_CAP:
        sys.stderr.write("错误：--max-battles 须在 1..%d（收到 %r）\n" % (MAX_BATTLES_PER_RUN_HARD_CAP, args.max_battles))
        return 2
    server = build_server(mode=args.mode, max_battles=args.max_battles,
                          max_losses=args.max_losses,
                          start_live=not args.no_live, connect_driver=not args.no_connect)
    server.run(transport='stdio')
    return 0


if __name__ == '__main__':
    sys.exit(main())
