@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title 公众号研究台 · 一键安装

rem 优先用 Python 启动器 py -3，其次用 PATH 里的 python；都要求 3.10+
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 goto try_python
py -3 install.py %*
set "RC=%ERRORLEVEL%"
goto done

:try_python
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 goto no_python
python install.py %*
set "RC=%ERRORLEVEL%"
goto done

:no_python
echo.
echo [提示] 没有找到可用的 Python 3.10+。
echo        可能是未安装、版本低于 3.10，或安装时没有勾选 "Add python.exe to PATH"。
echo.
where winget >nul 2>nul
if errorlevel 1 goto manual

set "ANS="
set /p "ANS=是否尝试用 winget 自动安装 Python 3.12？[Y/n] "
if /i "%ANS%"=="n" goto manual
if /i "%ANS%"=="no" goto manual
echo.
winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto manual
echo.
echo 若上方显示安装成功：请关闭本窗口，重新双击 install.bat 继续。
pause
exit /b 0

:manual
echo 请到 https://www.python.org/downloads/windows/ 下载安装 Python 3.10 或更高版本（64 位），
echo 安装第一步务必勾选底部的 "Add python.exe to PATH"，装完后重新双击 install.bat。
echo.
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:done
echo.
if not "%RC%"=="0" (
  echo [提示] 安装未完成（错误码 %RC%）。请查看上方提示，或把本窗口截图发给作者。
  pause
)
endlocal & exit /b %RC%
