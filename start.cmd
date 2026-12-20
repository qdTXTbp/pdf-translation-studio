@echo off
setlocal
cd /d "%~dp0"
if exist "dist\PDFTranslationStudio\PDFTranslationStudio.exe" (
    start "" "dist\PDFTranslationStudio\PDFTranslationStudio.exe" %*
    exit /b 0
)
if exist "PDFTranslationStudio.exe" (
    start "" "PDFTranslationStudio.exe" %*
    exit /b 0
)
for %%D in (.venv-build .venv .venv-test) do (
    if exist "%%D\Scripts\pythonw.exe" if exist "%%D\Lib\site-packages\PySide6\QtWidgets.pyd" (
        start "" "%%D\Scripts\pythonw.exe" "%~dp0desktop.py" %*
        exit /b 0
    )
)
echo This is the source checkout of PDF Translation Studio 2.
echo Run the Windows installer or build.ps1 first. See README.md.
pause
exit /b 1
