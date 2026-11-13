# -*- coding: utf-8 -*-
"""精灵试用「导入阵型代码后手动选择」（契约兽、元能技、幻元技）。

背景：跑批流程默认在导入两侧阵型代码后直接设养成、设特殊加成并点击「开始战斗」。
部分实验需要在导入代码后人工在游戏布阵页里手动点选/调整：
- 契约兽
- 元素技 / 赋能技（统称「元能技」）
- 幻元技

本模块提供纯函数配置解析（供 `batch.py` 与 `run_batch.py` 共用）和交互编排
`apply_manual_select`（供 `runner.py` 与单元测试用假界面调用）。
"""
import re

SIDES = ("left", "right")
ITEM_CONTRACT = "契约兽"
ITEM_ELEMENT = "元能技"
ITEM_ILLUSION = "幻元技"
MANUAL_SELECT_ITEMS = (ITEM_CONTRACT, ITEM_ELEMENT, ITEM_ILLUSION)

ITEM_ALIASES = {
    "契约兽": ITEM_CONTRACT,
    "元能技": ITEM_ELEMENT,
    "元素技": ITEM_ELEMENT,
    "赋能技": ITEM_ELEMENT,
    "元素技/赋能技": ITEM_ELEMENT,
    "幻元技": ITEM_ILLUSION,
}

ITEM_DISPLAY = {
    ITEM_CONTRACT: "契约兽",
    ITEM_ELEMENT: "元能技（元素技/赋能技）",
    ITEM_ILLUSION: "幻元技",
}

_CLEAR_TOKENS = frozenset(("", "none", "off", "无"))
_ALL_TOKENS = frozenset(("all", "全部"))
_BOTH_TOKENS = frozenset(("both", "all", "全部", "双侧", "两侧"))
_LEFT_TOKENS = frozenset(("left", "左", "左阵", "我方"))
_RIGHT_TOKENS = frozenset(("right", "右", "右阵", "对手"))
_SPLIT_RE = re.compile(r"[,，、;/\s]+")


class ManualSelectError(Exception):
    """导入后手动选择阶段出错（消息简体中文）。"""


def side_label(side):
    """`left`/`right` → 「左阵」/「右阵」。"""
    return "左阵" if side == "left" else "右阵"


def empty_manual_select():
    """返回空的手动选择声明：`{"left": [], "right": []}`。"""
    return {"left": [], "right": []}


def clone_manual_select(value):
    """深拷贝规范化后的 `{"left": [...], "right": [...]}`。"""
    data = value if isinstance(value, dict) else {}
    return {side: list(data.get(side) or []) for side in SIDES}


def has_manual_select(manual_select):
    """是否至少在一侧声明了需要手动选择的项。"""
    if not isinstance(manual_select, dict):
        return False
    return any(bool(manual_select.get(side)) for side in SIDES)


def has_manual_contract(manual_select, side):
    """指定一侧是否声明了手选「契约兽」。"""
    if not isinstance(manual_select, dict):
        return False
    return ITEM_CONTRACT in (manual_select.get(side) or ())


def format_items(items):
    """把规范化项列表格式化成给人看的顿号文本（如 `契约兽、元能技（元素技/赋能技）`）。"""
    return "、".join(ITEM_DISPLAY.get(item, item) for item in items or ())


def setting_text(manual_select):
    """一条实验的手选设定 → 中文摘要（未开启返回「不暂停」）。"""
    if not has_manual_select(manual_select):
        return "不暂停"
    parts = []
    for side in SIDES:
        items = list((manual_select or {}).get(side) or [])
        parts.append("%s %s" % (side_label(side), format_items(items) if items else "不暂停"))
    return "、".join(parts)


def _type_name(value):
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


def _normalize_item(token, where):
    if not isinstance(token, str):
        raise ValueError("%s 的选项必须是字符串（实际是%s：%r）"
                         % (where, _type_name(token), token))
    cleaned = token.strip()
    mapped = ITEM_ALIASES.get(cleaned)
    if mapped is None:
        valid = "、".join(("契约兽", "元能技（元素技/赋能技）", "幻元技"))
        raise ValueError("%s 里的「%s」不是可手选项（可选：%s）" % (where, cleaned, valid))
    return mapped


