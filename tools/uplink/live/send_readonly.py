# -*- coding: utf-8 -*-
"""里程碑 3B 上线脚本：小号 + 代理，握手后发**一条只读请求**，读响应再断开。

⚠️ 纪律（违反即失败）：

* **默认只做离线演练**，不建任何 socket；真正上线必须显式 `--live`，
  并且在打印计划后**由使用者本人输入「发」确认**才继续；
* 凭据/代理地址/服务器地址全部运行时提供，**不写进代码、不打印原文、不落盘**；
* 只发这一条只读请求；任何异常/非预期结构立刻断开，**不重试、不换参数重连**；
* 输出与 dump 都是脱敏摘要（命令名、长度、sha256），不含账号 id/昵称/会话 GUID/令牌/代理地址。

用法（详见 `docs/research/2026-10-24-里程碑3-只读上线请求-报告.md`）：

    # 1) 离线演练（不联网，随便跑）
    python tools/uplink/live/send_readonly.py

    # 2) 真正上线（使用者本人运行；推荐先用 pktmon 抓一份全新登录抓包）
    python tools/uplink/live/send_readonly.py --live --proxy socks5://<代理主机>:<端口> \\
        --login-capture "C:/.../roster-日期-时间.pcapng"

    # 3) 手工输入凭据（令牌用 getpass 输入）
    python tools/uplink/live/send_readonly.py --live --proxy http://<代理主机>:<端口> \\
        --server 游戏服务器IP:8000
"""
import argparse
import getpass
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(os.path.dirname(HERE))
ROOT = os.path.dirname(TOOLS)
for _path in (ROOT, TOOLS):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from uplink import codec as _codec                 # noqa: E402
from uplink import readonly as _readonly           # noqa: E402
from uplink import seqloader as _seqloader         # noqa: E402
from uplink import session as _session             # noqa: E402
from uplink.live import creds as _creds            # noqa: E402
from uplink.live import proxy as _proxy            # noqa: E402
from uplink.live import runner as _runner          # noqa: E402

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_REFUSED = 2
EXIT_LIVE_FAILED = 3

DRY_RUN_SEED = 1700000000          # 离线演练固定的「首次 getMyNextSeq 秒」，便于复现
DEFAULT_DUMP_DIR = os.path.join(ROOT, "tmp", "uplink-live")


class CliError(Exception):
    """命令行/配置错误（联网前就拒绝）。"""


# ------------------------------ 公共小工具 ------------------------------

def _timestamp():
    return time.strftime("%Y%m%d-%H%M%S", time.localtime())


def resolve_dump_dir(path=None):
    """dump 只允许写在本工作树的 `tmp/` 下（任务要求：只在本工作树读写）。"""
    target = path or DEFAULT_DUMP_DIR
    target = os.path.realpath(os.path.abspath(target))
    root = os.path.realpath(ROOT)
    try:
        inside = os.path.commonpath([root, target]) == root
    except ValueError:                                  # 不同盘符
        inside = False
    if not inside:
        raise CliError("dump 目录必须在工作树 %s 内（实际 %s）" % (root, target))
    return target


def write_dump(payload, dump_dir=None):
    """把脱敏摘要写到 `tmp/uplink-live/`，返回路径。调用方保证 payload 无凭据原文。"""
    directory = resolve_dump_dir(dump_dir)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "%s-readonly.json" % _timestamp())
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    return path


def require_confirmation(input_fn=None, output_fn=None):
    """使用者本人确认闸门：只有原文输入「发」才返回 True。"""
    input_fn = input_fn or input
    output_fn = output_fn or print
    output_fn("")
    output_fn("即将真实连接服务器，并只发一条只读请求（13_1）。")
    output_fn("确认请只输入「发」再回车；其它任何输入都视为取消。")
    try:
        answer = input_fn("> ")
    except EOFError:
        return False
    return (answer or "").strip() == "发"


# ------------------------------ 离线演练 ------------------------------

