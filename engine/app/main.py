"""Motor de fMRI Copilot.

Modo local: escucha solo en 127.0.0.1; los datos no salen del equipo.
Modo servidor (FMRI_MODE=servidor): atiende la red, sirve también la página (docs/) y pide iniciar sesión.

Servidor propio con la biblioteca estándar (web.py): rutas, CORS, Host/Origin y eventos en vivo.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

from . import informe, pipeline, registro, studies, watch
from .auth import Auth, AuthError
from .config import REPO_DIR, VERSION, settings
from .estaticos import Static
from .fsf import TASK_CODES, design_for
from .web import App, EventStream, FileResponse, HTTPError, Request, Response, access_logger

ALLOWED_ORIGIN_RE = r"^(https://fiatimago\.github\.io|http://localhost(:\d+)?|http://127\.0\.0\.1(:\d+)?)$"

# Contra DNS rebinding: solo se atiende a quien llama al motor por uno de sus nombres.
app = App(ALLOWED_ORIGIN_RE, settings.allowed_hosts)


def configure_server() -> None:
    """Modo servidor: sesión obligatoria, la página en el mismo origen y registro de accesos."""
    app.hosts = settings.allowed_hosts
    app.auth = Auth.from_settings(settings)
    app.static = Static(REPO_DIR / "docs")
    app.access_log = access_logger(settings.log_dir)


def _local_mode() -> None:
    """Para lo que solo tiene sentido en el equipo del usuario."""
    if settings.server:
        raise HTTPError(403, "No disponible en el servidor")


def _which(cmd: str) -> bool:
    """¿Está el comando en el PATH de una sesión de login (donde ~/.profile carga FSL)?"""
    return subprocess.run(settings.bash(f"command -v {cmd}"), capture_output=True).returncode == 0


_health_cache: dict = {}


def _fsl_tools() -> dict:
    return {
        "feat": _which("feat"),
        "templates": sorted(p.name for p in settings.fsf_dir.glob("*.fsf")),
        # Plantillas MNI152 de FSL (alineación y fondo del visor) y atlas de etiquetas (nombres de las áreas).
        "mni": all(p.is_file() for p in (registro.mni_path(1), registro.mni_path(2), registro.mni_mask())),
        "atlas": all(registro.atlas_image(n).is_file() for n in registro.LABEL_ATLASES),
    }


def _quick_tools() -> dict:
    """Solo lo del modo rápido: FSL y dcm2niix (sin Docker, fMRIPrep, licencia ni confounds)."""
    dcm = subprocess.run(["bash", "-c", pipeline.bioimg("command -v dcm2niix")], capture_output=True)
    return {**_fsl_tools(), "dcm2niix": dcm.returncode == 0}


def _free_gb() -> float:
    return shutil.disk_usage(settings.data_dir).free / 1e9


def _tools() -> dict:
    if _health_cache:
        return _health_cache
    if not settings.full_mode:
        tools = _quick_tools()
        if tools["feat"] and tools["dcm2niix"]:  # si falta algo, se vuelve a revisar la próxima vez
            _health_cache.update(tools)
        return tools
    docker_ok = subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    images = ""
    if docker_ok:
        images = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
                                capture_output=True, text=True).stdout
    dcm = subprocess.run(["bash", "-c", pipeline.bioimg("command -v dcm2niix && command -v fmri-confounds-extract")],
                         capture_output=True)
    _health_cache.update({
        **_fsl_tools(),
        "bioimg": dcm.returncode == 0,
        "docker": docker_ok,
        "fmriprep": settings.fmriprep_image in images,
        "license": settings.license_path.is_file(),
        "fmriprep_image": settings.fmriprep_image,
        "license_path": str(settings.license_path),
    })
    return _health_cache


@app.get("/health")
def health(req: Request):
    out = {"ok": True, "version": VERSION, "busy": pipeline.busy_with(), "tools": _tools()}
    if settings.server:
        free = _free_gb()
        out.update(mode="servidor", full=settings.full_mode, max_upload_mb=settings.max_upload_mb,
                   disk={"free_gb": round(free, 1), "min_gb": settings.min_free_gb, "low": free < settings.min_free_gb})
    return out


@app.post("/login")
def login(req: Request):
    if not app.auth:
        raise HTTPError(404, "No encontrado")
    body = req.json(limit=4096)
    try:
        token = app.auth.login(req.ip, str(body.get("usuario", "")), str(body.get("clave", "")))
    except AuthError as exc:
        raise HTTPError(exc.status, str(exc))
    return Response(b'{"ok": true}', headers={"Set-Cookie": app.auth.cookies(token, req.headers.get("Host", ""))})


@app.post("/logout")
def logout(req: Request):
    if not app.auth:
        raise HTTPError(404, "No encontrado")
    app.auth.logout(req.headers.get("Cookie"))
    return Response(b'{"ok": true}', headers={"Set-Cookie": app.auth.cookies(None)})


@app.get("/studies")
def list_studies(req: Request):
    return {"studies": studies.list_studies()}


@app.post("/studies")
def create_study(req: Request):
    meta = studies.new_study(str(req.json().get("label", "")))
    return meta


def _get(sid: str) -> dict:
    try:
        return studies.load(sid)
    except KeyError:
        raise HTTPError(404, "Estudio no encontrado")


@app.get("/studies/{sid}")
def get_study(req: Request, sid: str):
    meta = _get(sid)
    cur = pipeline.current_job()
    meta["live"] = {
        "watch": watch.status(sid),
        "queue": pipeline.queued_for(sid),
        "current": cur if cur and cur["sid"] == sid else None,
        "now": time.time(),
    }
    return meta


def _safe_rel(rel: str) -> Path:
    p = PurePosixPath(rel.replace("\\", "/"))
    parts = [x for x in p.parts if x not in ("", ".", "/")]
    if not parts or any(x == ".." for x in parts):
        raise HTTPError(400, f"Ruta inválida: {rel}")
    return Path(*parts)


@app.put("/studies/{sid}/input/{rel:path}")
def upload_file(req: Request, sid: str, rel: str):
    """Un archivo subido desde la página, en el cuerpo crudo del PUT (rel = su ruta dentro de la subida)."""
    _get(sid)
    dest = studies.study_dir(sid) / "input" / _safe_rel(rel)
    if settings.server:
        if req.length > settings.max_upload_mb * 1e6:
            raise HTTPError(413, f"El archivo pasa de {settings.max_upload_mb} MB")
        if _free_gb() - req.length / 1e9 < settings.min_free_gb:
            raise HTTPError(507, "No hay espacio en el servidor: borra estudios terminados")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as fh:
        size = req.save_to(fh)
    return {"saved": 1, "bytes": size}


def _to_wsl_path(p: str) -> Path:
    p = p.strip().strip('"')
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if m:
        return Path("/mnt") / m.group(1).lower() / m.group(2).replace("\\", "/")
    return Path(os.path.expanduser(p))


def _folder(raw: str) -> Path:
    path = _to_wsl_path(raw)
    if not raw.strip() or not path.is_absolute():
        raise HTTPError(400, "Escribe la ruta completa de la carpeta")
    if not path.is_dir():
        raise HTTPError(400, f"No existe la carpeta {path}")
    data = settings.data_dir.resolve()
    if path.resolve() == data or data in path.resolve().parents:
        raise HTTPError(400, "Esa carpeta es del motor; usa la carpeta de exportación")
    return path


@app.post("/studies/{sid}/watch")
def start_watch(req: Request, sid: str):
    """Vigila la carpeta de exportación (no copia nada hasta que una serie termina de llegar)."""
    _local_mode()
    _get(sid)
    body = req.json()
    path = _folder(str(body.get("path", "")))
    w = watch.start(sid, path)
    watch.poll(sid)
    return {"watch": w}


@app.delete("/studies/{sid}/watch")
def stop_watch(req: Request, sid: str):
    _get(sid)
    watch.stop(sid)
    return {"watch": studies.load(sid).get("watch")}


@app.post("/studies/{sid}/scan")
def scan(req: Request, sid: str):
    """Después de una subida: toma lo que llegó sin esperar el tiempo de calma."""
    _get(sid)
    n = watch.poll(sid, True)
    return {"series": n}


RUNNING = ("llegando", "convirtiendo", "feat", "alineando", "preparando")


def _series(meta: dict, series_id: str) -> dict:
    try:
        return pipeline.find_series(meta, series_id)
    except KeyError:
        raise HTTPError(404, "Serie no encontrada")


@app.patch("/studies/{sid}/series/{series_id}")
def edit_series(req: Request, sid: str, series_id: str):
    """Cambia la tarea de una serie (código de FEAT o "" = otra tarea, con la descripción como nombre)."""
    meta = _get(sid)
    s = _series(meta, series_id)
    body = req.json()
    if s.get("status") in RUNNING:
        raise HTTPError(409, "La serie se está procesando")
    if "code" not in body and "template" not in body:
        raise HTTPError(422, "Falta la tarea o la plantilla")
    if s.get("kind") not in pipeline.BOLD_KINDS:
        raise HTTPError(422, "Solo las BOLD tienen tarea")
    if s["kind"] == "bold_preproc" and not settings.full_mode:
        raise HTTPError(422, "Las BOLD de fMRIPrep no se procesan en el servidor")
    code = (body["code"] or "") if "code" in body else (s.get("code_manual") if s.get("code_manual") is not None else s.get("code") or "")
    if code and code not in TASK_CODES:
        raise HTTPError(422, "Tarea desconocida")
    # Plantilla: "" = automática (por el número de volúmenes); si no, una de las .fsf institucionales.
    template = (body["template"] or None) if "template" in body else s.get("template_manual")
    if template and not (settings.fsf_dir / template).is_file():
        raise HTTPError(422, "Plantilla desconocida")
    design = design_for(s["nvols"], s["tr"], template)
    changed = (code or None) != s.get("code") or design != s.get("design")

    def fn(m):
        ser = pipeline.find_series(m, series_id)
        ser.update(code=code or None, design=design, template_manual=template)
        if "code" in body:
            ser["code_manual"] = code
        if design.get("error"):
            ser.update(status="pendiente", note=design["error"])
        elif changed or ser.get("status") in ("pendiente", "error", "cancelada"):
            ser.update(status="en_cola", note=None, error=None, result=None)

    meta = studies.mutate(sid, fn)
    if pipeline.find_series(meta, series_id)["status"] == "en_cola":
        pipeline.enqueue(sid, "feat", series_id)
    studies.emit(sid, "series", id=series_id)
    return pipeline.find_series(studies.load(sid), series_id)


@app.post("/studies/{sid}/series/{series_id}/process")
def process_series(req: Request, sid: str, series_id: str):
    """Vuelve a procesar una serie (después de un error o una cancelación)."""
    meta = _get(sid)
    s = _series(meta, series_id)
    if s.get("status") in RUNNING:
        raise HTTPError(409, "La serie se está procesando")
    if not s.get("kind") or not s.get("path"):
        pipeline.series_arrived(sid, series_id)
    elif s["kind"] == "anat":
        latest = pipeline.valid_t1(meta)
        if not latest or latest["id"] != series_id:
            pipeline.set_series(sid, series_id, status="lista", error=None)  # se usa la T1 más reciente
            return {"queued": False}
        pipeline.set_series(sid, series_id, status="en_cola", error=None)
        pipeline.enqueue(sid, "t1", series_id)
    elif s["kind"] in pipeline.BOLD_KINDS:
        if s.get("note"):
            raise HTTPError(422, s["note"])
        pipeline.set_series(sid, series_id, status="en_cola", error=None)
        pipeline.enqueue(sid, "feat", series_id)
    else:
        raise HTTPError(422, "Esta serie no se procesa")
    return {"queued": True}


@app.post("/studies/{sid}/series/{series_id}/realign")
def realign_series(req: Request, sid: str, series_id: str):
    """Repite solo la alineación posterior a FEAT (por ejemplo, para resultados de antes del umbral libre)."""
    meta = _get(sid)
    s = _series(meta, series_id)
    if s.get("status") in RUNNING:
        raise HTTPError(409, "La serie se está procesando")
    if s.get("kind") != "bold" or not s.get("result"):
        raise HTTPError(422, "Solo se alinean las BOLD que ya pasaron por FEAT")
    pipeline.set_series(sid, series_id, status="alineando")
    pipeline.enqueue(sid, "align", series_id)
    return {"queued": True}


@app.post("/studies/{sid}/series/{series_id}/export")
def export_series(req: Request, sid: str, series_id: str):
    """Serie DICOM del mapa sobre la T1 (para Horos o el PACS)."""
    meta = _get(sid)
    _series(meta, series_id)
    try:
        pipeline.validate_export(meta, sid, series_id)
    except ValueError as exc:
        raise HTTPError(422, str(exc))
    if any(j["kind"] == "export" and j["series"] == series_id for j in pipeline.queued_for(sid)):
        raise HTTPError(409, "Ya está en cola")
    pipeline._set_export(sid, series_id, status="exportando")
    pipeline.enqueue(sid, "export", series_id)
    return {"queued": True}


@app.get("/studies/{sid}/informe")
def report_draft(req: Request, sid: str):
    """Borrador de informe en texto, armado con lo que ya está en study.json."""
    meta = _get(sid)
    return Response(informe.build(meta).encode(), 200, "text/plain; charset=utf-8",
                    {"Content-Disposition": f'attachment; filename="informe_borrador_{sid}.txt"'})


@app.post("/studies/{sid}/full")
def run_full(req: Request, sid: str):
    """Modo completo (fMRIPrep) con las series válidas."""
    if not settings.full_mode:
        raise HTTPError(403, "El procesamiento completo no está disponible en el servidor")
    meta = _get(sid)
    if meta.get("status") == "procesando" or any(j["kind"] == "full" for j in pipeline.queued_for(sid)):
        raise HTTPError(409, "El modo completo ya está en proceso")
    body = req.json()
    try:
        payload = pipeline.validate_full(meta, body)
    except ValueError as exc:
        raise HTTPError(422, str(exc))
    studies.update(sid, status="en_cola", error=None)
    studies.emit(sid, "status", status="en_cola")
    pipeline.enqueue(sid, "full", None, payload)
    return {"queued": True}


@app.post("/studies/{sid}/cancel")
def cancel(req: Request, sid: str):
    _get(sid)
    return {"cancelled": pipeline.cancel(sid)}


@app.delete("/studies/{sid}")
def delete_study(req: Request, sid: str):
    _get(sid)
    if pipeline.busy_with() == sid:
        raise HTTPError(409, "Cancela el procesamiento antes de borrar el estudio")
    watch.stop(sid)
    try:
        studies.delete(sid)  # si estaba en cola, el trabajador lo salta al no encontrarlo
    except PermissionError as exc:
        raise HTTPError(500, str(exc))
    return {"deleted": sid}


@app.get("/studies/{sid}/events")
def events(req: Request, sid: str):
    _get(sid)
    try:
        start = int(req.headers.get("Last-Event-ID") or req.query.get("after") or 0)
    except ValueError:
        start = 0

    def gen():
        seq = start
        yield "retry: 3000\n\n"
        while True:
            evs = studies.events_after(sid, seq, 10.0)
            if not evs:
                yield ": ping\n\n"  # si la página se cerró, escribir falla y la conexión termina
                continue
            for ev in evs:
                seq = ev["seq"]
                yield f"id: {seq}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return EventStream(gen())


@app.get("/studies/{sid}/files/{rel:path}")
def get_file(req: Request, sid: str, rel: str):
    _get(sid)
    base = studies.study_dir(sid).resolve()
    target = (base / _safe_rel(rel)).resolve()
    if base not in target.parents or not target.is_file():
        raise HTTPError(404, "Archivo no encontrado")
    return FileResponse(target)


@app.get("/recursos/mni")
def mni_background(req: Request):
    """Fondo del visor: MNI152 de FSL (1 mm se ve más nítido; los mapas están a 2 mm)."""
    res = int(req.query["res"]) if req.query.get("res", "1") in ("1", "2") else 0
    if res not in (1, 2):
        raise HTTPError(400, "Resolución 1 o 2 mm")
    p = registro.mni_path(res)
    if not p.is_file():
        raise HTTPError(404, f"No se encontró MNI152_T1_{res}mm_brain en FSLDIR")
    return FileResponse(p)


@app.get("/recursos/atlas/{name}")
def atlas_image(req: Request, name: str):
    """Atlas de etiquetas de FSL (2 mm, MNI152) para saber qué área hay bajo el cursor."""
    if name not in registro.LABEL_ATLASES:
        raise HTTPError(404, "Atlas desconocido")
    p = registro.atlas_image(name)
    if not p.is_file():
        raise HTTPError(404, f"No se encontró {p.name} en FSLDIR")
    return FileResponse(p)


@app.get("/recursos/atlas/{name}/etiquetas")
def atlas_labels(req: Request, name: str):
    if name not in registro.LABEL_ATLASES:
        raise HTTPError(404, "Atlas desconocido")
    try:
        return registro.atlas_labels(name)
    except (OSError, ValueError) as exc:
        raise HTTPError(404, f"No se pudo leer el atlas: {exc}")


def _stop(*_args) -> None:
    raise KeyboardInterrupt


def main() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    if settings.server:
        try:
            configure_server()
        except ValueError as exc:
            sys.exit(f"ERROR en engine/.env: {exc}")
    else:
        watch.start_thread()
    srv = app.server(settings.host, settings.port)  # antes de la cola: si el puerto está ocupado, no arranca nada
    pipeline.start_worker()
    signal.signal(signal.SIGTERM, _stop)  # server.sh stop
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        pipeline.shutdown()


if __name__ == "__main__":
    main()
