# -*- coding: utf-8 -*-
"""白板面板补齐：面板合并、WHITEBOARD_PANELS 取值与探测工具的防御选定规则。

全部用合成数据（tmp_path 下的临时文件与内存里的字典），不读真实 output/。
"""
import json
import os
import sys

import pytest

from tools import regen_trial_inputs, trial_regress_cases, whiteboard_panel_probe

WHITEBOARD_UID = "1:10001"
PANEL = {"超物攻": 100000, "超魔攻": 100000, "超物防": 3000000, "超魔防": 3000000,
         "生命": 1000005446}
FIELDS = ("超物攻", "超魔攻", "超物防", "超魔防", "生命")


def rows(*items):
    """候选结果列表：每项 (防御, 逐点, 含区间, 可比较)。"""
    return [{"defense": d, "exact": e, "fit": f, "checked": c} for d, e, f, c in items]


# ------------------------------------------------------- 合并连同 unit_panels

def test_合并白板面板_旧输入有同uid的部分字段():
    old = [{"uid": WHITEBOARD_UID, "panel": {"超物防": 3000000, "超魔防": 3000000, "强化之力": 440}}]
    merged = regen_trial_inputs.merge_unit_panels(old, WHITEBOARD_UID, PANEL)
    assert merged == [{"uid": WHITEBOARD_UID,
                       "panel": dict(PANEL, 强化之力=440)}]
    assert old == [{"uid": WHITEBOARD_UID,
                    "panel": {"超物防": 3000000, "超魔防": 3000000, "强化之力": 440}}], "改动了入参"


def test_合并白板面板_旧输入有其他uid():
    old = [{"uid": "0:3282", "panel": {"强化之力": 440}},
           {"uid": "0:3279", "panel": {"强化之力": 440}}]
    merged = regen_trial_inputs.merge_unit_panels(old, WHITEBOARD_UID, PANEL)
    assert merged[:2] == old, "其他 uid 的面板被改动"
    assert merged[2] == {"uid": WHITEBOARD_UID, "panel": PANEL}


def test_合并白板面板_旧输入没有unit_panels():
    assert regen_trial_inputs.merge_unit_panels(None, WHITEBOARD_UID, PANEL) == [
        {"uid": WHITEBOARD_UID, "panel": PANEL}]
    assert regen_trial_inputs.merge_unit_panels([], WHITEBOARD_UID, PANEL) == [
        {"uid": WHITEBOARD_UID, "panel": PANEL}]


def test_面板参数_同一uid只出现一条():
    old = {"sources": {"unit_panels": [{"uid": "0:3282", "panel": {"强化之力": 440}},
                                       {"uid": WHITEBOARD_UID, "panel": {"超物防": 3000000}}]}}
    args = regen_trial_inputs._panel_args(old, PANEL)
    assert args[0::2] == ["--unit-panel", "--unit-panel"]
    assert args[1] == "0:3282=强化之力=440"
    spec = args[3]
    assert spec.startswith(WHITEBOARD_UID + "=")
    assert spec.count("超物防=3000000") == 1, "同一字段出现两条互相覆盖的记录"
    for field, value in PANEL.items():
        if field == "超物防":
            continue
        assert "%s=%s" % (field, value) in spec


def test_面板参数_没有白板面板的场次保持旧写法():
    old = {"sources": {"unit_panels": [{"uid": "0:3282", "panel": {"强化之力": 440}}]}}
    assert regen_trial_inputs._panel_args(old, None) == ["--unit-panel", "0:3282=强化之力=440"]


def test_面板参数_白板在阵营0时按该场uid合并():
    """f21-f4-b 这类白板在阵营 0 的场次：uid 是 0:10001，不能按默认 1:10001 合并。"""
    old = {"sources": {"unit_panels": [{"uid": "0:3282", "panel": {"强化之力": 440}}]}}
    args = regen_trial_inputs._panel_args(old, PANEL, whiteboard_uid="0:10001")
    specs = args[1::2]
    assert any(spec.startswith("0:10001=") for spec in specs)
    assert not any(spec.startswith("1:10001=") for spec in specs)
    # 默认仍是 1:10001（regen 的老场次都按这个写）
    assert any(spec.startswith("1:10001=") for spec in regen_trial_inputs._panel_args(old, PANEL)[1::2])


