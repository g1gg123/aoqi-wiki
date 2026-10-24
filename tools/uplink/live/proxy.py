# -*- coding: utf-8 -*-
"""把 TCP 连接**全程**交给使用者运行时指定的代理（HTTP CONNECT 或 SOCKS5）。

只做「建立到游戏服务器的隧道」，不碰游戏协议字节。地址只在运行时传入，
本模块不打印、不落盘（`ProxySpec.masked()` 只给协议与端口，不给主机名）。

Python 3.8；纯标准库。
"""
import socket
import struct


class ProxyError(Exception):
    """代理握手失败（中文原因，便于直接展示给使用者）。"""


def os_error_text(exc):
    """把 OSError 压成不含地址的安全文本（避免把代理主机名写进日志）。"""
    text = getattr(exc, "strerror", None)
    if text:
        return "%s（%s）" % (exc.__class__.__name__, text)
    return exc.__class__.__name__


SUPPORTED_SCHEMES = ("http", "socks5", "socks5h")
_MAX_HANDSHAKE = 64 * 1024


class ProxySpec(object):
    """`scheme://host:port` 的解析结果（不保存、不打印原始字符串）。"""

    __slots__ = ("scheme", "host", "port")

    def __init__(self, scheme, host, port):
        self.scheme = scheme
        self.host = host
        self.port = int(port)

    def masked(self):
        """脱敏展示：只给协议与端口（主机名属于私有网络信息，不打印）。"""
        return "%s://***:%d" % (self.scheme, self.port)

    def __repr__(self):
        return "<ProxySpec %s>" % self.masked()


def parse_proxy(text):
    """解析代理地址；必须是 `http://host:port`、`socks5://host:port` 或 `socks5h://`。

    游戏连接必须走代理，所以本模块**不支持直连**；没有协议头一律报错（不猜）。
    """
    if not isinstance(text, str) or not text.strip():
        raise ProxyError("代理地址为空；请写成 socks5://主机:端口 或 http://主机:端口")
    text = text.strip()
    if "://" not in text:
        raise ProxyError("代理地址缺少协议头；请写成 socks5://主机:端口 或 http://主机:端口")
    scheme, rest = text.split("://", 1)
    scheme = scheme.lower()
    if scheme == "socks5h":
        scheme = "socks5"
    if scheme not in SUPPORTED_SCHEMES:
        raise ProxyError("不支持的代理协议 %r（只支持 http / socks5 / socks5h）" % scheme)
    host, port = split_host_port(rest, "代理地址")
    return ProxySpec(scheme, host, port)


def split_host_port(text, what):
    """拆 `host:port`（支持 `[IPv6]:port`）。"""
    text = text.strip().rstrip("/")
    if text.startswith("["):
        end = text.find("]")
        if end < 0 or end + 1 >= len(text) or text[end + 1] != ":":
            raise ProxyError("%s 的 IPv6 写法应是 [地址]:端口" % what)
        host = text[1:end]
        port_text = text[end + 2:]
    else:
        if text.count(":") != 1:
            raise ProxyError("%s 应是 主机:端口（实际含 %d 个冒号）" % (what, text.count(":")))
        host, port_text = text.rsplit(":", 1)
    host = host.strip()
    if not host:
        raise ProxyError("%s 缺少主机名" % what)
    try:
        port = int(port_text)
    except (TypeError, ValueError):
        raise ProxyError("%s 的端口不是数字：%r" % (what, port_text))
    if not 1 <= port <= 65535:
        raise ProxyError("%s 的端口超出范围：%d" % (what, port))
    return host, port


# ------------------------------ HTTP CONNECT ------------------------------

def build_http_connect(host, port):
    """HTTP 代理的 CONNECT 请求（CONNECT 到目标 host:port）。"""
    target = "%s:%d" % (host, port)
    return ("CONNECT %s HTTP/1.1\r\nHost: %s\r\nProxy-Connection: Keep-Alive\r\n\r\n"
            % (target, target)).encode("ascii")


def parse_http_connect_response(data):
    """解析 CONNECT 响应头；`data` 需已收到 `\\r\\n\\r\\n`。返回状态码（成功必须 200）。"""
    head = bytes(data).split(b"\r\n\r\n", 1)[0]
    lines = head.split(b"\r\n")
    if not lines or not lines[0].startswith(b"HTTP/"):
        raise ProxyError("HTTP 代理响应不是 HTTP 状态行")
    parts = lines[0].split(b" ", 2)
    if len(parts) < 2 or not parts[1].isdigit():
        raise ProxyError("HTTP 代理响应状态行无法解析")
    status = int(parts[1])
    if status != 200:
        raise ProxyError("HTTP 代理拒绝 CONNECT（状态码 %d）" % status)
    return status


# ------------------------------ SOCKS5 ------------------------------

def build_socks5_greeting():
    """SOCKS5 无需认证：VER=5、NMETHODS=1、METHOD=0。"""
    return b"\x05\x01\x00"


