"""通灵师通用管理器：按 psychic.parse_psychic 解析出的规则收集通灵之魂、判定触发、执行通灵效果。

设计见 docs/superpowers/specs/2026-10-06-psychic-master-design.md；机制依据见
docs/research/2026-10-02-psychic-mechanics.md。每位通灵师绑定一个 HandlerAPI，与专属处理器同一套接口。

- 触发：阈值型在任一方完整回合结束后按真实魂数判断；周期型按己方完整回合序号是 turns 的倍数时判断。
  重放模式（engine.psychic_external 为真）不自行触发，由重放按战报调用 engine.trigger_psychic。
- 通灵效果在「通灵」时机执行：存活时解除无法回血与[疗愈衰减]并获得灵盾，死亡时改为恢复生命；首次通灵
  永久换成通灵形态技能；立即获得不占常规队列的额外完整回合。消耗全部真实魂由 engine.trigger_psychic 负责。
  倒装写法（806254/806248）先按标签组解除、存活时「恢复满血」，原文没有死亡时的复活说明（进未建模）。
- 灵盾与恢复按通灵技文本指定的基数计算；没有面板时退回开战生命上限（待验证）。
- 伤害累计：每个受击段按攻击倍率的百分数累计，攻击侧在出手结算后、受击侧在当前受击后结算；跨整场保留余数，
  不按回合清零。精灵试用 trial-24（究 + 小亚咪打薇斯佩拉）证实：按倍率（含[战意激增]）累计、实际伤害为 0 也计、
  余数跨档与跨通灵保留；受击侧（R4/R5：格挡、免疫）的口径尚待战报验证。
- 存活属性计数：开战记录阵营单位属性，己方完整回合结束按记录属性统计当前存活单位。
- 出手目标数：出手前记录当时存活的敌方单位，出手结算后对目标 uid 去重并比较是否覆盖该集合。
- 出手次数表：己方完整回合结束按**这一个完整回合（一方的一个出手位）内**出手记录的条目数查表
  （`Engine.turn_actors[side]` 在每方 `end_turn` 清空：常规出手、连携、连击的额外出手各计 1 条，重复出手分别计数），
  窗口不是「全阵一整轮」。依据：合成探针 `6631` 1 次超杀 + 2 条连携 = 3 次 → 表值 +5（L0-通灵 §2 推定③）。
- 阵营资源阈值：己方完整回合结束读取同名阵营资源。
- 神平衡增减伤：本回合至少一位神平衡出手后，己方完整回合结束统计存活神平衡单位的两种状态。
"""
import math

from .jobs import base_job, is_speed
from .status import TRANSFORMED_STATUSES, Status

SOURCE = "通灵技"
IMPLEMENTED = ("首次死亡", "开战", "回合内出手", "敌方无法行动", "伤害累计", "存活属性计数",
               "出手目标数", "出手次数表", "阵营资源阈值", "神平衡增减伤",
               "变身后", "变身状态出手受击",
               # 807712/807704：己阵完整回合结束后按「处于变身状态的存活精灵」数量收魂（含括号强化档）
               "回合结束变身存活数")
# [命运领域·空/诛/降]给通灵师挂的两个控制状态（四只我自不休）：[命运渺远]阻止通灵、[命运骤临]立刻通灵。
# 两者相抵；[命运渺远]的解除计数存在状态的层数里（N+1 层，持有者所在阵营完整回合开始时递减）。
MIAOYUAN = "命运渺远"
# 「额外完整回合」的 opener（`Engine.grant_extra_turn` / 重放写入的记账）：这类回合仍然是**己阵完整回合**，
# 「己阵完整回合结束后」的收魂规则照常结算。其余走 `TurnQueue.immediate` 的（「通灵立即出手」、
# 「抢占先机」）才是真正不算完整回合的立即出手回合。见 `_is_immediate_turn`。
EXTRA_FULL_TURN_OPENERS = ("大回合初额外完整回合", "完整回合后额外完整回合", "大回合末额外完整回合",
                           "额外完整回合", "额外完整回合（战报）")
