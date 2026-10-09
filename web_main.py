"""战报重放查看器：本地网页查看回归总览、两次回归对比与单场重放。

用法：python web_main.py [--port 8765] [--root output]
--root 默认是程序所在目录下的 output（管理员 PowerShell 的默认目录是 system32，所以相对程序目录）。
"""
import argparse
import os
import sys

from aoqi_sim.webserver import make_server

PROGRAM_DIR = os.path.dirname(os.path.abspath(__file__))


def main(argv=None):
    p = argparse.ArgumentParser(description="战报重放查看器（只读，只监听本机）")
    p.add_argument("--port", type=int, default=8765, help="端口，默认 8765")
    p.add_argument("--root", default=None, help="数据根目录，默认是程序目录下的 output")
    a = p.parse_args(argv)
    root = a.root if a.root is not None else os.path.join(PROGRAM_DIR, "output")
    root = root if os.path.isabs(root) else os.path.join(PROGRAM_DIR, root)
    if not os.path.isdir(root):
        print("数据根目录不存在：%s" % root, file=sys.stderr)
        return 1
    try:
        server = make_server(root, a.port, os.path.join(PROGRAM_DIR, "web"), PROGRAM_DIR)
    except OSError as e:
        print("端口 %d 无法使用（可能已被占用）：%s" % (a.port, e), file=sys.stderr)
        return 1
    print("重放查看器已启动：http://127.0.0.1:%d/ （数据根目录 %s，按 Ctrl+C 停止）"
          % (server.server_address[1], root))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
