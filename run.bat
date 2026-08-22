@echo off
start "go2rtc" /D "%~dp0deploy" go2rtc.exe -config go2rtc.yaml
call .venv\Scripts\activate
uvicorn api.main:app --reload
