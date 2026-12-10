# -*- coding: utf-8 -*-
"""Phase 4：推荐/扫榜的异步任务管理器 + 我方养成差异提醒器。

三块内容
--------
1. **单守阵推荐任务**：fast / standard / deep 三档预算、mode、禁选、目标守阵（守阵库 ID、
   实时守阵对象或自定义守阵 JSON）→ 后台线程跑新求解器 `aoqi_sim.solver.runner.solve_single`，实时进度与取消；
2. **批量扫榜任务**：mode / weight_mode / 候选代码或模板 Top N / max_opponents / seeds →
   后台线程跑 recommend_sweep.sweep，实时进度与取消；
3. **养成差异提醒器 analyze_build_gaps()**：读 output/roster.json（或直接给 roster dict），
   逐只出场精灵对比满配基准与目标守阵水准，给出结构化差距（不捏造 roster 里没有的字段）。

口径红线：所有结果都带 wilson_reference_only=True 与两条强制文案
（模拟参考，不承诺真实胜率 / 星灵/星神/养成方案不随阵型代码自动同步）。

任务状态只放内存（服务重启后历史任务消失）；本模块不写任何磁盘文件，也不改插件 status。
"""
import json
import logging
import os
import threading
import time
import uuid

from . import arena as arena_mod
from . import arena_config
from . import lineup as lineup_mod
from . import recommend_candidates as cand_mod
from . import recommend_eval as eval_mod
from . import recommend_sweep as sweep_mod

#: 模块日志（M4：新求解器字段跳过透传、经验池落盘失败都只记 warning，不打断主流程）
_LOG = logging.getLogger(__name__)

#: 三档预算（preset 直接交给 recommend.resolve_params；单守阵推荐时间约 20s / 1–2min / 5–8min）
BUDGETS = {"fast": "极速档（约 20–30 秒，少量候选 + 粗筛）",
           "standard": "标准档（约 1–2 分钟，模板库 + 局部搜索 + Top 精评）",
           "deep": "深度档（约 5–8 分钟，多轮变异交叉 + 更多种子）"}
BUDGET_KEYS = ("fast", "standard", "deep")
DEFAULT_BUDGET = "standard"

#: 推荐/扫榜结果的强制红线（原样输出）
REDLINES = list(arena_config.REDLINES)
#: 强制声明直接取 arena_config 的**唯一来源**（旧版局部搜索删除后不再各写一份）
DISCLAIMERS = list(arena_config.DISCLAIMERS)

MAX_JOBS = 40                      # 内存里最多保留的任务数（超过丢最老的已结束任务）
JOB_ID_RE_LEN = 12

#: holdout 种子数上限（Phase 2 / P2-5）：**未传 = None**（2026-12-09 起继承求解器 preset
#: 默认值：standard 10 颗 / deep 16 颗 / fast 0 颗，起点由 `holdout_seed_start` 决定）；
#: 显式传 0 才是关闭，1–100 按传入值跑。
HOLDOUT_SEEDS_MAX = 100

# M4（2026-12-06）：求解器后端与经验池
# ----------------------------------------------------------------
#: 单守阵推荐认的后端（全部走 aoqi_sim.solver.runner；旧版局部搜索已移除）
RECOMMEND_SOLVERS = ("pymoo", "pymoo_nsga2", "pymoo_ga")
#: 环境池扫榜认的后端（全部走 solve_pool 的环境池求解）
SWEEP_SOLVERS = ("map_elites", "pyribs", "pymoo", "pymoo_nsga2", "pymoo_ga")
#: 两个入口的默认后端（与前端 web/js/recommend/data.js 的 DEFAULT_SOLVER 同口径）
DEFAULT_SOLVER = "pymoo"
#: 会跑「新求解器」的后端——也是跑完会自动落盘经验池的后端
SOLVER_BACKENDS = ("pymoo", "pymoo_nsga2", "pymoo_ga", "map_elites", "pyribs")
#: 每个后端需要的求解器依赖（import 名）
SOLVER_DEPS = {
    "pymoo": ("pymoo", "ortools"),
    "pymoo_nsga2": ("pymoo", "ortools"),
    "pymoo_ga": ("pymoo", "ortools"),
    "map_elites": ("ribs", "ortools"),
    "pyribs": ("ribs", "ortools"),
}
#: speed_margin_min 的合法区间（全队速度差，单位是速度点）
SPEED_MARGIN_RANGE = (-5000.0, 10000.0)
#: portfolio_size / anchor_size 的合法区间（后端内部还会再按自己的口径收窄）
PORTFOLIO_SIZE_RANGE = (1, 6)
ANCHOR_SIZE_RANGE = (5, 50)


class JobError(ValueError):
    """任务参数不合法（中文原因，HTTP 层映射成 400）。"""


class _Cancelled(Exception):
    """任务被取消（内部信号，不对外抛出）。"""


# ================================================================ 参数校验

def _as_mode(value, default=None):
    try:
        return arena_config.normalize_mode(value, default=default)
    except arena_config.ModeRuleError as exc:
        raise JobError(str(exc))


def validate_bans(body):
    """请求体 → BanList（兼容 bans 对象与三个平铺字段）。"""
    body = body if isinstance(body, dict) else {}
    try:
        item = arena_config.normalize_bans(body.get("bans"))
        flat = arena_config.BanList(body.get("banned_species"), body.get("banned_heroes"),
                                    body.get("banned_psychics"))
    except arena_config.ModeRuleError as exc:
        raise JobError(str(exc))
    return item.merged(flat)


def validate_budget(value):
    text = str(value or DEFAULT_BUDGET).strip().lower()
    if text not in BUDGETS:
        raise JobError("预算档位只能是：%s（收到 %r）" % ("、".join(BUDGET_KEYS), value))
    return text


def _int_field(body, name, low=None, high=None, default=None):
    value = body.get(name, default)
    if value is None or value == "":
        return default
    # 阶段二 A2：workers 显式给 0 = 要自适应默认并发（与未传同义），不在参数层报错。
    if name == "workers" and value == 0:
        return None
    if isinstance(value, bool):
        raise JobError("%s 应为整数（收到布尔值）" % name)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise JobError("%s 应为整数（收到 %r）" % (name, value))
    if low is not None and number < low:
        raise JobError("%s 不能小于 %d（收到 %d）" % (name, low, number))
    if high is not None and number > high:
        raise JobError("%s 不能大于 %d（收到 %d）" % (name, high, number))
    return number