ZOULIN = "命运骤临"
CONTROL_STATUSES = (MIAOYUAN, ZOULIN)
# 引擎的「变身」状态名（engine.MORPH_STATUS 同一口径）。engine 在模块级导入本模块，这里不反向导入：
# 806248 的两条收集规则按「变身为某单位」建模（变身后 / 处于变身状态的精灵完整出手、受击）。
MORPH_STATUS = "变身"
# 「变身状态」在本仓库的既有口径包含三类：变身（变身为某单位）、变身契约（变身为契约精灵，极 7532）、
# 龙形态（官方原文写「视为变身」）。依据 plugins.py 的 owner.transformed / owner.morphed 注释与
# F 系列 S2（2026-10-21，f4-c #8/#18/#30 的战报反例）。806248 的「处于变身状态」用同一口径。
TRANSFORM_STATUS = "变身契约"
FORM_STATUS = "龙形态"


def install_control(engine, uid, name, source, turns=None):
    """给通灵师挂通灵控制状态：已持有另一个时两者同时移除、都不生效。"""
    other = ZOULIN if name == MIAOYUAN else MIAOYUAN
    if engine.statuses.has(uid, other):
        engine.remove_status(uid, other, source)
        engine._emit({"type": "效果", "effect": "通灵控制相抵", "unit": uid, "name": name,
                      "removed": other, "source": source})
        return
    if name == MIAOYUAN:
        # 解除计数从 N+1 开始：经过 N 个该阵营完整回合后，在下 1 个完整回合开始时解除
        count = max(1, int(turns or 0) + 1)
        engine.add_status(uid, Status(MIAOYUAN, source, stacks=count, tags=("灵初", "负面")), source)
    else:
        engine.add_status(uid, Status(ZOULIN, source, tags=("灵初", "正面")), source)


