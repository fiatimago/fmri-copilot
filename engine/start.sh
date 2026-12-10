#!/usr/bin/env bash
# Inicia el motor local de fMRI Copilot en http://127.0.0.1:8765 (WSL Ubuntu).
# Uso: cd engine && ./start.sh        (Ctrl+C para detenerlo)
set -euo pipefail
cd "$(dirname "$0")"

# Modo servidor con FMRI_PYTHON (p. ej. un entorno de conda): se usa ese Python tal cual, sin venv ni pip, y FSL
# sale de FMRI_FSLDIR. El motor lee engine/.env por su cuenta.
env_val() { [ -f .env ] && tr -d '\r' < .env | sed -n "s/^$1=//p" | tail -n 1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//' -e "s#^~/#$HOME/#" || true; }
PY_MIN='import sys; sys.exit(sys.version_info < (3, 12))'
check_py() { # check_py PYTHON "cómo arreglarlo"
  "$1" -c "$PY_MIN" || { echo "El motor necesita Python 3.12 o más nuevo y $1 es $("$1" -V 2>&1). $2"; exit 1; }
}
if [ "$(env_val FMRI_MODE)" = "servidor" ] && [ -n "$(env_val FMRI_PYTHON)" ]; then
  PY="$(env_val FMRI_PYTHON)"
  [ -x "$PY" ] || { echo "No existe el Python de FMRI_PYTHON: $PY (revisa engine/.env)"; exit 1; }
  check_py "$PY" "Actualiza el entorno: conda install -y -n fmri-motor --override-channels -c conda-forge python=3.12 pydicom"
  "$PY" -c "import pydicom" 2>/dev/null || {
    echo "A $PY le falta pydicom. Crea el entorno con: conda create -n fmri-motor -c conda-forge --override-channels python=3.12 pydicom"
    exit 1
  }
  echo ">>> Motor de fMRI Copilot (servidor) en el puerto $(env_val FMRI_PORT)"
  exec "$PY" -m app.main
fi

# FSL y demás variables del equipo: ~/.profile y el entorno de la guía de instalación
# (~/programas/config/local.sh y entorno.sh, que normalmente carga ~/.bashrc).
set +u
[ -f "$HOME/.profile" ] && source "$HOME/.profile" >/dev/null 2>&1 || true
[ -f "$HOME/programas/config/local.sh" ] && source "$HOME/programas/config/local.sh" >/dev/null 2>&1 || true
[ -f "$HOME/programas/config/entorno.sh" ] && source "$HOME/programas/config/entorno.sh" >/dev/null 2>&1 || true
set -u
if [ -f .env ]; then set -a; source <(tr -d '\r' < .env | grep -E '^FMRI_[A-Z_]+=' | grep -v '^FMRI_USERS=' | sed 's/^\(FMRI_[A-Z_]*\)=~\//\1=$HOME\//'); set +a; fi

VENV="${FMRI_VENV:-$HOME/.fmri-copilot/venv}"
if [ ! -x "$VENV/bin/python" ]; then
  echo ">>> Creando el entorno del motor en $VENV (solo la primera vez)..."
  PY="${FMRI_PYTHON:-}"
  if [ -z "$PY" ]; then
    for c in "$HOME/programas/miniconda3/bin/python" "$HOME/miniconda3/bin/python" python3; do
      if "$c" -c "import ensurepip; $PY_MIN" >/dev/null 2>&1; then PY="$c"; break; fi
    done
  fi
  [ -n "$PY" ] || { echo "No encontré un Python 3.12 o más nuevo con venv/ensurepip. Define FMRI_PYTHON en engine/.env"; exit 1; }
  check_py "$PY" "Define otro en FMRI_PYTHON (engine/.env)."
  mkdir -p "$(dirname "$VENV")"
  "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
fi
check_py "$VENV/bin/python" "Borra $VENV y vuelve a iniciar: se crea de nuevo."
"$VENV/bin/pip" install -q -r requirements.txt

command -v feat >/dev/null || echo "AVISO: no encuentro FSL (feat). Revisa que echo \$FSLDIR muestre la ruta (guía de instalación)."
echo ">>> Motor de fMRI Copilot en http://127.0.0.1:${FMRI_PORT:-8765}  (Ctrl+C para detener)"
exec "$VENV/bin/python" -m app.main
