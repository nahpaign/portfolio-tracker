@echo off
rem Double-click to start the portfolio tracker. It opens in your browser.
rem Edit the two lines below if Anaconda or the env name change.
set CONDA_ROOT=%USERPROFILE%\anaconda3
set CONDA_ENV=base

call "%CONDA_ROOT%\Scripts\activate.bat" %CONDA_ENV% || goto :error
cd /d "%~dp0"
python -m streamlit run app.py || goto :error
goto :eof

:error
echo.
echo The tracker could not start. Check CONDA_ROOT and CONDA_ENV at the top of this file.
pause