def test_生成时按场次名补白板面板(tmp_path, monkeypatch):
    """main() 按用例名取 WHITEBOARD_PANELS，合并后的 --unit-panel 只有两条（旧的其他 uid + 白板）。"""
    old = {"units": [{"uid": WHITEBOARD_UID, "race_id": 166645, "plugins": []}],
           "sources": {"unit_panels": [{"uid": "0:3282", "panel": {"强化之力": 440}}]}}
    old_path = tmp_path / "old.json"
    old_path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    seen = []

    def fake_generate(code, insp, n, out, extra):
        seen.append(extra)
        new = {"units": old["units"], "sources": {}}
        with open(out, "w", encoding="utf-8") as stream:
            json.dump(new, stream)
        return new

    monkeypatch.setattr(regen_trial_inputs, "WHITEBOARD_PANELS", {"case-wb": PANEL})
    monkeypatch.setattr(regen_trial_inputs, "_generate", fake_generate)
    monkeypatch.setattr(regen_trial_inputs, "CASES", [("case-wb", str(old_path), "insp.json", 1)])
    monkeypatch.setattr(sys, "argv", ["regen_trial_inputs.py", str(tmp_path), str(tmp_path / "out")])
    regen_trial_inputs.main()

    panels = [seen[0][i + 1] for i, item in enumerate(seen[0]) if item == "--unit-panel"]
    assert panels == ["0:3282=强化之力=440",
                      WHITEBOARD_UID + "=" + ",".join("%s=%s" % (k, v) for k, v in PANEL.items())]


# ------------------------------------------------------------ WHITEBOARD_PANELS

def test_白板面板表_五字段齐全且取值合理():
    panels = trial_regress_cases.WHITEBOARD_PANELS
    assert panels, "白板面板表为空"
    names = {case[0] for case in trial_regress_cases.CASES}
    for name, panel in panels.items():
        assert name in names, "白板面板表里有不在用例清单里的场次：%s" % name
        assert set(panel) == set(FIELDS), "%s 的字段不是五个：%s" % (name, sorted(panel))
        for field, value in panel.items():
            assert isinstance(value, int) and not isinstance(value, bool), "%s.%s 不是整数" % (name, field)
            assert value > 0, "%s.%s 不是正整数" % (name, field)
        # 攻击统一 10 万起：e21-e2-b 曾经的 81360 已按 2026-12-03 Wave11A 更正为 10 万
        # （旧反解漏了受击方 18% 最终减伤，见本文件另一条回归锁与修复报告）；实测最低就是 10 万。
        for field in ("超物攻", "超魔攻"):
            assert 100000 <= panel[field] <= 3000000, "%s.%s=%s 不在 10 万～300 万" % (
                name, field, panel[field])
        for field in ("超物防", "超魔防"):
            assert 100000 <= panel[field] <= 3000000, "%s.%s=%s 不在 10 万～300 万" % (
                name, field, panel[field])
        assert panel["生命"] >= 10000000, "%s.生命=%s 小于 1000 万" % (name, panel["生命"])


# --------------------------------------------------------------- 选定规则

def test_选定规则_唯一最多():
    chosen = whiteboard_panel_probe.choose_defense(rows((100000, 3, 4, 5), (3000000, 5, 5, 5)))
    assert chosen["status"] == "已定"
    assert chosen["defense"] == 3000000


def test_选定规则_含区间刚好八成也算过():
    chosen = whiteboard_panel_probe.choose_defense(rows((100000, 2, 4, 5), (200000, 1, 1, 5)))
    assert chosen["status"] == "已定"
    assert chosen["defense"] == 100000


def test_选定规则_并列记未定():
    chosen = whiteboard_panel_probe.choose_defense(rows((100000, 4, 5, 5), (200000, 4, 5, 5),
                                                       (300000, 0, 1, 5)))
    assert chosen["status"] == "未定"
    assert chosen["defense"] is None
    assert "并列" in chosen["reason"]


def test_选定规则_低于八成记未定():
    chosen = whiteboard_panel_probe.choose_defense(rows((100000, 2, 3, 5), (3000000, 1, 2, 5)))
    assert chosen["status"] == "未定"
    assert chosen["defense"] is None
    assert "比例不够" in chosen["reason"]


