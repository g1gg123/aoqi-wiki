# -*- coding: utf-8 -*-
"""全新会话的会话参数生成（里程碑 3A）——全部按客户端真实逻辑现场算，不从旧抓包取常量。

* `num1..num4`：由 `seqloader` 从资源 SWF 的 Pixel Bender 核心里解出（固定常量）。
* `packetNum`：初值 255 → 登录帧 0 → 第二帧 79（`MsgSeq._isFirstTime`）→
  之后 `next = int(2 * prev + const)`（`>= 2^31-1` 时改成 `v % 1047483647 + 1`）。
  每会话常量 `const = myUserId % num2 + hash(sessionId) % num3`，其中
  `myUserId` 取自服务器登录响应 `logOK` 的 `id`，`sessionId` 就是登录帧第 3 个
  `writeUTF`（登录 HTTP 流程拿到的会话令牌）。
* `ext_seq`：`getMyNextSeq(prev)`；每条 msgId 链第一次调用 `prev=0`，base=72，
  低 2 位与高 3 位来自全局 Park-Miller PRNG，**种子 = 第一次调用时的 Unix 秒**
  （客户端 `new Date()` → `srand`）。全局 PRNG 每调用一次推进 3 步。

本模块不联网、不写文件；临时调试信息不含账号/令牌（`summary()` 默认不输出常量）。
Python 3.8 兼容。
"""
import time

try:                                        # 作为包导入（tests/uplink 走这里）
    from . import codec as _codec
    from . import seq as _seq
    from . import seqloader as _seqloader
except ImportError:                         # 直接当脚本跑（tools/uplink 在 sys.path 上）
    import codec as _codec
    import seq as _seq
    import seqloader as _seqloader


class SessionError(Exception):
    """会话参数生成错误（中文原因）。"""


LOGIN_OK_CMD = "logOK"
LOGIN_KO_CMD = "logKO"


def as3_mod(a, b):
    """AS3（C 语义）的 `%`：结果符号跟被除数一致，向零截断。"""
    a = int(a)
    b = int(b)
    if b == 0:
        raise SessionError("模数不能是 0")
    q = abs(a) // abs(b)
    if (a < 0) != (b < 0):
        q = -q
    return a - q * b


def derive_packet_const(user_id, session_id, num2, num3):
    """`const = myUserId % num2 + hash(sessionId) % num3`（与 `MsgSeq.next` 同语义）。

    `hash` 是 Java 风格 `31*h + charCodeAt` 的 32 位有符号结果（`seq.java_hash`），
    `%` 按 AS3 的截断取模（`as3_mod`），所以结果可能为负。
    """
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        raise SessionError("user_id 必须是整数")
    if user_id <= 0:
        raise SessionError("user_id 必须大于 0（客户端 genPacketNum 只在 >0 时才用它）")
    if not isinstance(session_id, str) or not session_id:
        raise SessionError("session_id 必须是非空字符串")
    if isinstance(num2, bool) or not isinstance(num2, int) or num2 <= 0:
        raise SessionError("num2 必须是正整数")
    if isinstance(num3, bool) or not isinstance(num3, int) or num3 <= 0:
        raise SessionError("num3 必须是正整数")
    return as3_mod(user_id, num2) + as3_mod(_seq.java_hash(session_id), num3)


def parse_login_ok(msg):
    """从下行 `logOK` 消息里取会话需要的用户 id（以及账号名，调用方不应打印）。

    返回 `{"user_id": int, "user_name": str}`；结构不符抛 `SessionError`（中文原因）。
    """
    if not isinstance(msg, dict):
        raise SessionError("登录响应不是对象")
    if msg.get("_cmd") != LOGIN_OK_CMD:
        raise SessionError("登录响应命令是 %r，不是 %r" % (msg.get("_cmd"), LOGIN_OK_CMD))
    raw_id = msg.get("id")
    if isinstance(raw_id, bool) or not isinstance(raw_id, (int, float)):
        raise SessionError("登录响应缺少数字 id")
    if isinstance(raw_id, float):
        if not raw_id.is_integer():
            raise SessionError("登录响应 id 不是整数（%r）" % raw_id)
        raw_id = int(raw_id)
    if raw_id <= 0:
        raise SessionError("登录响应 id 必须大于 0（实际 %d）" % raw_id)
    name = msg.get("n")
    if not isinstance(name, str) or not name:
        raise SessionError("登录响应缺少账号名 n")
    return {"user_id": int(raw_id), "user_name": name}


