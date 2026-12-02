"""昆吾（本体 race7560）与其皮肤（如 [炫彩] 系列，图鉴 groupRaceId 为 7560）：通灵师，通灵技 807560/807564。

天命技 927560：
1.拥有[灵初被动]；2.拥有[受伤降低·30%]；3.进入战斗时，若己阵使用神火、神草、神水精灵中相同神属性精灵数量
大于等于5位，则获得[创始合一]；若己阵使用神火、神草、神水、神无极精灵分别至少1位，且相同神属性精灵数量
小于等于3位，则获得[创始开初]
[创始开初]：通灵时，获得[战意激增·400%]，若己阵存活精灵中，包含神火、神草、神水、神无极的神属性种类
大于等于3种，则获得自身65%基础生命值上限的灵盾值，令己阵所有精灵获得暴击率提升100%与[暴伤提升·100%]
（持续2个己阵完整回合），并令敌阵拥有[格挡之力]最多的2位精灵减少400点[格挡之力]
[创始合一]：首次通灵时，令己阵所有与自身相同神属性的精灵获得[元素共鸣]（需消耗目标100点[强化之力]，
否则失效）；后续通灵时，获得[战意激增·400%]

已实现：开战按上阵精灵（relation 为 None 或契约）的当前属性发放[创始合一]/[创始开初]；「通灵」时机（重放
识别通灵事件后触发）里按二者结算[战意激增·400%]、65% 基础生命上限灵盾、己阵暴击率提升100%与
[暴伤提升·100%]（持续2个己阵完整回合）、敌阵格挡之力最多的2位各 −400；[创始合一]第1次通灵给同属性精灵
[元素共鸣]（消耗100点[强化之力]，不够则失效），第2次及以后给[战意激增·400%]。

RACE_IDS 只写本体 7560：处理器按单位输入里的 base_race_id（图鉴 groupRaceId 归一到本体，见
`aoqi_client/formation_code.py` 的 race_info）判断归属，皮肤即使 raceId 不同也走同一套回调——装配侧
（`assemble_unit` 按 race_id 判断是否有处理器、`lingchu_status` 把皮肤归到本体）与绑定侧
（`handlers.handler_for` 的 BASE_RACE_IDS 回退）都按这个口径解析。皮肤数量随版本变化，写死列表会在每次
出新皮肤后漏挂处理器。取得与该
皮肤列表等价信息的做法（需要 output/lingchu.json 或图鉴缓存，本任务按约定不读 output/）：
    import json
    pets = json.load(open("output/lingchu.json", encoding="utf-8"))   # 或 cache/ 下的图鉴导出
    sorted(int(r) for r, p in pets["pets"].items() if int(p.get("groupRaceId") or 0) == 7560)

假定（待验证）：
- 「相同神属性精灵数量小于等于3位」理解为任一属性的精灵数量都 ≤3（若写死为「任意相同属性对」则 5 位同属性
  的阵容会同时满足两条，与「否则」矛盾），因此先判 ≥5，再判四属性齐全且最大同属性数 ≤3。
- 「持续2个己阵完整回合」用状态的「完整回合」单位（该方完整回合结束递减，敌阵完整回合不递减）；引擎没有
  「己阵完整回合」这一独立单位，口径按最接近的写法取。
- 「敌阵拥有[格挡之力]最多的2位」按引擎单位计数器「格挡之力」排序，不足 2 位时有几位减几位，并列按 uid。
- 「上阵精灵」= relation 为 None 或契约，召唤物/神使/天觉契约/异灵/克隆都不算；开战统计与
  通灵时的「己阵存活精灵」都按这个口径（2026-12-02 取证：bi_44722972598 的 1:1354，前两次通灵
  （#21/#33）上阵存活属性 ≥3 种时拿到 65% 灵盾，后两次（#43/#46）只剩 {21,22} 两种、真实战报
  只有通灵技自己 30% 盾；把天觉契约 1:1364 算进去会凑满 3 种，是本条原先与战报不一致的原因）。
  判定用单位当前属性（UnitState.element）。
"""
import math

from ..status import Status

SOURCE = "处理器 昆吾 race7560"
RACE_IDS = (7560,)
BASE_RACE_IDS = (7560,)                      # 皮肤（图鉴 groupRaceId 7560）经 handler_for 回退到本处理器
TRANSLATE_SKILLS = True                      # 只负责天命；技能子句（如「出手后，获得[连击]」）仍由通用翻译
ELEMENTS = ("23", "21", "22", "27")          # 神火、神草、神水、神无极
ZHENYI = {"value": 4.0}                      # [战意激增·400%]：本次出手的伤害倍率 +4.0
POWER_COST = 100                             # [元素共鸣]消耗目标 100 点[强化之力]
SHIELD_RATE = 0.65
CRIT_RATE = 1.0                              # 暴击率提升100%
CRIT_DAMAGE = 1.0                            # [暴伤提升·100%]
DURATION = {"unit": "完整回合", "left": 2}    # 持续2个己阵完整回合
BLOCK_POWER_CUT = 400
BLOCK_POWER_TARGETS = 2

# 处理器已经实现了同样效果、由装配处（assemble.take）登记为「已由处理器覆盖」的天命原句：
# 开战按上阵精灵（relation 为 None 或契约）的当前属性发放[创始合一]/[创始开初]（on_start）。
# 注意：装配处按整条原句精确匹配，两条都要逐字照抄 coverage 的「处理器覆盖未审计」清单
# （第二条原文没有「进入战斗时，」前缀，是官方用「；」分开的第二段）。
HANDLER_COVERED_CLAUSES = (
    "进入战斗时，若己阵使用神火、神草、神水精灵中相同神属性精灵数量大于等于5位，则获得[创始合一]",
    "若己阵使用神火、神草、神水、神无极精灵分别至少1位，且相同神属性精灵数量小于等于3位，则获得[创始开初]",
)