def _bool_field(body, name, default=True):
    value = body.get(name, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise JobError("%s 应为布尔值（收到 %r）" % (name, value))
    return value


def _int_list_field(body, name):
    """整数列表字段（支持数组或「逗号/空格/分号/#」分隔字符串）；只保留正整数。

    M4：`must_include_species` 用它——周五新精灵强制入阵时前端可能传 `"7788, 7789"`，
    也可能直接传 `[7788, 7789]`；非法片段直接丢弃（与前端 parseIds 同口径），
    不做「有非法值就整单 400」，避免用户只是多打了个逗号就提交失败。
    """
    value = body.get(name) if isinstance(body, dict) else None
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        value = [part for part in value.replace("\n", ",").replace(";", ",")
                 .replace("，", ",").replace("#", ",").split(",")]
        parts = []
        for chunk in value:
            parts.extend(chunk.split())
        value = parts
    if isinstance(value, bool) or not isinstance(value, (list, tuple, set)):
        raise JobError("%s 应为整数列表（收到 %r）" % (name, value))
    out = []
    for item in value:
        if isinstance(item, bool):
            continue
        text = str(item).strip()
        if not text:
            continue
        try:
            number = int(text)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in out:
            out.append(number)
    return out


def _float_field(body, name, low=None, high=None, default=None):
    """可选浮点字段（None/空串 → default；越界抛 JobError）。"""
    value = body.get(name) if isinstance(body, dict) else None
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise JobError("%s 应为数值（收到布尔值）" % name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise JobError("%s 应为数值（收到 %r）" % (name, value))
    if number != number:
        raise JobError("%s 不能是 NaN" % name)
    if low is not None and number < low:
        raise JobError("%s 不能小于 %s（收到 %s）" % (name, low, number))
    if high is not None and number > high:
        raise JobError("%s 不能大于 %s（收到 %s）" % (name, high, number))
    return number


def _choice_field(body, name, choices, default):
    """枚举字段（大小写与首尾空白无关；非法值抛 JobError）。"""
    value = body.get(name) if isinstance(body, dict) else None
    text = str(value if value is not None else "").strip().lower()
    if not text:
        return default
    if text not in choices:
        raise JobError("%s 只能是：%s（收到 %r）" % (name, "、".join(choices), value))
    return text


def solver_available(solver):
    """后端在当前 Python 环境里是否可用（空串按默认后端算）。"""
    text = str(solver or "").strip().lower()
    if not text:
        return True
    return solver_missing_deps(text) == ()


def solver_missing_deps(solver):
    """后端缺哪些依赖（import 名元组）；未知后端返回空元组（交给上层报「不支持」）。"""
    text = str(solver or "").strip().lower()
    needed = SOLVER_DEPS.get(text)
    if not needed:
        return ()
    try:
        from aoqi_sim import solver as solver_pkg
    except Exception:                                    # noqa: BLE001 - 缺依赖只会更严格
        return tuple(needed)
    report = solver_pkg.dependency_report()
    return tuple(name for name in needed if not report.get(name))


def solver_hint(solver):
    """缺依赖时的中文安装提示（依赖齐全返回空串）。"""
    missing = solver_missing_deps(solver)
    if not missing:
        return ""
    try:
        from aoqi_sim import solver as solver_pkg
    except Exception:                                    # noqa: BLE001
        solver_pkg = None
    hint = (solver_pkg.install_hint() if solver_pkg is not None else "") or ""
    head = ("求解器后端 %s 需要 %s，当前 Python 环境里没有：请改用项目里的 "
            "Python 3.10 独立环境 .venv-solver" % (solver, "、".join(missing)))
    return head if not hint else head + "\n" + hint


def require_solver(solver):
    """求解器后端缺依赖 → 抛 JobError（HTTP 400，中文提示），绝不崩溃。

    空串按默认后端 `DEFAULT_SOLVER`（pymoo）算；旧版局部搜索已移除，
    这里不再有任何「永远可用」的旁路。
    """
    text = str(solver or "").strip().lower() or DEFAULT_SOLVER
    if solver_available(text):
        return text
    raise JobError(solver_hint(text))


def default_collect_experience(solver):
    """未显式给 collect_experience 时的默认值：新求解器跑完自动落盘经验池。

    旧版局部搜索删除后，能选的后端全是新求解器（SOLVER_BACKENDS），所以默认恒为 True；
    保留 solver 形参只为兼容既有调用点与测试的签名。
    """
    return True


def _collect_field(body, solver):
    """collect_experience：显式布尔值优先，缺省按后端决定。"""
    value = body.get("collect_experience") if isinstance(body, dict) else None
    if value is None:
        return default_collect_experience(solver)
    if not isinstance(value, bool):
        raise JobError("collect_experience 应为布尔值（收到 %r）" % (value,))
    return value


def _codes_field(value):
    """codes → 去空白的阵型代码列表（接受列表或逗号分隔字符串）。"""
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        value = [part.strip() for part in value.replace("\n", ",").split(",")]
    if not isinstance(value, (list, tuple)):
        raise JobError("codes 应为 AQ…LEGEND 阵型代码列表")
    out = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def default_workers():
    """Web 任务未显式给 workers 时的默认并发度（阶段二 A2）：环境变量可覆写。"""
    raw = os.environ.get("AOQI_SOLVER_DEFAULT_WORKERS")
    if raw not in (None, "") :
        try:
            value = int(raw)
            if value >= 1:
                return min(value, 32)
        except (TypeError, ValueError):
            pass
    return min(max(os.cpu_count() or 1, 1), 8)


def resolve_workers(value):
    """显式 1 保留单进程；None / 0（0 应在参数层已归一）→ 自适应默认。"""
    if value is None:
        return default_workers()
    number = int(value)
    return number if number >= 1 else default_workers()


def validate_recommend_payload(body):
    """POST /api/recommend/jobs 的请求体 → 规范化参数字典。

    Phase 2（P2-5）：新增 `holdout_seeds`（0–100，**默认 0**，仅透传不增加线上默认耗时），
    以及人工基线的兼容键位（`baseline_codes` / `baseline_file`，可选）。越界一律 400（中文原因）。

    M4（2026-12-06）：新增求解器后端与硬约束字段，**全部带向后兼容默认值**：

    - `solver`：`pymoo`（默认）/ `pymoo_nsga2` / `pymoo_ga`（旧版局部搜索已移除）；
    - `must_include_species`：必带精灵本体 raceId 列表（周五新精灵强制入阵）；
    - `speed_margin_min`：先手速度余量下限（None = 不限；-5000~10000）；
    - `zero_template`：零模板冷启动开关（默认 False）；
    - `collect_experience`：经验池落盘开关。**未传时默认 True**（M4 的「跑完自动落盘」）。
    """
    if body is None:
        body = {}
    if not isinstance(body, dict):
        raise JobError("请求体应为 JSON 对象")
    mode = _as_mode(body.get("mode"), default=arena_config.MODE_RANKED)
    bans = validate_bans(body)
    budget = validate_budget(body.get("budget"))
    solver = _choice_field(body, "solver", RECOMMEND_SOLVERS, DEFAULT_SOLVER)
    params = {"kind": "recommend", "mode": mode, "budget": budget, "bans": bans,
              "top": _int_field(body, "top", 1, 20, 5),
              "workers": _int_field(body, "workers", 1, 32, None),
              "verify": bool(body.get("verify", True)),
              "affix": _int_field(body, "affix", 0, 9, None),
              # 未传 = None（继承求解器 preset 默认值，standard 10 / deep 16 颗）；
              # 显式填 0 才是真的关闭。越界仍 400。
              "holdout_seeds": _int_field(body, "holdout_seeds", 0, HOLDOUT_SEEDS_MAX, None),
              "baseline_codes": _codes_field(body.get("baseline_codes")),
              "baseline_file": (str(body.get("baseline_file")).strip()
                                if body.get("baseline_file") else None),
              # ---- M4：求解器后端 + 硬约束 + 经验池 ----
              "solver": solver,
              "must_include_species": _int_list_field(body, "must_include_species"),
              "speed_margin_min": _float_field(body, "speed_margin_min",
                                               *SPEED_MARGIN_RANGE, None),
              "zero_template": _bool_field(body, "zero_template", False),
              "collect_experience": _collect_field(body, solver)}
    params["bi"] = _int_field(body, "bi", 1, None, None)
    opponent = body.get("opponent")
    if opponent is not None:
        if not isinstance(opponent, dict):
            raise JobError("opponent 应为守阵 JSON 对象")
        opponent = dict(opponent)
        if params["bi"] and mode == arena_config.MODE_RANKED:
            # 显式选择排位防御之力时以请求为准（覆盖守阵 JSON 里的旧值）
            opponent["defense_buff"] = params["bi"]
        params["opponent"] = opponent
        params["scene"] = body.get("scene") or None
    else:
        source = body.get("capture") if isinstance(body.get("capture"), dict) else {}
        params["opponent_id"] = (body.get("opponent_id") or source.get("opponent_id")
                                 or body.get("capture_id"))
        params["capture"] = {"task": body.get("task") or source.get("task"),
                             "uid": _int_field(body, "uid", 1, None, None)
                                    if body.get("uid") is not None else source.get("uid"),
                             "name": body.get("name") or source.get("name"),
                             "file": body.get("capture_file") or source.get("file"),
                             "index": _int_field(body, "capture_index", 0, None, None)
                                      if body.get("capture_index") is not None
                                      else source.get("index")}
        params["scene"] = body.get("scene") or None
    has_target = bool(params.get("opponent") or params.get("opponent_id")
                      or any(params.get("capture", {}).get(key) not in (None, "", [])
                             for key in ("task", "uid", "name", "file", "index")))
    params["auto_opponent"] = not has_target
    return params


def validate_sweep_payload(body):
    """POST /api/recommend/sweep/jobs 的请求体 → 规范化参数字典。"""
    if body is None:
        body = {}
    if not isinstance(body, dict):
        raise JobError("请求体应为 JSON 对象")
    try:
        mode = sweep_mod.normalize_sweep_mode(body.get("mode"), default=sweep_mod.MODE_ALL)
    except arena_config.ModeRuleError as exc:
        raise JobError(str(exc))
    weight = str(body.get("weight_mode") or body.get("weight") or "rank").strip().lower()
    if weight not in sweep_mod.WEIGHT_MODES:
        raise JobError("加权模式只能是：%s（收到 %r）"
                       % ("、".join(sweep_mod.WEIGHT_MODES), body.get("weight_mode")))
    has_explicit_bans = any(body.get(key) is not None for key in
                            ("bans", "banned_species", "banned_heroes", "banned_psychics"))
    # M4：环境池后端与硬约束（默认 pymoo；旧版局部搜索已移除）
    solver = _choice_field(body, "solver", SWEEP_SOLVERS, DEFAULT_SOLVER)
    return {"kind": "sweep", "mode": mode, "weight_mode": weight,
            # 未显式给禁选时传 None：sweep 内部按 use_saved_bans 决定是否合并持久化配置
            "bans": validate_bans(body) if has_explicit_bans else None,
            "use_saved_bans": _bool_field(body, "use_saved_bans", True),
            "codes": _codes_field(body.get("codes")),
            "max_candidates": _int_field(body, "max_candidates", 1, 20, 5),
            "max_opponents": _int_field(body, "max_opponents", 1, None, None),
            "seeds": _int_field(body, "seeds", 1, sweep_mod.MAX_SEEDS, sweep_mod.DEFAULT_SEEDS),
            "workers": _int_field(body, "workers", 1, 32, None),
            "affix": _int_field(body, "affix", 0, 9, None),
            "query": body.get("q") or body.get("query") or None,
            "capture_file": body.get("capture_file") or None,
            "top_k": _int_field(body, "top_k", 1, 20, sweep_mod.DEFAULT_TOP_K),
            # ---- M4：求解器后端 + 硬约束 + 互补阵容包 + 经验池 ----
            "solver": solver,
            "must_include_species": _int_list_field(body, "must_include_species"),
            "speed_margin_min": _float_field(body, "speed_margin_min",
                                             *SPEED_MARGIN_RANGE, None),
            "portfolio_size": _int_field(body, "portfolio_size", *PORTFOLIO_SIZE_RANGE, 3),
            "anchor_size": _int_field(body, "anchor_size", *ANCHOR_SIZE_RANGE, None),
            "zero_template": _bool_field(body, "zero_template", False),
            "collect_experience": _collect_field(body, solver)}


# ================================================================ 养成差异提醒器

#: roster.json 里真实存在、本提醒器会检查的维度
CHECKED_FIELDS = ("owned", "level", "power", "stargod", "astrolabe", "badge", "shenjue",
                  "strengthen_power", "resist_power")
#: roster.json 里没有对应字段、明确不判断的维度（不捏造）
UNAVAILABLE_FIELDS = ("觉醒", "星轮觉醒阶数", "传说进化",
                      "背包导出（output/roster.json）没有这三项的独立字段，本提醒器不做判断")

SEVERITY_ORDER = {"high": 3, "medium": 2, "low": 1}
SEVERITY_LABELS = {"high": "高危", "medium": "中", "low": "低"}


def _roster_pets(roster):
    pets = (roster or {}).get("pets") if isinstance(roster, dict) else None
    if isinstance(pets, dict):
        pets = list(pets.values())
    return [pet for pet in (pets or ()) if isinstance(pet, dict)]


def load_roster_data(roster=None, roster_path=None):
    """roster dict 优先；否则读路径（默认 output/roster.json）；读不到抛 ValueError。"""
    if isinstance(roster, dict) and roster.get("pets") is not None:
        return roster
    path = roster_path or os.path.join(eval_mod.ROOT, "output", "roster.json")
    if not os.path.isfile(path):
        raise ValueError("找不到背包导出（%s）：先运行 roster_main.py 导出背包" % path)
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as exc:
        raise ValueError("背包导出读取失败（%s）：%s" % (path, exc))
    if not isinstance(data, dict):
        raise ValueError("背包导出应为 JSON 对象：%s" % path)
    return data


def _roster_index(roster):
    """(按 race_id, 按 base_race_id) → 背包精灵列表（只保留最强实例）。"""
    by_race, by_base = {}, {}
    for pet in _roster_pets(roster):
        race = eval_mod._as_int(pet.get("race_id"))
        base = eval_mod._as_int(pet.get("base_race_id")) or race
        if race is not None:
            by_race.setdefault(race, []).append(pet)
        if base is not None:
            by_base.setdefault(base, []).append(pet)
    return by_race, by_base


def _best_pet(pets):
    def key(pet):
        return (eval_mod._as_int(pet.get("power")) or 0, eval_mod._as_int(pet.get("level")) or 0,
                eval_mod._as_int(pet.get("instance_id")) or 0)
    return max(pets, key=key) if pets else None


def _base_of_from_roster(roster):
    """raceId → 本体（只靠背包里的 base_race_id；查不到时用自身）。"""
    mapping = {}
    for pet in _roster_pets(roster):
        race = eval_mod._as_int(pet.get("race_id"))
        base = eval_mod._as_int(pet.get("base_race_id")) or race
        if race is not None:
            mapping[race] = base
    return lambda race: mapping.get(int(race), int(race))


def _decode_attacker(attacker=None, code=None, roster=None):
    """攻阵（阵容规格或 AQ…LEGEND）→ (plan, 中文警告)。"""
    warnings = []
    if isinstance(attacker, dict):
        plan = {"mains": list(attacker.get("mains") or ()),
                "links": list(attacker.get("links") or ()),
                "hero": attacker.get("hero"), "psychic": attacker.get("psychic")}
        return plan, warnings
    text = code or (attacker if isinstance(attacker, str) else None)
    if not text:
        raise ValueError("需要 lineup 或 formation_code（AQ…LEGEND）")
    try:
        decoded = eval_mod.decode(str(text).strip())
    except Exception as exc:                                # noqa: BLE001
        raise ValueError("阵型代码无法解析：%s：%s" % (type(exc).__name__, exc))
    if roster is not None and isinstance(roster, dict):
        try:
            decoded = cand_mod.normalize_races(decoded, _base_of_from_roster(roster))
        except Exception as exc:                            # noqa: BLE001 - 归并不了按原样
            warnings.append("皮肤→本体归并失败，按代码原值解析：%s" % exc)
    return cand_mod.lineup_of_code(decoded), warnings


def _opponent_reference(opponent):
    """目标守阵 → {power_mean, power_total, unit_count, name}（拿不到就 None）。"""
    if not isinstance(opponent, dict):
        return None
    powers = []
    records = opponent.get("records")
    if isinstance(records, dict):
        records = list(records.values())
    for record in records or ():
        if not isinstance(record, dict):
            continue
        value = eval_mod._as_int(record.get("xzdl"))
        if value is None:
            value = eval_mod._as_int(record.get("zdl"))
        if value:
            powers.append(value)
    formation = opponent.get("formation") or opponent.get("cf") or {}
    total = eval_mod._as_int((formation or {}).get("zdl"))
    if total is None:
        total = eval_mod._as_int(opponent.get("power"))
    if powers or total:
        return {"name": opponent.get("name"), "unit_count": len(records or ()),
                "power_total": total,
                "power_mean": (sum(powers) / float(len(powers))) if powers else None}
    return None


def _gap(field, severity, detail, suggestion=None):
    return {"field": field, "label": field, "severity": severity, "detail": detail,
            "suggestion": suggestion}


def _progression_of(pet):
    value = pet.get("progression") if isinstance(pet, dict) else None
    return value if isinstance(value, dict) else {}


def _stargod_gaps(pet, benchmarks):
    gaps = []
    progression = _progression_of(pet)
    slots = progression.get("stargod")
    if not isinstance(slots, list) or not slots:
        return [_gap("stargod", "high", "星神缺失（背包里没有星神孔位数据）", "先补满星神孔位")]
    slots = [slot for slot in slots if isinstance(slot, dict)]
    expected = benchmarks.get("stargod_slots") or 8
    if len(slots) < expected:
        gaps.append(_gap("stargod", "medium",
                         "星神孔位 %d/%d" % (len(slots), expected), "把星神孔位补满"))
    levels = [eval_mod._as_int(slot.get("level")) or 0 for slot in slots]
    full = benchmarks.get("stargod_level") or 8
    low = [level for level in levels if level < full]
    if low:
        gaps.append(_gap("stargod", "medium",
                         "星神等级最低 %d（参考满级 %d）" % (min(low), full), "优先升主力星神等级"))
    inactive = [slot for slot in slots if slot.get("active") is False]
    if inactive:
        gaps.append(_gap("stargod", "low", "有 %d 个星神孔位未生效" % len(inactive)))
    return gaps


def _astrolabe_gaps(pet, benchmarks, base):
    gaps = []
    progression = _progression_of(pet)
    entries = progression.get("astrolabe")
    if not isinstance(entries, list) or not entries:
        return [_gap("astrolabe", "high", "星灵缺失（背包里没有天迹星轮数据）", "先点亮星轮核心与星灵")]
    entries = [entry for entry in entries if isinstance(entry, dict)]
    stars = [entry for entry in entries if str(entry.get("kind") or "") in ("星灵", "专属星灵")]
    unlit = [entry for entry in entries if entry.get("lit") is False]
    if unlit:
        gaps.append(_gap("astrolabe", "high",
                         "有 %d 个星轮/星灵未点亮（%s）"
                         % (len(unlit), "、".join(str(entry.get("name") or entry.get("id"))
                                                  for entry in unlit[:3])),
                         "先点亮未点亮的星灵"))
    expected = (benchmarks.get("astrolabe_stars") or {}).get(base)
    if stars and expected and len(stars) < expected:
        gaps.append(_gap("astrolabe", "medium",
                         "星灵槽位 %d/%d（同本体参考）" % (len(stars), expected),
                         "补齐星灵槽位"))
    exclusive = [entry for entry in stars
                 if str(entry.get("kind") or "") == "专属星灵" and entry.get("twinkle") is False]
    if exclusive:
        gaps.append(_gap("astrolabe", "low", "专属星灵未闪耀（二阶）", "条件允许时补闪耀"))
    return gaps


def _badge_gaps(pet):
    gaps = []
    entries = _progression_of(pet).get("badge")
    if not isinstance(entries, list) or not entries:
        return [_gap("badge", "high", "元魂缺失（背包里没有元魂数据）", "先装备元魂")]
    entries = [entry for entry in entries if isinstance(entry, dict)]
    inactive = [entry for entry in entries if entry.get("active") is False]
    if inactive:
        gaps.append(_gap("badge", "medium",
                         "有 %d 个元魂未激活（%s）"
                         % (len(inactive), "、".join(str(entry.get("name") or entry.get("id"))
                                                     for entry in inactive[:3])),
                         "激活元魂"))
    return gaps


def _shenjue_gaps(pet, benchmarks=None):
    """源兽神觉：progression.shenjue 是**对象**（id/name/star_level/stage_level），不是列表。"""
    entry = _progression_of(pet).get("shenjue")
    if not isinstance(entry, dict) or not entry.get("id"):
        return [_gap("shenjue", "high", "源兽神觉缺失（背包里没有神觉数据）", "补源兽神觉")]
    gaps = []
    benchmarks = benchmarks or {}
    for key, label, bench_key in (("star_level", "星级", "shenjue_star"),
                                  ("stage_level", "阶数", "shenjue_stage")):
        try:
            value = int(entry.get(key))
        except (TypeError, ValueError):
            continue
        full = benchmarks.get(bench_key)
        if full and value < full:
            gaps.append(_gap("shenjue", "low", "源兽神觉%s %d（背包最高 %d）" % (label, value, full),
                             "按需提升神觉%s" % label))
    return gaps


def _benchmarks(roster):
    """背包整体基准（全部从真实数据取最大值，不写死猜测值）。"""
    stargod_levels, stargod_slots = [], []
    shenjue_star, shenjue_stage = [], []
    astrolabe_stars, stars_by_base = {}, {}
    for pet in _roster_pets(roster):
        progression = _progression_of(pet)
        slots = [slot for slot in (progression.get("stargod") or ()) if isinstance(slot, dict)]
        if slots:
            stargod_slots.append(len(slots))
            stargod_levels.extend(eval_mod._as_int(slot.get("level")) or 0 for slot in slots)
        shenjue = progression.get("shenjue") if isinstance(progression.get("shenjue"), dict) else {}
        for key, bucket in (("star_level", shenjue_star), ("stage_level", shenjue_stage)):
            try:
                bucket.append(int(shenjue.get(key)))
            except (TypeError, ValueError):
                pass
        stars = [entry for entry in (progression.get("astrolabe") or ())
                 if isinstance(entry, dict)
                 and str(entry.get("kind") or "") in ("星灵", "专属星灵")]
        if stars:
            base = eval_mod._as_int(pet.get("base_race_id")) or eval_mod._as_int(pet.get("race_id"))
            if base is not None:
                stars_by_base[base] = max(stars_by_base.get(base, 0), len(stars))
            astrolabe_stars[len(stars)] = astrolabe_stars.get(len(stars), 0) + 1
    return {"stargod_level": max(stargod_levels) if stargod_levels else None,
            "stargod_slots": max(stargod_slots) if stargod_slots else None,
            "shenjue_star": max(shenjue_star) if shenjue_star else None,
            "shenjue_stage": max(shenjue_stage) if shenjue_stage else None,
            "astrolabe_stars": stars_by_base,
            "astrolabe_star_counts": astrolabe_stars}


def _item_of_unit(unit, roster, by_race, by_base, base_of, benchmarks, reference, max_level):
    """一只出场精灵 → 差异条目。"""
    race = eval_mod._as_int(unit.get("race"))
    base = base_of(race) if race is not None else None
    pet = _best_pet(by_race.get(race) or by_base.get(base) or [])
    pos = unit.get("slot")
    kind = unit.get("kind") or ("main" if unit.get("owner_slot") is None else "link")
    item = {"species_id": race, "base_species_id": base, "pos": (pos + 1) if isinstance(pos, int) else None,
            "slot": pos, "kind": kind, "owned": pet is not None,
            "instance_id": None, "name": None, "level": None, "power": None,
            "severity": "high" if pet is None else "low", "gaps": [], "summary": ""}
    if pet is None:
        item["name"] = str(race)
        item["gaps"].append(_gap("owned", "high", "背包未拥有（高危）：该精灵不在 output/roster.json 里",
                                 "先在游戏里获得并同步背包"))
        item["summary"] = "未拥有"
        return item
    item["instance_id"] = pet.get("instance_id")
    item["name"] = pet.get("name") or pet.get("base_name") or str(race)
    level = eval_mod._as_int(pet.get("level"))
    power = eval_mod._as_int(pet.get("power"))
    item["level"], item["power"] = level, power
    gaps = item["gaps"]
    if level is not None:
        floor = max(100, int(round((max_level or 120) * 0.9)))
        if level < 100:
            gaps.append(_gap("level", "high", "等级 %d（低于 100 级）" % level, "先升到 100 级以上"))
        elif level < floor:
            gaps.append(_gap("level", "medium", "等级 %d（背包最高 %d）" % (level, max_level or 120),
                             "升到满级"))
    if reference:
        target = reference.get("power_mean") or reference.get("power_total")
        if target and power is not None and power < target * 0.8:
            gaps.append(_gap("power", "medium",
                             "战力 %d，低于目标守阵参考 %d 的 80%%" % (power, int(target)),
                             "补星神/元魂/星灵或换更强养成"))
    elif power is not None and power <= 0:
        gaps.append(_gap("power", "high", "战力为 0（养成数据缺失）", "重新同步背包"))
    if power is not None and not reference:
        power_max = eval_mod._as_int(pet.get("power_max"))
        if power_max and power < power_max * 0.8:
            gaps.append(_gap("power", "low",
                             "战力 %d，低于自身极限战斗力 %d 的 80%%" % (power, power_max),
                             "可继续补养成"))
    gaps.extend(_stargod_gaps(pet, benchmarks))
    gaps.extend(_astrolabe_gaps(pet, benchmarks, base))
    gaps.extend(_badge_gaps(pet))
    gaps.extend(_shenjue_gaps(pet, benchmarks))
    for key, label in (("strengthen_power", "强化之力"), ("resist_power", "抵抗之力")):
        value = eval_mod._as_int(pet.get(key))
        if value is not None and value <= 0:
            gaps.append(_gap(key, "low", "%s为 0" % label, "补对应装备"))
    item["severity"] = max((gap["severity"] for gap in gaps),
                           key=lambda value: SEVERITY_ORDER.get(value, 0), default="low")
    if gaps:
        item["summary"] = "；".join(gap["detail"] for gap in gaps[:3])
    else:
        item["summary"] = "未发现明显差距"
    return item


def analyze_build_gaps(attacker=None, code=None, opponent=None, roster=None, roster_path=None,
                       mode=None, bans=None, max_items=None):
    """攻阵 → 我方养成差异提醒（结构化，不捏造字段）。

    - attacker：阵容规格（mains/links/hero/psychic）或 AQ…LEGEND 代码；也可用 code= 传代码；
    - opponent：可选目标守阵（opponent dict / 守阵 JSON），用于「相对目标守阵均战力」参考；
    - roster / roster_path：背包 dict 或路径（默认 output/roster.json）；
    - mode / bans：给定时顺带写进口径（并校验攻阵是否命中禁选，命中写 high 提示）。

    返回 {available, items, summary, reference, checked_fields, unavailable_fields,
    redlines, wilson_reference_only, warnings}；读不到背包时抛 ValueError（中文原因）。
    """
    data = load_roster_data(roster=roster, roster_path=roster_path)
    plan, warnings = _decode_attacker(attacker, code=code, roster=data)
    base_of = _base_of_from_roster(data)
    by_race, by_base = _roster_index(data)
    benchmarks = _benchmarks(data)
    max_level = max([eval_mod._as_int(pet.get("level")) or 0 for pet in _roster_pets(data)] or [0])
    reference = _opponent_reference(opponent)
    units = []
    for item in plan.get("mains") or ():
        units.append({"race": item.get("race"), "slot": item.get("slot"), "kind": "main"})
    for item in plan.get("links") or ():
        units.append({"race": item.get("race"), "slot": item.get("slot"),
                      "kind": item.get("kind") or "link"})
    items = [_item_of_unit(unit, data, by_race, by_base, base_of, benchmarks, reference,
                           max_level) for unit in units]
    if max_items:
        items = items[:int(max_items)]
    banned_ids = arena_config.expand_banned_species(validate_bans({"bans": bans} if bans else None),
                                                    base_of) if bans else set()
    if banned_ids:
        for item in items:
            if arena_config.species_is_banned(item.get("species_id"), banned_ids, base_of):
                # 禁选是最高优先级提示：放到 gaps 最前，同步刷新 severity 与 summary，
                # 再做 counts 汇总（否则满配被禁精灵会出现 severity=high 但 summary 说「无差距」）。
                item["gaps"].insert(0, _gap("banned", "high", "该精灵在禁用名单里",
                                            "换掉这只精灵"))
                item["severity"] = "high"
                item["summary"] = "；".join(gap["detail"] for gap in item["gaps"][:3]) \
                    or "该精灵在禁用名单里"
    counts = {"total": len(items), "owned": sum(1 for item in items if item["owned"]),
              "missing": sum(1 for item in items if not item["owned"]),
              "high": sum(1 for item in items if item["severity"] == "high"),
              "medium": sum(1 for item in items if item["severity"] == "medium"),
              "low": sum(1 for item in items if item["severity"] == "low")}
    return {"available": True,
            "items": items,
            "summary": dict(counts, text="；".join(
                ["出场 %d 只" % counts["total"], "已拥有 %d" % counts["owned"]]
                + (["未拥有 %d" % counts["missing"]] if counts["missing"] else [])
                + (["高危 %d" % counts["high"]] if counts["high"] else []))),
            "reference": reference,
            "mode": arena_config.normalize_mode(mode) if mode else None,
            "bans": (validate_bans({"bans": bans}) if bans else arena_config.EMPTY_BANS).to_dict(),
            "checked_fields": list(CHECKED_FIELDS),
            "unavailable_fields": list(UNAVAILABLE_FIELDS),
            "benchmarks": {"max_level": max_level or None,
                           "stargod_level": benchmarks.get("stargod_level"),
                           "stargod_slots": benchmarks.get("stargod_slots")},
            "warnings": warnings,
            "redlines": list(REDLINES),
            "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
            "reference_note": arena_config.WILSON_REFERENCE_NOTE}


# ================================================================ 异步任务管理器

#: 旧版专属关键字：默认 runner 转发前必须先摘掉（新求解器不认这些形参）。
#: `verify` / `use_saved_bans` / `baseline_*` 是人工基线与复验的口径，
#: `rules_path`（禁选落盘路径）只有旧版候选链读；`benchmark_dir`（真实战报胜阵目录）
#: **已转正**——新求解器 `solve_single` / `solve_pool` 都读它（Phase 2B），因此不再列在这里。
LEGACY_ONLY_RUNNER_ARGS = ("verify", "use_saved_bans", "baseline_codes", "baseline_file",
                           "rules_path")


#: 默认单守阵 runner：直接走新求解器 `solve_single`（旧版局部搜索已移除）。
#:
#: 为什么包一层：Web 任务的参数表是**新旧两套口径的并集**（见 `LEGACY_ONLY_RUNNER_ARGS`）。
#: `_run_recommend` 按 `_accepts()` 决定传不传，这里再兜一层「摘掉旧版专属键」——
#: 保证「Web 任务」与「命令行」走完全同一条求解路径，不会出现两套结果。
def default_single_runner(**kwargs):
    """默认单守阵 runner：`aoqi_sim.solver.runner.solve_single(**kwargs)`。"""
    from .solver import runner as solver_runner

    for key in LEGACY_ONLY_RUNNER_ARGS:
        kwargs.pop(key, None)
    return solver_runner.solve_single(**kwargs)


def _now():
    return time.time()


class JobManager(object):
    """线程内存任务管理器（单守阵推荐 + 批量扫榜）。线程安全，不写磁盘。"""

    def __init__(self, context_factory=None, capture_dir=None, program_dir=None,
                 roster_path=None, runner=None, sweep_runner=None, rules_path=None,
                 max_jobs=MAX_JOBS, benchmark_dir=None, experience_dir=None):
        self._lock = threading.RLock()
        self._jobs = {}
        self._order = []
        self.context_factory = context_factory
        self.capture_dir = os.path.abspath(capture_dir) if capture_dir else None
        self.program_dir = program_dir
        # 2026-12-03（B-1）：真实战报胜阵目录。默认取 <program_dir>/data/pvp_benchmarks，
        # 只有 index.json 确实存在时才当作可用来源（指向不存在的目录时静默退回纯模板）。
        base_dir = program_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        candidate = os.path.abspath(benchmark_dir or
                                    os.path.join(base_dir, "data", "pvp_benchmarks"))
        self.benchmark_dir = (candidate
                              if os.path.isfile(os.path.join(candidate, "index.json")) else None)
        self.roster_path = roster_path
        self.rules_path = rules_path
        # M4：经验池目录。构造器可选注入（单测重定向到 tmp_path）；None = 任务运行时
        # 按 <program_dir>/data/pvp_experience 现算，**import 时不建目录、不写文件**。
        self.experience_dir = (os.path.abspath(experience_dir) if experience_dir else None)
        self.runner = runner or default_single_runner
        self.sweep_runner = sweep_runner or sweep_mod.sweep
        self.max_jobs = max_jobs
        self._context = None

    # ---- 上下文 --------------------------------------------------------
    def context(self):
        with self._lock:
            if self._context is not None:
                return self._context
        context = None
        if callable(self.context_factory):
            context = self.context_factory()
        elif self.context_factory is not None:
            context = self.context_factory
        if context is None:
            context = eval_mod.load_context(cache_dir=None, program_dir=self.program_dir,
                                            roster_path=self.roster_path, offline=True)
        with self._lock:
            self._context = context
        return context

    # ---- 任务生命周期 --------------------------------------------------
    def _new_job(self, kind, params):
        job_id = uuid.uuid4().hex[:JOB_ID_RE_LEN]
        job = {"job_id": job_id, "kind": kind, "status": "running", "phase": "准备",
               "percent": 0.0, "done": 0, "total": 0, "message": "任务已创建，正在准备…",
               "created_at": _now(), "started_at": _now(), "finished_at": None,
               "elapsed_s": 0.0, "cancel_requested": False, "result": None, "error": None,
               "params": _public_params(params)}
        job["_cancel"] = threading.Event()
        with self._lock:
            self._jobs[job_id] = job
            self._order.append(job_id)
            self._trim()
        return job

    def _trim(self):
        """只保留最近 max_jobs 条；已结束的最先淘汰（不打断运行中的任务）。"""
        while len(self._order) > self.max_jobs:
            for index, job_id in enumerate(self._order):
                job = self._jobs.get(job_id) or {}
                if job.get("status") in ("completed", "failed", "cancelled"):
                    del self._order[index]
                    self._jobs.pop(job_id, None)
                    break
            else:
                break

    def _update(self, job, **fields):
        with self._lock:
            job.update(fields)
            if job.get("started_at") and job.get("finished_at"):
                job["elapsed_s"] = round(job["finished_at"] - job["started_at"], 3)
            elif job.get("started_at"):
                job["elapsed_s"] = round(_now() - job["started_at"], 3)

    def _finish(self, job, status, result=None, error=None):
        self._update(job, status=status, finished_at=_now(), result=result,
                     error=error, message=self._done_message(status, error),
                     phase="完成" if status == "completed" else (
                         "已取消" if status == "cancelled" else "失败"))
        if status == "completed":
            self._update(job, percent=100.0, done=job.get("total") or job.get("done") or 0)

    @staticmethod
    def _done_message(status, error=None):
        if status == "completed":
            return "已完成"
        if status == "cancelled":
            return "已取消（保留已完成的部分）"
        return "失败：%s" % (error or "未知原因")

    def _spawn(self, job, target):
        thread = threading.Thread(target=self._run, args=(job, target), daemon=True,
                                  name="recommend-job-%s" % job["job_id"])
        job["_thread"] = thread
        thread.start()

    def _run(self, job, target):
        try:
            target(job)
        except _Cancelled:
            self._finish(job, "cancelled")
        except Exception as exc:                            # noqa: BLE001 - 任务失败要如实记录
            self._finish(job, "failed", error="%s：%s" % (type(exc).__name__, exc))

    # ---- 单守阵推荐 ----------------------------------------------------
    def start_recommend(self, payload):
        params = validate_recommend_payload(payload)
        # M4：请求的是新求解器但当前环境缺依赖 → 在**起线程之前**就 400（中文安装提示），
        # 绝不等到后台线程里才抛 RuntimeError（那会让前端只看到「失败：RuntimeError」）。
        require_solver(params.get("solver"))
        job = self._new_job("recommend", params)
        self._spawn(job, lambda current: self._run_recommend(current, params))
        return self.summary(job)

    def _resolve_opponent(self, params):
        """推荐任务的目标守阵 → (opponent | None, scene | None, meta)。"""
        if params.get("opponent") is not None:
            opponent = eval_mod.normalize_opponent(params["opponent"])
            meta = {"kind": "manual", "name": opponent.get("name"), "uid": opponent.get("uid")}
            return opponent, params.get("scene"), meta
        if params.get("auto_opponent"):
            return None, params.get("scene"), {}
        directory = self.capture_dir
        if not directory:
            raise JobError("没有 capture_dir，无法按守阵库 ID 取守阵")
        data = arena_mod.load(directory, name=(params.get("capture") or {}).get("file"))
        source = params.get("capture") or {}
        opponent_id = params.get("opponent_id")
        task_key, uid = source.get("task"), source.get("uid")
        if opponent_id and ":" in str(opponent_id):
            task_key, uid_text = str(opponent_id).split(":", 1)
            uid = uid_text if uid is None else uid
        if task_key is None:
            # 只给了 uid 时在全部任务里找
            for task in data["tasks"]:
                found = arena_mod.defend(data, task["key"], uid=uid, name=source.get("name"))
                if found is not None:
                    task_key = task["key"]
                    break
        if task_key is None:
            raise JobError("找不到守阵：task=%r uid=%r name=%r"
                           % (source.get("task"), uid, source.get("name")))
        found = arena_mod.defend(data, task_key, uid=uid, name=source.get("name"))
        if found is None:
            raise JobError("守阵库里没有这条守阵：task=%s uid=%r name=%r"
                           % (task_key, uid, source.get("name")))
        task = arena_mod.TASK_BY_KEY.get(task_key) or {}
        opponent = arena_mod.opponent_of(found)
        if params.get("bi") and params.get("mode") == arena_config.MODE_RANKED:
            # 显式选择的排位防御之力优先于守阵库里的记录（含跨模式选的竞技场守阵）
            opponent["defense_buff"] = params["bi"]
        meta = {"kind": "capture", "task": task_key, "task_name": task.get("name"),
                "scene": task.get("scene"), "uid": found.get("uid"), "name": found.get("name"),
                "rank": found.get("rank"), "buff_id": found.get("buff_id")}
        return opponent, task.get("scene") or params.get("scene"), meta

    def _run_recommend(self, job, params):
        context = self.context()
        opponent, scene, meta = self._resolve_opponent(params)
        if opponent is None and params.get("bi") \
                and params.get("mode") == arena_config.MODE_RANKED and self.capture_dir:
            # 自动挑守阵时也要让显式 bi 生效：先按模式选一条，再把 bi 注入对手规格
            from .solver.runner import select_opponent

            selected = select_opponent(
                self.capture_dir, capture_file=(params.get("capture") or {}).get("file"),
                mode=params["mode"])
            opponent = dict(selected["opponent"], defense_buff=params["bi"])
            meta = dict(selected["meta"], scene=arena_config.scene_of_mode(params["mode"]))
        # 推荐任务以用户选择的 mode 为准（16_24_F 实时协议本身不区分经典/传奇，前端或旧页可能带入
        # 守阵来源的旧 scene，统一按 mode 映射到对应场景，避免跨模式点选/切模式报「模式与场景不一致」）。
        if params.get("mode"):
            mode_scene = arena_config.scene_of_mode(params["mode"])
            if mode_scene:
                scene = mode_scene
                meta = dict(meta or {}, scene=mode_scene)
        budget = params["budget"]
        bans = params["bans"]
        solver = params.get("solver") or DEFAULT_SOLVER
        phases = [("加载资源", 5), ("生成候选", 15), ("粗筛", 35), ("搜索", 55), ("精评", 75),
                  ("定序", 85), ("独立验证", 90), ("人工基线", 94), ("复验", 97)]
        # M4：新求解器（pymoo / pyribs）在同样的 5%~65% 段里会吐出更细的阶段词。
        # 这些词**追加**在原有 9 个之后，不改变原有阶段的百分比，也不改变匹配优先级：
        # 一个进度文本按列表顺序取第一个命中的关键词，因此「锚点」这类新词只在新后端出现。
        m4_phases = [("锚点", 20), ("进化", 45), ("帕累托", 50), ("网格", 52),
                     ("互补", 70), ("组合", 80)]
        solver_phases = phases + m4_phases
        self._update(job, total=len(phases) + 1,
                     message="开始推荐（%s / %s）…" % (budget, solver))

        # 没命中任何阶段词时的兜底百分比：新求解器一上来就会吐「加载资源/生成候选」，
        # 兜底只在极端情况下生效，所以取 12 而不是 5。
        fallback_percent = 12.0

        def progress(text):
            if job["_cancel"].is_set():
                raise _Cancelled()
            text = str(text or "")
            index = 0
            percent = fallback_percent
            for position, (keyword, value) in enumerate(solver_phases):
                if keyword in text:
                    index, percent = position, float(value)
                    break
            with self._lock:
                current = float(job.get("percent") or 0.0)
            self._update(job, phase=text or "运行中", percent=max(current, percent),
                         done=max(int(job.get("done") or 0), index),
                         message=text or "运行中…")
            if job["_cancel"].is_set():
                raise _Cancelled()

        kwargs = {"context": context, "mode": params["mode"], "bans": bans,
                  "opponent": opponent, "scene_name": scene,
                "preset": budget, "workers": resolve_workers(params.get("workers")),
                  "top": params.get("top") or 5,
                  "affix": params.get("affix"), "progress": progress,
                  # Phase 2（P2-5）：holdout 默认不启用，显式给了才透传。
                  # B-3（2026-12-03）：holdout_seeds == 0 时不再静默——报告里会有
                  # 「未启用独立种子 holdout 复核」的说明块（新求解器 holdout 为 null）。
                  # 2026-12-09：**未传（None）时不再写死 0**，交给求解器的 preset 默认值
                  # （standard 10 / deep 16 颗）；用户显式填 0 才是真关闭。
                  "holdout_seeds": (None if params.get("holdout_seeds") is None
                                    else int(params.get("holdout_seeds") or 0))}
        # 旧版专属键（verify / use_saved_bans / baseline_* / rules_path / benchmark_dir）：
        # 默认 runner 是新求解器，不认识它们；只有目标 runner 真认（或带 **kwargs）时才传，
        # 保证「既有测试注入只认部分参数的桩 runner」不会因多传一个键而 TypeError。
        compat = {"verify": bool(params.get("verify", True)), "use_saved_bans": True,
                  "baseline_codes": list(params.get("baseline_codes") or ()),
                  "baseline_file": params.get("baseline_file") or None}
        if self.rules_path:
            compat["rules_path"] = self.rules_path
        if self.benchmark_dir:
            # B-1（2026-12-03）/ Phase 2B：本机真实战报胜阵目录（候选来源 C）。
            # 旧版候选链读它，新求解器（`solve_single` / `solve_pool`）同样读它——
            # 今日与近期真实胜阵因此在 Web 任务里也能进入热启动池。
            compat["benchmark_dir"] = self.benchmark_dir
        for key, value in compat.items():
            if _accepts(self.runner, key):
                kwargs[key] = value
        if self.capture_dir:
            # 即使守阵是显式给的，capture_dir 仍是候选模板库（守阵迁移）的来源，必须继续传
            kwargs["capture_dir"] = self.capture_dir
        # M4：新求解器字段只在**真的启用**或目标 runner 认它时才传（同一条兼容规则）。
        #
        # `solver` 也必须过 `_accepts`：只认旧参数的桩 runner（`test_job_manager_old_mock_
        # `runner_not_broken` 那种）收到没声明过的关键字会直接 TypeError，把一个与求解器
        # 无关的回归测试打成「任务失败」。
        if _accepts(self.runner, "solver"):
            kwargs["solver"] = solver
        m4_fields = {
            "must_include_species": tuple(params.get("must_include_species") or ()),
            "speed_margin_min": params.get("speed_margin_min"),
            "zero_template": params.get("zero_template"),
        }
        # 目标 runner 不认识的新字段（零模板等）要**如实进 warnings**，不能只写日志。
        # 传递方式：临时把列表塞进 kwargs，`_apply_zero_template` / `_adaptive_kwargs`
        # 往里追加，调用前再摘掉——绝不把内部键透给真实的 runner（那才是 TypeError 的源头）。
        skipped = []
        kwargs["_skipped_warnings"] = skipped
        kwargs.update(_adaptive_kwargs(self.runner, m4_fields, skipped=skipped))
        _apply_zero_template(self.runner, kwargs, m4_fields.get("zero_template"),
                             skipped=skipped)
        kwargs.pop("_skipped_warnings", None)
        report = self.runner(**kwargs)
        _ensure_compat_report_keys(report)
        if skipped:
            report["warnings"] = list(report.get("warnings") or ()) + skipped
        # 背包快照新鲜度（2026-12-09）：求解器侧已算过一次（报告顶层 `roster_freshness`）；
        # 这里兜底再算一次，保证「注入桩 runner」的测试路径也有告警（不阻断任务）。
        try:
            from .solver import runner as _solver_runner

            freshness = report.get("roster_freshness") or \
                _solver_runner.roster_freshness(context.get("roster"))
            report["roster_freshness"] = freshness
            note = freshness.get("note")
            if note and note not in (report.get("warnings") or ()):
                report["warnings"] = list(report.get("warnings") or ()) + [note]
        except Exception as exc:                        # noqa: BLE001 - 新鲜度告警不阻断
            _LOG.warning("背包新鲜度检查失败：%s", exc)
        if job["_cancel"].is_set():
            raise _Cancelled()
        report["mode"] = report.get("mode") or params["mode"]
        report["wilson_reference_only"] = arena_config.WILSON_REFERENCE_ONLY
        report["redlines"] = list(REDLINES)
        report["disclaimers"] = list(DISCLAIMERS)
        report["job_meta"] = meta
        # 补齐候选阵容里每只精灵的展示名（候选行 lineup 只带 slot/race，名称由图鉴补）
        _enrich_report_lineup_names(report, context)
        # 养成差异提醒：给全部 Top 候选各算一份（缺口对比目标守阵 / 背包同水准）
        gaps = {}
        roster = context.get("roster")
        for row in (report.get("top") or ()):
            code = row.get("formation_code") or row.get("code")
            if not code:
                continue
            try:
                gaps[str(row.get("rank"))] = analyze_build_gaps(
                    code=code, opponent=opponent, roster=roster)
            except Exception as exc:                        # noqa: BLE001 - 差异提醒失败不影响推荐
                gaps[str(row.get("rank"))] = {"available": False,
                                              "error": "%s：%s" % (type(exc).__name__, exc),
                                              "redlines": list(REDLINES)}
        report["build_gaps"] = gaps
        # M4：经验池落盘（拿到 report 之后、_finish 之前；默认目录 <program_dir>/data/pvp_experience）
        _log_experience(self, report, job.get("job_id"), solver, "single", params)
        # Phase 2（P2-5）：holdout 摘要写进 job_meta（不复制整个 stats，避免响应体膨胀）
        holdout = report.get("holdout")
        if holdout:
            report["job_meta"] = dict(meta or {}, holdout={
                key: holdout.get(key) for key in
                ("seed_count", "seed_range", "top3_avg_win_rate", "top10_avg_win_rate",
                 "delta_top3_vs_template", "gate_ok")})
        self._update(job, phase="完成", percent=100.0, done=job.get("total") or 0,
                     message="推荐完成：%d 套候选" % len(report.get("top") or ()))
        self._finish(job, "completed", result=report)

    # ---- 批量扫榜 ------------------------------------------------------
    def start_sweep(self, payload):
        params = validate_sweep_payload(payload)
        # M4：同 start_recommend —— 缺依赖在起线程之前就报 400
        require_solver(params.get("solver"))
        job = self._new_job("sweep", params)
        self._spawn(job, lambda current: self._run_sweep(current, params))
        return self.summary(job)

    def _run_sweep(self, job, params):
        context = self.context()
        self._update(job, phase="准备", message="开始扫榜…", total=0)

        def progress(payload):
            if job["_cancel"].is_set():
                return
            # M4：新求解器（map_elites / pymoo）的池求解在 running 段里细分出
            # 锚点 / 网格 / 进化 / 帕累托 / 互补 / 组合 六个阶段词——不细分的话前端进度条
            # 会长时间卡在「评估中」同一个百分比。
            phase_labels = {"loading": "加载资源", "candidates": "生成候选",
                            "running": "评估中", "done": "完成", "cancelled": "已取消"}
            stage_labels = {"锚点": "锚点池", "网格": "网格进化", "进化": "进化",
                            "帕累托": "帕累托前沿", "互补": "互补阵容包",
                            "组合": "组合定序"}
            with self._lock:
                current = float(job.get("percent") or 0.0)
                total = int(payload.get("total") or job.get("total") or 0)
                done = int(payload.get("done") or 0)
                message = payload.get("message") or "运行中…"
                phase = phase_labels.get(payload.get("phase"), payload.get("phase") or "运行中")
                if phase in ("评估中", "运行中"):
                    for keyword, label in stage_labels.items():
                        if keyword in message:
                            phase = label
                            break
                job.update({"phase": phase,
                            "percent": max(current, float(payload.get("percent") or 0.0)),
                            "done": done, "total": total,
                            "message": message,
                            "elapsed_s": round(_now() - (job.get("started_at") or _now()), 3)})

        kwargs = {"context": context, "capture_dir": self.capture_dir, "mode": params["mode"],
                  "weight_mode": params["weight_mode"], "codes": params["codes"],
                  "max_candidates": params["max_candidates"],
                  "max_opponents": params["max_opponents"], "seeds": params["seeds"],
                  "bans": params["bans"], "rules_path": self.rules_path,
                "use_saved_bans": params.get("use_saved_bans", True),
                "workers": resolve_workers(params.get("workers")), "affix": params.get("affix"),
                  "query": params.get("query"), "capture_file": params.get("capture_file"),
                  "top_k": params.get("top_k") or sweep_mod.DEFAULT_TOP_K,
                  "progress_cb": progress,
                  "cancel_check": lambda: job["_cancel"].is_set()}
        # M4：环境池后端与互补阵容包（同样只在真的启用 / 目标 runner 认它时才传）
        solver = params.get("solver") or DEFAULT_SOLVER
        kwargs["solver"] = solver
        m4_fields = {
            "must_include_species": tuple(params.get("must_include_species") or ()),
            "speed_margin_min": params.get("speed_margin_min"),
            "portfolio_size": params.get("portfolio_size"),
            "anchor_size": params.get("anchor_size"),
            "zero_template": params.get("zero_template"),
        }
        kwargs.update(_adaptive_kwargs(self.sweep_runner, m4_fields))
        _apply_zero_template(self.sweep_runner, kwargs, m4_fields.get("zero_template"))
        # Phase 2B：环境池同样吃战报胜阵先验（sweep 只认关键字时才传，桩 runner 不会 TypeError）
        if self.benchmark_dir and _accepts(self.sweep_runner, "benchmark_dir"):
            kwargs["benchmark_dir"] = self.benchmark_dir
        result = self.sweep_runner(**kwargs)
        _ensure_compat_report_keys(result)
        if job["_cancel"].is_set():
            result["cancelled"] = True
        result["wilson_reference_only"] = arena_config.WILSON_REFERENCE_ONLY
        result["redlines"] = list(REDLINES)
        _enrich_report_lineup_names(result, context)
        # M4：经验池落盘（拿到 result 之后、_finish 之前）
        _log_experience(self, result, job.get("job_id"), solver, "pool", params)
        self._update(job, phase="已取消" if result.get("cancelled") else "完成",
                     percent=100.0 if not result.get("cancelled") else job.get("percent") or 0.0,
                     message="扫榜已取消（完成 %s/%s 组）"
                             % (result.get("done_jobs"), result.get("total_jobs"))
                             if result.get("cancelled") else "扫榜完成")
        self._finish(job, "cancelled" if result.get("cancelled") else "completed",
                     result=result)

    # ---- 查询 / 取消 ---------------------------------------------------
    def get(self, job_id, include_result=True):
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            return self.summary(job, include_result=include_result)

    def list(self, kind=None, limit=20):
        with self._lock:
            jobs = [self._jobs[job_id] for job_id in reversed(self._order)
                    if job_id in self._jobs]
        if kind:
            jobs = [job for job in jobs if job.get("kind") == kind]
        return [self.summary(job, include_result=False) for job in jobs[:int(limit or 20)]]

    def cancel(self, job_id):
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            if job.get("status") != "running":
                return self.summary(job, include_result=False)
            job["_cancel"].set()
            job["cancel_requested"] = True
            job["message"] = "已请求取消，正在停止…"
            job["phase"] = "取消中"
            return self.summary(job, include_result=False)

    def running(self):
        with self._lock:
            jobs = [self._jobs[job_id] for job_id in self._order if job_id in self._jobs]
        return [job for job in jobs if job.get("status") == "running"]

    @staticmethod
    def summary(job, include_result=True):
        out = {"job_id": job.get("job_id"), "kind": job.get("kind"),
               "status": job.get("status"), "phase": job.get("phase"),
               "percent": round(float(job.get("percent") or 0.0), 1),
               "done": job.get("done"), "total": job.get("total"),
               "message": job.get("message"), "elapsed_s": job.get("elapsed_s"),
               "created_at": job.get("created_at"), "started_at": job.get("started_at"),
               "finished_at": job.get("finished_at"),
               "cancel_requested": bool(job.get("cancel_requested")),
               "error": job.get("error"), "params": job.get("params"),
               "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
               "redlines": list(REDLINES)}
        if include_result:
            out["result"] = job.get("result")
        return out


def _enrich_report_lineup_names(report, context):
    """为推荐结果 top/rows 里 lineup.mains/links 补齐中文精灵名（不覆盖已有 name）。"""
    if not isinstance(report, dict) or not isinstance(context, dict):
        return
    names = {}
    dictionary = ((context.get("src") or {}).get("dictionary")
                  if isinstance(context.get("src"), dict) else None) or {}
    for key, entry in dictionary.items():
        if not isinstance(entry, dict):
            continue
        label = entry.get("orgName") or entry.get("name")
        if label:
            names[str(key)] = label
    for pet in _roster_pets(context.get("roster")):
        label = pet.get("name") or pet.get("base_name")
        if not label:
            continue
        for field in ("race_id", "base_race_id"):
            rid = eval_mod._as_int(pet.get(field))
            if rid is not None and str(rid) not in names:
                names[str(rid)] = label
    if not names:
        return
    for key in ("top", "rows", "ranking", "candidates"):
        rows = report.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            lineup = row.get("lineup")
            if not isinstance(lineup, dict):
                continue
            for group in ("mains", "links"):
                for item in lineup.get(group) or ():
                    if isinstance(item, dict) and not item.get("name") and item.get("race") is not None:
                        found = names.get(str(item.get("race")))
                        if found:
                            item["name"] = found


def _accepts(func, name):
    """目标 runner 认不认某个关键字（有 **kwargs 也算认）。"""
    if func is None:
        return True
    try:
        import inspect

        signature = inspect.signature(func)
    except (TypeError, ValueError):                     # 内建/C 函数：签名读不了就按「认」处理
        return True
    for parameter in signature.parameters.values():
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if parameter.name == name:
            return True
    return False


def _apply_zero_template(func, kwargs, value, skipped=None):
    """M4-1：把「零模板冷启动」**准确**送到目标 runner（三种签名都要生效）。

    背景：`recommend_sweep.sweep()` 的原签名里没有 `zero_template`（只认 `solver_options`），
    旧实现把它丢进 `_adaptive_kwargs` 后被 `_accepts` 判成「不认识」直接跳过——Web UI
    勾了「零模板冷启动」在 pymoo / map_elites 下完全无效且毫无提示。现在按目标 runner
    的真实签名分三种情况处理：

    1. 直接接受 `zero_template` 形参（或带 `**kwargs`）→ 原样传；
    2. 接受 `solver_options`（扫榜入口 `sweep`）→ 合并进 `solver_options`；
    3. 两者都不认（只认旧参数的桩 runner）→ 什么都不传并记一条 warning（不静默丢意图），
       绝不抛 `TypeError`。
    """
    if not value:
        return kwargs
    if kwargs.get("zero_template") is True:
        return kwargs                                    # _adaptive_kwargs 已经直传过了
    if _accepts(func, "zero_template"):
        kwargs["zero_template"] = True
        return kwargs
    if _accepts(func, "solver_options"):
        options = dict(kwargs.get("solver_options") or {})
        options["zero_template"] = True
        kwargs["solver_options"] = options
        return kwargs
    text = ("零模板冷启动未生效：目标 runner 既不认 zero_template 也不认 solver_options"
            "（值 %r）" % (value,))
    _LOG.warning("推荐任务：%s", text)
    # 必须同时落到任务报告的 warnings 里：`_LOG` 只进日志，用户在 Web UI 上看不到
    # 「勾了但没生效」，等于静默丢意图（M4-1 明确要求不静默）。
    bucket = skipped if isinstance(skipped, list) else kwargs.get("_skipped_warnings")
    if isinstance(bucket, list) and text not in bucket:
        bucket.append(text)
    return kwargs


def _adaptive_kwargs(func, candidates, skipped=None):
    """M4：只在「真的启用」或「目标 runner 认这个键」时才把新参数传下去。

    为什么需要它：`tests/sim/test_p4_jobs_api.py` 会向 `JobManager(runner=..., sweep_runner=...)`
    注入**只认旧参数**的桩函数。无脑传新键会直接 `TypeError: unexpected keyword argument`，
    把一批与 M4 无关的回归测试打红。规则：

    - 值仍是默认值（None / 空序列 / False）→ 不传（旧行为逐位不变）；
    - 值被显式启用 → 传；但若目标 runner 明确不认识这个键且没有 `**kwargs`，
      就**跳过**并记一条 warning（不静默丢用户意图）。
    """
    out = {}
    for key, value in (candidates or {}).items():
        if value is None or value is False or value == () or value == []:
            continue
        if _accepts(func, key):
            out[key] = value
        else:
            text = "目标 runner 不认关键字 %s，本次未透传（值 %r）" % (key, value)
            _LOG.warning("推荐任务：%s", text)
            if isinstance(skipped, list) and text not in skipped:
                skipped.append(text)
    return out


#: 旧版报告一定有、前端/经验池会直接读的兼容键（键一定存在，缺省填 None / 空结构）。
#:
#: 新求解器不产出人工基线（`baselines`）与回放复验（`verify`），也不写候选统计对象
#: （`candidates`，旧版是 dict、推荐列表在 `top`/`rows`）。这里显式补齐同样的形状，
#: 前端「有字段就画、没有就跳过」与经验池的字段读取都不用改，也绝不会读到 KeyError。
COMPAT_REPORT_KEYS = {
    "baselines": None, "verify": None, "candidates": {}, "baseline_codes": [],
    "holdout": None, "warnings": [], "timings": {}, "export": [],
    "disclaimers": list(DISCLAIMERS), "redlines": list(REDLINES),
    "wilson_reference_only": arena_config.WILSON_REFERENCE_ONLY,
    "reference_note": arena_config.WILSON_REFERENCE_NOTE,
}


def _ensure_compat_report_keys(report):
    """补齐旧版报告的兼容键（只补缺，不覆盖求解器已经写好的真实值）。返回同一个 dict。"""
    if not isinstance(report, dict):
        return report
    for key, value in COMPAT_REPORT_KEYS.items():
        if key in report:
            continue
        if isinstance(value, list):
            report[key] = list(value)
        elif isinstance(value, dict):
            report[key] = dict(value)
        else:
            report[key] = value
    return report


def _experience_dir(manager):
    """经验池目录：优先 `manager.experience_dir`（单测重定向到 tmp_path），否则默认目录。"""
    directory = getattr(manager, "experience_dir", None)
    if directory:
        return os.path.abspath(directory)
    try:
        from .solver import experience as experience_mod

        return experience_mod.default_base_dir(getattr(manager, "program_dir", None))
    except Exception:                                    # noqa: BLE001 - 缺依赖不影响主流程
        return None


def _log_experience(manager, report, job_id, solver, target, params=None):
    """把一次求解的结果结构化追加进经验池，并把诊断字段写回报告。

    挂载点固定在「拿到 report 之后、`_finish` 之前」：任务已经成功，落盘失败只记 warning，
    绝不让经验池把推荐结果带崩。返回写入条数（未启用 / 失败时为 0）。
    """
    params = params if isinstance(params, dict) else {}
    if not params.get("collect_experience"):
        return 0
    if not isinstance(report, dict):
        return 0
    directory = _experience_dir(manager)
    try:
        from .solver import experience as experience_mod

        if directory:
            logger = experience_mod.ExperienceLogger(base_dir=directory)
        else:
            logger = experience_mod.ExperienceLogger(
                program_dir=getattr(manager, "program_dir", None))
        if target == "pool":
            written = logger.record_pool_report(report, job_id=job_id or "", solver=solver)
        else:
            written = logger.record_single_report(report, job_id=job_id or "", solver=solver)
    except Exception as exc:                             # noqa: BLE001 - 落盘失败不影响主流程
        _LOG.warning("推荐任务：经验池落盘失败（%s），不影响推荐结果", exc)
        report["experience_logged"] = 0
        return 0
    report["experience_logged"] = int(written)
    if written and directory:
        report["experience_path"] = os.path.join(directory,
                                                 experience_mod.INDEX_NAME)
    return int(written)


def _public_params(params):
    """任务参数 → 可 JSON 序列化（BanList → dict，去掉大对象里的原始 pets）。"""
    out = {}
    for key, value in (params or {}).items():
        if isinstance(value, arena_config.BanList):
            out[key] = value.to_dict()
        elif key == "opponent" and isinstance(value, dict):
            out[key] = {"uid": value.get("uid"), "name": value.get("name"),
                        "has_formation": bool(value.get("cf") or value.get("formation"))}
        else:
            out[key] = value
    return out


#: 全局默认管理器（webserver 用它；测试可注入 webserver.RECOMMEND_MANAGER）
DEFAULT_MANAGER = None
_MANAGER_LOCK = threading.Lock()


def default_manager(context_factory=None, capture_dir=None, program_dir=None,
                    roster_path=None, rules_path=None):
    """进程级默认管理器（同一份上下文/配置只建一次）。"""
    global DEFAULT_MANAGER
    with _MANAGER_LOCK:
        if DEFAULT_MANAGER is None:
            DEFAULT_MANAGER = JobManager(context_factory=context_factory, capture_dir=capture_dir,
                                         program_dir=program_dir, roster_path=roster_path,
                                         rules_path=rules_path)
        return DEFAULT_MANAGER
