# -*- coding: utf-8 -*-
"""Phase 1：多进程缓存评估器 + 模板库攻阵推荐器（MVP）。

做三件事
--------
1. **候选**：`recommend_candidates.generate_candidates` 从「本人常用阵型代码」与
   「capture/ 里 184 条排位/竞技场守阵」迁移出 50–150 套 100% 合法的攻阵；
2. **评估**：`recommend_eval` 的敌方装配缓存 + 多进程 Worker 池，两阶段（粗筛 → 精评）
   纯内存跑批，给出胜率、Wilson 95% 区间、稳定性惩罚与排序；
3. **导出**：Top-N 生成可直接导入游戏的 `AQ…LEGEND` 阵型代码，并做法定往返校验。

红线（结果里 `disclaimers` 与终端文本都会原样出现）
------------------------------------------------------
1. `模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率`
2. `星灵/星神/养成方案不随阵型代码自动同步`
"""
import datetime
import json
import os
import time

from . import arena as arena_mod
from . import lineup as lineup_mod
from . import recommend_candidates as cand_mod
from . import recommend_eval as eval_mod

#: 强制红线声明（JSON 字段 `disclaimers` 与 CLI 文本都必须原样出现）
DISCLAIMER_SIM = "模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率"
DISCLAIMER_PROGRESSION = "星灵/星神/养成方案不随阵型代码自动同步"
DISCLAIMERS = (DISCLAIMER_SIM, DISCLAIMER_PROGRESSION)

#: 默认 Worker 数上限（按核数自动取；每个 Worker 常驻约 230 MB，16 个约 3.7 GB）
MAX_WORKERS = 16


def default_workers():
    """默认并发：`min(核数 − 1, 16)`（留一个核给主进程），单核机器退回 1。

    实测这台 32 线程机器：8 个 Worker 时 standard 档约 100 s，16 个约 55–60 s。
    """
    try:
        count = os.cpu_count() or 1
    except NotImplementedError:
        count = 1
    return max(1, min(int(count) - 1, MAX_WORKERS))


# ---------------------------------------------------------------- 守阵选取

def select_opponent(capture_dir, capture_file=None, index=None, task=None, uid=None, name=None):
    """从 `capture/` 选一条守阵 → `{"opponent", "scene", "task", "meta"}`。

    - `capture_file` 给定时只读该文件（相对 `capture_dir` 的路径或文件名）；
    - 未指定 `task` / `uid` / `name` 时自动挑一条**带排位防御之力**的排位守阵
      （名次最高的那条），没有排位数据才退回竞技场；
    - `index` 是在候选守阵列表里的序号（0 起）。
    """
    directory = os.path.abspath(capture_dir)
    data = arena_mod.load(directory, name=capture_file)
    entries = []
    for item in data["tasks"]:
        if task is not None and item["key"] != task:
            continue
        for defend in item["defends"]:
            entries.append((item, defend))
    if not entries:
        raise ValueError("capture/ 里没有可用的守阵（先跑排行抓取，或用 --opponent-json 指定）")
    chosen = None
    if uid is not None:
        chosen = next((pair for pair in entries if eval_mod._as_int(pair[1].get("uid")) == int(uid)), None)
    elif name:
        chosen = next((pair for pair in entries if pair[1].get("name") == name), None)
    if chosen is None:
        ordered = sorted(entries, key=_opponent_order)
        if index is None:
            paiwei = [pair for pair in ordered
                      if pair[0]["kind"] == "paiwei"
                      and eval_mod._as_int(pair[1].get("buff_id")) in (22, 24, 25)]
            chosen = paiwei[0] if paiwei else ordered[0]
        else:
            position = int(index)
            if not 0 <= position < len(ordered):
                raise ValueError("--capture-index 超出范围：%d（共 %d 条）" % (position, len(ordered)))
            chosen = ordered[position]
    item, defend = chosen
    opponent = arena_mod.opponent_of(defend)
    return {"opponent": opponent, "scene": item["scene"], "task": item["key"],
            "task_name": item["name"], "kind": item["kind"],
            "meta": {"task": item["key"], "task_name": item["name"], "kind": item["kind"],
                     "scene": item["scene"], "uid": defend.get("uid"), "name": defend.get("name"),
                     "rank": defend.get("rank"), "buff_id": defend.get("buff_id"),
                     "capture_dir": directory, "capture_file": capture_file}}


