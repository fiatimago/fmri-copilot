"""Alineación mínima después de FEAT para ver el mapa sobre la T1 del paciente y sobre el MNI152.

No está en la guía de validación (allí el mapa se ve sobre la BOLD). Es lo justo para mostrarlo en otros
espacios sin tocar el análisis: FEAT ya corrió en el espacio de la BOLD y aquí solo se mueve el mapa.

  T1 (una vez por estudio):  fslreorient2std → robustfov (quita el cuello) → bet → flirt T1→MNI152 2 mm (12 GL)
  Cada tarea:                bet de example_func → flirt func→T1 (6 GL) → convert_xfm (func→MNI)
                             → flirt -applyxfm de thresh_zstat1 a la T1 y al MNI152
  Máscara de cerebro:        fslmaths -mas (el mapa no se sale del cerebro al interpolar)
  Ubicación de los clústeres: img2stdcoord + atlasquery: Harvard-Oxford (giro), Talairach (lóbulo y área de
                             Brodmann), Juelich (área citoarquitectónica) y cobertura del clúster (-m)
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path

from .config import settings


def fsldir() -> Path:
    return Path(os.environ.get("FSLDIR", ""))


def mni_path(res: int = 2, brain: bool = True) -> Path:
    name = f"MNI152_T1_{res}mm{'_brain' if brain else ''}.nii.gz"
    return fsldir() / "data" / "standard" / name


def t1_script(t1: str, out: Path) -> str:
    q = shlex.quote
    o = q(str(out))
    return " && ".join([
        "set -e",
        f"fslreorient2std {q(t1)} {o}/T1_std",
        f"robustfov -i {o}/T1_std -r {o}/T1",
        f"bet {o}/T1 {o}/T1_brain",
        f"flirt -in {o}/T1_brain -ref {q(str(mni_path()))} -omat {o}/T1_to_MNI.mat -dof 12",
    ])


def mni_mask() -> Path:
    return fsldir() / "data" / "standard" / "MNI152_T1_2mm_brain_mask.nii.gz"


def align_script(feat_dir: Path, t1_dir: Path | None, out: Path) -> str:
    """Comandos para llevar el mapa de FEAT a la T1 y al MNI. Sin T1 (t1_dir=None), directo de la BOLD al MNI."""
    q = shlex.quote
    if t1_dir is None:
        return align_direct_script(feat_dir, out)
    f, t, o, mni, mask = (q(str(feat_dir)), q(str(t1_dir)), q(str(out)), q(str(mni_path())),
                          q(str(mni_mask())))
    return " && ".join([
        "set -e",
        f"bet {f}/example_func {o}/func_brain -f 0.3",
        f"flirt -in {o}/func_brain -ref {t}/T1_brain -dof 6 -omat {o}/func2T1.mat",
        f"convert_xfm -omat {o}/func2MNI.mat -concat {t}/T1_to_MNI.mat {o}/func2T1.mat",
        f"flirt -in {f}/thresh_zstat1 -ref {t}/T1 -applyxfm -init {o}/func2T1.mat -out {o}/thresh_T1",
        f"flirt -in {f}/thresh_zstat1 -ref {mni} -applyxfm -init {o}/func2MNI.mat -out {o}/thresh_MNI",
        # Solo dentro del cerebro: al interpolar, el mapa se derrama por fuera del borde.
        f"fslmaths {t}/T1_brain -bin {o}/T1_mask",
        f"fslmaths {o}/thresh_T1 -mas {o}/T1_mask {o}/thresh_T1",
        f"fslmaths {o}/thresh_MNI -mas {mask} {o}/thresh_MNI",
        f"fslmaths {f}/thresh_zstat1 -mas {o}/func_brain {o}/thresh_bold",
        # El z sin umbral, para mover el umbral en el visor y calcular la lateralidad (no cambia el análisis).
        f"flirt -in {f}/stats/zstat1 -ref {t}/T1 -applyxfm -init {o}/func2T1.mat -out {o}/zstat_T1",
        f"flirt -in {f}/stats/zstat1 -ref {mni} -applyxfm -init {o}/func2MNI.mat -out {o}/zstat_MNI",
        f"fslmaths {o}/zstat_T1 -mas {o}/T1_mask {o}/zstat_T1",
        f"fslmaths {o}/zstat_MNI -mas {mask} {o}/zstat_MNI",
        f"fslmaths {f}/stats/zstat1 -mas {o}/func_brain {o}/zstat_bold",
        # Clústeres en MNI para ver qué estructuras cubre cada uno.
        f"( [ ! -f {f}/cluster_mask_zstat1.nii.gz ] || flirt -in {f}/cluster_mask_zstat1 -ref {mni} -applyxfm "
        f"-init {o}/func2MNI.mat -interp nearestneighbour -out {o}/clusters_MNI )",
    ])


def align_direct_script(feat_dir: Path, out: Path) -> str:
    """Sin T1 3D (por ejemplo, solo una T1 TSE 2D): example_func → MNI152 2 mm con 12 grados de libertad, como
    FEAT cuando no tiene imagen estructural. Ubicación aproximada, suficiente para el atlas y la lateralidad."""
    q = shlex.quote
    f, o, mni, mask = q(str(feat_dir)), q(str(out)), q(str(mni_path())), q(str(mni_mask()))
    return " && ".join([
        "set -e",
        f"rm -f {o}/thresh_T1.nii.gz {o}/zstat_T1.nii.gz {o}/func2T1.mat",
        f"bet {f}/example_func {o}/func_brain -f 0.3",
        f"flirt -in {o}/func_brain -ref {mni} -dof 12 -omat {o}/func2MNI.mat",
        f"flirt -in {f}/thresh_zstat1 -ref {mni} -applyxfm -init {o}/func2MNI.mat -out {o}/thresh_MNI",
        f"fslmaths {o}/thresh_MNI -mas {mask} {o}/thresh_MNI",
        f"fslmaths {f}/thresh_zstat1 -mas {o}/func_brain {o}/thresh_bold",
        f"flirt -in {f}/stats/zstat1 -ref {mni} -applyxfm -init {o}/func2MNI.mat -out {o}/zstat_MNI",
        f"fslmaths {o}/zstat_MNI -mas {mask} {o}/zstat_MNI",
        f"fslmaths {f}/stats/zstat1 -mas {o}/func_brain {o}/zstat_bold",
        f"( [ ! -f {f}/cluster_mask_zstat1.nii.gz ] || flirt -in {f}/cluster_mask_zstat1 -ref {mni} -applyxfm "
        f"-init {o}/func2MNI.mat -interp nearestneighbour -out {o}/clusters_MNI )",
    ])


def _sh(cmd: str, timeout: int = 120) -> str:
    r = subprocess.run(settings.bash(cmd), capture_output=True, text=True, timeout=timeout)
    return r.stdout


def vox_to_mni(img: Path, vox: list[list[int]], xfm: Path | None) -> list[list[float]]:
    """Coordenadas de vóxel de `img` → mm en MNI152 (xfm=None si `img` ya está en MNI)."""
    if not vox:
        return []
    q = shlex.quote
    coords = "\n".join(" ".join(str(v) for v in c) for c in vox)
    xfm_opt = f"-xfm {q(str(xfm))}" if xfm else ""
    std = q(str(mni_path()))
    out = _sh(f"printf '%s\\n' {q(coords)} | img2stdcoord -img {q(str(img))} -std {std} {xfm_opt} -vox -")
    rows = []
    for line in out.splitlines():
        try:
            vals = [float(x) for x in line.split()]
        except ValueError:
            continue
        if len(vals) >= 3:
            rows.append([round(v, 1) for v in vals[:3]])
    return rows


HO_CORT = "Harvard-Oxford Cortical Structural Atlas"
HO_SUB = "Harvard-Oxford Subcortical Structural Atlas"
CEREB = "Cerebellar Atlas in MNI152 space after normalization with FLIRT"
TALAIRACH = "Talairach Daemon Labels"
JUELICH = "Juelich Histological Atlas"
_IGNORE = re.compile(r"cerebral white matter|cerebral cortex|^WM ", re.I)


def _query(atlas: str, mm: list[float]) -> str:
    c = ",".join(f"{v:g}" for v in mm)
    out = _sh(f"atlasquery -a {shlex.quote(atlas)} -c {shlex.quote(c)}", timeout=60)
    return out.split("<br>", 1)[1].strip() if "<br>" in out else ""


def parse_prob(text: str) -> list[tuple[int, str]]:
    """'45% GM Primary motor cortex BA4a L, 33% ...' → [(45, 'GM Primary motor cortex BA4a L'), ...]."""
    out = []
    for part in text.split(","):
        m = re.match(r"\s*(\d+)%\s+(.+?)\s*$", part)
        if m:
            out.append((int(m.group(1)), m.group(2)))
    return out


def parse_talairach(text: str) -> dict:
    """'Left Cerebrum.Frontal Lobe.Precentral Gyrus.Gray Matter.Brodmann area 4' → lóbulo, giro, BA."""
    parts = [p.strip() for p in text.split(".")]
    if len(parts) < 5:
        return {}
    keep = lambda v: None if v in ("*", "") else v  # noqa: E731
    ba = re.search(r"Brodmann area (\d+)", parts[4])
    lobe = keep(parts[1])
    if lobe and "Cerebellum" in parts[0]:
        lobe = f"Cerebellum, {lobe}"
    return {"lobe": lobe, "gyrus": keep(parts[2]), "ba": int(ba.group(1)) if ba else None}


def clean_juelich(name: str) -> str:
    return re.sub(r"\s+[LR]$", "", re.sub(r"^GM\s+", "", name))


def _best(entries: list[tuple[int, str]]) -> str | None:
    e = next((e for e in entries if not _IGNORE.search(e[1])), None)
    return f"{e[1]} ({e[0]} %)" if e else None


def label_at(mm: list[float]) -> str | None:
    """Giro o estructura más probable en Harvard-Oxford (cortical, subcortical o cerebelo)."""
    for atlas in (HO_CORT, HO_SUB, CEREB):
        best = _best(parse_prob(_query(atlas, mm)))
        if best:
            return best
    return None


def _coverage(mask_mni: Path, index: int, tmp: Path) -> list[str]:
    """Estructuras de Harvard-Oxford que cubre el clúster (probabilidad media dentro del clúster)."""
    q = shlex.quote
    m = tmp / f"cl{index}"
    out = _sh(f"fslmaths {q(str(mask_mni))} -thr {index} -uthr {index} -bin {q(str(m))} && "
              f"atlasquery -a {q(HO_CORT)} -m {q(str(m))}", timeout=60)
    items = []
    for line in out.split("<br>", 1)[-1].splitlines():
        name, _, val = line.rpartition(":")
        try:
            items.append((float(val), name.strip()))
        except ValueError:
            continue
    items.sort(reverse=True)
    return [n for v, n in items if v >= 5 and not _IGNORE.search(n)][:3]


def describe(cluster: dict, mm: list[float], mask_mni: Path | None, tmp: Path) -> dict:
    tal = parse_talairach(_query(TALAIRACH, mm))
    jue = [(p, clean_juelich(n)) for p, n in parse_prob(_query(JUELICH, mm)) if not n.startswith("WM ")]
    return {
        "voxels": cluster["voxels"], "z_max": cluster["z_max"], "mni": mm,
        "hemi": "izq" if mm[0] < 0 else "der" if mm[0] > 0 else "línea media",
        "label": label_at(mm),
        "lobe": tal.get("lobe"), "gyrus": tal.get("gyrus"), "ba": tal.get("ba"),
        "juelich": f"{jue[0][1]} ({jue[0][0]} %)" if jue else None,
        "covers": _coverage(mask_mni, cluster["index"], tmp) if mask_mni and mask_mni.is_file() else [],
    }


def peaks(clusters: list[dict], img: Path, xfm: Path | None, mask_mni: Path | None = None, n: int = 5) -> list[dict]:
    """Los n clústeres más grandes con su ubicación en varios atlas (consultas en paralelo)."""
    import tempfile
    from concurrent.futures import ThreadPoolExecutor

    top = clusters[:n]
    mm = vox_to_mni(img, [c["vox"] for c in top], xfm)
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(lambda cp: describe(cp[0], cp[1], mask_mni, Path(tmp)), zip(top, mm)))


# ---------------------------------------------------------------- atlas de etiquetas para el visor (cursor sobre el MNI)

# nombre corto → (xml, imagen de etiquetas 2 mm). En las imágenes "maxprob" el valor es índice + 1; en Talairach, el índice.
LABEL_ATLASES = {
    "ho-cort": ("HarvardOxford-Cortical.xml", "HarvardOxford/HarvardOxford-cort-maxprob-thr25-2mm.nii.gz"),
    "ho-sub": ("HarvardOxford-Subcortical.xml", "HarvardOxford/HarvardOxford-sub-maxprob-thr25-2mm.nii.gz"),
    "talairach": ("Talairach.xml", "Talairach/Talairach-labels-2mm.nii.gz"),
    "juelich": ("Juelich.xml", "Juelich/Juelich-maxprob-thr25-2mm.nii.gz"),
    "cerebelo": ("Cerebellum_MNIflirt.xml", "Cerebellum/Cerebellum-MNIflirt-maxprob-thr25-2mm.nii.gz"),
}


def atlas_image(name: str) -> Path:
    return fsldir() / "data" / "atlases" / LABEL_ATLASES[name][1]


def atlas_labels(name: str) -> dict[int, str]:
    """Valor de la imagen → nombre de la estructura, leído del XML de FSL."""
    import xml.etree.ElementTree as ET

    root = ET.parse(fsldir() / "data" / "atlases" / LABEL_ATLASES[name][0]).getroot()
    offset = 0 if (root.findtext("header/type") or "").strip().lower() == "label" else 1
    return {int(lab.get("index")) + offset: (lab.text or "").strip() for lab in root.iter("label")}
