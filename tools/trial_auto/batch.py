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

修复规格（2026-10-25）之后新增：

- 顶层可选 `whiteboard`：一批一种白板设定（五个中文键 → 正整数），代码里出现白板精英时必填；
- 顶层可选 `manual_setup`：用户在试用界面手动改过、抓包拿不到的设定（原样写进清单）；
- 实验可选 `bonus`：`{"left": [...], "right": [...]}`，该场开战前左右阵「特殊加成」面板里
  **恰好**勾这些（名称见 `bonus.BONUS_NAMES`，含排位守阵 buff）；缺省两侧都不勾。工具每场都
  按声明勾选并读回核对，所以加成不靠「上一场留下来」；
- 「不可见字段」防护：相邻两场同一侧可见阵容完全相同、但战报里看不到的字段（阵型加成、
  元素技目标、生效通灵技）不同时拒绝本批——否则一次导入没生效会产出错配样本。

养成方案切换规格（2026-10-26）之后新增：

- 顶层可选 `cultivation_scheme`：切养成时用的方案号，整数 1～6，缺省 6。用户在方案 1～5
  里手动改过养成，所以固定用一个专用方案（实测方案 6 是没改过的超完美：8 颗星神、2 个星轮，
  与模板 3 一致）；
- 实验可选 `cultivation`：开打前把每只精灵的养成切成指定页签（`"超完美"`/`"完美"`/`"至尊"`）。
  字符串表示左右两阵都切，对象 `{"left": …, "right": …}` 分别设，值 `null` 或整体缺省表示
  该侧不动（行为与不写完全相同）；工具切完会逐格读像素核对。

