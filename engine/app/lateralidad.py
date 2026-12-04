"""Índice de lateralidad (LI) de un mapa en MNI, sin dependencias externas.

LI = (I − D) / (I + D), contando los vóxeles activos de cada hemisferio (x < 0 en MNI = izquierdo).
+1 = toda la activación a la izquierda, −1 = toda a la derecha. Con menos de 10 vóxeles no se calcula.
Es el mismo cálculo que hace el visor (js/visor.js) cuando se mueve el umbral.
"""
from __future__ import annotations

from pathlib import Path

from .nifti import Volume, read_volume

MIN_VOXELS = 10


def compute(stat: Volume, thr: float = 0.0, mask: Volume | None = None) -> dict:
    """Vóxeles con stat > thr (y dentro de la máscara, si hay) por hemisferio."""
    nx, ny, nz = stat.dims
    A = stat.affine
    same = mask is not None and mask.dims == stat.dims
    if mask is not None and not same:
        raise ValueError("El mapa y la máscara no están en la misma rejilla")
    data = stat.data
    mdat = mask.data if mask is not None else None
    left = right = 0
    for k in range(nz):
        for j in range(ny):
            base = (k * ny + j) * nx
            xb = A[0][1] * j + A[0][2] * k + A[0][3]
            for i in range(nx):
                v = data[base + i]
                if not v > thr:
                    continue
                if mdat is not None and not mdat[base + i] > 0:
                    continue
                x = A[0][0] * i + xb
                if x < -0.5:
                    left += 1
                elif x > 0.5:
                    right += 1
    n = left + right
    return {"left": left, "right": right, "li": round((left - right) / n, 3) if n >= MIN_VOXELS else None}


def label(li: float | None) -> str:
    if li is None:
        return "no valorable (menos de 10 vóxeles activos)"
    if li >= 0.2:
        return "izquierda"
    if li <= -0.2:
        return "derecha"
    return "bilateral"


def from_files(thresh_mni: Path, zstat_mni: Path | None = None, z_thresh: float = 2.3) -> dict | None:
    """LI de los clústeres significativos de FEAT en MNI, con z ≥ umbral de FEAT (lo mismo que muestra el visor
    con la casilla de clústeres marcada). Al llevar el mapa al MNI se interpola: sin el umbral, los bordes de
    cada clúster sumarían vóxeles con z bajo."""
    try:
        mask = read_volume(thresh_mni)
        stat = read_volume(zstat_mni) if zstat_mni and Path(zstat_mni).is_file() else None
        res = compute(stat or mask, z_thresh - 1e-6, mask if stat else None)
    except (OSError, ValueError):
        return None
    res["umbral"] = f"clústeres de FEAT, z ≥ {z_thresh:g}".replace(".", ",")
    return res
