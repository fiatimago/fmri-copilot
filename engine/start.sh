#!/usr/bin/env bash
# Inicia el motor local de fMRI Copilot en http://127.0.0.1:8765 (WSL Ubuntu).
# Uso: cd engine && ./start.sh        (Ctrl+C para detenerlo)
set -euo pipefail
cd "$(dirname "$0")"

# FSL y demás variables del equipo: ~/.profile y el entorno de la guía de instalación
# (~/programas/config/local.sh y entorno.sh, que normalmente carga ~/.bashrc).
set +u
[ -f "$HOME/.profile" ] && source "$HOME/.profile" >/dev/null 2>&1 || true
[ -f "$HOME/programas/config/local.sh" ] && source "$HOME/programas/config/local.sh" >/dev/null 2>&1 || true
[ -f "$HOME/programas/config/entorno.sh" ] && source "$HOME/programas/config/entorno.sh" >/dev/null 2>&1 || true
set -u
if [ -f .env ]; then set -a; source <(tr -d '\r' < .env | grep -E '^FMRI_[A-Z_]+=' | sed 's/^\(FMRI_[A-Z_]*\)=~\//\1=$HOME\//'); set +a; fi

VENV="${FMRI_VENV:-$HOME/.fmri-copilot/venv}"
if [ ! -x "$VENV/bin/python" ]; then
  echo ">>> Creando el entorno del motor en $VENV (solo la primera vez)..."
  PY="${FMRI_PYTHON:-}"
  if [ -z "$PY" ]; then
    for c in "$HOME/programas/miniconda3/bin/python" "$HOME/miniconda3/bin/python" python3; do
      if "$c" -c "import ensurepip" >/dev/null 2>&1; then PY="$c"; break; fi
    done
  fi
  [ -n "$PY" ] || { echo "No encontré un Python con venv/ensurepip. Define FMRI_PYTHON en engine/.env"; exit 1; }
  mkdir -p "$(dirname "$VENV")"
  "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
fi
"$VENV/bin/pip" install -q -r requirements.txt

command -v feat >/dev/null || echo "AVISO: no encuentro FSL (feat). Revisa que echo \$FSLDIR muestre la ruta (guía de instalación)."
echo ">>> Motor de fMRI Copilot en http://127.0.0.1:${FMRI_PORT:-8765}  (Ctrl+C para detener)"
exec "$VENV/bin/python" -m app.main
