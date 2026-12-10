"""战报重放查看器与试用模拟器：本地网页查看回归总览、两次回归对比、单场重放，以及摆阵容跑模拟。

用法：python web_main.py [--port 8765] [--root output] [--port-game 8001] [--cache cache]
--root 默认是程序所在目录下的 output（管理员 PowerShell 的默认目录是 system32，所以相对程序目录）。
--port-game 是解析对手抓包时的游戏服务器端口；--cache 是官方资源缓存目录（第一次调用模拟接口时才加载）。

PVP 战报基准导出（/api/pvp-export/*）在同一个服务上无侵入挂载（见 tools/web_pvp_export.py）：
只多一层请求 handler 继承包装，不改 aoqi_sim/webserver.py；关闭服务时自动停掉 live / watch-dir 线程。
"""
import argparse
import faulthandler
import os
import sys
import traceback

from aoqi_sim.avatar_jobs import auto_enabled
from aoqi_sim.model_jobs import auto_scan_enabled
from aoqi_sim.roster_live import auto_enabled as roster_live_auto_enabled
from aoqi_sim.webserver import SimContext, make_server
from tools.web_pvp_export import PvpExportManager, attach_pvp_export

PROGRAM_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PORT = 8765


def _abs(path, default):
    """相对路径一律相对程序目录（管理员 PowerShell 的默认目录是 system32）。"""
    value = path if path is not None else default
    return value if os.path.isabs(value) else os.path.join(PROGRAM_DIR, value)


def _viewer_live_probe():
    """查看器 /api/live 采集器是否也在跑（只读模块级单例，不建采集器、不扫内存）。

    两者都是只读内存采集（PROCESS_VM_READ），互不锁进程：同时开不会读坏游戏，
    只是会把同一批下行帧各收一遍。
    """
    try:
        from aoqi_sim import webserver
    except Exception as exc:                          # noqa: BLE001 - 探测失败不影响本页
        return {"running": False, "note": "导入 aoqi_sim.webserver 失败：%s" % exc}
    watcher = getattr(webserver, "LIVE_WATCHER", None)
    if watcher is None:
        return {"running": False, "note": "查看器还没有创建实时对手采集器"}
    try:
        state = watcher.state() if hasattr(watcher, "state") else {}
    except Exception as exc:                          # noqa: BLE001
        return {"running": False, "note": "读取 /api/live 状态失败：%s" % exc}
    return {"running": bool((state or {}).get("running")),
            "title": (state or {}).get("title"), "pid": (state or {}).get("pid")}


def create_server(port=None, root=None, cache=None, roster_dir=None, capture_dir=None,
                  port_game=8001, benchmark_dir=None, calibration_dir=None,
                  avatar_auto=False, model_scan_auto=False, pvp_export=True,
                  collector_factory=None, roster_live_auto=False):
    """按参数起一个已经挂好 /api/pvp-export 的服务（测试只用它，不跑 main）。

    - 路径默认值全部相对程序目录：output / cache / 程序目录 / 程序目录；
    - benchmark_dir 默认 <程序目录>/data/pvp_benchmarks，calibration_dir 默认
      <程序目录>/data/pvp_calibration（与 tools/air_pvp_export.py 的 CLI 默认一致）；
    - capture_dir 传的是**程序根目录**，实际抓包目录是 <capture_dir>/capture（与 SimContext 同口径）；
    - roster_path 是 <roster_dir>/output/roster.json。
    """
    root = _abs(root, os.path.join(PROGRAM_DIR, "output"))
    cache = _abs(cache, os.path.join(PROGRAM_DIR, "cache"))
    roster_root = _abs(roster_dir, PROGRAM_DIR)
    capture_root = _abs(capture_dir, PROGRAM_DIR)
    sim = SimContext(PROGRAM_DIR, cache, port_game, roster_dir=roster_root,
                     capture_dir=capture_root)
    server = make_server(root, DEFAULT_PORT if port is None else int(port),
                         os.path.join(PROGRAM_DIR, "web"), PROGRAM_DIR, sim=sim,
                         avatar_auto=avatar_auto, model_scan_auto=model_scan_auto,
                         roster_live_auto=roster_live_auto)
    if not pvp_export:
        server.pvp_export_manager = None
        return server
    manager = PvpExportManager(
        benchmark_dir=_abs(benchmark_dir, os.path.join(PROGRAM_DIR, "data", "pvp_benchmarks")),
        calibration_dir=_abs(calibration_dir,
                             os.path.join(PROGRAM_DIR, "data", "pvp_calibration")),
        capture_dir=os.path.join(capture_root, "capture"),
        roster_path=os.path.join(roster_root, "output", "roster.json"),
        collector_factory=collector_factory)
    attach_pvp_export(server, manager, viewer_live_probe=_viewer_live_probe)
    return server


