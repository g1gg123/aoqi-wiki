"""排位赛守阵规则（id 20、22、23、24、25、26；规则每季可能更换，状态待验证）。

id → 处理器的对照表在 `aoqi_sim/paiwei_buffs.py`：新口径按守阵玩家选的防御之力（`16_6_2` 顶层 `bi`）
只挂一条，走 `register_scene`；`register` 只给旧调用用（仍只启用 20/22/23 三条）。

本赛季（2026-11-27）排位守阵只出现 22 战意强化、24 强敌限制、26 繁花成阵；24 的官方原文整条改写
（由「削战力之和最高的 1 横排」改为「削敌阵全员双攻与暴击率，最高战力 2 位出手后解除」），
25 多职协同本季 0 样本、处理器原样保留供历史回放。规格
`docs/superpowers/specs/2026-11-28-排位新赛季防御之力-design.md`。

2026-11-29 包级法医核对（`docs/research/2026-11-29-Stage2新赛季真机法医核对与跑批预检报告.md`）：
- 24 强敌限制：`data/pvp_benchmarks/battles/bi_44701011794` 给出 A 级实证——#4 对敌阵 9 个 fighter
  （含契约 0:2092 与开战登场 0:2213）各挂 `通用-双攻降低固定值 #40128`；team 0 战力前 2 名
  7588（32288，首次出手 #22）与 7721（32000，首次出手 #27）都在出手后，解除恰好落在 #27。
- 26 繁花成阵：`bi_44700964686`（#12/#13/#16/#18）与 `bi_44701058218`（#11/#12/#13/#15、
  #65/#71/#73/#80）给出 A 级实证——99 次全体 +1500000 灵盾逐位 ±0、每大回合恰好 4 次且跨大回合重置、
  只给存活单位；吸魂「敌扣实际余量（最低 0）、守阵固定 +3」；「女精灵 ≥7 计入契约/召唤」判别性成立。
  仍未证实：是否计神使（0 样本）、[抢占先机] 的状态级证据、50% 基础生命回血、第 4 大回合起停止。
"""
import math

from ..heroes import COUNTED_CONTRACT_KINDS, counted_units
from ..jobs import BASE_JOBS, base_job
from ..rules.target import row_of
from ..status import Status


SCENE_IDS = ("scene:专职强化", "scene:战意强化", "scene:同属干扰",
             "scene:强敌限制", "scene:多职协同", "scene:繁花成阵")
# 旧调用 `register` 只启用 2026-10-04 口径的三条（id 20/22/23）；24/25/26 一律按守阵 buff_id 走 register_scene。
LEGACY_SCENE_IDS = SCENE_IDS[:3]
SOURCE_20 = "排位赛守阵规则 id 20"
SOURCE_22 = "排位赛守阵规则 id 22"
SOURCE_23 = "排位赛守阵规则 id 23"
SOURCE_24 = "排位赛守阵规则 id 24"
SOURCE_25 = "排位赛守阵规则 id 25"
SOURCE_26 = "排位赛守阵规则 id 26"

# id 24 强敌限制（2026-11-27 新版）：令敌阵全员双攻各降 15 万、暴击率降 60%，
# 待敌阵极限战斗力最高的 2 位精灵都出手后解除。
STRONG_ENEMY_ATK_DOWN = 150000
STRONG_ENEMY_ATK_STATS = ("超物攻", "超魔攻")
STRONG_ENEMY_CRIT_DOWN = 0.6

# id 26 繁花成阵（2026-11-27 新增）：女精灵 ≥7 且基础职业种类 ≤2 时触发。
FLOWER_MIN_FEMALES = 7
FLOWER_MAX_JOB_KINDS = 2
FLOWER_PREEMPT_ROUNDS = 3
FLOWER_HEAL_RATE = 0.5
FLOWER_SHIELD = 1500000
FLOWER_ABSORB_SOUL = 3
FLOWER_MAX_PER_ROUND = 4
FLOWER_MARK = "抢占先机"

