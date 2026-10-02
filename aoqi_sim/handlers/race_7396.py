"""[灵初]至元御寰·极（race7396）。超杀 207396：出手后获得自身 50% 基础生命值上限的灵盾（可触发 3 次），
并令敌阵下 1 位出手的精灵获得[灵力枷锁]。天命技 927396：前 3 个大回合开始时获得效果——己阵完整回合结束后，
获得 1 层[无极灵力]与自身 25% 基础生命值上限的灵盾（持续 3 个己阵完整回合）。

已实现：两种灵盾（取整方式待验证，暂取向下取整）、[无极灵力]层数与大回合开始清空。
未实现：[灵力枷锁]、[无极灵力]第 3 层[瞬杀]与第 6 层[灵力枷锁]、变身技 507396。
[灵初被动]、[受伤降低·30%]、免疫气势降低由词条库插件负责。
"""
import math

from ..status import Status

SOURCE = "处理器 极 race7396"
RACE_IDS = (7396,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)
    api.on("完整回合结束", on_turn_end)


def on_start(api, ctx):
    for item in ("[灵力枷锁]", "[无极灵力]第 3/6 层效果", "变身技"):
        api.unsupported("极：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    api.remove_status(me.uid, "无极灵力", SOURCE)          # 每个大回合开始时层数清空
    if api.round <= 3:
        api.add_status(me.uid, _status("无极护盾", duration={"unit": "完整回合", "left": 3}), SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if api.counter(me.uid, "超杀灵盾") >= 3:
        return
    api.add_counter(me.uid, "超杀灵盾", 1, SOURCE)
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * 0.5), SOURCE)


def on_turn_end(api, ctx):
    me = ctx["owner"]
    if ctx["event_team"] != me.team or not api.has_status(me.uid, "无极护盾"):
        return
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * 0.25), SOURCE)
    api.add_status(me.uid, _status("无极灵力"), SOURCE)    # 同名叠加：stacks 加 1


def _status(name, **kw):
    return Status(name, SOURCE, **kw)
