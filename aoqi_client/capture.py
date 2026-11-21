"""调用 Windows 自带的 pktmon 抓取游戏端口的流量，并转成 pcapng。"""
import datetime
import locale
import os
import subprocess


class CaptureError(Exception):
    pass


def is_admin():
    """当前进程是否有管理员权限；非 Windows 平台返回 False。"""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def default_wait():
    input("抓包已开始。可以：① 重新登录游戏（刷新背包）；② 打开精灵仓库，逐只点开要读取的精灵（补仓库数据，不用重新登录）；两者也可都做。完成后按回车……")


def _run(runner, args, check=True):
    try:
        r = runner(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError:
        raise CaptureError("找不到 pktmon，需要 Windows 10 1809 及以上版本")
    if check and r.returncode != 0:
        out = (r.stdout or b"").decode(locale.getpreferredencoding(False), "replace").strip()
        raise CaptureError("命令执行失败（返回码 %d）：%s\n%s\n如仍失败，可在管理员 PowerShell 中手动执行 pktmon stop"
                           % (r.returncode, " ".join(args), out))
    return r


DEFAULT_PORTS = (8000, 8001)


def _normalize_ports(port, ports):
    if ports is None:
        return (int(port),)
    if isinstance(ports, int):
        return (int(ports),)
    result = []
    for item in ports:
        value = int(item)
        if value not in result:
            result.append(value)
    if not result:
        raise CaptureError("至少需要指定一个抓包端口")
    return tuple(result)


def run_capture(out_dir, wait=default_wait, runner=subprocess.run, port=8000, ports=None,
                log=print, now=None):
    """抓包直到 wait() 返回，返回 pcapng 的路径。出错或中断时也会停止抓包。"""
    os.makedirs(out_dir, exist_ok=True)
    target_ports = _normalize_ports(port, ports)
    stamp = (now or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")
    etl = os.path.abspath(os.path.join(out_dir, "roster-%s.etl" % stamp))
    pcap = etl[:-len(".etl")] + ".pcapng"
    # 上次运行若被直接关掉窗口，pktmon 会一直在后台抓包，先停掉；未在运行时返回非 0，忽略
    _run(runner, ["pktmon", "stop"], check=False)
    _run(runner, ["pktmon", "filter", "remove"])
    if len(target_ports) == 1:
        _run(runner, ["pktmon", "filter", "add", "AOQI", "-p", str(target_ports[0])])
    else:
        for item in target_ports:
            _run(runner, ["pktmon", "filter", "add", "AOQI%d" % item, "-p", str(item)])
    try:
        _run(runner, ["pktmon", "start", "--capture", "--pkt-size", "0", "-f", etl])
        log("已开始抓包（端口 %s）" % ",".join(str(item) for item in target_ports))
        wait()
    finally:
        # start 失败时会话可能并未启动，stop 返回非 0 不能掩盖原来的错误
        _run(runner, ["pktmon", "stop"], check=False)
        log("已停止抓包")
    _run(runner, ["pktmon", "etl2pcap", etl, "-o", pcap])
    return pcap