def register(api):
    api.on("开战", on_start)
    api.on("通灵", on_psychic, when_dead=True)   # 通灵师已死时也照常触发（研究第 4 节：通灵师死亡仍通灵）


def _is_owner_race(api, owner):
    """本体 7560（含皮肤）才处理：处理器按本体注册，皮肤经 base_race_id 归一。"""
    return owner.spec.get("base_race_id") == RACE_IDS[0] or owner.spec.get("race_id") in RACE_IDS


def _is_seated(unit):
    """上阵精灵：`relation` 为 None 或「契约」（召唤物、神使、天觉、异灵、克隆都不算）。

    官方原文的「己阵存活精灵」按上阵口径理解：天觉契约等单位不占玩家布置的格子。
    2026-12-02 取证（bi_44722972598 的 7566 昆吾）：第 1/2 次通灵（记录 21/33）己阵上阵存活属性
    为 {27,23,21,22} / {27,21,22}（≥3 种）时拿到 65% 灵盾；第 3/4 次（记录 43/46）上阵存活只剩
    {21,22} 两种，真实战报只给了通灵技自己的 30% 灵盾（ab_shps 仅 1043136），没有 2260128。
    把天觉契约（1:1364，属性 24→23）算进去会凑满 3 种，正是本条与战报不一致的原因。
    """
    relation = unit.spec.get("relation")
    return not isinstance(relation, dict) or relation.get("kind") in (None, "契约")


def _element_counts(api, team):
    """该方上阵精灵的当前属性计数（relation 为 None 或契约）。"""
    counts = {}
    for unit in api.units(team=team, alive=False):
        if not _is_seated(unit):
            continue
        if unit.element is not None:
            counts[unit.element] = counts.get(unit.element, 0) + 1
    return counts


def _alive_elements(api, team):
    """该方存活**上阵精灵**的当前属性集合（口径与 `_element_counts` 相同，不含伴生单位）。"""
    return {unit.element for unit in api.units(team=team) if _is_seated(unit)}


def on_start(api, ctx):
    owner = ctx["owner"]
    if not _is_owner_race(api, owner):
        return
    counts = _element_counts(api, owner.team)
    numbers = [counts.get(element, 0) for element in ELEMENTS]
    if max(numbers) >= 5:
        api.add_status(owner.uid, _status("创始合一"), SOURCE)
    elif min(numbers) >= 1 and max(numbers) <= 3:
        api.add_status(owner.uid, _status("创始开初"), SOURCE)


def on_psychic(api, ctx):
    owner, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != owner.uid or not _is_owner_race(api, owner):
        return
    if api.has_status(owner.uid, "创始开初"):
        _kaichu(api, owner)
    if api.has_status(owner.uid, "创始合一"):
        _heyi(api, owner)


def _kaichu(api, owner):
    """[创始开初]：战意激增；己阵存活属性种类 ≥3 时给灵盾、己阵暴击率与暴伤、削敌阵格挡之力。"""
    api.add_status(owner.uid, _status("战意激增", ZHENYI), SOURCE)
    if len(_alive_elements(api, owner.team) & set(ELEMENTS)) < 3:
        return
    api.add_shield(owner.uid, math.floor(api.base_hp(owner.uid) * SHIELD_RATE), SOURCE)
    for uid in _allies(api, owner):
        api.add_status(uid, _status("暴击率提升", {"value": CRIT_RATE}, DURATION), SOURCE)
        api.add_status(uid, _status("暴伤提升", {"value": CRIT_DAMAGE}, DURATION), SOURCE)
    _cut_block_power(api, owner)


def _heyi(api, owner):
    """[创始合一]：首次通灵给己阵同属性精灵[元素共鸣]（消耗100点强化之力），之后给[战意激增]。

    「己阵所有与自身相同神属性的精灵」按除自身以外的同属性己阵精灵处理（待验证：是否含自身）；
    「需消耗目标100点[强化之力]，否则失效」按每个目标各自判定（强化之力不足的那位拿不到）。
    """
    if api.counter(owner.uid, "通灵次数") <= 1:
        for unit in api.units(team=owner.team):
            if unit.uid != owner.uid and unit.element == owner.element:
                if api.pay_power(unit.uid, "强化之力", POWER_COST, SOURCE):
                    api.add_status(unit.uid, _element_resonance(), SOURCE)
        return
    api.add_status(owner.uid, _status("战意激增", ZHENYI), SOURCE)


def _allies(api, owner):
    return [unit.uid for unit in api.units(team=owner.team)]


def _cut_block_power(api, owner):
    """敌阵[格挡之力]最多的 2 位各减 400（计数器本身不会低于 0）。"""
    enemies = [unit.uid for unit in api.units(team=1 - owner.team)]
    top = sorted(enemies, key=lambda uid: (-api.counter(uid, "格挡之力"), uid))[:BLOCK_POWER_TARGETS]
    for uid in top:
        api.add_counter(uid, "格挡之力", -BLOCK_POWER_CUT, SOURCE)


def _status(name, params=None, duration=None):
    return Status(name, SOURCE, max_stacks=1, duration=duration, tags=("灵初", "正面"), params=params)


def _element_resonance():
    return Status("元素共鸣", SOURCE, max_stacks=1, tags=("正面",))