def is_login_ko(msg):
    """下行消息是否是登录失败 / 异常信号（异常即停用）。"""
    if not isinstance(msg, dict):
        return False
    if msg.get("_cmd") == LOGIN_KO_CMD:
        return True
    for key in ("err", "error"):
        if msg.get(key):
            return True
    return False


class FreshSession(object):
    """一个全新客户端会话的**参数状态机**（不联网；串行推进）。

    `clock` 默认 `lambda: int(time.time())`，返回「现在」的 Unix 秒。测试可注入固定时钟。
    """

    __slots__ = ("constants", "clock", "_gen", "_session_id", "_ext", "_ext_seed")

    def __init__(self, constants=None, clock=None):
        if constants is None:
            constants = _seqloader.load_constants()
        if not isinstance(constants, _seqloader.SeqConstants):
            raise SessionError("constants 必须是 seqloader.SeqConstants")
        self.constants = constants
        self.clock = clock or (lambda: int(time.time()))
        # const 要等登录响应里的用户 id，所以先给 None；PacketNumGenerator 到递推时才检查
        self._gen = _seq.PacketNumGenerator(user_id=0, const=None,
                                            num1=constants.num1,
                                            num4=constants.num4,
                                            fresh_session=True)
        self._session_id = None
        self._ext = None
        self._ext_seed = None

    # ------------------------------ packetNum ------------------------------

    @property
    def const(self):
        return self._gen.const

    def next_packet_num(self):
        """推进一帧，返回该帧的 packetNum（登录帧 0、第二帧 79、之后走递推）。"""
        return self._gen.next()

    def set_login_result(self, user_id, session_id):
        """登录成功后填 `myUserId` 与 `sessionId`，并算好每会话常量。"""
        if self._gen.const is not None:
            raise SessionError("登录结果只能设置一次")
        session_id = session_id if isinstance(session_id, str) else None
        if not session_id:
            raise SessionError("session_id 必须是非空字符串")
        const = derive_packet_const(user_id, session_id,
                                    self.constants.num2, self.constants.num3)
        self._session_id = session_id
        self._gen.user_id = int(user_id)
        self._gen.const = const
        return const

    # ------------------------------ ext_seq ------------------------------

    @property
    def ext_seq_seed(self):
        """第一次 `getMyNextSeq` 用的时间种子（调用过 ext_seq 后才有值）。"""
        return self._ext_seed

    def ext_seq(self, msg_id):
        """推进并返回一条 msgId 链的下一个 ext_seq（首次调用时按当前秒播种 PRNG）。"""
        if self._ext is None:
            seed = int(self.clock())
            if seed < 0:
                raise SessionError("时间种子的秒数不能是负数（%d）" % seed)
            self._ext_seed = seed
            self._ext = _seq.ExtSeqGenerator(seed=seed)
        return self._ext.next(int(msg_id), self._gen.user_id)

    # ------------------------------ 摘要 ------------------------------

    def summary(self, include_const=False):
        """给 dry-run/日志用的脱敏摘要（默认不含每会话常量）。"""
        out = {
            "num1": self.constants.num1,
            "num2": self.constants.num2,
            "num3": self.constants.num3,
            "num4": self.constants.num4,
            "packet_num_state": self._gen.packet_num,
            "first_time_pending": self._gen.first_time,
            "login_result_set": self._gen.const is not None,
        }
        if self._ext_seed is not None:
            out["ext_seq_seed"] = self._ext_seed
        if include_const:
            out["const"] = self._gen.const
        return out


def build_login_frame(session, zone, user_name, session_token):
    """组登录帧（整帧字节）。`session` 必须是**还没发过帧**的全新会话（packetNum=0）。"""
    if not isinstance(session, FreshSession):
        raise SessionError("session 必须是 FreshSession")
    payload = _codec.build_login_payload(zone, user_name, session_token)
    packet_num = session.next_packet_num()
    if packet_num != 0:
        raise SessionError("全新会话的登录帧 packetNum 应是 0，实际 %d" % packet_num)
    return _codec.encode_frame(packet_num, payload)


def dry_run_credentials():
    """dry-run 用的**合成**凭据（明显是假的；不含任何真实账号/令牌）。"""
    return {
        "zone": "示例区服",
        "user_name": "00000000",
        "session_token": "00000000-0000-0000-0000-000000000000",
        "user_id": 123456789,
    }
