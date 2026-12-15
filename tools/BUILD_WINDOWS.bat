@echo off
setlocal
cd /d "%~dp0.."
where py >nul 2>nul || (echo Potrzebny Python 3.13 x64 do budowania. & exit /b 1)
py -3.13 -m venv .venv-build || exit /b 1
call .venv-build\Scripts\activate.bat
python -m pip install --only-binary=:all: -r requirements-build.txt || exit /b 1
python tools/build_portable.py --target windows-x64 --output release/windows-x64 || exit /b 1
echo Gotowa paczka po testach znajduje sie w release\windows-x64.
pause
