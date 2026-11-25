"""通用对战模拟（骨架）：生成输入、运行、与战报对照。

子命令：
  from-report  从战报检查结果生成战斗输入（可同时保存敌方阵容）
  from-code    从阵型代码 + 背包导出 + 敌方阵容生成战斗输入
  presets      列出可用的场景预设
  run          运行一场模拟
  compare      对照模式：注入战报判定后运行，并找出与战报的第一处差异
  replay       逐步重放：按战报逐条执行并同步，分模块统计一致率（可一次多场）
  coverage     汇总战斗输入的未建模内容，或统计灵初精灵的建模状态

阵型加成（2026-10-26）：`from-report --affix` 没给时取 `--code` 顶层 `a` 作为左阵加成；
右阵加成优先取 `--right-affix`，否则 `--trial` 下取 `--right-code` 顶层 `a`，再否则沿用
对手阵容的 `addpi`。`--right-code` 取不到或不合法时报中文错误、退出码 2。

排位防御之力（2026-10-27）：战报里看不出守阵玩家选了哪条，用 `--defense-buff 阵营:ID`
手动指定（可重复），换成场景处理器并入 `--scene-handler` 同一路径，来源写进
`sources["defense_buff"][阵营]`；格式错误在解析参数时报中文错误、退出码 2。
退出码：0 完成，1 读取、校验或运行失败，2 --right-code 的阵型加成取不到或不合法、--defense-buff 格式错误。
"""
import argparse
import json
import os
import re
from pathlib import Path
import sys
import tempfile

from aoqi_client.extract import ExtractError, extract_skill_execute
from aoqi_client.formation_code import FormationCodeError, decode, game_parse
from aoqi_client.gamemsg import MessageError
from aoqi_client.panel import PanelError
from aoqi_client.pcap import PcapError
from aoqi_client.progconfig import ConfigError
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all, offline_fetch
from aoqi_sim.compare import compare, injected_judgements
from aoqi_sim.effects import PluginError
from aoqi_sim.engine import Engine, SimulationError
from aoqi_sim.era import get_era, list_eras
from aoqi_sim.era_adapter import get_era_adapter
from aoqi_sim.handlers import load_handlers, load_scene_handlers
from aoqi_sim.inputs import (apply_unit_panels, apply_unit_plugins, from_formation, from_report,
                             lineup_from_input, load_lineup, parse_unit_panel, parse_unit_plugin,
                             parse_unit_template, save_lineup)
from aoqi_sim.lingchu_status import lingchu_status, status_text
from aoqi_sim.model import InputError
from aoqi_sim.opponents import opponents_from_messages, opponents_from_pcap
from aoqi_sim.paiwei_buffs import defense_buff_scene
from aoqi_sim.plugins import load_dir
from aoqi_sim.presets import PresetError, build_scene, load_preset, load_presets, parse_team_item
from aoqi_sim.progression_catalog import catalog
from aoqi_sim.progression_catalog import summary as progression_summary
from aoqi_sim.progression_catalog import summary_text as progression_summary_text
from aoqi_sim.replay import replay, replay_text, summarize, summary_text
from aoqi_sim.rules.judge import Judge
from aoqi_sim.sources import KEYS, load_battle, load_sources
from damage_check_main import parse_swap, pcap_pets

HERE = Path(__file__).resolve().parent
ERRORS = (OSError, ValueError, KeyError, TypeError, InputError, PluginError, SimulationError, PanelError,
          ConfigError, FetchError, ResourceError, PcapError, MessageError, FormationCodeError, PresetError)


def _write(target, contents):
    target.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target, prefix=".sim-",
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            os.replace(temporary, target / name)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()


def _dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


def _skill_execute_table(path):
    """可选：读含 SkillExecuteXML 的配置 SWF（如 battleconfig）→ 返回码表；失败时只警告。

    与 `battle_report_main._skill_execute_table` 同口径：读不到就返回 (None, 中文说明)，
    调用方只打印警告，ses 仍保留原码（官方证据见 docs/research/2026-11-01-战斗SWF源码索引.md
    主题⑦：`-1`…`-10` 在 SkillExecuteXML 里全是 type=2「技能受限，不能发出」）。
    """
    if not path:
        return None, None
    try:
        with open(path, "rb") as stream:
            table = extract_skill_execute(stream.read())
    except (OSError, ExtractError, ValueError) as e:
        return None, "技能执行返回码表未读取（%s）：ses 只保留原码" % e
    return table, "SkillExecuteXML：%d 条返回码（%s）" % (len(table), os.path.basename(path))


def _out_file(path):
    """from-report/from-code 的 --out 是 JSON 文件路径：拒绝空值、末尾分隔符与已存在的目录。

    这两个子命令的输出是单个文件（不是目录），先校验再联网取资源，避免跑完才发现写不进去。
    """
    text = str(path)
    if not text.strip() or text.endswith(("/", "\\")) or Path(text).is_dir():
        raise ValueError("--out 应给出 JSON 文件路径，不能是目录或空值：%s" % text)
    return Path(text)


def _names(inp):
    return {u["uid"]: u["name"] for u in inp["units"]}


class AffixCodeError(ValueError):
    """阵型代码里的阵型加成档位取不到或不合法（--right-code，命令退出码 2）。"""


def _affix_from_decoded(decoded):
    """内部解码后的阵型代码顶层 `a` → 0–9 的整数；取不到返回 None（左阵沿用旧行为，不报错）。"""
    if not isinstance(decoded, dict):
        return None
    value = decoded.get("a")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value <= 9 else None


