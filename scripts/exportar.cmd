@echo off
setlocal
rem Exporta planos arancelarios vía PyQGIS (QGIS LTR 3.44)
rem Uso: exportar.cmd --distrito HUANCAYO --lamina A1
rem       exportar.cmd --distrito HUANCAYO --todas
set QGIS_PY=C:\Program Files\QGIS 3.44.15\bin\python-qgis-ltr.bat
if not exist "%QGIS_PY%" (
  echo ERROR: no se encontro python-qgis-ltr.bat en "%QGIS_PY%"
  exit /b 1
)
call "%QGIS_PY%" "%~dp0exportar_laminas_qgis.py" %*
exit /b %ERRORLEVEL%
