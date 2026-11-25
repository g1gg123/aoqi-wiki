# -*- coding: utf-8 -*-
"""「假想下一代」时代包模板：演示**零改动 engine.py** 构建一套机制完全不同的模拟器。

它同时是 ``docs/research/2026-11-25-引擎解耦重构与换代快速构建指南.md`` 第四章的可运行示例：
换一代玩法只需要写一个本文件这样的时代包 + ``register_era()``，微内核一行都不用改。

本模板演示了六件事
==================
1. **专属资源**：单位资源「星能」（0–5，初值 2）、阵营资源「领域值」（0–10）、
   以及一个按大回合重置的资源「回合蓄力」（``reset_on="round_begin"``）。
2. **生命周期钩子**：``StarDomainSubsystem`` 用 ``on_round_begin`` 充能、``on_action_before`` 触发「星能爆发」、
   ``on_check_end`` 判「领域值 ≥ 10 提前获胜」；其余钩子只记录触发顺序（测试用）。
3. **自定义伤害管线**：并行轨道提供 ``aoqi_sim/rules/damage_pipeline.py`` 时挂上「百分比护甲减伤」管线
   （``基础 × 10000/(10000+防御)``，保底 1 点）；模块不存在或接口不匹配时**安全降级为 None**，
   绝不 ImportError（并行开发期间双向兼容）。
4. **关闭灵初子系统**：三个 ``enable_lingchu_*`` 全部为 False ⇒ 携带/通灵/奇迹零开销跳过。
5. **示例精灵处理器**：``StarWeaverHandler`` 只用 ``HandlerAPI``（含 Track A 新增的
   ``unit_resource`` / ``add_unit_resource``，缺失时安全回退），出手后与「星能」「领域值」联动。
6. **可直接跑通**：``make_example_next_scene()`` + ``run_example_next_battle()`` 就能打完整场。

注意：本模板**默认不注册**（``register=False``），不污染全局时代注册表；``aoqi_sim/eras/__init__.py``
也不导入它。需要用时显式 ``build_example_next_era(register=True)``。
"""
import math

from ..era import EraPack, EraSubsystem, ResourceSpec, register_era

EXAMPLE_NEXT_ERA_ID = "example_next"

# 资源名（集中在这里，便于文档与测试引用）
STAR_ENERGY = "星能"          # 单位资源：星能爆发要花 5 点
STAR_ENERGY_MAX = 5.0
STAR_ENERGY_INITIAL = 2.0
DOMAIN_VALUE = "领域值"        # 阵营资源：达到 10 立刻获胜
DOMAIN_MAX = 10.0
DOMAIN_BURST_GAIN = 4.0        # 一次「星能爆发」给己方领域值 +4
ROUND_CHARGE = "回合蓄力"      # 按大回合重置的演示资源
ROUND_CHARGE_MAX = 3.0

# 示例精灵的 raceId（只在本模板的 handlers 注册表里有效，不占用真实图鉴编号语义）
EXAMPLE_HANDLER_RACE_ID = 9001