def affix_of_code(code, where="右阵"):
    """游戏格式阵型代码顶层 `a` → 0–9 的整数；取不到或不合法抛 `AffixCodeError`（中文）。"""
    parsed = game_parse(code)
    if not parsed.get("ok"):
        errors = "；".join(parsed.get("errors") or ["阵型代码不合法"])
        raise AffixCodeError("%s阵型代码不合法：%s" % (where, errors))
    obj = parsed.get("object")
    if not isinstance(obj, dict) or "a" not in obj:
        raise AffixCodeError("%s阵型代码里没有阵型加成 a（顶层 a 缺失，取不到加成档位）" % where)
    value = obj.get("a")
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 9:
        raise AffixCodeError("%s阵型代码的阵型加成 a=%r 不是 0–9 的整数" % (where, value))
    return value


def right_affix_of(a, trial, opponent_addpi, has_opponent_affix, warnings):
    """右阵（队 1）阵型加成档位：`--right-affix` > `--right-code`（试用）> 对手 addpi > 0。

    - `--right-affix` 优先于对手 `addpi`；非试用模式用它时追加一条 selection_warning；
    - `--right-code` 只在 `--trial` 下生效（没给 `--right-affix` 时取顶层 `a`），
      取不到或不合法抛 `AffixCodeError`；非试用模式给了一律忽略并记警告；
    - 都不是时沿用对手阵容的 `addpi`（有则记原有警告），没有就 0。
    """
    explicit = getattr(a, "right_affix", None)
    if explicit is not None:
        if isinstance(explicit, bool) or not isinstance(explicit, int) or not 0 <= explicit <= 9:
            raise AffixCodeError("--right-affix 必须是 0–9 的整数（实际是 %r）" % (explicit,))
        if not trial:
            warnings.append("敌方阵型加成取自 --right-affix=%d" % explicit)
        return explicit
    right_code = getattr(a, "right_code", None)
    if right_code is not None:
        if trial:
            return affix_of_code(right_code, "右阵")
        warnings.append("--right-code 只在试用模式（--trial）下生效，已忽略")
    if has_opponent_affix:
        warnings.append("敌方阵型加成取自对手阵容 addpi=%d（编号对应待验证）" % opponent_addpi)
        return opponent_addpi
    return 0


def log_text(result, inp):
    names = _names(inp)
    n = lambda uid: "%s(%s)" % (names.get(uid, uid), uid)
    lines = ["奥奇传说对战模拟（骨架，多数规则待研究）",
             "胜方：%s；原因：%s；大回合：%s" % (result["winner"], result["reason"], result["rounds"]),
             "不支持的机制：%d 处" % len(result["unsupported"])]
    for e in result["log"]:
        if e.get("type") in ("完整回合开始", "完整回合结束", "出手结束"):
            continue
        head = "#%d 大回合%s 本方回合%s %s" % (e["seq"], e["round"], e["turn"], e["type"])
        if e["type"] == "出手":
            lines.append("%s %s 技能 %s（%s，气势 %s）" % (head, n(e["actor"]), e["skill_id"], e["kind"], e["vigour"]))
        elif e["type"] == "伤害":
            lines.append("%s %s → %s %s%s%s，剩余生命 %s %s" % (
                head, n(e["actor"]), n(e["target"]), e["value"], " 暴击" if e["critical"] else "",
                " 格挡" if e["block"] else "", e["hp_after"], "；".join(e["notes"])))
        elif e["type"] == "死亡":
            lines.append("%s %s 被 %s 击倒" % (head, n(e["unit"]), n(e["by"])))
        elif e["type"] == "不支持":
            lines.append("%s %s（%s）" % (head, e["message"], e["source"]))
        elif e["type"] in ("效果", "气势", "阵营资源"):
            lines.append("%s %s" % (head, {k: v for k, v in e.items() if k not in ("seq", "round", "turn", "type")}))
        else:
            lines.append(head)
    for w in result["warnings"]:
        lines.append("警告：%s" % w)
    return "\n".join(lines) + "\n"


def compare_text(report, inp):
    names = _names(inp)
    lines = ["奥奇传说模拟与战报对照（对照模式：已注入战报的暴击/格挡判定）",
             "状态：%s；模拟出手 %d 次，战报出手 %d 次" % (report["status"], report["simulated_actions"],
                                                 report["reported_actions"]),
             "受检字段：%s" % "、".join(report["checked_fields"]),
             "未比较：%s" % "、".join(report["unchecked_fields"])]
    d = report["first_difference"]
    if d:
        lines.append("第一处差异：第 %d 次出手，%s：%s" % (d["action"], d["category"], d["detail"]))
        for label, act in (("模拟", d["simulated"]), ("战报", d["reported"])):
            if act:
                hit = act["hits"][0] if act["hits"] else None
                lines.append("  %s：%s 技能 %s → %s" % (label, names.get(act["actor"], act["actor"]), act["skill_id"],
                                                    "%s %s" % (names.get(hit["target"], hit["target"]), hit["value"]) if hit else "无伤害"))
    else:
        lines.append("受检字段全部一致（不代表规则已验证）")
    if report["first_unsupported"]:
        lines.append("第一个未实现的机制：%s" % report["first_unsupported"]["message"])
    return "\n".join(lines) + "\n"


def _fetch_sources(a):
    """读官方资源：默认走 fetch_all（会联网取 start.xml）；--offline-cache 时只读本地缓存。

    `--start` 只在离线模式下生效：缓存里有多份 start.xml 且内容不同时，用它显式指定要用的那份。
    """
    if getattr(a, "offline_cache", False):
        return offline_fetch(a.cache, keys=KEYS, start=getattr(a, "start", None))
    return fetch_all(Downloader(a.cache), keys=KEYS)