def parse_socks5_method_reply(data):
    """解析服务器的方法选择响应（2 字节）；返回 (是否选 0=无需认证, 已消费长度)。"""
    data = bytes(data)
    if len(data) < 2:
        return None, 0
    if data[0] != 0x05:
        raise ProxyError("SOCKS5 代理版本不对（0x%02X）" % data[0])
    if data[1] != 0x00:
        raise ProxyError("SOCKS5 代理要求认证（方法 0x%02X），本工具不支持" % data[1])
    return True, 2


def build_socks5_connect(host, port):
    """SOCKS5 CONNECT 请求；目标按 IPv4/IPv6/域名分别编码。"""
    raw = _ip_bytes(host)
    if raw is None:
        name = host.encode("idna")
        if not name or len(name) > 255:
            raise ProxyError("目标主机名长度不合法")
        addr = bytes([3, len(name)]) + name
    else:
        addr = raw
    return b"\x05\x01\x00" + addr + struct.pack(">H", int(port))


def _ip_bytes(host):
    for family, marker in ((socket.AF_INET, 1), (socket.AF_INET6, 4)):
        try:
            packed = socket.inet_pton(family, host)
        except (OSError, ValueError):
            continue
        return bytes([marker]) + packed
    return None


def parse_socks5_connect_reply(data):
    """解析 SOCKS5 CONNECT 响应。

    返回 `(状态, 已消费长度, 绑定地址长度)`：状态是 "need"（数据不够）、"ok" 或
    "fail"（附带 REP 错误说明）；数据非法直接抛 `ProxyError`。
    """
    data = bytes(data)
    if len(data) < 4:
        return "need", 0, 0
    if data[0] != 0x05:
        raise ProxyError("SOCKS5 CONNECT 响应版本不对（0x%02X）" % data[0])
    rep = data[1]
    atyp = data[3]
    if atyp == 1:
        addr_len = 4
    elif atyp == 4:
        addr_len = 16
    elif atyp == 3:
        if len(data) < 5:
            return "need", 0, 0
        addr_len = 1 + data[4]
    else:
        raise ProxyError("SOCKS5 CONNECT 响应的地址类型非法（0x%02X）" % atyp)
    total = 4 + addr_len + 2
    if len(data) < total:
        return "need", 0, 0
    return ("ok" if rep == 0 else "fail"), total, rep


_SOCKS5_REP_TEXT = {
    1: "一般性失败",
    2: "连接不被规则允许",
    3: "网络不可达",
    4: "主机不可达",
    5: "连接被拒绝",
    6: "TTL 过期",
    7: "不支持的命令",
    8: "不支持的地址类型",
}


def socks5_rep_text(rep):
    return _SOCKS5_REP_TEXT.get(rep, "未知错误 %d" % rep)


# ------------------------------ 建立隧道 ------------------------------

def _recv_until(sock, marker, limit=_MAX_HANDSHAKE):
    """读到出现 `marker` 为止（代理握手的长度都很短，超过 limit 报错）。"""
    buf = b""
    while marker not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise ProxyError("代理在握手阶段就断开了（已收到 %d 字节）" % len(buf))
        buf += chunk
        if len(buf) > limit:
            raise ProxyError("代理握手响应超过 %d 字节，已中止" % limit)
    return buf


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ProxyError("代理在握手阶段就断开了（还差 %d 字节）" % (n - len(buf)))
        buf += chunk
    return buf


def open_via_proxy(spec, host, port, timeout=10.0, socket_factory=None):
    """经代理建立到 `host:port` 的 TCP 隧道，返回已就绪的 socket。

    `socket_factory` 只给测试注入用（默认 `socket.create_connection`）；
    失败一律关掉 socket 后抛 `ProxyError`，**不重试**。
    """
    if not isinstance(spec, ProxySpec):
        raise ProxyError("spec 必须是 ProxySpec")
    factory = socket_factory or socket.create_connection
    try:
        sock = factory((spec.host, spec.port), timeout)
    except OSError as exc:
        raise ProxyError("连不上代理：%s" % os_error_text(exc))
    try:
        if timeout is not None:
            sock.settimeout(timeout)
        if spec.scheme == "http":
            sock.sendall(build_http_connect(host, port))
            data = _recv_until(sock, b"\r\n\r\n")
            parse_http_connect_response(data)
        else:
            sock.sendall(build_socks5_greeting())
            ok, _used = parse_socks5_method_reply(_recv_exact(sock, 2))
            if not ok:
                raise ProxyError("SOCKS5 代理没有选择「无需认证」")
            sock.sendall(build_socks5_connect(host, port))
            buf = b""
            while True:
                buf += _recv_exact(sock, 1)
                status, used, rep = parse_socks5_connect_reply(buf)
                if status == "need":
                    continue
                if status == "fail":
                    raise ProxyError("SOCKS5 代理 CONNECT 失败：%s" % socks5_rep_text(rep))
                break
    except ProxyError:
        sock.close()
        raise
    except OSError as exc:
        sock.close()
        raise ProxyError("经代理建立连接失败：%s" % os_error_text(exc))
    return sock