class StarDomainSubsystem(EraSubsystem):
    """星域时代：大回合充能 → 出手爆发 → 领域值达标获胜。

    参数都可在构造时改，方便文档举例与测试用不同数值。
    """

    name = "star_domain"

    def __init__(self, *, domain_gain=DOMAIN_BURST_GAIN, star_cost=STAR_ENERGY_MAX,
                 round_charge=1, burst_damage=0):
        self.domain_gain = float(domain_gain)
        self.star_cost = float(star_cost)
        self.round_charge = int(round_charge)
        self.burst_damage = int(burst_damage)
        # 钩子触发顺序记录（测试与文档用；不参与任何结算）
        self.events = []
        self.bursts = 0

    # ---- 生命周期 ----

    def on_init(self, engine):
        self.events.append(("on_init",))

    def on_battle_start(self, engine):
        self.events.append(("on_battle_start",))

    def on_round_begin(self, engine, round_no):
        self.events.append(("on_round_begin", round_no))
        if self.round_charge <= 0:
            return
        # 每个大回合开始，所有存活单位「星能」+1（自动裁剪到上限 5）
        for unit in _sorted_units(engine):
            if not unit.alive:
                continue
            before = engine.unit_resource(unit.uid, STAR_ENERGY, 0.0)
            if before >= STAR_ENERGY_MAX:
                continue
            engine.add_unit_resource(unit.uid, STAR_ENERGY, self.round_charge, reason="星能充能")

    def on_round_end(self, engine, round_no):
        self.events.append(("on_round_end", round_no))

    def on_turn_begin(self, engine, team, turn_no):
        self.events.append(("on_turn_begin", team, turn_no))

    def on_turn_end(self, engine, team, turn_no):
        self.events.append(("on_turn_end", team, turn_no))

    def on_action_before(self, engine, actor_uid, ctx):
        self.events.append(("on_action_before", actor_uid))
        unit = engine.units.get(actor_uid)
        if unit is None or not unit.alive:
            return
        stars = engine.unit_resource(actor_uid, STAR_ENERGY, 0.0)
        if stars < self.star_cost:
            return
        # 「星能爆发」：消耗 5 点星能 → 己方领域值 +4 → 行动者本次出手增伤 15%
        engine.set_unit_resource(actor_uid, STAR_ENERGY, stars - self.star_cost, reason="星能爆发")
        engine.add_bonus(actor_uid, "伤害提升", 0.15, "flat", "星能爆发")
        engine.add_team_resource(unit.team, DOMAIN_VALUE, self.domain_gain, reason="星能爆发")
        self.bursts += 1
        engine._emit({"type": "星能爆发", "unit": actor_uid, "team": unit.team,
                      "cost": self.star_cost, "gain": self.domain_gain,
                      "domain": engine.team_resource(unit.team, DOMAIN_VALUE, 0.0),
                      "source": "星能爆发"})
        if self.burst_damage > 0:
            enemies = [u for u in engine.units.values() if u.alive and u.team != unit.team]
            if enemies:
                victim = min(enemies, key=lambda u: (u.hp, u.uid))
                engine.destroy(actor_uid, victim.uid, self.burst_damage, "星能爆发")

    def on_action_after(self, engine, actor_uid, ctx):
        self.events.append(("on_action_after", actor_uid))

    def on_unit_death(self, engine, uid, killer_uid):
        self.events.append(("on_unit_death", uid, killer_uid))

    def on_check_end(self, engine):
        # 领域值达标的阵营立刻获胜（优先于「全灭」判定）
        for team in (0, 1):
            if engine.team_resource(team, DOMAIN_VALUE, 0.0) >= DOMAIN_MAX:
                return (team, "domain_dominance")
        return None


def _sorted_units(engine):
    return sorted(engine.units.values(), key=lambda u: (u.team, u.slot, u.uid))


# ---- 自定义伤害管线：百分比护甲减伤 ---------------------------------------

def _stage_percent_armor(ctx):
    """单阶段管线：伤害 = 攻击 × 倍率 × 10000/(10000+防御) × 增减伤，保底 1 点。"""
    raw = float(ctx.attack)
    if raw <= 0:
        ctx.base = 1.0
        ctx.notes.append("攻击为 0：保底 1")
        ctx.done = True
        return
    armor = 10000.0 / (10000.0 + max(0.0, float(ctx.defense)))
    raw = raw * float(ctx.multiplier) * armor
    raw *= 1.0 + float(ctx.damage_up)
    raw *= 1.0 - max(-1.0, float(ctx.damage_taken_down))
    if ctx.critical:
        rules = ctx.rules or {}
        raw *= float(rules.get("crit_factor", 2.0)) + float(ctx.crit_bonus)
    if ctx.block:
        rules = ctx.rules or {}
        raw *= float(rules.get("block_factor", 0.5))
    ctx.base = float(max(1, math.floor(raw)))
    ctx.notes.append("百分比护甲减伤：防御 %s → ×%.4f，保底 1" % (ctx.defense, armor))
    ctx.done = True


def build_percent_armor_pipeline():
    """用并行轨道的 ``DamagePipeline`` 构建百分比护甲减伤管线。

    ``aoqi_sim/rules/damage_pipeline.py`` 尚未出现（或接口与预期不符）时返回 None —— 调用方据此
    不向 ``hit_damage`` 传 ``pipeline``，保证两条并行轨道任意一方先合入都不会崩。
    """
    try:
        from ..rules.damage_pipeline import DamagePipeline, DamageStage
    except Exception:                                # 模块缺失 / 导入期异常：安全降级
        return None
    try:
        return DamagePipeline("星域百分比护甲", (DamageStage("percent_armor", _stage_percent_armor),))
    except Exception:                                # 接口不匹配：同样安全降级
        return None


# ---- 示例精灵处理器（HandlerAPI） -----------------------------------------

def _read_unit_resource(api, uid, name, default=0.0):
    """读单位资源：优先用 Track A 新增的 ``api.unit_resource``，缺失时回退引擎接口。"""
    getter = getattr(api, "unit_resource", None)
    if callable(getter):
        return getter(uid, name, default)
    engine = getattr(api, "_engine", None)
    getter = getattr(engine, "unit_resource", None)
    if callable(getter):
        return getter(uid, name, default)
    unit = getattr(engine, "units", {}).get(uid) if engine is not None else None
    return getattr(unit, "era_resources", {}).get(name, default) if unit is not None else default


