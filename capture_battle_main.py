"""交互式采集一场战斗；只采集流量，不自动操作游戏。"""
import argparse
import os
import sys

from aoqi_client.capture import CaptureError, is_admin, run_capture

HERE = os.path.dirname(os.path.abspath(__file__))


def run(directory, port, admin=is_admin, capture=run_capture, read=input, log=print):
    if not admin():
        log("需要管理员权限：请在管理员窗口中运行战斗采集脚本")
        return 1
    try:
        path = capture(directory, port=port, log=log,
                       wait=lambda: read("请打一场普通对战；战斗结束后回到此窗口按回车停止抓包："))
    except (CaptureError, OSError) as e:
        log("战斗采集失败：%s" % e)
        return 1
    except KeyboardInterrupt:
        log("采集已中断；请检查抓包是否完整")
        return 1
    log("战斗抓包已保存：%s" % path)
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="被动采集一场奥奇传说战斗（需要管理员权限）")
    parser.add_argument("--capture-dir", default=os.path.join(HERE, "capture"))
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--keep-open", action="store_true", help="结束后按回车关闭窗口")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("端口必须在 1–65535 之间")
    code = run(os.path.abspath(args.capture_dir), args.port)
    if args.keep_open:
        try:
            input("按回车关闭窗口……")
        except (KeyboardInterrupt, EOFError):
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