def cmd_from_report(a, downloader):
    target = _out_file(a.out)
    decoded_code = None
    if getattr(a, "code", None) is not None:
        decoded_code = decode(a.code)
    plugins = load_dir(a.plugins)
    scene, scene_warnings = _scene_options(a, plugins)
    scene = dict(scene or {})
    battle = load_battle(a.inspection, a.battle)
    trial = bool(getattr(a, "trial", False))
    roster_path = a.roster or str(HERE / "output" / "roster.json")
    roster = (_read_json(roster_path) if not trial and os.path.exists(roster_path) else {"pets": []})
    raws = {} if trial else {int(p["instance_id"]): p.get("raw") or {} for p in roster.get("pets") or []}
    selection_warnings = []
    opponent_candidates = {}
    if not trial and a.pcap:
        for iid, rec in pcap_pets(a.pcap).items():
            raws.setdefault(iid, rec)
        opponent_candidates = opponents_from_pcap(a.pcap)
    if not trial and a.opponent_json:
        opponent_message = _read_json(a.opponent_json)
        opponent_candidates = opponents_from_messages([opponent_message])
        if not opponent_candidates:
            raise ValueError("对手阵容 JSON 不含有效的对手阵容消息（16_24_F/16_6_11）")
    opponent = (_select_report_opponent(battle, opponent_candidates, selection_warnings)
                if not trial and (a.pcap or a.opponent_json) else None)
    if trial and (a.roster or a.pcap or a.opponent_json or a.formation or a.enemy_panels or a.swap):
        selection_warnings.append("试用模式忽略背包/对手/布阵面板来源")
    opponent_addpi = (opponent or {}).get("cf", {}).get("addpi")
    has_opponent_affix = type(opponent_addpi) is int and 0 <= opponent_addpi <= 9
    # 左阵：--affix 优先；没给时取 --code 顶层的 a（试用重放工具不再需要手工抄档位）
    left_affix = getattr(a, "affix", None)
    if left_affix is None:
        left_affix = _affix_from_decoded(decoded_code)
    try:
        right_affix = right_affix_of(a, trial, opponent_addpi, has_opponent_affix,
                                     selection_warnings)
    except AffixCodeError as exc:
        print("失败：%s" % exc)
        return 2
    scene["formation_affix"] = {"0": left_affix, "1": right_affix}
    fetched = _fetch_sources(a)
    src = load_sources(fetched.files, provenance=getattr(fetched, "provenance", None))
    defense_buff_records, defense_buff_warnings = _apply_defense_buffs(a, scene, src)
    selection_warnings += defense_buff_warnings
    overrides = _read_json(a.enemy_panels) if not trial and a.enemy_panels else None
    unit_templates = {}
    for spec in getattr(a, "unit_template", None) or []:
        if spec["uid"] in unit_templates:
            raise ValueError("--unit-template 重复指定单位 %s" % spec["uid"])
        unit_templates[spec["uid"]] = spec["template"]
    if unit_templates and not trial:
        selection_warnings.append("--unit-template 只在试用模式（--trial）下生效，已忽略")
        unit_templates = {}
    inp, warnings = from_report(src, battle, raws, [] if trial else a.swap or [],
                                None if trial else a.formation, overrides,
                                scene=scene, own_element_skills=a.element_skill or (), opponent=opponent,
                                trial=trial, formation_code=getattr(a, "code", None),
                                unit_templates=unit_templates,
                                **_assembly(a, plugins))
    _record_defense_buffs(inp, defense_buff_records)
    if unit_templates:
        present = {unit["uid"] for unit in inp.get("units") or []}
        for uid in sorted(set(unit_templates) - present):
            warnings.append("--unit-template 指定的单位 %s 不在本场战报里" % uid)
    if a.unit_plugin:
        apply_unit_plugins(inp, a.unit_plugin, plugins)
    unit_panel_notices = []
    unit_panel_specs = getattr(a, "unit_panel", None) or []
    if unit_panel_specs:
        if trial:
            units = {unit["uid"]: unit for unit in inp.get("units") or []}
            noticed_uids = set()
            for spec in unit_panel_specs:
                unit = units.get(spec["uid"])
                if unit is None or unit.get("panel") is not None or spec["uid"] in noticed_uids:
                    continue
                fighter_id = unit.get("fighter_id")
                missing_template = any(
                    warning.startswith("试用单位 %s（" % fighter_id)
                    and warning.endswith("没有养成模板 5") for warning in warnings
                )
                if missing_template:
                    unit_panel_notices.append("单位 %s 的面板由 --unit-panel 提供" % spec["uid"])
                    noticed_uids.add(spec["uid"])
        apply_unit_panels(inp, unit_panel_specs)
    _write(target.resolve().parent, {target.name: _dump(inp)})
    if a.save_enemy:
        save_lineup(a.save_enemy, lineup_from_input(inp))
    for w in scene_warnings + selection_warnings + warnings:
        print("警告：%s" % w)
    for notice in unit_panel_notices:
        print(notice)
    print("已生成战斗输入：%s" % a.out)
    return 0


def _report_enemy_uid(battle):
    """从战报保留的 or.team 中读取队伍 1 的玩家 UID。"""
    raw = battle.get("raw") if isinstance(battle, dict) else None
    original = raw.get("or") if isinstance(raw, dict) else None
    teams = original.get("team") if isinstance(original, dict) else None
    for team in teams or []:
        if not isinstance(team, dict):
            continue
        try:
            team_id = int(team.get("id"))
        except (TypeError, ValueError):
            continue
        if team_id != 1:
            continue
        for player in team.get("players") or []:
            if not isinstance(player, dict) or isinstance(player.get("id"), bool):
                continue
            try:
                return int(player.get("id"))
            except (TypeError, ValueError):
                continue
    return None


