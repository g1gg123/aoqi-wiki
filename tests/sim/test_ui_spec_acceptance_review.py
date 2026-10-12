"""验收回归：最终装备来源、超限草稿与携带实例。"""
import pytest

from aoqi_client.formation_code import encode
from aoqi_sim import lineup, scheme
from aoqi_sim.webserver import _unit_preview
from tests.sim.test_astrolabe_quota import CODE3, CODE4, CODE5, _Sim, extras_of, quota_src, segs_of
from tests.sim.test_inputs import roster_pet
from tests.sim.test_lineup import opponent, raw


def test_over_limit_draft_returns_effective_equipment_and_scheme():
    src = quota_src()
    result = _unit_preview(_Sim(src), {"extras": extras_of(src, CODE4)}, "6982")
    assert result["valid"] is False
    assert result["astrolabe_quota"]["used"] == 4
    assert len([x for x in result["equipment"]["astrolabe"] if x["counted"]]) == 4
    assert scheme.scheme_codes(result["scheme"], {})["astrolabe"] == CODE4


def test_exclusive_equipment_flag_matches_quota_classification():
    src = quota_src()
    result = _unit_preview(_Sim(src), {}, "6982")
    exclusive_ids = {x["id"] for x in result["astrolabe_quota"]["stars"] if x["exclusive"]}
    assert exclusive_ids
    assert {x["id"] for x in result["equipment"]["astrolabe"] if x["exclusive"]} == exclusive_ids


def test_invalid_pvp_extras_are_left_for_structural_validation():
    src, code, roster = linked_setup(CODE3, CODE3)
    # 结构错误由 validate_pvp_left 给中文原因；前置来源检查不能先抛 AttributeError。
    lineup._validate_decoded_formation(src, code, roster, extras={"p0": ["invalid"]})


def linked_setup(owner_code, linked_code):
    src = quota_src()
    owner, linked = roster_pet(1, 6982), roster_pet(2, 7577)
    owner["raw"]["astrolabe"] = owner_code
    linked["raw"]["astrolabe"] = linked_code
    code = encode({"v": 0, "sc": {}, "ps": [
        {"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 7577}}]})
    return src, code, {"pets": [owner, linked]}


def test_pvp_carried_instance_inherited_equipment_is_checked():
    src, code, roster = linked_setup(CODE3, CODE5)
    errors = lineup._validate_decoded_formation(src, code, roster)
    assert any("7577" in message and "5/3" in message for message in errors), errors


def test_pvp_owner_scheme_uses_owner_extras_key():
    src, code, roster = linked_setup(CODE5, CODE3)
    extras = {"p0": {"schemes": [{"astrolabe": segs_of(src, CODE3)}]}}
    assert lineup._validate_decoded_formation(src, code, roster, extras=extras) == []


def test_inherited_template_rejects_illegal_position_and_duplicate():
    src = quota_src(CODE3.replace("357:1:1", "420:1:1"))
    with pytest.raises(lineup.LineupError) as exc:
        _unit_preview(_Sim(src), {}, "6982")
    assert any("不属于该位置" in message for message in exc.value.details)


def test_inherited_pvp_source_rejects_illegal_position():
    src, code, roster = linked_setup(CODE3.replace("357:1:1", "420:1:1"), CODE3)
    errors = lineup._validate_decoded_formation(src, code, roster)
    assert any("不属于该位置" in message for message in errors), errors


def test_mixed_valid_and_malformed_encoding_is_not_partially_accepted():
    src = quota_src()
    quota = scheme.astrolabe_quota_from_code(CODE3 + "|bad:1", src, 6982, src["cfg"])
    assert quota.get("unparsed") and quota["errors"]


def test_pvp_opponent_over_limit_cannot_start_simulation():
    src = quota_src()
    mine = roster_pet(1, 6982)
    mine["raw"]["astrolabe"] = CODE3
    code = encode({"v": 0, "sc": {}, "ps": [{"p": 0, "r": 6982}]})
    enemy = opponent("11#0#0#0#0#0#0#0#0", [raw(11, astrolabe=CODE5)])
    with pytest.raises(lineup.LineupError) as exc:
        lineup.pvp_input(src, code, {"pets": [mine]}, enemy, "经典竞技场", {}, {})
    assert any("右阵" in message and "5/3" in message for message in exc.value.details)


def test_readonly_opponent_draft_still_reports_enforced_limit():
    from aoqi_sim.webserver import _quota_draft_response

    src = quota_src()
    result = _quota_draft_response(_Sim(src), src, 6982, {"astrolabe": CODE5}, {}, [],
                                   1, 0, "main", "竞技场", 6982, 11, [], read_only=True)
    assert result["valid"] is False and result["read_only"] is True
    assert result["quota_enforced"] is True


@pytest.mark.parametrize("astro", [CODE5, CODE3])
def test_preview_display_base_job_excludes_special_code_suffix(astro):
    src = quota_src(astro)
    src["dictionary"]["6982"]["job"] = "42,31"
    result = _unit_preview(_Sim(src), {}, "6982")
    assert result["base_job"] == "神速"


def test_catalog_display_base_job_excludes_special_code_suffix():
    from aoqi_sim.webserver import _catalog

    src = quota_src()
    src["dictionary"]["6982"]["job"] = "42,31"
    row = _catalog(_Sim(src), {"race": "6982"})["pets"][0]
    assert row["base_job"] == "神速" and row["base_job_known"] is True
