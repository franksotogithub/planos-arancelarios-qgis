@echo off
setlocal
rem Migra SHP -> GeoPackage por distrito (PyQGIS/GDAL)
rem Uso: migrar.cmd --distrito HUANCAYO
rem       migrar.cmd --todos
set QGIS_PY=C:\Program Files\QGIS 3.44.15\bin\python-qgis-ltr.bat
if not exist "%QGIS_PY%" (
  echo ERROR: no se encontro python-qgis-ltr.bat
  exit /b 1
)
call "%QGIS_PY%" "%~dp0migrar_a_gpkg.py" %*
exit /b %ERRORLEVEL%