def main(argv=None):
    # 开启原生崩溃堆栈输出：若遇到 C 扩展/ctypes 致命错误，终端会直接打印堆栈而不是无声闪退
    try:
        faulthandler.enable(all_threads=True)
    except Exception:                                     # noqa: BLE001 - 无 stderr 时忽略
        pass
    p = argparse.ArgumentParser(description="战报重放查看器与试用模拟器（只读，只监听本机）")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="端口，默认 8765")
    p.add_argument("--root", default=None, help="数据根目录，默认是程序目录下的 output")
    p.add_argument("--port-game", type=int, default=8001, help="解析抓包时的游戏服务器端口，默认 8001")
    p.add_argument("--cache", default=None, help="官方资源缓存目录，默认程序目录下的 cache")
    p.add_argument("--roster-dir", default=None, help="只读资产目录（含 output/roster.json），默认程序目录")
    p.add_argument("--capture-dir", default=None, help="只读抓包目录（含 capture/），默认程序目录")
    p.add_argument("--no-roster-live", action="store_true",
                   help="关闭背包/仓库内存自动同步（默认开；AOQI_ROSTER_LIVE_AUTO=0 也可关闭）")
    a = p.parse_args(argv)
    root = _abs(a.root, os.path.join(PROGRAM_DIR, "output"))
    if not os.path.isdir(root):
        print("数据根目录不存在：%s" % root, file=sys.stderr)
        return 1
    cache = _abs(a.cache, os.path.join(PROGRAM_DIR, "cache"))
    roster_dir = _abs(a.roster_dir, PROGRAM_DIR)
    capture_dir = _abs(a.capture_dir, PROGRAM_DIR)
    # 头像自动补齐：只有这里按环境变量（AOQI_AVATAR_AUTO_SYNC）打开；make_server 默认是关的
    auto = auto_enabled()
    # 新精灵自动探测（档位 A）：环境变量 AOQI_MODEL_AUTO_SCAN（默认开）；同样默认关、只在这里打开
    model_auto = auto_scan_enabled()
    # 背包内存自动同步（方案 C）：默认开（环境变量 AOQI_ROSTER_LIVE_AUTO 未关且未传 --no-roster-live）
    roster_live_on = roster_live_auto_enabled() and not a.no_roster_live
    try:
        server = create_server(port=a.port, root=root, cache=cache, roster_dir=roster_dir,
                               capture_dir=capture_dir, port_game=a.port_game,
                               avatar_auto=auto, model_scan_auto=model_auto,
                               roster_live_auto=roster_live_on)
    except OSError as e:
        print("端口 %d 无法使用（可能已被占用）：%s" % (a.port, e), file=sys.stderr)
        return 1
    print("重放查看器与试用模拟器已启动：http://127.0.0.1:%d/ （数据根目录 %s，按 Ctrl+C 停止）"
          % (server.server_address[1], root), flush=True)
    print("官方资源在第一次调用模拟接口时加载（缓存目录 %s，游戏端口 %d）；头像自动补齐：%s"
          % (cache, a.port_game, "开（AOQI_AVATAR_AUTO_SYNC 未设为 0）" if auto else "关（AOQI_AVATAR_AUTO_SYNC=0）"),
          flush=True)
    print("背包/仓库内存自动同步：%s"
          % ("开（每 4 秒只读监听 Air/My 奥奇，免管理员；设 AOQI_ROSTER_LIVE_AUTO=0 或 --no-roster-live 可关闭）"
             if roster_live_on else "关（AOQI_ROSTER_LIVE_AUTO=0 或已传 --no-roster-live；仍可在更新数据页手动开启）"),
          flush=True)
    print("新精灵自动探测：%s"
          % ("开（AOQI_MODEL_AUTO_SCAN 未设为 0；启动后后台扫描一次建模缺口）" if model_auto
             else "关（AOQI_MODEL_AUTO_SCAN=0；仍可在网页里手动扫描/建模）"), flush=True)
    manager = getattr(server, "pvp_export_manager", None)
    if manager is not None:
        print("PVP 基准导出：/api/pvp-export/status（基准目录 %s；校准集目录 %s）"
              % (manager.benchmark_dir, manager.calibration_dir), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("收到中断信号（Ctrl+C），正在关闭查看器…", file=sys.stderr, flush=True)
    except Exception:                                     # noqa: BLE001 - 异常退出时打印完整堆栈
        traceback.print_exc()
        return 1
    finally:
        server.server_close()
    return 0


def _maybe_reexec_solver_python():
    """若当前是缺求解器依赖的旧 Python（如默认 3.8），自动切到 Python 3.10 求解器环境启动。"""
    if os.environ.get("AOQI_SOLVER_REEXEC") == "1" or os.environ.get("AOQI_NO_SOLVER_REEXEC") == "1":
        return None
    try:
        from aoqi_sim import solver as solver_pkg

        if not getattr(solver_pkg, "MISSING_SOLVER_DEPS", ()):
            return None
    except Exception:                                     # noqa: BLE001 - 导入失败也尝试切换
        pass
    drive = os.path.splitdrive(PROGRAM_DIR)[0]
    candidates = [
        os.environ.get("AOQI_SOLVER_PYTHON"),
        os.path.join(drive + os.sep, "aoqi-envs", "aoqi-solver", "Scripts", "python.exe") if drive else None,
        os.path.join(os.path.expanduser("~"), ".venvs", "aoqi-solver", "Scripts", "python.exe"),
        os.path.join(PROGRAM_DIR, ".venv-solver", "Scripts", "python.exe"),
    ]
    current = os.path.normcase(os.path.abspath(sys.executable))
    for path in candidates:
        if not path or not os.path.isfile(path):
            continue
        if os.path.normcase(os.path.abspath(path)) == current:
            continue
        import subprocess

        env = dict(os.environ)
        env["AOQI_SOLVER_REEXEC"] = "1"
        print("检测到 Python 3.10 求解器环境（ortools/pymoo/ribs），自动切换启动：%s" % path,
              flush=True)
        try:
            return subprocess.call([path, os.path.abspath(__file__)] + list(sys.argv[1:]), env=env)
        except KeyboardInterrupt:
            return 0
    return None


if __name__ == "__main__":
    code = _maybe_reexec_solver_python()
    sys.exit(main() if code is None else code)
