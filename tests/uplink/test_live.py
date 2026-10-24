# -*- coding: utf-8 -*-
"""里程碑 3 上线链路的**离线**测试：代理握手字节、下行切帧、脱敏、驱动流程、CLI。

所有连接都是内存里的假 socket（`FakeConn`），**不建任何真实网络连接**；
所有凭据/令牌都是明显伪造的合成值。
"""
import json
import os
import socket
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from uplink import amf3, codec, readonly, seqloader, session  # noqa: E402
from uplink.live import creds, proxy, runner, send_readonly, wire  # noqa: E402

CONSTANTS = seqloader.SeqConstants(2, 653, 471, 1)
FAKE_TOKEN = "00000000-0000-0000-0000-000000000000"
FAKE_CREDS = creds.RuntimeCredentials("示例区服", "00000000", FAKE_TOKEN,
                                      "game.test", 8000, source="test")
POLICY_BYTES = (b'<cross-domain-policy><allow-access-from domain="*" '
                b'to-ports="8000" /></cross-domain-policy>\x00')
LOGOK = {"_cmd": "logOK", "id": 123456789.0, "n": "测试名"}
RESPONSE = {"_cmd": "13_1", "timeless": b"\x00\x01", "weekly": b"",
            "timelessStr": "a", "weeklyStr": ""}


def frame_of(msg):
    body = amf3.encode(msg)
    return struct.pack(">I", len(body) + 1) + b"\x01" + body


def quiet(*_args, **_kwargs):
    return None


class FakeConn(object):
    """内存假连接：recv 按脚本吐数据，脚本空了就抛 `socket.timeout`。"""

    def __init__(self, script=None):
        self.script = list(script or [])
        self.sent = []
        self.closed = False
        self.timeout = None
        self._pending = b""

    def settimeout(self, value):
        self.timeout = value

    def sendall(self, data):
        self.sent.append(bytes(data))

    def recv(self, size):
        while not self._pending and self.script:
            self._pending += self.script.pop(0)
        if not self._pending:
            raise socket.timeout()
        out, self._pending = self._pending[:size], self._pending[size:]
        return out

    def close(self):
        self.closed = True


class FakeClock(object):
    def __init__(self, step=0.5):
        self.value = 0.0
        self.step = step

    def __call__(self):
        self.value += self.step
        return self.value


# ------------------------------ 代理：地址与握手 ------------------------------

def test_parse_proxy_accepts_supported_schemes():
    spec = proxy.parse_proxy("socks5://proxy.invalid:10808")
    assert (spec.scheme, spec.host, spec.port) == ("socks5", "proxy.invalid", 10808)
    assert proxy.parse_proxy("socks5h://proxy.local:1080").scheme == "socks5"
    assert proxy.parse_proxy("http://proxy.invalid:8080").scheme == "http"
    ipv6 = proxy.parse_proxy("http://[::1]:8080")
    assert ipv6.host == "::1" and ipv6.port == 8080


def test_proxy_masked_does_not_leak_host():
    spec = proxy.parse_proxy("socks5://private-proxy.local:1080")
    text = spec.masked() + repr(spec)
    assert "private-proxy" not in text
    assert "1080" in text


def test_parse_proxy_rejects_bad_specs():
    for text in ("", "proxy.invalid:1080", "ftp://host:21", "http://host",
                 "http://host:0", "http://host:70000", "socks5://:1080"):
        try:
            proxy.parse_proxy(text)
        except proxy.ProxyError:
            continue
        raise AssertionError("非法代理地址应报错：%r" % (text,))


def test_http_connect_request_and_response():
    req = proxy.build_http_connect("game.test", 8000)
    assert req.startswith(b"CONNECT game.test:8000 HTTP/1.1\r\n")
    assert proxy.parse_http_connect_response(
        b"HTTP/1.1 200 Connection established\r\n\r\n") == 200
    try:
        proxy.parse_http_connect_response(b"HTTP/1.1 403 Forbidden\r\n\r\n")
    except proxy.ProxyError as exc:
        assert "403" in str(exc)
    else:
        raise AssertionError("非 200 应报错")
    try:
        proxy.parse_http_connect_response(b"garbage\r\n\r\n")
    except proxy.ProxyError:
        pass
    else:
        raise AssertionError("非状态行应报错")


