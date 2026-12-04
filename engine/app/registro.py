"""Alineación mínima después de FEAT para ver el mapa sobre la T1 del paciente y sobre el MNI152.

No está en la guía de validación (allí el mapa se ve sobre la BOLD). Es lo justo para mostrarlo en otros
espacios sin tocar el análisis: FEAT ya corrió en el espacio de la BOLD y aquí solo se mueve el mapa.

  T1 (una vez por estudio):  fslreorient2std → robustfov (quita el cuello) → bet → flirt T1→MNI152 2 mm (12 GL)
  Cada tarea:                bet de example_func → flirt func→T1 (6 GL) → convert_xfm (func→MNI)
                             → flirt -applyxfm de thresh_zstat1 a la T1 y al MNI152
  Ubicación de los picos:    img2stdcoord + atlasquery (Harvard-Oxford)
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path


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


def align_script(feat_dir: Path, t1_dir: Path, out: Path) -> str:
    q = shlex.quote
    f, t, o, mni = q(str(feat_dir)), q(str(t1_dir)), q(str(out)), q(str(mni_path()))
    return " && ".join([
        "set -e",
        f"bet {f}/example_func {o}/func_brain -f 0.3",
        f"flirt -in {o}/func_brain -ref {t}/T1_brain -dof 6 -omat {o}/func2T1.mat",
        f"convert_xfm -omat {o}/func2MNI.mat -concat {t}/T1_to_MNI.mat {o}/func2T1.mat",
        f"flirt -in {f}/thresh_zstat1 -ref {t}/T1 -applyxfm -init {o}/func2T1.mat -out {o}/thresh_T1",
        f"flirt -in {f}/thresh_zstat1 -ref {mni} -applyxfm -init {o}/func2MNI.mat -out {o}/thresh_MNI",
    ])


def _sh(cmd: str, timeout: int = 120) -> str:
    r = subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True, timeout=timeout)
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


_ATLASES = ("Harvard-Oxford Cortical Structural Atlas", "Harvard-Oxford Subcortical Structural Atlas")
_IGNORE = re.compile(r"cerebral white matter|cerebral cortex", re.I)


def label_at(mm: list[float]) -> str | None:
    """Región más probable en Harvard-Oxford (cortical; si no hay, subcortical)."""
    c = ",".join(f"{v:g}" for v in mm)
    for atlas in _ATLASES:
        out = _sh(f"atlasquery -a {shlex.quote(atlas)} -c {shlex.quote(c)}", timeout=60)
        text = out.split("<br>", 1)[1] if "<br>" in out else out
        for part in text.split(","):
            m = re.match(r"\s*(\d+)%\s+(.+?)\s*$", part)
            if m and not _IGNORE.search(m.group(2)):
                return f"{m.group(2)} ({m.group(1)} %)"
    return None


def peaks(clusters: list[dict], img: Path, xfm: Path | None, n: int = 3) -> list[dict]:
    top = clusters[:n]
    mm = vox_to_mni(img, [c["vox"] for c in top], xfm)
    out = []
    for c, p in zip(top, mm):
        out.append({"voxels": c["voxels"], "z_max": c["z_max"], "mni": p, "label": label_at(p)})
    return out
