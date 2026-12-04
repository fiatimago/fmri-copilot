"""Estudios: carpeta por estudio, estado en study.json y eventos para el progreso en vivo."""
from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from .config import settings

_lock = threading.RLock()
_events: dict[str, list[dict]] = {}
_conds: dict[str, threading.Condition] = {}

ID_RE = re.compile(r"^[a-z0-9-]{6,40}$")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def study_dir(sid: str) -> Path:
    if not ID_RE.match(sid):
        raise KeyError(sid)
    return settings.data_dir / sid


def new_study(label: str) -> dict:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    sid = f"{stamp}-{secrets.token_hex(2)}"
    d = settings.data_dir / sid
    for sub in ("input", "logs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    clean = re.sub(r"[^\w\- .]", "", label or "", flags=re.UNICODE).strip()[:60]
    meta = {
        "id": sid,
        "label": clean or sid,
        "created": now_iso(),
        "status": "nuevo",  # modo completo: nuevo | procesando | terminado | error | cancelado
        "watch": None,      # {"path", "active", "since"}: carpeta de exportación vigilada
        "series": [],       # una entrada por serie, con su estado (ver pipeline.py)
        "confounds_files": [],
        "t1": None,
        "run": None,
        "stages": [],
        "results": [],
        "error": None,
    }
    save(meta)
    return meta


def load(sid: str) -> dict:
    p = study_dir(sid) / "study.json"
    if not p.is_file():
        raise KeyError(sid)
    with _lock:
        return json.loads(p.read_text(encoding="utf-8"))


def save(meta: dict) -> None:
    d = settings.data_dir / meta["id"]
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "study.json.tmp"
    with _lock:
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(d / "study.json")


def update(sid: str, **changes) -> dict:
    with _lock:
        meta = load(sid)
        meta.update(changes)
        save(meta)
        return meta


def mutate(sid: str, fn) -> dict:
    """Lee, modifica y guarda study.json sin que otro hilo escriba en medio."""
    with _lock:
        meta = load(sid)
        fn(meta)
        save(meta)
        return meta


def exists(sid: str) -> bool:
    try:
        return (study_dir(sid) / "study.json").is_file()
    except KeyError:
        return False


# Estado de la serie → trabajo que hay que repetir si el motor se reinició en medio.
RESUME = {"en_cola": "convert", "convirtiendo": "convert", "feat": "feat", "alineando": "align",
          "preparando": "t1"}


def recover_after_restart() -> list[tuple[str, str, str]]:
    """Al arrancar nada está corriendo. Devuelve los trabajos por serie que hay que reencolar.

    El modo completo (horas) no se reanuda solo: se marca como interrumpido.
    """
    jobs: list[tuple[str, str, str]] = []
    if not settings.data_dir.is_dir():
        return jobs
    for p in sorted(settings.data_dir.iterdir()):
        f = p / "study.json"
        if not f.is_file():
            continue
        try:
            meta = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        changed = False
        if meta.get("status") in ("en_cola", "procesando"):
            meta["status"] = "error"
            meta["error"] = "El motor se reinició mientras este estudio estaba en proceso. Vuelve a procesarlo."
            for s in meta.get("stages", []):
                if s.get("status") == "corriendo":
                    s["status"] = "error"
            changed = True
        if (meta.get("t1") or {}).get("status") == "preparando":
            meta["t1"] = None
            changed = True
        for s in meta.get("series", []):
            kind = RESUME.get(s.get("status"))
            if kind:
                jobs.append((meta["id"], s["id"], kind))
            ex = (s.get("result") or {}).get("export") or {}
            if ex.get("status") == "exportando":
                ex.update(status="error", error="El motor se reinició durante la exportación. Vuelve a exportar.")
                changed = True
        if changed:
            save(meta)
    return jobs


def list_studies() -> list[dict]:
    out = []
    if not settings.data_dir.is_dir():
        return out
    for p in sorted(settings.data_dir.iterdir(), reverse=True):
        f = p / "study.json"
        if f.is_file():
            try:
                m = json.loads(f.read_text(encoding="utf-8"))
                out.append({k: m.get(k) for k in ("id", "label", "created", "status")})
            except ValueError:
                continue
    return out


def delete(sid: str) -> None:
    d = study_dir(sid)
    root = settings.data_dir.resolve()
    target = d.resolve()
    if root not in target.parents:
        raise PermissionError("Ruta fuera de la carpeta de estudios")
    if d.exists():
        errors = []
        shutil.rmtree(d, onerror=lambda fn, path, exc: errors.append(path))
        if errors:
            raise PermissionError(
                f"No se pudieron borrar {len(errors)} archivo(s) (probablemente quedaron a nombre de root tras Docker). "
                f"Bórralos con: sudo rm -rf {d}")
    with _lock:
        _events.pop(sid, None)


# ---- eventos (SSE) -------------------------------------------------------------------------

def _cond(sid: str) -> threading.Condition:
    with _lock:
        if sid not in _conds:
            _conds[sid] = threading.Condition(_lock)
        return _conds[sid]


def emit(sid: str, kind: str, **data) -> None:
    ev = {"t": time.time(), "kind": kind, **data}
    with _lock:
        lst = _events.setdefault(sid, [])
        if not lst:
            lst.extend(_read_event_log(sid))
        ev["seq"] = len(lst) + 1
        lst.append(ev)
        try:
            with open(study_dir(sid) / "logs" / "events.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except OSError:
            pass
        _cond(sid).notify_all()


def _read_event_log(sid: str) -> list[dict]:
    p = study_dir(sid) / "logs" / "events.jsonl"
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def events_after(sid: str, seq: int, timeout: float = 15.0) -> list[dict]:
    c = _cond(sid)
    with c:
        lst = _events.get(sid)
        if lst is None:
            lst = _events[sid] = _read_event_log(sid)
        if len(lst) <= seq:
            c.wait(timeout)
            lst = _events.get(sid, [])
        return lst[seq:]