def _select_report_opponent(battle, candidates, warnings):
    """按战报敌方玩家 UID 选择对手阵容；缺 UID 时只接受唯一候选。"""
    uid = _report_enemy_uid(battle)
    if uid is not None:
        opponent = candidates.get(uid)
        if opponent is None:
            warnings.append("抓包中没有该场对手的阵容（16_24_F/16_6_11）")
        return opponent
    if len(candidates) == 1:
        warnings.append("战报中无法读取敌方玩家 id，抓包中只有一个对手，已使用该阵容")
        return next(iter(candidates.values()))
    if candidates:
        warnings.append("战报中无法读取敌方玩家 id，抓包中有多个对手，无法确定本场对手")
    else:
        warnings.append("抓包中没有该场对手的阵容（16_24_F/16_6_11）")
    return None


def _scene_options(a, plugins):
    """在联网前解析预设并校验全部场景引用。"""
    preset = None
    if a.preset:
        if a.preset.endswith(".json"):
            preset = load_preset(a.preset)
        else:
            presets = load_presets(a.presets)
            if a.preset not in presets:
                raise PresetError("找不到预设 ID：%s；可用预设 ID：%s" % (
                    a.preset, "、".join(sorted(presets)) or "无"))
            preset = presets[a.preset]
    return build_scene(preset, [parse_team_item(x) for x in a.scene_plugin or []],
                       [parse_team_item(x) for x in a.scene_handler or []],
                       known_plugins=plugins, known_handlers=set(load_scene_handlers()))


def parse_defense_buff(text):
    """`--defense-buff` 的「阵营:id」→ (阵营字符串, 防御之力 id 整数)。

    格式不对抛 argparse 专用的中文错误（命令行退出码 2，与现有 `--right-code` 的取法不同：这个在解析参数时就报）。
    """
    team, sep, item = str(text).partition(":")
    item = item.strip()
    if team not in ("0", "1") or not sep or not item:
        raise argparse.ArgumentTypeError("--defense-buff 应为 阵营:ID，阵营只能为 0 或 1，ID 不能为空：%s" % text)
    try:
        buff_id = int(item)
    except ValueError:
        raise argparse.ArgumentTypeError("--defense-buff 的防御之力 ID 应为整数：%s" % text) from None
    if buff_id < 1:
        raise argparse.ArgumentTypeError("--defense-buff 的防御之力 ID 应为正整数：%s" % text)
    return team, buff_id


def _apply_defense_buffs(a, scene, src):
    """`--defense-buff` 逐条换成场景处理器（与 `--scene-handler` 同一路径）→ (来源记录, 警告)。

    来源记录按阵营写进输入的 `sources["defense_buff"][阵营]`；不在本赛季表里的 id 照样接受，只警告。
    同一阵营给了多条时只采用第一条——守阵只能选一条防御之力，多给的记一条警告。
    """
    records, warnings = {}, []
    for team, buff_id in getattr(a, "defense_buff", None) or []:
        if team in records:
            warnings.append("--defense-buff 同一阵营给了多条，只采用第一条（阵营 %s）" % team)
            continue
        handlers, record, notes = defense_buff_scene(buff_id, int(team), (src or {}).get("qc_buffs"))
        known = set(load_scene_handlers())
        unknown = [handler for handler in handlers if handler not in known]
        if unknown:
            raise ValueError("防御之力 %s 的场景处理器没有注册：%s" % (buff_id, "、".join(unknown)))
        target = scene.setdefault("handlers", {}).setdefault(team, [])
        for handler in handlers:
            if handler not in target:
                target.append(handler)
        records[team] = record
        warnings += notes
    return records, warnings


def _record_defense_buffs(inp, records):
    """把 `--defense-buff` 的来源记录写进输入：`sources["defense_buff"][阵营]`（不写 sources.unmodeled）。"""
    if not records:
        return
    inp.setdefault("sources", {})["defense_buff"] = records


def cmd_presets(a):
    """逐行列出预设及验证状态。"""
    for preset in load_presets(a.presets).values():
        print("%s｜%s｜%s｜%s" % tuple(preset[k] for k in ("id", "name", "kind", "status")))
    return 0


def era_summary(era_id):
    """一个时代包的展示摘要：子系统、伤害管线与输入适配器。

    只读 EraPack 的公开字段，不加载任何官方资源，也不触发时代包注册（list_eras 内含内置 lingchu）。
    """
    pack = get_era(era_id)
    adapter = get_era_adapter(era_id)
    pipeline = getattr(pack, "damage_pipeline", None)
    stages = tuple(getattr(pipeline, "stages", ()) or ())
    return {
        "id": pack.id,
        "name": pack.name,
        "description": getattr(pack, "description", "") or "",
        "subsystems": [getattr(sub, "name", type(sub).__name__) for sub in (pack.subsystems or ())],
        "damage_pipeline": None if pipeline is None else {
            "name": getattr(pipeline, "name", type(pipeline).__name__),
            "stage_count": len(stages),
            "stages": [getattr(stage, "name", "?") for stage in stages],
        },
        "adapter": {
            "class": type(adapter).__name__,
            "schema_version": getattr(adapter, "schema_version", None),
            "id": getattr(adapter, "era_id", None),
            "mounted": getattr(pack, "adapter", None) is not None,
        },
    }


