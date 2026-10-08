"""测试用的战斗输入构造工具（合成数据）。"""


def make_unit(team, fid, slot, hp=1000, pa=600, ma=100, pd=100, md=100, speed=100,
              normal=1.0, ultimate=2.0, start_vigour=0, job=None, **extra):
    unit = {
        "uid": "%d:%s" % (team, fid), "team": team, "fighter_id": fid, "race_id": 1,
        "name": "单位%s" % fid, "slot": slot,
        "panel": {"生命": hp, "速度": speed, "超物攻": pa, "超魔攻": ma, "超物防": pd, "超魔防": md,
                  "暴击率": 0.0, "防暴率": 0.0, "格挡率": 0.0, "破击率": 0.0, "起始气势": start_vigour},
        "skills": {"normal": {"id": 100 + fid, "multiplier": normal},
                   "ultimate": {"id": 200 + fid, "multiplier": ultimate}},
        "relation": None, "plugins": [], "tags": [], "initial": None,
    }
    if job is not None:
        unit["job"] = job
    unit.update(extra)
    return unit


def make_input(units, heroes=None, **scene):
    sc = {"seed": 0, "max_rounds": 20, "challenger": 0, "plugins": {"0": [], "1": []},
          "rules": {}, "lineup": None, "resources": {"0": {}, "1": {}},
          "formation_affix": {"0": 0, "1": 0}, "stop_on_unsupported": False}
    sc.update(scene)
    return {"version": 1, "units": units, "heroes": heroes or {"0": None, "1": None},
            "scene": sc, "sources": {}}
