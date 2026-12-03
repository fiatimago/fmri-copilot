"""Lectura mínima de cabeceras NIfTI-1/2 (.nii y .nii.gz) sin dependencias externas."""
from __future__ import annotations

import gzip
import struct
from pathlib import Path


def _open(path: Path):
    return gzip.open(path, "rb") if str(path).endswith(".gz") else open(path, "rb")


def read_header(path: str | Path) -> dict:
    """Devuelve dims, tamaño de voxel y TR. Lanza ValueError si no es NIfTI."""
    path = Path(path)
    with _open(path) as fh:
        raw = fh.read(540)
    if len(raw) < 348:
        raise ValueError(f"{path.name}: archivo demasiado corto para ser NIfTI")
    for endian in ("<", ">"):
        (sizeof_hdr,) = struct.unpack(endian + "i", raw[:4])
        if sizeof_hdr == 348:
            dim = struct.unpack(endian + "8h", raw[40:56])
            pixdim = struct.unpack(endian + "8f", raw[76:108])
            (xyzt_units,) = struct.unpack(endian + "B", raw[123:124])
            break
        if sizeof_hdr == 540:
            dim = struct.unpack(endian + "8q", raw[16:80])
            pixdim = struct.unpack(endian + "8d", raw[104:168])
            (xyzt_units,) = struct.unpack(endian + "i", raw[500:504])
            break
    else:
        raise ValueError(f"{path.name}: no es un NIfTI válido")
    ndim = int(dim[0])
    shape = [int(d) for d in dim[1 : 1 + ndim]]
    nvols = shape[3] if ndim >= 4 else 1
    tr = float(pixdim[4]) if ndim >= 4 else 0.0
    # Unidades de tiempo: 8 = s, 16 = ms, 24 = µs
    t_units = xyzt_units & 0x38
    if t_units == 16:
        tr /= 1000.0
    elif t_units == 24:
        tr /= 1_000_000.0
    return {
        "ndim": ndim,
        "shape": shape,
        "nvols": nvols,
        "voxel_mm": [round(float(p), 3) for p in pixdim[1:4]],
        "tr": round(tr, 4),
        "total_voxels": (shape[0] * shape[1] * shape[2] * nvols) if ndim >= 3 else 0,
    }


def is_nifti(path: str | Path) -> bool:
    name = str(path).lower()
    return name.endswith(".nii") or name.endswith(".nii.gz")


def strip_ext(path: str | Path) -> str:
    s = str(path)
    for ext in (".nii.gz", ".nii"):
        if s.endswith(ext):
            return s[: -len(ext)]
    return s
