"""战斗中的状态：层数、可触发次数、持续时间、分类标签与免疫。"""
import copy

# 「对方完整回合」：在持有者对方阵营的完整回合结束时递减（如给自己挂「持续2个敌阵完整回合」）；
# 「双方完整回合」：任一方完整回合结束时都递减（「持续2个完整回合，双方完整回合都计」，女娲的[隐身]）
DURATION_UNITS = ("大回合", "出手", "完整回合", "对方完整回合", "双方完整回合", "受击", "受到攻击")
TAGS = ("正面", "负面", "初级", "高级", "控制", "灵初")
NO_ACTION_STATUS_NAMES = frozenset(("无法行动", "灵力枷锁"))
# 状态参数：持有者本次受击既没有触发格挡也没有免疫时，由引擎在「受击后」移除该状态
# （第 4 批 G1-1：女帝通灵形态的[集中·全体]「受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]」）。
# 只作用于**带这个参数的那一份**状态，其他来源的[集中·全体]不受影响。
REMOVE_ON_UNBLOCKED_HIT = "remove_on_unblocked_hit"
# 状态参数：每个大回合开始时整份移除（由 Engine.begin_round 统一处理，第 4 批 G2）。
# 用于「每个大回合开始时层数清空」这类声明，不在引擎里写状态名特判。
CLEAR_ON_ROUND = "clear_on_round"
# 插件 limit 的「每次完整出手」粒度（第 4 批 G1-3：「上述效果每次完整出手仅触发1次」）：
# 同一次完整出手内同一个 group 只结算一次（跨出手不累计）。
PER_ACTION = "per_action"
WIDE_ATTACK_STATUS = "广域打击"
# 到期型状态「同源重挂累加持续回合」的白名单（实现见 StatusBook.add 的累加分支）：
# · [集中·全体]：2026-11-19 真机实证（next-e2b-7346 3/3 + e3b-7395 2/2 + 全语料 5 载体 165 次）
#   ＋ 2026-11-20（l3-r2-03-6913-stack 2/2）。
# · [执辉圣骑]：2026-11-26 真机 A 级（l3tg-b1-1，1v1）。
# M3（R2-A1）：常量本体迁到这里（原先只定义在 clauses.py），clauses.py 改为从本模块导入并保留同名符号。
ACCUMULATE_DURATION_STATUSES = frozenset(("集中·全体", "执辉圣骑"))
# 战报里能直接看到「谁获得」的状态：状态名 → 显示串 buffId。
# 重放按它把随机选人的结果同步成战报的结果（见 replay._report_status_gains 与 plugins._random_pick）。
# 依据：精灵试用 big-1d-ares 4 场、30 次超杀 207616，[连携储备] 在结算后显示串里是 buffId 40165
# （`1_40165_<批次>`；自己获得记在出手方 cn 的 ad_bfs，队友获得记在目标 tn 的 ad_bfs）。
# 只登记有证据的状态，不按名字猜。
REPORT_BUFF_IDS = {"连携储备": 40165}
# [灵力枷锁] 显示串 buffId=40099（BufferDescConfigXML「通用-灵力枷锁」）：95 场语料 108 次出现全部
# 与 ses=-1 同现（结算前出现、结算后清除）；重放执行前按它同步本条 bd 的枷锁（见 replay）。
REPORT_BUFF_IDS["灵力枷锁"] = 40099
# 引擎统一「处于变身状态 / 变身后」认定名单（单一事实来源，供 psychic_runtime、plugins、race_6248 共用）：
# · 变身：无极神虾 4856（6248 潮汐之力 / 7712、7704 通灵形态出手后）及 begin_morph（6658/7152）
# · 变身契约：7532 极变身为契约精灵（F 系列 S2 战报实证）
# · 龙形态：7580 终湮神龙形态（官方原文「视为变身」，v27-b1/b2/b3 真机实证）
# · 圣剑形态：7434 神剑重锋龙神（2026-11-27 真机 v27-b1/b3/r2-b #008 实证：触发 807712 变身后 +4、
#   计入规则 3 变身存活数、并被 7712/7704 天命选中发 43 次相邻变身[连携]）
# · 圣盾形态：7397 辉金龙皇阿瑞斯（形态类变身，待专门实机复核）
# · 爆破形态：7744 离阳龙魄·敖九（2026-12-11 周五更新裁定加入；同日 F3 真机实证：变身瞬间触发 807712 规则2 +4 魂，计入变身状态）
TRANSFORMED_STATUSES = ("变身", "变身契约", "龙形态", "圣剑形态", "圣盾形态", "爆破形态")


