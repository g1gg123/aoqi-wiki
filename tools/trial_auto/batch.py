# -*- coding: utf-8 -*-
"""实验批次文件解析（纯函数）。

批次文件格式见规格
`docs/research/2026-10-24-精灵试用自动跑批工具规格.md` 4.1 节：

    {
      "name": "批次名",
      "ports": [8000, 8001],
      "experiments": [
        {"name": "trial-xx-a", "left_code": "AQ…LEGEND", "right_code": "AQ…LEGEND",
         "note": "备注", "repeat": 1}
      ]
    }

- `name`：批次名（非空字符串）；
- `ports`：游戏端口列表，缺省 `[8000, 8001]`；
- `experiments`：非空列表，每条 = 实验名 + 我方代码 + 对手代码 + 可选备注 / 重复场数；
- `name` 用于命名产物，必须满足 `trial_replay.NAME_RE`（不以 `_` 开头等）。

本模块只做解析与校验，报错一律 `BatchError`、简体中文并点明第几条哪字段。
"""
import json

from aoqi_sim.trial_replay import NAME_RE

DEFAULT_PORTS = [8000, 8001]
MIN_PORT = 1
MAX_PORT = 65535

# `NAME_RE` 的中文说明（报错时给用户看，避免直接抛正则）
NAME_RULE_TEXT = "首字符不能是下划线，只能包含中文、字母、数字、-、_，长度 1–60"


class BatchError(ValueError):
    """批次文件不合法（消息简体中文，点明哪条哪字段）。"""


def _type_name(value):
    """中文类型名（只用在报错里）。"""
    if isinstance(value, bool):
        return "布尔值"
    if isinstance(value, int):
        return "整数"
    if isinstance(value, float):
        return "小数"
    if isinstance(value, str):
        return "字符串"
    if isinstance(value, list):
        return "数组"
    if value is None:
        return "空值"
    if isinstance(value, dict):
        return "对象"
    return type(value).__name__


def _require_object(value, where):
    if not isinstance(value, dict):
        raise BatchError("%s必须是 JSON 对象（实际是%s）" % (where, _type_name(value)))


def _parse_name(value):
    """批次名：非空字符串（两端空白会去掉）。"""
    if not isinstance(value, str):
        raise BatchError("批次缺少 name（批次名）或不是字符串（实际是%s）" % _type_name(value))
    name = value.strip()
    if not name:
        raise BatchError("批次 name（批次名）不能为空")
    return name


def _parse_ports(value):
    """端口列表：缺省 [8000, 8001]；给了就必须是非空的正整数列表。"""
    if value is None:
        return list(DEFAULT_PORTS)
    if not isinstance(value, list):
        raise BatchError("批次 ports 必须是整数数组（实际是%s）" % _type_name(value))
    if not value:
        raise BatchError("批次 ports 不能是空数组（缺省时用 %s）" % DEFAULT_PORTS)
    ports = []
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, int):
            raise BatchError("批次 ports 第 %d 项不是整数（实际是%s）" % (index + 1, _type_name(item)))
        if not MIN_PORT <= item <= MAX_PORT:
            raise BatchError("批次 ports 第 %d 项 %d 超出端口范围 %d–%d"
                             % (index + 1, item, MIN_PORT, MAX_PORT))
        ports.append(item)
    return ports


def _experiment_label(index, exp):
    """第 N 条实验的称呼（尽量带实验名，便于定位）。"""
    if isinstance(exp, dict) and isinstance(exp.get("name"), str) and exp.get("name").strip():
        return "第 %d 条实验（%s）" % (index, exp["name"].strip())
    return "第 %d 条实验" % index


