@echo off
REM Lets other devices (phones, laptops at home) reach EDUWatch through Windows Firewall.
REM Right-click this file -> Run as administrator. Run it once.
net session >nul 2>&1 || (echo Please right-click allow-firewall.bat and choose "Run as administrator". & pause & exit /b 1)
netsh advfirewall firewall delete rule name="EDUWatch HTTPS" >nul 2>&1
netsh advfirewall firewall delete rule name="EDUWatch HTTP" >nul 2>&1
netsh advfirewall firewall add rule name="EDUWatch HTTPS" dir=in action=allow protocol=TCP localport=5443 profile=any
netsh advfirewall firewall add rule name="EDUWatch HTTP" dir=in action=allow protocol=TCP localport=5000 profile=private
echo.
echo Done. Other devices can now reach EDUWatch on port 5443 (HTTPS).
pause
