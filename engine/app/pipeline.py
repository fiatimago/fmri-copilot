"""Pipeline: detección de series, modo rápido y modo completo.

Fuente de verdad de los comandos: docs/guias/procesamiento_fmri.md y docs/guias/validacion_equipo.md.
Diferencias necesarias para correr sin terminal ni GUI (documentadas en la guía procesamiento_automatico.md):
  - `docker run` sin `-ti` y con `--name` para poder cancelar;
  - después de Docker, los permisos se devuelven con `chown` dentro del mismo contenedor (en vez de `sudo chown`);
  - FEAT se corre con `feat archivo.fsf`, sin DISPLAY y sin featwatcher.
"""
from __future__ import annotations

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
from . import studies
from .config import settings
from .nifti import read_header
from .series import find_dicoms, scan_niftis

_queue: "queue.Queue[tuple[str, str, dict]]" = queue.Queue()
_current: dict = {"sid": None, "proc": None, "container": None, "cancel": False}
_queued_cancel: set[str] = set()  # estudios cancelados mientras esperaban en la cola
_cur_lock = threading.Lock()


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


def run_cmd(sid: str, stage: str, cmd: str, *, login: bool = False, container: str | None = None, log_name: str | None = None) -> int:
    """Corre un comando en bash, transmite cada línea como evento y la guarda en logs/<stage>.log."""
    if _current["cancel"]:
        raise Cancelled()
    log_path = studies.study_dir(sid) / "logs" / f"{log_name or stage.replace(':', '_')}.log"
    argv = ["bash", "-lc" if login else "-c", cmd]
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
    """Contexto que mide el tiempo de una etapa y lo guarda en study.json."""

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


# ---------------------------------------------------------------- cola de trabajos

def enqueue(sid: str, kind: str, payload: dict | None = None) -> None:
    studies.update(sid, status="en_cola", error=None)
    studies.emit(sid, "status", status="en_cola")
    _queue.put((sid, kind, payload or {}))


def cancel(sid: str) -> bool:
    with _cur_lock:
        if _current["sid"] != sid:
            # Todavía en la cola: se marca para saltarlo cuando le toque.
            try:
                queued = studies.load(sid).get("status") == "en_cola"
            except KeyError:
                queued = False
            if queued:
                _queued_cancel.add(sid)
                studies.update(sid, status="cancelado")
                studies.emit(sid, "status", status="cancelado")
            return queued
        _current["cancel"] = True
        proc, container = _current["proc"], _current["container"]
    _kill(proc, container)
    return True


def busy_with() -> str | None:
    return _current["sid"]


def worker() -> None:
    while True:
        sid, kind, payload = _queue.get()
        if sid in _queued_cancel or not studies.exists(sid):
            _queued_cancel.discard(sid)
            _queue.task_done()
            continue
        with _cur_lock:
            _current.update(sid=sid, cancel=False)
        try:
            studies.update(sid, status="procesando")
            studies.emit(sid, "status", status="procesando")
            if kind == "scan":
                do_scan(sid)
                final = "listo"
            else:
                do_run(sid, payload)
                final = "terminado"
            studies.update(sid, status=final)
            studies.emit(sid, "status", status=final)
        except Cancelled:
            studies.update(sid, status="cancelado")
            studies.emit(sid, "status", status="cancelado")
        except Exception as exc:  # noqa: BLE001 — cualquier fallo se informa en la página
            if studies.exists(sid):  # si se borró mientras corría, no hay a quién avisar
                msg = str(exc) if not isinstance(exc, KeyError) else f"Error interno del motor (KeyError {exc})"
                studies.update(sid, status="error", error=msg)
                studies.emit(sid, "status", status="error", error=msg)
        finally:
            with _cur_lock:
                _current.update(sid=None, proc=None, container=None, cancel=False)
            _queue.task_done()


