# -*- coding: utf-8 -*-
"""等价 JSON CLI：python -m aoqi_maa.cli <子命令> [--mode ...] [--json ...]

子命令：status / screen-state / scan-opponents / solve-counter / apply-fight /
import-formation / paiwei-match / recover / audit / precompute / serve-mcp。与 MCP Server 共用 AoqiMaaService，零重复逻辑。
权限档位（--mode）只由人类运行 CLI 时指定；CLI 每次进程独立，扫守阵落盘的快照
可被后续 solve-counter 进程直接按 --snapshot-key 读盘求解。
"""
import argparse
import json
import sys
import traceback

from aoqi_maa.guard import MAX_BATTLES_PER_RUN_HARD_CAP


def _emit(payload, as_json, ok):
    '统一输出：--json 时纯 JSON 一行（ensure_ascii=False），否则缩进 JSON。'
    if as_json:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return 0 if ok else 1


def _service_error(payload):
    '服务层结构化失败是否算进程失败：未知 ok 的按成功透出明细，ok=False 算失败。'
    return not (isinstance(payload, dict) and payload.get('ok') is False)


def _build_service(args, start_live=True):
    from aoqi_maa.service import AoqiMaaService
    return AoqiMaaService(mode=getattr(args, 'mode', 'semi_auto'),
                           max_battles=getattr(args, 'max_battles', 5),
                           max_losses=getattr(args, 'max_losses', 2),
                           start_live=start_live,
                           connect_driver=not getattr(args, 'no_connect', False),
                           roster_path=getattr(args, 'roster', None),
                           snapshots_dir=getattr(args, 'snapshots_dir', None))