def register(api, psychic):
    """把一位通灵师的规则挂到 api 上。psychic：{"skill_id", "spec", "form"}。"""
    spec = psychic["spec"]
    source = "%s %s" % (SOURCE, psychic.get("skill_id"))
    rules = spec["rules"]
    opening_elements = {}
    action_enemies = {}
    morph_action_awarded = set()

    def on_start(api, ctx):
        # 在开战钩子期间保存初始属性，后续改变属性不影响 R6 的属性判定。
        opening_elements.clear()
        morph_action_awarded.clear()
        opening_elements.update((unit.uid, unit.element) for unit in api.units(api.team, alive=False))
        for rule in rules:
            if rule["type"] not in IMPLEMENTED or _has_unmodeled_gap(rule):
                api.unsupported("通灵之魂收集规则「%s」未实现" % rule["type"], source)
            elif rule["type"] == "开战":
                # 重放用战报玩家层魂数（cp）播种时，播种值已含开战收魂，不能再加一次
                # （E 系列第 2 轮 R5：e10-a/e10-b 起手 10 而战报 5，提前一个完整回合触发通灵）
                if api.team in getattr(api._engine, "psychic_souls_from_report", ()):
                    continue
                api.change_resource(api.team, "通灵之魂", rule["n"], source)

    def on_first_death(api, ctx):
        target = ctx["target"]
        if target is None or target.team != api.team:
            return
        mark = "通灵首次死亡·%s" % target.uid       # 「每位精灵首次死亡」：同一精灵只计一次
        if api.counter(api.owner_uid, mark) > 0:
            return
        api.add_counter(api.owner_uid, mark, 1, source)
        leap = api.has_status(target.uid, "轮回跃境")
        stop = api.has_status(target.uid, "轮回止境")
        if leap or stop:
            # 首次死亡收魂只发生一次；两种轮回状态同时持有时互相抵消，仍按基础2点结算。
            api.remove_status(target.uid, "轮回跃境", source)
            api.remove_status(target.uid, "轮回止境", source)
        for rule in rules:
            if rule["type"] == "首次死亡":
                amount = rule["n"]
                if amount == 2:
                    if leap and not stop:
                        amount = 4
                    elif stop and not leap:
                        amount = 0
                if amount:
                    api.change_resource(api.team, "通灵之魂", amount, source)

    def on_turn_end(api, ctx):
        if ctx["event_team"] != api.team:
            return
        morph_action_awarded.clear()
        # 2026-11-27 真机实证（verify-20261127 v27-b1-1/2、v27-b2-1/2、v27-b3 共 5 场 150+ 次通灵）：
        # 807712/807704 的规则 3「己阵完整回合结束后，按处于变身状态的存活精灵数量收魂（≥2→+2，≥3→+5）」
        # 在通灵师自己的**通灵立即回合**结束时同样触发（#020/#021/#034/#037：变身无极神虾 0→4 后，
        # 立即回合结束立刻 4→9 (+5)，因 4+5=9<12 不会自循环，下一位队友出手再 +5 触发通灵）。
        # 因此在 _is_immediate_turn 早退之前单独结算「回合结束变身存活数」；其余规则（特别是 P3-2
        # 6631 的「出手次数表」）继续保持立即回合不收魂，防止自喂养环回归。
        for rule in rules:
            if rule["type"] == "回合结束变身存活数":
                transformed = sum(1 for unit in api.units(api.team, alive=True)
                                  if _is_transformed(api, unit.uid))
                boost = rule.get("boost")
                if boost is not None and transformed >= boost["count"]:
                    gain = boost["n"]
                elif transformed >= rule["count"]:
                    gain = rule["n"]
                else:
                    gain = 0
                if gain:
                    api.change_resource(api.team, "通灵之魂", gain, source)
        # 2026-12-02 Wave8 真机实证（三场黛安娜试用战报 + 一场真实 PVP）：
        # 通灵「然后立刻出手1次」排出的这个立即回合，在真机里**就是「己阵完整回合」**——
        # 战报 pr（每方累计完整回合序号）照常 +1，该回合结束也照常结算「己阵完整回合结束后」的收魂：
        #   l0-psychic-q1-7200-solo #19/#20（立刻出手 +[连携] 两次 107201，pr 都是 4）→ #20 记录 +2 魂；
        #   l0-psychic-q1-7200-1/-2 #16（pr=4）→ +6 魂（黛安娜 + 另一只神速同回合出手）；
        #   bi_44757602869 #21（pr=4）→ +2 魂。
        # 因此「回合内出手」类规则在立即回合上**不再早退**，与重放口径一致（重放里该类回合的 opener 是
        # 「额外完整回合（战报）」，本来就在 EXTRA_FULL_TURN_OPENERS 里、不早退）——此前独立模拟
        # （opener=「通灵立即出手」）反而少算了这一次收魂，造成同一机制在两种模式下结果不同。
        # 仍然早退的只有「出手次数表」等按本回合出手条目数结算的规则，保留 P3-2 的自喂养防线
        # （合成探针 tmp/audit_extra/repro_loop.py：修前 2631 出手 / 526 次通灵 / 打满 20000 事件上限）。
        immediate = _is_immediate_turn(api)
        # 证据范围：本轮只有**周期型**通灵师（黛安娜 807200/807202「每3个己阵完整回合结束后」）
        # 有「立即回合照常收魂」的真机铁证；**阈值型**通灵师在立即回合的收魂口径没有任何真机样本，
        # 本轮不改，继续保持 2026-11-25 P3-2 的「立即回合不收魂」，避免把只在一个通灵师上
        # 验证过的口径推广到全库。
        collect_immediate = immediate and (spec.get("trigger") or {}).get("kind") == "period"
        actors = [api.unit(uid) for uid in set(api.turn_actors(api.team))]
        for rule in rules:
            if rule["type"] != "回合内出手":
                continue
            if immediate and not collect_immediate:
                continue
            count = sum(1 for u in actors if _matches(u, rule["filter"]))
            if count == 0:
                continue
            boost = rule.get("boost")
            gain = boost["n"] if boost is not None and count >= boost["count"] else rule["n"]
            extra = rule.get("extra_per")
            if extra is not None:
                unmarked = sum(1 for unit in api.units(api.team, alive=False)
                               if _matches(unit, {"tag": extra["tag"]})
                               and not api.has_status(unit.uid, extra["no_status"]))
                gain += unmarked * extra["n"]
            api.change_resource(api.team, "通灵之魂", gain, source)
        if immediate:
            return

        for rule in rules:
            kind = rule["type"]
            if kind == "存活属性计数":
                count = sum(1 for unit in api.units(api.team, alive=True)
                            if opening_elements.get(unit.uid) in rule["elements"])
                gain = min(count * rule["n"], rule["max"])
                if gain:
                    api.change_resource(api.team, "通灵之魂", gain, source)
            elif kind == "出手次数表":
                table = rule["table"]
                count = len(api.turn_actors(api.team))
                maximum = table["max"]
                key = maximum if count >= maximum else count
                # 输入经 JSON 往返后表的键是字符串（"2"），解析直出时是整数：两种都认
                gain = table.get(key, table.get(str(key), 0))
                if gain:
                    api.change_resource(api.team, "通灵之魂", gain, source)
            elif kind == "阵营资源阈值":
                if api.resource(api.team, rule["resource"]) >= rule["gte"]:
                    api.change_resource(api.team, "通灵之魂", rule["n"], source)
            elif kind == "神平衡增减伤":
                if not any(base_job(unit.spec.get("job")) == "神平衡" for unit in actors):
                    continue
                gain = 0
                for unit in api.units(api.team, alive=True):
                    if base_job(unit.spec.get("job")) != "神平衡":
                        continue
                    has_up = api.has_status(unit.uid, "伤害提升")
                    has_down = api.has_status(unit.uid, "受伤降低")
                    if has_up and has_down:
                        gain += rule["both"]
                    elif has_up or has_down:
                        gain += rule["n"]
                gain = min(gain, rule["max"])
                if gain:
                    api.change_resource(api.team, "通灵之魂", gain, source)

    def on_before_action(api, ctx):
        actor = ctx["actor"]
        if actor is None or actor.team != api.team:
            return
        action_enemies[actor.uid] = set(unit.uid for unit in api.units(team=1 - api.team, alive=True))

    def on_action_settled(api, ctx):
        actor = ctx["actor"]
        if actor is None or actor.team != api.team:
            return
        targets = set(api.current_targets)
        before = action_enemies.pop(actor.uid, set())
        # 806248「己阵处于变身状态的精灵，完整出手后获得N点」：
        # 2026-11-28 真机实证（verify-20261128-transform xf-3-1/2）：
        # 1) 纯辅助无攻击形态技能（7434 圣剑形态 107435/207435，no_attack=True）40+ 次出手均不触发 +2；
        # 2) 同一完整回合内同一单位的连携储备/连击链（7580 #31+#32、#48+#49）合记 1 次完整出手（仅 +2，不双计 +4）；
        # 3) 出手开始时已变身的快照由 engine.action_transformed 提供（含变身契约/龙形态/圣剑形态/圣盾形态），
        #    [变身] 状态按实时状态补判（6248 潮汐之力在出手开始已解除）。
        no_attack = getattr(api._engine, "current_action_no_attack", False)
        in_turn = bool(api.turn_actors(api.team))
        if not no_attack and not (in_turn and actor.uid in morph_action_awarded):
            for rule in rules:
                if rule["type"] == "变身状态出手受击":
                    snapshot = getattr(api._engine, "action_transformed", {}).get(actor.uid)
                    if snapshot is None:
                        transformed = _is_transformed(api, actor.uid)
                    else:
                        transformed = bool(snapshot) or api.has_status(actor.uid, MORPH_STATUS)
                    if transformed:
                        if in_turn:
                            morph_action_awarded.add(actor.uid)
                        api.change_resource(api.team, "通灵之魂", rule["action"], source)
        if targets:
            for index, rule in enumerate(rules, 1):
                if rule["type"] == "伤害累计" and rule["side"] == "攻击":
                    _settle_damage_rule(api, rule, index, source)
                elif rule["type"] == "出手目标数":
                    gain = len(targets) * rule["per"]
                    if len(targets) >= rule["many"]["count"]:
                        gain += rule["many"]["n"]
                    if before and before <= targets:
                        gain += rule["all"]
                    if gain:
                        api.change_resource(api.team, "通灵之魂", gain, source)

    def on_after_hit(api, ctx):
        actor, target = ctx["actor"], ctx["target"]
        hit = ctx.get("event_hit") or {}
        # 806248「己阵处于变身状态的精灵，受到攻击后获得N点」：
        # 2026-11-28 真机实证（xf-3-1 #007/#028/#043/#059、xf-3-2 #007/#028/#043/#059/#071/#083）：
        # 仅命中（含灵盾吸收 att=0）触发 +1，闪避（ishit=false）不给魂。
        if hit.get("outcome") != "闪避":
            for rule in rules:
                if rule["type"] == "变身状态出手受击":
                    if target is not None and target.team == api.team \
                            and _is_transformed(api, target.uid):
                        api.change_resource(api.team, "通灵之魂", rule["hit"], source)
        for index, rule in enumerate(rules, 1):
            if rule["type"] != "伤害累计" or not _hit_matches(rule["event"], hit):
                continue
            multiplier = hit.get("multiplier")
            if multiplier is None:
                continue
            if rule["side"] == "攻击":
                if actor is None or actor.team != api.team:
                    continue
            elif target is None or target.team != api.team:
                continue
            points = _attack_damage_points(rule["event"], hit)
            if points:
                api.add_counter(api.owner_uid, _damage_counter(index), points, source)
            if rule["side"] == "受击":
                _settle_damage_rule(api, rule, index, source)

    def on_incapacitated(api, ctx):
        target = ctx.get("target")
        if target is None or target.team == api.team:
            return
        for rule in rules:
            if rule["type"] != "敌方无法行动":
                continue
            first = not api.has_status(target.uid, "已计无法行动")
            if first:
                api.add_status(target.uid, Status("已计无法行动", source, tags=("负面",)), source)
            api.change_resource(api.team, "通灵之魂", rule["first"] if first else rule["later"], source)

    def on_turn_end_after(api, ctx):
        """触发判定放在「完整回合结束后」：同一回合末的收魂（含其他单位的来源）先结算。"""
        engine = api._engine
        trigger = spec["trigger"]
        should_trigger = False
        if trigger["kind"] == "threshold":
            should_trigger = api.resource(api.team, "通灵之魂") >= trigger["n"]
        elif trigger["kind"] == "period":
            turn = api.turn_number(api.team)
            should_trigger = ctx["event_team"] == api.team and turn > 0 and turn % trigger["turns"] == 0
        blocked = should_trigger and api.has_status(api.owner_uid, MIAOYUAN)
        if blocked:
            # [命运渺远]：满足条件也不触发通灵（魂照常收集）。重放里同样必须让「预测」为否——
            # 官方「禁止通灵」是硬门，不是只给模拟看的参数：11-25-13-22 的 0:2138 在记录 31
            # 拿到[命运渺远]（战报显示串 buffId 30183「专用-神运命运神-禁止通灵」）后，接下来 6 个
            # 己阵完整回合魂都够 14 点却一次没通灵；引擎此前照样发「通灵预测」，这条场次因此
            # 多出 9 条假预测（记录 34/37/39/40/41/44/51/52 等）。
            engine._emit({"type": "通灵控制", "unit": api.owner_uid, "name": MIAOYUAN,
                          "blocked": True, "external": engine.psychic_external, "source": source})
        if not engine.psychic_external:
            if should_trigger and not blocked:
                engine.trigger_psychic(api.team, api.owner_uid, source)
            return
        forced = (getattr(engine, "pending_forced_psychics", None) or {}).pop(api.team, None)
        if forced is not None and not blocked:
            engine._emit({"type": "通灵预测", "team": api.team, "unit": forced, "forced": True})
        if should_trigger and not blocked:
            engine._emit({"type": "通灵预测", "team": api.team, "unit": api.owner_uid})
        # 重放：预测之后立刻应用战报通灵。管理器绑定在专属处理器前面，通灵回合因此排在同一回合末其他额外回合
        # （如雷的诏令）之前，与正常模拟时的顺序一致（研究：诏令排在同一时刻的通灵之后；104320 记录 76–82）
        if engine.psychic_report_callback is not None:
            engine.psychic_report_callback(ctx["event_team"])

    def on_turn_start(api, ctx):
        """[命运渺远]的解除计数：持有者所在阵营完整回合开始时递减，减到 0 时移除。"""
        if ctx.get("event_team") == api.team:
            morph_action_awarded.clear()
        if ctx.get("event_team") != api.team or not api.has_status(api.owner_uid, MIAOYUAN):
            return
        api._engine.reduce_status_stacks(api.owner_uid, MIAOYUAN, 1, source)

    def on_status_gain(api, ctx):
        """[命运骤临]：获得时立刻触发通灵（仍有通灵次数时；引擎不设通灵次数上限，视为始终可触发）。

        重放时按战报触发通灵，这里只记录一条事件、不改变触发。
        另：806248 的「己阵精灵变身后，获得N点通灵之魂」也挂在这里——引擎的变身状态有三类
        （见 MORPH_STATUS/TRANSFORM_STATUS/FORM_STATUS），获得其一时就是原文的「变身后」时机。"""
        status = ctx.get("event_status")
        if status in TRANSFORMED_STATUSES:
            target = ctx.get("target")
            if target is None or target.team != api.team:
                return
            for rule in rules:
                if rule["type"] == "变身后":
                    api.change_resource(api.team, "通灵之魂", rule["n"], source)
            return
        if status != ZOULIN:
            return
        target = ctx.get("target")
        if target is None or target.uid != api.owner_uid:
            return
        engine = api._engine
        if engine.psychic_external:
            engine._emit({"type": "通灵控制", "unit": api.owner_uid, "name": ZOULIN,
                          "external": True, "source": source})
            # [命运骤临]的「立刻通灵」是**不走阈值**的触发：只要拿到这个状态就消耗当前全部魂
            # （可以远低于阈值）。重放里战报的这类强制通灵没有别的预测来源，只能由引擎的同一
            # 机制给出预测，否则对账永远记成「战报触发、引擎没预测」。
            # 证据 11-25-13-22：1:2255 三次通灵（记录 33/36/43）分别消耗 10/5/15 点，
            # 而阈值是 14 ⇒ 三次都不是满条触发；同场 6600 的[诛命之力]在记录 31/34/52 达到
            # 3 点并发放[命运骤临]（引擎日志「插件 词条:诛命之力」），与三次触发一一对应。
            # 预测**记在己方下一个完整回合末**：`psychic_trigger` 的对账窗口就是回合末那一次
            # `end_turn`（`replay.end_turn_with_psychic_check` 只看这段日志），而战报的强制通灵
            # 也在下一次回合末才被应用，这样两边落在同一个窗口里。
            pending = getattr(engine, "pending_forced_psychics", None)
            if pending is not None:
                pending[api.team] = api.owner_uid
            return
        engine.trigger_psychic(api.team, api.owner_uid, source)

    def on_psychic(api, ctx):
        actor = ctx["actor"]
        if actor is None or actor.uid != api.owner_uid:
            return
        uid, effect = api.owner_uid, spec["effect"]
        me = api.unit(uid)
        shield = effect.get("shield") or {}
        revive = effect.get("revive") or {}
        if me.alive:
            for name in effect["clear"]:
                api.remove_status(uid, name, source)
            # 倒装写法按原文的类别解除（[初级负面效果]→初级+负面标签、[控制技]→控制标签）；
            # 标签口径与灵初被动词条的 immune_tags 一致。
            for group in effect.get("clear_tags") or ():
                for status in list(api._engine.statuses.all(uid)):
                    if set(group) <= set(status.tags):
                        api.remove_status(uid, status.name, source)
            heal = effect.get("heal")
            if heal is not None:
                # 「恢复满血」：按此刻的生命上限回满（原文没有复活说明，死亡时的处理进未建模）
                api.heal(uid, math.floor(_base(api, uid, heal.get("base")) * heal.get("rate", 0)), source)
            else:
                api.add_shield(uid, math.floor(_base(api, uid, shield.get("base")) * shield.get("rate", 0)),
                               source)
        elif effect.get("heal") is not None and not revive.get("rate"):
            # 倒装写法的「恢复满血」原文没有「若自身死亡则改为恢复」，是否复活拿不准：不结算并报一次
            marker = (uid, "通灵恢复满血")
            if marker not in api._engine.reported_conditions:
                api._engine.reported_conditions.add(marker)
                api.unsupported("通灵效果：「恢复满血」在通灵师已死亡时的结算（是否复活）未建模，本次不结算",
                                source)
        else:
            api.revive(uid, math.floor(_base(api, uid, revive.get("base")) * revive.get("rate", 0)),
                       source)
        form = psychic.get("form")
        if form is not None and api.counter(uid, "通灵次数") == 1:   # 首次通灵：永久换成通灵形态技能
            for kind in ("normal", "ultimate"):
                if form.get(kind):
                    api.set_skill(uid, kind, form[kind], source)
            # 通灵形态同时切换身份：官方「化身为通灵形态」，战报在触发记录里给出 transform
            # （raceId = 形态号，属性**不变**——11-25-13-22 的 0:2138 7335→7336 ca=[27]、
            # 1:2255 7560→7561 ca=[22]，与本体属性相同）。形态永久，不还原。
            form_race = form.get("race_id")
            if form_race:
                api._engine.change_race(uid, form_race, "通灵形态", form=True, emit_unchanged=True)
        api.grant_extra_turn(api.team, uid, "完整回合后", source, opener="通灵立即出手")

    api.on("开战", on_start)
    api.on("首次死亡", on_first_death, when_dead=True)
    api.on("完整回合结束", on_turn_end, when_dead=True)
    api.on("完整回合结束后", on_turn_end_after, when_dead=True)
    api.on("完整回合开始", on_turn_start, when_dead=True)
    api.on("获得状态后", on_status_gain, when_dead=True)
    api.on("出手前", on_before_action, when_dead=True)
    api.on("出手结算后", on_action_settled, when_dead=True)
    api.on("受击后", on_after_hit, when_dead=True)
    api.on("获得无法行动", on_incapacitated, when_dead=True)
    api.on("通灵", on_psychic, when_dead=True)