def test_socks5_builders_and_replies():
    assert proxy.build_socks5_greeting() == b"\x05\x01\x00"
    connect = proxy.build_socks5_connect("1.2.3.4", 8000)
    assert connect == b"\x05\x01\x00\x01" + socket.inet_aton("1.2.3.4") \
        + struct.pack(">H", 8000)
    domain = proxy.build_socks5_connect("game.test", 8000)
    assert domain[:5] == b"\x05\x01\x00\x03\x09"
    assert domain[5:14] == b"game.test"
    assert proxy.parse_socks5_method_reply(b"\x05\x00") == (True, 2)
    try:
        proxy.parse_socks5_method_reply(b"\x05\x02")
    except proxy.ProxyError:
        pass
    else:
        raise AssertionError("要求认证应报错")
    assert proxy.parse_socks5_connect_reply(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")[0] == "ok"
    assert proxy.parse_socks5_connect_reply(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00")[0] == "fail"
    assert proxy.parse_socks5_connect_reply(b"\x05\x00")[0] == "need"


def test_open_via_proxy_http_ok():
    fake = FakeConn([b"HTTP/1.1 200 Connection established\r\n\r\n"])
    calls = []

    def factory(address, timeout):
        calls.append(address)
        return fake

    spec = proxy.parse_proxy("http://proxy.invalid:8080")
    got = proxy.open_via_proxy(spec, "game.test", 8000, timeout=5,
                               socket_factory=factory)
    assert got is fake
    assert calls == [("proxy.invalid", 8080)]
    assert fake.sent[0] == proxy.build_http_connect("game.test", 8000)
    assert fake.closed is False


def test_open_via_proxy_http_failure_closes_socket():
    fake = FakeConn([b"HTTP/1.1 403 Forbidden\r\n\r\n"])
    spec = proxy.parse_proxy("http://proxy.invalid:8080")
    try:
        proxy.open_via_proxy(spec, "game.test", 8000, socket_factory=lambda *a: fake)
    except proxy.ProxyError:
        assert fake.closed is True
        return
    raise AssertionError("403 应报错")


def test_open_via_proxy_socks5_ok_and_fail():
    ok = FakeConn([b"\x05\x00", b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00"])
    spec = proxy.parse_proxy("socks5://proxy.invalid:1080")
    got = proxy.open_via_proxy(spec, "game.test", 8000, socket_factory=lambda *a: ok)
    assert got is ok
    assert ok.sent[0] == proxy.build_socks5_greeting()
    assert ok.sent[1] == proxy.build_socks5_connect("game.test", 8000)

    bad = FakeConn([b"\x05\x00", b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00"])
    try:
        proxy.open_via_proxy(spec, "game.test", 8000, socket_factory=lambda *a: bad)
    except proxy.ProxyError as exc:
        assert "拒绝" in str(exc) or "失败" in str(exc)
        assert bad.closed is True
        return
    raise AssertionError("SOCKS5 失败应报错")


# ------------------------------ 下行切帧 ------------------------------

def test_framer_skips_policy_then_frames():
    framer = wire.DownlinkFramer()
    frames = framer.feed(POLICY_BYTES + frame_of(LOGOK))
    assert len(frames) == 1
    flag, body = frames[0]
    assert flag == 1
    assert wire.decode_message(body) == LOGOK
    assert framer.policy_text.startswith("<cross-domain-policy")


def test_framer_incremental_byte_by_byte():
    framer = wire.DownlinkFramer()
    data = POLICY_BYTES + frame_of(LOGOK)
    frames = []
    for index in range(len(data)):
        frames.extend(framer.feed(data[index:index + 1]))
    assert len(frames) == 1
    assert wire.decode_message(frames[0][1]) == LOGOK


def test_framer_handles_no_policy_prefix():
    framer = wire.DownlinkFramer()
    frames = framer.feed(frame_of(LOGOK))
    assert len(frames) == 1
    assert framer.policy_text is None


def test_framer_rejects_bad_lengths():
    for data in (b"\x00\x00\x00\x00",
                 struct.pack(">I", wire.MAX_FRAME + 1)):
        framer = wire.DownlinkFramer()
        try:
            framer.feed(data)
        except wire.WireError:
            continue
        raise AssertionError("非法帧长应报错：%r" % (data,))


def test_decode_message_rejects_trailing_bytes():
    body = amf3.encode({"_cmd": "x"}) + b"\x00"
    try:
        wire.decode_message(body)
    except wire.WireError as exc:
        assert "消费" in str(exc)
        return
    raise AssertionError("多出字节应报错")


def test_policy_summary_is_length_only():
    summary = wire.policy_line_summary(POLICY_BYTES[:-1].decode("latin-1"))
    assert summary == {"len": len(POLICY_BYTES) - 1, "starts_with_policy": True}


# ------------------------------ 凭据 ------------------------------

def test_runtime_credentials_masked_hides_values():
    fake = creds.RuntimeCredentials("区服原值", "账号原值", "令牌原值", "game.test", 8000)
    text = json.dumps(fake.masked(), ensure_ascii=False) + repr(fake)
    for secret in ("区服原值", "账号原值", "令牌原值"):
        assert secret not in text
    assert "game.test:8000" in text


def test_from_prompt_builds_credentials():
    answers = iter(["示例区服", "00000000", "game.test:8000"])
    got = creds.from_prompt(input_fn=lambda _p: next(answers),
                            getpass_fn=lambda _p: FAKE_TOKEN)
    assert got.zone == "示例区服"
    assert got.user_name == "00000000"
    assert got.session_token == FAKE_TOKEN
    assert got.server_host == "game.test" and got.server_port == 8000


def test_from_prompt_rejects_empty():
    answers = iter(["", "", ""])
    try:
        creds.from_prompt(input_fn=lambda _p: next(answers),
                          getpass_fn=lambda _p: "")
    except creds.CredentialError:
        return
    raise AssertionError("空输入应报错")


def test_from_login_capture_missing_file():
    try:
        creds.from_login_capture(os.path.join(ROOT, "tmp", "no-such-capture.pcapng"))
    except creds.CredentialError as exc:
        assert "不存在" in str(exc)
        return
    raise AssertionError("文件不存在应报错")


def test_split_host_port():
    assert proxy.split_host_port("game.test:8000", "目标") == ("game.test", 8000)
    assert proxy.split_host_port("[::1]:8000", "目标") == ("::1", 8000)
    for text in ("game.test", "game.test:abc", "game.test:0"):
        try:
            proxy.split_host_port(text, "目标")
        except proxy.ProxyError:
            continue
        raise AssertionError("非法地址应报错：%r" % (text,))


# ------------------------------ 会话驱动 ------------------------------

def make_factory(scripts):
    conns = []

    def connect():
        index = len(conns)
        conn = FakeConn(scripts[index] if index < len(scripts) else [])
        conns.append(conn)
        return conn

    return connect, conns


def test_runner_happy_path():
    scripts = [
        [POLICY_BYTES],
        [POLICY_BYTES + frame_of(LOGOK), frame_of(RESPONSE)],
    ]
    connect, conns = make_factory(scripts)
    sess = session.FreshSession(CONSTANTS)
    result = runner.run_readonly(connect, sess, FAKE_CREDS, do_policy=True,
                                 login_timeout=5, response_timeout=5,
                                 overall_timeout=30)
    assert result["ok"] is True
    assert result["request"]["packet_num"] == 79
    assert result["request"]["cmd"] == "13_1"
    assert result["response"]["sizes"] == {"timeless": 2, "weekly": 0,
                                          "timelessStr": 1, "weeklyStr": 0}
    assert conns[0].sent == [wire.POLICY_REQUEST]
    assert len(conns[1].sent) == 2
    login_frames = list(codec.iter_frames(conns[1].sent[0]))
    _off, login_packet_num, login_payload = login_frames[0]
    login_info = codec.parse_payload(login_payload)
    assert login_packet_num == 0
    assert login_info["login"] == [FAKE_CREDS.zone, FAKE_CREDS.user_name,
                                   FAKE_CREDS.session_token]
    request_frames = list(codec.iter_frames(conns[1].sent[1]))
    _off, request_packet_num, request_payload = request_frames[0]
    request_info = codec.parse_payload(request_payload)
    assert request_packet_num == 79
    assert request_info["cmd"] == "13_1"
    assert all(conn.closed for conn in conns)


def test_runner_stops_on_logko_without_sending_request():
    scripts = [
        [POLICY_BYTES],
        [frame_of({"_cmd": "logKO"})],
    ]
    connect, conns = make_factory(scripts)
    sess = session.FreshSession(CONSTANTS)
    try:
        runner.run_readonly(connect, sess, FAKE_CREDS, do_policy=True,
                            login_timeout=5, response_timeout=5)
    except runner.LiveError as exc:
        assert exc.stage == "login"
    else:
        raise AssertionError("logKO 应中止")
    assert len(conns[1].sent) == 1          # 只发了登录帧
    assert all(conn.closed for conn in conns)


def test_runner_times_out_without_retry():
    connect, conns = make_factory([[]])
    sess = session.FreshSession(CONSTANTS)
    try:
        runner.run_readonly(connect, sess, FAKE_CREDS, do_policy=False,
                            login_timeout=1.0, overall_timeout=10,
                            monotonic=FakeClock())
    except runner.LiveError as exc:
        assert exc.stage == "login"
        assert "超时" in str(exc)
    else:
        raise AssertionError("没有下行时应超时")
    assert len(conns) == 1
    assert conns[0].closed is True


def test_runner_rejects_non_amf3_frame():
    body = amf3.encode({"_cmd": "x"})
    bad_frame = struct.pack(">I", len(body) + 1) + b"\x00" + body
    connect, conns = make_factory([[bad_frame]])
    sess = session.FreshSession(CONSTANTS)
    try:
        runner.run_readonly(connect, sess, FAKE_CREDS, do_policy=False,
                            login_timeout=5, response_timeout=5)
    except runner.LiveError as exc:
        assert exc.stage == "login"
        assert "非 AMF3" in str(exc)
    else:
        raise AssertionError("非 AMF3 帧应中止")
    assert conns[0].closed is True


# ------------------------------ CLI / 确认闸门 ------------------------------

def patch_constants(monkeypatch):
    monkeypatch.setattr(send_readonly._seqloader, "load_constants",
                        lambda swf_path=None: CONSTANTS)


def patch_dump_root(monkeypatch, tmp_path):
    """把 dump 的「工作树根」临时指到 pytest 的临时目录（真实的只允许 tmp/ 下）。"""
    monkeypatch.setattr(send_readonly, "ROOT", str(tmp_path))


def test_require_confirmation_gate():
    assert send_readonly.require_confirmation(
        input_fn=lambda _p: "发", output_fn=quiet) is True
    assert send_readonly.require_confirmation(
        input_fn=lambda _p: " 发 ", output_fn=quiet) is True
    assert send_readonly.require_confirmation(
        input_fn=lambda _p: "好", output_fn=quiet) is False

    def eof(_prompt):
        raise EOFError()

    assert send_readonly.require_confirmation(input_fn=eof, output_fn=quiet) is False


def test_main_dry_run_writes_sanitized_dump(tmp_path, monkeypatch):
    patch_constants(monkeypatch)
    patch_dump_root(monkeypatch, tmp_path)
    lines = []
    rc = send_readonly.main(["--seed", "1700000000", "--dump-dir", str(tmp_path)],
                            output_fn=lines.append)
    assert rc == send_readonly.EXIT_OK
    text = "\n".join(lines)
    assert "演练通过" in text and "不联网" in text
    dumps = list(tmp_path.glob("*-readonly.json"))
    assert len(dumps) == 1
    payload = json.loads(dumps[0].read_text(encoding="utf-8"))
    assert payload["mode"] == "dry-run"
    assert payload["constants"]["num2"] == 653
    assert payload["request"]["packet_num"] == 79
    assert payload["request"]["frame_hex"].startswith("00000035")
    assert payload["request"]["encrypt_roundtrip"] is True
    assert payload["login_frame"]["packet_num"] == 0


def test_main_conflicting_flags_refused(monkeypatch):
    patch_constants(monkeypatch)
    rc = send_readonly.main(["--live", "--dry-run"], output_fn=quiet)
    assert rc == send_readonly.EXIT_REFUSED


def test_main_live_requires_proxy_and_never_connects(tmp_path, monkeypatch):
    patch_constants(monkeypatch)

    def boom(*_a, **_k):
        raise AssertionError("不应建立任何连接")

    monkeypatch.setattr(send_readonly._proxy, "open_via_proxy", boom)
    rc = send_readonly.main(["--live", "--dump-dir", str(tmp_path)],
                            output_fn=quiet)
    assert rc == send_readonly.EXIT_REFUSED


def test_main_live_cancel_before_connecting(tmp_path, monkeypatch):
    patch_constants(monkeypatch)
    patch_dump_root(monkeypatch, tmp_path)

    def boom(*_a, **_k):
        raise AssertionError("取消后不应建立任何连接")

    monkeypatch.setattr(send_readonly._proxy, "open_via_proxy", boom)
    monkeypatch.setattr(send_readonly.getpass, "getpass",
                        lambda _prompt: FAKE_TOKEN)
    argv = ["--live", "--proxy", "socks5://proxy.invalid:1080",
            "--server", "game.test:8000", "--zone", "示例区服",
            "--account", "00000000", "--dump-dir", str(tmp_path)]
    rc = send_readonly.main(argv, input_fn=lambda _p: "取消", output_fn=quiet)
    assert rc == send_readonly.EXIT_REFUSED


def test_main_live_simulated_success(tmp_path, monkeypatch):
    patch_constants(monkeypatch)
    patch_dump_root(monkeypatch, tmp_path)
    conns = [
        FakeConn([POLICY_BYTES]),
        FakeConn([POLICY_BYTES + frame_of(LOGOK), frame_of(RESPONSE)]),
    ]

    def fake_open(_spec, _host, _port, timeout=None):
        return conns.pop(0)

    monkeypatch.setattr(send_readonly._proxy, "open_via_proxy", fake_open)
    monkeypatch.setattr(send_readonly.getpass, "getpass",
                        lambda _prompt: FAKE_TOKEN)
    argv = ["--live", "--proxy", "socks5://proxy.invalid:1080",
            "--server", "game.test:8000", "--zone", "示例区服",
            "--account", "00000000", "--dump-dir", str(tmp_path)]
    lines = []
    rc = send_readonly.main(argv, input_fn=lambda _p: "发",
                            output_fn=lines.append)
    assert rc == send_readonly.EXIT_OK
    text = "\n".join(lines)
    assert "结构正确" in text
    dumps = list(tmp_path.glob("*-readonly.json"))
    assert len(dumps) == 1
    payload = json.loads(dumps[0].read_text(encoding="utf-8"))
    assert payload["mode"] == "live" and payload["ok"] is True
    assert payload["session"]["request"]["packet_num"] == 79
    text = json.dumps(payload, ensure_ascii=False)
    assert FAKE_TOKEN not in text
    assert FAKE_CREDS.user_name not in text


def test_main_live_failure_dump(tmp_path, monkeypatch):
    patch_constants(monkeypatch)
    patch_dump_root(monkeypatch, tmp_path)
    conns = [
        FakeConn([POLICY_BYTES]),
        FakeConn([frame_of({"_cmd": "logKO"})]),
    ]
    monkeypatch.setattr(send_readonly._proxy, "open_via_proxy",
                        lambda *_a, **_k: conns.pop(0))
    monkeypatch.setattr(send_readonly.getpass, "getpass",
                        lambda _prompt: FAKE_TOKEN)
    argv = ["--live", "--proxy", "socks5://proxy.invalid:1080",
            "--server", "game.test:8000", "--zone", "示例区服",
            "--account", "00000000", "--dump-dir", str(tmp_path)]
    rc = send_readonly.main(argv, input_fn=lambda _p: "发", output_fn=quiet)
    assert rc == send_readonly.EXIT_LIVE_FAILED
    payload = json.loads(list(tmp_path.glob("*-readonly.json"))[0]
                         .read_text(encoding="utf-8"))
    assert payload["ok"] is False
    assert payload["stage"] == "login"


def test_resolve_dump_dir_rejects_outside_worktree(tmp_path):
    try:
        send_readonly.resolve_dump_dir(str(tmp_path))
    except send_readonly.CliError:
        return
    raise AssertionError("工作树外的 dump 目录应被拒绝")