def build_parser():
    parser = argparse.ArgumentParser(prog='aoqi_maa.cli', description='Air奥奇 Maa Agent CLI（JSON）')
    parser.add_argument('--mode', default='semi_auto', choices=['observe', 'semi_auto', 'full_auto'],
                        help='权限档位（仅人类启动时可指定，默认 semi_auto）')
    parser.add_argument('--max-battles', type=int, default=5, help='场次上限（默认 5，硬上限 20）')
    parser.add_argument('--max-losses', type=int, default=2, help='连败熔断阈值（默认 2）')
    parser.add_argument('--roster', default=None, help='背包 roster.json 路径（默认 output/roster.json）')
    parser.add_argument('--snapshots-dir', default=None, help='落盘快照目录（默认 output/maa_agent/snapshots）')
    parser.add_argument('--no-connect', action='store_true', help='不绑定 Air 窗口（离线调试用）')
    parser.add_argument('--no-live', action='store_true', help='不启动实时内存监听（离线调试用）')
    parser.add_argument('--json', action='store_true', help='纯 JSON 单行输出（也可在子命令后传）')
    parser.add_argument('--game-mode', default='arena', choices=['arena', 'paiwei'],
                        help='玩法（与权限 --mode 区分：arena=竞技场，paiwei=排位赛）')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('status', help='体检与全局状态')
    p_screen = sub.add_parser('screen-state', help='感知当前界面')
    p_screen.add_argument('--save-screenshot', action='store_true', help='另存截图并返回路径')
    p_scan = sub.add_parser('scan-opponents', help='0 消耗扫守阵（只点查看与关闭）')
    p_scan.add_argument('--arena-submode', default='legend', choices=['classic', 'legend'], help='竞技场子模式')
    p_scan.add_argument('--game-mode', default='arena', choices=['arena', 'paiwei'], help='玩法（子命令后也可传，避免放错位置报错）')
    p_scan.add_argument('--max-targets', type=int, default=5, help='最多扫描几名（默认 5）')
    p_scan.add_argument('--slots', default=None, help='只扫指定槽位，逗号分隔如 2 或 0,2,4')
    p_solve = sub.add_parser('solve-counter', help='按 snapshot_key 算破阵')
    p_solve.add_argument('--snapshot-key', required=True, help='守阵快照 key（扫守阵的返回或落盘文件名）')
    p_solve.add_argument('--arena-submode', default='legend', choices=['classic', 'legend'], help='竞技场子模式')
    p_solve.add_argument('--game-mode', default='arena', choices=['arena', 'paiwei'], help='玩法（子命令后也可传）')
    p_solve.add_argument('--deadline-sec', type=float, default=None, help='排位限时秒数（带此参走 L1/L2/L3）')
    p_solve.add_argument('--budget', default='fast', choices=['instant', 'fast', 'standard'], help='预算档位')
    p_solve.add_argument('--top-k', type=int, default=3, help='候选数（默认 3）')
    p_fight = sub.add_parser('apply-fight', help='布阵导入并开战')
    p_fight.add_argument('--slot-idx', type=int, required=True, help='对手槽位序号 0..4')
    p_fight.add_argument('--formation-code', required=True, help='AQ...LEGEND 阵型代码')
    p_fight.add_argument('--no-wait', action='store_true', help='不开战后等待结算')
    p_imp = sub.add_parser('import-formation', help='纯后台 6 步导码把阵型代码导入阵容并验阵')
    p_imp.add_argument('--formation-code', required=True, help='AQ...LEGEND 阵型代码')
    p_imp.add_argument('--entry', default='arena_vs', choices=['arena_home', 'arena_vs', 'paiwei_prep', 'tactics_page'], help='导码入口（默认 arena_vs）')
    p_imp.add_argument('--slot-idx', type=int, default=None, help='arena_home 入口的对手槽位 0..4')
    p_imp.add_argument('--no-check-backpack', action='store_true', help='不做背包精灵归属前置核对')
    p_pai = sub.add_parser('paiwei-match', help='排位一条龙：匹配->抓对手->求解->导码进阵容->验阵->按档位开打/停准备页')
    p_pai.add_argument('--deadline-sec', type=float, default=90.0, help='排位总预算秒数（默认 90）')
    p_pai.add_argument('--match-wait-sec', type=float, default=45.0, help='等待匹配秒数（默认 45）')
    p_pai.add_argument('--top-k', type=int, default=3, help='候选数（默认 3）')
    p_pai.add_argument('--no-wait', action='store_true', help='不开战后等待结算三段关闭')
    p_rec = sub.add_parser('recover', help='确定性恢复/跳转')
    p_rec.add_argument('--action', required=True,
                       help='refresh_opponents / close_popup / return_mode_home / switch_classic / switch_legend')
    p_audit = sub.add_parser('audit', help='战后审计')
    p_audit.add_argument('--battle-capture-id', default=None, help='战报路径或采集标识')
    p_audit.add_argument('--expected-win-rate', type=float, default=None, help='求解时预测胜率')
    p_audit.add_argument('--actual-outcome', default=None, help='win / lose')
    p_pre = sub.add_parser('precompute', help='局间离线预热克制缓存（纯离线，不碰窗口）')
    p_pre.add_argument('--task', default='paiwei', help='守阵任务 key（默认 paiwei 传说榜）')
    p_pre.add_argument('--max-opponents', type=int, default=5, help='最多预热几名守阵（默认 5）')
    p_pre.add_argument('--budget', default='instant', choices=['instant', 'fast', 'standard'], help='求解预算档位')
    p_pre.add_argument('--top-k', type=int, default=3, help='每名守阵候选数')
    p_mcp = sub.add_parser('serve-mcp', help='启动 stdio MCP Server（阻塞，须单独进程托管）')
    # serve-mcp 自有参数（--mode/--max-battles/--max-losses/--no-live/--no-connect 放在子命令后）:
    # 用 SUPPRESS 默认避免覆盖子命令前已解析的全局值, run() 里再回退到全局。
    p_mcp.add_argument('--mode', default=argparse.SUPPRESS, choices=['observe', 'semi_auto', 'full_auto'],
                       help='权限档位（子命令后传亦可）')
    p_mcp.add_argument('--max-battles', type=int, default=argparse.SUPPRESS, help='单次运行场次上限')
    p_mcp.add_argument('--max-losses', type=int, default=argparse.SUPPRESS, help='连败熔断阈值')
    p_mcp.add_argument('--no-live', action='store_true', default=argparse.SUPPRESS, help='不启动实时内存监听')
    p_mcp.add_argument('--no-connect', action='store_true', default=argparse.SUPPRESS, help='不绑定 Air 窗口')
    for p in sub.choices.values() if hasattr(sub, 'choices') else []:
        p.add_argument('--json', action='store_true', help='纯 JSON 单行输出')
    # 子解析器 --json 已挂到各自子命令后；全局位未被识别时 argparse 会报错，
    return parser


def _parse_slots(text):
    if text is None or str(text).strip() == '':
        return None
    out = []
    for part in str(text).split(','):
        part = part.strip()
        if part:
            out.append(int(part))
    return out or None


