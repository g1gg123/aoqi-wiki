@echo off
chcp 65001 >nul
setlocal

rem ================================================================
rem  界面指纹校准（自动请求管理员权限，跑完停住不闪退）
rem  用法：双击本文件 -> 按提示输入要校准的界面（直接回车 = lobby）
rem        也可以在命令行带参数：calibrate_states_run.cmd arena_detail
rem  日志：<工作树>\capture\calibrate-log.txt
rem ================================================================

set STATE=%1
if not "%STATE%"=="" goto have_state

echo.
echo 先让游戏停到要校准的那个界面，再继续。
echo 可选：lobby  arena  arena_rank  arena_detail  arena_defend  arena_more
echo       paiwei_main  paiwei_rank  paiwei_defend
set /p STATE=要校准哪个界面？（直接回车 = lobby）：
if "%STATE%"=="" set STATE=lobby
:have_state

rem 不是管理员就通过 UAC 重新以管理员身份启动自己（把状态名带过去）
net session >nul 2>&1
if errorlevel 1 (
    echo 需要管理员权限（取窗口像素用 PrintWindow）。正在请求提权，请在弹窗里点「是」……
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%STATE%' -Verb RunAs" >nul 2>&1
    if errorlevel 1 (
        echo.
        echo 提权失败或被取消。请改为：右键本文件 -^> 以管理员身份运行。
        pause
    )
    exit /b
)

cd /d "%~dp0..\.."
if not exist capture mkdir capture
set LOG=%CD%\capture\calibrate-log.txt

echo ============================================================
echo  界面指纹校准：%STATE%
echo  工作目录：%CD%
echo  日志文件：%LOG%
echo ============================================================
echo 请确认游戏已停到该界面，窗口不要最小化。
echo 校准会把新指纹写进 tools\arena_rank\state_probes.json。
echo.

set PYTHONUNBUFFERED=1
set PYTHONIOENCODING=utf-8

(
  echo ==== 环境 ====
  where python
  python --version
  echo.
  echo ==== 校准 %STATE% ====
  python tools\arena_rank\calibrate_states.py %STATE%
) > "%LOG%" 2>&1
set CODE=%ERRORLEVEL%
>> "%LOG%" echo ==== 退出码 %CODE% ====

echo ------- 运行日志（同时保存在 %LOG%）-------
type "%LOG%"
echo ------------------------------------------------
echo.
if "%CODE%"=="0" (
    echo 成功：已写入新指纹。
) else (
    echo 没校准成功（退出码 %CODE%），原因见上面的日志。
    echo 常见原因：游戏不在该界面被防呆拦住、窗口最小化、或内容区不是 960x560。
)
echo.
echo 按任意键关闭窗口……
pause >nul