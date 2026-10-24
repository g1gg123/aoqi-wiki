# -*- coding: utf-8 -*-
"""里程碑 3B 的会话驱动：握手 → 一条只读请求 → 读响应 → 断开（**异常即停、不重试**）。

本模块不自己建连接：`connect` 由调用方注入（上线脚本传「经代理建隧道」的闭包，
测试传假连接）。因此这里没有网络依赖，可以用内存里的假客户端跑完整流程演练。

上线会话只做四件事：
1. （可选，默认做）在独立连接上取 Flash 跨域策略文本——与真实客户端一致；
2. 游戏连接上发登录帧（packetNum=0）；
3. 读到 `logOK` 后发**一条** `13_1` 只读请求（packetNum=79）；
4. 读到 `13_1` 响应、校验结构、断开。

任何非预期结构、错误码、超时、断连都立刻结束并抛 `LiveError`；**绝不重发/重连**。
返回/异常里只出现脱敏信息（命令名、长度、帧 sha256），不含账号 id、昵称、令牌、代理地址。
"""
import hashlib
import socket
import time

from .. import readonly as _readonly
from .. import session as _session
from . import wire as _wire


class LiveError(Exception):
    """上线流程异常（中文原因；`stage` 表示停在哪个阶段）。"""

    def __init__(self, message, stage="unknown"):
        Exception.__init__(self, message)
        self.stage = stage


DEFAULT_LOGIN_TIMEOUT = 20.0
DEFAULT_RESPONSE_TIMEOUT = 20.0
DEFAULT_OVERALL_TIMEOUT = 90.0
MAX_MESSAGES = 200                    # 非目标消息上限，超过视为异常（避免无限等）


def _monotonic():
    return time.monotonic()


def _os_error_text(exc):
    """OSError 的安全文本（不把对端地址写进日志/摘要）。"""
    text = getattr(exc, "strerror", None)
    if text:
        return "%s（%s）" % (exc.__class__.__name__, text)
    return exc.__class__.__name__


def _close(sock):
    if sock is None:
        return
    try:
        sock.close()
    except OSError:
        pass


def _send(sock, data, stage):
    try:
        sock.sendall(data)
    except OSError as exc:
        raise LiveError("发送失败（%s）：%s" % (stage, _os_error_text(exc)), stage)


def _recv_frames(sock, framer, deadline, stage, monotonic):
    """等到至少切出一帧下行数据；超时/断连/非法帧都抛 `LiveError`。"""
    while True:
        frames = framer.feed(b"")
        if frames:
            return frames
        if monotonic() > deadline:
            raise LiveError("%s 等待服务器数据超时" % stage, stage)
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            continue
        except OSError as exc:
            raise LiveError("%s 读取失败：%s" % (stage, _os_error_text(exc)), stage)
        if not chunk:
            raise LiveError("%s 服务器断开了连接" % stage, stage)
        frames = framer.feed(chunk)
        if frames:
            return frames


def _decode_frame(frame, stage):
    flag, body = frame
    if flag != 1:
        raise LiveError("%s 收到非 AMF3 消息帧（标志 %d）" % (stage, flag), stage)
    try:
        return _wire.decode_message(body)
    except _wire.WireError as exc:
        raise LiveError("%s 下行解码失败：%s" % (stage, exc), stage)


def _read_policy(sock, deadline, monotonic):
    """读 Flash 跨域策略文本（以 \\0 结束）。返回脱敏摘要。"""
    buf = b""
    while b"\x00" not in buf:
        if monotonic() > deadline:
            raise LiveError("取跨域策略文件超时", "policy")
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            continue
        except OSError as exc:
            raise LiveError("取跨域策略文件失败：%s" % _os_error_text(exc), "policy")
        if not chunk:
            raise LiveError("取跨域策略文件时服务器断开", "policy")
        buf += chunk
        if len(buf) > 8192 and b"\x00" not in buf:
            raise LiveError("跨域策略文本超过 8192 字节还没结束", "policy")
    end = buf.find(b"\x00")
    text = buf[:end].decode("latin-1")
    if not _wire.is_policy_text(text):
        raise LiveError("服务器返回的跨域策略文本不是 <cross-domain-policy>", "policy")
    return _wire.policy_line_summary(text)