def _opponent_order(pair):
    """自动选取顺序：排位在前、有名次的在前、名次小的在前。"""
    item, defend = pair
    rank = eval_mod._as_int(defend.get("rank"))
    buff = eval_mod._as_int(defend.get("buff_id"))
    return (0 if item["kind"] == "paiwei" else 1,
            0 if rank is not None else 1,
            rank if rank is not None else 10 ** 6,
            0 if buff in (22, 24, 25) else 1,
            str(defend.get("uid")))


# ---------------------------------------------------------------- 推荐主流程

def recommend(context=None, opponent=None, scene_name=None, capture_dir=None, capture_file=None,
              capture_index=None, task=None, uid=None, name=None, template_codes=(),
              template_file=None, preset="standard", workers=None, top=None, verify=False,
              verify_seeds=8, allow_substitute=True, affix=None, hero_priority=cand_mod.HERO_PRIORITY,
              max_candidates=None, coarse_seeds=None, fine_top_k=None, fine_seeds=None,
              seed_base=None, progress=None, log=None):
    """一站式推荐：守阵 → 候选 → 两阶段评估 → Top-N + `AQ…LEGEND` 导出。

    返回结构化报告（可直接 `json.dump`）；`progress` 是可选进度回调 `progress(text)`，
    主要给 CLI 打时间戳用。参数非法抛 ValueError（中文原因）。
    """
    log = log or (lambda *_args, **_kwargs: None)
    progress = progress or (lambda *_args, **_kwargs: None)
    started = time.perf_counter()
    params = cand_mod.resolve_params(preset, max_candidates=max_candidates, coarse_seeds=coarse_seeds,
                                     fine_top_k=fine_top_k, fine_seeds=fine_seeds,
                                     seed_base=seed_base, top=top)
    workers = default_workers() if workers is None else max(1, int(workers))
    warnings = []
    timings = {}

    if context is None:
        phase = time.perf_counter()
        progress("加载资源（离线缓存）…")
        context = eval_mod.load_context(roster_path=None)
        timings["load_resources"] = time.perf_counter() - phase
    elif "src" not in context:
        raise ValueError("context 缺少 src：请用 recommend_eval.load_context() 的返回值")

    # ---- 守阵 --------------------------------------------------------
    meta = {}
    if opponent is None:
        if not capture_dir:
            raise ValueError("需要对手守阵：capture_dir 或 opponent 至少给一个")
        selected = select_opponent(capture_dir, capture_file=capture_file, index=capture_index,
                                   task=task, uid=uid, name=name)
        opponent, meta = selected["opponent"], selected["meta"]
        scene_name = scene_name or selected["scene"]
    else:
        opponent = eval_mod.normalize_opponent(opponent)
        meta = dict(meta, kind="manual")
    scene_name = scene_name or eval_mod.DEFAULT_SCENE
    if scene_name not in lineup_mod.PVP_SCENES:
        raise ValueError("场景只能是：%s（收到 %r）"
                         % ("、".join(lineup_mod.PVP_SCENES), scene_name))
    cache = eval_mod.DefenderCache(context, opponent, scene_name)
    if affix is None:
        # 默认与守阵同款阵型加成（对称口径）：只用守阵真正注册的 0–9 值，不用另一套解析
        affix = cache.affix
        warnings.append("我方阵型加成按守阵同款 %d（对称口径；可用 --affix 覆写）" % affix)
    elif isinstance(affix, bool) or not isinstance(affix, int) or not 0 <= affix <= 9:
        raise ValueError("阵型加成应为 0–9 的整数（收到 %r）" % (affix,))
    meta.update({"scene": scene_name, "defense_buff": opponent.get("defense_buff"),
                 "unit_count": len(cache.enemy_units), "opponent_affix": cache.affix})

    # ---- 候选 --------------------------------------------------------
    phase = time.perf_counter()
    progress("生成候选（模板库 + 守阵迁移）…")
    codes, code_warnings = cand_mod.load_template_codes(template_file, template_codes, warnings)
    warnings.extend(code_warnings)
    with eval_mod.memoized_registry():        # 图鉴索引只重建一次（见 memoized_registry 说明）
        candidates, cand_stats = cand_mod.generate_candidates(
            context["src"], context["roster"], capture_dir=capture_dir, opponent=opponent,
            template_codes=codes, max_candidates=params["max_candidates"],
            allow_substitute=allow_substitute, hero_priority=hero_priority, log=log,
            scene_name=scene_name)
    timings["candidates"] = time.perf_counter() - phase
    if not candidates:
        return _empty_report(meta, params, cand_stats, warnings, started, workers, cache=cache,
                             scene_name=scene_name, affix=affix)
    progress("候选 %d 套（模板 %d / 守阵 %d），开始粗筛…"
             % (len(candidates), cand_stats.get("source_a", 0), cand_stats.get("source_b", 0)))

    # ---- 两阶段评估 ---------------------------------------------------
    stage1_seeds, stage2_seeds = cand_mod.seeds_of(params)
    config = eval_mod.worker_config(cache_dir=context.get("cache_dir"),
                                    program_dir=context.get("program_dir"),
                                    roster_path=context.get("roster_path"), opponent=opponent,
                                    scene_name=scene_name, affix=affix,
                                    offline=context.get("offline", True))
    runs_by_index = {}
    workers_seen = {}
    finalists = []
    verify_report = None
    phase = time.perf_counter()
    with eval_mod.JobRunner(config, workers) as runner:
        runner.use_context(context, cache)
        jobs = [{"index": index, "code": candidate["code"], "affix": affix, "seeds": stage1_seeds}
                for index, candidate in enumerate(candidates)]
        for reply in runner.run(jobs):
            runs_by_index[reply["index"]] = list(reply["runs"])
            _note_worker(reply.get("worker") or {}, workers_seen)
        timings["coarse"] = time.perf_counter() - phase
        coarse_rows = eval_mod.sort_rows(_build_rows(candidates, runs_by_index, affix=affix))
        finalists = coarse_rows[:params["fine_top_k"]]
        phase = time.perf_counter()
        if stage2_seeds and finalists:
            progress("粗筛 %.1f s，晋级 %d 套精评到 %d 种子…"
                     % (timings["coarse"], len(finalists), params["fine_seeds"]))
            jobs = [{"index": row["index"], "code": row["code"], "affix": affix,
                     "seeds": stage2_seeds} for row in finalists]
            for reply in runner.run(jobs):
                runs_by_index[reply["index"]].extend(reply["runs"])
                _note_worker(reply.get("worker") or {}, workers_seen)
        timings["fine"] = time.perf_counter() - phase

        rows = eval_mod.sort_rows(_build_rows(candidates, runs_by_index, affix=affix))
        finalist_index = set(row["index"] for row in finalists)
        ranked_final = [row for row in rows if row["index"] in finalist_index]
        displayed = ranked_final or rows
        top_rows = displayed[:params["top"]]
        phase = time.perf_counter()
        export = _export_codes(top_rows)
        timings["export"] = time.perf_counter() - phase
        if verify and top_rows:
            phase = time.perf_counter()
            progress("复验 Top-%d（pvp_input 合法性 + 阵型代码往返）…" % len(top_rows))
            verify_report = verify_top(top_rows, runner, seeds=(stage1_seeds + stage2_seeds)[:verify_seeds])
            timings["verify"] = time.perf_counter() - phase
        if runner.in_process:
            _note_worker(eval_mod.worker_state() or {}, workers_seen)
    timings["total"] = time.perf_counter() - started

    report = {
        "ok": True,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "scene": scene_name,
        "params": dict(params, workers=workers, affix=affix),
        "opponent": cache.summary(),
        "meta": meta,
        "candidates": cand_stats,
        "evaluation": {
            "coarse": {"seeds": stage1_seeds, "candidates": len(candidates),
                       "seconds": round(timings.get("coarse") or 0.0, 3)},
            "fine": {"seeds": stage2_seeds, "top_k": len(finalists),
                     "two_stage_seeds": stage1_seeds + stage2_seeds,
                     "seconds": round(timings.get("fine") or 0.0, 3)},
            "workers": workers, "worker_processes": len(workers_seen),
            "resource_loads": sum(1 for item in workers_seen.values() if item.get("resource_loads")),
            "defender_builds": sum(1 for item in workers_seen.values() if item.get("defender_builds")),
            "candidates_built": sum(int(item.get("candidates_built") or 0)
                                    for item in workers_seen.values()),
            "seconds": dict((key, round(value, 3)) for key, value in timings.items()),
        },
        "rows": [public_row(row) for row in displayed],
        "top": [public_row(row) for row in top_rows],
        "coarse_only": [public_row(row) for row in rows if row["index"] not in finalist_index],
        "export": export,
        "verify": verify_report,
        "disclaimers": list(DISCLAIMERS),
        "warnings": warnings + list(cand_stats.get("warnings") or ()),
        "timings": dict((key, round(value, 3)) for key, value in timings.items()),
    }
    return report