本模块只做解析与校验，报错一律 `BatchError`、简体中文并点明第几条哪字段。
"""
import copy
import json

from aoqi_client.formation_code import game_parse
from aoqi_sim.lineup import WHITEBOARD_RACES, WHITEBOARD_RANGES
from aoqi_sim.trial_replay import NAME_RE
from tools.trial_auto.bonus import parse_bonus
from tools.trial_auto.cultivation import (DEFAULT_SCHEME, SCHEME_NUMBERS,
                                          parse_cultivation)
from tools.trial_auto.auto_select import AutoSelectError, parse_auto_select
from tools.trial_auto.manual_select import (clone_manual_select,
                                            empty_manual_select,
                                            parse_manual_select)

# 养成方案兜底（主人 2026-11-13）：默认不再因「面板打不开/页签状态不对」停批
DEFAULT_CULTIVATION_STRICT = False

DEFAULT_PORTS = [8000, 8001]
DEFAULT_CULTIVATION_SCHEME = DEFAULT_SCHEME
MIN_PORT = 1
MAX_PORT = 65535
# 白板设定的五个键与允许范围只认 `aoqi_sim.lineup` 里那一份（不在这里另写一套数值）
WHITEBOARD_KEYS = tuple(WHITEBOARD_RANGES)
# 游戏阵型代码里的关联类型：1 = 召唤/契约（占自己的格子），2 = 携带/神使（与主人同格）
LINK_SUMMON = 1
LINK_CARRY = 2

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


def _parse_experiment(index, exp, default_manual_select=None, default_every_run=False,
                      default_auto_select=None, default_auto_every_run=False):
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

    try:
        bonus = parse_bonus(exp.get("bonus"), "bonus")
    except ValueError as exc:
        raise BatchError("%s的 %s" % (label, exc))

    try:
        cultivation = parse_cultivation(exp.get("cultivation"), "cultivation")
    except ValueError as exc:
        raise BatchError("%s的 %s" % (label, exc))

    if "manual_select" in exp:
        try:
            manual_select = parse_manual_select(exp.get("manual_select"), "manual_select")
        except ValueError as exc:
            raise BatchError("%s的 %s" % (label, exc))
    elif default_manual_select is not None:
        manual_select = clone_manual_select(default_manual_select)
    else:
        manual_select = empty_manual_select()

    if "manual_select_every_run" in exp and exp.get("manual_select_every_run") is not None:
        every_run = exp.get("manual_select_every_run")
        if not isinstance(every_run, bool):
            raise BatchError("%s的 manual_select_every_run 必须是 true/false（实际是%s）"
                             % (label, _type_name(every_run)))
    else:
        every_run = bool(default_every_run)

    if "auto_select" in exp:
        try:
            auto_select = parse_auto_select(exp.get("auto_select"), "auto_select")
        except (ValueError, AutoSelectError) as exc:
            raise BatchError("%s的 %s" % (label, exc))
    elif default_auto_select is not None:
        auto_select = copy.deepcopy(default_auto_select)
    else:
        auto_select = None

    if "auto_select_every_run" in exp and exp.get("auto_select_every_run") is not None:
        auto_every_run = exp.get("auto_select_every_run")
        if not isinstance(auto_every_run, bool):
            raise BatchError("%s的 auto_select_every_run 必须是 true/false（实际是%s）"
                             % (label, _type_name(auto_every_run)))
    else:
        auto_every_run = bool(default_auto_every_run)

    return {
        "name": name,
        "left_code": codes["left_code"],
        "right_code": codes["right_code"],
        "note": note,
        "repeat": repeat,
        "bonus": bonus,
        "cultivation": cultivation,
        "manual_select": manual_select,
        "manual_select_every_run": every_run,
        "auto_select": auto_select,
        "auto_select_every_run": auto_every_run,
    }


def _parse_auto_select_every_run(value):
    """批次级「重复场是否每次都自动重选」：缺省 False；给了必须是布尔值。"""
    if value is None:
        return False
    if not isinstance(value, bool):
        raise BatchError("批次 auto_select_every_run 必须是 true/false（实际是%s）"
                         % _type_name(value))
    return value


def _parse_manual_select_every_run(value):
    """批次级「重复场是否每次都手选」：缺省 False；给了必须是布尔值。"""
    if value is None:
        return False
    if not isinstance(value, bool):
        raise BatchError("批次 manual_select_every_run 必须是 true/false（实际是%s）"
                         % _type_name(value))
    return value


def _parse_cultivation_strict(value):
    """批次级「养成切换严格模式」：缺省 False（走兜底）；给了就必须是布尔值。"""
    if value is None:
        return DEFAULT_CULTIVATION_STRICT
    if not isinstance(value, bool):
        raise BatchError("批次 cultivation_strict（养成切换严格模式）必须是 true/false（实际是%s）"
                         % _type_name(value))
    return value


def _parse_cultivation_scheme(value):
    """批次级养成方案号：缺省 6；给了就必须是 1～6 的整数（布尔不算整数）。"""
    if value is None:
        return DEFAULT_CULTIVATION_SCHEME
    if isinstance(value, bool) or not isinstance(value, int):
        raise BatchError("批次 cultivation_scheme（养成方案号）必须是 1–6 的整数（实际是%s）"
                         % _type_name(value))
    if value not in SCHEME_NUMBERS:
        raise BatchError("批次 cultivation_scheme=%d 超出允许范围 %d–%d"
                         % (value, SCHEME_NUMBERS[0], SCHEME_NUMBERS[-1]))
    return value


def _parse_whiteboard(value):
    """批次级白板设定：`None` 或恰好五个中文键的整数对象（返回按固定键序的新 dict）。"""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise BatchError("批次 whiteboard（白板设定）必须是 JSON 对象（实际是%s）" % _type_name(value))
    keys_text = "、".join(WHITEBOARD_KEYS)
    missing = [key for key in WHITEBOARD_KEYS if key not in value]
    if missing:
        raise BatchError("批次 whiteboard 缺少键「%s」（五个键必须恰好是：%s）"
                         % ("、".join(missing), keys_text))
    extra = [str(key) for key in value if key not in WHITEBOARD_RANGES]
    if extra:
        raise BatchError("批次 whiteboard 有未知键「%s」（五个键必须恰好是：%s）"
                         % ("、".join(extra), keys_text))
    out = {}
    for key in WHITEBOARD_KEYS:
        low, high = WHITEBOARD_RANGES[key]
        item = value[key]
        if isinstance(item, bool) or not isinstance(item, int):
            raise BatchError("批次 whiteboard 的「%s」必须是非布尔整数（实际是%s）"
                             % (key, _type_name(item)))
        if not low <= item <= high:
            raise BatchError("批次 whiteboard 的「%s」=%d 超出允许范围 %d–%d"
                             % (key, item, low, high))
        out[key] = item
    return out


def _parse_manual_setup(value):
    """批次级手动设定：自由文本，缺省或 `None` 记空字符串（清单里写「无」）。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise BatchError("批次 manual_setup（手动设定）必须是字符串（实际是%s）" % _type_name(value))
    return value