# id 25 多职协同：四个基础职业齐全且最多的一种 ≥3 位时，给该职业的精灵三个状态，各持续 6 个己阵完整回合；
# 其他基础职业的精灵出手后各延长 3 个己阵完整回合：每只其他职业精灵每个大回合各 1 次
# （精灵试用 dz-zy 2026-10-28 证实，108/108）。
MULTI_JOB_MARK = "多职协同"
MULTI_JOB_DAMAGE_UP = ("伤害提升", 0.8)
MULTI_JOB_DAMAGE_DOWN = ("受伤降低", 0.3)
MULTI_JOB_TURNS = 6
MULTI_JOB_EXTEND_TURNS = 3
MULTI_JOB_DURATION_UNIT = "完整回合"


def _duration():
    """新的一份「持续 6 个己阵完整回合」（状态对象自己会拷一份，这里每次给新的更直观）。"""
    return {"unit": MULTI_JOB_DURATION_UNIT, "left": MULTI_JOB_TURNS}


def register(api):
    """旧调用：一次启用 20/22/23 三条（新口径按守阵 buff_id 走 register_scene，不启用 24/25）。"""
    for scene_id in LEGACY_SCENE_IDS:
        register_scene(api, scene_id)


def register_scene(api, scene_id):
    if scene_id == "scene:专职强化":
        api.on("开战", _specialization_start)
        api.on("大回合开始", _specialization_round_start)
        api.on("受击后", _specialization_after_hit)
    elif scene_id == "scene:战意强化":
        api.on("开战", _willpower_start)
        api.on("完整回合结束", _willpower_turn_end)
        api.on("击杀", _willpower_kill)
    elif scene_id == "scene:同属干扰":
        api.on("开战", _same_element_start)
        api.on("受击后", _same_element_after_hit)
        api.on("完整回合结束后", _same_element_turn_end)
    elif scene_id == "scene:强敌限制":
        api.on("开战", _strong_enemy_init)
        api.on("大回合开始", _strong_enemy_round_start)
        api.on("出手结算后", _strong_enemy_after_action)
    elif scene_id == "scene:多职协同":
        api.on("开战", _multi_job_start)
        api.on("受击后", _multi_job_after_hit)
        api.on("出手结算后", _multi_job_after_action)
    elif scene_id == "scene:繁花成阵":
        api.on("开战", _flower_start)
        api.on("大回合开始", _flower_round_start)
        api.on("完整回合结束后", _flower_turn_end)
    else:
        raise ValueError("未知排位赛守阵规则：%s" % scene_id)


def _lineup(api):
    """上阵精灵按格子、uid 排序；契约参战，神使和异灵等不参与职业判定。"""
    out = []
    for unit in api.units(api.team, alive=False):
        relation = unit.spec.get("relation")
        if relation is None or relation.get("kind") == "契约":
            out.append(unit)
    return sorted(out, key=lambda unit: (unit.slot, unit.uid))


def _specialization_start(api, ctx):
    by_row = {}
    for unit in _lineup(api):
        by_row.setdefault(row_of(unit.slot), []).append(unit)
    api._paiwei_special_guards = {}
    api._paiwei_special_disabled = set()
    if len(by_row) != 3:
        return
    for row, units in by_row.items():
        shields = sorted((unit for unit in units if base_job(unit.spec.get("job")) == "神盾"),
                         key=lambda unit: (unit.slot, unit.uid))
        attackers = [unit for unit in units if base_job(unit.spec.get("job")) in ("神攻", "神速")]
        if shields and len(attackers) >= 2:
            guard = shields[0]
            api._paiwei_special_guards[row] = guard.uid
            for unit in attackers:
                api.add_status(unit.uid, Status("隐身", SOURCE_20, tags=("正面",)), SOURCE_20)


def _specialization_round_start(api, ctx):
    for row, uid in api._paiwei_special_guards.items():
        if row in api._paiwei_special_disabled:
            continue
        guard = api.unit(uid)
        if guard.hp < api.base_hp(uid) * 0.5:
            _disable_special_row(api, row)
            continue
        api.add_shield(uid, api.base_hp(uid), SOURCE_20)


def _specialization_after_hit(api, ctx):
    for row, uid in api._paiwei_special_guards.items():
        if (row not in api._paiwei_special_disabled
                and api.unit(uid).hp < api.base_hp(uid) * 0.5):
            _disable_special_row(api, row)