def _await_login(sock, framer, login_frame, deadline, monotonic):
    """发登录帧并等到 `logOK`；返回 (登录消息, 等待期间收到的命令名列表)。"""
    _send(sock, login_frame, "login")
    pending = []
    while True:
        frames = _recv_frames(sock, framer, deadline, "login", monotonic)
        for frame in frames:
            msg = _decode_frame(frame, "login")
            if _session.is_login_ko(msg):
                raise LiveError("服务器返回登录失败/异常信号（%r），立即停止"
                                % (msg.get("_cmd") if isinstance(msg, dict) else None),
                                "login")
            if isinstance(msg, dict) and msg.get("_cmd") == _session.LOGIN_OK_CMD:
                return msg, pending
            name = msg.get("_cmd") if isinstance(msg, dict) else None
            pending.append(str(name))
            if len(pending) > MAX_MESSAGES:
                raise LiveError("登录响应前就收到 %d 条无关消息，已中止" % len(pending),
                                "login")


def _await_response(sock, framer, deadline, monotonic):
    """读到 `13_1` 响应；返回 (响应, 之前收到的命令名列表)。"""
    extra = []
    while True:
        frames = _recv_frames(sock, framer, deadline, "response", monotonic)
        for frame in frames:
            msg = _decode_frame(frame, "response")
            if _session.is_login_ko(msg):
                raise LiveError("服务器返回错误/异常信号，立即停止", "response")
            if isinstance(msg, dict) and msg.get("_cmd") == _readonly.EXPECTED_RESPONSE_CMD:
                return msg, extra
            name = msg.get("_cmd") if isinstance(msg, dict) else None
            extra.append(str(name))
            if len(extra) > MAX_MESSAGES:
                raise LiveError("响应前收到 %d 条无关消息，已中止" % len(extra),
                                "response")


def run_readonly(connect, session, credentials, do_policy=True,
                 login_timeout=DEFAULT_LOGIN_TIMEOUT,
                 response_timeout=DEFAULT_RESPONSE_TIMEOUT,
                 overall_timeout=DEFAULT_OVERALL_TIMEOUT,
                 monotonic=None):
    """执行一次只读上线会话，返回脱敏摘要 dict；失败抛 `LiveError`。

    `connect()`：无参可调用对象，返回已建立（经代理）的 socket 式对象
    （需要 `sendall` / `recv` / `close`）。**本函数不会重试任何一步。**
    """
    monotonic = monotonic or _monotonic
    started = monotonic()
    deadline_all = started + overall_timeout
    stage = "policy" if do_policy else "connect"
    policy_conn = None
    game_conn = None
    try:
        policy_summary = {"skipped": True}
        if do_policy:
            policy_conn = connect()
            _send(policy_conn, _wire.encode_policy_request(), "policy")
            deadline = min(monotonic() + login_timeout, deadline_all)
            policy_summary = _read_policy(policy_conn, deadline, monotonic)
        _close(policy_conn)
        policy_conn = None

        stage = "connect"
        game_conn = connect()
        stage = "login"
        login_frame = _session.build_login_frame(
            session, credentials.zone, credentials.user_name,
            credentials.session_token)
        framer = _wire.DownlinkFramer()
        deadline = min(monotonic() + login_timeout, deadline_all)
        login_msg, login_pending = _await_login(
            game_conn, framer, login_frame, deadline, monotonic)
        login_info = _session.parse_login_ok(login_msg)
        session.set_login_result(login_info["user_id"], credentials.session_token)

        stage = "request"
        plan = _readonly.build_readonly_frame(session)
        _send(game_conn, plan["frame"], "request")

        stage = "response"
        deadline = min(monotonic() + response_timeout, deadline_all)
        response, extra = _await_response(game_conn, framer, deadline, monotonic)
        stage = "validate"
        response_summary = _readonly.validate_response(response)

        return {
            "ok": True,
            "policy": policy_summary,
            "login": {
                "packet_num": 0,
                "frame_len": len(login_frame),
                "pending_cmds": login_pending,
            },
            "request": {
                "cmd": _readonly.READONLY_CMD,
                "msg_id": _readonly.READONLY_MSG_ID,
                "packet_num": plan["packet_num"],
                "seq": plan["seq"],
                "frame_len": len(plan["frame"]),
                "frame_sha256": hashlib.sha256(plan["frame"]).hexdigest(),
            },
            "response": response_summary,
            "response_pending_cmds": extra,
            "elapsed_seconds": round(monotonic() - started, 3),
        }
    except LiveError as exc:
        if not getattr(exc, "stage", None) or exc.stage == "unknown":
            exc.stage = stage
        raise
    except (_readonly.ReadonlyError, _session.SessionError) as exc:
        raise LiveError("%s：%s" % (stage, exc), stage)
    finally:
        _close(policy_conn)
        _close(game_conn)
