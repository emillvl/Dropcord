@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "DropcordBin=%~dp0bin"
if not exist "%DropcordBin%\drop.exe" set "DropcordBin=%~dp0dist\Dropcord\bin"
if not exist "%DropcordBin%\drop.exe" (
    echo Dropcord could not find its runtime. Extract the full Windows package. 1>&2
    exit /b 1
)
set "PATH=%DropcordBin%;%PATH%"
set "PATHEXT=.EXE;%PATHEXT%"
set "NoDefaultCurrentDirectoryInExePath=1"
set "DropcordFound="
for /f "delims=" %%I in ('""%SystemRoot%\System32\where.exe" $PATH:drop"') do if not defined DropcordFound set "DropcordFound=%%I"
if /i not "%DropcordFound%"=="%DropcordBin%\drop.exe" (
    echo Dropcord could not verify the bundled drop command. 1>&2
    exit /b 1
)
set "PROMPT=dropcord$G$S"
echo Dropcord ready. Run drop --help for commands.
"%SystemRoot%\System32\cmd.exe" /d /e:on /v:off /k
exit /b %errorlevel%