class StatusError(ValueError):
    pass


def _pos_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


class Status(object):
    def __init__(self, name, source, stacks=1, max_stacks=None, charges=None, duration=None, tags=(),
                 params=None, shared_key=None, stack_duration=False):
        if not (isinstance(name, str) and name):
            raise StatusError("状态名应为非空字符串")
        if not _pos_int(stacks):
            raise StatusError("状态 %s：层数应为正整数" % name)
        for key, v in (("层数上限", max_stacks), ("可触发次数", charges)):
            if v is not None and not _pos_int(v):
                raise StatusError("状态 %s：%s应为正整数或空值" % (name, key))
        if duration is not None:
            ok = (isinstance(duration, dict) and duration.get("unit") in DURATION_UNITS
                  and _pos_int(duration.get("left")))
            if not ok:
                raise StatusError("状态 %s：持续时间应包含计法（%s）和剩余次数（正整数）" %
                                  (name, "/".join(DURATION_UNITS)))
            duration = {"unit": duration["unit"], "left": duration["left"]}
        try:
            tags = frozenset(tags or ())
        except TypeError:
            raise StatusError("状态 %s：标签应为分类标签的集合" % name) from None
        if not tags <= set(TAGS):
            raise StatusError("状态 %s：标签只能取自 %s" % (name, "、".join(TAGS)))
        if params is not None and not isinstance(params, dict):
            raise StatusError("状态 %s：参数应为字典或空值" % name)
        if not isinstance(stack_duration, bool):
            raise StatusError("状态 %s：可叠加回合数标记应为布尔值" % name)
        self.name, self.source = name, source
        self.stacks = stacks if max_stacks is None else min(stacks, max_stacks)
        self.max_stacks, self.charges, self.duration = max_stacks, charges, duration
        self.tags, self.params = tags, copy.deepcopy(params or {})
        self.shared_key = shared_key
        # 「可叠加回合数」：同名同来源重新获得时把剩余回合数相加（[爆浆魔能]，7698 超杀）
        self.stack_duration = stack_duration

    def to_dict(self):
        return {"name": self.name, "source": self.source, "stacks": self.stacks, "max_stacks": self.max_stacks,
                "charges": self.charges, "duration": copy.deepcopy(self.duration), "tags": sorted(self.tags),
                "params": copy.deepcopy(self.params)}


def is_no_action_status(status):
    """状态名或参数表明获得后会令持有者跳过出手。"""
    return status.name in NO_ACTION_STATUS_NAMES or status.params.get("no_action") is True


# 按「名称 + 数值」区分的增减伤状态：同源同值再次获得时叠层，不同来源或数值各存一份；汇总时按名称相加再按
# 词条上限截断。同源永久与限时效果都叠加（白骑士 trial-14、哆啦 trial-15）：永久的合并层数，限时的各存一份
# 各自计时（希里欧斯 trial-21）。
#
# 2026-11-23 M1-I1 缺陷 1 补充：「防暴率提升」与「受伤减少」也是按数值区分的状态。
# 7698 天命「受到攻击前，获得[受伤减少·60%]与防暴率提升60%（持续4次受击）」与 6761 天命给队友的
# 「防暴率提升200%（持续1个大回合）」会挂在同一只精灵上：不按数值分开时，后获得的 60% 会按同名合并，
# 把 200% 覆盖成「60% × 2 层」并把持续时间改成 4 次受击（防暴率 2.0 → 1.2，暴击判定随之失真）。
VALUE_KEYED = frozenset(("伤害提升", "受伤降低", "受伤减少", "受伤提升", "伤害降低", "暴伤提升",
                         "固伤提升", "全伤提升", "固伤降低", "闪避率提升", "暴击蓄力", "防暴率提升"))
