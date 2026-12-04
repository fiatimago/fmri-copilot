"""Detección de series: clasifica lo que se soltó en la página (DICOM, NIfTI, confounds)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .nifti import is_nifti, read_header, strip_ext

# Pistas en el nombre de la serie o archivo → código de tarea de FEAT (guía de procesamiento, 10.1).
# Tareas motoras que no son las de la guía (no tienen código): se procesan con su descripción como nombre.
OTHER_TASK = re.compile(r"grasp|tapping|finger|pinza|prensi", re.I)

TASK_HINTS = [
    (re.compile(r"motor.*(izq|left|_l\b|lh\b)|izq.*motor", re.I), "muni", "izq"),
    (re.compile(r"motor|muni|mano|hand", re.I), "muni", "der"),
    (re.compile(r"menv|no.?verbal", re.I), "menv", None),
    (re.compile(r"\bmev\b|task-mev|epis.*verbal|memoria.*verbal", re.I), "mev", None),
    (re.compile(r"lvv|viso.?verbal|visoverbal", re.I), "lvv", None),
    (re.compile(r"\blh\b|task-lh|historia|story", re.I), "lh", None),
]

ANAT_HINT = re.compile(r"t1|mprage|mpr|tfl3d|spgr|anat", re.I)
BOLD_HINT = re.compile(r"bold|ep2d|fmri|epi|func", re.I)
PREPROC_MNI = "space-MNI152NLin6Asym_res-2_desc-preproc_bold"
CONFOUNDS_TSV = "_desc-confounds_timeseries.tsv"

from .fsf import DESIGN_BY_NVOLS  # noqa: E402  (guía de validación, tabla 3.1)

# Series que Siemens deriva de la BOLD y que la guía no usa.
DERIVED_HINT = re.compile(r"moco|\bt-?maps?\b|ttest|mean_?&|physio", re.I)

DICOM_EXTS = {".dcm", ".ima", ""}


def looks_like_dicom(path: Path) -> bool:
    if path.suffix.lower() not in DICOM_EXTS and not re.fullmatch(r"\.\d+", path.suffix):
        return False
    try:
        with open(path, "rb") as fh:
            head = fh.read(132)
        return len(head) == 132 and head[128:132] == b"DICM"
    except OSError:
        return False


def find_dicoms(root: Path, limit: int | None = None) -> list[Path]:
    out = []
    for p in root.rglob("*"):
        if p.is_file() and looks_like_dicom(p):
            out.append(p)
            if limit and len(out) >= limit:
                break
    return out


def guess_task(name: str) -> tuple[str | None, str | None]:
    if OTHER_TASK.search(name):
        return None, None
    for rx, task, hand in TASK_HINTS:
        if rx.search(name):
            return task, hand
    m = re.search(r"task-([a-zA-Z0-9]+)", name)
    if m:
        t = m.group(1).lower()
        if t.startswith("motorizq"):
            return "muni", "izq"
        if t.startswith("motor"):
            return "muni", "der"
        if t in ("menv", "mev", "lh", "lvv"):
            return t, None
    return None, None


def task_code(task: str | None, hand: str | None) -> str | None:
    if task == "muni":
        return "MOTOR_IZQ" if hand == "izq" else "MOTOR_DER"
    return task.upper() if task in ("menv", "mev", "lh", "lvv") else None


def guess_code(name: str) -> str | None:
    return task_code(*guess_task(name))


def task_label(code: str | None, description: str | None, fallback: str) -> str:
    """Nombre de la tarea para carpetas y pestañas: el código de FEAT o, si no hay, la descripción limpia."""
    if code:
        return code
    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", description or "").strip("_")
    clean = re.sub(r"^((ep2d|bold|fmri|epi|func|fm)_+)+", "", clean, flags=re.I)[:40]  # prefijos de la secuencia
    return clean or fallback


def _sidecar(path: Path) -> dict:
    js = Path(strip_ext(path) + ".json")
    if js.is_file():
        try:
            return json.loads(js.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


def classify_nifti(path: Path) -> dict:
    hdr = read_header(path)
    meta = _sidecar(path)
    name = path.name
    desc = str(meta.get("SeriesDescription") or meta.get("ProtocolName") or "")
    label = f"{name} {desc}"
    tr = float(meta.get("RepetitionTime") or hdr["tr"] or 0)
    item = {
        "path": str(path),
        "name": name,
        "description": desc,
        "shape": hdr["shape"],
        "nvols": hdr["nvols"],
        "tr": round(tr, 4),
        "voxel_mm": hdr["voxel_mm"],
        "total_voxels": hdr["total_voxels"],
        "kind": "otro",
        "task": None,
        "hand": None,
        "design": None,
    }
    if DERIVED_HINT.search(label):
        item["kind"] = "otro"
    elif hdr["ndim"] >= 4 and hdr["nvols"] >= 10:
        item["kind"] = "bold_preproc" if PREPROC_MNI in name else ("bold_preproc_otro" if "desc-preproc_bold" in name else "bold")
        task, hand = guess_task(label)
        item["task"], item["hand"] = task, hand
        if hdr["nvols"] in DESIGN_BY_NVOLS:
            nb, dur = DESIGN_BY_NVOLS[hdr["nvols"]]
            item["design"] = {"numBlocks": nb, "blockSeconds": dur}
    elif hdr["ndim"] == 3 or hdr["nvols"] == 1:
        if ANAT_HINT.search(label) and max(hdr["voxel_mm"]) <= 1.6:
            item["kind"] = "anat"
        elif max(hdr["voxel_mm"]) <= 1.3 and min(hdr["shape"][:3]) >= 128:
            item["kind"] = "anat"
        elif ANAT_HINT.search(label):
            item["skip_note"] = (f"T1 en 2D (cortes de {max(hdr['voxel_mm']):.1f} mm): no sirve para alinear; "
                                 "los mapas van directo de la BOLD al MNI")
    return item


def classify_confounds(path: Path) -> dict:
    name = path.name
    task, hand = guess_task(name)
    kind = "confounds_tsv" if name.endswith(CONFOUNDS_TSV) else "confounds_txt"
    nrows = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            nrows = sum(1 for line in fh if line.strip())
        if kind == "confounds_tsv":
            nrows -= 1  # cabecera
    except OSError:
        pass
    return {"path": str(path), "name": name, "kind": kind, "task": task, "hand": hand, "nvols": nrows}


def scan_niftis(roots: list[Path]) -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()
    for root in roots:
        if not root.exists():
            continue
        candidates = [root] if root.is_file() else sorted(root.rglob("*"))
        for p in candidates:
            if not p.is_file() or str(p) in seen:
                continue
            seen.add(str(p))
            lower = p.name.lower()
            try:
                if is_nifti(p):
                    items.append(classify_nifti(p))
                elif lower.endswith(CONFOUNDS_TSV) or (lower.startswith("confounds-") and lower.endswith(".txt")):
                    items.append(classify_confounds(p))
            except (ValueError, OSError) as exc:
                items.append({"path": str(p), "name": p.name, "kind": "error", "error": str(exc)})
    pair_confounds(items)
    for i, it in enumerate(items, 1):
        it["id"] = f"s{i}"
    return items


def _bids_key(name: str) -> str | None:
    m = re.search(r"(sub-[a-zA-Z0-9]+(?:_ses-[a-zA-Z0-9]+)?_task-[a-zA-Z0-9]+(?:_acq-[a-zA-Z0-9]+)?(?:_run-[0-9]+)?)", name)
    return m.group(1) if m else None


def pair_confounds(items: list[dict]) -> None:
    """Asocia a cada BOLD preprocesada el archivo de confounds con la misma clave BIDS."""
    conf = [c for c in items if c["kind"] in ("confounds_tsv", "confounds_txt")]
    for it in items:
        if not it["kind"].startswith("bold"):
            continue
        key = _bids_key(it["name"])
        match = None
        if key:
            # se prefiere el .txt ya extraído; si no, el .tsv de fMRIPrep
            for kind in ("confounds_txt", "confounds_tsv"):
                match = next((c for c in conf if c["kind"] == kind and key in c["name"]), None)
                if match:
                    break
        it["confounds"] = match["path"] if match else None
