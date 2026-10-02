"""离线查看战报状态观察轨迹，或比较两份检查输出。"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from aoqi_client.battle_report_export import _serializable
from aoqi_client.battle_timeline import build_timeline, compare_battles


def _load(path, number):
    with open(path, encoding="utf-8-sig") as stream:
        inspection = json.load(stream)
    if not isinstance(inspection, dict):
        raise ValueError("输入应为 battle-inspection.json 检查结果")
    if inspection.get("capture_complete") is False or inspection.get("status") == "incomplete_capture":
        raise ValueError("抓包不完整，不能生成可用于对照的轨迹")
    battles = inspection.get("battles")
    if inspection.get("status") != "found" or not isinstance(battles, list) or not 1 <= number <= len(battles):
        raise ValueError("没有指定序号的战报（序号从 1 开始）")
    return battles[number - 1]


def _state_text(timeline, step):
    state = timeline["steps"][step]
    lines = ["奥奇传说战报状态观察：第 %d 条记录后（0 为初始）" % step,
             "最后报告值可能过期；不是独立模拟结果。"]
    lines.extend("说明：" + text for text in timeline["limitations"])
    for unit in state["units"]:
        lines.append("队 %r / 玩家 %r / 单位 %r：最后报告生命 %r，气势 %r；生命来源 %s" %
                     (unit["team_id"], unit["player_name"], unit["fighter_id"],
                      unit["last_reported_hp"], unit["last_reported_vigour"], unit["hp_path"]))
    lines.append("本条未结算变化：%d；全场未结算变化：%d；诊断：%d" %
                 (len(state["unresolved_changes"]), timeline["unresolved_change_count"], len(timeline["diagnostics"])))
    return "\n".join(lines) + "\n"


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="战报观察轨迹与首次差异（不是独立对战模拟器）")
    parser.add_argument("--inspection", required=True, help="现有 battle-inspection.json")
    parser.add_argument("--battle", type=int, default=1, help="本份检查输出中的战报序号，默认 1")
    parser.add_argument("--step", type=int, help="查看第几条记录后状态，0 为初始，默认末条")
    parser.add_argument("--compare", help="另一份 battle-inspection.json")
    parser.add_argument("--compare-battle", type=int, default=1)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "output" / "battle" / "timeline"))
    args = parser.parse_args(argv)
    try:
        battle = _load(args.inspection, args.battle)
        timeline = build_timeline(battle)
        step = len(timeline["steps"]) - 1 if args.step is None else args.step
        if not 0 <= step < len(timeline["steps"]):
            raise ValueError("记录序号必须在 0–%d 之间" % (len(timeline["steps"]) - 1))
        outputs = {"battle-timeline.json": timeline}
        if args.compare:
            outputs["battle-diff.json"] = compare_battles(battle, _load(args.compare, args.compare_battle))
        # 先验证全部输入并完成序列化，再触碰输出目录。
        contents = {name: json.dumps(_serializable(data), ensure_ascii=False, indent=2, allow_nan=False)
                    for name, data in outputs.items()}
        contents["battle-state.txt"] = _state_text(timeline, step)
        target = Path(args.out).resolve()
        inputs = {Path(args.inspection).resolve()}
        if args.compare:
            inputs.add(Path(args.compare).resolve())
        if any((target / name).resolve() in inputs for name in contents):
            raise ValueError("输出文件不能覆盖输入文件")
        target.mkdir(parents=True, exist_ok=True)
        for name, content in contents.items():
            destination = target / name
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target,
                                                  prefix=".battle-", suffix=".tmp", delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(content)
                os.replace(temporary, destination)
            finally:
                if temporary is not None and temporary.exists():
                    temporary.unlink()
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        print("轨迹生成失败：%s" % error)
        return 1
    print("已导出 %d 条记录的观察轨迹；查看记录 %d：%s" % (len(battle["actions"]), step, target))
    print("未结算变化 %d 条；尚不能预测改变布阵后的结果。" % timeline["unresolved_change_count"])
    if args.compare:
        diff = outputs["battle-diff.json"]
        print("对照：%s；首次差异：%r" % (diff["status"], diff["first_difference"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
