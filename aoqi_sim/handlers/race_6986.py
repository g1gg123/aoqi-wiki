"""逆时空·殛战神女（race6986）与其皮肤 [炫彩]夕辉映影·雷（race7433）：同一天命技 926984，技能机制相同。
普攻 106986：单体 333%，出手后获得 50 气势；超杀 206986：单体 666%，
持有龙尊权能时每大回合第 1 次超杀获得 3 战意、第 2 次暴击蓄力·100%、
第 3 次及以后连击，出手后获得 50 气势。
天命技 926984：灵初被动、龙尊觉醒；按职业和极限战力选择决战之敌，
攻击该目标前获得固伤提升·3000；持有权能时获得战神领域与每大回合战神不息。

战意：己阵完整回合结束后消耗 x 点获得涤世诏令；x 初始 10，存活减 3、满气势减 1。
涤世诏令：恢复 100% 基础生命上限的生命、回满气势、立即额外完整回合、获得 1 次战斗狂潮。
战斗狂潮：己阵完整回合结束后继续下一个完整回合；立即额外回合优先且保留狂潮。

已实现：普攻、超杀出手结算后 50 气势；有龙尊权能时首超杀 3 战意、第 2 次超杀 1 次[暴击蓄力·100%]、
第三次及以后连击、战神领域每位精灵每大回合至多 1 战意、每大回合累积战神不息（不限前 3 大回合、
点数不消耗）；按不息点数追加大回合末基础完整回合；战意兑换诏令及狂潮，所有完整回合结束钩子后再判狂潮；
开战按神盾、神平衡、神攻、神速及极限战力选择决战之敌，攻击带有本雷标记的目标前
获得持续 1 次出手的固伤提升·3000。
未实现：龙尊觉醒按极限战力选人。
假定（待验证）：战神不息追加队尾的时序沿用雷试点；阵亡时诏令门槛 10 并以 100% 基础生命值复活（000551 敌方雷：记录 21 阵亡、记录 38 以 3668530 出手）；
强制回合不跨大回合保留；雷阵亡期间战神领域照常累积、战神不息照常累积、阵亡时不追加回合（000551 第 2 大回合队列实测）；
组内有单位缺极限战力时按格子顺序选择；多目标出手只要目标包含本雷标记的决战之敌就获得固伤提升；决战之敌阵亡后不重新选人；普攻的基础气势由引擎按灵初被动不加。
狂潮经过诏令与通灵的立即回合后保留、随后己方常规回合出手已用 1 场时序验证。
灵初被动由词条库插件负责；攻击骨架由技能配置负责。
"""
from ..jobs import base_job
from ..status import Status

SOURCE = "处理器 殛战神女 race6986"
RACE_IDS = (6986, 7433)
# 6984 族路由（R2-A1）：灵初雷 6984 与逆时空·殛战神女 6986 同本体同原文，处理器已按 6984 的实测
# 口径实现全部效果（见下方 HANDLER_COVERED_CLAUSES 的三条天命原句与 on_round_start 的注释）。
# 声明 BASE_RACE_IDS 后，`handlers.handler_for` 与 `assemble` 的 `_base_handler_races()` 会把
# 图鉴 groupRaceId 归一到 6984 的皮肤（7338 等）与同本体变体稳定路由到本处理器，
# 不再依赖「技能原文逐字一致」的 sibling_handler_race 兜底。
BASE_RACE_IDS = (6984,)
_JOB_PRIORITY = {"神盾": 0, "神平衡": 1, "神攻": 2, "神速": 3}

