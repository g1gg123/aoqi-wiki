# -*- coding: utf-8 -*-
"""上线会话的**运行时**凭据来源：只从内存/交互拿，不写盘、不打印原值。

两种来源：

1. `from_login_capture(pcap)`：从使用者自己抓的**登录抓包**里取登录帧的 3 个
   `writeUTF`（区服名 / 账号名 / 会话令牌）与游戏服务器地址（上行流的对端）。
   抓包文件是使用者本来就有的数据；本模块只读它，不复制、不落盘。
2. `from_prompt()`：手动输入（令牌用 `getpass`，不回显）。

安全约定：
* 所有 `RuntimeCredentials` 的 `__repr__` / `masked()` 都只给长度与服务器地址，
  **绝不含区服名/账号/令牌原文**；
* 不打印、不写文件、不进日志；上线脚本的 dump 只写脱敏摘要。
"""
import getpass
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(HERE))        # tools/
ROOT = os.path.dirname(TOOLS)                          # 工作树根

for _path in (ROOT, TOOLS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from uplink.live.proxy import split_host_port          # noqa: E402
from uplink import codec as _codec                     # noqa: E402

try:                                                   # 只复用主仓库的 pcapng/TCP 重组
    from aoqi_client import pcap as _pcap
except ImportError:                                    # pragma: no cover  仅环境异常时
    _pcap = None


class CredentialError(Exception):
    """凭据来源错误（中文原因；绝不带凭据原文）。"""


class RuntimeCredentials(object):
    """一次上线会话的运行时凭据（只在内存里）。"""

    __slots__ = ("zone", "user_name", "session_token", "server_host",
                 "server_port", "source")

    def __init__(self, zone, user_name, session_token, server_host, server_port,
                 source="runtime"):
        self.zone = zone
        self.user_name = user_name
        self.session_token = session_token
        self.server_host = server_host
        self.server_port = int(server_port)
        self.source = source

    def masked(self):
        """脱敏摘要（可安全打印/落盘）。"""
        return {
            "source": self.source,
            "zone_len": len(self.zone),
            "user_name_len": len(self.user_name),
            "session_token_len": len(self.session_token),
            "server": "%s:%d" % (self.server_host, self.server_port),
        }

    def __repr__(self):
        return "<RuntimeCredentials %s>" % self.masked()


def _check_strings(strings):
    if not isinstance(strings, (list, tuple)) or len(strings) != 3:
        raise CredentialError("登录帧应有 3 个 writeUTF，实际 %r 个"
                              % (len(strings) if strings is not None else "0"))
    for index, value in enumerate(strings):
        if not isinstance(value, str) or not value:
            raise CredentialError("登录帧第 %d 个 writeUTF 不是非空字符串" % (index + 1))
    return list(strings)


def _iter_streams(path):
    if _pcap is None:
        raise CredentialError("导入不了主仓库 aoqi_client.pcap")
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise CredentialError("读不了抓包文件：%s" % (getattr(exc, "strerror", None) or exc.__class__.__name__))
    try:
        return list(_pcap.tcp_streams(data).items())
    except Exception as exc:                        # noqa: BLE001  pcapng 结构错误统一转中文
        raise CredentialError("抓包文件解析失败：%s" % exc)


def from_login_capture(path):
    """从登录抓包里取运行时凭据与登录帧信息（不打印、不落盘）。

    返回 `(RuntimeCredentials, info)`；`info` 只含 packetNum、帧长、重建一致标记。
    """
    if not isinstance(path, str) or not os.path.isfile(path):
        raise CredentialError("抓包文件不存在：%r" % (path,))
    for key, stream in _iter_streams(path):
        try:
            frames = list(_codec.iter_frames(stream.data))
        except _codec.CodecError:
            continue
        for _off, packet_num, payload in frames:
            try:
                info = _codec.parse_payload(payload)
            except _codec.CodecError:
                continue
            if info.get("cmdNo") != _codec.CMD_LOGIN:
                continue
            strings = _check_strings(info.get("login"))
            rebuilt = _codec.build_login_payload(*strings)
            if rebuilt != payload:
                raise CredentialError("抓包里的登录帧与已知登录格式重建结果不一致，"
                                      "拒绝把它当凭据用")
            if packet_num != 0:
                raise CredentialError("登录帧 packetNum 是 %d，不是 0" % packet_num)
            try:
                server_host, server_port = key[2], int(key[3])
            except (IndexError, TypeError, ValueError):
                raise CredentialError("抓包里的服务器地址字段异常")
            creds = RuntimeCredentials(strings[0], strings[1], strings[2],
                                       server_host, server_port, source="login-capture")
            return creds, {"packet_num": packet_num,
                           "frame_len": 8 + len(payload),
                           "rebuilt_matches_capture": True}
    raise CredentialError("抓包里没找到登录帧（opcode %d）" % _codec.CMD_LOGIN)


def from_prompt(input_fn=None, getpass_fn=None):
    """交互输入凭据；令牌用 `getpass`（不回显）。任何一项为空都拒绝。"""
    input_fn = input_fn or input
    getpass_fn = getpass_fn or getpass.getpass
    zone = (input_fn("区服名（登录服务器列表里那一串，如 470 XXX）：") or "").strip()
    user_name = (input_fn("账号名：") or "").strip()
    token = (getpass_fn("会话令牌（登录 HTTP 流程拿到的 GUID；输入不回显）：") or "").strip()
    server = (input_fn("游戏服务器 主机:端口：") or "").strip()
    if not zone or not user_name or not token:
        raise CredentialError("区服名/账号名/会话令牌都不能为空")
    host, port = split_host_port(server, "游戏服务器")
    return RuntimeCredentials(zone, user_name, token, host, port, source="prompt")