def _is_whiteboard_race(race):
    """raceId 是否是白板精英（白板编号只在 `aoqi_sim.engine.WHITEBOARD_RACES` 定义一份）。"""
    if isinstance(race, bool) or not isinstance(race, int):
        return False
    return race in WHITEBOARD_RACES


def code_has_whiteboard(code):
    """阵型代码里是否出现白板精英（顶层 `ps[].r` 或关联精灵 `ps[].a.r`）。"""
    parsed = game_parse(code)
    obj = parsed.get("object")
    if not isinstance(obj, dict):
        return False
    entries = obj.get("ps")
    if not isinstance(entries, list):
        return False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if _is_whiteboard_race(entry.get("r")):
            return True
        link = entry.get("a")
        if isinstance(link, dict) and _is_whiteboard_race(link.get("r")):
            return True
    return False


def _slot_of(entry, default=0):
    """格子编号（缺省按 0 号格，与官方导入一致）。"""
    slot = entry.get("p")
    if isinstance(slot, int) and not isinstance(slot, bool):
        return int(slot)
    return int(default)


def visible_lineup(code):
    """阵型代码里**战报看得见**的阵容 → 排序后的元组，每项 `(格子, raceId, 角色)`。

    角色取 `main`（主精灵）/`link`（`ar=1` 的召唤/契约精灵，占自己的格子）/
    `attach`（`ar=2` 的同格附属）。raceId 用代码原值，不归本体。代码预检不合法时返回
    空元组（交给运行期预检失败，不做「不可见字段」推断）。
    """
    parsed = game_parse(code)
    obj = parsed.get("object")
    if not parsed.get("ok") or not isinstance(obj, dict):
        return ()
    entries = obj.get("ps")
    if not isinstance(entries, list):
        return ()
    units = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        slot = _slot_of(entry)
        race = entry.get("r")
        if isinstance(race, bool) or not isinstance(race, int):
            continue
        units.append((slot, int(race), "main"))
        link = entry.get("a")
        if not isinstance(link, dict):
            continue
        link_race = link.get("r")
        if isinstance(link_race, bool) or not isinstance(link_race, int):
            continue
        if entry.get("ar") == LINK_CARRY:
            units.append((slot, int(link_race), "attach"))
        else:
            # ar=1（召唤/契约）占自己的格子；未知 ar 按独立单位处理，与游戏「不是携带就是独立」一致
            units.append((_slot_of(link, default=slot), int(link_race), "link"))
    return tuple(sorted(units))


def invisible_fields(code):
    """阵型代码里**战报看不到**的字段：`{"a": 阵型加成, "ts": 元素技, "p": 生效通灵技}`。"""
    parsed = game_parse(code)
    obj = parsed.get("object")
    if not isinstance(obj, dict):
        return {"a": None, "ts": None, "p": None}
    combo = obj.get("sc")
    combo = combo if isinstance(combo, dict) else {}
    return {"a": obj.get("a"), "ts": combo.get("ts"), "p": combo.get("p")}


def execution_order(experiments):
    """按实验顺序把 `repeat` 展开成实际执行顺序：`[(实验, 第几场)]`（序号从 1 开始）。"""
    order = []
    for exp in experiments or []:
        if not isinstance(exp, dict):
            continue
        repeat = exp.get("repeat", 1)
        if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat <= 0:
            repeat = 1
        for index in range(1, repeat + 1):
            order.append((exp, index))
    return order


_SIDE_LABELS = (("left_code", "左阵（我方）"), ("right_code", "右阵（对手）"))