def _note_worker(stats, seen):
    """按进程号记一次 Worker 状态（资源加载/敌方装配次数按**进程**算，不按回包数）。"""
    pid = stats.get("pid")
    if pid is None:
        return
    seen[pid] = stats


def _build_rows(candidates, runs_by_index, affix=None):
    """候选 + 逐场结果 → 待排序的行（index/code/source/label/stats/…；不写 `rank`）。

    `affix` 是本次评估**实际生效**的我方阵型加成：候选自身没指定（`None`）时就是它。
    行里必须写生效值，否则复验（`verify_top`）会拿 `None` 落回守阵加成，与评估口径不一致。
    """
    rows = []
    for index, candidate in enumerate(candidates):
        runs = runs_by_index.get(index)
        if not runs:
            continue
        stats = eval_mod.aggregate_runs(runs)
        effective_affix = candidate["affix"] if candidate["affix"] is not None else affix
        rows.append({"index": index, "candidate": candidate, "code": candidate["code"],
                     "signature": candidate["signature"], "source": candidate["source"],
                     "label": candidate["label"], "affix": effective_affix,
                     "warnings": list(candidate.get("warnings") or ()),
                     "lineup": candidate.get("lineup"), "meta": candidate.get("meta") or {},
                     "roundtrip_ok": candidate.get("roundtrip_ok", True),
                     "stats": stats, "stability": stats["stability_penalty"],
                     "rank_score": stats["rank_score"], "seeds": list(stats.get("seeds") or ()),
                     "runs": len(runs)})
    return rows


