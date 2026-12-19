@echo off
setlocal
cd /d "%~dp0"
set KVM_DEMO_MODE=1
echo Menjalankan HaluBox (Demo Mode) di http://127.0.0.1:8000
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
endlocal
