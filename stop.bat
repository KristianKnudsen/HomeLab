@echo off
rem Force-kills whatever is bound to this project's ports (api, filebrowser,
rem go2rtc), regardless of how it got orphaned. Doesn't depend on process
rem trees or job objects working correctly — just looks up who currently
rem owns the port and kills them. Safe to run any time, even if nothing
rem is actually running.
for %%P in (8000 8081 1984) do (
  for /f "tokens=5" %%p in ('netstat -ano ^| findstr :%%P ^| findstr LISTENING') do (
    echo Killing PID %%p on port %%P
    taskkill /F /PID %%p >nul 2>&1
  )
)
echo Done.