# 处理器已经实现了同样效果、由装配处（assemble.take）登记为「已由处理器覆盖」的原句：
# 普攻与超杀「出手后 50 气势」（on_settled）、龙尊权能下每大回合第 1 次超杀的 3 点[战意]与
# 第 2 次的[暴击蓄力·100%]、第 3 次及以后的[连击]（都在 on_before_action 里）。
# 灵初雷 6984 与逆时空·殛战神女 6986 同本体同原文（皮肤 7433 同），都走这个处理器。
# 注意：装配处按整条原句精确匹配，第一条要把分档表头与「第1次」档位写在同一句里（含换行）。
HANDLER_COVERED_CLAUSES = (
    "出手后，令自身获得50点气势",
    "出手后，获得50点气势",
    "出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果：\n第1次：获得3点[战意]",
    "第2次：获得1次[暴击蓄力·100%]",
    "第3次及以后：获得1次[连击]",
    # 第九轮 P0（2026-11-05）：三条天命原句（逐字取自 coverage 的「处理器覆盖未审计」清单）。
    # ①开战按职业优先级与极限战斗力选决战之敌（on_start）；②攻击带本雷标记的目标前获得
    # 持续 1 次出手的[固伤提升·3000]（on_before_action）；③[战神领域]按「每只己阵精灵每大回合
    # 首次出手 +1 战意」的计数器实现（on_after_action），[战神不息]按大回合开始累积
    # （on_round_start，实测每大回合 +1、不限前 3 个大回合，见上面的实测说明）。
    "进入战斗时，令敌阵极限战斗力最高的1位精灵（优先神盾，其次到神平衡、神攻、神速）获得[决战之敌]",
    "灵初雷攻击带有[决战之敌]的精灵前，获得[固伤提升·3000]（持续1次出手）",
    "进入战斗时，若自身有[龙尊权能]状态，获得[战神领域]，并在前3个大回合开始时，获得1点[战神不息]",
)
# 审计注记（2026-11-25）：上一条**按文案逐字登记**，但实现是「每大回合开始时 +1、不封顶、不消耗」，
# 与文案的「前 3 个大回合」不一致。四场独立真机都站在实现这边：
#   e9（battle 43956789095）玩家层 `200159`「战神-天命4-大回合获得[战神不息]」在第 1～8 大回合各 1 次；
#   `new-10-05-雷(无诛敌)-vs-白板(300w防)` 第 1～12、`new-10-13-jlsy-1` 第 1～2、`new-10-07-青年秩序` 第 1；
#   且 e9 每大回合 6984 的常规完整回合数 = 大回合号 + 1（封顶 3 会恒 4、逐轮消耗会掉回 1）。
# 所以这里保留文案、把差异写进 `on_round_start` 的注释，避免下次审计按文案误判为「已覆盖且正确」。


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start, when_dead=True)
    api.on("出手前", on_before_action)
    api.on("出手后", on_after_action, when_dead=True)    # 雷阵亡期间战神领域照常累积战意（000551 实测）
    api.on("出手结算后", on_settled)
    api.on("完整回合结束后", on_turn_end_after, when_dead=True)


def on_start(api, ctx):
    # 「[龙尊觉醒]按极限战力选人」已经实现（下面就是按职业优先级 + 极限战斗力挑决战之敌），
    # 旧实现在这里每场无条件下发一条「未实现」的 unsupported，属于**虚假误报**：
    # 它让 6984/6986/7433/7338 全族每场都对不上「unsupported 空」的门禁，也淹没了真正缺失的机制。
    # R2-A1 起改为**只在真正缺数据时**才诊断（见下方 missing_power 分支），正常对局零上报。
    owner = ctx["owner"]
    enemies = api.units(team=1 - owner.team, alive=True)
    if not enemies:
        return
    priority = min(_JOB_PRIORITY.get(base_job(unit.spec.get("job")), len(_JOB_PRIORITY))
                   for unit in enemies)
    candidates = [unit for unit in enemies
                  if _JOB_PRIORITY.get(base_job(unit.spec.get("job")), len(_JOB_PRIORITY)) == priority]
    missing_power = [unit for unit in candidates if _power_max(unit) is None]
    if missing_power:
        # 诊断只在**确实缺极限战斗力**时才发一次：此时只能按格子顺序选人（不是「未实现」，
        # 而是官方数据不足），并如实说明退化口径。
        api.unsupported("殛战神女：[龙尊觉醒]选人缺少敌阵极限战斗力，改按格子顺序选", SOURCE)
        target = min(candidates, key=lambda unit: (unit.slot, unit.uid))
    else:
        target = min(candidates, key=lambda unit: (-_power_max(unit), unit.slot, unit.uid))
    api.add_status(target.uid, Status("决战之敌", SOURCE, params={"owner": owner.uid}), SOURCE)


