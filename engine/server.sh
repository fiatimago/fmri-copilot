#!/usr/bin/env bash
# Motor en segundo plano (modo servidor), sin sudo.
# Uso: ./server.sh start | stop | restart | status | logs [-f]
set -euo pipefail
cd "$(dirname "$0")"

val() { # val VARIABLE valor_por_defecto: lo que diga engine/.env
  local v=""
  [ -f .env ] && v="$(tr -d '\r' < .env | sed -n "s/^$1=//p" | tail -n 1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//')"
  v="${v:-$2}"
  echo "${v/#\~/$HOME}"
}

[ -f .env ] || { echo "Falta engine/.env (guía de instalación en el servidor)"; exit 1; }
LOGS="$(val FMRI_LOG_DIR "$HOME/fmri-copilot/logs")"
PORT="$(val FMRI_PORT 8765)"
HOSTS="$(val FMRI_ALLOWED_HOSTS 127.0.0.1)"
URL="http://${HOSTS%%,*}:$PORT"
PIDFILE="$LOGS/motor.pid"
LOG="$LOGS/motor.log"
mkdir -p "$LOGS"

running() { # ¿el PID guardado sigue vivo y es el motor? (el sistema pudo darle ese número a otro proceso)
  PID="$(cat "$PIDFILE" 2>/dev/null || true)"
  [[ "$PID" =~ ^[0-9]+$ ]] && [ -r "/proc/$PID/cmdline" ] &&
    tr '\0' ' ' < "/proc/$PID/cmdline" | grep -qE 'app\.main|start\.sh'
}

listening() { (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }

start() {
  if running; then echo "Ya está encendido (PID $PID) en $URL"; return 0; fi
  if listening; then echo "El puerto $PORT ya lo usa otro programa: cambia FMRI_PORT en engine/.env"; return 1; fi
  if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 5000000 ]; then mv -f "$LOG" "$LOG.1"; fi
  echo "=== $(date '+%F %T') inicio" >> "$LOG"
  nohup bash ./start.sh >> "$LOG" 2>&1 < /dev/null &
  echo $! > "$PIDFILE"
  for _ in $(seq 1 120); do
    if ! running; then echo "El motor no arrancó. Últimas líneas de $LOG:"; tail -n 15 "$LOG"; rm -f "$PIDFILE"; return 1; fi
    if listening; then status; return 0; fi
    sleep 0.5
  done
  echo "El motor sigue iniciando (PID $PID). Mira: ./server.sh logs"
}

stop() {
  if ! running; then echo "Está apagado"; rm -f "$PIDFILE"; return 0; fi
  kill "$PID"
  for _ in $(seq 1 50); do
    running || { rm -f "$PIDFILE"; echo "Apagado"; return 0; }
    sleep 0.5
  done
  echo "El proceso $PID no se cerró en 25 segundos"; return 1
}

status() {
  if ! running; then echo "Apagado"; return 1; fi
  if listening; then echo "Encendido · PID $PID · puerto $PORT · $URL"; else echo "PID $PID vivo, pero el puerto $PORT no responde"; return 1; fi
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  restart) stop && start ;;
  status) status ;;
  logs) if [ "${2:-}" = "-f" ]; then exec tail -n 80 -f "$LOG"; else tail -n 80 "$LOG"; fi ;;
  *) echo "Uso: ./server.sh start | stop | restart | status | logs [-f]"; exit 2 ;;
esac