def _disable_special_row(api, row):
    api._paiwei_special_disabled.add(row)
    for unit in _lineup(api):
        if row_of(unit.slot) != row or base_job(unit.spec.get("job")) not in ("神攻", "神速"):
            continue
        api.remove_status_source(unit.uid, "隐身", SOURCE_20)


def _willpower_start(api, ctx):
    for unit in api.units(api.team, alive=False):
        api.add_shield(unit.uid, 2000000, SOURCE_22)


def _willpower_turn_end(api, ctx):
    """己阵完整回合结束：每只存活精灵再得 1 层，层数 = 状态 stacks，倍率加成 = 层数 × 100%。

    精灵试用 zy-stack（2026-10-27，`docs/research/2026-10-27-战意强化叠层-试用结论.md`）：
    每个己阵完整回合结束都叠 1 层，出手时一次用完全部层数（引擎按 value 加倍率后整份移除），
    9 层仍全部生效、未见上限；己阵精灵死亡后全部清除见 `_willpower_kill`。
    """
    if ctx["event_team"] != api.team:
        return
    for unit in api.units(api.team):
        held = api.status_source(unit.uid, "战意激增", SOURCE_22)
        layers = (held.stacks if held is not None else 0) + 1
        # 同源再次获得会合并：stacks 加 1，params 用新值覆盖成「层数 × 100%」
        api.add_status(unit.uid, Status("战意激增", SOURCE_22, params={"value": float(layers)},
                                        tags=("正面",)), SOURCE_22)


def _willpower_kill(api, ctx):
    target = ctx["target"]
    if target is None or target.team != api.team:
        return
    for unit in api.units(api.team, alive=False):
        api.remove_status_source(unit.uid, "战意激增", SOURCE_22)


def _same_element_start(api, ctx):
    lineup = _lineup(api)
    api._paiwei_interference_used = False
    if not lineup:
        api._paiwei_interference_element = None
        return
    first, last = lineup[0], lineup[-1]
    baseline = first if api.random() < 0.5 else last
    api._paiwei_interference_element = baseline.element
    for unit in api.units(api.team, alive=False):
        if unit.uid != baseline.uid:
            api.change_element(unit.uid, baseline.element, SOURCE_23)


def _same_element_after_hit(api, ctx):
    actor, target = ctx["actor"], ctx["target"]
    if (api._paiwei_interference_used or actor is None or target is None
            or target.team != api.team or actor.team == api.team):
        return
    same_element = [unit for unit in api.units(1 - api.team)
                    if unit.uid != actor.uid and unit.element == actor.element]
    if len(same_element) >= 3:
        return
    api._paiwei_interference_used = True
    api.change_resource(1 - api.team, "通灵之魂", -2, SOURCE_23)


def _same_element_turn_end(api, ctx):
    # 任一方结束完整回合后重置，钩子在该方完整回合的其他结束效果之后执行。
    api._paiwei_interference_used = False


# ---------------------------------------------------------------- id 24 强敌限制

def _enemy_board_units(api):
    """敌阵开战时在场的上阵单位：主精灵、契约/召唤与神使。

    克隆体、异灵、天觉契约这类伴生不算上阵；战报里开战后才登场的单位开战生命为 0，`api.units`
    只取存活单位时自然排除（规格第 3.1 节）。
    """
    allowed = COUNTED_CONTRACT_KINDS + ("神使",)
    out = []
    for unit in api.units(1 - api.team):
        relation = unit.spec.get("relation")
        kind = relation.get("kind") if isinstance(relation, dict) else None
        if kind is None or kind in allowed:
            out.append(unit)
    return sorted(out, key=lambda unit: (unit.slot, unit.uid))


def _power_of(unit):
    """极限战斗力；缺失（None 或非数值）返回 None，由调用方决定按 0 计还是不生效。"""
    value = unit.spec.get("power_max")
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _strong_enemy_init(api, ctx):
    """开战：只初始化实例状态，保证「大回合开始」之前被检查也安全（规格第 3.1 节）。"""
    api._paiwei_strong_enemy_applied = []
    api._paiwei_strong_enemy_watch = set()
    api._paiwei_strong_enemy_acted = set()