def _dedup_append(items, item):
    if item not in items:
        items.append(item)


def _parse_side_items(value, where):
    """解析单侧的手动选择声明，返回去重保序的规范化项列表。"""
    if value is None or value is False:
        return []
    if value is True:
        return list(MANUAL_SELECT_ITEMS)
    if isinstance(value, str):
        cleaned = value.strip()
        lowered = cleaned.lower()
        if lowered in _CLEAR_TOKENS:
            return []
        if lowered in _ALL_TOKENS:
            return list(MANUAL_SELECT_ITEMS)
        tokens = [part for part in _SPLIT_RE.split(cleaned) if part]
        out = []
        for token in tokens:
            if token.lower() in _ALL_TOKENS:
                for item in MANUAL_SELECT_ITEMS:
                    _dedup_append(out, item)
            else:
                _dedup_append(out, _normalize_item(token, where))
        return out
    if isinstance(value, list):
        out = []
        for item in value:
            _dedup_append(out, _normalize_item(item, where))
        return out
    raise ValueError("%s 必须是选项数组、选项名称或布尔值（实际是%s：%r）"
                     % (where, _type_name(value), value))


def parse_manual_select(value, where="manual_select"):
    """批次/实验里的 `manual_select` 声明 → `{"left": [...], "right": [...]}`。

    支持：
    - `None` / `False` / `"none"` / `"off"` / `"无"`：两侧都不暂停；
    - `True` / `"both"` / `"all"` / `"全部"`：两侧都暂停手选全部三项；
    - `"left"` / `"right"`（或 `"左"`/`"右"`）：对应一侧暂停手选全部三项；
    - `{"left": …, "right": …}`：每侧可填 `true`/`false`/`null`/`"all"`/单串或数组
      （元素技、赋能技自动归一化为「元能技」）。
    """
    if value is None or value is False:
        return empty_manual_select()
    if value is True:
        return {side: list(MANUAL_SELECT_ITEMS) for side in SIDES}
    if isinstance(value, str):
        cleaned = value.strip()
        lowered = cleaned.lower()
        if lowered in _CLEAR_TOKENS:
            return empty_manual_select()
        if lowered in _BOTH_TOKENS:
            return {side: list(MANUAL_SELECT_ITEMS) for side in SIDES}
        if lowered in _LEFT_TOKENS:
            return {"left": list(MANUAL_SELECT_ITEMS), "right": []}
        if lowered in _RIGHT_TOKENS:
            return {"left": [], "right": list(MANUAL_SELECT_ITEMS)}
        raise ValueError(
            "%s 的「%s」无法确定是左阵还是右阵：请写 left / right / both，"
            "或用 {\"left\": […], \"right\": […]} 指定侧与项目"
            % (where, cleaned))
    if isinstance(value, list):
        raise ValueError(
            "%s 不能直接写数组（无法区分左阵还是右阵），请包在 {\"left\": […], \"right\": […]} 里"
            % where)
    if not isinstance(value, dict):
        raise ValueError("%s 必须是 {\"left\": …, \"right\": …} 对象、left/right/both 或布尔值"
                         "（实际是%s：%r）" % (where, _type_name(value), value))
    unknown = [str(key) for key in value if key not in SIDES]
    if unknown:
        raise ValueError("%s 有未知键 %s（只能是 left / right）" % (where, "、".join(unknown)))
    return {side: _parse_side_items(value.get(side), "%s.%s" % (where, side)) for side in SIDES}


def _side_targets(token, where):
    lowered = token.strip().lower()
    if lowered in _LEFT_TOKENS:
        return ("left",)
    if lowered in _RIGHT_TOKENS:
        return ("right",)
    if lowered in _BOTH_TOKENS:
        return SIDES
    raise ValueError("%s 里的侧名「%s」不合法（可选：left、right、both）" % (where, token))


