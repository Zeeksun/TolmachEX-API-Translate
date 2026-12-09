@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || goto folder_error

echo Сборка TolmachEX Portable
py -3 -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>&1
if not errorlevel 1 goto use_launcher
python -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>&1
if errorlevel 1 goto python_missing
python -X utf8 portable\build.py %*
goto finished

:use_launcher
py -3 -X utf8 portable\build.py %*
goto finished

:python_missing
echo Для сборки установите Python 3.12 или новее с python.org.
popd
pause
exit /b 1

:folder_error
echo Не удалось открыть папку проекта.
pause
exit /b 1

:finished
set "BUILD_EXIT=%errorlevel%"
if not "%BUILD_EXIT%"=="0" echo Сборка не завершена. Причина указана выше.
popd
echo.
pause
exit /b %BUILD_EXIT%
