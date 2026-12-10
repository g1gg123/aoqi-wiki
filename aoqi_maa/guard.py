# -*- coding: utf-8 -*-
"""硬编码安全护栏：权限三档、消费黑名单、熔断器与急停。

设计要点（见 docs/superpowers/specs/2026-12-10-air奥奇-maa-agent后台自动对战-design.md §7）：
- 本模块是**不可绕过**的执行层护栏：控制器与上层 Agent 只能调用检查，
  不能修改护栏内部状态来绕过（重置类方法只用于人工确认后的显式恢复）；
- 急停只认哨兵文件（默认 output/maa_agent/STOP）与内存标志，
  **不绑定全局键盘热键**，避免干扰用户前台办公；
- 命中消费黑名单后进入 PAUSED_NEEDS_HUMAN，后续一切写操作被拒绝，
  必须由人工调用 resume() 显式恢复。
"""
import os
from enum import Enum


class PermissionMode(str, Enum):
    """权限档位。三档从严到宽：observe < semi_auto < full_auto。"""

    OBSERVE = "observe"
    SEMI_AUTO = "semi_auto"
    FULL_AUTO = "full_auto"


class GuardState(str, Enum):
    """护栏运行状态。优先级：STOPPED > TRIPPED > PAUSED_NEEDS_HUMAN > RUNNING。"""

    RUNNING = "running"
    PAUSED_NEEDS_HUMAN = "paused_needs_human"
    TRIPPED = "tripped"
    STOPPED = "stopped"


# 消费黑名单：OCR 文本命中任意词条（子串匹配）即触发 PAUSED_NEEDS_HUMAN。
CONSUME_BLACKLIST = (
    "钻石", "购买", "消耗", "花费", "确定购买", "充值", "解锁", "元宝", "点券",
)

# 已知操作名。读操作在 paused/tripped 时仍放行（方便人工看现场），
# 写操作受权限档位与熔断约束；STOPPED 时一切操作都阻断。
READ_OPS = frozenset({"screencap", "view_defend"})
WRITE_OPS = frozenset({"click", "input_text", "import_formation", "start_battle"})
KNOWN_OPS = READ_OPS | WRITE_OPS

# 硬上限：单次运行最多打多少场（规格给定，任何配置不得超过）。
MAX_BATTLES_PER_RUN_HARD_CAP = 20

DEFAULT_STOP_FILE = os.path.join("output", "maa_agent", "STOP")


class GuardBlockedError(Exception):
    """护栏拒绝执行时抛出。reason_code 是稳定的机器可读原因。"""

    def __init__(self, reason_code, message):
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