def test_选定规则_样本少于五条记未定():
    chosen = whiteboard_panel_probe.choose_defense(rows((100000, 3, 3, 3), (3000000, 1, 1, 3)))
    assert chosen["status"] == "未定"
    assert chosen["defense"] is None
    assert "样本太少" in chosen["reason"]


def test_选定规则_没有白板受击样本记未定():
    chosen = whiteboard_panel_probe.choose_defense(rows((100000, 0, 0, 0), (3000000, 0, 0, 0)))
    assert chosen["status"] == "未定"
    assert chosen["defense"] is None
    assert "没有可比较样本" in chosen["reason"]


def test_选定规则_没有候选记未定():
    chosen = whiteboard_panel_probe.choose_defense([])
    assert chosen == {"defense": None, "status": "未定", "reason": "没有候选"}


# ----------------------------------------------------------- 攻击与样本口径

def battle_with_drops(drops, extra_targets=()):
    """合成检查结果：白板（阵营 1、fighter 10001）每次出手让目标 20001 掉对应的血。"""
    hp = 5000000
    actions = [{"index": 1, "kind": "representer_event", "source": {"fighter_id": None},
                "targets": [{"team_id": 1, "fighter_id": 10001, "reported_hp": 1000000000},
                            {"team_id": 1, "fighter_id": 20001, "reported_hp": hp}]}]
    index = 2
    for damage in drops:
        hp -= damage
        actions.append({"index": index, "kind": "skill",
                        "source": {"team_id": 1, "fighter_id": 10001},
                        "targets": [{"team_id": 1, "fighter_id": 20001, "reported_hp": hp}]
                        + list(extra_targets)})
        index += 1
    return {"fighters": [{"team_id": 1, "fighter_id": 10001, "hp": 1000000000, "max_hp": 1000000000},
                         {"team_id": 1, "fighter_id": 20001, "hp": 5000000, "max_hp": 5000000}],
            "actions": actions}


def test_攻击_按掉血众数反解():
    battle = battle_with_drops([5181, 5181, 7681])
    attack, basis, drops = whiteboard_panel_probe.whiteboard_attack(battle, "1:10001")
    assert attack == 100000
    assert "5181" in basis
    assert drops == {"5181": 2, "7681": 1}


def test_攻击_十五万():
    attack, _basis, _drops = whiteboard_panel_probe.whiteboard_attack(
        battle_with_drops([7681]), "1:10001")
    assert attack == 150000


def test_攻击_没有出伤样本按实验单默认():
    battle = battle_with_drops([])
    attack, basis, drops = whiteboard_panel_probe.whiteboard_attack(battle, "1:10001")
    assert attack == whiteboard_panel_probe.DEFAULT_ATTACK == 100000
    assert "无出伤样本" in basis
    assert drops == {}


def test_攻击_跳过代表事件():
    # 代表事件把目标从 5000000 写成 4000000（白板是来源）：这 100 万不算白板出伤，只算后面那击 5181
    battle = {"fighters": [{"team_id": 1, "fighter_id": 10001, "hp": 1000000000, "max_hp": 1000000000},
                           {"team_id": 1, "fighter_id": 20001, "hp": 5000000, "max_hp": 5000000}],
              "actions": [{"index": 1, "kind": "representer_event",
                           "source": {"team_id": 1, "fighter_id": 10001},
                           "targets": [{"team_id": 1, "fighter_id": 20001, "reported_hp": 4000000}]},
                          {"index": 2, "kind": "skill",
                           "source": {"team_id": 1, "fighter_id": 10001},
                           "targets": [{"team_id": 1, "fighter_id": 20001,
                                        "reported_hp": 3994819}]}]}
    attack, _basis, drops = whiteboard_panel_probe.whiteboard_attack(battle, "1:10001")
    assert drops == {"5181": 1}
    assert attack == 100000


