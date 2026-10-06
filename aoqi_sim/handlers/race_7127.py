"""终夜狂欢·伏妖（race7127）。普攻 107127：攻击 1 位精灵，100% 攻击伤害。
超杀 207127：攻击 1 位精灵，100% 攻击伤害。
通灵技 807127（每集齐 12 点通灵之魂触发通灵；首次死亡 +2、敌阵首次/后续获得无法行动 +6/+4；灵盾、换形态、
立即出手）由通用通灵管理器负责（aoqi_sim/psychic_runtime.py，规则来自通灵技原文）。
天命技 927123：拥有[灵初被动]；开战时获得 x 点[全伤提升]（x=自身暴击率×388）；
前 3 个大回合开始时，若己阵生效灵初伏妖的通灵技，则获得 1 点[伏妖之力]与 3 点[虚无之力]。

已实现（本处理器）：开战时的[全伤提升]（暴击率×388，向下取整，出手前按当前暴击率重算）、
前 3 个大回合开始的[伏妖之力]与[虚无之力]点数。
[全伤提升]的加伤由引擎读取状态（攻击伤害与百分比毁灭伤害都 + 倍率 × 数值）。
未实现：[伏妖之力]（受击后令攻击目标获得[灵力枷锁]）与[虚无之力]（消耗 1 点令目标获得[隐身]）的消耗结算、
[灵力枷锁]与[隐身]本身。
[灵初被动]由词条库插件负责。
"""
import math

from ..status import Status

SOURCE = "处理器 伏妖 race7127"
RACE_IDS = (7127,)

_CRIT_FACTOR = 388             # [全伤提升]：暴击率 × 388
_POWER_ROUNDS = 3              # 前 3 个大回合开始时获得点数


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手前", on_before_action)


def on_start(api, ctx):
    me = ctx["owner"]
    for item in ("[伏妖之力]的消耗结算", "[虚无之力]的消耗结算", "[灵力枷锁]", "[隐身]"):
        api.unsupported("伏妖：%s 未实现" % item, SOURCE)
    if api.counter(me.uid, "全伤提升") == 0:       # 暴击率×388 的[全伤提升]
        api.add_counter(me.uid, "全伤提升", 1, SOURCE)
        value = math.floor((me.panel.get("暴击率") or 0) * _CRIT_FACTOR)
        api.add_status(me.uid, Status("全伤提升", SOURCE, params={"value": value}), SOURCE)


def on_before_action(api, ctx):
    """[全伤提升]是持续的灵初正面：每次出手前按当前暴击率重算并保持。"""
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid:
        return
    value = math.floor((me.panel.get("暴击率") or 0) * _CRIT_FACTOR)
    api.add_status(me.uid, Status("全伤提升", SOURCE, params={"value": value}), SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    if api.round > _POWER_ROUNDS:
        return
    api.add_counter(me.uid, "伏妖之力", 1, SOURCE)
    api.add_counter(me.uid, "虚无之力", 3, SOURCE)