def public_row(row):
    """行 → 可 JSON 序列化的公开结构（去掉内部 decoded/实例对象）。"""
    stats = row.get("stats") or {}
    lineup = row.get("lineup") or {}
    return {
        "rank": row.get("rank"),
        "label": row.get("label"),
        "source": row.get("source"),
        "affix": row.get("affix"),
        "code": row.get("code"),
        "formation_code": row.get("code"),
        "code_roundtrip_ok": bool(row.get("roundtrip_ok")),
        "signature": row.get("signature"),
        "meta": row.get("meta") or {},
        "stats": dict((key, value) for key, value in stats.items() if key != "stability_penalty"),
        "win_rate": stats.get("win_rate"),
        "wilson_lower": stats.get("wilson_lower"),
        "wilson_upper": stats.get("wilson_upper"),
        "wilson": [stats.get("wilson_lower"), stats.get("wilson_upper")],
        "rank_score": row.get("rank_score"),
        "avg_rounds": stats.get("avg_rounds"),
        "avg_alive": stats.get("avg_alive"),
        "errors": stats.get("errors"),
        "max_round_rate": stats.get("max_round_rate"),
        "unsupported_avg": stats.get("unsupported_avg"),
        "stability_penalty": stats.get("stability_penalty"),
        "total": stats.get("total"), "wins": stats.get("wins"),
        "seeds": row.get("seeds"),
        "lineup": {"mains": lineup.get("mains"), "links": lineup.get("links"),
                   "hero": lineup.get("hero"), "psychic": lineup.get("psychic"),
                   "transforms": lineup.get("transforms")},
        "warnings": row.get("warnings") or (),
    }


