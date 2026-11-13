# -*- coding: utf-8 -*-
"""精灵试用自动跑批工具（修复规格 2026-10-25 之后）。

模块划分（与原规格 `docs/research/2026-10-24-精灵试用自动跑批工具规格.md`、
修复规格 `docs/superpowers/specs/2026-10-25-精灵试用自动跑批修复-design.md` 对应）：

- `batch`：实验批次文件解析与校验（含白板声明、特殊加成/养成方案声明与「不可见字段」防护，纯函数）；
- `precheck`：阵型代码合法性预检（薄封装 `formation_code.game_parse`）；
- `paste`：把阵型代码填进游戏输入框的三档策略（OS 调用集中在这里）；
- `ui_trial`：精灵试用界面的坐标与状态探针（**占位，待真机校准**）；
- `bonus`：开打前按实验勾选「特殊加成」并逐项读回核对；
- `cultivation`：开打前把每只精灵的养成切成指定方案页签与养成页签，逐格读像素核对；
  切不到（面板打不开 / 页签状态不对）时默认留痕警告后按「超完美」继续（主人 2026-11-13），
  兜底时先无条件关一次面板防模态吞点击；`--cultivation-strict` 或批次 `cultivation_strict`
  可退回旧严格失败行为；
- `verify`：战报核对（双方阵容、英雄技、白板开战生命；成功判定的唯一依据，纯函数）；
- `runner`：单场编排与批跑（核对通过才算成功、按失败类型停批、写清单；单场计时
  `timing`、两种停抓包方式、可选「跳过」）；
- `system`：防睡眠与锁屏检测（ctypes 封装，非 Windows 或异常时安全降级）；
- `run_batch`：命令行入口（加载图鉴、确认人工设定、防睡眠、清场、中文汇总；
  `--capture-stop`/`--capture-seconds`/`--skip-battle`/`--debug-skip-import`）；
- `manual_check`：真机单步核对（`state`/`goto`/`import`/`skip`/`bonus*`/`cultivation`/`import-loop`）；
- `br_timing`：从 pcapng 里算战报消息的到达时机（M2 实测战报是开战下发还是打完下发）。

界面驱动部分（点击序列、坐标、探针）靠实机校准；纯逻辑（批次解析、白板校验、
战报核对、停批策略、清单）有合成数据测试。真实校准与 spike 由后续里程碑在真机上完成。
"""
