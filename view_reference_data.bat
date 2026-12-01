@echo off
setlocal
set "PYTHONUTF8=1"
pushd "%~dp0" || exit /b 1
python -m scripts.view_reference_data %*
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