# 每次获得各存一份、各自计时、按份消耗的状态（不叠层、也不取长）。存法与 VALUE_KEYED 的**限时**条目完全一致
# （`add` 里各存一份 + `tick` 各自递减），区别只在消耗单位是「受击」「受到攻击」这类事件：一次事件只吃掉一份。
# [免伤]：真实口径是「两份同源 = 两份独立、按份消耗」（L3-叠加 Q1a，A−，2026-10-30）：l3fin-s1-1/3 开组里
# 7213 给 7238 的两份[免伤]各自挡下一次受击（战报 rec9、rec11 都是 0 伤害），关组 l3ss-s1-off-1 一份只挡一个
# 受击。合并成一份（次数相加 + 持续时间取长）会让第二次受击掉血，是本轮改掉的唯一与真实不符处。
# [灵力枷锁]：2026-11-22 L6 12 场真机 A 级铁证（`l6-02-double-lock-stack`，`44568031309`/`44568042208`，
# 2/2 场逐位一致）：R0 右阵 7185+6575 开战连挂 2 份给左阵白板（抵抗 0），R1 `#06` `ses=-1`、R2 `#14`
# `ses=-1` 且 `cn.ad=['0_40099_1']`、R3 `#22` `ses=1` 正常出手 ⇒ **按份独立存储与消耗**（2 份跳 2 次，
# 每次被跳过只消耗 1 份，最后 1 份消耗完才发 `0_40099`），证伪合并/刷新。存储与消耗与[免伤]同一套：
# `add` 各存一份 + `tick` 一次「出手」只吃一份（先获得的先用），`_skip_action` 每次跳过只递减一份。
PIECE_WISE = frozenset(("免伤", "灵力枷锁"))
# 注意：[隐身] **不在这里**。PIECE_WISE 的语义是「一次事件（受击/受到攻击/出手）串行只扣 1 份」，
# 而 [隐身] 是**回合计时**：同名多份必须**各自并行独立倒计时**（2026-11-22 l3f-3-q1c2-hide-dual-1/2：
# 1 个大回合版 `40275` 与 8 个敌阵完整回合版 `40192` 同体并存、时点不同地各自到期清除）。
# 它的存法见 `StatusBook.add` 的 `elif status.name == "隐身"` 分支（每次获得各存一份、不在 tick 里串行）。


