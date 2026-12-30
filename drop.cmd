@echo off
setlocal DisableDelayedExpansion

set "DROP_EXE=%~dp0drop.exe"
if exist "%DROP_EXE%" goto run

set "DROP_EXE=%~dp0out\windows-x64\Release\drop.exe"
if exist "%DROP_EXE%" goto run

if not defined LOCALAPPDATA goto missing
set "DROP_EXE=%LOCALAPPDATA%\Programs\Dropcord\0.1.0\drop.exe"
if exist "%DROP_EXE%" goto run

:missing
>&2 echo Dropcord executable not found. See README.md for installation and build instructions.
exit /b 9009

:run
"%DROP_EXE%" %*
exit /b %ERRORLEVEL%