def start_worker() -> None:
    studies.recover_after_restart()
    threading.Thread(target=worker, daemon=True, name="motor-fmri").start()


# ---------------------------------------------------------------- detección de series

def input_roots(meta: dict) -> list[Path]:
    d = studies.study_dir(meta["id"])
    return [d / "input"] + [Path(p) for p in meta.get("sources", [])]


def do_scan(sid: str) -> None:
    meta = studies.load(sid)
    d = studies.study_dir(sid)
    roots = input_roots(meta)
    dicoms = [p for r in roots if r.exists() for p in find_dicoms(r)]
    scan_roots = list(roots)
    if dicoms:
        out = d / "nifti"
        out.mkdir(exist_ok=True)
        with Stage(sid, "dcm2niix", f"DICOM → NIfTI (dcm2niix, {len(dicoms)} archivos)"):
            for r in roots:
                if not r.exists() or not any(True for _ in find_dicoms(r, limit=1)):
                    continue
                # Mismos parámetros que la guía de validación, paso 2.
                rc = run_cmd(sid, "dcm2niix", bioimg(
                    f"dcm2niix -f '%d_%t' -p n -z y -b y -ba y -o {shlex.quote(str(out))} {shlex.quote(str(r))}"))
                if rc != 0:
                    raise StageError(f"dcm2niix terminó con código {rc}")
        scan_roots = [out] + [r for r in roots if r.exists()]
    with Stage(sid, "deteccion", "Detección de series"):
        items = scan_niftis(scan_roots)
        # un NIfTI que esté en input/ y además en nifti/ no se repite: se prefiere el convertido
    def put(meta):
        meta["series"] = items
        meta["has_dicom"] = bool(dicoms)

    studies.mutate(sid, put)
    studies.emit(sid, "series", count=len(items))


# ---------------------------------------------------------------- ejecución

def _series_by_id(meta: dict) -> dict[str, dict]:
    return {s["id"]: s for s in meta.get("series", [])}


def validate_run(meta: dict, payload: dict) -> list[dict]:
    """Revisa la solicitud antes de encolarla. Devuelve la lista de tareas normalizada."""
    mode = payload.get("mode")
    if mode not in ("rapido", "completo"):
        raise ValueError("Modo desconocido")
    if mode == "completo" and payload.get("lesion"):
        raise ValueError("Paciente con lesión: el modo completo automático no aplica. Haz la segmentación y el "
                         "registro ANTs de la guía (pasos 5–7) y fMRIPrep 8B; luego usa el modo rápido.")
    sel = _series_by_id(meta)
    tasks = payload.get("tasks") or []
    if not tasks:
        raise ValueError("No hay tareas para procesar")
    codes = set()
    out = []
    for t in tasks:
        s = sel.get(t.get("series"))
        if not s or not s["kind"].startswith("bold"):
            raise ValueError("Cada tarea necesita una serie BOLD")
        fsf_text = t.get("fsf") or ""
        fsfmod.check_against_templates(fsf_text, settings.fsf_dir)
        npts = int(fsfmod.get_field(fsf_text, "fmri(npts)") or 0)
        if npts != s["nvols"]:
            raise ValueError(f"{s['name']}: la serie tiene {s['nvols']} volúmenes y el diseño espera {npts}.")
        tr = float(fsfmod.get_field(fsf_text, "fmri(tr)") or 0)
        if s.get("tr") and abs(s["tr"] - tr) > 0.01:
            raise ValueError(f"{s['name']}: TR de la serie {s['tr']} s y del diseño {tr} s no coinciden.")
        code = str(t.get("code") or "").upper()
        if not code or not code.replace("_", "").isalnum():
            raise ValueError("Código de tarea inválido")
        if code in codes:
            raise ValueError(f"La tarea {code} está dos veces")
        codes.add(code)
        conf = t.get("confounds")
        if conf and not any(c["path"] == conf for c in meta["series"]):
            raise ValueError("Archivo de confounds desconocido")
        if mode == "rapido" and s["kind"] == "bold_preproc_otro":
            raise ValueError(f"{s['name']}: usa la BOLD en espacio MNI152NLin6Asym_res-2.")
        if mode == "completo" and s["kind"] != "bold":
            raise ValueError(f"{s['name']}: el modo completo necesita la BOLD sin preprocesar.")
        if mode == "rapido" and s["kind"] == "bold_preproc" and not conf:
            raise ValueError(f"{s['name']}: faltan los confounds de esta BOLD preprocesada.")
        out.append({"series": s["id"], "code": code, "taskId": t.get("taskId"), "fsf": fsf_text, "confounds": conf})
    if mode == "completo":
        anat = payload.get("anat")
        if not anat or sel.get(anat, {}).get("kind") != "anat":
            raise ValueError("El modo completo necesita la anatómica T1")
        if not settings.license_path.is_file():
            raise ValueError(f"No está la licencia de FreeSurfer en {settings.license_path}")
    return out