def dual_whiteboard_battle(drops0=8780, drops1=5181, hp0=1000005414, hp1=1000055608):
    """双秩序式合成检查结果：两只白板 fighter_id 都是 10001，分别在阵营 0 / 1。"""
    actions = []
    index = 1
    for team, drop, hp in ((0, drops0, hp0), (1, drops1, hp1)):
        actions.append({"index": index, "kind": "representer_event", "source": {"fighter_id": None},
                        "targets": [{"team_id": team, "fighter_id": 10001, "reported_hp": hp}]})
        index += 1
        actions.append({"index": index, "kind": "skill",
                        "source": {"team_id": team, "fighter_id": 10001},
                        "targets": [{"team_id": 1 - team, "fighter_id": 20001,
                                     "reported_hp": 5000000 - drop}]})
        index += 1
    return {"fighters": [{"team_id": 0, "fighter_id": 10001, "hp": hp0, "max_hp": hp0},
                         {"team_id": 1, "fighter_id": 10001, "hp": hp1, "max_hp": hp1},
                         {"team_id": 0, "fighter_id": 20001, "hp": 5000000, "max_hp": 5000000},
                         {"team_id": 1, "fighter_id": 20001, "hp": 5000000, "max_hp": 5000000}],
            "actions": actions}


def test_攻击_双白板按阵营分开():
    """fighter_id 相同的两只白板不能混在一起算出伤（双秩序场次）。"""
    battle = dual_whiteboard_battle(drops0=8780, drops1=5181)
    attack0, _basis0, drops0 = whiteboard_panel_probe.whiteboard_attack(battle, "0:10001")
    attack1, _basis1, drops1 = whiteboard_panel_probe.whiteboard_attack(battle, "1:10001")
    assert drops0 == {"8780": 1} and drops1 == {"5181": 1}
    assert attack0 == (8780 - 1) * 20 - 3600 == 171980
    assert attack1 == 100000


def test_白板生命_按阵营区分():
    battle = dual_whiteboard_battle()
    assert whiteboard_panel_probe.whiteboard_hp(battle, "0:10001") == 1000005414
    assert whiteboard_panel_probe.whiteboard_hp(battle, "1:10001") == 1000055608
    with pytest.raises(ValueError):
        whiteboard_panel_probe.whiteboard_hp(battle, "0:10002")


def test_白板单位_单只与双只都列出来():
    with pytest.raises(ValueError):
        whiteboard_panel_probe.whiteboard_uids({"units": []})
    assert whiteboard_panel_probe.whiteboard_uids(
        {"units": [{"uid": "1:10001", "race_id": 166645}, {"uid": "0:1", "race_id": 6913}]}) == ["1:10001"]
    # 双秩序：0:10001 与 1:10001，按阵营排序
    assert whiteboard_panel_probe.whiteboard_uids(
        {"units": [{"uid": "1:10001", "race_id": 166645}, {"uid": "0:10001", "race_id": 166645},
                   {"uid": "1:3384", "race_id": 7580}]}) == ["0:10001", "1:10001"]
    with pytest.raises(ValueError):
        whiteboard_panel_probe.parse_uid("10001")


def test_合并面板_双白板各一条():
    old = {"sources": {"unit_panels": [{"uid": "0:3282", "panel": {"强化之力": 440}},
                                       {"uid": "0:10001", "panel": {"超物防": 111}}]}}
    panels = {"0:10001": {"超物攻": 171980, "超魔攻": 171980, "超物防": 200000,
                          "超魔防": 200000, "生命": 1000005414},
              "1:10001": {"超物攻": 100000, "超魔攻": 100000, "超物防": 200000,
                          "超魔防": 200000, "生命": 1000055608}}
    args = whiteboard_panel_probe.panel_args_for(old, panels)
    specs = args[1::2]
    assert len(specs) == 3, "其他 uid 应原样保留，两只白板各一条"
    assert specs[0] == "0:3282=强化之力=440"
    assert specs[1].startswith("0:10001=") and "超物防=200000" in specs[1]
    assert specs[2].startswith("1:10001=") and "超物防=200000" in specs[2]
    assert whiteboard_panel_probe.merged_unit_panels(old, panels)[1]["panel"]["超物防"] == 200000
    assert old["sources"]["unit_panels"][1]["panel"] == {"超物防": 111}, "改动了入参"