def build_dry_run(constants, seed=DRY_RUN_SEED):
    """不联网，把登录帧 + 只读请求帧全部组出来并做自检，返回脱敏计划 dict。"""
    session = _session.FreshSession(constants, clock=lambda: seed)
    fake = _session.dry_run_credentials()
    login_frame = _session.build_login_frame(
        session, fake["zone"], fake["user_name"], fake["session_token"])
    const = session.set_login_result(fake["user_id"], fake["session_token"])
    plan = _readonly.build_readonly_frame(session)

    # 自检 1：登录帧读回
    login_frames = list(_codec.iter_frames(login_frame))
    if len(login_frames) != 1:
        raise CliError("登录帧自检失败：切出 %d 帧" % len(login_frames))
    login_packet_num, login_payload = login_frames[0][1], login_frames[0][2]
    login_info = _codec.parse_payload(login_payload)
    if login_info.get("cmdNo") != _codec.CMD_LOGIN:
        raise CliError("登录帧自检失败：cmdNo=%r" % login_info.get("cmdNo"))
    if login_info.get("login") != [fake["zone"], fake["user_name"], fake["session_token"]]:
        raise CliError("登录帧自检失败：3 个 writeUTF 读回不一致")
    if login_packet_num != 0:
        raise CliError("登录帧自检失败：packetNum=%d" % login_packet_num)

    # 自检 2：只读请求帧读回 + 加密往返
    request_check = _readonly.parse_request_frame(plan["frame"])
    request_info = _codec.parse_payload(plan["payload"])
    plain = request_info["params_plain"]
    cipher = request_info["params_cipher"]
    if _codec.decrypt_params(plan["seq"], cipher) != plain:
        raise CliError("只读请求自检失败：解密结果与明文不一致")
    if _codec.encrypt_params(plan["seq"], plain) != cipher:
        raise CliError("只读请求自检失败：重新加密结果与抓包形式不一致")

    return {
        "mode": "dry-run",
        "synthetic_credentials": {
            "note": "以下全是合成假值，仅用于演练，与任何真实账号无关",
            "zone": fake["zone"],
            "user_name": fake["user_name"],
            "session_token": fake["session_token"],
            "user_id": fake["user_id"],
        },
        "constants": {
            "num1": constants.num1, "num2": constants.num2,
            "num3": constants.num3, "num4": constants.num4,
            "source_swf": constants.swf, "blob_len": constants.blob_len,
        },
        "login_frame": {
            "packet_num": login_packet_num,
            "frame_len": len(login_frame),
            "frame_hex": login_frame.hex(),
            "string_lens": [len(fake["zone"]), len(fake["user_name"]),
                            len(fake["session_token"])],
        },
        "packet_const": const,
        "request": {
            "cmd": _readonly.READONLY_CMD,
            "msg_id": _readonly.READONLY_MSG_ID,
            "packet_num": plan["packet_num"],
            "seq": plan["seq"],
            "frame_len": len(plan["frame"]),
            "frame_hex": plan["frame"].hex(),
            "plain_len": plan["plain_len"],
            "member_order": request_check["member_order"],
            "encrypt_roundtrip": True,
        },
        "ext_seq_seed": session.ext_seq_seed,
        "expected_response": _readonly.expected_response_text(),
    }


def print_dry_run(result, output_fn=None):
    output_fn = output_fn or print
    const = result["constants"]
    login = result["login_frame"]
    req = result["request"]
    output_fn("=== 里程碑 3 离线演练（不联网）===")
    output_fn("资源常量：num1=%d num2=%d num3=%d num4=%d（来源 %s，内嵌 shader %s 字节）"
              % (const["num1"], const["num2"], const["num3"], const["num4"],
                 const["source_swf"] or "未记录",
                 const["blob_len"] if const["blob_len"] is not None else "未知"))
    output_fn("合成凭据：区服名 %d 字、账号名 %d 字、令牌 %d 字（均为假值，仅演练）"
              % tuple(login["string_lens"]))
    output_fn("登录帧：packetNum=%d，帧长 %d 字节（本帧含合成凭据，故只打印结构）"
              % (login["packet_num"], login["frame_len"]))
    output_fn("每会话常量（用合成 user_id 演示）：%d" % result["packet_const"])
    output_fn("只读请求：%s（msgId=%d）packetNum=%d seq=%d 帧长 %d 字节"
              % (req["cmd"], req["msg_id"], req["packet_num"], req["seq"],
                 req["frame_len"]))
    output_fn("  帧字节：%s" % req["frame_hex"])
    output_fn("  自检：读回一致、成员顺序 %s、加密→解密往返一致"
              % (req["member_order"],))
    output_fn("  ext_seq 种子：%d（演练固定值）" % result["ext_seq_seed"])
    output_fn("预期响应：%s" % result["expected_response"])
    output_fn("=> 演练通过。真正上线请加 --live，并提供 --proxy 与运行时凭据。")