def do_run(sid: str, payload: dict) -> None:
    def start(meta):
        meta["results"] = []
        meta["run"] = {"mode": payload["mode"], "lesion": bool(payload.get("lesion")), "tasks": payload["tasks"],
                       "started": studies.now_iso()}
        meta["stages"] = [s for s in meta["stages"] if s["key"] in ("dcm2niix", "deteccion")]

    meta = studies.mutate(sid, start)
    t0 = time.time()
    if payload["mode"] == "completo":
        prepared = run_full_preproc(sid, payload)
    else:
        prepared = [(t, _series_by_id(meta)[t["series"]]["path"], t.get("confounds")) for t in payload["tasks"]]
    for task, bold, conf in prepared:
        run_task(sid, task, bold, conf)
    def end(meta):
        meta["run"]["seconds"] = round(time.time() - t0, 1)
        meta["run"]["ended"] = studies.now_iso()

    studies.mutate(sid, end)


def prepare_confounds(sid: str, code: str, conf: str | None) -> str | None:
    if not conf:
        return None
    if conf.endswith(".txt"):
        return conf
    out = studies.study_dir(sid) / "confounds"
    out.mkdir(exist_ok=True)
    with Stage(sid, f"confounds:{code}", f"{code} · confounds (fmri-confounds-extract)"):
        # Guía de procesamiento, paso 9.2. El entorno bioimg vive solo en este bash.
        rc = run_cmd(sid, f"confounds:{code}", bioimg(
            f"fmri-confounds-extract --inputfilepath {shlex.quote(conf)} --outputdir {shlex.quote(str(out))}"))
        base = Path(conf).name.replace("_desc-confounds_timeseries.tsv", "")
        result = out / f"confounds-{base}.txt"
        if rc != 0 or not result.is_file():
            raise StageError("fmri-confounds-extract no generó el archivo de confounds")
    return str(result)


def run_task(sid: str, task: dict, bold: str, conf: str | None) -> None:
    code = task["code"]
    d = studies.study_dir(sid)
    feat_root = d / "feat"
    feat_root.mkdir(exist_ok=True)
    conf_txt = prepare_confounds(sid, code, conf)
    if conf_txt:
        n = sum(1 for line in open(conf_txt, encoding="utf-8") if line.strip())
        npts = int(fsfmod.get_field(task["fsf"], "fmri(npts)") or 0)
        if n != npts:
            raise StageError(f"{code}: los confounds tienen {n} filas y el diseño {npts} volúmenes")
    hdr = read_header(bold)
    name = code
    i = 2
    while (feat_root / f"{name}.feat").exists():
        name = f"{code}_{i}"
        i += 1
    outputdir = feat_root / name
    text = fsfmod.finalize(task["fsf"], bold_path=bold, outputdir=str(outputdir),
                           total_voxels=hdr["total_voxels"], confounds_path=conf_txt)
    fsf_path = feat_root / f"{name}.fsf"
    fsf_path.write_text(text, encoding="utf-8")
    with Stage(sid, f"feat:{code}", f"{code} · FEAT"):
        rc = run_cmd(sid, f"feat:{code}", f"feat {shlex.quote(str(fsf_path))}", login=True)
        feat_dir = Path(str(outputdir) + ".feat")
        if rc != 0 or not (feat_dir / "thresh_zstat1.nii.gz").is_file():
            raise StageError(f"FEAT no terminó bien para {code} (revisa {feat_dir}/report_log.html)")
    with Stage(sid, f"qc:{code}", f"{code} · control de calidad"):
        result = build_result(sid, task, bold, conf, feat_dir)
    studies.mutate(sid, lambda meta: meta["results"].append(result))
    studies.emit(sid, "result", code=code)


