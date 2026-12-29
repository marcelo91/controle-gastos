#!/usr/bin/env bash
# Abre o controle de gastos no navegador. Se já estiver rodando, só abre a página.
# O servidor vive enquanto esta janela estiver aberta.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

PORTA=${GASTOS_PORTA:-8501}
URL="http://localhost:$PORTA"
NAVEGADOR=${GASTOS_NAVEGADOR:-/mnt/c/Windows/explorer.exe}

no_ar() { curl -sf -m 2 "$URL/_stcore/health" >/dev/null 2>&1; }
# O explorer.exe devolve erro mesmo quando abre a página.
abrir() { "$NAVEGADOR" "$URL" || true; }

if no_ar; then
    abrir
    exit 0
fi

if [ ! -x .venv/bin/streamlit ]; then
    echo "Falta instalar: python3 -m venv .venv && .venv/bin/pip install -e ."
    read -rp "Enter para sair. " || true
    exit 1
fi

(
    for _ in $(seq 60); do
        if no_ar; then abrir; exit 0; fi
        sleep 0.5
    done
    echo "A tela não respondeu em 30 segundos. Veja as mensagens acima."
) &

echo "Controle de gastos em $URL. Feche esta janela para encerrar."
exec .venv/bin/streamlit run app.py --server.port "$PORTA"