def _export_codes(rows):
    """Top-N 的 `AQ…LEGEND` 导出与往返校验统计。"""
    exported = []
    for row in rows:
        code = row.get("code")
        ok = bool(row.get("roundtrip_ok")) if code else False
        if code and not ok:
            ok = cand_mod.roundtrip_ok(code)
        exported.append({"rank": row.get("rank"), "label": row.get("label"), "formation_code": code,
                         "code_roundtrip_ok": ok})
    return {"count": len(exported), "roundtrip_ok": sum(1 for item in exported if item["code_roundtrip_ok"]),
            "items": exported}


def verify_top(rows, runner, seeds=()):
    """独立复验 Top-N：完整 `lineup.pvp_input` 装配 + `formation_code` 往返，逐场对比缓存路径。

    与评估走同一个 `JobRunner`（多进程时并行复验）：每套候选在 Worker 里把两条口径各装配一遍，
    逐场比较**胜负、回合数、我方存活数、sources.defense_buff**。

    返回 `{"checked", "pvp_input_ok", "code_roundtrip_ok", "outcome_match", "mismatches", "errors"}`。
    """
    jobs = [{"index": row.get("index"), "label": row.get("label"), "code": row.get("code"),
             "affix": row.get("affix"), "seeds": list(seeds)} for row in rows if row.get("code")]
    report = {"checked": len(rows), "pvp_input_ok": 0, "code_roundtrip_ok": 0, "outcome_match": 0,
              "seeds": list(seeds), "affix": None, "mismatches": [], "errors": []}
    for reply in runner.run(jobs, target=eval_mod.worker_verify):
        if report["affix"] is None and reply.get("affix") is not None:
            report["affix"] = reply["affix"]
        report["code_roundtrip_ok"] += 1 if reply.get("roundtrip_ok") else 0
        report["pvp_input_ok"] += 1 if reply.get("pvp_input_ok") else 0
        if reply.get("error"):
            report["errors"].append("%s：%s" % (reply.get("label"), reply["error"]))
            continue
        if reply.get("mismatch") is None:
            report["outcome_match"] += 1
        else:
            report["mismatches"].append(dict(reply["mismatch"], label=reply.get("label")))
    total = len(rows) or 1
    report["pvp_input_ok_rate"] = float(report["pvp_input_ok"]) / total
    report["outcome_match_rate"] = float(report["outcome_match"]) / total
    report["all_ok"] = bool(report["errors"] == [] and report["mismatches"] == []
                            and report["pvp_input_ok"] == len(rows)
                            and report["code_roundtrip_ok"] == len(rows)
                            and report["outcome_match"] == len(rows))
    return report


