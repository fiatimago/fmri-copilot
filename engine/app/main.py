"""Motor local de fMRI Copilot (FastAPI). Escucha solo en 127.0.0.1; los datos no salen del equipo."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path, PurePosixPath

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from . import informe, pipeline, registro, studies, watch
from .fsf import TASK_CODES, design_for
from .config import VERSION, settings

ALLOWED_ORIGIN_RE = r"^(https://fiatimago\.github\.io|http://localhost(:\d+)?|http://127\.0\.0\.1(:\d+)?)$"
_origin_rx = re.compile(ALLOWED_ORIGIN_RE)

@contextlib.asynccontextmanager
async def lifespan(_app):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    pipeline.start_worker()
    watch.start_thread()
    yield


app = FastAPI(title="fMRI Copilot — motor local", version=VERSION, docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=ALLOWED_ORIGIN_RE,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    max_age=600,
)


# Contra DNS rebinding: solo se atiende a quien llama al motor por su nombre local.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.middleware("http")
async def guard_origin(request: Request, call_next):
    """Rechaza peticiones de otros orígenes (CORS solo protege la lectura, no el envío)."""
    origin = request.headers.get("origin")
    if origin and not _origin_rx.match(origin):
        return JSONResponse({"detail": "Origen no permitido"}, status_code=403)
    response = await call_next(request)
    # Chrome pide permiso explícito para que un sitio público hable con 127.0.0.1 (Private Network Access).
    if request.method == "OPTIONS" and request.headers.get("access-control-request-private-network"):
        response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response


def _which(cmd: str, login: bool = True) -> bool:
    r = subprocess.run(["bash", "-lc" if login else "-c", f"command -v {cmd}"], capture_output=True)
    return r.returncode == 0


_health_cache: dict = {}


def _tools() -> dict:
    if _health_cache:
        return _health_cache
    docker_ok = subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    images = ""
    if docker_ok:
        images = subprocess.run(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
                                capture_output=True, text=True).stdout
    dcm = subprocess.run(["bash", "-c", pipeline.bioimg("command -v dcm2niix && command -v fmri-confounds-extract")],
                         capture_output=True)
    _health_cache.update({
        "feat": _which("feat"),
        "bioimg": dcm.returncode == 0,
        "docker": docker_ok,
        "fmriprep": settings.fmriprep_image in images,
        "license": settings.license_path.is_file(),
        "templates": sorted(p.name for p in settings.fsf_dir.glob("*.fsf")),
        # Plantillas MNI152 de FSL (alineación y fondo del visor) y atlas de etiquetas (nombres de las áreas).
        "mni": all(p.is_file() for p in (registro.mni_path(1), registro.mni_path(2), registro.mni_mask())),
        "atlas": all(registro.atlas_image(n).is_file() for n in registro.LABEL_ATLASES),
        "fmriprep_image": settings.fmriprep_image,
        "license_path": str(settings.license_path),
    })
    return _health_cache


@app.get("/health")
def health():
    return {"ok": True, "version": VERSION, "busy": pipeline.busy_with(), "tools": _tools()}


@app.get("/studies")
def list_studies():
    return {"studies": studies.list_studies()}


@app.post("/studies")
async def create_study(request: Request):
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    meta = studies.new_study(str(body.get("label", "")))
    return meta


def _get(sid: str) -> dict:
    try:
        return studies.load(sid)
    except KeyError:
        raise HTTPException(404, "Estudio no encontrado")


@app.get("/studies/{sid}")
def get_study(sid: str):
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
        raise HTTPException(400, f"Ruta inválida: {rel}")
    return Path(*parts)


@app.post("/studies/{sid}/files")
async def upload_files(sid: str, files: list[UploadFile] = File(...), paths: list[str] = Form(default=[])):
    _get(sid)
    base = studies.study_dir(sid) / "input"
    saved = 0
    for i, up in enumerate(files):
        rel = _safe_rel(paths[i] if i < len(paths) and paths[i] else (up.filename or f"archivo_{i}"))
        dest = base / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "wb") as fh:
            await asyncio.to_thread(shutil.copyfileobj, up.file, fh, 4 * 1024 * 1024)
        saved += 1
    return {"saved": saved}


def _to_wsl_path(p: str) -> Path:
    p = p.strip().strip('"')
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", p)
    if m:
        return Path("/mnt") / m.group(1).lower() / m.group(2).replace("\\", "/")
    return Path(os.path.expanduser(p))


def _folder(raw: str) -> Path:
    path = _to_wsl_path(raw)
    if not raw.strip() or not path.is_absolute():
        raise HTTPException(400, "Escribe la ruta completa de la carpeta")
    if not path.is_dir():
        raise HTTPException(400, f"No existe la carpeta {path}")
    data = settings.data_dir.resolve()
    if path.resolve() == data or data in path.resolve().parents:
        raise HTTPException(400, "Esa carpeta es del motor; usa la carpeta de exportación")
    return path


@app.post("/studies/{sid}/watch")
async def start_watch(sid: str, request: Request):
    """Vigila la carpeta de exportación (no copia nada hasta que una serie termina de llegar)."""
    _get(sid)
    body = await request.json()
    path = _folder(str(body.get("path", "")))
    w = watch.start(sid, path)
    await asyncio.to_thread(watch.poll, sid)
    return {"watch": w}


@app.delete("/studies/{sid}/watch")
def stop_watch(sid: str):
    _get(sid)
    watch.stop(sid)
    return {"watch": studies.load(sid).get("watch")}


@app.post("/studies/{sid}/scan")
async def scan(sid: str):
    """Después de una subida: toma lo que llegó sin esperar el tiempo de calma."""
    _get(sid)
    n = await asyncio.to_thread(watch.poll, sid, True)
    return {"series": n}


RUNNING = ("llegando", "convirtiendo", "feat", "alineando", "preparando")


def _series(meta: dict, series_id: str) -> dict:
    try:
        return pipeline.find_series(meta, series_id)
    except KeyError:
        raise HTTPException(404, "Serie no encontrada")


@app.patch("/studies/{sid}/series/{series_id}")
async def edit_series(sid: str, series_id: str, request: Request):
    """Cambia la tarea de una serie (código de FEAT o "" = otra tarea, con la descripción como nombre)."""
    meta = _get(sid)
    s = _series(meta, series_id)
    body = await request.json()
    if s.get("status") in RUNNING:
        raise HTTPException(409, "La serie se está procesando")
    if "code" not in body:
        raise HTTPException(422, "Falta la tarea")
    code = body["code"] or ""
    if code and code not in TASK_CODES:
        raise HTTPException(422, "Tarea desconocida")
    if s.get("kind") not in pipeline.BOLD_KINDS:
        raise HTTPException(422, "Solo las BOLD tienen tarea")
    design = design_for(s["nvols"], s["tr"])
    changed = (code or None) != s.get("code")

    def fn(m):
        ser = pipeline.find_series(m, series_id)
        ser.update(code=code or None, code_manual=code, design=design)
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
def process_series(sid: str, series_id: str):
    """Vuelve a procesar una serie (después de un error o una cancelación)."""
    meta = _get(sid)
    s = _series(meta, series_id)
    if s.get("status") in RUNNING:
        raise HTTPException(409, "La serie se está procesando")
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
            raise HTTPException(422, s["note"])
        pipeline.set_series(sid, series_id, status="en_cola", error=None)
        pipeline.enqueue(sid, "feat", series_id)
    else:
        raise HTTPException(422, "Esta serie no se procesa")
    return {"queued": True}


@app.post("/studies/{sid}/series/{series_id}/realign")
def realign_series(sid: str, series_id: str):
    """Repite solo la alineación posterior a FEAT (por ejemplo, para resultados de antes del umbral libre)."""
    meta = _get(sid)
    s = _series(meta, series_id)
    if s.get("status") in RUNNING:
        raise HTTPException(409, "La serie se está procesando")
    if s.get("kind") != "bold" or not s.get("result"):
        raise HTTPException(422, "Solo se alinean las BOLD que ya pasaron por FEAT")
    if (meta.get("t1") or {}).get("status") != "lista":
        raise HTTPException(422, "Falta la T1 preparada")
    pipeline.set_series(sid, series_id, status="alineando")
    pipeline.enqueue(sid, "align", series_id)
    return {"queued": True}


@app.post("/studies/{sid}/series/{series_id}/export")
def export_series(sid: str, series_id: str):
    """Serie DICOM del mapa sobre la T1 (para Horos o el PACS)."""
    meta = _get(sid)
    _series(meta, series_id)
    try:
        pipeline.validate_export(meta, sid, series_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    if any(j["kind"] == "export" and j["series"] == series_id for j in pipeline.queued_for(sid)):
        raise HTTPException(409, "Ya está en cola")
    pipeline._set_export(sid, series_id, status="exportando")
    pipeline.enqueue(sid, "export", series_id)
    return {"queued": True}


@app.get("/studies/{sid}/informe")
def report_draft(sid: str):
    """Borrador de informe en texto, armado con lo que ya está en study.json."""
    from fastapi.responses import PlainTextResponse

    meta = _get(sid)
    return PlainTextResponse(informe.build(meta), headers={
        "Content-Disposition": f'attachment; filename="informe_borrador_{sid}.txt"'})


@app.post("/studies/{sid}/full")
async def run_full(sid: str, request: Request):
    """Modo completo (fMRIPrep) con las series válidas."""
    meta = _get(sid)
    if meta.get("status") == "procesando" or any(j["kind"] == "full" for j in pipeline.queued_for(sid)):
        raise HTTPException(409, "El modo completo ya está en proceso")
    body = await request.json()
    try:
        payload = pipeline.validate_full(meta, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    studies.update(sid, status="en_cola", error=None)
    studies.emit(sid, "status", status="en_cola")
    pipeline.enqueue(sid, "full", None, payload)
    return {"queued": True}


@app.post("/studies/{sid}/cancel")
def cancel(sid: str):
    _get(sid)
    return {"cancelled": pipeline.cancel(sid)}


@app.delete("/studies/{sid}")
def delete_study(sid: str):
    _get(sid)
    if pipeline.busy_with() == sid:
        raise HTTPException(409, "Cancela el procesamiento antes de borrar el estudio")
    watch.stop(sid)
    try:
        studies.delete(sid)  # si estaba en cola, el trabajador lo salta al no encontrarlo
    except PermissionError as exc:
        raise HTTPException(500, str(exc))
    return {"deleted": sid}


@app.get("/studies/{sid}/events")
async def events(sid: str, request: Request):
    _get(sid)
    try:
        start = int(request.headers.get("last-event-id") or request.query_params.get("after") or 0)
    except ValueError:
        start = 0

    async def gen():
        seq = start
        yield "retry: 3000\n\n"
        while True:
            if await request.is_disconnected():
                break
            evs = await asyncio.to_thread(studies.events_after, sid, seq, 10.0)
            if not evs:
                yield ": ping\n\n"
                continue
            for ev in evs:
                seq = ev["seq"]
                yield f"id: {seq}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/studies/{sid}/files/{rel:path}")
def get_file(sid: str, rel: str):
    _get(sid)
    base = studies.study_dir(sid).resolve()
    target = (base / _safe_rel(rel)).resolve()
    if base not in target.parents or not target.is_file():
        raise HTTPException(404, "Archivo no encontrado")
    media = "text/html" if target.suffix == ".html" else None
    return FileResponse(target, media_type=media)


@app.get("/recursos/mni")
def mni_background(res: int = 1):
    """Fondo del visor: MNI152 de FSL (1 mm se ve más nítido; los mapas están a 2 mm)."""
    if res not in (1, 2):
        raise HTTPException(400, "Resolución 1 o 2 mm")
    p = registro.mni_path(res)
    if not p.is_file():
        raise HTTPException(404, f"No se encontró MNI152_T1_{res}mm_brain en FSLDIR")
    return FileResponse(p)


@app.get("/recursos/atlas/{name}")
def atlas_image(name: str):
    """Atlas de etiquetas de FSL (2 mm, MNI152) para saber qué área hay bajo el cursor."""
    if name not in registro.LABEL_ATLASES:
        raise HTTPException(404, "Atlas desconocido")
    p = registro.atlas_image(name)
    if not p.is_file():
        raise HTTPException(404, f"No se encontró {p.name} en FSLDIR")
    return FileResponse(p)


@app.get("/recursos/atlas/{name}/etiquetas")
def atlas_labels(name: str):
    if name not in registro.LABEL_ATLASES:
        raise HTTPException(404, "Atlas desconocido")
    try:
        return registro.atlas_labels(name)
    except (OSError, ValueError) as exc:
        raise HTTPException(404, f"No se pudo leer el atlas: {exc}")


def main() -> None:
    import uvicorn

    # Las conexiones de progreso (SSE) quedan abiertas: sin este límite, Ctrl+C esperaría a que la página se cierre.
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