def cmd_eras(a):
    """列出已注册时代包：id、name、子系统、伤害管线与适配器概要（--json 便于脚本化与测试）。"""
    rows = [era_summary(era_id) for era_id in list_eras()]
    if getattr(a, "json", False):
        print(_dump(rows))
        return 0
    lines = ["时代包：%d 个" % len(rows)]
    for row in rows:
        lines.append("%s｜%s" % (row["id"], row["name"]))
        lines.append("  子系统：%s" % ("、".join(row["subsystems"]) or "无"))
        pipeline = row["damage_pipeline"]
        if pipeline is None:
            lines.append("  伤害管线：默认 hit_damage（逐乘区减法，未挂自定义管线）")
        else:
            lines.append("  伤害管线：%s（%d 阶段：%s）" % (
                pipeline["name"], pipeline["stage_count"], "、".join(pipeline["stages"]) or "无"))
        adapter = row["adapter"]
        lines.append("  适配器：%s（schema_version %s，%s）" % (
            adapter["class"], adapter["schema_version"], "已挂载" if adapter["mounted"] else "缺省回退"))
        if row["description"]:
            lines.append("  说明：%s" % row["description"])
    print("\n".join(lines))
    return 0


def _assembly(a, plugins=None):
    """自动装配用的插件 ID（词条 + 养成）、处理器 raceId，以及养成插件解析需要的插件目录。"""
    if plugins is None:
        plugins = load_dir(a.plugins)
    return {"entry_ids": {k for k in plugins if k.startswith(("词条:", "星神:", "星灵:", "元魂:"))},
            "handler_races": set(load_handlers()), "plugins": plugins}


def _lingchu_assembly(a):
    """`lingchu_status` 只接受词条 ID 与处理器 raceId，不读养成插件。"""
    out = _assembly(a)
    return {"entry_ids": out["entry_ids"], "handler_races": out["handler_races"]}


def cmd_from_code(a, downloader):
    target = _out_file(a.out)
    plugins = load_dir(a.plugins)
    scene, scene_warnings = _scene_options(a, plugins)
    scene = dict(scene or {})
    scene["formation_affix"] = {"0": a.affix, "1": 0}
    roster = _read_json(a.roster)
    lineup = load_lineup(a.enemy)
    choice = {}
    for item in a.pick or []:
        base, iid = item.split("=")
        choice[int(base)] = int(iid)
    fetched = _fetch_sources(a)
    src = load_sources(fetched.files, provenance=getattr(fetched, "provenance", None))
    defense_buff_records, defense_buff_warnings = _apply_defense_buffs(a, scene, src)
    scene_warnings += defense_buff_warnings
    inp, warnings = from_formation(src, a.code, roster, lineup, choice, scene=scene, **_assembly(a, plugins))
    _record_defense_buffs(inp, defense_buff_records)
    _write(target.resolve().parent, {target.name: _dump(inp)})
    for w in scene_warnings + warnings:
        print("警告：%s" % w)
    print("已生成战斗输入：%s" % a.out)
    return 0


def cmd_run(a):
    inp = _read_json(a.input)
    if a.seed is not None:
        inp.setdefault("scene", {})["seed"] = a.seed
    engine = Engine(inp, load_dir(a.plugins))
    result = engine.run()
    # 无破坏地透出时代包 ID（Track C）：既有字段名与类型全部不变，只多一个 "era"
    result["era"] = engine.era_id
    files = {"sim-result.json": _dump(result), "sim-log.txt": log_text(result, inp)}
    if getattr(a, "records", False):
        from aoqi_sim.sim_records import build_records, records_text
        built = build_records(inp, result)
        files["records.json"] = _dump(built)
        names = {u["uid"]: u.get("name") for u in inp.get("units", [])}
        skill_names = {}
        for u in inp.get("units", []):
            for sk in (u.get("skills") or {}).values():
                if isinstance(sk, dict) and sk.get("id") and sk.get("name"):
                    skill_names[sk["id"]] = sk["name"]
        files["records.txt"] = records_text(built, names, skill_names=skill_names)
    _write(Path(a.out), files)
    print("模拟完成：胜方 %s（%s），不支持的机制 %d 处，时代 %s，结果在 %s" % (
        result["winner"], result["reason"], len(result["unsupported"]), result["era"], a.out))
    return 0


def cmd_compare(a):
    inp = _read_json(a.input)
    battle = load_battle(a.inspection, a.battle)
    result = Engine(inp, load_dir(a.plugins), judge=Judge(injected=injected_judgements(battle))).run()
    report = compare(result, battle)
    _write(Path(a.out), {"sim-result.json": _dump(result), "sim-compare.json": _dump(report),
                         "sim-compare.txt": compare_text(report, inp)})
    d = report["first_difference"]
    print("对照完成：%s%s，结果在 %s" % (report["status"],
                                     "；第一处差异在第 %d 次出手（%s）" % (d["action"], d["category"]) if d else "", a.out))
    return 0


