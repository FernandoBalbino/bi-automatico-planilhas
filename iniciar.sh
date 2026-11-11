#!/usr/bin/env sh
# Inicia o BI Automático (Linux/VPS). Uso: ./iniciar.sh [porta]
# Por padrão escuta só em 127.0.0.1. Para expor na rede, defina uma senha:
#   HOST=0.0.0.0 BI_SENHA='uma-senha-forte' ./iniciar.sh 8000
cd "$(dirname "$0")"
PORT="${1:-8000}"
HOST="${HOST:-127.0.0.1}"
if [ "$HOST" != "127.0.0.1" ] && [ -z "$BI_SENHA" ]; then
  echo "Recusado: para escutar em $HOST defina BI_SENHA (os dados enviados ficariam abertos na rede)." >&2
  exit 1
fi
if [ ! -x ".venv/bin/python" ]; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
echo "Abra http://$HOST:$PORT"
exec .venv/bin/python -m uvicorn app.main:app --host "$HOST" --port "$PORT"