def psychic_gaps(desc):
    """通灵技原文 → (规则数据或 None, 未建模说明列表)。输入装配与灵初覆盖统计共用。"""
    from .psychic import parse_psychic
    spec, unmodeled = parse_psychic(desc)
    if spec is None:
        return None, ["通灵技：%s" % desc] if desc else []
    notes = ["通灵技：%s" % text for text in unmodeled]
    for rule in spec["rules"]:
        if rule["type"] not in IMPLEMENTED or _has_unmodeled_gap(rule):
            notes.append("通灵技：收集规则「%s」未实现" % rule["type"])
    return spec, notes


def _has_unmodeled_gap(rule):
    """判断规则是否仍有未实现部分；闪避累计已完成但保留旧辅助函数兼容。"""
    if rule["type"] == "伤害累计" and rule.get("event") == "闪避":
        return False
    if rule["type"] == "阵营资源阈值" and rule.get("resource") == "闪避灵力":
        return False
    return unsupported_part(rule)


def unsupported_part(rule):
    """兼容旧调用方的规则粒度判断；新覆盖诊断应使用 _has_unmodeled_gap。"""
    # 旧调用方仍可观察到早期的保守分类；运行诊断已在上层排除此两类已实现规则。
    if rule["type"] == "伤害累计" and rule.get("event") == "闪避":
        return True
    if rule["type"] == "阵营资源阈值" and rule.get("resource") == "闪避灵力":
        return True
    return False


