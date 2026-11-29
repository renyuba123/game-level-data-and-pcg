@echo off
setlocal
set "VIEWER_PYTHON=%~dp0..\.tools\viewer\Scripts\python.exe"
if not exist "%VIEWER_PYTHON%" set "VIEWER_PYTHON=%LOCALAPPDATA%\RatKingPCG\viewer\Scripts\python.exe"
if not exist "%VIEWER_PYTHON%" (
    echo Viewer Python is missing: "%VIEWER_PYTHON%"
    pause
    exit /b 1
)
pushd "%~dp0"
"%VIEWER_PYTHON%" -B -m full_pcg.viewer.launch %*
set "VIEWER_EXIT=%ERRORLEVEL%"
popd
if not "%VIEWER_EXIT%"=="0" pause
exit /b %VIEWER_EXIT%
