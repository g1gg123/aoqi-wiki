@echo off
chcp 65001 >nul
setlocal

rem ================================================================
rem  巡游拍照：走一遍竞技场/排位赛，把每个界面截图存到 tmp\arena-shots
rem  用途：界面改版后界面指纹大面积失效时，一次性把界面拍下来重建指纹
rem  用法：双击本文件 -> UAC 点「是」-> 游戏要先停在大厅（主页）
rem  日志：<工作树>\capture\shot-states-log.txt
rem ================================================================

net session >nul 2>&1
if errorlevel 1 (
    echo 需要管理员权限（取窗口像素用 PrintWindow）。正在请求提权，请在弹窗里点「是」……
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
if not exist tmp\arena-shots mkdir tmp\arena-shots
set LOG=%CD%\capture\shot-states-log.txt

echo ============================================================
echo  巡游拍照（管理员）
echo  工作目录：%CD%
echo  截图目录：%CD%\tmp\arena-shots
echo  日志文件：%LOG%
echo ============================================================
echo 请确认游戏已登录、停在大厅（主页），窗口不要最小化。
echo 过程约 1~2 分钟：会自己点进竞技场/排位赛，每到一个界面拍 2 张。
echo 期间不要动游戏窗口；在本窗口按 ESC 可以中止当前阶段。
echo.

set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8

(
  echo ==== 环境 ====
  where python
  python --version
  echo.
  echo ==== 竞技场 top5 巡游 ====
  python tools\arena_rank\rank_capture.py auto --mode arena --field classic --zone 1 --top 5 --out capture\ --no-prompt --start-delay 8 --no-verify --shot-dir tmp\arena-shots
) > "%LOG%" 2>&1

echo ------- 竞技场巡游日志 -------
type "%LOG%"
echo ------------------------------------------------
echo.
echo 竞技场拍完了。请把游戏切回大厅（主页），然后按任意键继续拍排位赛……
pause >nul

(
  echo.
  echo ==== 排位赛 top5 巡游 ====
  python tools\arena_rank\rank_capture.py auto --mode paiwei --top 5 --out capture\ --no-prompt --start-delay 8 --no-verify --shot-dir tmp\arena-shots
) >> "%LOG%" 2>&1

echo ------- 排位赛巡游日志 -------
type "%LOG%"
echo ------------------------------------------------
echo.
echo 拍到的界面：
dir /b "tmp\arena-shots\*.bmp" 2>nul
echo.
echo 按任意键关闭窗口……
pause >nul