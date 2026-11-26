# -*- coding: utf-8 -*-
"""R2-A2-1 真实资源锁：形态/皮肤回退后 7581、7561、7341 能装配面板与技能。

用仓库 `cache/` 里的离线官方资源（`offline_fetch` 只读本地缓存，不联网），验证：

* **7581**「[灵初]寂灭·破坏圣龙」（本体形态，`canSeeinBook=0`、无 `groupRaceId`）：
  回退到 7580 的配方后能算出面板（与本体逐位相同，因为两者种族值与养成编码完全一致），
  普攻 107581 / 超杀 207581 的倍率按**它自己的**技能原文解析（与本体 107580/207580 不同）；
* **7561**「创始圣灵」（7560 的通灵形态甲）：回退到 7560 的配方，面板与本体一致，
  普攻 107561 / 超杀 207561 按自己的原文解析；
* **7341**「沁爽夏日·诺亚」是**皮肤**（`groupRaceId=6874`），旧路径本来就回退到 6874，
  这里锁「既有行为不回归」。

不写死任何伤害乘数：断言值来自官方技能原文的 `parse_skill` 结果与官方配方算出的面板。
"""
import pytest

from aoqi_client import resources as client_resources
from aoqi_sim.inputs import skill_entry
from aoqi_sim.sources import load_sources, template_panel

CACHE_DIR = "cache"


@pytest.fixture(scope="module")
def real_src():
    try:
        fetched = client_resources.offline_fetch(CACHE_DIR, log=lambda *args: None)
    except Exception as exc:                                  # noqa: BLE001
        pytest.skip("离线官方资源不可用（%s: %s）" % (type(exc).__name__, exc))
    return load_sources(fetched.files)


@pytest.mark.parametrize("form, base, normal_id, ultimate_id", (
    (7581, 7580, 107581, 207581),
    (7561, 7560, 107561, 207561),
    (7341, 6874, 107341, 207341),
))
def test_form_template_falls_back_and_assembles(real_src, form, base, normal_id, ultimate_id):
    """形态/皮肤回退到本体配方：面板与本体一致，技能按自己的原文解析。"""
    pet = real_src["dictionary"][str(form)]
    form_template = template_panel(real_src, form, 5, wildcard_converted=False)
    base_template = template_panel(real_src, base, 5, wildcard_converted=False)
    assert form_template["warnings"] == [], form_template["warnings"]
    assert form_template["template_key"] == base_template["template_key"]
    assert form_template["panel"] == base_template["panel"]
    assert form_template["codes"] == base_template["codes"]
    normal = skill_entry(real_src, pet.get("norSkillNo"))
    ultimate = skill_entry(real_src, pet.get("ultSkillNo"))
    assert normal["id"] == normal_id and ultimate["id"] == ultimate_id
    assert normal["multiplier"] and ultimate["multiplier"]


def test_form_7581_uses_its_own_skill_text(real_src):
    """7581 的普攻倍率来自它自己的技能原文（与本体 7580 不同），证明技能没有被本体顶掉。"""
    dictionary = real_src["dictionary"]
    form = skill_entry(real_src, dictionary["7581"].get("norSkillNo"))
    base = skill_entry(real_src, dictionary["7580"].get("norSkillNo"))
    assert form["id"] != base["id"]
    assert form["multiplier"] != base["multiplier"]