class SafetyGuard(object):
    """安全护栏。构造参数即熔断配额，超硬上限时构造期就报错。"""

    def __init__(
        self,
        mode=PermissionMode.SEMI_AUTO,
        max_battles_per_run=5,
        max_consecutive_losses=2,
        max_consecutive_ui_errors=3,
        stop_file=DEFAULT_STOP_FILE,
    ):
        mode = PermissionMode(mode)
        if isinstance(max_battles_per_run, bool) or not isinstance(max_battles_per_run, int):
            raise ValueError("max_battles_per_run 必须是整数")
        if not 1 <= max_battles_per_run <= MAX_BATTLES_PER_RUN_HARD_CAP:
            raise ValueError(
                "max_battles_per_run 必须在 1..%d 之间（硬上限），收到 %r"
                % (MAX_BATTLES_PER_RUN_HARD_CAP, max_battles_per_run)
            )
        if max_consecutive_losses < 1:
            raise ValueError("max_consecutive_losses 必须 >= 1")
        if max_consecutive_ui_errors < 1:
            raise ValueError("max_consecutive_ui_errors 必须 >= 1")
        self.mode = mode
        self.max_battles_per_run = max_battles_per_run
        self.max_consecutive_losses = max_consecutive_losses
        self.max_consecutive_ui_errors = max_consecutive_ui_errors
        self.stop_file = stop_file
        self.battles_done = 0
        self.consecutive_losses = 0
        self.consecutive_ui_errors = 0
        self.last_blacklist_hit = None
        self._paused = False
        self._tripped = False
        self._stopped_memory = False
        self._trip_reason = ""

    # ---------------------------------------------------------------- 状态
    def is_stop_requested(self):
        """急停命中：内存标志或哨兵文件任一存在即为真（每次检查都现查文件）。"""
        if self._stopped_memory:
            return True
        return bool(self.stop_file) and os.path.exists(self.stop_file)

    @property
    def state(self):
        if self.is_stop_requested():
            return GuardState.STOPPED
        if self._tripped:
            return GuardState.TRIPPED
        if self._paused:
            return GuardState.PAUSED_NEEDS_HUMAN
        return GuardState.RUNNING

    @property
    def trip_reason(self):
        return self._trip_reason

    # ---------------------------------------------------------------- 检查
    def check_operation(self, operation):
        """放行返回 True；拒绝抛 GuardBlockedError（带 reason_code）。"""
        if operation not in KNOWN_OPS:
            raise ValueError("未知操作名 %r，已知操作：%s" % (operation, sorted(KNOWN_OPS)))
        if self.is_stop_requested():
            raise GuardBlockedError(
                "stopped", "急停已触发（哨兵文件或内存标志），操作 %s 被阻断" % operation
            )
        if operation in READ_OPS:
            return True
        if self._tripped:
            raise GuardBlockedError(
                "circuit_open", "熔断器已打开（%s），写操作被拒绝" % (self._trip_reason or "未知原因")
            )
        if self._paused:
            raise GuardBlockedError(
                "paused_needs_human",
                "护栏已因消费类词条暂停（PAUSED_NEEDS_HUMAN），需人工确认后才能继续写操作",
            )
        if self.mode is PermissionMode.OBSERVE:
            raise GuardBlockedError(
                "observe_mode", "observe 档只读：操作 %s 被拦截" % operation
            )
        if operation == "start_battle":
            if self.mode is PermissionMode.SEMI_AUTO:
                raise GuardBlockedError(
                    "needs_human_confirm",
                    "semi_auto 档拦截开战：请人工确认后再执行 start_battle",
                )
            # full_auto：受配额约束
            if self.battles_done >= self.max_battles_per_run:
                raise GuardBlockedError(
                    "quota_exceeded",
                    "本轮场次配额已用尽（%d/%d）" % (self.battles_done, self.max_battles_per_run),
                )
        return True

    def check_ocr_texts(self, texts):
        """扫描 OCR 文本：命中消费黑名单立即暂停并返回 True；未命中返回 False。"""
        for text in texts or []:
            if not isinstance(text, str):
                continue
            for word in CONSUME_BLACKLIST:
                if word in text:
                    self._paused = True
                    self.last_blacklist_hit = word
                    return True
        return False

    # ---------------------------------------------------------------- 记账
    def record_battle_result(self, won):
        """记录一场结果：更新配额计数与连败计数，连败达阈值触发熔断。"""
        self.battles_done += 1
        if won:
            self.consecutive_losses = 0
        else:
            self.consecutive_losses += 1
            if self.consecutive_losses >= self.max_consecutive_losses:
                self._trip("连续战败 %d 场达到熔断阈值" % self.consecutive_losses)

    def record_ui_error(self):
        """记录一次连续 UI 错误，达阈值触发熔断。"""
        self.consecutive_ui_errors += 1
        if self.consecutive_ui_errors >= self.max_consecutive_ui_errors:
            self._trip("连续 UI 错误 %d 次达到熔断阈值" % self.consecutive_ui_errors)

    def record_ui_ok(self):
        """一次成功的识别/导码后清零连续 UI 错误计数。"""
        self.consecutive_ui_errors = 0

    def _trip(self, reason):
        self._tripped = True
        self._trip_reason = reason

    # ---------------------------------------------------------------- 人工恢复
    def stop(self):
        """内存急停：立即阻断一切操作（与哨兵文件等效）。"""
        self._stopped_memory = True

    def resume(self):
        """人工确认后解除 PAUSED_NEEDS_HUMAN（不解除熔断与急停）。"""
        self._paused = False

    def reset_run(self):
        """新一轮运行前重置计数与熔断/暂停状态（急停内存标志一并清除）。"""
        self.battles_done = 0
        self.consecutive_losses = 0
        self.consecutive_ui_errors = 0
        self.last_blacklist_hit = None
        self._paused = False
        self._tripped = False
        self._trip_reason = ""
        self._stopped_memory = False
