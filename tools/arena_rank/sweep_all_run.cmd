@echo off
chcp 65001 >nul
setlocal

rem ================================================================
rem  排行榜守阵抓取 - 全量（自动请求管理员权限）
rem  用法：双击本文件 -> UAC 弹窗点「是」-> 自动在管理员窗口里运行
rem  日志：<工作树>\capture\sweep-all-log.txt   数据：<工作树>\capture\
rem ================================================================

net session >nul 2>&1
if errorlevel 1 (
    echo 需要管理员权限（抓包用 pktmon）。正在请求提权，请在弹窗里点「是」……
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" >nul 2>&1
    if errorlevel 1 (
        echo.
        echo 提权失败或被取消。请改为：右键本文件 -^> 以管理员身份运行。
        pause
    )
    exit /b
)

cd /d "%~dp0..\.."
if not exist capture mkdir capture
set LOG=%CD%\capture\sweep-all-log.txt

echo ============================================================
echo  排行榜守阵抓取 - 全量（管理员）
echo  工作目录：%CD%
echo  日志文件：%LOG%
echo  数据目录：%CD%\capture
echo ============================================================
echo 扫：经典竞技场 3 战区前50 + 传奇竞技场 3 战区前50 + 排位赛前100
echo 约 35~50 分钟，全程后台点击（不抢前台，可继续用电脑）。
echo 请确认：Air奥奇传说 / My登录器 已登录、停在大厅（主页），窗口不要最小化。
echo (Tip: restart the game launcher first for a fresh session - cached rank lists may skip 16_24_O.)
echo (Extra args supported: e.g. --title Air奥奇传说 --foreground --assume-lobby)
echo (Progress: double-click tools\arena_rank\watch_log.cmd (or sweep-all-log.txt); Ctrl+C to quit.)
echo.

rem 日志实时写入（python 默认块缓冲，重定向到文件时看不到进度）；显式 UTF-8，避免中文乱码
set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8

(
  echo ==== 环境 ====
  where python
  python --version
  echo.
  echo ==== 计划预览 ====
  python tools\arena_rank\sweep_all.py --dry-run
  echo.
  echo ==== 全量抓取 ====
  python tools\arena_rank\sweep_all.py --out capture\ %*
  echo ==== 退出码 %ERRORLEVEL% ====
) > "%LOG%" 2>&1

echo ------- 运行日志（同时保存在 %LOG%）-------
type "%LOG%"
echo ------------------------------------------------
echo.
echo 数据目录：%CD%\capture
dir /b "capture\*rank-data.json" 2>nul
if errorlevel 1 echo （没有生成数据文件，请把上面的日志发给开发者）
echo.
echo 按任意键关闭窗口……
pause >nul
