# -*- coding: utf-8 -*-
"""下行字节流：切帧、跳过策略文件文本、AMF3 解码。

下行帧格式（与主仓库 `aoqi_client/gamemsg.py` 一致）：
    [4 字节大端 N][1 字节标志][N-1 字节消息体]；N=0 或超限视为异常。
游戏连接建立后服务器**可能**先推一段 Flash 跨域策略文本（以 `\\0` 结束），
抓包里每个新建连接都出现过；本模块自动跳过它并单独记录。

不联网；`DownlinkFramer` 只吃 `recv()` 拿到的字节。
下行 AMF3 用**主仓库** `aoqi_client.amf3`（它在项目里就是下行解码的权威实现，
实测 149/149 帧全部解通；`tools/uplink/amf3.py` 是参数树重编码用的，不用于下行）。
"""
import os
import struct
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(_HERE)))   # 工作树根
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from aoqi_client.amf3 import Amf3Error, decode as _amf3_decode      # noqa: E402


class WireError(Exception):
    """线路层错误（切帧/解码/策略文本异常，中文原因）。"""


POLICY_REQUEST = b"<policy-file-request/>\x00"
POLICY_MARKER = b"<cross-domain-policy"
MAX_FRAME = 8 * 1024 * 1024              # 单帧上限 8 MiB，超过视为异常
MAX_POLICY_TEXT = 8192


def encode_policy_request():
    """Flash 的跨域策略请求（游戏服务器同端口 8000 的实测写法）。"""
    return POLICY_REQUEST


class DownlinkFramer(object):
    """增量切帧器：`feed(bytes)` 返回本次能切出的 `[(flag, body)]`。"""

    __slots__ = ("buffer", "policy_seen", "policy_text", "max_frame")

    def __init__(self, max_frame=MAX_FRAME):
        self.buffer = b""
        self.policy_seen = False
        self.policy_text = None
        self.max_frame = max_frame

    def feed(self, data):
        if not isinstance(data, (bytes, bytearray)):
            raise WireError("feed 只接受 bytes")
        self.buffer += bytes(data)
        out = []
        while True:
            if not self.policy_seen:
                if not self.buffer:
                    break
                if self.buffer[:1] == b"<":
                    end = self.buffer.find(b"\x00")
                    if end < 0:
                        if len(self.buffer) > MAX_POLICY_TEXT:
                            raise WireError("策略文件文本超过 %d 字节还没结束"
                                            % MAX_POLICY_TEXT)
                        break
                    self.policy_text = self.buffer[:end].decode("latin-1")
                    self.policy_seen = True
                    self.buffer = self.buffer[end + 1:]
                    continue
                self.policy_seen = True
            if len(self.buffer) < 4:
                break
            length = struct.unpack_from(">I", self.buffer, 0)[0]
            if length < 1:
                raise WireError("下行帧长度字段是 0（非法）")
            if length > self.max_frame:
                raise WireError("下行帧长度 %d 超过上限 %d" % (length, self.max_frame))
            total = 4 + length
            if len(self.buffer) < total:
                break
            flag = self.buffer[4]
            body = self.buffer[5:total]
            self.buffer = self.buffer[total:]
            out.append((flag, body))
        return out


def decode_message(body):
    """把一帧的 AMF3 消息体解成 Python 对象；解不干净统一转中文 `WireError`。"""
    try:
        obj, end = _amf3_decode(body)
    except (Amf3Error, IndexError, ValueError, KeyError) as exc:
        raise WireError("AMF3 解码失败：%s" % exc)
    if end != len(body):
        raise WireError("AMF3 解码后还剩 %d 字节没消费" % (len(body) - end))
    return obj


def is_policy_text(text):
    return isinstance(text, str) and text.startswith("<cross-domain-policy")


def policy_line_summary(text):
    """脱敏摘要：策略文本只给长度与前缀是否合法，不落原文。"""
    if text is None:
        return None
    return {"len": len(text), "starts_with_policy": bool(
        text.startswith("<cross-domain-policy"))}
