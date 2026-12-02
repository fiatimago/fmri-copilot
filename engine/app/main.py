"""Motor local de fMRI Copilot (FastAPI). Escucha solo en 127.0.0.1; los datos no salen del equipo."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from . import pipeline, studies
from .config import VERSION, settings

ALLOWED_ORIGIN_RE = r"^(https://fiatimago\.github\.io|http://localhost(:\d+)?|http://127\.0\.0\.1(:\d+)?)$"
_origin_rx = re.compile(ALLOWED_ORIGIN_RE)

@contextlib.asynccontextmanager
async def lifespan(_app):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    pipeline.start_worker()
    yield


app = FastAPI(title="fMRI Copilot — motor local", version=VERSION, docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=ALLOWED_ORIGIN_RE,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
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
    return _get(sid)


def _safe_rel(rel: str) -> Path:
    p = PurePosixPath(rel.replace("\\", "/"))
    parts = [x for x in p.parts if x not in ("", ".", "/")]
    if not parts or any(x == ".." for x in parts):
        raise HTTPException(400, f"Ruta inválida: {rel}")
    return Path(*parts)


@app.post("/studies/{sid}/files")
async def upload_files(sid: str, files: list[UploadFile] = File(...), paths: list[str] = Form(default=[])):
    meta = _get(sid)
    if meta["status"] in ("procesando", "en_cola"):
        raise HTTPException(409, "El estudio se está procesando")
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


@app.post("/studies/{sid}/sources")
async def add_source(sid: str, request: Request):
    """Usa una carpeta que ya está en el equipo (no copia nada; se lee en su lugar)."""
    meta = _get(sid)
    if meta["status"] in ("procesando", "en_cola"):
        raise HTTPException(409, "El estudio se está procesando")
    body = await request.json()
    path = _to_wsl_path(str(body.get("path", "")))
    if not path.exists():
        raise HTTPException(400, f"No existe la ruta {path}")

    def add(m):
        if str(path) not in m["sources"]:
            m["sources"].append(str(path))

    meta = studies.mutate(sid, add)
    return {"sources": meta["sources"]}


@app.post("/studies/{sid}/scan")
def scan(sid: str):
    meta = _get(sid)
    if meta["status"] in ("procesando", "en_cola"):
        raise HTTPException(409, "El estudio ya está en proceso")
    pipeline.enqueue(sid, "scan")
    return {"queued": True}


@app.post("/studies/{sid}/run")
async def run(sid: str, request: Request):
    meta = _get(sid)
    if meta["status"] in ("procesando", "en_cola"):
        raise HTTPException(409, "El estudio ya está en proceso")
    body = await request.json()
    try:
        tasks = pipeline.validate_run(meta, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    payload = {"mode": body["mode"], "lesion": bool(body.get("lesion")), "anat": body.get("anat"), "tasks": tasks}
    pipeline.enqueue(sid, "run", payload)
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
def mni_background():
    fsldir = os.environ.get("FSLDIR", "")
    p = Path(fsldir) / "data" / "standard" / "MNI152_T1_2mm_brain.nii.gz"
    if not p.is_file():
        raise HTTPException(404, "No se encontró MNI152_T1_2mm_brain en FSLDIR")
    return FileResponse(p)


def main() -> None:
    import uvicorn

    # Las conexiones de progreso (SSE) quedan abiertas: sin este límite, Ctrl+C esperaría a que la página se cierre.
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
