from __future__ import annotations

import importlib

__all__ = [
    "HAS_ORTOOLS", "HAS_PYMOO", "HAS_RIBS",
    "MISSING_SOLVER_DEPS", "SolverDependencyError",
    "install_hint", "require_ortools", "require_pymoo", "require_ribs",
    "dependency_report", "genome", "LineupGenome", "GenomeError",
    "constraints", "ConstraintModel", "SolverConstraints",
    "scorer", "EvalBudget", "ScoreResult", "SimulatorScorer", "SurrogateScorer",
    "HybridScorer", "objectives", "DefenderSpec", "SingleDefenderObjective",
    "MetaPoolObjective", "select_anchor_pool", "select_portfolio",
    "engine_pymoo", "PymooSolverConfig", "SOLVER_PRESETS",
    "engine_pyribs", "PyribsSolverConfig", "PYRIBS_PRESETS",
    "compute_behavior_descriptor",
    "runner", "solve_single", "solve_pool",
    "experience", "ExperienceLogger", "append_experience_records",
]

#: 求解器依赖的 import 名 → 安装名（ribs 的 PyPI 包名是 ribs，写成 pyribs 会装错壳）
_DEPS = (
    ("ortools", "ortools", "OR-Tools CP-SAT 约束核（第 1 层：从零采样 + 最小编辑距离修复）"),
    ("pymoo", "pymoo", "pymoo 多目标进化（第 2 层，M2 起）"),
    ("ribs", "ribs>=0.7,<0.10", "pyribs 质量多样性（第 3 层 MAP-Elites，M3 起；PyPI 包名是 ribs）"),
)


def _probe(module):
    try:
        importlib.import_module(module)
    except Exception:                                    # noqa: BLE001 - 任何导入失败都算「不可用」
        return False
    return True


HAS_ORTOOLS = _probe("ortools")
HAS_PYMOO = _probe("pymoo")
HAS_RIBS = _probe("ribs")

#: 缺失的依赖（import 名列表，按 `_DEPS` 顺序）
MISSING_SOLVER_DEPS = tuple(
    module for module, _spec, _why in _DEPS
    if not _probe(module))


class SolverDependencyError(RuntimeError):
    """求解器依赖缺失（中文原因 + 安装命令）。"""


def install_hint():
    """缺失依赖的中文安装提示（依赖齐全时返回空串）。"""
    missing = [item for item in _DEPS if item[0] in MISSING_SOLVER_DEPS]
    if not missing:
        return ""
    lines = [
        "PVP 求解器还缺 %d 个依赖：%s"
        % (len(missing), "、".join(item[0] for item in missing)),
        "这些包已不支持默认的 Python 3.8，请用项目里的 Python 3.10 独立环境：",
        '  uv venv .venv-solver --python "C:\\Users\\86198\\AppData\\Local\\Programs\\Python\\Python310\\python.exe"',
        "  uv pip install --python .venv-solver\\Scripts\\python.exe -r requirements-solver.txt",
        "  .venv-solver\\Scripts\\python.exe -m pytest -q tests/sim/test_solver_constraints.py",
        "缺它们的用途：",
    ]
    for _module, spec, why in missing:
        lines.append("  - %s：%s" % (spec, why))
    lines.append("在缺依赖的环境里 `import aoqi_sim.solver` 仍然安全，只是不能做 CP-SAT 求解。")
    return "\n".join(lines)


def require_ortools():
    """需要 CP-SAT 时调用；缺 ortools 抛 `SolverDependencyError`（带中文安装提示）。"""
    if not HAS_ORTOOLS:
        raise SolverDependencyError(install_hint() or "缺少 ortools，无法使用 CP-SAT 约束核")
    from ortools.sat.python import cp_model

    return cp_model


def require_pymoo():
    """需要 pymoo 时调用；缺 pymoo 抛 `SolverDependencyError`（带中文安装提示）。"""
    if not HAS_PYMOO:
        raise SolverDependencyError(install_hint() or "缺少 pymoo，无法使用多目标进化求解器")
    import pymoo

    return pymoo


def require_ribs():
    """需要 pyribs 时调用（M3 起）；缺 ribs 抛 `SolverDependencyError`。"""
    if not HAS_RIBS:
        raise SolverDependencyError(install_hint() or "缺少 ribs（pyribs），无法使用质量多样性求解器")
    import ribs

    return ribs


def dependency_report():
    """可用性快照（诊断/验收用，纯数据、可 JSON 序列化）。"""
    return {"ortools": HAS_ORTOOLS, "pymoo": HAS_PYMOO, "ribs": HAS_RIBS,
            "missing": list(MISSING_SOLVER_DEPS), "hint": install_hint()}


# 纯标准库模块，任何环境都能导入
from . import genome                                       # noqa: E402
from .genome import GenomeError, LineupGenome              # noqa: E402

# scorer / objectives / engine_pymoo / runner 的**模块级**导入是惰性的：
# 它们只在真正求解时按需 import，保证 Python 3.8 无 pymoo 环境下也能安全导入本包。
def __getattr__(name):
    """按需加载子模块与关键符号（PEP 562；Python 3.8 起可用）。

    这样 `import aoqi_sim.solver` 在缺 ortools/pymoo 的 Python 3.8 下也不会崩，
    同时 `from aoqi_sim.solver import SimulatorScorer` 在 .venv-solver 里照常工作。
    """
    table = {
        "constraints": (".constraints", None),
        "ConstraintModel": (".constraints", "ConstraintModel"),
        "SolverConstraints": (".constraints", "SolverConstraints"),
        "scorer": (".scorer", None),
        "EvalBudget": (".scorer", "EvalBudget"),
        "ScoreResult": (".scorer", "ScoreResult"),
        "SimulatorScorer": (".scorer", "SimulatorScorer"),
        "SurrogateScorer": (".scorer", "SurrogateScorer"),
        "HybridScorer": (".scorer", "HybridScorer"),
        "objectives": (".objectives", None),
        "DefenderSpec": (".objectives", "DefenderSpec"),
        "SingleDefenderObjective": (".objectives", "SingleDefenderObjective"),
        "MetaPoolObjective": (".objectives", "MetaPoolObjective"),
        "select_anchor_pool": (".objectives", "select_anchor_pool"),
        "select_portfolio": (".objectives", "select_portfolio"),
        "engine_pymoo": (".engine_pymoo", None),
        "PymooSolverConfig": (".engine_pymoo", "PymooSolverConfig"),
        "SOLVER_PRESETS": (".engine_pymoo", "SOLVER_PRESETS"),
        # M3：pyribs 质量多样性（同样惰性加载，缺 ribs 的 Python 3.8 也能安全 import 本包）
        "engine_pyribs": (".engine_pyribs", None),
        "PyribsSolverConfig": (".engine_pyribs", "PyribsSolverConfig"),
        "PYRIBS_PRESETS": (".engine_pyribs", "PYRIBS_PRESETS"),
        "compute_behavior_descriptor": (".engine_pyribs", "compute_behavior_descriptor"),
        "runner": (".runner", None),
        "solve_single": (".runner", "solve_single"),
        "solve_pool": (".runner", "solve_pool"),
        # M4：结构化对局经验池（纯标准库，计划 2 的训练数据入口）
        "experience": (".experience", None),
        "ExperienceLogger": (".experience", "ExperienceLogger"),
        "append_experience_records": (".experience", "append_experience_records"),
    }
    item = table.get(name)
    if item is None:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    module_name, symbol = item
    module = importlib.import_module(module_name, __name__)
    value = module if symbol is None else getattr(module, symbol)
    globals()[name] = value
    return value
