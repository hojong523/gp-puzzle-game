@echo off
setlocal EnableExtensions
rem ---------------------------------------------------------------------------
rem User test launcher (Windows)
rem   1. asks for the participant ID (e.g. P01)
rem   2. starts the FastAPI server with a per-participant log: experiment_logs\user_<ID>.jsonl
rem   3. waits until the server answers, then starts the game (Builds\Windows\CupPlacementGame.exe)
rem   4. when the game is closed, stops the server and prints where the logs are
rem The game writes latency_results_<ID>.csv next to the exe (PARTICIPANT_ID).
rem Needs: Python (the project venv if present) with requirements.txt, and .env with OPENAI_API_KEY.
rem Works from the project folder or from Builds\Windows (where the build menu copies it).
rem ---------------------------------------------------------------------------

set "HERE=%~dp0"
set "REPO="
if exist "%HERE%main.py" set "REPO=%HERE%"
if not defined REPO if exist "%HERE%..\..\main.py" set "REPO=%HERE%..\..\"
if not defined REPO (
    echo [ERROR] main.py not found. Put this file in the project folder or in Builds\Windows.
    pause
    exit /b 1
)

set "GAME=%HERE%CupPlacementGame.exe"
if not exist "%GAME%" set "GAME=%REPO%Builds\Windows\CupPlacementGame.exe"
if not exist "%GAME%" (
    echo [ERROR] Game not found. Build it first: Unity menu Tools ^> Graduate Game ^> Build Windows ^(User Test^).
    pause
    exit /b 1
)

if not exist "%REPO%.env" echo [WARN] .env not found in %REPO% - the server needs OPENAI_API_KEY.

rem Python: the project's virtual environment first (README: python -m venv venv), then python on PATH
set "PY="
if exist "%REPO%venv\Scripts\python.exe" set "PY=%REPO%venv\Scripts\python.exe"
if not defined PY if exist "%REPO%.venv\Scripts\python.exe" set "PY=%REPO%.venv\Scripts\python.exe"
if not defined PY set "PY=python"
echo Python: %PY%
"%PY%" -c "import uvicorn, fastapi, openai, dotenv" >nul 2>&1
if errorlevel 1 (
    echo [WARN] Server packages are missing for this Python.
    choice /m "Install them now (pip install -r requirements.txt)"
    if errorlevel 2 exit /b 1
    "%PY%" -m pip install -r "%REPO%requirements.txt" || (echo [ERROR] pip install failed. & pause & exit /b 1)
)

:ask
set "PID="
set /p "PID=Participant ID (e.g. P01): "
if not defined PID goto ask
echo %PID%| findstr /r "^[A-Za-z0-9_-]*$" >nul || (echo Use letters, digits, - or _ only. & goto ask)

if not exist "%REPO%experiment_logs" mkdir "%REPO%experiment_logs"
set "LOG=experiment_logs\user_%PID%.jsonl"
if exist "%REPO%%LOG%" (
    echo [WARN] %LOG% already exists. New submits will be appended to it.
    choice /m "Continue with this ID"
    if errorlevel 2 goto ask
)

echo Starting the server (log: %LOG%) ...
start "CupServer_%PID%" /d "%REPO%" cmd /k "set "PLACEMENT_LOG_FILE=%LOG%" && set "PLACEMENT_LOG_SCENE=1" && "%PY%" -m uvicorn main:app --host 127.0.0.1 --port 8000"

rem Wait up to 30 s for the server
set /a tries=0
:wait
set /a tries+=1
curl -s -o nul http://127.0.0.1:8000/docs && goto ready
if %tries% geq 30 (
    echo [ERROR] The server did not start. Check the CupServer_%PID% window.
    pause
    exit /b 1
)
timeout /t 1 /nobreak >nul
goto wait

:ready
echo Server ready. Starting the game for %PID% ...
set "PARTICIPANT_ID=%PID%"
start "" /wait "%GAME%"

echo Game closed. Stopping the server ...
taskkill /fi "WINDOWTITLE eq CupServer_%PID%*" /t /f >nul 2>&1
echo.
echo Logs:
echo   server : %REPO%%LOG%
echo   latency: next to the game exe, latency_results_%PID%.csv
echo Summary of all participants: python tools\summarize_user_test.py experiment_logs\user_P*.jsonl
pause