def _add_unit_resource(api, uid, name, delta, reason):
    adder = getattr(api, "add_unit_resource", None)
    if callable(adder):
        return adder(uid, name, delta, reason=reason)
    engine = getattr(api, "_engine", None)
    adder = getattr(engine, "add_unit_resource", None)
    if callable(adder):
        return adder(uid, name, delta, reason=reason)
    return None


def _add_team_resource(api, team, name, delta, reason):
    """阵营资源：``HandlerAPI`` 目前只透传单位资源，阵营资源走引擎接口（同样带回退）。"""
    adder = getattr(api, "add_team_resource", None)
    if callable(adder):
        return adder(team, name, delta, reason=reason)
    engine = getattr(api, "_engine", None)
    adder = getattr(engine, "add_team_resource", None)
    if callable(adder):
        return adder(team, name, delta, reason=reason)
    return None


class StarWeaverHandler(object):
    """星织者（raceId 9001）：出手后星能未满则 +1，并给己方「领域值」+1。

    只通过 ``HandlerAPI`` 访问引擎（不直接改 ``engine.units``），演示新世代的精灵机制可以完全
    写成处理器 + EraSubsystem，而不用碰 ``engine.py``。
    """

    RACE_IDS = (EXAMPLE_HANDLER_RACE_ID,)
    BASE_RACE_IDS = ()

    @staticmethod
    def register(api):
        api.on("出手后", StarWeaverHandler._after_action)

    @staticmethod
    def _after_action(api, ctx):
        actor = ctx.get("actor")
        if actor is None or actor.uid != api.owner_uid:
            return
        stars = _read_unit_resource(api, api.owner_uid, STAR_ENERGY, 0.0)
        if stars < STAR_ENERGY_MAX:
            _add_unit_resource(api, api.owner_uid, STAR_ENERGY, 1, "星织者")
        _add_team_resource(api, api.team, DOMAIN_VALUE, 1, "星织者")


def build_example_next_handlers():
    """返回示例世代要用的处理器注册表：``{raceId: 模块/类}``（``Engine(handlers=...)``）。"""
    return {EXAMPLE_HANDLER_RACE_ID: StarWeaverHandler}


# ---- 时代包与场景 ---------------------------------------------------------

def build_example_next_era(*, era_id=EXAMPLE_NEXT_ERA_ID, register=False, domain_gain=DOMAIN_BURST_GAIN,
                           star_cost=STAR_ENERGY_MAX, round_charge=1, burst_damage=0,
                           use_damage_pipeline=True):
    """构造「星域时代」EraPack；默认**不注册**（避免污染全局默认注册表）。

    灵初的三个子系统开关全部为 False：携带/通灵/奇迹不执行、没有天觉召唤、没有通灵之魂减免，
    这就是「换代」在引擎侧的全部差别 —— 没有任何 ``if era == "lingchu"`` 的分支。
    """
    subsystem = StarDomainSubsystem(domain_gain=domain_gain, star_cost=star_cost,
                                    round_charge=round_charge, burst_damage=burst_damage)
    pack = EraPack(
        id=era_id,
        name="星域时代（示例模板）",
        description="演示用的假想下一代：星能充能/爆发、领域值达标获胜、百分比护甲伤害管线。",
        default_rules={
            # 三层规则的中间层：DEFAULT_RULES -> era.default_rules -> scene.rules
            # 这里把超杀阈值改成 120，演示「新世代可以整体换掉灵初的数值口径」。
            "ult_threshold": 120,
        },
        damage_pipeline=build_percent_armor_pipeline() if use_damage_pipeline else None,
        resource_specs=(
            ResourceSpec(STAR_ENERGY, scope="unit", initial=STAR_ENERGY_INITIAL,
                         min_value=0.0, max_value=STAR_ENERGY_MAX),
            ResourceSpec(DOMAIN_VALUE, scope="team", initial=0.0, min_value=0.0, max_value=DOMAIN_MAX),
            ResourceSpec(ROUND_CHARGE, scope="unit", initial=0.0, min_value=0.0,
                         max_value=ROUND_CHARGE_MAX, reset_on="round_begin"),
        ),
        subsystems=(subsystem,),
        non_living_kinds=("异灵", "神使"),      # 新世代仍沿用「不算存活」的两类伴生
        death_cleared_statuses=frozenset(),
        combo_grant_limit=2,                    # 演示：新世代的连携额度可以不同
        round_reset_prefixes=(),
        soul_gain_reducers=(),
        formation_affixes={},                   # 演示：新世代没有灵初的阵型加成表
        whiteboard_races=(),
        enable_lingchu_carry=False,
        enable_lingchu_psychic=False,
        enable_lingchu_miracle=False,
        metadata={"source": "aoqi_sim.eras.template_next", "subsystem": subsystem},
    )
    if register:
        register_era(pack, replace=True)
    return pack


