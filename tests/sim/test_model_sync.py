# -*- coding: utf-8 -*-
"""档位 A 的纯函数层：缺口分类、单飞锁、快照、写面审计与回滚（`aoqi_sim/model_sync.py`）。

全部用临时目录与合成数据：不联网、不起进程、不读真实 `plugins/`（除了守卫
`BUILTIN_HERO_SKILL_IDS` 与 `heroes.BUILTIN_HERO_SKILLS` 一致的那一条）。
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from aoqi_sim import heroes, model_sync   # noqa: E402


# ---------------------------------------------------------------- 合成数据


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False)


def read_json(path):
    with open(path, "r", encoding="utf-8") as stream:
        return json.load(stream)


def read_bytes(path):
    with open(path, "rb") as stream:
        return stream.read()


def skill(category, skill_id, desc, name=None):
    return {"category": category, "skill_id": str(skill_id), "name": name or category,
            "desc": desc}


def spirit(race, quality="SS", extra_skills=(), normal="攻击1位精灵，造成200%攻击伤害",
           ultimate="攻击1位精灵，造成300%攻击伤害", legend=""):
    return {"race_id": race, "name": "精灵%d" % race, "quality": quality,
            "skills": [skill("普通技", 100000 + race, normal),
                       skill("超杀技", 200000 + race, ultimate),
                       skill("神运技", 900000 + race, legend)] + list(extra_skills)}


def status_row(race, state="未建模", clauses=(), entries=(), almighty=None, name=None,
               quality="SS"):
    row = {"race_id": race, "name": name or ("精灵%d" % race), "quality": quality,
           "state": state, "clauses": list(clauses), "entries": list(entries),
           "plugins": [], "handler_race_id": None}
    if almighty is not None:
        row["almighty"] = almighty
    return row


def write_plugin(path, **extra):
    data = {"id": extra.pop("id", "词条:测试"), "name": extra.pop("name", "测试"),
            "status": extra.pop("status", "待验证"), "triggers": [{"when": "开战", "target": "自身",
                                                                "do": [{"effect": "加状态",
                                                                        "name": "测试",
                                                                        "tags": ["正面"],
                                                                        "duration": {"unit": "受击",
                                                                                     "left": 1}}]}]}
    data.update(extra)
    write_json(path, data)
    return data


def make_program(tmp_path, *, protected=True, pending=True):
    """合成程序目录：plugins/（两个词条插件 + 一个精灵插件 + 一个英雄技插件）+ 几个源码文件。"""
    program = os.path.join(str(tmp_path), "prog")
    if protected:
        write_plugin(os.path.join(program, "plugins", "entries", "灵初被动.json"),
                     id="词条:灵初被动", name="灵初被动", status="文档确认")
    if pending:
        write_plugin(os.path.join(program, "plugins", "entries", "测试词条.json"),
                     id="词条:测试词条", name="测试词条", status="待验证")
    write_plugin(os.path.join(program, "plugins", "spirits", "SS", "900001-旧精灵.json"),
                 id="精灵:900001:旧", name="旧精灵", status="待验证")
    write_plugin(os.path.join(program, "plugins", "hero", "306001-旧英雄技.json"),
                 id="英雄技:306001", name="旧英雄技", status="实战验证",
                 hero={"skill_id": 306001, "text": "出手后，获得效果"})
    for rel, text in (("aoqi_sim/mod.py", "VALUE = 1\n"),
                      ("aoqi_client/mod.py", "VALUE = 2\n"),
                      ("web/js/app.js", "export const x = 1;\n"),
                      ("tools/mod.py", "VALUE = 3\n"),
                      ("tests/sim/mod.py", "VALUE = 4\n"),
                      ("web_main.py", "VALUE = 5\n"),
                      ("web/assets/pic.png", "PNG")):
        full = os.path.join(program, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as stream:
            stream.write(text)
    os.makedirs(os.path.join(program, "aoqi_sim", "__pycache__"), exist_ok=True)
    with open(os.path.join(program, "aoqi_sim", "__pycache__", "mod.cpython-38.pyc"), "wb") as stream:
        stream.write(b"pyc")
    return program


# ---------------------------------------------------------------- 缺口分类


def test_hero_effect_text_and_builtin_ids_agree_with_heroes():
    """英雄技「技能效果」口径与 `heroes` 一致（两边各算一套迟早对不上）。"""
    for desc in ("基础效果：己阵精灵增加生命5000点",
                 "基础效果：己阵精灵增加生命5000点技能效果：出手后，获得[X]",
                 "技能效果：<font color='#FFFFFF'>己阵获得[Y]</font>",
                 " 技能效果：  ", None, ""):
        assert model_sync.hero_effect_text(desc) == heroes.hero_effect_text(desc)
    assert model_sync.BUILTIN_HERO_SKILL_IDS == set(heroes.BUILTIN_HERO_SKILLS)


def test_classify_gaps_splits_auto_and_manual():
    hero_skill = skill("英雄技", 306999, "基础效果：己阵精灵增加生命5000点；技能效果：出手后，令敌阵获得[新状态]")
    element_skill = skill("元素技", 507999, "转化为火属性，造成伤害")
    psychic_skill = skill("通灵技", 806999, "拥有[未知]；出手后，获得效果")
    lingchu = {"spirits": [spirit(900001, extra_skills=(hero_skill, element_skill, psychic_skill),
                                  legend="拥有[未知词条]")]}
    report = {"states": {"已覆盖": 1, "部分": 0, "未建模": 1}, "count": 2,
              "spirits": [status_row(900001, clauses=["天命：拥有[未知词条]；出手后，获得效果"],
                                     entries=["未知词条"],
                                     almighty={"supported": False, "items": [
                                         {"label": "召唤技", "supported": False,
                                          "reason": "召唤效果暂未支持"},
                                         {"label": "龙形态配置", "supported": True}]}),
                          status_row(900100, state="已覆盖")]}
    gaps = model_sync.classify_gaps(lingchu, report, hero_plugins={}, element_skill_ids=(),
                                    empowerment_skill_ids=(), added_races=[900001])
    assert gaps["total"] == 2 and gaps["covered"] == 1 and gaps["unmodeled"] == 1
    assert gaps["added_races"] == [900001]
    auto = gaps["auto_candidates"]
    assert [item["race_id"] for item in auto] == [900001]
    assert auto[0]["is_new"] is True
    assert auto[0]["entries"] == ["未知词条"]
    assert [item["clauses"] for item in auto] == [["天命：拥有[未知词条]；出手后，获得效果"]]
    assert auto[0]["hero_gaps"] == [{"skill_id": 306999, "name": "英雄技",
                                     "desc": "出手后，令敌阵获得[新状态]"}]
    manual = gaps["manual_only"]
    assert [item["race_id"] for item in manual] == [900001]
    assert [item["skill_id"] for item in manual[0]["element_gaps"]] == [507999]
    assert manual[0]["psychic_gaps"] == ["通灵技：拥有[未知]；出手后，获得效果"]
    assert [item["label"] for item in manual[0]["almighty_gaps"]] == ["召唤技"]
    reasons = manual[0]["reasons"]
    assert any("元素技 507999" in text for text in reasons)
    assert any("通灵技" in text for text in reasons)
    assert any("龙尊专属技能" in text for text in reasons)
    # 同一只精灵两边都出现，但缺口一条都没丢
    assert "未知词条" in auto[0]["entries"]


def test_classify_gaps_psychic_clause_is_not_double_counted():
    """通灵技那一句只算「人工」，不能又从 auto 子句里再算一遍。"""
    psychic = skill("通灵技", 806999, "拥有[未知]；出手后，获得效果")
    lingchu = {"spirits": [spirit(5, extra_skills=(psychic,))]}
    note = "通灵技：拥有[未知]；出手后，获得效果"
    report = {"spirits": [status_row(5, clauses=[note, "天命：另外一句"])]}
    gaps = model_sync.classify_gaps(lingchu, report)
    assert gaps["auto_candidates"][0]["clauses"] == ["天命：另外一句"]
    assert gaps["manual_only"][0]["psychic_gaps"] == [note]
    only_psychic = model_sync.classify_gaps(
        lingchu, {"spirits": [status_row(5, clauses=[note])]})
    assert only_psychic["auto_candidates"] == []
    assert len(only_psychic["manual_only"]) == 1


def test_classify_gaps_hero_skill_rules():
    """英雄技只算「有技能效果、又没登记插件」的；属性型英雄技与内置三个不算缺口。"""
    with_effect = skill("英雄技", 306999, "技能效果：出手后，获得[X]")
    attribute_only = skill("英雄技", 306998, "基础效果：己阵精灵增加生命5000点")
    builtin = skill("英雄技", heroes.BUILTIN_HERO_SKILLS[0], "技能效果：出手后，获得[Y]")
    lingchu = {"spirits": [spirit(1, extra_skills=(with_effect,)),
                           spirit(2, extra_skills=(attribute_only,)),
                           spirit(3, extra_skills=(builtin,))]}
    report = {"spirits": [status_row(1), status_row(2), status_row(3)]}
    gaps = model_sync.classify_gaps(lingchu, report)
    assert [item["race_id"] for item in gaps["auto_candidates"]] == [1]
    registered = model_sync.classify_gaps(lingchu, report, hero_plugins={306999: {"id": "x"}})
    assert registered["auto_candidates"] == []


def test_classify_gaps_element_sets_respected():
    """元素技在任一集合里登记过就不算人工缺口。"""
    element = skill("元素技", 507688, "转化为火属性")
    lingchu = {"spirits": [spirit(7, extra_skills=(element,))]}
    report = {"spirits": [status_row(7, state="已覆盖")]}
    assert model_sync.classify_gaps(lingchu, report)["manual_only"][0]["element_gaps"]
    assert model_sync.classify_gaps(lingchu, report, element_skill_ids=[507688])["manual_only"] == []
    assert model_sync.classify_gaps(
        lingchu, report, empowerment_skill_ids=(507688,))["manual_only"] == []


def test_classify_gaps_element_generic_plugin_and_self_are_not_gaps():
    """2026-11-24 修误报：通用元素技 / 专用插件 / 赋能技 / 幻元技都算已建模，不再列为人工缺口。"""
    generic = skill("元素技", 506909, "己阵神暗精灵获得元素活化")
    plugin = skill("元素技", 507688, "己阵神幻获得元素活化")
    empower = skill("元素技", 506694, "选择己方1位精灵")
    selfskill = skill("元素技", 507390, "从神草、神水中选择1种", name="灵初亚咪幻元技")
    lingchu = {"spirits": [spirit(1, extra_skills=(generic,)),
                           spirit(2, extra_skills=(plugin,)),
                           spirit(3, extra_skills=(empower,)),
                           spirit(4, extra_skills=(selfskill,))]}
    report = {"spirits": [status_row(1, state="已覆盖"), status_row(2, state="已覆盖"),
                          status_row(3, state="已覆盖"), status_row(4, state="已覆盖")]}
    gaps = model_sync.classify_gaps(
        lingchu, report, element_skill_ids=[506909, 507688],
        empowerment_skill_ids=(506694,), self_element_skill_ids=(507390,))
    assert gaps["manual_only"] == []
    # 没有 self_element_skill_ids 时，技能名以「幻元技」结尾也能兜底识别
    assert model_sync.element_gaps_of(lingchu["spirits"][3], (), ()) == []


def test_element_gaps_of_real_lingchu_catalog_has_no_false_positives():
    """真实 output/lingchu.json（190 只）上元素技误报必须为 0；未登记的新号仍能检出。"""
    from aoqi_sim.inputs import (ELEMENT_EMPOWERMENT_SKILLS, ELEMENT_PLUGIN_SKILLS,
                                 ELEMENT_SKILLS)

    path = os.path.join(ROOT, "output", "lingchu.json")
    catalog = read_json(path)
    known = set(ELEMENT_SKILLS) | set(ELEMENT_PLUGIN_SKILLS) | set(ELEMENT_EMPOWERMENT_SKILLS)
    gaps = []
    for row in catalog.get("spirits") or ():
        gaps.extend(model_sync.element_gaps_of(row, known, ()))
    assert gaps == []
    fake = {"skills": [skill("元素技", 509999, "测试转化")]}
    assert [item["skill_id"] for item in model_sync.element_gaps_of(fake, known, ())] == [509999]


def test_classify_gaps_tolerates_broken_input():
    assert model_sync.classify_gaps(None, None) == {
        "total": 0, "covered": 0, "partial": 0, "unmodeled": 0, "added_races": [],
        "auto_candidates": [], "manual_only": []}
    lingchu = {"spirits": ["不是对象", {"race_id": "坏"}, {"race_id": 9, "skills": ["坏"]}]}
    gaps = model_sync.classify_gaps(lingchu, {"spirits": [status_row(9, clauses=["天命：甲"])]})
    assert [item["race_id"] for item in gaps["auto_candidates"]] == [9]


def test_gap_counts_summary():
    gaps = {"total": 3, "covered": 1, "partial": 1, "unmodeled": 1, "added_races": [7],
            "auto_candidates": [{"race_id": 1}, {"race_id": 2}],
            "manual_only": [{"race_id": 2}]}
    assert model_sync.gap_counts(gaps) == {
        "total": 3, "covered": 1, "partial": 1, "unmodeled": 1,
        "auto_candidates": 2, "manual_only": 1, "auto_race_ids": [1, 2],
        "manual_race_ids": [2], "added_races": [7]}


# ---------------------------------------------------------------- 单飞锁


def test_acquire_lock_single_flight_and_takeover(tmp_path):
    directory = os.path.join(str(tmp_path), "jobs")
    first = model_sync.acquire_lock(directory, pid=111, alive_fn=lambda pid: True, now=100.0)
    assert first["held"] is True and first["took_over"] is False
    assert os.path.isfile(model_sync.lock_path(directory))
    second = model_sync.acquire_lock(directory, pid=222, alive_fn=lambda pid: True, now=101.0)
    assert second["held"] is False and second["took_over"] is False
    assert "已有精灵建模任务在跑" in second["reason"]
    assert read_json(model_sync.lock_path(directory))["pid"] == 111
    taken = model_sync.acquire_lock(directory, pid=333, alive_fn=lambda pid: False, now=102.0)
    assert taken["held"] is True and taken["took_over"] is True
    assert "接管" in taken["reason"]
    assert read_json(model_sync.lock_path(directory))["pid"] == 333


def test_release_lock_only_own_pid(tmp_path):
    directory = os.path.join(str(tmp_path), "jobs")
    model_sync.acquire_lock(directory, pid=111, alive_fn=lambda pid: True)
    path = model_sync.lock_path(directory)
    assert model_sync.release_lock(path, pid=999) is False
    assert os.path.isfile(path)
    assert model_sync.release_lock(path, pid=111) is True
    assert not os.path.exists(path)
    assert model_sync.release_lock(path, pid=111) is False


def test_acquire_lock_write_failure_is_not_locked(tmp_path):
    """建锁本身失败（磁盘/权限）不是「有人在跑」，要能区分出来。"""
    directory = os.path.join(str(tmp_path), "jobs")

    def broken_open(*args, **kwargs):
        raise OSError("磁盘满了")

    result = model_sync.acquire_lock(directory, pid=1, alive_fn=lambda pid: True,
                                     opener=broken_open)
    assert result["held"] is False and result["error"] is True
    assert "建锁失败" in result["reason"]


def test_acquire_lock_rejects_atomic_takeover_of_readable_garbage(tmp_path):
    """锁文件读不出来（脏数据）也按「上次残留」接管，不卡死。"""
    directory = os.path.join(str(tmp_path), "jobs")
    os.makedirs(directory, exist_ok=True)
    with open(model_sync.lock_path(directory), "w", encoding="utf-8") as stream:
        stream.write("不是 JSON")
    result = model_sync.acquire_lock(directory, pid=7, alive_fn=lambda pid: True)
    assert result["held"] is True and result["took_over"] is True


# ---------------------------------------------------------------- 原子读写


def test_read_write_json_atomic(tmp_path):
    path = os.path.join(str(tmp_path), "a", "b.json")
    model_sync.write_json_atomic(path, {"键": "值", "n": 1})
    assert model_sync.read_json(path) == {"键": "值", "n": 1}
    assert [name for name in os.listdir(os.path.dirname(path)) if ".tmp" in name] == []
    assert model_sync.read_json(os.path.join(str(tmp_path), "没有.json"), default={}) == {}
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("坏 JSON")
    assert model_sync.read_json(path) is None


def test_path_helpers_validate_job_id(tmp_path):
    directory = str(tmp_path)
    assert model_sync.state_path(directory, "j1") == os.path.join(directory, "j1.json")
    assert model_sync.report_path(directory, "j1") == os.path.join(directory, "j1.report.json")
    assert model_sync.report_path(directory) == os.path.join(directory, "latest-scan.json")
    assert model_sync.report_path(directory, None, "build") == os.path.join(
        directory, "latest-build.json")
    for bad in ("../x", "a/b", "", None, "x\n"):
        with pytest.raises(ValueError):
            model_sync.state_path(directory, bad)


# ---------------------------------------------------------------- 快照


def test_snapshot_tree_records_plugins_protected_and_code(tmp_path):
    program = make_program(tmp_path)
    backup = os.path.join(str(tmp_path), "backup")
    snap = model_sync.snapshot_tree(program, backup_dir=backup)
    plugins = snap["plugins"]
    assert set(plugins) == {
        "plugins/entries/灵初被动.json", "plugins/entries/测试词条.json",
        "plugins/spirits/SS/900001-旧精灵.json", "plugins/hero/306001-旧英雄技.json"}
    assert plugins["plugins/entries/灵初被动.json"]["status"] == "文档确认"
    assert len(plugins["plugins/entries/测试词条.json"]["sha256"]) == 64
    # 文档确认（词条）与实战验证（英雄技）都算受保护
    assert snap["protected"] == ["plugins/entries/灵初被动.json",
                                 "plugins/hero/306001-旧英雄技.json"]
    assert snap["counts"]["plugins"] == 4 and snap["counts"]["protected"] == 2
    code = snap["code"]
    for rel in ("aoqi_sim/mod.py", "aoqi_client/mod.py", "web/js/app.js", "tools/mod.py",
                "tests/sim/mod.py", "web_main.py"):
        assert rel in code, rel
    assert all("__pycache__" not in rel and not rel.endswith(".pyc") for rel in code)
    assert not any(rel.endswith(".png") for rel in code)
    # 备份是扁平镜像：插件与源码都要能恢复
    for rel in list(plugins) + ["aoqi_sim/mod.py"]:
        source = os.path.join(program, *rel.split("/"))
        copied = os.path.join(backup, *rel.split("/"))
        assert read_bytes(copied) == read_bytes(source), rel
    assert snap["backup"] == os.path.abspath(backup)


def test_snapshot_tree_without_backup_and_missing_plugins(tmp_path):
    program = os.path.join(str(tmp_path), "empty")
    os.makedirs(program)
    snap = model_sync.snapshot_tree(program)
    assert snap["plugins"] == {} and snap["code"] == {} and snap["backup"] is None


def test_plugin_path_allowed_matrix():
    assert model_sync.plugin_path_allowed("plugins/entries/新词条.json")
    assert model_sync.plugin_path_allowed("plugins/hero/306999-新英雄技.json")
    assert model_sync.plugin_path_allowed("plugins/spirits/SS/7700-新精灵.json")
    assert not model_sync.plugin_path_allowed("plugins/spirits/7700-新精灵.json")
    assert not model_sync.plugin_path_allowed("plugins/spirits/SS/新精灵.json")
    assert not model_sync.plugin_path_allowed("plugins/astrolabe/x.json")
    assert not model_sync.plugin_path_allowed("plugins/entries/子目录/新词条.json")
    assert not model_sync.plugin_path_allowed("aoqi_sim/mod.py")
    assert not model_sync.plugin_path_allowed("plugins/entries/新词条.txt")


# ---------------------------------------------------------------- 写面审计


def audit_after(program, mutate):
    """拍 before → 改文件 → 拍 after → 审。"""
    before = model_sync.snapshot_tree(program)
    mutate(program)
    after = model_sync.snapshot_tree(program)
    return before, after, model_sync.audit_changes(before, after, program)


def test_audit_accepts_new_pending_plugin(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        write_plugin(os.path.join(root, "plugins", "spirits", "SS", "7700-新精灵.json"),
                     id="精灵:7700:新", name="新精灵")
        write_plugin(os.path.join(root, "plugins", "entries", "新词条.json"),
                     id="词条:新词条", name="新词条")
        write_plugin(os.path.join(root, "plugins", "hero", "306999-新英雄技.json"),
                     id="英雄技:306999", name="新英雄技",
                     hero={"skill_id": 306999, "text": "出手后，获得效果"})

    before, after, audit = audit_after(program, mutate)
    assert audit["ok"] is True, audit["violations"]
    assert audit["added"] == ["plugins/entries/新词条.json",
                              "plugins/hero/306999-新英雄技.json",
                              "plugins/spirits/SS/7700-新精灵.json"]
    assert audit["modified"] == [] and audit["deleted"] == [] and audit["code_changes"] == []


def test_audit_allows_modifying_pending_plugin(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        write_plugin(os.path.join(root, "plugins", "entries", "测试词条.json"),
                     id="词条:测试词条", name="测试词条（改过）")

    _, _, audit = audit_after(program, mutate)
    assert audit["ok"] is True, audit["violations"]
    assert audit["modified"] == ["plugins/entries/测试词条.json"]


def test_audit_rejects_code_change(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        with open(os.path.join(root, "aoqi_sim", "mod.py"), "w", encoding="utf-8") as stream:
            stream.write("VALUE = 999\n")

    _, _, audit = audit_after(program, mutate)
    assert audit["ok"] is False
    assert [item["rule"] for item in audit["violations"]] == ["code"]
    assert audit["code_changes"] == [{"path": "aoqi_sim/mod.py", "change": "modified"}]
    assert "只允许在 plugins/ 下新增插件" in audit["violations"][0]["reason"]


def test_audit_rejects_new_source_file(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        with open(os.path.join(root, "tools", "偷偷加的.py"), "w", encoding="utf-8") as stream:
            stream.write("print(1)\n")

    _, _, audit = audit_after(program, mutate)
    assert audit["ok"] is False
    assert audit["code_changes"] == [{"path": "tools/偷偷加的.py", "change": "added"}]


def test_audit_rejects_deleted_plugin(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        os.unlink(os.path.join(root, "plugins", "spirits", "SS", "900001-旧精灵.json"))

    _, _, audit = audit_after(program, mutate)
    assert audit["ok"] is False
    assert [item["rule"] for item in audit["violations"]] == ["deleted"]
    assert audit["deleted"] == ["plugins/spirits/SS/900001-旧精灵.json"]


def test_audit_rejects_protected_plugin_change(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        write_plugin(os.path.join(root, "plugins", "entries", "灵初被动.json"),
                     id="词条:灵初被动", name="灵初被动（偷偷改）", status="文档确认")

    before, after, audit = audit_after(program, mutate)
    rules = {item["rule"] for item in audit["violations"]}
    assert audit["ok"] is False and "protected" in rules
    assert any("受保护插件" in item["reason"] for item in audit["violations"])


def test_audit_rejects_root_spirits_plugin(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        write_plugin(os.path.join(root, "plugins", "spirits", "7700-根目录.json"),
                     id="精灵:7700:根", name="根目录")

    _, _, audit = audit_after(program, mutate)
    assert audit["ok"] is False
    assert [item["rule"] for item in audit["violations"]] == ["path"]


def test_audit_rejects_wrong_status(tmp_path):
    program = make_program(tmp_path)

    def mutate(root):
        write_plugin(os.path.join(root, "plugins", "entries", "冒充已确认.json"),
                     id="词条:冒充", name="冒充", status="实战验证")

    _, _, audit = audit_after(program, mutate)
    assert audit["ok"] is False
    assert [item["rule"] for item in audit["violations"]] == ["content"]
    assert "待验证" in audit["violations"][0]["reason"]


def test_audit_flags_broken_json_with_json_rule(tmp_path):
    """坏 JSON 记为 `json` 规则：调用方交给门禁 2 的静态加载去失败（端到端用例 2）。"""
    program = make_program(tmp_path)

    def mutate(root):
        path = os.path.join(root, "plugins", "spirits", "SS", "7700-坏.json")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write("{ 这不是 JSON")

    _, _, audit = audit_after(program, mutate)
    assert audit["ok"] is False
    assert [item["rule"] for item in audit["violations"]] == ["json"]
    assert "不是合法 UTF-8 JSON" in audit["violations"][0]["reason"]


def test_audit_accepts_empty_change_set(tmp_path):
    program = make_program(tmp_path)
    before = model_sync.snapshot_tree(program)
    after = model_sync.snapshot_tree(program)
    audit = model_sync.audit_changes(before, after, program)
    assert audit == {"ok": True, "violations": [], "added": [], "modified": [], "deleted": [],
                     "code_changes": []}


# ---------------------------------------------------------------- 回滚


def test_rollback_plugins_restores_exactly(tmp_path):
    """新增的删掉、改过的从备份恢复、源码也恢复：逐文件 sha256 与改动前一致。"""
    program = make_program(tmp_path)
    backup = os.path.join(str(tmp_path), "backup")
    before = model_sync.snapshot_tree(program, backup_dir=backup)

    added = os.path.join(program, "plugins", "spirits", "SS", "7700-新精灵.json")
    write_plugin(added, id="精灵:7700:新", name="新精灵")
    write_plugin(os.path.join(program, "plugins", "entries", "测试词条.json"),
                 id="词条:测试词条", name="测试词条（dsh 改过）")
    with open(os.path.join(program, "aoqi_sim", "mod.py"), "w", encoding="utf-8") as stream:
        stream.write("VALUE = 999\n")
    after = model_sync.snapshot_tree(program)
    audit = model_sync.audit_changes(before, after, program)
    assert audit["ok"] is False

    result = model_sync.rollback_plugins(program, backup, audit["added"], audit["modified"],
                                        deleted_files=audit["deleted"],
                                        code_changes=audit["code_changes"])
    assert result["ok"] is True, result["errors"]
    assert result["deleted"] == ["plugins/spirits/SS/7700-新精灵.json"]
    restored = model_sync.snapshot_tree(program)
    assert restored["plugins"] == before["plugins"]
    assert restored["code"] == before["code"]
    assert not os.path.exists(added)
    assert restored["protected"] == before["protected"] == [
        "plugins/entries/灵初被动.json", "plugins/hero/306001-旧英雄技.json"]


def test_rollback_removes_new_source_file(tmp_path):
    """dsh 新建的源码文件备份里没有：回滚要把它删掉（不是「恢复」）。"""
    program = make_program(tmp_path)
    backup = os.path.join(str(tmp_path), "backup")
    before = model_sync.snapshot_tree(program, backup_dir=backup)
    write_text_path = os.path.join(program, "tools", "偷偷加的.py")
    with open(write_text_path, "w", encoding="utf-8") as stream:
        stream.write("print(1)\n")
    after = model_sync.snapshot_tree(program)
    audit = model_sync.audit_changes(before, after, program)
    assert audit["code_changes"] == [{"path": "tools/偷偷加的.py", "change": "added"}]
    result = model_sync.rollback_plugins(program, backup, [], [],
                                        code_changes=audit["code_changes"])
    assert result["ok"] is True, result["errors"]
    assert not os.path.exists(write_text_path)
    assert model_sync.snapshot_tree(program)["code"] == before["code"]


def test_rollback_reports_missing_backup(tmp_path):
    program = make_program(tmp_path)
    result = model_sync.rollback_plugins(program, None, [], ["plugins/entries/测试词条.json"])
    assert result["ok"] is False
    assert any("没有备份目录" in text for text in result["errors"])


def test_rollback_can_restore_deleted_plugin(tmp_path):
    program = make_program(tmp_path)
    backup = os.path.join(str(tmp_path), "backup")
    model_sync.snapshot_tree(program, backup_dir=backup)
    path = os.path.join(program, "plugins", "hero", "306001-旧英雄技.json")
    content = read_bytes(path)
    os.unlink(path)
    result = model_sync.rollback_plugins(program, backup, [], [],
                                        deleted_files=["plugins/hero/306001-旧英雄技.json"])
    assert result["ok"] is True, result["errors"]
    assert read_bytes(path) == content