def _strong_enemy_state(api):
    """读三个状态容器；开战钩子还没跑过（例如直接进大回合）时补建，避免 AttributeError。"""
    if getattr(api, "_paiwei_strong_enemy_applied", None) is None:
        _strong_enemy_init(api, None)
    return api._paiwei_strong_enemy_applied


def _strong_enemy_clear(api):
    """解除本大回合已施加的全部减益并清空三个状态容器（可重入：容器本来就空时什么都不做）。"""
    for uid, stat, delta in list(_strong_enemy_state(api)):
        api.remove_bonus(uid, stat, delta, "flat", SOURCE_24)
    api._paiwei_strong_enemy_applied = []
    api._paiwei_strong_enemy_watch = set()
    api._paiwei_strong_enemy_acted = set()


def _strong_enemy_round_start(api, ctx):
    """大回合开始：先解除上回合未解除的减益（防叠加刷新），再对敌阵全员施加新的减益。

    新版原文（2026-11-27）：大回合开始时令敌阵所有精灵获得双攻降低 15 万点、暴击率降低 60%，
    敌阵极限战斗力最高的 2 位精灵分别出手后解除。不判免疫、不判抵抗。
    """
    _strong_enemy_clear(api)
    candidates = _enemy_board_units(api)
    if not candidates:
        return
    powers = {unit.uid: _power_of(unit) for unit in candidates}
    if all(value is None for value in powers.values()):
        api.unsupported("强敌限制：敌阵缺极限战斗力，无法选定战力最高2位精灵", SOURCE_24)
        return
    missing = [uid for uid, value in powers.items() if value is None]
    if missing:
        api.report_power_fallback(
            "强敌限制：敌阵有 %d 只单位缺极限战斗力，选定战力最高2位时缺失的按 0 计" % len(missing))
    watch = sorted(candidates, key=lambda unit: (-(powers[unit.uid] or 0), unit.slot, unit.uid))[:2]
    api._paiwei_strong_enemy_watch = set(unit.uid for unit in watch)
    for unit in api.units(1 - api.team, alive=True):
        for stat in STRONG_ENEMY_ATK_STATS:
            api.add_bonus(unit.uid, stat, -STRONG_ENEMY_ATK_DOWN, "flat", SOURCE_24)
            api._paiwei_strong_enemy_applied.append((unit.uid, stat, -STRONG_ENEMY_ATK_DOWN))
        api.add_bonus(unit.uid, "暴击率", -STRONG_ENEMY_CRIT_DOWN, "flat", SOURCE_24)
        api._paiwei_strong_enemy_applied.append((unit.uid, "暴击率", -STRONG_ENEMY_CRIT_DOWN))


def _strong_enemy_after_action(api, ctx):
    """出手结算后：监控的最高战力 2 位**各自**都至少出手 1 次后，立即解除敌阵全员减益。

    只看出手者是否属于 watch，不看次数：目标 1 出手两次而目标 2 一次没出手时不能提前解除。

    2026-11-29 真机 A 级实证（`data/pvp_benchmarks/battles/bi_44701011794`）：team 0 战力前 2 名
    7588（power_max=32288，首次出手 #22）与 7721（32000，首次出手 #27）各自出手后，解除恰好落在 #27
    ——第 2 位一出手即对该批 9 个单位出现 `-通用-双攻降低固定值`（8 条，出手者自己那条不写 display）。
    """
    if not _strong_enemy_state(api):
        return
    actor = ctx["actor"]
    if actor is None or actor.uid not in api._paiwei_strong_enemy_watch:
        return
    api._paiwei_strong_enemy_acted.add(actor.uid)
    if api._paiwei_strong_enemy_watch <= api._paiwei_strong_enemy_acted:
        _strong_enemy_clear(api)


# ---------------------------------------------------------------- id 25 多职协同

def _counted_specs(api):
    """开战时计入的己阵单位（主精灵 + 契约/召唤；神使、异灵、克隆体、天觉契约不算）。"""
    counted, _excluded = counted_units([unit.spec for unit in api.units(alive=False)], api.team)
    return counted


