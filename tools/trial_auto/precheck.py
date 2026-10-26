# -*- coding: utf-8 -*-
"""阵型代码合法性预检（纯函数薄封装）。

进游戏前先用 `formation_code.game_parse`（复刻官方导入检查）过一遍，挡掉明显
非法代码、减少无效场次。**不重写解析逻辑**，只把结果整理成预检需要的字段。
"""
from aoqi_client.formation_code import game_parse


def precheck_code(code):
    """一条阵型代码 → `{"ok": bool, "errors": [...], "warnings": [...]}`。

    `errors` 非空就表示游戏会拒绝导入（「阵型代码有误，导入失败」/「已过期」）；
    `warnings` 不影响导入，但和官方预期不一致，建议先看一眼。
    """
    result = game_parse(code)
    return {
        "ok": bool(result.get("ok")),
        "errors": list(result.get("errors") or []),
        "warnings": list(result.get("warnings") or []),
    }


def _side_errors(label, result):
    """把一侧的 errors 加上「我方/对手」前缀；没有 errors 也给一条兜底原因。"""
    if result.get("errors"):
        return ["%s：%s" % (label, message) for message in result["errors"]]
    return ["%s：阵型代码不合法（未给出具体原因）" % label]


def precheck_experiment(exp):
    """一条实验的左右两串代码各预检一次，返回两边结果与总体 ok。

    返回 `{"ok", "left", "right", "errors"}`：`errors` 是带「我方/对手」前缀的
    中文原因，可以直接拼进失败原因或打印。
    """
    exp = exp if isinstance(exp, dict) else {}
    left = precheck_code(exp.get("left_code"))
    right = precheck_code(exp.get("right_code"))
    errors = []
    if not left["ok"]:
        errors.extend(_side_errors("我方", left))
    if not right["ok"]:
        errors.extend(_side_errors("对手", right))
    return {"ok": left["ok"] and right["ok"], "left": left, "right": right, "errors": errors}
