#!/usr/bin/env sh
# Inicia o BI Automático (Linux/VPS). Uso: ./iniciar.sh [porta]
cd "$(dirname "$0")"
PORT="${1:-8000}"
if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
echo "Abra http://localhost:$PORT"
exec .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