def _resolve_cli_actions(specs):
    """把 `--manual-select` 列表解析成按顺序应用的 `(sides, items, clear)` 动作列表。"""
    actions = []
    for raw in specs or []:
        if not isinstance(raw, str):
            raise ValueError("--manual-select 参数必须是字符串（实际是 %r）" % (raw,))
        text = raw.strip()
        if not text:
            raise ValueError("--manual-select 不能为空")
        if text.lower() in _CLEAR_TOKENS:
            actions.append((SIDES, [], True))
            continue
        if ":" in text or "：" in text:
            sep = ":" if ":" in text else "："
            side_part, item_part = text.split(sep, 1)
            targets = _side_targets(side_part, "--manual-select")
            items = _parse_side_items(item_part, "--manual-select %s" % side_part.strip())
            actions.append((targets, items, not items))
            continue
        parsed = parse_manual_select(text, where="--manual-select")
        for side in SIDES:
            if parsed[side]:
                actions.append(((side,), parsed[side], False))
    return actions


def parse_cli_manual_select(specs):
    """解析命令行 `--manual-select` 参数列表。

    返回 `None`（未传）或 `{"left": [...], "right": [...]}`；格式不合法抛 `ValueError`。
    支持：`left`、`right`、`both`、`none`、`left:契约兽,元能技`、`right:幻元技`、
    `left:元素技,赋能技`、`both:all` 等。
    """
    if not specs:
        return None
    state = empty_manual_select()
    for targets, items, clear in _resolve_cli_actions(specs):
        for side in targets:
            if clear:
                state[side] = []
            else:
                for item in items:
                    _dedup_append(state[side], item)
    return state


def apply_cli_manual_select(batch, cli_specs=None, every_run=False):
    """把命令行 `--manual-select` / `--manual-every-run` 应用到已解析的 `batch`（返回新对象）。"""
    if not isinstance(batch, dict):
        return batch
    actions = _resolve_cli_actions(cli_specs) if cli_specs else []
    out = dict(batch)
    if every_run:
        out["manual_select_every_run"] = True

    def _merge_one(base):
        merged = clone_manual_select(base)
        for targets, items, clear in actions:
            for side in targets:
                if clear:
                    merged[side] = []
                else:
                    for item in items:
                        _dedup_append(merged[side], item)
        return merged

    if actions:
        out["manual_select"] = _merge_one(batch.get("manual_select"))
    else:
        out["manual_select"] = clone_manual_select(batch.get("manual_select"))

    new_experiments = []
    for exp in batch.get("experiments") or []:
        if not isinstance(exp, dict):
            new_experiments.append(exp)
            continue
        item = dict(exp)
        if actions:
            item["manual_select"] = _merge_one(exp.get("manual_select"))
        else:
            item["manual_select"] = clone_manual_select(exp.get("manual_select"))
        if every_run:
            item["manual_select_every_run"] = True
        new_experiments.append(item)
    out["experiments"] = new_experiments
    return out


def apply_manual_select(ui, side, items, exp_name=None, artifact=None, log=None):
    """在导入阵型代码后打开该侧布阵页并暂停等待人工手选，完成后回到摆阵主界面。

    `ui` 需提供：
    - `enter_lineup(side)`：点该侧「布阵」进入布阵页，返回是否到位；
    - `prompt(side, items, exp_name=..., artifact=...)`：提示用户手选并等待确认，
      返回 True 继续、False 表示用户主动取消（`q`）；
    - `ensure_setup()`：确认或关闭布阵页回到摆阵主界面，返回是否成功。
    """
    log = log or (lambda _message: None)
    if side not in SIDES:
        raise ManualSelectError("手选阵营不合法：%r（只能是 left / right）" % (side,))
    normalized = [_normalize_item(item, "手选项目") for item in (items or [])]
    deduped = []
    for item in normalized:
        _dedup_append(deduped, item)
    if not deduped:
        return {"side": side, "items": [], "skipped": True, "aborted": False}

    label = side_label(side)
    title = artifact or exp_name or "?"
    log("[%s] 进入%s布阵页，等待手动选择：%s" % (title, label, format_items(deduped)))
    if not ui.enter_lineup(side):
        raise ManualSelectError("%s：点「布阵」后没有进入布阵页" % label)
    proceed = ui.prompt(side, deduped, exp_name=exp_name, artifact=artifact)
    if not proceed:
        return {"side": side, "items": deduped, "skipped": False, "aborted": True}
    if not ui.ensure_setup():
        raise ManualSelectError("%s：手选完成后没能回到摆阵主界面（请确认已关闭子弹窗）" % label)
    return {"side": side, "items": deduped, "skipped": False, "aborted": False}
