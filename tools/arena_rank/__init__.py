# -*- coding: utf-8 -*-
"""排行榜 / 守阵数据抓取工具（调研交付物，2026-10-17；脚本收尾 2026-10-18）。

模块划分：
- win32：窗口定位、客户区坐标点击（SendInput）、窗口截图（BMP）。
- macro：按 JSON 点击序列自动点击，支持 ESC 中止与截图。
- calibrate：交互式记录客户区坐标，生成点击序列用到的点位。
- capture：管理员权限下用 pktmon 抓游戏端口（8000/8001）的流量。
- parse：从 pcapng 下行明文消息里提取竞技场/排位排行榜与守阵数据。
- sweep：扫榜点击计划（竞技场单战区前 50 / 排位赛前 100；也支持只点指定名次）。
- sweep_all：一键跑 6 个战区 + 排位赛。
- rank_capture：编排（check / listen / auto / auto --ranks / sweep），解析结果写 job 与 source。
- fill_missing：按已有数据补缺失名次，合并成 capture/arena-merged.json。
- run_job：被查看器网页提权启动的任务包装器（状态文件 + 实时日志，供页面轮询）。
- mem_*：免管理员的内存采集备选方案（实验性）。

仅用于本机被动抓包 + 模拟鼠标点击，不修改游戏、不伪造请求。
"""