def on_round_start(api, ctx):
    owner = ctx["owner"]
    # 原文「前3个大回合」；E 系列 e9（2026-10-21）实测与原文不符：每大回合常规队列长度依次为
    # 2、3、4、5、6、7、8、9，即第 3 大回合以后仍每大回合 +1、且点数不消耗（甲封顶 3、乙逐轮消耗都不对），
    # 以战报为准。
    if api.has_status(owner.uid, "龙尊权能"):
        api.add_counter(owner.uid, "战神不息", 1, SOURCE)
    for _ in range(api.counter(owner.uid, "战神不息") if owner.alive else 0):    # 阵亡时不追加回合
        api.grant_extra_turn(owner.team, owner.uid, "大回合末", SOURCE)
    for unit in api.units(alive=False):
        name = "战神领域出手：%s" % unit.uid
        api.add_counter(owner.uid, name, -api.counter(owner.uid, name), SOURCE)


def on_before_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != owner.uid:
        return
    for target_uid in api.current_targets:
        if any(status.params.get("owner") == owner.uid
               for status in api.statuses(target_uid, "决战之敌")):
            api.add_status(owner.uid, Status("固伤提升", SOURCE, duration={"unit": "出手", "left": 1},
                                             params={"value": 3000}), SOURCE)
            break
    if actor is None or actor.uid != owner.uid or api.current_kind != "ultimate":
        return
    if not api.has_status(owner.uid, "龙尊权能"):
        return
    count = api.counter(owner.uid, "本大回合超杀次数")
    if count == 1:
        api.add_counter(owner.uid, "战意", 3, SOURCE)
    elif count == 2:
        # 「第2次：获得1次[暴击蓄力·100%]」：出手前给 1 次蓄力，本次出手消耗最高的那份（待验证）
        api.add_status(owner.uid, Status("暴击蓄力", SOURCE, charges=1, tags=("灵初", "正面"),
                                         params={"value": 1.0}), SOURCE)
    elif count >= 3:
        api.grant_extra_action(owner.uid, "连击", SOURCE)


def on_after_action(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or not api.has_status(owner.uid, "龙尊权能"):
        return
    name = "战神领域出手：%s" % actor.uid
    if api.counter(owner.uid, name) == 0:
        api.add_counter(owner.uid, name, 1, SOURCE)
        api.add_counter(owner.uid, "战意", 1, SOURCE)


def on_settled(api, ctx):
    """普攻、超杀「出手后，获得50点气势」：在基础气势结算（超杀清零）之后生效。"""
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is not None and actor.uid == owner.uid and api.current_kind in ("normal", "ultimate"):
        api.change_vigour(owner.uid, 50, SOURCE)


def _edict(api, owner):
    """己阵完整回合结束后至多兑换一次诏令；阵亡时 x=10，诏令以 100% 基础生命值复活（000551 敌方雷实测）。"""
    threshold = api.rule("ult_threshold")
    cost = 10 - (3 if owner.alive else 0) - (1 if owner.alive and owner.vigour >= threshold else 0)
    if api.counter(owner.uid, "战意") < cost:
        return
    api.add_counter(owner.uid, "战意", -cost, SOURCE)
    if owner.alive:
        api.heal(owner.uid, api.base_hp(owner.uid), SOURCE)
    else:
        api.revive(owner.uid, api.base_hp(owner.uid), SOURCE)
    if owner.vigour < threshold:
        api.change_vigour(owner.uid, threshold - owner.vigour, SOURCE)
    api.grant_extra_turn(owner.team, owner.uid, "完整回合后", SOURCE)
    api.add_counter(owner.uid, "战斗狂潮", 1, SOURCE)      # 可叠加：连续两次诏令后己方连续被强制两个回合（000551 实测）


def on_turn_end_after(api, ctx):
    """所有完整回合结束钩子（如通灵）结算之后：先判诏令（排在通灵回合之后），再判狂潮——
    已有立即额外回合时保留狂潮，否则强制己方。"""
    owner = ctx["owner"]
    if ctx["event_team"] != owner.team:
        return
    _edict(api, owner)
    if api.counter(owner.uid, "战斗狂潮") <= 0 or api.has_immediate_turn():
        return
    api.add_counter(owner.uid, "战斗狂潮", -1, SOURCE)
    api.force_next_turn(owner.team, SOURCE)


def _power_max(unit):
    value = unit.spec.get("power_max")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None