def _make_unit(team, fighter_id, slot, *, race_id=9000, name=None, hp=90000, attack=1000,
               defense=200, speed=100, handlers=(), tags=None, element="21"):
    """构造一只示例单位。

    面板的**超物攻严格大于超魔攻**：引擎用 ``damage.attack_kind`` 按双攻高低判物理/魔法，
    两者相等时会记一条「不支持（物攻与魔攻相等，无法判断伤害类型）」并放弃本次伤害结算
    —— 那样示例战斗一条伤害都不会产生，自定义伤害管线也就永远跑不到
    （2026-11-25 复核修复）。
    """
    return {
        "uid": "%d:%s" % (team, fighter_id), "team": team, "fighter_id": fighter_id,
        "race_id": race_id, "name": name or ("单位%s" % fighter_id), "slot": slot,
        "panel": {"生命": hp, "速度": speed, "超物攻": attack, "超魔攻": max(1, attack // 2),
                  "超物防": defense, "超魔防": defense, "暴击率": 0.0, "防暴率": 0.0,
                  "格挡率": 0.0, "破击率": 0.0, "起始气势": 0},
        "skills": {"normal": {"id": 1000 + int(fighter_id), "multiplier": 1.0},
                   "ultimate": {"id": 2000 + int(fighter_id), "multiplier": 2.0}},
        "relation": None, "plugins": [], "handlers": list(handlers),
        "tags": list(tags or []), "initial": None, "element": element,
    }


def make_example_next_scene(*, era_id=EXAMPLE_NEXT_ERA_ID, max_rounds=10, seed=0):
    """构造一场「星域时代」的最小对局输入（可直接喂给 ``Engine``）。"""
    units = [
        # 队 0：星织者（带处理器）+ 星卫
        _make_unit(0, 1, 0, race_id=EXAMPLE_HANDLER_RACE_ID, name="星织者", hp=90000, attack=1200,
                   handlers=["handler:%d" % EXAMPLE_HANDLER_RACE_ID], tags=["星域"]),
        _make_unit(0, 2, 1, race_id=9000, name="星卫", hp=90000, attack=800),
        # 队 1：两只暗星卫（没有处理器，用来对照）
        _make_unit(1, 3, 0, race_id=9002, name="暗星卫", hp=70000, attack=900),
        _make_unit(1, 4, 1, race_id=9002, name="暗星卫", hp=70000, attack=900),
    ]
    return {
        "version": 1,
        "era": era_id,
        "units": units,
        "heroes": {"0": None, "1": None},
        "scene": {"seed": seed, "max_rounds": max_rounds, "challenger": 0,
                  "plugins": {"0": [], "1": []}, "handlers": {"0": [], "1": []},
                  "rules": {}, "lineup": None,
                  "resources": {"0": {}, "1": {}},
                  "formation_affix": {"0": 0, "1": 0},
                  # 示例单位统一属性 21、互相 1.0 克制：既走通克制查表，又不引入额外乘区，
                  # 让伤害差异只来自「百分比护甲减伤」这一条自定义管线（避免「场景没有属性克制表」的 unsupported）。
                  "restraint": {"coeffs": {"21": {"21": 1.0}}, "weak": 1.0, "strong": 1.0},
                  "stop_on_unsupported": False},
        "sources": {"template": "aoqi_sim.eras.template_next"},
    }


def run_example_next_battle(*, register=True, seed=0, max_rounds=10, era_id=EXAMPLE_NEXT_ERA_ID):
    """注册（可选）→ 建场 → 跑完整场，返回 ``Engine.run()`` 的结果。

    返回值的 ``"era"`` 是本次使用的 ``EraPack``（含子系统的 ``events`/``bursts` 便于断言）。
    """
    from ..engine import Engine                     # 延迟导入：本模块被 era.py 间接导入时无循环

    pack = build_example_next_era(era_id=era_id, register=register)
    engine = Engine(make_example_next_scene(era_id=era_id, seed=seed, max_rounds=max_rounds),
                    {}, handlers=build_example_next_handlers(), scene_handlers={})
    result = engine.run()
    result["era"] = pack
    return result