def _damage_counter(index):
    return "通灵累计·%d" % index


def _settle_damage_rule(api, rule, index, source):
    """累计值按整数百分数保存；攻击侧口径已由 trial-24 证实，R4/R5（受击侧）待验证。

    累计量由调用方（`on_after_hit` 的 `_attack_damage_points`）算好，这里只负责
    「满档发魂 + 扣掉已花掉的额度」。
    """
    threshold = int(round(rule["per"] * 100))
    if threshold <= 0:
        return
    name = _damage_counter(index)
    accumulated = api.counter(api.owner_uid, name)
    count = accumulated // threshold
    if count <= 0:
        return
    api.change_resource(api.team, "通灵之魂", count * rule["n"], source)
    api.add_counter(api.owner_uid, name, -(count * threshold), source)


def _attack_damage_points(event, hit):
    """一次命中的「攻击伤害」点数（百分数整数），用于「每合计令 N% 攻击伤害触发 X」类收集规则。

    官方原文写的是「每合计令 600% **攻击伤害**触发属性克制」，不是「每 600% 技能倍率」。
    两者的区别由 2026-12-03 Wave10 的 w9-1（双通灵师）两场钉死：究用 200% 通灵形态技能
    打神火昆吾时，倍率 200% × 克制 1.5 × 暴击 2 = **600%**，真机在**每一次**这种命中的记录上
    都出现 +6（w9-1-1 记录 74/94/125/157/189/221/253、w9-1-2 记录 63/83/114/146/178/210/242/274，
    共 15 次，其中后几次因魂条内部值超过显示上限 14 而在战报里表现为 +4/+2/-4），
    而同一场里 100% 普攻的克制暴击**被格挡**（×0.5 ⇒ 150%）就没有单独触发。
    因此口径是「倍率 × 克制系数 × 暴击倍率 × 格挡倍率」四项直接乘区的积：
      200% 克制暴击不格挡 = 600（满档一次），
      100% 克制暴击被格挡 = 150（攒 4 次才满），
      非克制（克制 1.0）根本不进这条规则（由 `_hit_matches` 先过滤）。
    随机增伤、固伤、破击加伤等不进本口径（它们不是「攻击伤害倍率」的乘区，
    且真机 15 次触发的记录位置与它们无关）。

    """
    multiplier = hit.get("multiplier")
    if multiplier is None:
        return 0
    if event != "属性克制":
        return int(round(multiplier * 100))
    points = multiplier * 100 * (hit.get("restraint") or 1.0)
    if hit.get("critical"):
        points *= 2.0
    if hit.get("block"):
        points *= 0.5
    return int(round(points))