def _read_series(path: Path) -> list[float]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().split():
        try:
            out.append(round(float(line), 4))
        except ValueError:
            pass
    return out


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


def zstat_stats(path: Path) -> dict:
    try:
        r = subprocess.run(["bash", "-lc", f"fslstats {shlex.quote(str(path))} -R -V"],
                           capture_output=True, text=True, timeout=60)
        vals = r.stdout.split()
        return {"z_min": float(vals[0]), "z_max": float(vals[1]), "voxels": int(float(vals[2]))}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


def build_result(sid: str, task: dict, bold: str, conf: str | None, feat_dir: Path) -> dict:
    mc = feat_dir / "mc"
    abs_ = _read_series(mc / "prefiltered_func_data_mcf_abs.rms")
    rel = _read_series(mc / "prefiltered_func_data_mcf_rel.rms")
    max_abs = max(abs_) if abs_ else None
    hdr = read_header(bold)
    is_mni = hdr["shape"][:3] == [91, 109, 91]
    d = studies.study_dir(sid)
    rel_feat = str(feat_dir.relative_to(d))
    qc = {
        "abs": abs_, "rel": rel,
        "max_abs": max_abs, "mean_rel": round(sum(rel) / len(rel), 4) if rel else None,
        "cutoff_mm": settings.motion_cutoff_mm,
        "pass": (max_abs is not None and max_abs <= settings.motion_cutoff_mm),
        "fmriprep": fmriprep_motion(conf),
    }
    return {
        "code": task["code"],
        "taskId": task.get("taskId"),
        "series": Path(bold).name,
        "feat_dir": rel_feat,
        "report": f"{rel_feat}/report.html",
        "thresh_zstat": f"{rel_feat}/thresh_zstat1.nii.gz",
        "background": "mni" if is_mni else f"{rel_feat}/example_func.nii.gz",
        "space": "MNI152NLin6Asym 2 mm" if is_mni else "nativo (BOLD)",
        "confounds": bool(conf),
        "zstat": zstat_stats(feat_dir / "thresh_zstat1.nii.gz"),
        "qc": qc,
    }


# ---------------------------------------------------------------- modo completo

def _bids_label(code: str) -> str:
    return code.replace("_", "").lower()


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
    sel = _series_by_id(meta)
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
            label = _bids_label(t["code"])
            tr = float(fsfmod.get_field(t["fsf"], "fmri(tr)") or s.get("tr") or 2.0)
            _copy_with_sidecar(s["path"], bids / f"sub-{subj}" / "func" / f"sub-{subj}_task-{label}_bold",
                               {"TaskName": label, "RepetitionTime": tr})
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
        label = _bids_label(t["code"])
        bold = func / f"sub-{subj}_task-{label}_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz"
        conf = func / f"sub-{subj}_task-{label}_desc-confounds_timeseries.tsv"
        if not bold.is_file() or not conf.is_file():
            raise StageError(f"fMRIPrep no generó la BOLD MNI o los confounds de {t['code']}")
        prepared.append((t, str(bold), str(conf)))
    return prepared