def _multi_job_start(api, ctx):
    """开战：4 种基础职业齐全且最多的 1 种 ≥3 位时，给该职业的精灵三个限时状态。"""
    api._paiwei_multi_job_holders = []
    api._paiwei_multi_job_others = []
    api._paiwei_multi_job_extended = set()
    counted = _counted_specs(api)
    jobs = {}
    for unit in counted:
        job = base_job(unit.get("job"))
        if job in BASE_JOBS:
            jobs[job] = jobs.get(job, 0) + 1
    if len(jobs) < len(BASE_JOBS):
        return                    # 四种基础职业没有全部出现
    top = max(jobs.values())
    if top < 3:
        return
    majority = {job for job, count in jobs.items() if count == top}   # 并列最多都算（7 只上阵时不会出现，待验证）
    for unit in counted:
        job = base_job(unit.get("job"))
        if job in majority:
            _grant_multi_job(api, unit["uid"])
            api._paiwei_multi_job_holders.append(unit["uid"])
        elif job in BASE_JOBS:
            api._paiwei_multi_job_others.append(unit["uid"])


def _grant_multi_job(api, uid):
    name, value = MULTI_JOB_DAMAGE_UP
    api.add_status(uid, Status(name, SOURCE_25, params={"value": value}, duration=_duration(),
                               tags=("灵初", "正面")), SOURCE_25)
    name, value = MULTI_JOB_DAMAGE_DOWN
    api.add_status(uid, Status(name, SOURCE_25, params={"value": value}, duration=_duration(),
                               tags=("灵初", "正面")), SOURCE_25)
    api.add_status(uid, Status(MULTI_JOB_MARK, SOURCE_25, duration=_duration(), tags=("灵初", "正面")),
                   SOURCE_25)


def _multi_job_after_hit(api, ctx):
    """持有[多职协同]的单位受击后（多段攻击每段、闪避也算），敌阵通灵之魂 −1。"""
    actor, target = ctx["actor"], ctx["target"]
    if target is None or target.team != api.team:
        return
    if actor is None or actor.team == api.team:
        return
    if api.status_source(target.uid, MULTI_JOB_MARK, SOURCE_25) is None:
        return
    api.change_resource(1 - api.team, "通灵之魂", -1, SOURCE_25)


def _multi_job_after_action(api, ctx):
    """其他基础职业的精灵出手结算后，三个状态各延长 3 个己阵完整回合。

    额度按（大回合号, 出手精灵）记：每只其他职业精灵每个大回合各 1 次（精灵试用 dz-zy 2026-10-28）。
    """
    actor = ctx["actor"]
    if actor is None or actor.team != api.team:
        return
    if actor.uid not in api._paiwei_multi_job_others:
        return
    key = (api.round, actor.uid)
    if key in api._paiwei_multi_job_extended:                  # 大回合号不同，键自然不同
        return
    extended = False
    for uid in api._paiwei_multi_job_holders:
        for name in (MULTI_JOB_DAMAGE_UP[0], MULTI_JOB_DAMAGE_DOWN[0], MULTI_JOB_MARK):
            if api.extend_status(uid, name, SOURCE_25, MULTI_JOB_EXTEND_TURNS):
                extended = True
    if extended:                  # 已到期的不恢复，什么都没延长时不占用额度
        api._paiwei_multi_job_extended.add(key)


# ---------------------------------------------------------------- id 26 繁花成阵

def _flower_board_units(api):
    """己阵当前存活、独立占格的上阵单位（主精灵 + 契约/召唤）。

    同格的神使、异灵、克隆体与天觉契约不独立占格，不算站位候选（规格第 3.2 节）。
    """
    out = []
    for unit in api.units(api.team, alive=True):
        relation = unit.spec.get("relation")
        kind = relation.get("kind") if isinstance(relation, dict) else None
        if kind is None or kind in COUNTED_CONTRACT_KINDS:
            out.append(unit)
    return out


def _flower_state(api):
    """读 26 号的激活标记；开战钩子还没跑过时补建，避免 AttributeError。"""
    if getattr(api, "_paiwei_flower_active", None) is None:
        api._paiwei_flower_active = False
        api._paiwei_flower_round = 0
        api._paiwei_flower_count = 0
    return api._paiwei_flower_active