def _hit_matches(event, hit):
    if event == "属性克制":
        return hit.get("restraint", 1.0) > 1
    if event == "暴击":
        return bool(hit.get("critical"))
    if event == "格挡":
        return bool(hit.get("block"))
    if event == "免疫":
        return bool(hit.get("immune"))
    if event == "闪避":
        return bool(hit.get("dodged"))
    return False


def _is_immediate_turn(api):
    """当前这个「完整回合」是不是引擎的**立即额外回合**（通灵立刻出手 / 涤世诏令 / 抢占先机）。

    `TurnQueue.extra` 只在 `take_turn()` 从 `immediate` 队列取回合时置真；大回合初/末追加的额外回合
    走常规队列（`append`/`push_front`），`extra` 为假——它们仍然是「己阵完整回合」，照常收魂。
    """
    engine = getattr(api, "_engine", None)
    queue = getattr(engine, "queue", None)
    if not getattr(queue, "extra", False):
        return False
    # 2026-12-02 Wave5 靶点 1：`immediate` 队列里既有「立即出手回合」（通灵「然后立刻出手1次」、
    # [抢占先机]），也有**真正的额外完整回合**（`Engine.grant_extra_turn(..., "完整回合后")`，如
    # 6986 涤世诏令）——后者在大回合序号里占自己的一回合，官方「己阵完整回合结束后…获得通灵之魂」
    # 照常结算。原先只看 `queue.extra` 会把两者一起早退掉，真机 bi_44723024834 记录 31 反证：
    # 6986 的「完整回合后额外完整回合」结束时 `proa=12, prob=6, vc=6`（+6 魂）。改为按本回合的
    # opener 判：只有「通灵立即出手」「抢占先机」这类立即出手回合才早退。
    opener = getattr(engine, "current_turn_opener", None)
    if opener is None:
        return True
    return opener not in EXTRA_FULL_TURN_OPENERS


