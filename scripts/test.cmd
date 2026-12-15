@echo off
setlocal
rem Tests de los PDFs exportados (pytest, python del sistema)
rem   scripts\test.cmd          valida los PDFs existentes en salida\ (rapido)
rem   scripts\test.cmd --full   ademas re-exporta las 9 laminas (~3 min)
if /I "%~1"=="--full" (
  python -m pytest "%~dp0..\tests"
) else (
  python -m pytest "%~dp0..\tests" -m "not integration"
)
exit /b %ERRORLEVEL%
