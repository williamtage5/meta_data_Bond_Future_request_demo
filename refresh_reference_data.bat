@echo off
setlocal
set "PYTHONUTF8=1"
pushd "%~dp0" || exit /b 1
if defined REFERENCE_DATA_PYTHON (
    set "refresh_python=%REFERENCE_DATA_PYTHON%"
    goto check_configured_python
)
set "refresh_python=%~dp0.venv\Scripts\python.exe"
call :check_dependencies
if not errorlevel 1 goto refresh
set "refresh_python=python"
call :check_dependencies
if not errorlevel 1 goto refresh
set "refresh_python=%ProgramData%\Anaconda3\python.exe"
call :check_dependencies
if not errorlevel 1 goto refresh
echo No Python environment has all the refresh dependencies.
echo Set REFERENCE_DATA_PYTHON to a Python executable with the project dependencies installed.
goto failed_setup

:check_configured_python
"%refresh_python%" -c "import dolphindb, pandas, socks, yaml; from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')"
if not errorlevel 1 goto refresh
echo The Python environment set by REFERENCE_DATA_PYTHON is unavailable or incomplete.
goto failed_setup

:refresh
echo Refreshing reference data through EasyConnect...
"%refresh_python%" -m scripts.refresh_latest_reference_data --force %*
set "result=%errorlevel%"
if not "%result%"=="0" echo Refresh failed. Check the message above.
popd
pause
exit /b %result%

:failed_setup
popd
pause
exit /b 1

:check_dependencies
"%refresh_python%" -c "import dolphindb, pandas, socks, yaml; from zoneinfo import ZoneInfo; ZoneInfo('Asia/Shanghai')" >nul 2>&1
exit /b %errorlevel%