def run(argv=None, service=None):
    """CLI 主逻辑：返回进程退出码（0 成功 / 1 业务失败 / 2 参数错误）。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.max_battles < 1 or args.max_battles > MAX_BATTLES_PER_RUN_HARD_CAP:
        sys.stderr.write("错误：--max-battles 须在 1..%d（收到 %r）\n" % (MAX_BATTLES_PER_RUN_HARD_CAP, args.max_battles))
        return 2
    as_json = bool(getattr(args, 'json', False))
    if args.command == 'serve-mcp':
        from aoqi_maa.mcp_server import main as mcp_main
        return mcp_main(['--mode', args.mode, '--max-battles', str(args.max_battles),
                         '--max-losses', str(args.max_losses)]
                        + (['--no-live'] if getattr(args, 'no_live', False) else [])
                        + (['--no-connect'] if args.no_connect else []))
    svc = service
    own = svc is None
    try:
        if own:
            # solve-counter 纯读盘求解：不启监听、不绑窗口（快）；状态类命令才需要。
            need_live = args.command in ('status', 'screen-state', 'scan-opponents', 'apply-fight', 'import-formation', 'paiwei-match', 'recover')
            # precompute 纯离线读 capture，不绑窗口、不启监听。
            svc = _build_service(args, start_live=need_live)
        if args.command == 'status':
            payload = svc.session_status()
            return _emit(payload, as_json, True)
        if args.command == 'screen-state':
            payload = svc.get_screen_state(save_screenshot=bool(args.save_screenshot))
            return _emit(payload, as_json, _service_error(payload))
        if args.command == 'scan-opponents':
            payload = svc.scan_opponents(mode=(getattr(args, 'game_mode', None) or getattr(args, 'game_mode', 'arena') or 'arena'),
                                         max_targets=args.max_targets,
                                         slots=_parse_slots(args.slots))
            return _emit(payload, as_json, _service_error(payload))
        if args.command == 'solve-counter':
            payload = svc.solve_counter(args.snapshot_key, mode=(getattr(args, 'game_mode', None) or 'arena'),
                                        arena_submode=args.arena_submode, budget=args.budget, top_k=args.top_k,
                                        deadline_sec=getattr(args, 'deadline_sec', None))
            return _emit(payload, as_json, _service_error(payload))
        if args.command == 'apply-fight':
            payload = svc.apply_and_fight(args.slot_idx, args.formation_code,
                                          wait_result=not args.no_wait)
            ok = bool(payload.get('started') or payload.get('awaiting_human_confirm') or payload.get('import_verified'))
            return _emit(payload, as_json, ok)
        if args.command == 'import-formation':
            payload = svc.import_formation(args.formation_code, entry=args.entry,
                                           slot_idx=getattr(args, 'slot_idx', None),
                                           check_backpack=not getattr(args, 'no_check_backpack', False))
            return _emit(payload, as_json, _service_error(payload))
        if args.command == 'paiwei-match':
            payload = svc.paiwei_match_and_prepare(
                deadline_sec=getattr(args, 'deadline_sec', 90.0),
                match_wait_sec=getattr(args, 'match_wait_sec', 45.0),
                top_k=getattr(args, 'top_k', 3),
                wait_result=not getattr(args, 'no_wait', False))
            return _emit(payload, as_json, _service_error(payload))
        if args.command == 'recover':
            payload = svc.recover_or_navigate(args.action)
            return _emit(payload, as_json, _service_error(payload))
        if args.command == 'audit':
            payload = svc.audit_last_battle(battle_capture_id=args.battle_capture_id,
                                            expected_win_rate=args.expected_win_rate,
                                            actual_outcome=args.actual_outcome)
            return _emit(payload, as_json, True)
        if args.command == 'precompute':
            payload = svc.precompute_cache(task=args.task, max_opponents=args.max_opponents,
                                           budget=args.budget, top_k=getattr(args, 'top_k', 3))
            return _emit(payload, as_json, _service_error(payload))
        payload = {'ok': False, 'error_code': 'unknown_command', 'error': '未知子命令 %r' % args.command}
        return _emit(payload, as_json, False)
    except SystemExit:
        raise
    except Exception as exc:
        sys.stderr.write("错误：%s: %s\n" % (type(exc).__name__, exc))
        traceback.print_exc(file=sys.stderr)
        return 1
    finally:
        if own and svc is not None:
            try:
                svc.close()
            except Exception:
                pass


def main(argv=None):
    sys.exit(run(argv))


if __name__ == '__main__':
    main()
