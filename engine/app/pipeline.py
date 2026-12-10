"""Pipeline: cada serie se procesa sola apenas llega (validación en caliente) y, al final, el modo completo.

Fuente de verdad de los comandos: docs/guias/validacion_equipo.md y docs/guias/procesamiento_fmri.md.
Diferencias necesarias para correr sin terminal ni GUI (documentadas en procesamiento_automatico.md):
  - FEAT se corre con `feat archivo.fsf`, sin DISPLAY y sin featwatcher;
  - después de FEAT, una alineación mínima (registro.py) para ver el mapa sobre la T1 y el MNI152;
  - `docker run` sin `-ti` y con `--name` para poder cancelar; los permisos se devuelven con `chown`
    dentro del mismo contenedor (en vez de `sudo chown`).

Trabajos por serie, en un solo trabajador (FEAT ocupa toda la CPU), por prioridad:
  convertir (dcm2niix) → FEAT → preparar T1 → alinear → modo completo.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import shlex
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

from . import fsf as fsfmod
from . import exportar, lateralidad, paradigma, qc, registro, studies
from .config import settings
from .nifti import is_nifti, read_header
from .series import _bids_key, classify_nifti, find_dicoms, guess_code, task_label

PRIORITY = {"convert": 0, "feat": 1, "t1": 2, "align": 3, "full": 4, "export": 5}
BOLD_KINDS = ("bold", "bold_preproc")

_queue: "queue.PriorityQueue[tuple[int, int, int]]" = queue.PriorityQueue()
_jobs: dict[int, dict] = {}          # trabajos en cola (id → {sid, kind, series})
_dropped: set[int] = set()
_seq = itertools.count(1)
_current: dict = {"sid": None, "kind": None, "series": None, "proc": None, "container": None, "cancel": False}
_cur_lock = threading.Lock()
_closing = threading.Event()           # el motor se está apagando


class Cancelled(Exception):
    pass


class StageError(Exception):
    pass


# ---------------------------------------------------------------- utilidades de ejecución

def _env_without_display() -> dict:
    """Entorno para los comandos: sin ventanas y sin restos de conda (bioimg confunde a FSL)."""
    env = dict(os.environ)
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    for k in [k for k in env if k.startswith("CONDA_") or k == "_CE_CONDA"]:
        env.pop(k, None)
    env["PATH"] = ":".join(p for p in env.get("PATH", "").split(":") if "/envs/" not in p)
    return env


def bioimg(cmd: str) -> str:
    """Comando dentro del entorno conda bioimg (se desactiva solo: es un bash aparte)."""
    return f"source {shlex.quote(str(settings.conda_sh))} && conda activate {shlex.quote(settings.bioimg_env)} && {cmd}"


def run_cmd(sid: str, stage: str, cmd: str, *, login: bool = False, container: str | None = None,
            log_path: Path | None = None) -> int:
    """Corre un comando en bash, transmite cada línea como evento y la guarda en el log del trabajo."""
    if _current["cancel"]:
        raise Cancelled()
    log_path = log_path or studies.study_dir(sid) / "logs" / f"{stage.replace(':', '_')}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    argv = settings.bash(cmd) if login else ["bash", "-c", cmd]
    studies.emit(sid, "cmd", stage=stage, cmd=cmd)
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n$ {cmd}\n")
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            env=_env_without_display(), start_new_session=True, errors="replace",
        )
        with _cur_lock:
            _current["proc"], _current["container"] = proc, container
            cancelled_meanwhile = _current["cancel"]
        if cancelled_meanwhile:  # se canceló justo antes de registrar el proceso
            _kill(proc, container)
        last_emit = 0.0
        pending: list[str] = []
        for line in proc.stdout:  # type: ignore[union-attr]
            log.write(line)
            pending.append(line.rstrip("\n"))
            t = time.time()
            if t - last_emit > 0.4 or len(pending) > 40:
                studies.emit(sid, "log", stage=stage, lines=pending[-40:])
                pending, last_emit = [], t
        if pending:
            studies.emit(sid, "log", stage=stage, lines=pending[-40:])
        rc = proc.wait()
        with _cur_lock:
            _current["proc"], _current["container"] = None, None
    if _current["cancel"]:
        raise Cancelled()
    return rc


def _kill(proc, container) -> None:
    if container:
        subprocess.run(["docker", "rm", "-f", container], capture_output=True)
    if proc and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


class Stage:
    """Etapa del modo completo: mide el tiempo y lo guarda en study.json (stages)."""

    def __init__(self, sid: str, key: str, label: str):
        self.sid, self.key, self.label = sid, key, label

    def __enter__(self):
        self.t0 = time.time()

        def add(meta):
            meta["stages"] = [s for s in meta["stages"] if s["key"] != self.key] + [
                {"key": self.key, "label": self.label, "status": "corriendo", "started": studies.now_iso(), "seconds": None}
            ]

        studies.mutate(self.sid, add)
        studies.emit(self.sid, "stage", key=self.key, label=self.label, status="corriendo")
        return self

    def __exit__(self, exc_type, exc, tb):
        secs = round(time.time() - self.t0, 1)
        status = "ok" if exc_type is None else ("cancelado" if exc_type is Cancelled else "error")

        def close(meta):
            for s in meta["stages"]:
                if s["key"] == self.key:
                    s.update(status=status, seconds=secs, ended=studies.now_iso())
                    if exc is not None and status == "error":
                        s["error"] = str(exc)

        if studies.exists(self.sid):
            studies.mutate(self.sid, close)
        studies.emit(self.sid, "stage", key=self.key, label=self.label, status=status, seconds=secs,
                     error=str(exc) if exc is not None and status == "error" else None)
        return False


# ---------------------------------------------------------------- series en study.json

def find_series(meta: dict, series_id: str) -> dict:
    for s in meta.get("series", []):
        if s["id"] == series_id:
            return s
    raise KeyError(series_id)


def set_series(sid: str, series_id: str, **changes) -> dict:
    """Actualiza una serie y avisa a la página."""
    out: dict = {}

    def fn(meta):
        s = find_series(meta, series_id)
        s.update(changes)
        out.update(s)

    studies.mutate(sid, fn)
    studies.emit(sid, "series", id=series_id, status=out.get("status"))
    return out


def _time_step(sid: str, series_id: str, step: str, seconds: float) -> None:
    def fn(meta):
        s = find_series(meta, series_id)
        s.setdefault("times", {})[step] = round(seconds, 1)

    studies.mutate(sid, fn)


def _sort_key(s: dict):
    return (s.get("number") or 0, s.get("time") or "", s["id"])


def valid_t1(meta: dict) -> dict | None:
    """La T1 que se usa para alinear: la más reciente que se convirtió bien."""
    t1s = [s for s in meta.get("series", []) if s.get("kind") == "anat" and s.get("path")
           and s.get("status") not in ("omitida", "llegando")]
    return max(t1s, key=_sort_key) if t1s else None


def label_of(s: dict) -> str:
    """Nombre de la tarea de una serie (código de FEAT o su descripción)."""
    return task_label(s.get("code"), s.get("description"), s["id"])


# ---------------------------------------------------------------- cola de trabajos

def enqueue(sid: str, kind: str, series: str | None = None, payload: dict | None = None) -> bool:
    """Encola un trabajo. Si ya hay uno igual esperando, no se repite."""
    with _cur_lock:
        for j in _jobs.values():
            if (j["sid"], j["kind"], j["series"]) == (sid, kind, series):
                return False
        jid = next(_seq)
        _jobs[jid] = {"sid": sid, "kind": kind, "series": series, "payload": payload or {}}
    _queue.put((PRIORITY[kind], jid, jid))
    return True


def cancel(sid: str) -> bool:
    """Detiene lo que esté corriendo de este estudio y saca de la cola sus trabajos pendientes."""
    dropped = []
    with _cur_lock:
        for jid, j in list(_jobs.items()):
            if j["sid"] == sid:
                _dropped.add(jid)
                dropped.append(j)
                del _jobs[jid]
        running = _current["sid"] == sid
        if running:
            _current["cancel"] = True
            proc, container = _current["proc"], _current["container"]
    for j in dropped:
        _mark_cancelled(sid, j)
    if running:
        _kill(proc, container)
    return running or bool(dropped)


def _mark_cancelled(sid: str, job: dict) -> None:
    if not studies.exists(sid):
        return
    if job["kind"] == "export":
        _set_export(sid, job["series"], status="error", error="Exportación detenida")
        return
    if job["series"]:
        try:
            set_series(sid, job["series"], status="cancelada", error=None)
        except KeyError:
            pass
    elif job["kind"] == "full":
        studies.update(sid, status="cancelado")
        studies.emit(sid, "status", status="cancelado")


def busy_with() -> str | None:
    return _current["sid"]


def current_job() -> dict | None:
    with _cur_lock:
        if not _current["sid"]:
            return None
        return {k: _current[k] for k in ("sid", "kind", "series")}


def queued_for(sid: str) -> list[dict]:
    with _cur_lock:
        # La cola es una sola para todos los estudios: `ahead` = trabajos que van antes (incluido el que corre).
        order = sorted(_jobs, key=lambda jid: (PRIORITY[_jobs[jid]["kind"]], jid))
        running = 1 if _current["sid"] else 0
        return [{"kind": _jobs[jid]["kind"], "series": _jobs[jid]["series"], "ahead": i + running}
                for i, jid in enumerate(order) if _jobs[jid]["sid"] == sid]


def shutdown() -> None:
    """Al apagar el motor: detiene el comando que esté corriendo (va en su propia sesión y quedaría huérfano).

    La serie conserva su estado, así que al volver a iniciar se reencola sola.
    """
    _closing.set()
    with _cur_lock:
        _current["cancel"] = True
        proc, container = _current["proc"], _current["container"]
    _kill(proc, container)
    if proc:
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)


def worker() -> None:
    while not _closing.is_set():
        _, _, jid = _queue.get()
        with _cur_lock:
            job = _jobs.pop(jid, None)
            skip = jid in _dropped or job is None or not studies.exists(job["sid"])
            _dropped.discard(jid)
            if not skip:
                _current.update(sid=job["sid"], kind=job["kind"], series=job["series"], cancel=False)
        if skip:
            _queue.task_done()
            continue
        sid, kind, series_id = job["sid"], job["kind"], job["series"]
        try:
            HANDLERS[kind](sid, series_id, job["payload"])
        except Cancelled:
            if not _closing.is_set():
                _mark_cancelled(sid, job)
        except Exception as exc:  # noqa: BLE001 — cualquier fallo se informa en la página
            if not _closing.is_set() and studies.exists(sid):
                msg = str(exc) if not isinstance(exc, KeyError) else f"Error interno del motor (KeyError {exc})"
                _mark_error(sid, job, msg)
        finally:
            with _cur_lock:
                _current.update(sid=None, kind=None, series=None, proc=None, container=None, cancel=False)
            _queue.task_done()


def _mark_error(sid: str, job: dict, msg: str) -> None:
    if job["kind"] == "export":  # la serie sigue lista; solo falla la exportación
        _set_export(sid, job["series"], status="error", error=msg)
        return
    if job["kind"] == "full":
        studies.update(sid, status="error", error=msg)
        studies.emit(sid, "status", status="error", error=msg)
        return
    if job["kind"] == "t1":
        studies.mutate(sid, lambda m: m.update(t1={"series": job["series"], "status": "error", "error": msg}))
    if job["kind"] == "align":
        # La alineación es un extra: si falla, el resultado sobre la BOLD sigue sirviendo.
        def fn(meta):
            s = find_series(meta, job["series"])
            s["status"] = "lista"
            if s.get("result"):
                s["result"]["align_error"] = msg

        studies.mutate(sid, fn)
        studies.emit(sid, "series", id=job["series"], status="lista")
        return
    if job["series"]:
        try:
            set_series(sid, job["series"], status="error", error=msg)
        except KeyError:
            pass


def start_worker() -> None:
    for sid, series_id, kind in studies.recover_after_restart():
        enqueue(sid, kind, series_id)
    threading.Thread(target=worker, daemon=True, name="motor-fmri").start()


# ---------------------------------------------------------------- llegada de una serie

def series_arrived(sid: str, series_id: str) -> None:
    """La serie terminó de copiarse a su carpeta (watch.py): se convierte y clasifica."""
    set_series(sid, series_id, status="en_cola", error=None)
    enqueue(sid, "convert", series_id)


def _series_dir(sid: str, s: dict) -> Path:
    return studies.study_dir(sid) / s["folder"]


def _pick_nifti(folder: Path) -> dict | None:
    """De lo que generó dcm2niix para una serie, la imagen principal (la BOLD más larga o la T1)."""
    items = []
    for p in sorted(folder.glob("*")):
        if p.is_file() and is_nifti(p):
            try:
                items.append(classify_nifti(p))
            except (ValueError, OSError):
                continue
    if not items:
        return None
    rank = {"bold_preproc": 3, "bold": 3, "bold_preproc_otro": 1, "anat": 2, "otro": 0}
    return max(items, key=lambda it: (rank.get(it["kind"], 0), it["nvols"], it["total_voxels"]))


def do_convert(sid: str, series_id: str, _payload: dict) -> None:
    meta = studies.load(sid)
    s = find_series(meta, series_id)
    folder = _series_dir(sid, s)
    nifti = folder / "nifti"
    t0 = time.time()
    if s.get("source") == "dicom":
        set_series(sid, series_id, status="convirtiendo")
        if nifti.exists():
            shutil.rmtree(nifti)
        nifti.mkdir(parents=True)
        # Mismos parámetros que la guía de validación, paso 2.
        rc = run_cmd(sid, f"{series_id}:dcm2niix", bioimg(
            f"dcm2niix -f '%d_%t' -p n -z y -b y -ba y -o {shlex.quote(str(nifti))} {shlex.quote(str(folder / 'dicom'))}"),
            log_path=folder / "logs" / "dcm2niix.log")
        if rc != 0:
            raise StageError(f"dcm2niix terminó con código {rc}")
        _time_step(sid, series_id, "dcm2niix", time.time() - t0)
    item = _pick_nifti(nifti)
    if item is None:
        raise StageError("La serie no generó ninguna imagen NIfTI")
    kind = item["kind"]
    if kind == "bold_preproc_otro":
        kind = "otro"  # fMRIPrep en otro espacio: se usa la de MNI152NLin6Asym_res-2
    changes = {k: item[k] for k in ("path", "nvols", "tr", "shape", "voxel_mm")}
    changes["kind"] = kind
    changes["error"] = None
    # "" = el usuario eligió "Otra": se procesa con la descripción como nombre.
    code = s["code_manual"] if s.get("code_manual") is not None else guess_code(f"{s.get('description', '')} {item['name']}")
    code = code or None
    changes["code"] = code if kind in BOLD_KINDS else None
    design = fsfmod.design_for(item["nvols"], item["tr"], s.get("template_manual")) if kind in BOLD_KINDS else None
    changes["design"] = design
    conf = None
    if kind == "bold_preproc":
        key = _bids_key(item["name"])
        conf = next((c for c in meta.get("confounds_files", []) if key and key in Path(c).name), None)
        changes["confounds"] = conf
    note = None
    if kind in BOLD_KINDS:
        if design and design.get("error"):
            note = design["error"]
        elif kind == "bold_preproc" and not settings.full_mode:
            note = "Las BOLD de fMRIPrep no se procesan en el servidor"
        elif kind == "bold_preproc" and not conf:
            note = "Faltan los confounds de esta BOLD preprocesada"
        status = "pendiente" if note else "en_cola"
    elif kind == "anat":
        status = "en_cola"
    else:
        status = "omitida"
        note = item.get("skip_note")
    changes["status"] = status
    changes["note"] = note
    # Paradigma que guardó el resonador (solo para avisar si no coincide con el diseño; no cambia FEAT).
    if kind in BOLD_KINDS and s.get("source") == "dicom":
        first = find_dicoms(folder / "dicom", limit=1)
        changes["paradigm_dicom"] = paradigma.from_dicom(first[0]) if first else None

    after: dict = {}

    def fn(meta):
        ser = find_series(meta, series_id)
        ser.update(changes)
        latest = valid_t1(meta)
        after["latest_t1"] = bool(latest and latest["id"] == series_id)

    studies.mutate(sid, fn)
    studies.emit(sid, "series", id=series_id, status=status)
    if status == "en_cola":
        if kind == "anat":
            if after.get("latest_t1"):  # con varias T1 se alinea con la más reciente
                enqueue(sid, "t1", series_id)
            else:
                set_series(sid, series_id, status="lista")
        else:
            enqueue(sid, "feat", series_id)


# ---------------------------------------------------------------- FEAT

def prepare_confounds(sid: str, code: str, conf: str | None, out: Path, log_path: Path) -> str | None:
    if not conf:
        return None
    if conf.endswith(".txt"):
        return conf
    out.mkdir(parents=True, exist_ok=True)
    # Guía de procesamiento, paso 9.2. El entorno bioimg vive solo en este bash.
    rc = run_cmd(sid, f"confounds:{code}", bioimg(
        f"fmri-confounds-extract --inputfilepath {shlex.quote(conf)} --outputdir {shlex.quote(str(out))}"),
        log_path=log_path)
    base = Path(conf).name.replace("_desc-confounds_timeseries.tsv", "")
    result = out / f"confounds-{base}.txt"
    if rc != 0 or not result.is_file():
        raise StageError("fmri-confounds-extract no generó el archivo de confounds")
    return str(result)


def run_feat(sid: str, stage: str, code: str, design: dict, bold: str, conf_txt: str | None,
             feat_root: Path, log_path: Path) -> Path:
    """Escribe el .fsf final desde la plantilla y corre `feat`. Devuelve la carpeta .feat.

    `code` es el nombre de la tarea (código de FEAT o la descripción de la serie, ya limpia).
    """
    if conf_txt:
        n = sum(1 for line in open(conf_txt, encoding="utf-8") if line.strip())
        if n != design["npts"]:
            raise StageError(f"{code}: los confounds tienen {n} filas y el diseño {design['npts']} volúmenes")
    feat_root.mkdir(parents=True, exist_ok=True)
    feat_dir = feat_root / f"{code}.feat"
    if feat_dir.exists():
        shutil.rmtree(feat_dir)
    hdr = read_header(bold)
    fsf_code = code if code in fsfmod.TASK_CODES else "TAREA"  # outputdir se reescribe en finalize
    text = fsfmod.finalize(fsfmod.fsf_for(settings.fsf_dir, design, fsf_code), bold_path=bold,
                           outputdir=str(feat_root / code), total_voxels=hdr["total_voxels"],
                           confounds_path=conf_txt)
    fsf_path = feat_root / f"{code}.fsf"
    fsf_path.write_text(text, encoding="utf-8")
    rc = run_cmd(sid, stage, f"feat {shlex.quote(str(fsf_path))}", login=True, log_path=log_path)
    if rc != 0 or not (feat_dir / "thresh_zstat1.nii.gz").is_file():
        raise StageError(f"FEAT no terminó bien (revisa {feat_dir.name}/report_log.html)")
    return feat_dir


def zstat_stats(path: Path) -> dict:
    try:
        r = subprocess.run(settings.bash(f"fslstats {shlex.quote(str(path))} -R -V"),
                           capture_output=True, text=True, timeout=60)
        vals = r.stdout.split()
        return {"z_min": float(vals[0]), "z_max": float(vals[1]), "voxels": int(float(vals[2]))}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


def fmriprep_motion(tsv: str | None) -> dict | None:
    if not tsv or not tsv.endswith(".tsv") or not Path(tsv).is_file():
        return None
    lines = Path(tsv).read_text(encoding="utf-8").splitlines()
    if not lines:
        return None
    head = lines[0].split("\t")
    try:
        fd_i = head.index("framewise_displacement")
    except ValueError:
        return None
    fd = []
    for row in lines[1:]:
        cols = row.split("\t")
        v = cols[fd_i] if fd_i < len(cols) else "n/a"
        fd.append(0.0 if v in ("n/a", "") else round(float(v), 4))
    return {"fd": fd, "fd_mean": round(sum(fd) / len(fd), 3) if fd else 0, "fd_max": max(fd) if fd else 0}


def feat_z_thresh(feat_dir: Path) -> float:
    """Umbral z de los clústeres con que corrió FEAT (fmri(z_thresh) del design.fsf; 2,3 en las plantillas)."""
    try:
        val = fsfmod.get_field((feat_dir / "design.fsf").read_text(encoding="utf-8", errors="replace"), "fmri(z_thresh)")
        return float(val) if val else 2.3
    except (OSError, ValueError):
        return 2.3


def add_paradigm(result: dict, found: dict | None, design: dict) -> None:
    """Compara el paradigma del DICOM con el diseño; si no coincide, el resultado queda para revisar."""
    cmp = paradigma.compare(found, design)
    result["paradigm"] = cmp
    chk = paradigma.check(cmp)
    if not chk:
        return
    result["checks"] = [c for c in result.get("checks", []) if c.get("key") != "paradigm"] + [chk]
    if chk["state"] == "warn" and result.get("verdict") == "sirve":
        result["verdict"] = "revisar"
        result["reason"] = f"{chk['label']}: {chk['note']}."


def build_result(sid: str, code: str, design: dict, feat_dir: Path, conf: str | None, in_mni: bool) -> dict:
    d = studies.study_dir(sid)
    rel = str(feat_dir.relative_to(d))
    ev = qc.evaluate(feat_dir, settings.motion_cutoff_mm)
    ev["motion"]["fmriprep"] = fmriprep_motion(conf)
    # map = clústeres significativos de FEAT; stat = z sin umbral (para mover el umbral en el visor).
    maps = {"map": f"{rel}/thresh_zstat1.nii.gz", "stat": f"{rel}/stats/zstat1.nii.gz"}
    views = {"bold": {"bg": f"{rel}/example_func.nii.gz", **maps}}
    if in_mni:
        views = {"mni": {"bg": "mni", **maps}, **views}
    return {
        "code": code,
        "design": {k: design[k] for k in ("numBlocks", "blockSeconds", "tr", "npts", "template")},
        "feat_dir": rel,
        "report": f"{rel}/report.html",
        "z_thresh": feat_z_thresh(feat_dir),
        "zstat": zstat_stats(feat_dir / "thresh_zstat1.nii.gz"),
        # Lateralidad: solo cuando el mapa ya está en MNI (si no, se calcula al alinear).
        "li": lateralidad.from_files(feat_dir / "thresh_zstat1.nii.gz", feat_dir / "stats" / "zstat1.nii.gz",
                                     feat_z_thresh(feat_dir)) if in_mni else None,
        "confounds": bool(conf),
        "views": views,
        "peaks": [],
        **ev,
    }


def do_feat(sid: str, series_id: str, _payload: dict) -> None:
    meta = studies.load(sid)
    s = find_series(meta, series_id)
    design, code = s.get("design") or {}, label_of(s)
    if not design or design.get("error"):
        raise StageError(s.get("note") or "La serie no tiene diseño")
    folder = _series_dir(sid, s)
    in_mni = s["kind"] == "bold_preproc"
    set_series(sid, series_id, status="feat", error=None, result=None)
    t0 = time.time()
    conf_txt = prepare_confounds(sid, code, s.get("confounds"), folder / "confounds",
                                 folder / "logs" / "confounds.log") if in_mni else None
    feat_dir = run_feat(sid, f"{series_id}:feat", code, design, s["path"], conf_txt, folder / "feat",
                        folder / "logs" / "feat.log")
    _time_step(sid, series_id, "feat", time.time() - t0)
    result = build_result(sid, code, design, feat_dir, s.get("confounds"), in_mni)
    add_paradigm(result, s.get("paradigm_dicom"), design)
    if in_mni:
        try:
            result["peaks"] = registro.peaks(result["clusters"], feat_dir / "thresh_zstat1.nii.gz", None,
                                                feat_dir / "cluster_mask_zstat1.nii.gz")
        except (OSError, subprocess.SubprocessError):
            result["peaks"] = []
    # Siempre se alinea: con la T1 3D si ya está lista; si no, directo de la BOLD al MNI (y cuando llegue la T1
    # se vuelve a alinear con ella).
    status = "lista" if in_mni else "alineando"
    set_series(sid, series_id, status=status, result=result)
    if status == "alineando":
        enqueue(sid, "align", series_id)


# ---------------------------------------------------------------- alineación

def do_t1(sid: str, series_id: str, _payload: dict) -> None:
    meta = studies.load(sid)
    s = find_series(meta, series_id)
    latest = valid_t1(meta)
    if not latest or latest["id"] != series_id:
        set_series(sid, series_id, status="lista")  # con varias T1 se usa la más reciente
        return
    if not registro.mni_path().is_file():
        raise StageError("No encuentro MNI152_T1_2mm_brain en $FSLDIR/data/standard")
    out = studies.study_dir(sid) / "reg" / series_id
    out.mkdir(parents=True, exist_ok=True)
    studies.mutate(sid, lambda m: m.update(t1={"series": series_id, "status": "preparando"}))
    set_series(sid, series_id, status="preparando")
    t0 = time.time()
    rc = run_cmd(sid, f"{series_id}:t1", registro.t1_script(s["path"], out), login=True,
                 log_path=_series_dir(sid, s) / "logs" / "t1.log")
    if rc != 0 or not (out / "T1_to_MNI.mat").is_file():
        raise StageError("No se pudo preparar la T1 (bet / flirt)")
    _time_step(sid, series_id, "t1", time.time() - t0)
    rel = str(out.relative_to(studies.study_dir(sid)))
    studies.mutate(sid, lambda m: m.update(t1={"series": series_id, "status": "lista", "dir": rel}))
    set_series(sid, series_id, status="lista")
    # Todo lo que ya pasó por FEAT se alinea con esta T1.
    meta = studies.load(sid)
    for b in meta.get("series", []):
        if b.get("kind") == "bold" and b.get("result") and b.get("status") in ("lista", "alineando"):
            if b["result"].get("t1_series") != series_id:
                set_series(sid, b["id"], status="alineando")
                enqueue(sid, "align", b["id"])


def do_align(sid: str, series_id: str, _payload: dict) -> None:
    """Lleva el mapa de FEAT al MNI (y a la T1 3D si la hay). Sin T1 3D va directo de la BOLD al MNI152 con
    12 grados de libertad, como hace FEAT cuando no tiene estructural: la ubicación es aproximada."""
    meta = studies.load(sid)
    s = find_series(meta, series_id)
    t1 = meta.get("t1") or {}
    latest = valid_t1(meta)
    with_t1 = t1.get("status") == "lista" and bool(latest) and latest["id"] == t1.get("series")
    d = studies.study_dir(sid)
    t1_dir = d / t1["dir"] if with_t1 else None
    feat_dir = d / s["result"]["feat_dir"]
    out = _series_dir(sid, s) / "reg"
    out.mkdir(parents=True, exist_ok=True)
    set_series(sid, series_id, status="alineando")
    t0 = time.time()
    rc = run_cmd(sid, f"{series_id}:align", registro.align_script(feat_dir, t1_dir, out), login=True,
                 log_path=_series_dir(sid, s) / "logs" / "alineacion.log")
    if rc != 0 or not (out / "thresh_MNI.nii.gz").is_file():
        raise StageError("La alineación al MNI152 no terminó (el resultado sobre la BOLD sigue sirviendo)")
    try:
        peaks = registro.peaks(s["result"].get("clusters", []), feat_dir / "example_func.nii.gz",
                               out / "func2MNI.mat", out / "clusters_MNI.nii.gz")
    except (OSError, subprocess.SubprocessError):
        peaks = []
    _time_step(sid, series_id, "alineacion", time.time() - t0)
    rel = str(out.relative_to(d))

    def fn(meta):
        ser = find_series(meta, series_id)
        res = ser["result"]
        views = {
            "mni": {"bg": "mni", "map": f"{rel}/thresh_MNI.nii.gz", "stat": f"{rel}/zstat_MNI.nii.gz"},
            "bold": {"bg": res["views"]["bold"]["bg"], "map": f"{rel}/thresh_bold.nii.gz",
                     "stat": f"{rel}/zstat_bold.nii.gz"},
        }
        if with_t1:
            views["t1"] = {"bg": f"{t1['dir']}/T1.nii.gz", "map": f"{rel}/thresh_T1.nii.gz", "stat": f"{rel}/zstat_T1.nii.gz"}
        res["views"] = views
        res.setdefault("z_thresh", feat_z_thresh(feat_dir))
        res["peaks"] = peaks
        res["align"] = "t1" if with_t1 else "directo"
        res["t1_series"] = t1["series"] if with_t1 else None
        res["t1_dicom"] = with_t1 and find_series(meta, t1["series"]).get("source") == "dicom"
        res["li"] = lateralidad.from_files(d / rel / "thresh_MNI.nii.gz", d / rel / "zstat_MNI.nii.gz", res["z_thresh"])
        res.pop("align_error", None)
        ser["status"] = "lista"

    studies.mutate(sid, fn)
    studies.emit(sid, "series", id=series_id, status="lista")


# ---------------------------------------------------------------- modo completo

def validate_full(meta: dict, body: dict) -> dict:
    """Arma el trabajo del modo completo con todas las BOLD procesables. Lanza ValueError si falta algo."""
    if body.get("lesion"):
        raise ValueError("Paciente con lesión: el modo completo automático no aplica. Haz la segmentación y el "
                         "registro ANTs de la guía (pasos 5–7) y fMRIPrep 8B; luego carga esa salida.")
    anat = valid_t1(meta)
    if not anat:
        raise ValueError("El modo completo necesita la anatómica T1")
    bolds = [s for s in sorted(meta.get("series", []), key=_sort_key)
             if s.get("kind") == "bold" and s.get("design") and not s["design"].get("error")]
    counts: dict[str, int] = {}
    for s in bolds:
        bl = _bids_label(label_of(s))
        counts[bl] = counts.get(bl, 0) + 1
    seen: dict[str, int] = {}
    tasks = []
    for s in bolds:
        bl = _bids_label(label_of(s))
        seen[bl] = seen.get(bl, 0) + 1
        run = seen[bl] if counts[bl] > 1 else None  # misma tarea repetida: run-01, run-02 (BIDS)
        name = label_of(s) + (f"_run{run}" if run else "")
        tasks.append({"series": s["id"], "code": name, "bids": bl, "run": run, "design": s["design"]})
    if not tasks:
        raise ValueError("No hay tareas sin preprocesar")
    if not settings.license_path.is_file():
        raise ValueError(f"No está la licencia de FreeSurfer en {settings.license_path}")
    return {"anat": anat["id"], "tasks": tasks}


def do_full(sid: str, _series: str | None, payload: dict) -> None:
    def start(meta):
        meta["results"] = []
        meta["run"] = {"mode": "completo", "tasks": [t["code"] for t in payload["tasks"]], "started": studies.now_iso()}
        meta["stages"] = []
        meta["status"] = "procesando"
        meta["error"] = None

    studies.mutate(sid, start)
    studies.emit(sid, "status", status="procesando")
    t0 = time.time()
    prepared = run_full_preproc(sid, payload)
    d = studies.study_dir(sid)
    anat_mni = d / "fmriprep_output" / "sub-01" / "anat" / "sub-01_space-MNI152NLin6Asym_res-2_desc-preproc_T1w.nii.gz"
    for task, bold, conf in prepared:
        code = task["code"]
        with Stage(sid, f"confounds:{code}", f"{code} · confounds (fmri-confounds-extract)"):
            conf_txt = prepare_confounds(sid, code, conf, d / "confounds", d / "logs" / f"confounds_{code}.log")
        with Stage(sid, f"feat:{code}", f"{code} · FEAT"):
            feat_dir = run_feat(sid, f"feat:{code}", code, task["design"], bold, conf_txt, d / "feat",
                                d / "logs" / f"feat_{code}.log")
        with Stage(sid, f"qc:{code}", f"{code} · control de calidad"):
            result = build_result(sid, code, task["design"], feat_dir, conf, in_mni=True)
            result["series"] = task["series"]
            add_paradigm(result, find_series(studies.load(sid), task["series"]).get("paradigm_dicom"), task["design"])
            if anat_mni.is_file():
                result["views"]["t1"] = {**result["views"]["mni"], "bg": str(anat_mni.relative_to(d))}
            try:
                result["peaks"] = registro.peaks(result["clusters"], feat_dir / "thresh_zstat1.nii.gz", None,
                                                feat_dir / "cluster_mask_zstat1.nii.gz")
            except (OSError, subprocess.SubprocessError):
                result["peaks"] = []
        studies.mutate(sid, lambda meta: meta["results"].append(result))
        studies.emit(sid, "result", code=code)

    def end(meta):
        meta["run"]["seconds"] = round(time.time() - t0, 1)
        meta["run"]["ended"] = studies.now_iso()
        meta["status"] = "terminado"

    studies.mutate(sid, end)
    studies.emit(sid, "status", status="terminado")


def _bids_label(code: str) -> str:
    return "".join(c for c in code if c.isalnum()).lower() or "tarea"


def _bids_name(t: dict) -> str:
    """task-motorder o task-motorder_run-02 (si la tarea se repitió)."""
    return f"task-{t['bids']}" + (f"_run-{t['run']:02d}" if t.get("run") else "")


def _copy_with_sidecar(src: str, dst_base: Path, extra: dict) -> None:
    src_p = Path(src)
    dst = Path(str(dst_base) + ".nii.gz")
    if src.endswith(".nii.gz"):
        shutil.copyfile(src_p, dst)
    else:
        subprocess.run(["bash", "-c", f"gzip -c {shlex.quote(src)} > {shlex.quote(str(dst))}"], check=True)
    js_src = Path(src.removesuffix(".gz").removesuffix(".nii") + ".json")
    meta = {}
    if js_src.is_file():
        try:
            meta = json.loads(js_src.read_text(encoding="utf-8"))
        except ValueError:
            meta = {}
    meta.update(extra)
    Path(str(dst_base) + ".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def _chown_back(folder: Path, log_path: Path) -> None:
    """Devuelve los permisos (lo que la guía hace con sudo chown). Corre siempre, también al cancelar."""
    uid, gid = os.getuid(), os.getgid()
    cmd = ["docker", "run", "--rm", "--entrypoint", "chown", "-v", f"{folder}:/d",
           settings.fmriprep_image, "-R", f"{uid}:{gid}", "/d"]
    with open(log_path, "a", encoding="utf-8") as log:
        log.write("\n$ " + " ".join(shlex.quote(c) for c in cmd) + "\n")
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)


def run_full_preproc(sid: str, payload: dict) -> list[tuple[dict, str, str]]:
    meta = studies.load(sid)
    sel = {s["id"]: s for s in meta.get("series", [])}
    d = studies.study_dir(sid)
    bids = d / "bids_output"
    subj = "01"
    with Stage(sid, "bids", "Organización BIDS"):
        if bids.exists():
            shutil.rmtree(bids)
        (bids / f"sub-{subj}" / "anat").mkdir(parents=True)
        (bids / f"sub-{subj}" / "func").mkdir(parents=True)
        (bids / "dataset_description.json").write_text(json.dumps(
            {"Name": "fMRI Copilot", "BIDSVersion": "1.9.0", "DatasetType": "raw"}, indent=2), encoding="utf-8")
        (bids / ".bidsignore").write_text("extra_data/\nsub-*_ct.*\n*_label-lesion_roi.nii.gz\n*_label-lesion_mask.nii.gz\n",
                                          encoding="utf-8")
        anat = sel[payload["anat"]]
        _copy_with_sidecar(anat["path"], bids / f"sub-{subj}" / "anat" / f"sub-{subj}_T1w", {})
        for t in payload["tasks"]:
            s = sel[t["series"]]
            _copy_with_sidecar(s["path"], bids / f"sub-{subj}" / "func" / f"sub-{subj}_{_bids_name(t)}_bold",
                               {"TaskName": t["bids"], "RepetitionTime": t["design"]["tr"]})
    with Stage(sid, "bids-validator", "Validación BIDS"):
        # Guía, paso 4: los warnings no detienen; los errores sí.
        name = f"fmricopilot-{sid}-validator"
        rc = run_cmd(sid, "bids-validator", (
            f"docker run --rm --name {name} -v {shlex.quote(str(bids))}:/data:ro "
            f"{shlex.quote(settings.validator_image)} /data"), container=name)
        if rc != 0:
            raise StageError("El validador BIDS encontró errores (ver registro). Revisa las series elegidas.")
    out = d / "fmriprep_output"
    out.mkdir(exist_ok=True)
    settings.templateflow_home.mkdir(parents=True, exist_ok=True)
    with Stage(sid, "fmriprep", "fMRIPrep (paso 8A)"):
        name = f"fmricopilot-{sid}-fmriprep"
        # Guía de procesamiento, paso 8A (paciente SIN lesión), sin -ti.
        cmd = (
            f"docker run --rm --name {name} "
            f"-v {shlex.quote(str(bids))}:/data:ro "
            f"-v {shlex.quote(str(out))}:/out "
            f"--tmpfs /work:exec,mode=777 "
            f"-v {shlex.quote(str(settings.license_path))}:/opt/freesurfer/license.txt:ro "
            f"-v {shlex.quote(str(settings.templateflow_home))}:/templateflow "
            f"-e TEMPLATEFLOW_HOME=/templateflow "
            f"-e PYTHONUNBUFFERED=1 "  # sin TTY, sin esto el registro llega solo al final
            f"{shlex.quote(settings.fmriprep_image)} "
            f"/data /out participant "
            f"--participant-label {subj} "
            f"--work-dir /work "
            f"--fs-no-reconall "
            f"--output-spaces MNI152NLin6Asym:res-2 T1w "
            f"--n_cpus {settings.fmriprep_ncpus} "
            f"--mem {settings.fmriprep_mem_mb} "
            f"--low-mem "
            f"--notrack"
        )
        try:
            rc = run_cmd(sid, "fmriprep", cmd, container=name)
        finally:
            _chown_back(out, d / "logs" / "fmriprep_chown.log")
        if rc != 0:
            raise StageError(f"fMRIPrep terminó con código {rc}")
    func = out / f"sub-{subj}" / "func"
    prepared = []
    for t in payload["tasks"]:
        name = _bids_name(t)
        bold = func / f"sub-{subj}_{name}_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz"
        conf = func / f"sub-{subj}_{name}_desc-confounds_timeseries.tsv"
        if not bold.is_file() or not conf.is_file():
            raise StageError(f"fMRIPrep no generó la BOLD MNI o los confounds de {t['code']}")
        prepared.append((t, str(bold), str(conf)))
    return prepared


# ---------------------------------------------------------------- exportar a DICOM

def _set_export(sid: str, series_id: str, **state) -> None:
    def fn(meta):
        res = find_series(meta, series_id).get("result")
        if res is not None:
            res["export"] = state

    studies.mutate(sid, fn)
    studies.emit(sid, "series", id=series_id, export=state.get("status"))


def export_source(meta: dict, sid: str) -> Path | None:
    """Un DICOM de la T1 usada en la alineación (de ahí salen la geometría y los datos del estudio)."""
    t1 = meta.get("t1") or {}
    if t1.get("status") != "lista":
        return None
    try:
        s = find_series(meta, t1["series"])
    except KeyError:
        return None
    if s.get("source") != "dicom":
        return None
    first = find_dicoms(_series_dir(sid, s) / "dicom", limit=1)
    return first[0] if first else None


def validate_export(meta: dict, sid: str, series_id: str) -> None:
    s = find_series(meta, series_id)
    res = s.get("result") or {}
    if s.get("kind") != "bold" or not res:
        raise ValueError("Solo se exportan las BOLD que ya pasaron por FEAT")
    if "t1" not in (res.get("views") or {}):
        raise ValueError("Para exportar hace falta la T1 3D (MPRAGE) alineada: sin ella el mapa solo está en el MNI")
    if not export_source(meta, sid):
        raise ValueError("La T1 no llegó como DICOM: no hay de dónde tomar la geometría ni los datos del estudio")


def do_export(sid: str, series_id: str, _payload: dict) -> None:
    meta = studies.load(sid)
    validate_export(meta, sid, series_id)
    s = find_series(meta, series_id)
    res = s["result"]
    d = studies.study_dir(sid)
    view = res["views"]["t1"]
    label = label_of(s)
    t0 = time.time()
    studies.emit(sid, "log", stage=f"{series_id}:export", lines=[f"Exportando {label} a DICOM (mapa sobre la T1)…"])
    summary = exportar.export_series(
        d / view["bg"], d / view["map"], export_source(meta, sid),
        _series_dir(sid, s) / "export" / f"{label}_dicom.zip",
        thr=float(res.get("z_thresh") or 2.3), description=f"fMRI {label}",
        series_number=9500 + int(s.get("number") or 0) % 100,
    )
    rel = str((_series_dir(sid, s) / "export" / f"{label}_dicom.zip").relative_to(d))
    _set_export(sid, series_id, status="lista", zip=rel, seconds=round(time.time() - t0, 1), **summary)
    studies.emit(sid, "log", stage=f"{series_id}:export",
                 lines=[f"DICOM listo: serie {summary['series_number']}, {summary['slices']} cortes ({rel})"])


HANDLERS = {"convert": do_convert, "feat": do_feat, "t1": do_t1, "align": do_align, "full": do_full,
            "export": do_export}
