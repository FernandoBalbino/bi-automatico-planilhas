@echo off
REM Inicia o BI Automatico em http://localhost:8000
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Criando ambiente virtual...
  python -m venv .venv
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)
echo Abra http://localhost:8000 no navegador
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
