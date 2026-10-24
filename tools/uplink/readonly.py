# -*- coding: utf-8 -*-
"""里程碑 3 选定的**只读**业务请求：`13_1`（msgId=13）。

选择依据（详见 `docs/research/2026-10-24-里程碑3-只读上线请求-报告.md`）：

* 它正是客户端登录成功（`logOK`）之后发出的**第一条**业务请求（10-19 全量抓包里
  packetNum = 79 的那一帧），参数对象只有 `:ext_seq;` 一个成员（没有业务参数）；
* 服务器返回的是限时/周常活动配置（`timeless`/`weekly` 二进制串 + 两个显示串），
  是**查询**语义，没有任何写状态参数，不会改动账号/对战/物品/社交状态；
* 帧结构与真实抓包逐字节对齐（用观测到的 seq 重建 13_1，payload 与抓包完全相同）。

本模块只做「组帧 / 自检 / 响应校验」，**不联网**；真正的收发在 `tools/uplink/live/`。
"""
try:                                        # 作为包导入（tests/uplink 走这里）
    from . import amf3 as _amf3
    from . import codec as _codec
except ImportError:                         # 直接当脚本跑（tools/uplink 在 sys.path 上）
    import amf3 as _amf3
    import codec as _codec


class ReadonlyError(Exception):
    """只读请求/响应校验错误（中文原因）。"""


READONLY_MSG_ID = 13
READONLY_CMD = "13_1"
EXPECTED_RESPONSE_CMD = "13_1"
# 服务器响应里应有的成员（10-19 抓包实测；timeless/weekly 是二进制串，两个 Str 是显示串）
EXPECTED_RESPONSE_KEYS = ("timeless", "weekly", "timelessStr", "weeklyStr")
_BYTES_KEYS = ("timeless", "weekly")
_STR_KEYS = ("timelessStr", "weeklyStr")


def build_readonly_frame(session, room_id=-1):
    """给全新会话组一条 `13_1` 整帧（登录帧之后的第一条业务帧，packetNum=79）。

    返回 dict：frame / payload / packet_num / seq / plain_len。
    """
    # 客户端顺序：先构造参数（getMyNextSeq 取 ext_seq），再写帧（genPacketNum 取 packetNum）
    seq = session.ext_seq(READONLY_MSG_ID)
    packet_num = session.next_packet_num()
    if packet_num != 79:
        raise ReadonlyError("全新会话的第一条业务帧 packetNum 应是 79，实际 %d" % packet_num)
    payload = _codec.build_xt_request(READONLY_MSG_ID, READONLY_CMD, {}, seq,
                                      room_id=room_id)
    frame = _codec.encode_frame(packet_num, payload)
    return {"frame": frame, "payload": payload, "packet_num": packet_num,
            "seq": seq, "cmd": READONLY_CMD, "msg_id": READONLY_MSG_ID,
            "plain_len": len(_codec.parse_payload(payload)["params_plain"])}


def parse_request_frame(frame):
    """离线自检：把自己组出来的帧解回去，返回关键字段（读不回或结构不符即报错）。"""
    frames = list(_codec.iter_frames(bytes(frame)))
    if len(frames) != 1:
        raise ReadonlyError("帧自检失败：切出了 %d 帧（预期 1 帧）" % len(frames))
    _off, packet_num, payload = frames[0]
    info = _codec.parse_payload(payload)
    if info.get("cmdNo") != _codec.CMD_XTREQ:
        raise ReadonlyError("帧自检失败：cmdNo=%r 不是 XtReq" % info.get("cmdNo"))
    if info.get("msgId") != READONLY_MSG_ID or info.get("cmd") != READONLY_CMD:
        raise ReadonlyError("帧自检失败：msgId/cmd = %r/%r"
                            % (info.get("msgId"), info.get("cmd")))
    plain = info.get("params_plain")
    if not plain:
        raise ReadonlyError("帧自检失败：没有参数明文")
    node, end = _amf3.decode(plain)
    if end != len(plain) or node.kind not in ("object", "object_traitref"):
        raise ReadonlyError("帧自检失败：参数明文不是完整的 AMF3 对象")
    names = [slot[1] for slot, _value in node.items]
    if names != [":ext_seq;"]:
        raise ReadonlyError("帧自检失败：参数成员是 %s（预期只有 :ext_seq;）" % names)
    if int(node.to_python()[":ext_seq;"]) != info["seq"]:
        raise ReadonlyError("帧自检失败：:ext_seq; 与解密用的 seq 不一致")
    return {"packet_num": packet_num, "msg_id": info["msgId"], "cmd": info["cmd"],
            "seq": info["seq"], "plain_len": len(plain), "member_order": names}


def _type_name(value):
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (bytes, bytearray)):
        return "bytes"
    if isinstance(value, str):
        return "str"
    if isinstance(value, float):
        return "double"
    if isinstance(value, int):
        return "int"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def summarize_message(msg, max_keys=24):
    """把一条下行消息压成**脱敏**摘要：只留 `_cmd`、成员名、类型与长度，不留值。"""
    if not isinstance(msg, dict):
        return {"type": _type_name(msg)}
    keys = []
    for key in list(msg.keys())[:max_keys]:
        value = msg[key]
        item = {"key": str(key), "type": _type_name(value)}
        if isinstance(value, (bytes, bytearray)):
            item["len"] = len(value)
        elif isinstance(value, str):
            item["len"] = len(value)
        elif isinstance(value, list):
            item["len"] = len(value)
        keys.append(item)
    out = {"cmd": msg.get("_cmd"), "keys": keys}
    if len(msg) > max_keys:
        out["keys_truncated"] = len(msg) - max_keys
    return out


def validate_response(msg):
    """校验服务器对 `13_1` 的响应结构，返回脱敏摘要；不符抛 `ReadonlyError`。"""
    if not isinstance(msg, dict):
        raise ReadonlyError("响应不是 AMF3 对象")
    if msg.get("_cmd") != EXPECTED_RESPONSE_CMD:
        raise ReadonlyError("响应命令是 %r，不是 %r"
                            % (msg.get("_cmd"), EXPECTED_RESPONSE_CMD))
    for key in ("err", "error"):
        if msg.get(key):
            raise ReadonlyError("响应里带错误字段 %s" % key)
    missing = [k for k in EXPECTED_RESPONSE_KEYS if k not in msg]
    if missing:
        raise ReadonlyError("响应缺少成员：%s" % "、".join(missing))
    for key in _BYTES_KEYS:
        if not isinstance(msg[key], (bytes, bytearray)):
            raise ReadonlyError("响应成员 %s 不是二进制串" % key)
    for key in _STR_KEYS:
        if not isinstance(msg[key], str):
            raise ReadonlyError("响应成员 %s 不是字符串" % key)
    summary = summarize_message(msg)
    summary["shape_ok"] = True
    summary["sizes"] = dict([(k, len(msg[k])) for k in EXPECTED_RESPONSE_KEYS])
    # 只读请求的成功判据：拿到了这两个二进制配置块（长度 > 0）
    if not summary["sizes"]["timeless"] and not summary["sizes"]["weekly"]:
        raise ReadonlyError("响应的 timeless/weekly 都是空的，不能算拿到配置数据")
    return summary


def expected_response_text():
    """给 dry-run/报告用的一句话说明。"""
    return ("下一条下行消息的 _cmd 应为 %r，含 %s（timeless/weekly 二进制串、"
            "timelessStr/weeklyStr 显示串），不带 err" % (
                EXPECTED_RESPONSE_CMD, "、".join(EXPECTED_RESPONSE_KEYS)))