def _flower_start(api, ctx):
    """开战：女精灵 ≥7 且基础职业种类 ≤2 时激活（计数口径与英雄技一致）。"""
    api._paiwei_flower_active = False
    api._paiwei_flower_round = 0
    api._paiwei_flower_count = 0
    counted = _counted_specs(api)
    if not counted:
        return
    if any("sex" not in spec or spec.get("sex") is None for spec in counted):
        api.unsupported("繁花成阵：己阵单位缺少性别数据，无法统计女精灵数量", SOURCE_26)
        return
    females = sum(1 for spec in counted if spec.get("sex") == "女")
    job_kinds = set(base_job(spec.get("job")) for spec in counted
                    if base_job(spec.get("job")) in BASE_JOBS)
    if females >= FLOWER_MIN_FEMALES and 1 <= len(job_kinds) <= FLOWER_MAX_JOB_KINDS:
        api._paiwei_flower_active = True


def _flower_round_start(api, ctx):
    """前 3 个大回合开始：站位最前与最后的各 1 位获得[抢占先机]（同一单位只授 1 次）。"""
    if not _flower_state(api) or not (1 <= api.round <= FLOWER_PREEMPT_ROUNDS):
        return
    candidates = _flower_board_units(api)
    if not candidates:
        return
    first = min(candidates, key=lambda unit: (unit.slot // 3, unit.slot, unit.uid))
    last = min(candidates, key=lambda unit: (-(unit.slot // 3), -unit.slot, unit.uid))
    uids = [first.uid] if first.uid == last.uid else [first.uid, last.uid]
    for uid in uids:
        api.add_status(uid, Status(FLOWER_MARK, SOURCE_26, tags=("正面",)), SOURCE_26)


def _flower_turn_end(api, ctx):
    """己阵完整回合结束后：回血、全体灵盾与吸收敌阵通灵之魂各结算 1 次，每大回合最多 4 次。

    真机回放（2026-11-29 排位繁花成阵 bi=44703619285，pr 1/2/4/17/18/19/20）证实：
    敌阵通灵之魂为 0 或不足 3 点时，敌阵只扣除实际余量（最低至 0），守阵仍固定获得 3 点通灵之魂。
    仓库内可复核的同口径样本（2026-11-29 法医核对）：
    `bi_44700964686` #12 敌阵通灵条 2→0（vc=-2）同时守阵 0→3（+3）、#16 4→1（-3）、#18 1→0（-1）；
    `bi_44701058218` #11 5→2（-3）+ 0→3、#12 2→0（-2）+ 9→12（+3）。
    灵盾部分：两场共 99 次 +1500000 逐位 ±0，每大回合恰好 4 次（第 5 个完整回合起停止）、
    跨大回合重置，且只给存活单位（26B 第 4 次只有 8 个目标，t1:1073 已阵亡）。
    **仍未证实**：50% 基础生命回血（8 次触发窗口内 0 条可归因 ±0；唯一量级吻合的 26B #66
    属于当时满血的单位）、阵亡单位是否可被选中。
    """
    if not _flower_state(api) or ctx["event_team"] != api.team:
        return
    if api._paiwei_flower_round != api.round:
        api._paiwei_flower_round = api.round
        api._paiwei_flower_count = 0
    if api._paiwei_flower_count >= FLOWER_MAX_PER_ROUND:
        return
    api._paiwei_flower_count += 1
    alive_allies = api.units(api.team, alive=True)
    if alive_allies:
        lowest = min(alive_allies, key=lambda unit: (unit.hp, unit.slot, unit.uid))
        amount = int(math.floor(api.base_hp(lowest.uid) * FLOWER_HEAL_RATE))
        api.heal(lowest.uid, amount, SOURCE_26)
    for unit in alive_allies:
        api.add_shield(unit.uid, FLOWER_SHIELD, SOURCE_26)
    enemy = 1 - api.team
    loss = min(FLOWER_ABSORB_SOUL, max(0, api.resource(enemy, "通灵之魂")))
    if loss > 0:
        api.change_resource(enemy, "通灵之魂", -loss, SOURCE_26)
    api.change_resource(api.team, "通灵之魂", FLOWER_ABSORB_SOUL, SOURCE_26)