# ------------------------------ 上线 ------------------------------

def _load_credentials(args, input_fn=None):
    input_fn = input_fn or input
    if args.login_capture:
        return _creds.from_login_capture(args.login_capture)
    try:
        zone = args.zone or (input_fn("区服名（登录服务器列表里那一串，如 470 XXX）：") or "").strip()
        account = args.account or (input_fn("账号名：") or "").strip()
        token = (getpass.getpass("会话令牌（登录 HTTP 流程拿到的 GUID；输入不回显）：") or "").strip()
        server = args.server or (input_fn("游戏服务器 主机:端口：") or "").strip()
    except EOFError:
        raise _creds.CredentialError("当前不是交互环境，拿不到凭据；请改用 --login-capture")
    if not zone or not account or not token:
        raise _creds.CredentialError("区服名/账号名/会话令牌都不能为空")
    host, port = _proxy.split_host_port(server, "游戏服务器")
    return _creds.RuntimeCredentials(zone, account, token, host, port,
                                     source="prompt"), None


def run_live(args, constants, input_fn=None, output_fn=None):
    output_fn = output_fn or print
    if not args.proxy:
        raise CliError("--live 必须提供 --proxy（游戏连接必须走代理）")
    proxy_spec = _proxy.parse_proxy(args.proxy)
    credentials, info = _load_credentials(args, input_fn=input_fn)
    session = _session.FreshSession(constants)

    output_fn("=== 上线计划（只读，一条请求）===")
    output_fn("代理：%s" % proxy_spec.masked())
    output_fn("游戏服务器：%s" % credentials.masked()["server"])
    output_fn("凭据来源：%s（区服名 %d 字 / 账号名 %d 字 / 令牌 %d 字，不显示原文）"
              % (credentials.source, len(credentials.zone),
                 len(credentials.user_name), len(credentials.session_token)))
    if info:
        output_fn("登录抓包核验：登录帧 packetNum=%d、帧长 %d 字节、重建与抓包逐字节一致"
                  % (info["packet_num"], info["frame_len"]))
    output_fn("将执行：取跨域策略 → 登录（packetNum=0）→ 一条 %s 只读请求（packetNum=79）"
              "→ 读响应 → 断开；异常即停、不重试。" % _readonly.READONLY_CMD)

    if not require_confirmation(input_fn=input_fn, output_fn=output_fn):
        output_fn("已取消：没有建立任何网络连接。")
        return EXIT_REFUSED

    def connect():
        return _proxy.open_via_proxy(
            proxy_spec, credentials.server_host, credentials.server_port,
            timeout=args.timeout)

    try:
        summary = _runner.run_readonly(
            connect, session, credentials, do_policy=not args.no_policy,
            login_timeout=args.timeout, response_timeout=args.timeout,
            overall_timeout=max(60.0, args.timeout * 4))
    except _runner.LiveError as exc:
        output_fn("上线失败（停在 %s）：%s" % (exc.stage, exc))
        output_fn("按纪律已停止，没有重试/重连。请把上面的阶段与现象如实记录。")
        payload = {
            "mode": "live",
            "ok": False,
            "stage": exc.stage,
            "error": str(exc),
            "constants": {"num1": constants.num1, "num2": constants.num2,
                          "num3": constants.num3, "num4": constants.num4},
            "proxy": proxy_spec.masked(),
            "credentials": credentials.masked(),
            "utc_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        path = write_dump(payload, args.dump_dir)
        output_fn("脱敏摘要：%s" % path)
        return EXIT_LIVE_FAILED

    payload = {
        "mode": "live",
        "ok": True,
        "constants": {"num1": constants.num1, "num2": constants.num2,
                      "num3": constants.num3, "num4": constants.num4,
                      "source_swf": constants.swf},
        "proxy": proxy_spec.masked(),
        "credentials": credentials.masked(),
        "session": summary,
        "utc_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    path = write_dump(payload, args.dump_dir)
    output_fn("=== 上线结果 ===")
    output_fn("策略文件：%s" % ("已取到（%d 字节）" % summary["policy"]["len"]
                              if "len" in summary["policy"] else "跳过"))
    output_fn("登录：已收到 logOK（等待期间其它消息 %d 条）"
              % len(summary["login"]["pending_cmds"]))
    output_fn("请求：%s packetNum=%d seq=%d 帧长 %d 字节（sha256 %s…）"
              % (summary["request"]["cmd"], summary["request"]["packet_num"],
                 summary["request"]["seq"], summary["request"]["frame_len"],
                 summary["request"]["frame_sha256"][:12]))
    response = summary["response"]
    output_fn("响应：_cmd=%r，结构正确；成员长度 %s"
              % (response.get("cmd"), response.get("sizes")))
    output_fn("其它消息：%s" % (summary["response_pending_cmds"] or "无"))
    output_fn("耗时 %.3f 秒；已断开连接（只发了一条只读请求）"
              % summary["elapsed_seconds"])
    output_fn("脱敏摘要：%s" % path)
    output_fn("=> 若上面显示结构正确，里程碑 3B 通过；否则按失败记录，不重试。")
    return EXIT_OK


# ------------------------------ 入口 ------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        description="里程碑 3B：小号走代理发一条只读请求（默认离线演练，--live 才联网）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="默认不联网；--live 需要使用者本人在场输入「发」确认。")
    parser.add_argument("--live", action="store_true",
                        help="真正连接服务器发包（需要使用者本人确认）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只做离线演练（默认行为）")
    parser.add_argument("--proxy", metavar="SPEC",
                        help="代理地址，如 socks5://代理主机:端口 或 http://代理主机:端口")
    parser.add_argument("--login-capture", metavar="PCAP",
                        help="全新登录抓包（从里面取区服名/账号名/会话令牌/服务器地址）")
    parser.add_argument("--server", metavar="HOST:PORT",
                        help="游戏服务器地址（手工模式用）")
    parser.add_argument("--zone", help="区服名（手工模式用；不给就交互输入）")
    parser.add_argument("--account", help="账号名（手工模式用；不给就交互输入）")
    parser.add_argument("--no-policy", action="store_true",
                        help="不取 Flash 跨域策略文件（默认会像真实客户端一样先取）")
    parser.add_argument("--constants-swf", metavar="SWF",
                        help="指定 socketserver SWF（默认取缓存里版本最新的一份）")
    parser.add_argument("--timeout", type=float, default=20.0,
                        help="登录/响应的单步超时秒数（默认 20）")
    parser.add_argument("--dump-dir", metavar="DIR",
                        help="脱敏摘要写到哪个目录（必须在本工作树内，默认 tmp/uplink-live）")
    parser.add_argument("--seed", type=int, default=DRY_RUN_SEED,
                        help="离线演练用的 ext_seq 时间种子（默认 %d）" % DRY_RUN_SEED)
    return parser


def main(argv=None, input_fn=None, output_fn=None):
    output_fn = output_fn or print
    args = build_parser().parse_args(argv)
    if args.live and args.dry_run:
        output_fn("--live 与 --dry-run 不能同时给。")
        return EXIT_REFUSED
    if args.timeout <= 0:
        output_fn("--timeout 必须是正数。")
        return EXIT_REFUSED
    try:
        constants = _seqloader.load_constants(swf_path=args.constants_swf)
    except _seqloader.SeqLoaderError as exc:
        output_fn("资源常量不可用：%s" % exc)
        output_fn("（需要主仓库 cache/play/library 里的 socketserver SWF；离线演练也要它。）")
        return EXIT_REFUSED
    if not args.live:
        result = build_dry_run(constants, seed=args.seed)
        print_dry_run(result, output_fn=output_fn)
        path = write_dump(result, args.dump_dir)
        output_fn("演练摘要：%s" % path)
        return EXIT_OK
    try:
        return run_live(args, constants, input_fn=input_fn, output_fn=output_fn)
    except (_proxy.ProxyError, _creds.CredentialError, CliError) as exc:
        output_fn("未联网即拒绝：%s" % exc)
        return EXIT_REFUSED
    except KeyboardInterrupt:
        output_fn("已中断（没有重试）。")
        return EXIT_ERROR
    except Exception as exc:                        # noqa: BLE001  兜底：不打印可能含地址的原始信息
        output_fn("上线异常（已停止，未重试）：%s" % type(exc).__name__)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
