@echo off
setlocal
pushd "%~dp0" || exit /b 1
python -m sb_rate serve --open
if errorlevel 1 pause
popd