def _is_transformed(api, uid):
    """单位当前是否处于「变身状态」：统一沿用 status.TRANSFORMED_STATUSES。"""
    return any(api.has_status(uid, name) for name in TRANSFORMED_STATUSES)


def _matches(unit, flt):
    if "elements" in flt and unit.element not in flt["elements"]:
        return False
    if "sex" in flt and unit.spec.get("sex") != flt["sex"]:
        return False
    if "job" in flt and not (flt["job"] == "神速" and is_speed(unit.spec.get("job"))):
        return False
    if "tag" in flt and flt["tag"] not in unit.tags:
        return False
    return True


def _base(api, uid, base=None):
    """灵盾与恢复的基数：一律按面板生命（`api.base_hp`，内部按面板→手填→开战生命回退）。

    psychic.parse 解析出的 base（原文写「基础生命值上限」还是「生命值上限」）只作元数据保留，不改结算：
    精灵试用 trial-28-c 法纳斯 6898（原文「生命值上限」）战报灵盾 1,020,021 = 30% × 面板 3,400,070，
    按开战生命上限会多出英雄技定值那 1.5 万（21 次全部对不上）。7471「应为 30% × 开战生命上限」
    只是按字面推断的引擎冒烟输出，不是战报（第 2 批验收 2026-10-20）。
    """
    return api.base_hp(uid)