def _empty_report(meta, params, cand_stats, warnings, started, workers, cache=None,
                  scene_name=None, affix=None):
    """没有合法候选时的空报告：字段形状与正常报告一致，终端照常打印红线声明。"""
    return {"ok": False, "error": "没有生成任何合法候选",
            "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "scene": scene_name,
            "params": dict(params, workers=workers, affix=affix), "meta": meta,
            "opponent": cache.summary() if cache is not None else {},
            "candidates": cand_stats,
            "rows": [], "top": [], "coarse_only": [],
            "evaluation": {"coarse": {}, "fine": {}, "workers": workers, "worker_processes": 0},
            "export": {"count": 0, "roundtrip_ok": 0, "items": []},
            "verify": None, "disclaimers": list(DISCLAIMERS),
            "warnings": warnings + list(cand_stats.get("warnings") or ()),
            "timings": {"candidates": round((cand_stats.get("seconds") or 0.0), 3),
                        "total": round(time.perf_counter() - started, 3)}}


# ---------------------------------------------------------------- 终端输出

DIVIDER = "=" * 78


def format_report(report, top=None):
    """报告 → 终端文本（含守阵摘要、候选统计、耗时、Top-N 表与两条强制红线声明）。"""
    lines = [DIVIDER, "Phase 1 攻阵推荐（模拟参考）", DIVIDER]
    opponent_meta = report.get("meta") or {}
    opponent = report.get("opponent") or {}
    scene = report.get("scene")
    buff_text = _defense_buff_text(opponent.get("defense_buff"),
                                   opponent.get("defense_buff_name"), opponent.get("uid"))
    lines.append("守阵：%s（uid %s）  场景：%s  防御之力：%s"
                 % (opponent.get("name") or opponent_meta.get("name") or "?",
                    opponent.get("uid") or opponent_meta.get("uid"), scene, buff_text))
    lines.append("守阵来源：%s  %s" % (opponent_meta.get("task_name") or opponent_meta.get("kind") or "-",
                                     ("名次 %s" % opponent_meta["rank"])
                                     if opponent_meta.get("rank") is not None else "无名次"))
    lines.append("守阵单位 %d 只；敌方阵型加成 %s；我方阵型加成 %s"
                 % (opponent.get("unit_count") or 0, opponent.get("affix"),
                    (report.get("params") or {}).get("affix")))
    candidates = report.get("candidates") or {}
    lines.append("候选：%d 套（本人模板 %d / 守阵迁移 %d；去重 %d、跳过 %d、替换 %d）"
                 % (candidates.get("count") or 0, candidates.get("source_a") or 0,
                    candidates.get("source_b") or 0, candidates.get("deduped") or 0,
                    candidates.get("skipped") or 0, candidates.get("substitutions") or 0))
    if candidates.get("skipped_reasons"):
        reasons = sorted((candidates.get("skipped_reasons") or {}).items(),
                         key=lambda item: -item[1])[:4]
        lines.append("  跳过原因：" + "；".join("%s×%d" % (key, value) for key, value in reasons))
    evaluation = report.get("evaluation") or {}
    coarse = evaluation.get("coarse") or {}
    fine = evaluation.get("fine") or {}
    if coarse:
        lines.append("粗筛：%s 套 × %d 种子（%.1f s）  精评：Top %s 套 × %d 种子（%.1f s）"
                     % (coarse.get("candidates"), len(coarse.get("seeds") or ()),
                        coarse.get("seconds") or 0.0, fine.get("top_k") or 0,
                        len(fine.get("two_stage_seeds") or ()), fine.get("seconds") or 0.0))
        lines.append("总耗时 %.1f s（候选生成 %.1f s、导出 %.1f s%s）  workers=%s（%s 个进程，"
                     "资源加载各 1 次、敌方装配各 1 次）"
                     % ((report.get("timings") or {}).get("total") or 0.0,
                        (report.get("timings") or {}).get("candidates") or 0.0,
                        (report.get("timings") or {}).get("export") or 0.0,
                        ("、复验 %.1f s" % ((report.get("timings") or {}).get("verify") or 0.0))
                        if (report.get("timings") or {}).get("verify") is not None else "",
                        (report.get("params") or {}).get("workers"),
                        evaluation.get("worker_processes") or 1))
    elif report.get("error"):
        lines.append("结果：%s" % report["error"])
        lines.append("总耗时 %.1f s  workers=%s"
                     % ((report.get("timings") or {}).get("total") or 0.0,
                        (report.get("params") or {}).get("workers")))
    lines.append("")
    rows = report.get("top") or []
    if top is not None:
        rows = rows[:int(top)]
    if not rows:
        lines.append("（没有可展示的推荐结果）")
    else:
        lines.append("%-3s %-26s %6s %-20s %7s %6s %5s %4s %s"
                     % ("#", "来源", "胜率", "Wilson 95% 区间", "rank分", "回合", "存活", "错", "阵型代码"))
        for row in rows:
            lines.append("%-3s %-26s %6s %-20s %7s %6s %5s %4s %s"
                         % (row.get("rank"), _short(row.get("label"), 26),
                            "%.0f%%" % (100.0 * (row.get("win_rate") or 0.0)),
                            "[%.3f, %.3f]" % (row.get("wilson_lower") or 0.0,
                                              row.get("wilson_upper") or 0.0),
                            "%.3f" % (row.get("rank_score") or 0.0),
                            _fmt(row.get("avg_rounds"), "%.1f"),
                            _fmt(row.get("avg_alive"), "%.1f"),
                            row.get("errors") or 0,
                            row.get("formation_code") or ""))
            penalty = row.get("stability_penalty") or {}
            notes = []
            if penalty.get("error"):
                notes.append("报错惩罚 %.2f" % penalty["error"])
            if penalty.get("unsupported"):
                notes.append("未支持机制惩罚 %.2f（场均 %.1f 条）"
                             % (penalty["unsupported"], row.get("unsupported_avg") or 0.0))
            if penalty.get("max_round"):
                notes.append("僵局惩罚 %.2f（打满 %.0f%%）"
                             % (penalty["max_round"], 100.0 * (row.get("max_round_rate") or 0.0)))
            if notes:
                lines.append("    " + "；".join(notes))
    verify = report.get("verify")
    if verify:
        lines.append("")
        lines.append("复验：pvp_input 合法 %d/%d、阵型代码往返 %d/%d、逐场一致 %d/%d%s"
                     % (verify.get("pvp_input_ok"), verify.get("checked"),
                        verify.get("code_roundtrip_ok"), verify.get("checked"),
                        verify.get("outcome_match"), verify.get("checked"),
                        "（全部通过）" if verify.get("all_ok") else "（有失败，详见 JSON 报告）"))
    lines.append("")
    for warning in report.get("warnings") or ():
        lines.append("提示：" + str(warning))
    if report.get("warnings"):
        lines.append("")
    lines.append(DIVIDER)
    for text in report.get("disclaimers") or DISCLAIMERS:
        lines.append("声明：" + text)
    lines.append(DIVIDER)
    return "\n".join(lines)


def _defense_buff_text(buff_id, name=None, uid=None):
    """防御之力展示串：`25（多职协同）`；没记录写「未记录」；竞技场守阵没有这个概念。"""
    if buff_id is None and name is None:
        if uid is None:
            return "未记录"
        return "无（竞技场守阵没有这个概念／或旧数据未记录）"
    return ("%s（%s）" % (buff_id, name)) if name else ("%s 号" % buff_id)


def _short(text, width):
    text = str(text or "")
    return text if len(text) <= width else text[:width - 1] + "…"


def _fmt(value, template):
    return template % value if isinstance(value, (int, float)) else "-"


def write_report(report, path):
    """把报告写成 JSON（UTF-8、不转义中文）；父目录不存在时创建。"""
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, default=str)
    return path