def test_样本口径_只数目标为白板的样本(tmp_path):
    path = os.path.join(str(tmp_path), "damage-samples.jsonl")
    lines = [
        {"target": WHITEBOARD_UID, "actual": 100, "predicted": 100.0},                       # 逐点
        {"target": WHITEBOARD_UID, "actual": 105, "predicted": 100.0, "range": [95, 106]},   # 落在区间
        {"target": WHITEBOARD_UID, "actual": 200, "predicted": 100.0, "range": [95, 106]},   # 不一致
        {"target": WHITEBOARD_UID, "actual": 100, "predicted": None, "skip": "缺少面板"},     # 跳过
        {"target": "0:3282", "actual": 100, "predicted": 100.0},                             # 不是白板
    ]
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines))
    assert whiteboard_panel_probe.count_samples(path, WHITEBOARD_UID) == {
        "checked": 3, "exact": 1, "fit": 2}


def test_探测双白板_按uid分别选防御并合并面板(tmp_path, monkeypatch):
    """双秩序式场次：生成输入时两只白板一起写面板，防御按各自目标的样本独立选值。"""
    old = {"units": [{"uid": "0:10001", "race_id": 166645, "team": 0, "plugins": []},
                     {"uid": "1:10001", "race_id": 166645, "team": 1, "plugins": []}],
           "sources": {"unit_panels": []}}
    old_path = tmp_path / "old.json"
    old_path.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    battle = dual_whiteboard_battle()
    insp_path = tmp_path / "insp.json"
    insp_path.write_text(json.dumps({"battles": [battle]}, ensure_ascii=False), encoding="utf-8")

    seen_args = []

    def fake_generate(code, insp, n, out, extra):
        seen_args.append(list(extra))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as stream:
            json.dump({"units": old["units"], "sources": {}}, stream, ensure_ascii=False)
        return {"units": old["units"], "sources": {}}

    chosen = {"0:10001": 200000, "1:10001": 1000000}

    def fake_replay(code, inp, insp, battle_no, out):
        # 候选值写在输入文件名末尾；只有等于该 uid 的选定值时 predicted 才对上
        candidate = int(os.path.basename(inp).rsplit("-", 1)[1].split(".")[0])
        os.makedirs(out, exist_ok=True)
        lines = []
        for uid, want in chosen.items():
            for _ in range(5):
                good = candidate == want
                lines.append({"target": uid, "actual": 7777 if good else 8888,
                              "predicted": 7777.0 if good else 9999.0})
        path = os.path.join(out, "damage-samples.jsonl")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines))
        return path

    monkeypatch.setattr(whiteboard_panel_probe.regen, "_generate", fake_generate)
    monkeypatch.setattr(whiteboard_panel_probe, "_replay", fake_replay)
    report = whiteboard_panel_probe.probe_case(
        "case-dual", ".", str(tmp_path), ("case-dual", str(old_path), str(insp_path), 1))

    assert [info["uid"] for info in report["whiteboards"]] == ["0:10001", "1:10001"]
    by_uid = dict((info["uid"], info) for info in report["whiteboards"])
    assert by_uid["0:10001"]["status"] == "已定" and by_uid["0:10001"]["adopted_defense"] == 200000
    assert by_uid["1:10001"]["status"] == "已定" and by_uid["1:10001"]["adopted_defense"] == 1000000
    assert by_uid["0:10001"]["attack"] == 171980
    assert by_uid["1:10001"]["attack"] == 100000
    assert report["panels"]["0:10001"]["超物防"] == 200000
    assert report["panels"]["1:10001"]["生命"] == 1000055608
    assert "uid" not in report, "双白板场次不写单白板的顶层字段"
    uids = {item["uid"] for item in report["unit_panels"]}
    assert uids == {"0:10001", "1:10001"}
    # 每次生成输入都同时写两只白板，且用同一个防御候选
    assert len(seen_args) == len(whiteboard_panel_probe.DEFENSE_CANDIDATES)
    for extra in seen_args:
        specs = [extra[i + 1] for i, item in enumerate(extra) if item == "--unit-panel"]
        assert len(specs) == 2
        values = set()
        for spec in specs:
            assert spec.startswith(("0:10001=", "1:10001="))
            values.add(spec.split("超物防=")[1].split(",")[0])
        assert len(values) == 1, "两只白板应使用同一个防御候选"
    # 报告 Markdown 两只白板各一行
    text = whiteboard_panel_probe.render_markdown({"cases": [report], "defense_candidates":
                                                   list(whiteboard_panel_probe.DEFENSE_CANDIDATES)})
    assert "| case-dual | 0:10001 |" in text and "| case-dual | 1:10001 |" in text
    assert "## 合并面板" in text