class StatusBook(object):
    """全部单位的状态表。同名状态每个单位只有一份；VALUE_KEYED 中的状态按「名称 + 数值 + 来源」各一份，
    PIECE_WISE 中的状态每次获得各一份（一次事件串行只扣 1 份）；[隐身] 与「每份独立计时」的几类状态
    也是每次获得各一份，但**各份并行独立倒计时**（不串行）。"""

    def __init__(self):
        self._by_unit = {}

    def _list(self, uid):
        return self._by_unit.setdefault(uid, [])

    def get(self, uid, name):
        found = [s for s in self._by_unit.get(uid, ()) if s.name == name]
        if not found:
            return None
        # [战意激增]允许不同来源并存；当前一次性效果取最近获得的那份。
        return found[-1] if name == "战意激增" else found[0]

    def get_source(self, uid, name, source):
        """按状态名和来源精确查询。"""
        return next((s for s in self._by_unit.get(uid, ())
                     if s.name == name and s.source == source), None)

    def get_all(self, uid, name):
        """同名的全部状态（VALUE_KEYED 的状态可能有多份不同数值）。"""
        return [s for s in self._by_unit.get(uid, ()) if s.name == name]

    def has(self, uid, name):
        return self.get(uid, name) is not None

    def stacks(self, uid, name):
        s = self.get(uid, name)
        return s.stacks if s else 0

    def all(self, uid):
        return list(self._by_unit.get(uid, ()))

    def names(self, uid):
        return [s.name for s in self._by_unit.get(uid, ())]

    def _immune_by(self, uid, status):
        for s in self._by_unit.get(uid, ()):
            for group in s.params.get("immune_tags") or ():
                if group and set(group) <= status.tags:
                    return s.name
        return None

    def add(self, uid, status):
        rule = self._immune_by(uid, status)
        if rule is not None:
            return "immune", rule
        if status.shared_key is not None:
            old = next((s for s in self.get_all(uid, status.name)
                        if s.shared_key == status.shared_key), None)
        elif status.name == "战意激增":
            old = next((s for s in self.get_all(uid, status.name)
                        if s.source == status.source and s.shared_key is None), None)
        elif status.name == "决战之敌":
            # 多只雷可将同一目标选为决战之敌；按处理器来源与 owner 分别保留标记。
            owner = status.params.get("owner")
            old = next((s for s in self.get_all(uid, status.name)
                        if s.source == status.source and s.params.get("owner") == owner
                        and s.shared_key is None), None)
        elif status.name == "疗愈衰减":
            # 每次获得各存一份，回血时全部份数（含不同额度）的扣减量相加后一并移除（2026-11-21 L5 20 场真机 A 级全闭环：
            # l5-batch2-decay-q1-v2 4/4 场证实不同额度 45%+100%/100%+45% 严格相加；l5-03 2/2 场证实满血触发回血仍消耗；
            # l5-02b 2/2 场证实扣零一次性清空全部份数）。
            old = None
        elif status.name == "死亡复生":
            # 每份各存一份：每份保留自己的 hp_rate/base_hp（「恢复值 = 效果来源精灵基础生命值上限的指定比例」），
            # 死亡时按规则 revive_pick（默认 earliest FIFO）取一份结算并消耗那一份（2026-11-21 l5-01a/b/c 6/6 场真机 A 级实证，
            # 证伪 highest/latest；7545 开战先由天命 927545 拿 50%，后由解神拿 100%）。
            old = None
        elif status.name in PIECE_WISE:
            # 每次获得各存一份、各自计时、按份消耗（与 VALUE_KEYED 的限时条目同一存法）：[免伤] 两份同源时
            # 是两份独立、各挡一次受击（L3-叠加 Q1a，A−）。合并成一份会让第二次受击掉血。
            # [灵力枷锁] 同理：`l6-02` 开战 2 份各跳 1 次（2026-11-22 L6 真机 A 级）。
            old = None
        elif status.name == "隐身":
            # [隐身] 按份并行独立计时：同名多份**既不合并不取长，也不走 PIECE_WISE 的串行只扣 1 份**。
            # 真机 A 级铁证（2026-11-22 l3f-3-q1c2-hide-dual-1/2 vs -solo-1/2，2/2 场逐条同构）：
            #   ① 7529 开战自带 `40275`（持续 1 个大回合）在 #9（R2 开战 200209）独立到期清除；
            #   ② 6861 于 #5（team0 pr=1）回赠的 `40192`（持续 8 个敌阵完整回合，以施放者视角
            #      敌阵 = team0）独立留存至 #29（team0 pr=8 结束时）精确清除（8/8 零误差）；
            #   ③ solo 组对手是 7110（无 926861），整场不出现 40192 ⇒ 证伪「取长 / 覆盖 / 累加」三分支。
            # 所以每份各存一份实例、各自按自己的 duration["unit"] 独立递减；只要还剩任意 1 份即视为隐身
            # （StatusBook.has 只看有没有），死亡/驱散由 remove() 一次移除全部份数。
            old = None
        elif status.name == WIDE_ATTACK_STATUS:
            # 2026-11-23 E6c 真机实证（l2u-e6c-wide-6868-purelc-1/2，battle_id 44589299285 / 44589318579，2/2 场）：
            # 6868 满 4 层 [轮回灵力] 施放 206868（基础 2 目标），同技触发 2 层与 4 层两条 [广域打击·1]（持续 1 次出手），
            # 面对 4 只存活可见敌阵实证 2/2 场均命中全部 4 个目标（2+1+1=4），证伪 max_stacks=1 覆盖截断（2+1=3）。
            # 按份独立存储，各保留自己的 value 与 duration；出手时 engine._execute 汇总 get_all 全部份数并各自按 duration 计时。
            old = None
        elif status.name in ("生命补给", "气势补给", "天权圣令") or status.name.endswith("·计时"):
            # 每次获得各存一份，各自计时（生命补给等在下一个大回合开始时逐份结算后移除）；
            # 「·计时」是「前N个大回合各挂一份、每份持续N个完整回合」写法用的独立计时状态，
            # 多份必须分别倒计时（合并后只留 max 剩余，后面几个完整回合会少触发）。
            old = None
        elif status.name in VALUE_KEYED:
            # 同名同值按来源查找，增减伤无视积木 max_stacks、同源重得一律叠加（白骑士 trial-14、哆啦 trial-15）；
            # 不同来源各存一份，汇总时按词条上限截断。
            value = status.params.get("value")
            old = next((s for s in self.get_all(uid, status.name)
                        if s.params.get("value") == value and s.source == status.source
                        and s.shared_key is None), None)
        elif status.params.get("source_uid") is not None:
            # 带明确施放者的状态按施放者分别计时，避免不同来源覆盖彼此。
            old = next((s for s in self.get_all(uid, status.name)
                        if s.source == status.source and s.params.get("source_uid") == status.params["source_uid"]
                        and s.shared_key is None), None)
        else:
            old = next((s for s in self.get_all(uid, status.name) if s.shared_key is None), None)
        if old is None:
            self._list(uid).append(copy.deepcopy(status))
            return "added", status.name
        # 「可叠加回合数」（stack_duration）排在「每次获得各存一份」之前：它要求同名同值合成一份、
        # 剩余回合数相加（7698 的[爆浆魔能]），不能被 VALUE_KEYED 的限时分支提前 return 掉。
        # VALUE_KEYED 的状态将来若用 stack_duration，也是「层数 + 剩余回合」一起累加——status_mods 按
        # 「值 × 层数」汇总，与两份独立实例的「值 + 值」等价，差别只在到期时点（按原文口径应一起到期）。
        if (status.name in VALUE_KEYED and not status.stack_duration
                and (old.duration is not None or status.duration is not None)):
            # 限时的同源增减伤每次获得各存一份、各自计时（精灵试用 trial-21：希里欧斯两次超杀的
            # [固伤降低·5000]（持续6个己阵完整回合）先后到期，不是合并后一起到期）；永久的照旧合并层数
            self._list(uid).append(copy.deepcopy(status))
            return "stacked", status.name
        cap = None if status.name in VALUE_KEYED else (
            status.max_stacks if status.max_stacks is not None else old.max_stacks)
        old.max_stacks = cap
        old.stacks = old.stacks + status.stacks if cap is None else min(cap, old.stacks + status.stacks)
        old.charges = None if old.charges is None or status.charges is None else old.charges + status.charges
        if old.duration is None or status.duration is None:
            old.duration = None
        elif old.duration["unit"] == status.duration["unit"]:
            if status.stack_duration:
                # 「可叠加回合数」：同一状态、同一计法时把剩余回合数相加（7698 的[爆浆魔能]；
                # 与[集中·全体]的到期型累加是两条独立分支，后者行为不变）
                old.duration["left"] += status.duration["left"]
            elif status.name in ACCUMULATE_DURATION_STATUSES and status.duration["unit"] in (
                    "对方完整回合", "完整回合"):
                # 到期型同名状态同源重挂时**累加**持续回合，非取 max：
                # · [集中·全体]：2026-11-19 真机实证（next-e2b-7346 3/3 + e3b-7395 2/2 + 全语料
                #   5 载体 165 次）＋ 2026-11-20（l3-r2-03-6913-stack 2/2：6913 持续 2 个己阵完整回合，
                #   3 次授予 → 第 6 个己阵完整回合 #35 一次吐出 0_31875_1/2/3）。
                # · [执辉圣骑]：2026-11-26 真机 A 级（l3tg-b1-1，1v1）。超杀 207395 在记录 6/12/18
                #   各发一次，记录 41/47/53/59 仍逐条给盾 1,784,291（= 自身 3,568,583 × 50%），
                #   到记录 59 才一次清掉 0_31875_2/3/4 ⇒ 3 份并行、共覆盖 3+3+3 = 9 个完整回合，
                #   而不是「1 份状态最多被触发 3 次」（旧口径 5 次给盾后停在第 6 回合）。
                old.duration["left"] += status.duration["left"]
            else:
                old.duration["left"] = max(old.duration["left"], status.duration["left"])
        else:
            old.duration = dict(status.duration)
        old.params.update(copy.deepcopy(status.params))
        # 把合并结果回写到传入的这份状态上：「获得状态后」的条件（层数、次数）要读到累计值
        status.stacks, status.max_stacks = old.stacks, old.max_stacks
        status.charges, status.duration = old.charges, copy.deepcopy(old.duration)
        return "stacked", status.name

    def consume(self, uid, name, n=1):
        s = self.get(uid, name)
        if s is None or s.charges is None:
            return False
        s.charges -= n
        if s.charges <= 0:
            self.remove(uid, name)
            return True
        return False

    def consume_instance(self, uid, status, n=1):
        """只消耗指定的状态实例，供同名不同数值的蓄力效果各自计次。"""
        if status not in self._by_unit.get(uid, ()) or status.charges is None:
            return False
        status.charges -= n
        if status.charges <= 0:
            self._by_unit[uid].remove(status)
            return True
        return False

    def remove(self, uid, name):
        """移除同名状态（VALUE_KEYED 的多份一并移除），返回第一份或 None。"""
        if name == "克制变色":                   # 天命固有能力，不能驱散
            return None
        found = self.get_all(uid, name)
        for s in found:
            self._by_unit[uid].remove(s)
        return found[0] if found else None

    def remove_source(self, uid, name, source):
        """只移除指定来源的同名状态，返回首个被移除的状态或 None。"""
        if name == "克制变色":
            return None
        found = [s for s in self._by_unit.get(uid, ()) if s.name == name and s.source == source]
        for status in found:
            self._by_unit[uid].remove(status)
        return found[0] if found else None

    def remove_shared(self, uid, shared_key):
        """只移除指定共享池发放的状态实例。"""
        found = [s for s in self._by_unit.get(uid, ()) if s.shared_key == shared_key]
        for status in found:
            self._by_unit[uid].remove(status)
        return found

    def tick(self, uid, unit, only=None, skip_piece_wise=False):
        """按持续单位递减一次；only 不为 None 时只递减这些状态实例（按 id 判，第十七轮）。

        skip_piece_wise：跳过按份建模的状态（[免伤]/[灵力枷锁]）。供「免疫无法行动」分支使用——那里
        先递减一次非按份状态，按份状态的递减留给本次完整出手结束的 `_tick`，否则一次完整出手会吃掉
        2 份[灵力枷锁]（2026-11-22 L6 真机口径：一次跳过/一次出手只消耗 1 份）。
        """
        expired = []
        eaten = set()
        for s in list(self._by_unit.get(uid, ())):
            if s.shared_key is not None or s.duration is None or s.duration["unit"] != unit:
                continue
            if only is not None and id(s) not in only:
                continue
            if s.name in PIECE_WISE:
                if skip_piece_wise:
                    continue
                # 按份消耗：一次「受击」/「受到攻击」/「出手」只吃掉一份（先获得的先用），其余份留到下次事件。
                # 每份仍保留自己的剩余次数（各自计时），不合并成 max。
                if s.name in eaten:
                    continue
                eaten.add(s.name)
            s.duration["left"] -= 1
            if s.duration["left"] <= 0:
                self._by_unit[uid].remove(s)
                expired.append(s.name)
        return expired

    def clear(self, uid, name=None):
        """清空该单位的全部状态；给了 name 时只清掉这一个状态的全部份数。

        2026-11-23：e2e 的 F21 用例按 `statuses.clear(uid, "群星闪避")` 清单一状态（并带 hasattr 探测），
        旧签名只支持整单位清空。带 name 的分支只影响观望这条新用法，`clear(uid)` 的行为不变。
        【接口登记 · 审查 F6】name 参数是**为验收新增的产品接口**（唯一调用方：tests/e2e_lingchu 的
        F21 用例，用它清掉观测到的[群星闪避]以便逐次复核）。它只删除指定状态，不参与任何机制判定，
        也不被引擎内部调用；证据等级：接口语义为实测（e2e 通过），不构成机制结论。
        """
        if name is None:
            self._by_unit.pop(uid, None)
            return
        remaining = [status for status in self._by_unit.get(uid, ()) if status.name != name]
        if remaining:
            self._by_unit[uid] = remaining
        else:
            self._by_unit.pop(uid, None)