def _parse_experiment(index, exp):
    """解析并规范化一条实验（返回新 dict，不修改入参）。"""
    if not isinstance(exp, dict):
        raise BatchError("第 %d 条实验必须是 JSON 对象（实际是%s）" % (index, _type_name(exp)))
    label = _experiment_label(index, exp)

    name = exp.get("name")
    if not isinstance(name, str):
        raise BatchError("%s缺少 name（实验名）或不是字符串（实际是%s）" % (label, _type_name(name)))
    name = name.strip()
    if not name:
        raise BatchError("%s的 name（实验名）不能为空" % label)
    if NAME_RE.fullmatch(name) is None:
        raise BatchError("%s的 name=%r 不符合研究名规则（%s）" % (label, name, NAME_RULE_TEXT))

    codes = {}
    for key in ("left_code", "right_code"):
        value = exp.get(key)
        if not isinstance(value, str):
            raise BatchError("%s的 %s 必须是非空字符串（实际是%s）"
                             % (label, key, _type_name(value)))
        value = value.strip()
        if not value:
            raise BatchError("%s的 %s 不能为空" % (label, key))
        codes[key] = value

    note = exp.get("note", "")
    if note is None:
        note = ""
    if not isinstance(note, str):
        raise BatchError("%s的 note 必须是字符串（实际是%s）" % (label, _type_name(note)))

    repeat = exp.get("repeat", 1)
    if isinstance(repeat, bool) or not isinstance(repeat, int):
        raise BatchError("%s的 repeat 必须是正整数（实际是%s）" % (label, _type_name(repeat)))
    if repeat <= 0:
        raise BatchError("%s的 repeat 必须是正整数（实际是 %d）" % (label, repeat))

    return {
        "name": name,
        "left_code": codes["left_code"],
        "right_code": codes["right_code"],
        "note": note,
        "repeat": repeat,
    }


def parse_batch(obj):
    """解析批次对象，返回规范化后的 `{"name", "ports", "experiments"}`。

    `obj` 是已经 `json.loads` 过的 dict；不合法抛 `BatchError`。
    """
    _require_object(obj, "批次文件顶层")
    name = _parse_name(obj.get("name"))
    ports = _parse_ports(obj.get("ports"))

    experiments = obj.get("experiments")
    if not isinstance(experiments, list):
        raise BatchError("批次 experiments 必须是数组（实际是%s）" % _type_name(experiments))
    if not experiments:
        raise BatchError("批次 experiments 不能为空（至少要有一条实验）")

    parsed = []
    seen = set()
    for index, exp in enumerate(experiments, 1):
        item = _parse_experiment(index, exp)
        if item["name"] in seen:
            raise BatchError("第 %d 条实验的 name=%r 与前面的实验重名（产物会互相覆盖）"
                             % (index, item["name"]))
        seen.add(item["name"])
        parsed.append(item)

    # repeat > 1 时产物名是 `<name>-<序号>`：展开后也不能和别的实验撞名
    artifacts = {}
    for index, item in enumerate(parsed, 1):
        if item["repeat"] == 1:
            names = [item["name"]]
        else:
            names = ["%s-%d" % (item["name"], serial)
                     for serial in range(1, item["repeat"] + 1)]
        for artifact in names:
            owner = artifacts.get(artifact)
            if owner is not None:
                raise BatchError("第 %d 条实验的产物名 %r 与第 %d 条实验冲突（repeat 展开后重名）"
                                 % (index, artifact, owner))
            artifacts[artifact] = index
    return {"name": name, "ports": ports, "experiments": parsed}


def load_batch(path):
    """读批次 JSON 文件并调用 `parse_batch`；读不了/编码不对/不是合法 JSON 都抛 `BatchError`。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as stream:
            text = stream.read()
    except UnicodeDecodeError as exc:
        raise BatchError("批次文件不是 UTF-8 编码（%s）：%s；请另存为 UTF-8 后重试"
                         % (path, exc))
    except OSError as exc:
        raise BatchError("读不了批次文件 %s：%s" % (path, exc))
    try:
        obj = json.loads(text)
    except ValueError as exc:
        raise BatchError("批次文件不是合法的 JSON（%s）：%s" % (path, exc))
    return parse_batch(obj)
