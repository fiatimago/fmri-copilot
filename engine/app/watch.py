"""Carpeta vigilada: detecta cada serie que llega del resonador y la separa en su propia carpeta.

En WSL, /mnt/c no avisa los cambios (no hay inotify), así que se revisa cada POLL_S segundos.
  - Se lee solo la cabecera de cada DICOM nuevo (pydicom, sin píxeles) y se agrupa por SeriesInstanceUID.
  - Una serie está completa cuando pasan QUIET_S segundos sin archivos nuevos ni cambios de tamaño.
    Entonces se copia a  <estudio>/series/S07_ep2d_bold_motor/dicom/  y se encola su conversión.
  - NIfTI sueltos (por ejemplo, la salida de fMRIPrep) entran igual, cada uno como una serie.
  - Nunca se escribe en la carpeta vigilada. No se lee ni se guarda el nombre del paciente: las carpetas se
    nombran con el número y la descripción de la serie, y el índice guarda las rutas como hash.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import pipeline, studies
from .nifti import is_nifti, strip_ext
from .series import BOLD_HINT, ANAT_HINT, CONFOUNDS_TSV, looks_like_dicom

POLL_S = 4.0
QUIET_S = 15.0       # DICOM: segundos sin cambios para dar la serie por completa
QUIET_FILE_S = 6.0   # NIfTI sueltos
RESUME_HOURS = 12    # al reiniciar el motor, se sigue vigilando solo si se empezó hace menos de esto
DICOM_TAGS = ["SeriesInstanceUID", "SOPInstanceUID", "SeriesNumber", "SeriesDescription", "ProtocolName",
              "AcquisitionTime", "SeriesTime"]


@dataclass
class Group:
    key: str
    source: str                      # dicom | nifti
    number: int
    description: str
    time: str
    files: dict[Path, tuple] = field(default_factory=dict)
    names: dict[Path, str] = field(default_factory=dict)   # archivo → nombre de la copia (por SOPInstanceUID)
    last_change: float = 0.0
    uploaded: bool = False           # llegó por la página (input/), no por la carpeta vigilada


@dataclass
class _State:
    lock: threading.Lock = field(default_factory=threading.Lock)
    files: dict[Path, tuple] = field(default_factory=dict)   # archivos vistos en esta sesión → firma
    groups: dict[str, Group] = field(default_factory=dict)   # series que todavía están llegando
    last_poll: float | None = None
    error: str | None = None


_states: dict[str, _State] = {}
_active: set[str] = set()
_glock = threading.Lock()


# ---------------------------------------------------------------- utilidades

def _h(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _sig(st: os.stat_result) -> tuple:
    return (st.st_size, int(st.st_mtime))


def _safe_name(s: str, n: int = 40) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s).strip("_")[:n] or "serie"


def _safe_file(path: Path) -> str:
    """Nombre de la copia sin caracteres raros (FSL pasa las rutas a sh); conserva la clave BIDS y la extensión."""
    name = path.name
    ext = next((e for e in (".nii.gz", ".nii", ".tsv", ".txt") if name.lower().endswith(e)), "")
    stem = name[: len(name) - len(ext)] if ext else name
    return _safe_name(stem, 150) + ext.lower()


def _state(sid: str) -> _State:
    with _glock:
        return _states.setdefault(sid, _State())


def _index_path(sid: str) -> Path:
    return studies.study_dir(sid) / "watch_index.json"


def _load_index(sid: str) -> dict:
    p = _index_path(sid)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except ValueError:
        return {}


def _save_index(sid: str, idx: dict) -> None:
    p = _index_path(sid)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(idx), encoding="utf-8")
    tmp.replace(p)


def _iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if not name.startswith("."):
                yield Path(dirpath) / name


def _dicom_info(path: Path) -> dict | None:
    import pydicom  # import diferido: el resto del motor no lo necesita

    try:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True, specific_tags=DICOM_TAGS)
    except Exception:  # noqa: BLE001 — archivo a medio copiar o no DICOM: se reintenta si cambia
        return None
    uid = str(getattr(ds, "SeriesInstanceUID", "") or "")
    if not uid:
        return None  # DICOMDIR y similares
    try:
        number = int(getattr(ds, "SeriesNumber", 0) or 0)
    except (TypeError, ValueError):
        number = 0
    desc = str(getattr(ds, "SeriesDescription", "") or getattr(ds, "ProtocolName", "") or "")
    t = str(getattr(ds, "AcquisitionTime", "") or getattr(ds, "SeriesTime", "") or "")
    sop = str(getattr(ds, "SOPInstanceUID", "") or "")
    return {"key": "dcm:" + _h(uid), "number": number, "description": desc, "time": t[:6],
            "copy_name": (_h(sop) if sop else _h(str(path))) + ".dcm"}


def _nifti_info(path: Path) -> dict:
    side = Path(strip_ext(path) + ".json")
    meta = {}
    if side.is_file():
        try:
            meta = json.loads(side.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
    name = Path(strip_ext(path)).name
    try:
        number = int(meta.get("SeriesNumber") or 0)
    except (TypeError, ValueError):
        number = 0
    desc = str(meta.get("SeriesDescription") or meta.get("ProtocolName") or name)
    t = re.sub(r"\D", "", str(meta.get("AcquisitionTime") or ""))[:6]
    return {"key": "nii:" + _h(str(path)), "number": number, "description": desc, "time": t, "name": name}


def _guess_kind(desc: str) -> str:
    if BOLD_HINT.search(desc):
        return "bold"
    if ANAT_HINT.search(desc):
        return "anat"
    return "otro"


# ---------------------------------------------------------------- revisión de carpetas

def roots(meta: dict) -> list[Path]:
    out = [studies.study_dir(meta["id"]) / "input"]
    w = meta.get("watch") or {}
    if w.get("active") and w.get("path"):
        out.append(Path(w["path"]))
    return out


def poll(sid: str, force: bool = False) -> int:
    """Revisa las carpetas del estudio. Con force=True da por completas las series sin esperar.

    Devuelve cuántas series quedaron listas para convertir.
    """
    st = _state(sid)
    with st.lock:
        meta = studies.load(sid)
        idx = _load_index(sid)
        now = time.time()
        error = None
        for root in roots(meta):
            if not root.is_dir():
                if root.name != "input":
                    error = f"No encuentro la carpeta {root}"
                continue
            try:
                _scan_root(sid, st, idx, root, now)
            except OSError as exc:
                error = f"No pude leer {root}: {exc.strerror or exc}"
        st.error = error
        st.last_poll = now
        # force (después de una subida) solo apura lo subido: lo que llega del resonador espera la calma.
        ready = [g for g in st.groups.values()
                 if (force and g.uploaded) or now - g.last_change >= (QUIET_S if g.source == "dicom" else QUIET_FILE_S)]
        ready.sort(key=lambda g: (g.number, g.time))
        done = 0
        for g in ready:
            sid_series = _finalize(sid, g, idx)
            del st.groups[g.key]
            if sid_series:
                pipeline.series_arrived(sid, sid_series)
                done += 1
        if ready:
            _save_index(sid, idx)
        if st.groups:
            _publish_arriving(sid, st)
        return done


def _scan_root(sid: str, st: _State, idx: dict, root: Path, now: float) -> None:
    uploaded = root == studies.study_dir(sid) / "input"
    for path in _iter_files(root):
        try:
            sig = _sig(path.stat())
        except OSError:
            continue
        key_h = _h(str(path))
        if idx.get(key_h) == list(sig) or st.files.get(path) == sig:
            continue  # ya copiado, o ya visto y sin cambios
        st.files[path] = sig
        lower = path.name.lower()
        if lower.endswith(CONFOUNDS_TSV) or (lower.startswith("confounds-") and lower.endswith(".txt")):
            _take_confounds(sid, path)
            idx[key_h] = list(sig)
            continue
        if is_nifti(path):
            info, source = _nifti_info(path), "nifti"
        elif looks_like_dicom(path):
            info, source = _dicom_info(path), "dicom"
        else:
            continue
        if info is None:
            continue
        g = st.groups.get(info["key"])
        if g is None:
            g = st.groups[info["key"]] = Group(info["key"], source, info["number"], info["description"], info["time"])
        g.files[path] = sig
        if info.get("copy_name"):
            g.names[path] = info["copy_name"]
        g.uploaded = g.uploaded or uploaded
        g.last_change = now


def _take_confounds(sid: str, path: Path) -> None:
    dest_dir = studies.study_dir(sid) / "confounds_in"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / _safe_file(path)
    shutil.copyfile(path, dest)

    def fn(meta):
        lst = meta.setdefault("confounds_files", [])
        if str(dest) not in lst:
            lst.append(str(dest))

    studies.mutate(sid, fn)


def _series_id(meta: dict, g: Group) -> tuple[str, bool]:
    """Id estable de la serie: S07, S07b… Devuelve (id, ya_existía)."""
    for s in meta.get("series", []):
        if s.get("key") == g.key:
            return s["id"], True
    base = f"S{g.number:02d}" if g.number else f"N{len(meta.get('series', [])) + 1:02d}"
    used = {s["id"] for s in meta.get("series", [])}
    sid_ = base
    for suffix in "bcdefghijk":
        if sid_ not in used:
            break
        sid_ = base + suffix
    return sid_, False


def _publish_arriving(sid: str, st: _State) -> None:
    """Muestra en la página las series que todavía están llegando, con cuántos archivos van."""
    changed = []

    def fn(meta):
        for g in st.groups.values():
            series_id, existed = _series_id(meta, g)
            if existed:
                s = next(s for s in meta["series"] if s["id"] == series_id)
                n = len(g.files) + s.get("copied", 0)
                if s.get("status") not in ("llegando", "lista", "error", "omitida", "pendiente", "cancelada"):
                    continue  # se está procesando: se actualiza cuando termine de llegar lo nuevo
                if s.get("status") == "llegando" and s.get("nfiles") == n:
                    continue
                s.update(status="llegando", nfiles=n)
            else:
                meta["series"].append(_new_entry(series_id, g, status="llegando"))
            changed.append(series_id)

    studies.mutate(sid, fn)
    for series_id in changed:
        studies.emit(sid, "series", id=series_id, status="llegando")


def _new_entry(series_id: str, g: Group, status: str) -> dict:
    desc = g.description
    return {
        "id": series_id, "key": g.key, "source": g.source, "number": g.number, "description": desc,
        "time": g.time, "folder": f"series/{series_id}_{_safe_name(desc)}", "status": status,
        "kind": _guess_kind(desc), "nfiles": len(g.files), "copied": 0, "code": None, "code_manual": None,
        "design": None, "valid": None, "result": None, "error": None, "note": None, "arrived": studies.now_iso(),
    }


def _finalize(sid: str, g: Group, idx: dict) -> str | None:
    """Copia los archivos de la serie a su carpeta y la deja lista para convertir."""
    holder: dict = {}

    def fn(meta):
        series_id, existed = _series_id(meta, g)
        if not existed:
            meta["series"].append(_new_entry(series_id, g, status="llegando"))
        holder["s"] = next(s for s in meta["series"] if s["id"] == series_id)

    studies.mutate(sid, fn)
    s = holder["s"]
    folder = studies.study_dir(sid) / s["folder"]
    sub = folder / ("dicom" if g.source == "dicom" else "nifti")
    sub.mkdir(parents=True, exist_ok=True)
    (folder / "logs").mkdir(exist_ok=True)
    for path in sorted(g.files):
        # Cada DICOM se nombra por su SOPInstanceUID: si syngo exporta la serie otra vez, se reemplaza, no se duplica.
        dest = sub / (g.names.get(path) or f"{_h(str(path))}.dcm") if g.source == "dicom" else sub / _safe_file(path)
        _place(path, dest)
        if g.source == "nifti":
            side = Path(strip_ext(path) + ".json")
            if side.is_file():
                _place(side, Path(strip_ext(dest) + ".json"))
        idx[_h(str(path))] = list(g.files[path])
    copied = sum(1 for _ in sub.iterdir()) if g.source == "dicom" else len(g.files)
    pipeline.set_series(sid, s["id"], copied=copied, nfiles=copied)
    return s["id"]


def _place(src: Path, dest: Path) -> None:
    """Enlace duro si se puede (mismo disco, sin duplicar espacio); si no, copia."""
    if dest.exists():
        dest.unlink()
    try:
        os.link(src, dest)
    except OSError:
        shutil.copyfile(src, dest)


# ---------------------------------------------------------------- inicio, parada y bucle

def start(sid: str, path: Path) -> dict:
    def fn(meta):
        meta["watch"] = {"path": str(path), "active": True, "since": studies.now_iso()}

    meta = studies.mutate(sid, fn)
    with _glock:
        _active.add(sid)
    return meta["watch"]


def stop(sid: str) -> None:
    with _glock:
        _active.discard(sid)
        _states.pop(sid, None)
    if studies.exists(sid):
        def fn(meta):
            if meta.get("watch"):
                meta["watch"]["active"] = False

        studies.mutate(sid, fn)


def status(sid: str) -> dict:
    st = _states.get(sid)
    return {
        "active": sid in _active,
        "last_poll": st.last_poll if st else None,
        "error": st.error if st else None,
        "arriving": len(st.groups) if st else 0,
    }


def resume_after_restart() -> None:
    from datetime import datetime, timedelta

    limit = datetime.now() - timedelta(hours=RESUME_HOURS)
    for item in studies.list_studies():
        try:
            meta = studies.load(item["id"])
        except KeyError:
            continue
        w = meta.get("watch") or {}
        if not w.get("active"):
            continue
        try:
            recent = datetime.fromisoformat(w.get("since", "")) > limit
        except ValueError:
            recent = False
        if recent:
            with _glock:
                _active.add(meta["id"])
        else:
            stop(meta["id"])


def _loop() -> None:
    while True:
        with _glock:
            sids = list(_active)
        for sid in sids:
            if not studies.exists(sid):
                stop(sid)
                continue
            try:
                poll(sid)
            except Exception as exc:  # noqa: BLE001 — un estudio con problemas no detiene a los demás
                _state(sid).error = f"Error al revisar la carpeta: {exc}"
        time.sleep(POLL_S)


def start_thread() -> None:
    resume_after_restart()
    threading.Thread(target=_loop, daemon=True, name="vigilancia").start()
