"""战报重放查看器与试用模拟器：本地网页查看回归总览、两次回归对比、单场重放，以及摆阵容跑模拟。

用法：python web_main.py [--port 8765] [--root output] [--port-game 8001] [--cache cache]
--root 默认是程序所在目录下的 output（管理员 PowerShell 的默认目录是 system32，所以相对程序目录）。
--port-game 是解析对手抓包时的游戏服务器端口；--cache 是官方资源缓存目录（第一次调用模拟接口时才加载）。
"""
import argparse
import os
import sys

from aoqi_sim.avatar_jobs import auto_enabled
from aoqi_sim.model_jobs import auto_scan_enabled
from aoqi_sim.webserver import SimContext, make_server

PROGRAM_DIR = os.path.dirname(os.path.abspath(__file__))


def main(argv=None):
    p = argparse.ArgumentParser(description="战报重放查看器与试用模拟器（只读，只监听本机）")
    p.add_argument("--port", type=int, default=8765, help="端口，默认 8765")
    p.add_argument("--root", default=None, help="数据根目录，默认是程序目录下的 output")
    p.add_argument("--port-game", type=int, default=8001, help="解析抓包时的游戏服务器端口，默认 8001")
    p.add_argument("--cache", default=None, help="官方资源缓存目录，默认程序目录下的 cache")
    p.add_argument("--roster-dir", default=None, help="只读资产目录（含 output/roster.json），默认程序目录")
    p.add_argument("--capture-dir", default=None, help="只读抓包目录（含 capture/），默认程序目录")
    a = p.parse_args(argv)
    root = a.root if a.root is not None else os.path.join(PROGRAM_DIR, "output")
    root = root if os.path.isabs(root) else os.path.join(PROGRAM_DIR, root)
    if not os.path.isdir(root):
        print("数据根目录不存在：%s" % root, file=sys.stderr)
        return 1
    cache = a.cache if a.cache is not None else os.path.join(PROGRAM_DIR, "cache")
    cache = cache if os.path.isabs(cache) else os.path.join(PROGRAM_DIR, cache)
    roster_dir = a.roster_dir if a.roster_dir is not None else PROGRAM_DIR
    roster_dir = roster_dir if os.path.isabs(roster_dir) else os.path.join(PROGRAM_DIR, roster_dir)
    capture_dir = a.capture_dir if a.capture_dir is not None else PROGRAM_DIR
    capture_dir = capture_dir if os.path.isabs(capture_dir) else os.path.join(PROGRAM_DIR, capture_dir)
    sim = SimContext(PROGRAM_DIR, cache, a.port_game, roster_dir=roster_dir, capture_dir=capture_dir)
    # 头像自动补齐：只有这里按环境变量（AOQI_AVATAR_AUTO_SYNC）打开；make_server 默认是关的
    auto = auto_enabled()
    # 新精灵自动探测（档位 A）：环境变量 AOQI_MODEL_AUTO_SCAN（默认开）；同样默认关、只在这里打开
    model_auto = auto_scan_enabled()
    try:
        server = make_server(root, a.port, os.path.join(PROGRAM_DIR, "web"), PROGRAM_DIR, sim=sim,
                             avatar_auto=auto, model_scan_auto=model_auto)
    except OSError as e:
        print("端口 %d 无法使用（可能已被占用）：%s" % (a.port, e), file=sys.stderr)
        return 1
    print("重放查看器与试用模拟器已启动：http://127.0.0.1:%d/ （数据根目录 %s，按 Ctrl+C 停止）"
          % (server.server_address[1], root))
    print("官方资源在第一次调用模拟接口时加载（缓存目录 %s，游戏端口 %d）；头像自动补齐：%s"
          % (cache, a.port_game, "开（AOQI_AVATAR_AUTO_SYNC 未设为 0）" if auto else "关（AOQI_AVATAR_AUTO_SYNC=0）"))
    print("新精灵自动探测：%s"
          % ("开（AOQI_MODEL_AUTO_SCAN 未设为 0；启动后后台扫描一次建模缺口）" if model_auto
             else "关（AOQI_MODEL_AUTO_SCAN=0；仍可在网页里手动扫描/建模）"))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
