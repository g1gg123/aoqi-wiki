@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0..\.."
if not exist capture mkdir capture
echo ==== 5 人试点（管理员，无交互）==== > capture\pilot-log.txt
python tools\arena_rank\rank_capture.py check >> capture\pilot-log.txt 2>&1
python tools\arena_rank\rank_capture.py auto --mode arena --field classic --zone 1 --top 5 --out capture\ --parse --raw-dir capture\raw-messages --no-prompt --start-delay 5 >> capture\pilot-log.txt 2>&1
echo PILOT_EXIT=%ERRORLEVEL% >> capture\pilot-log.txt
