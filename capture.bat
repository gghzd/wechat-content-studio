@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python

echo [错误] 未找到 Python 3.10+。请先从 https://www.python.org/downloads/ 安装，安装时勾选 "Add python.exe to PATH"。
pause
exit /b 1

:use_py
py -3 capture.py %*
goto done

:use_python
python capture.py %*
goto done

:done
if errorlevel 1 pause
endlocal
