"""声明式伤害管线：把 hit_damage 的「逐乘区取整」拆成可组合、可替换的阶段。

**为什么要有这个文件**：旧的逐乘区伤害公式把全部乘区与取整顺序写死在
`aoqi_sim/rules/hit.py` 的一个函数里，新世代（引擎 `era.damage_pipeline`）想换一种
算法时只能复制整段代码或改 `hit.py`。这里把每一步变成独立阶段：

- `DamageContext`：一次伤害结算的全部输入 + 中间状态（`base`、`notes`、`extra`、`done`）；
- `DamageStage`：不可变的「阶段名 + 回调」；
- `DamagePipeline`：不可变的阶段序列，支持链式增删替，`run` 顺序执行并在
  `ctx.done` 为真时立即早退；
- `LINGCHU_STAGED_PIPELINE`：**逐位复刻**现行灵初逐乘区口径（与旧 `hit.py` 的
  staged 分支完全一致，含 `attack <= defense` 早退、每步 `math.floor` 与 notes 文本）。

约定：阶段回调只读写 `DamageContext`，不返回伤害值；需要「立即结束」时把
`ctx.done` 置为 `True`（`run` 在该阶段结束后停止，后续阶段不再执行）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, List, Mapping, Tuple


@dataclass
class DamageContext:
    """一次伤害结算的输入与中间状态。

    字段名与默认值和 `rules.hit.hit_damage` 的参数保持一致（前 8 个是位置参数、
    其余是关键字参数），额外增加 `base`/`notes`/`extra`/`done` 供管线使用。
    """

    attack: float
    defense: float
    multiplier: float
    damage_up: float
    damage_taken_down: float
    critical: bool
    block: bool
    rules: Mapping[str, Any]
    hero_up: float = 0.0
    hero_down: float = 0.0
    zone_factor: float = 1.0
    zone_up: float = 1.0
    zone_down: float = 1.0
    random_up: float = 0.0
    damage_taken_up: float = 0.0
    damage_down: float = 0.0
    crit_bonus: float = 0.0
    restraint: float = 1.0
    vigour: float = 1.0
    restraint_restore: bool = False
    late_up: float = 1.0
    late_down: float = 1.0
    # ---- 管线状态 ----
    base: float = 0.0
    notes: List[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    done: bool = False

    def step(self, factor: float) -> int:
        """按 `math.floor(base * factor)` 更新 base 并返回更新后的值。

        与旧 `hit.py` 的 `step()` 逐位一致：每一步都向下取整，下一步在上一步的整数上继续乘。
        """
        self.base = math.floor(self.base * factor)
        return self.base


@dataclass(frozen=True)
class DamageStage:
    """伤害管线的一个阶段：阶段名 + 回调 `fn(ctx)`（不可变）。"""

    name: str
    fn: Callable[[DamageContext], None]

    def __post_init__(self):
        if not (isinstance(self.name, str) and self.name):
            raise ValueError("伤害阶段名应为非空字符串")
        if not callable(self.fn):
            raise TypeError("伤害阶段的 fn 应可调用")


@dataclass(frozen=True)
class DamagePipeline:
    """不可变的伤害阶段序列；增删替都返回新实例，原实例不变。"""

    name: str
    stages: Tuple[DamageStage, ...] = ()

    def __post_init__(self):
        if not (isinstance(self.name, str) and self.name):
            raise ValueError("伤害管线名应为非空字符串")
        stages = tuple(self.stages)
        for stage in stages:
            if not isinstance(stage, DamageStage):
                raise TypeError("伤害管线的阶段应为 DamageStage")
        seen = set()
        duplicated = []
        for stage in stages:
            if stage.name in seen:
                duplicated.append(stage.name)
            seen.add(stage.name)
        if duplicated:
            raise ValueError("伤害管线阶段名重复：%s" % "、".join(duplicated))
        object.__setattr__(self, "stages", stages)

    def run(self, ctx: DamageContext) -> Tuple[int, List[str]]:
        """顺序执行各阶段；某阶段把 `ctx.done` 置为 True 时立即停止。

        返回 `(int(ctx.base), list(ctx.notes))`，与旧 `hit_damage` 的返回值形状一致。
        """
        for stage in self.stages:
            stage.fn(ctx)
            if ctx.done:
                break
        return int(ctx.base), list(ctx.notes)

    def stage_names(self) -> Tuple[str, ...]:
        return tuple(stage.name for stage in self.stages)

    def with_stage(self, stage: DamageStage, *, before: str = None,
                   after: str = None) -> "DamagePipeline":
        """插入新阶段并返回新管线；`before` 与 `after` 互斥，都不给时追加到末尾。"""
        if not isinstance(stage, DamageStage):
            raise TypeError("with_stage 需要 DamageStage")
        if before is not None and after is not None:
            raise ValueError("before 与 after 只能指定一个")
        if stage.name in self.stage_names():
            raise ValueError("阶段名已存在：%s" % stage.name)
        stages = list(self.stages)
        if before is not None:
            stages.insert(self._index(before), stage)
        elif after is not None:
            stages.insert(self._index(after) + 1, stage)
        else:
            stages.append(stage)
        return DamagePipeline(self.name, tuple(stages))

    def replace_stage(self, name: str, fn) -> "DamagePipeline":
        """替换同名阶段并返回新管线（阶段名与位置保持不变）；不存在时抛 ValueError。"""
        index = self._index(name)
        if isinstance(fn, DamageStage):
            replacement = DamageStage(name, fn.fn)
        elif callable(fn):
            replacement = DamageStage(name, fn)
        else:
            raise TypeError("replace_stage 的 fn 应为可调用对象或 DamageStage")
        stages = list(self.stages)
        stages[index] = replacement
        return DamagePipeline(self.name, tuple(stages))

    def without_stage(self, name: str) -> "DamagePipeline":
        """删除同名阶段并返回新管线；不存在时抛 ValueError。"""
        index = self._index(name)
        stages = list(self.stages)
        del stages[index]
        return DamagePipeline(self.name, tuple(stages))

    def _index(self, name: str) -> int:
        for index, stage in enumerate(self.stages):
            if stage.name == name:
                return index
        raise ValueError("阶段不存在：%s" % name)


# ---------------------------------------------------------------- 灵初逐乘区


def _crit_factor(ctx: DamageContext) -> float:
    """暴击倍率：暴伤提升默认加算，`crit_bonus_mode="mul"` 时乘算（旧口径）。"""
    rules = ctx.rules or {}
    if rules.get("crit_bonus_mode", "add") == "mul":
        return rules.get("crit_factor", 2.0) * (1 + ctx.crit_bonus)
    return rules.get("crit_factor", 2.0) + ctx.crit_bonus


def _block_note(rules) -> str:
    """格挡说明：2026-12-02 95 场 612 条格挡样本已把倍率实证为 0.5，不再标「近似值」。"""
    return "格挡倍率 ×%s（612 条样本实证）" % (rules or {}).get("block_factor", 0.5)


def append_crit_note(notes, rules, crit_bonus) -> None:
    """暴伤提升的近似说明（只有非零时才记，与旧 `_append_crit_note` 逐字一致）。"""
    if crit_bonus:
        notes.append("暴伤提升按乘算叠到暴击倍率（与已验证的加算不同）"
                     if (rules or {}).get("crit_bonus_mode", "add") == "mul"
                     else "暴伤提升按加算叠到暴击倍率")


def _stage_core(ctx: DamageContext) -> None:
    """核心攻防差；`attack <= defense` 时核心取 1 并在此阶段完成暴击/格挡后早退。"""
    if ctx.attack <= ctx.defense:
        ctx.base = 1.0
        ctx.notes.append("攻击不高于防御，核心取 1（精灵试用确认）")
        ctx.notes.append("逐乘区向下取整")
        # 早退分支的暴击/格挡**不再逐步取整**，而是先连乘再整体 floor（旧口径如此）：
        # 精灵试用里雷 333%/666% 打 300 万防白板核心 2 = 1 × 暴击，末炎 400% 不暴击 1、暴击 2；
        # 先取 1 再乘倍率会得到 3.33/6.66，不符。
        if ctx.critical:
            ctx.base *= _crit_factor(ctx)
            append_crit_note(ctx.notes, ctx.rules, ctx.crit_bonus)
        if ctx.block:
            ctx.base *= (ctx.rules or {}).get("block_factor", 0.5)
            ctx.notes.append(_block_note(ctx.rules))
        ctx.done = True
        return
    ctx.base = ctx.attack - ctx.defense
    ctx.notes.append("逐乘区向下取整")


def _stage_restraint(ctx: DamageContext) -> None:
    # 属性克制是攻防差之后的第一步（精灵试用 trial-18：末炎打诺雅 130 气势只有「开头」对得上，
    # 白骑士打雷排除「增伤后」；trial-2 末炎打坎德尔排除「觉醒后」）
    if ctx.restraint == 1:
        return
    ctx.base = ctx.step(ctx.restraint)
    ctx.notes.append("属性克制 ×%s" % ctx.restraint)
    if ctx.restraint_restore:
        # [逆克制不减伤]：照常乘克制并取整，再除回去（trial-22 星格打白骑士：奇数攻防差少 1）
        ctx.base = math.floor(ctx.base / ctx.restraint)
        ctx.notes.append("逆克制不减伤 ÷%s" % ctx.restraint)


def _stage_vigour(ctx: DamageContext) -> None:
    if ctx.vigour != 1:
        ctx.base = ctx.step(ctx.vigour)
        ctx.notes.append("超杀气势加成 ×%s" % ctx.vigour)


def _stage_damage_up(ctx: DamageContext) -> None:
    if ctx.damage_up != 0:
        ctx.base = ctx.step(1 + ctx.damage_up)


def _stage_zone_up(ctx: DamageContext) -> None:
    if ctx.zone_up != 1:
        ctx.base = ctx.step(ctx.zone_up)
        ctx.notes.append("来源增伤乘区 ×%.4f" % ctx.zone_up)


def _stage_hero_up(ctx: DamageContext) -> None:
    # 英雄技伤害提升紧跟觉醒增伤、在倍率之前（精灵试用 trial-16：玄皇 + 哆啦英雄技打白板 51 击唯一位置），
    # 在[伤害降低]之前（trial-17 K1：玄皇 13 击）
    if ctx.hero_up != 0:
        ctx.base = ctx.step(1 + ctx.hero_up)
        ctx.notes.append("英雄技伤害提升 ×%.4f（独立乘区）" % (1 + ctx.hero_up))


def _stage_late_up(ctx: DamageContext) -> None:
    if ctx.late_up != 1:
        ctx.base = ctx.step(ctx.late_up)
        ctx.notes.append("后置增伤乘区 ×%.4f" % ctx.late_up)


def _stage_damage_down(ctx: DamageContext) -> None:
    if ctx.damage_down != 0:
        ctx.base = ctx.step(1 - ctx.damage_down)
        ctx.notes.append("伤害降低 ×%.4f" % (1 - ctx.damage_down))


def _stage_multiplier(ctx: DamageContext) -> None:
    if ctx.multiplier != 1:
        ctx.base = ctx.step(ctx.multiplier)


def _stage_damage_taken_down(ctx: DamageContext) -> None:
    # 倍率之后先乘受击方[受伤降低]与觉醒减伤（全部试用重放拟合：909 段中唯一提升的顺序；
    # trial-17 白骑士打哆啦 1548871 只有觉醒减伤在英雄技受伤减少之前能对上）
    if ctx.damage_taken_down != 0:
        ctx.base = ctx.step(1 - ctx.damage_taken_down)


def _stage_zone_down(ctx: DamageContext) -> None:
    if ctx.zone_down != 1:
        ctx.base = ctx.step(ctx.zone_down)
        ctx.notes.append("来源减伤乘区 ×%.4f" % ctx.zone_down)


def _stage_hero_down(ctx: DamageContext) -> None:
    # 倍率与暴击之间：英雄技受伤减少 → 受伤提升 → 随机增伤（trial-17 K2：白骑士 9578170 只有英雄技
    # 受伤减少在前能对上；K3：[受伤提升]叠满 ×2.5 后核心对 5 的余数 0～4 都有，随机增伤在其后；
    # trial-11：随机增伤在倍率后、暴击前）
    if ctx.hero_down != 0:
        ctx.base = ctx.step(1 - ctx.hero_down)
        ctx.notes.append("英雄技受伤减少 ×%.4f（独立乘区）" % (1 - ctx.hero_down))


def _stage_late_down(ctx: DamageContext) -> None:
    if ctx.late_down != 1:
        ctx.base = ctx.step(ctx.late_down)
        ctx.notes.append("后置减伤乘区 ×%.4f" % ctx.late_down)


def _stage_damage_taken_up(ctx: DamageContext) -> None:
    if ctx.damage_taken_up != 0:
        ctx.base = ctx.step(1 + ctx.damage_taken_up)
        ctx.notes.append("受伤提升 ×%.4f" % (1 + ctx.damage_taken_up))


def _stage_random_up(ctx: DamageContext) -> None:
    if ctx.random_up != 0:
        ctx.base = ctx.step(1 + ctx.random_up)
        ctx.notes.append("随机增伤 ×%.4f" % (1 + ctx.random_up))


def _stage_critical(ctx: DamageContext) -> None:
    if not ctx.critical:
        return
    ctx.base = ctx.step(_crit_factor(ctx))
    append_crit_note(ctx.notes, ctx.rules, ctx.crit_bonus)


def _stage_block(ctx: DamageContext) -> None:
    # 格挡在暴击之后（精灵试用 trial-20：无限未来暴击打熊猫被格挡，872875；格挡在前会是 872874）
    if not ctx.block:
        return
    ctx.base = ctx.step((ctx.rules or {}).get("block_factor", 0.5))
    ctx.notes.append(_block_note(ctx.rules))


# 顺序必须与旧 hit.py 的 staged 分支完全一致（含每步取整），否则依赖精确伤害/notes 的单测会漂移。
LINGCHU_STAGES: Tuple[DamageStage, ...] = (
    DamageStage("core", _stage_core),
    DamageStage("restraint", _stage_restraint),
    DamageStage("vigour", _stage_vigour),
    DamageStage("damage_up", _stage_damage_up),
    DamageStage("zone_up", _stage_zone_up),
    DamageStage("hero_up", _stage_hero_up),
    DamageStage("late_up", _stage_late_up),
    DamageStage("damage_down", _stage_damage_down),
    DamageStage("multiplier", _stage_multiplier),
    DamageStage("damage_taken_down", _stage_damage_taken_down),
    DamageStage("zone_down", _stage_zone_down),
    DamageStage("hero_down", _stage_hero_down),
    DamageStage("late_down", _stage_late_down),
    DamageStage("damage_taken_up", _stage_damage_taken_up),
    DamageStage("random_up", _stage_random_up),
    DamageStage("critical", _stage_critical),
    DamageStage("block", _stage_block),
)

# 灵初（现行）逐乘区伤害管线：与旧 hit.py 的 staged 分支逐位等价。
LINGCHU_STAGED_PIPELINE = DamagePipeline("灵初逐乘区", LINGCHU_STAGES)