def cmd_replay(a):
    inputs, inspections = a.input or [], a.inspection or []
    if not inputs or len(inputs) != len(inspections):
        raise ValueError("--input 与 --inspection 必须成对给出（现在 %d 个对 %d 个）" % (len(inputs), len(inspections)))
    battles = a.battle or [1]
    if len(battles) == 1:
        battles = battles * len(inspections)
    elif len(battles) != len(inspections):
        raise ValueError("--battle 必须给 1 个或与 --inspection 个数相同（现在 %d 个对 %d 个）" % (
            len(battles), len(inspections)))
    pairs = [(_read_json(i), load_battle(s, b), i, s) for i, s, b in zip(inputs, inspections, battles)]
    plugins = load_dir(a.plugins)
    # 可选：SkillExecuteXML 小表（把 ses 翻成官方返回码说明）；不传时诊断里只有原码
    execute_table, execute_note = _skill_execute_table(getattr(a, "skill_execute", None))
    if execute_note and execute_table is None:
        print("警告：%s" % execute_note)
    out, results, merged_samples = Path(a.out), [], []
    for n, (inp, battle, ipath, spath) in enumerate(pairs, 1):
        r = replay(inp, battle, plugins, skill_execute=execute_table)
        r["input"], r["inspection"] = ipath, spath
        name = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(battle.get("battle_id") or "battle"))
        target = out if len(pairs) == 1 else out / ("%d-%s" % (n, name))
        _write(target, {"replay.json": _dump(r), "replay.txt": replay_text(r)})
        for sample in r["damage_samples"]:
            item = dict(sample)
            if len(pairs) > 1:
                item["replay_dir"] = target.name
            merged_samples.append(item)
        results.append(r)
    lines = [json.dumps(item, ensure_ascii=False, default=str) for item in merged_samples]
    _write(out, {"damage-samples.jsonl": "".join(line + "\n" for line in lines)})
    if len(results) > 1:
        s = summarize(results)
        _write(out, {"replay-summary.json": _dump(s), "replay-summary.txt": summary_text(s)})
    print("重放完成：%d 场，结果在 %s" % (len(results), a.out))
    return 0


def _groups_of_dictionary(dictionary):
    """图鉴字典 → 实战 raceId → 本体 groupRaceId（忽略空值与零）。"""
    groups = {}
    for race, pet in dictionary.items():
        group = int(pet.get("groupRaceId") or 0)
        if group:
            groups[int(race)] = group
    return groups


def _coverage_sources(cache, offline_cache=False, start=None):
    """coverage --lingchu 的附加资源：官方资源只读一次。

    同一份 `fetch_all + load_sources` 结果同时给出三个用途（第 4 批 G5-2）：
    `group_of`（图鉴 groupRaceId 归一）、`almighty`（龙尊专属技能单独一栏，第 2 批 F2）、
    `sources`（一并装配通灵形态技能的普攻/超杀子句，第 2 批 A）。
    offline_cache=True 时只读本地缓存（离线回归，不联网取 start.xml）；start 只在离线模式下生效。
    """
    if offline_cache:
        fetched = offline_fetch(cache, keys=KEYS, start=start)
    else:
        fetched = fetch_all(Downloader(cache), keys=KEYS)
    src = load_sources(fetched.files)
    return {"group_of": _groups_of_dictionary(src["dictionary"]), "almighty": src.get("almighty"),
            "sources": src}


def _group_of(cache):
    """官方图鉴的实战 raceId → 本体 groupRaceId，忽略空值与零（保留给单独调用的测试）。"""
    return _coverage_sources(cache)["group_of"]


