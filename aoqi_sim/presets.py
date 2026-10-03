"""场景预设：读取、校验与命令行追加项合并。"""
import copy
import json
from pathlib import Path

from .model import DEFAULT_SCENE, InputError, _check_scene
from .plugins import STATUSES

_KEYS = {"id", "name", "kind", "status", "note", "source", "scene"}


class PresetError(ValueError):
    pass


def load_preset(path):
    """读取并校验单个预设文件，保留原有场景字段。"""
    path = Path(path)
    try:
        with path.open(encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (OSError, ValueError) as e:
        raise PresetError("%s：预设 JSON 读取失败：%s" % (path, e)) from e
    if not isinstance(data, dict):
        raise PresetError("%s：预设应为对象" % path)
    extra = sorted(set(data) - _KEYS)
    if extra:
        raise PresetError("%s：有未知字段：%s" % (path, "、".join(extra)))
    for key in ("id", "name"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise PresetError("%s：%s 应为非空字符串" % (path, key))
    if data.get("kind") not in ("pve", "pvp"):
        raise PresetError("%s：kind 应为 pve 或 pvp" % path)
    if data.get("status") not in STATUSES:
        raise PresetError("%s：status 应为 %s 之一" % (path, "、".join(STATUSES)))
    for key, kind, label in (("note", str, "字符串"), ("source", dict, "对象")):
        if key in data and not isinstance(data[key], kind):
            raise PresetError("%s：%s 应为%s" % (path, key, label))
    scene = data.get("scene")
    if not isinstance(scene, dict):
        raise PresetError("%s：scene 应为对象" % path)
    extra = sorted(set(scene) - (set(DEFAULT_SCENE) - {"seed"}))
    if extra:
        raise PresetError("%s：scene 有不允许的字段：%s" % (path, "、".join(extra)))
    try:
        _check_scene(copy.deepcopy(scene))
    except InputError as e:
        raise PresetError("%s：%s" % (path, e)) from e
    return data


def load_presets(path):
    """读取目录下的预设，不递归查找。"""
    path = Path(path)
    if not path.exists():
        return {}
    out = {}
    try:
        files = sorted(path.glob("*.json"))
    except OSError as e:
        raise PresetError("%s：预设目录读取失败：%s" % (path, e)) from e
    for file in files:
        data = load_preset(file)
        if data["id"] in out:
            raise PresetError("%s：预设 ID 重复：%s" % (file, data["id"]))
        out[data["id"]] = data
    return out


def parse_team_item(text):
    """解析阵营:ID，只按第一个冒号切分。"""
    team, sep, item = text.partition(":")
    if team not in ("0", "1") or not sep or not item.strip():
        raise ValueError("场景追加项应为 阵营:ID，阵营只能为 0 或 1，ID 不能为空：%s" % text)
    return team, item


def build_scene(preset, plugins=(), handlers=(), known_plugins=None, known_handlers=None):
    """深拷贝预设并追加场景项，返回场景与验证状态警告。"""
    plugins, handlers = list(plugins), list(handlers)
    if preset is None and not plugins and not handlers:
        return None, []
    scene = copy.deepcopy(preset["scene"] if preset is not None else {})
    if plugins or handlers:
        for field, items in (("plugins", plugins), ("handlers", handlers)):
            teams = scene.setdefault(field, {})
            for team in ("0", "1"):
                teams.setdefault(team, [])
            for team, item in items:
                if item not in teams[team]:
                    teams[team].append(item)
    missing = []
    for field, known, label in (("plugins", known_plugins, "插件"),
                                ("handlers", known_handlers, "场景处理器")):
        ids = {item for items in scene.get(field, {}).values() for item in items}
        if known is not None:
            unknown = sorted(ids - set(known))
            if unknown:
                missing.append("不存在的%s ID：%s" % (label, "、".join(unknown)))
    if missing:
        raise PresetError("；".join(missing))
    warnings = []
    if preset is not None and preset["status"] != "实战验证":
        warnings.append("预设 %s（%s）的状态为「%s」，尚未实战验证" % (
            preset["id"], preset["name"], preset["status"]))
    seen = set()
    for items in scene.get("plugins", {}).values():
        for item in items:
            if item in seen:
                continue
            seen.add(item)
            plugin = (known_plugins or {}).get(item)
            if plugin is not None and plugin["status"] == "待验证":
                warnings.append("插件 %s（%s）的状态为「待验证」" % (item, plugin["name"]))
    return scene, warnings