def _check_invisible_fields(experiments):
    """相邻两场同一侧「可见阵容相同、不可见字段不同」时拒绝本批。

    按实际执行顺序（含重复场）逐侧比较；代码预检不合法的那一场跳过比较（它会在运行期
    预检阶段失败、不进游戏），但仍与上一条合法代码继续比较，避免漏掉真实风险。
    """
    numbered = []
    for exp_index, exp in enumerate(experiments or [], 1):
        if not isinstance(exp, dict):
            continue
        for _exp, _index in execution_order([exp]):
            numbered.append((exp_index, exp))
    for side, label in _SIDE_LABELS:
        previous = None
        for exp_index, exp in numbered:
            code = exp.get(side)
            visible = visible_lineup(code)
            if not visible:
                # 代码非法（或没有精灵）：运行期预检会拒绝，不属于「导入悄悄没生效」的风险
                continue
            fields = invisible_fields(code)
            if previous is not None and previous[0] == visible and previous[1] != fields:
                raise BatchError(
                    "第 %d 条实验（%s）与第 %d 条实验（%s）的%s可见阵容完全相同，"
                    "但阵型加成/元素技/通灵技（战报里看不到）不同：导入一旦没生效就会产出错配样本。"
                    "请在中间插入一条可见阵容不同的实验或调整顺序"
                    % (previous[2], previous[3], exp_index, exp.get("name"), label))
            previous = (visible, fields, exp_index, exp.get("name"))
    return


def parse_batch(obj):
    """解析批次对象，返回规范化后的 `{"name", "ports", "experiments", "whiteboard",
    "manual_setup", "cultivation_scheme", "cultivation_strict",
    "manual_select", "manual_select_every_run"}`。

    `obj` 是已经 `json.loads` 过的 dict；不合法抛 `BatchError`。
    """
    _require_object(obj, "批次文件顶层")
    name = _parse_name(obj.get("name"))
    ports = _parse_ports(obj.get("ports"))
    whiteboard = _parse_whiteboard(obj.get("whiteboard"))
    manual_setup = _parse_manual_setup(obj.get("manual_setup"))
    cultivation_scheme = _parse_cultivation_scheme(obj.get("cultivation_scheme"))
    cultivation_strict = _parse_cultivation_strict(obj.get("cultivation_strict"))
    try:
        default_manual_select = parse_manual_select(obj.get("manual_select"), "批次 manual_select")
    except ValueError as exc:
        raise BatchError(str(exc))
    manual_select_every_run = _parse_manual_select_every_run(obj.get("manual_select_every_run"))
    try:
        default_auto_select = parse_auto_select(obj.get("auto_select"), "批次 auto_select")
    except (ValueError, AutoSelectError) as exc:
        raise BatchError(str(exc))
    auto_select_every_run = _parse_auto_select_every_run(obj.get("auto_select_every_run"))

    experiments = obj.get("experiments")
    if not isinstance(experiments, list):
        raise BatchError("批次 experiments 必须是数组（实际是%s）" % _type_name(experiments))
    if not experiments:
        raise BatchError("批次 experiments 不能为空（至少要有一条实验）")

    parsed = []
    seen = set()
    for index, exp in enumerate(experiments, 1):
        item = _parse_experiment(index, exp,
                                 default_manual_select=default_manual_select,
                                 default_every_run=manual_select_every_run,
                                 default_auto_select=default_auto_select,
                                 default_auto_every_run=auto_select_every_run)
        if item["name"] in seen:
            raise BatchError("第 %d 条实验的 name=%r 与前面的实验重名（产物会互相覆盖）"
                             % (index, item["name"]))
        seen.add(item["name"])
        if whiteboard is None:
            for side, label in _SIDE_LABELS:
                if code_has_whiteboard(item[side]):
                    raise BatchError(
                        "第 %d 条实验（%s）的%s代码里有白板精英（raceId %s），"
                        "但批次没有声明 whiteboard（本批白板设定）：白板数值不能随代码导入，"
                        "必须写进批次顶层；白板设定不同的实验要拆成不同批次（五个键：%s）"
                        % (index, item["name"], label,
                           "、".join(str(race) for race in WHITEBOARD_RACES),
                           "、".join(WHITEBOARD_KEYS)))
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
    _check_invisible_fields(parsed)
    return {"name": name, "ports": ports, "experiments": parsed,
            "whiteboard": whiteboard, "manual_setup": manual_setup,
            "cultivation_scheme": cultivation_scheme,
            "cultivation_strict": cultivation_strict,
            "manual_select": default_manual_select,
            "manual_select_every_run": manual_select_every_run,
            "auto_select": default_auto_select,
            "auto_select_every_run": auto_select_every_run}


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