def cmd_coverage(a):
    """汇总战斗输入的未建模内容、灵初精灵的建模状态，或全部养成条目的分类清单。"""
    picked = [bool(a.input), bool(a.lingchu), bool(a.progression)]
    if sum(picked) != 1:
        raise ValueError("--input、--lingchu 与 --progression 必须三选一")
    if a.progression:
        plugins = load_dir(a.plugins)
        if getattr(a, "offline_cache", False):
            fetched = offline_fetch(a.cache, keys=KEYS, start=getattr(a, "start", None))
        else:
            fetched = fetch_all(Downloader(a.cache), keys=KEYS)
        cfg = load_sources(fetched.files)["cfg"]
        items = catalog(cfg, plugins)
        report = {"total": len(items), "items": items, "summary": progression_summary(items)}
        text = progression_summary_text(items)
        _write(Path(a.out), {"progression-status.json": _dump(report), "progression-status.txt": text})
        print("养成条目清单：%d 条；已写入 %s" % (len(items), a.out))
        for line in text.splitlines()[1:]:
            print(line if not line.startswith("未建模") else line[:400] + ("…" if len(line) > 400 else ""))
        return 0
    if a.lingchu:
        lingchu = _read_json(a.lingchu)
        # 官方资源只读一次：图鉴归一、龙尊专属技能栏与通灵形态技能装配共用同一份结果
        # 兼容旧测试的 1 参数 monkeypatch：离线参数只在真正启用时才传
        extra = (_coverage_sources(a.cache, offline_cache=True, start=getattr(a, "start", None))
                 if getattr(a, "offline_cache", False) else _coverage_sources(a.cache))
        report = lingchu_status(lingchu, group_of=extra["group_of"],
                                almighty=extra.get("almighty"), sources=extra.get("sources"),
                                **_lingchu_assembly(a))
        text = status_text(report)
        _write(Path(a.out), {"lingchu-status.json": _dump(report), "lingchu-status.txt": text})
        print("灵初建模状态：%s；已写入 %s" % (text.splitlines()[0], a.out))
        return 0
    merged = {}
    handler_audit = {}
    formation_code_unmodeled = []
    hero_skill_unmodeled = {}
    for path in a.input:
        inp = _read_json(path)
        for item in ((inp.get("sources") or {}).get("unmodeled") or {}).values():
            if item.get("kind") == "formation_code":
                formation_code_unmodeled.extend(item.get("items") or [])
                continue
            if item.get("kind") == "英雄技技能效果":
                # 英雄技技能效果未建模项（第 3 批 H1-2.3）：按技能号去重，不按单位归并
                hero_skill_unmodeled.setdefault(item["skill_id"], {
                    "skill_id": item["skill_id"], "name": item.get("name"),
                    "text": item.get("text"), "reason": item.get("reason")})
                continue
            handler_race = item.get("handler_race_id")
            if handler_race is not None:
                # 处理器覆盖审计（只列出，不计入未建模 raceId）：按实战 race 与处理器 race 合并，子句按原文去重
                audit_key = (int(item["race_id"]), int(handler_race))
                row = handler_audit.setdefault(audit_key, {
                    "race_id": int(item["race_id"]), "name": item["name"],
                    "handler_race_id": int(handler_race), "units": 0,
                    "covered": [], "clauses": [],
                })
                row["units"] += 1
                for field, source_field in (("covered", "handler_covered"),
                                            ("clauses", "handler_unaudited")):
                    values = item.get(source_field) or []
                    if not isinstance(values, list):
                        continue
                    for clause in values:
                        if clause not in row[field]:
                            row[field].append(clause)
            key = str(item["race_id"])
            m = merged.setdefault(key, {"name": item["name"], "units": 0, "clauses": [], "entries": []})
            m["units"] += 1
            for field in ("clauses", "entries"):
                for x in item[field]:
                    if x not in m[field]:
                        m[field].append(x)
    lines = []
    for key, m in sorted(merged.items(), key=lambda kv: int(kv[0])):
        lines.append("race%s %s（%d 个单位）" % (key, m["name"], m["units"]))
        lines += ["  子句：" + x for x in m["clauses"]] + ["  词条：" + x for x in m["entries"]]
    report = dict(merged)
    if formation_code_unmodeled:
        report["formation_code"] = {"items": formation_code_unmodeled}
        lines.append("阵型代码未建模")
        lines += ["  " + item["text"] for item in formation_code_unmodeled]
    if hero_skill_unmodeled:
        items = [hero_skill_unmodeled[key] for key in sorted(hero_skill_unmodeled)]
        report["hero_skill"] = {"items": items}
        lines.append("英雄技技能效果未建模")
        lines += ["  英雄技 %d「%s」：%s（%s）"
                  % (item["skill_id"], item.get("name") or "", item.get("reason") or "", item.get("text") or "")
                  for item in items]
    if handler_audit:
        rows = [handler_audit[key] for key in sorted(handler_audit)]
        report["handler_unaudited"] = rows
        lines.append("")
        lines.append("处理器覆盖审计（只列出，不计入未建模 raceId）")
        for row in rows:
            lines.append("race%d %s（处理器 race%d，%d 个单位）：已覆盖 %d 句，未审计 %d 句" % (
                row["race_id"], row["name"], row["handler_race_id"], row["units"],
                len(row["covered"]), len(row["clauses"])))
            lines += ["  已覆盖：" + clause for clause in row["covered"]]
            lines += ["  未审计：" + clause for clause in row["clauses"]]
    _write(Path(a.out), {"coverage.json": _dump(report), "coverage.txt": "\n".join(lines) + "\n"})
    print("未建模清单：%d 个 raceId，已写入 %s" % (len(merged), a.out))
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="通用对战模拟（骨架）")
    sub = p.add_subparsers(dest="command")
    r = sub.add_parser("from-report", help="从战报生成战斗输入")
    r.add_argument("--inspection", required=True)
    r.add_argument("--battle", type=int, default=1)
    r.add_argument("--roster", help="背包导出 JSON（默认读取 output/roster.json；试用模式忽略）")
    r.add_argument("--pcap", help="同场战斗抓包，补齐背包缺少的精灵")
    r.add_argument("--opponent-json", help="单条对手阵容消息（16_24_F/16_6_11） JSON（优先于 --pcap 阵容）")
    r.add_argument("--formation", help="敌方关卡阵型 ID（有布阵模板时可得到敌方面板）")
    r.add_argument("--enemy-panels", help="手填的敌方面板 JSON：{\"单位ID\": 面板}")
    r.add_argument("--swap", action="append", type=parse_swap, help="替换星神后重算面板：实例ID:原片段=新片段")
    r.add_argument("--save-enemy", help="同时把敌方阵容保存到该文件")
    r.add_argument("--affix", type=int, choices=range(10),
                   help="我方阵型加成编号（0–9）；没给时取 --code 顶层的 a")
    r.add_argument("--element-skill", type=int, action="append", help="我方元能技技能号（战报不记录，可重复）")
    r.add_argument("--code", help="阵型代码（读取我方元素技目标、英雄技、通灵技与阵型加成 a）")
    r.add_argument("--right-affix", type=int, choices=range(10),
                   help="右阵（对手，队 1）的阵型加成编号（0–9），优先于对手阵容 addpi；"
                        "非试用模式使用时追加一条警告")
    r.add_argument("--right-code",
                   help="右阵阵型代码（只在 --trial 下生效）：没给 --right-affix 时取顶层 a 作为右阵加成")
    r.add_argument("--trial", action="store_true",
                   help="精灵试用战报：双方都按养成模板装配面板（默认逐只自动识别，识别不到用模板 5），忽略背包与对手记录")
    r.add_argument("--unit-plugin", action="append", type=parse_unit_plugin,
                   help="给单位加/去插件（试用界面手动改的星神、星轮）：阵营:单位ID=插件ID，去掉写 =-插件ID，可重复")
    r.add_argument("--unit-panel", action="append", type=parse_unit_panel,
                   help="按单位覆盖面板（精灵试用白板精英等）：阵营:单位ID=字段=数值,…，可重复")
    r.add_argument("--unit-template", action="append", type=parse_unit_template,
                   help="强制指定试用单位的养成模板（优先于自动识别）：阵营:单位ID=模板号（2/3/5），可重复")
    r.add_argument("--out", required=True, help="输出的战斗输入 JSON")
    r.add_argument("--cache", default=str(HERE / "cache"))
    r.add_argument("--offline-cache", action="store_true",
                   help="只读本地缓存读官方资源（不联网取 start.xml）；离线回归用")
    r.add_argument("--start",
                   help="离线模式显式指定 start.xml（缓存里有多份且内容不同时才需要）")
    r.add_argument("--plugins", default=str(HERE / "plugins"), help="插件目录（自动装配词条库）")
    c = sub.add_parser("from-code", help="从阵型代码 + 背包 + 敌方阵容生成战斗输入")
    c.add_argument("--code", required=True)
    c.add_argument("--enemy", required=True, help="敌方阵容 JSON（from-report --save-enemy 生成）")
    c.add_argument("--roster", default=str(HERE / "output" / "roster.json"))
    c.add_argument("--pick", action="append", help="指定实例：本体raceId=实例ID")
    c.add_argument("--affix", type=int, choices=range(10), help="我方阵型加成编号（0–9）")
    c.add_argument("--out", required=True)
    c.add_argument("--cache", default=str(HERE / "cache"))
    c.add_argument("--offline-cache", action="store_true",
                   help="只读本地缓存读官方资源（不联网取 start.xml）；离线回归用")
    c.add_argument("--start",
                   help="离线模式显式指定 start.xml（缓存里有多份且内容不同时才需要）")
    c.add_argument("--plugins", default=str(HERE / "plugins"), help="插件目录（自动装配词条库）")
    for parser in (r, c):
        parser.add_argument("--preset", help="预设 ID 或以 .json 结尾的预设文件路径")
        parser.add_argument("--scene-plugin", action="append", help="追加场景插件：阵营:插件ID，可重复")
        parser.add_argument("--scene-handler", action="append", help="追加场景处理器：阵营:scene:名称，可重复")
        parser.add_argument("--defense-buff", action="append", type=parse_defense_buff, metavar="阵营:ID",
                            help="排位守阵的防御之力（战报里看不出，手动指定）：阵营:ID，例如 1:25，可重复")
        parser.add_argument("--presets", default=str(HERE / "presets"), help="场景预设目录")
    ps = sub.add_parser("presets", help="列出可用的场景预设")
    ps.add_argument("--presets", default=str(HERE / "presets"), help="场景预设目录")
    er = sub.add_parser("eras", help="列出已注册的时代包（子系统/伤害管线/输入适配器概要）")
    er.add_argument("--json", action="store_true", help="以 JSON 输出（便于脚本化与测试）")
    for name, helptext in (("run", "运行一场模拟"), ("compare", "与战报对照")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--input", required=True)
        s.add_argument("--plugins", default=str(HERE / "plugins"))
        s.add_argument("--out", required=True)
        if name == "run":
            s.add_argument("--seed", type=int)
            s.add_argument("--records", action="store_true", help="额外写出战斗记录 records.json 与 records.txt")
        else:
            s.add_argument("--inspection", required=True)
            s.add_argument("--battle", type=int, default=1)
    rp = sub.add_parser("replay", help="逐步重放：按战报逐条执行并分模块统计一致率")
    rp.add_argument("--input", action="append", help="战斗输入 JSON，可重复，与 --inspection 按顺序配对")
    rp.add_argument("--inspection", action="append", help="战报检查结果 JSON，可重复")
    rp.add_argument("--battle", type=int, action="append",
                    help="战报序号（从 1 开始），可重复，与 --inspection 按顺序配对；只给一个时用于全部")
    rp.add_argument("--plugins", default=str(HERE / "plugins"))
    rp.add_argument("--skill-execute",
                    help="含 SkillExecuteXML 的配置 SWF（如 cache 里的 battleconfig），"
                         "用于把协议诊断里的 ses 翻成官方返回码说明；不传时只保留原码")
    rp.add_argument("--out", required=True, help="输出目录")
    cv = sub.add_parser("coverage", help="汇总战斗输入的未建模内容、灵初精灵的建模状态或养成条目清单")
    cv.add_argument("--input", action="append", help="战斗输入 JSON，可重复，与 --lingchu、--progression 三选一")
    cv.add_argument("--lingchu", help="灵初表 JSON，与 --input、--progression 三选一")
    cv.add_argument("--progression", action="store_true",
                    help="输出全部星神/星灵/元魂条目的分类清单（读资源配置），与前两项三选一")
    cv.add_argument("--plugins", default=str(HERE / "plugins"), help="插件目录（自动装配词条库）")
    cv.add_argument("--cache", default=str(HERE / "cache"))
    cv.add_argument("--offline-cache", action="store_true",
                    help="只读本地缓存读官方资源（不联网取 start.xml）；离线回归用")
    cv.add_argument("--start",
                    help="离线模式显式指定 start.xml（缓存里有多份且内容不同时才需要）")
    cv.add_argument("--out", required=True, help="输出目录")
    a = p.parse_args(argv)
    if a.command is None:
        p.print_help()
        return 1
    try:
        if a.command == "presets":
            return cmd_presets(a)
        if a.command == "eras":
            return cmd_eras(a)
        if a.command == "from-report":
            return cmd_from_report(a, Downloader(a.cache))
        if a.command == "from-code":
            return cmd_from_code(a, Downloader(a.cache))
        if a.command == "run":
            return cmd_run(a)
        if a.command == "replay":
            return cmd_replay(a)
        if a.command == "coverage":
            return cmd_coverage(a)
        return cmd_compare(a)
    except ERRORS as e:
        print("失败：%s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
