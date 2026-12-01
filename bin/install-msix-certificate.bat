@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-msix-certificate.ps1"
set "ADR_CERT_EXIT_CODE=%ERRORLEVEL%"
if not "%ADR_CERT_EXIT_CODE%"=="0" (
    echo Certificate installation failed. Exit code: %ADR_CERT_EXIT_CODE%
) else (
    echo Certificate installation completed.
)
pause
exit /b %ADR_CERT_EXIT_CODE%
