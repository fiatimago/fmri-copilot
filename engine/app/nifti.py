"""Lectura mínima de cabeceras NIfTI-1/2 (.nii y .nii.gz) sin dependencias externas."""
from __future__ import annotations

import gzip
import struct
import sys
from array import array
from dataclasses import dataclass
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


# ---------------------------------------------------------------- datos (primer volumen), sin numpy

_TYPES = {2: ("B", 1), 4: ("h", 2), 8: ("i", 4), 16: ("f", 4), 64: ("d", 8), 256: ("b", 1), 512: ("H", 2), 768: ("I", 4)}


@dataclass
class Volume:
    dims: tuple[int, int, int]
    vox: tuple[float, float, float]
    affine: list[list[float]]     # 3×4: vóxel (i, j, k) → mm
    data: array                   # primer volumen, orden x más rápido (como en el archivo)
    datatype: int

    def mm(self, i: float, j: float, k: float) -> tuple[float, float, float]:
        A = self.affine
        return tuple(A[r][0] * i + A[r][1] * j + A[r][2] * k + A[r][3] for r in range(3))  # type: ignore[return-value]


def _quat_affine(b, c, d, qx, qy, qz, vox, qfac) -> list[list[float]]:
    a = max(0.0, 1.0 - (b * b + c * c + d * d)) ** 0.5
    R = [
        [a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
        [2 * (b * c + a * d), a * a + c * c - b * b - d * d, 2 * (c * d - a * b)],
        [2 * (b * d - a * c), 2 * (c * d + a * b), a * a + d * d - c * c - b * b],
    ]
    s = [vox[0], vox[1], (-1 if qfac < 0 else 1) * vox[2]]
    return [[R[r][0] * s[0], R[r][1] * s[1], R[r][2] * s[2], t] for r, t in zip(range(3), (qx, qy, qz))]


def read_volume(path: str | Path) -> Volume:
    """Primer volumen de un NIfTI-1/2 con su matriz vóxel→mm (sform, o qform si no hay sform)."""
    path = Path(path)
    with _open(path) as fh:
        raw = fh.read()
    endian = "<" if struct.unpack("<i", raw[:4])[0] in (348, 540) else ">"
    size = struct.unpack(endian + "i", raw[:4])[0]
    if size == 348:
        dim = struct.unpack(endian + "8h", raw[40:56])
        dtype, = struct.unpack(endian + "h", raw[70:72])
        pix = struct.unpack(endian + "8f", raw[76:108])
        off, slope, inter = struct.unpack(endian + "3f", raw[108:120])
        qcode, scode = struct.unpack(endian + "2h", raw[252:256])
        q = struct.unpack(endian + "6f", raw[256:280])
        srow = [list(struct.unpack(endian + "4f", raw[o:o + 16])) for o in (280, 296, 312)]
        start = max(int(off), 352)
    elif size == 540:
        dtype, = struct.unpack(endian + "h", raw[12:14])
        dim = struct.unpack(endian + "8q", raw[16:80])
        pix = struct.unpack(endian + "8d", raw[104:168])
        off, = struct.unpack(endian + "q", raw[168:176])
        slope, inter = struct.unpack(endian + "2d", raw[176:192])
        qcode, scode = struct.unpack(endian + "2i", raw[344:352])
        q = struct.unpack(endian + "6d", raw[352:400])
        srow = [list(struct.unpack(endian + "4d", raw[o:o + 32])) for o in (400, 432, 464)]
        start = max(int(off), 544)
    else:
        raise ValueError(f"{path.name}: no es un NIfTI válido")
    if dtype not in _TYPES:
        raise ValueError(f"{path.name}: tipo de dato {dtype} no soportado")
    dims = (int(dim[1]), int(dim[2]) if dim[0] >= 2 else 1, int(dim[3]) if dim[0] >= 3 else 1)
    vox = tuple(abs(float(p)) or 1.0 for p in pix[1:4])
    if scode > 0:
        affine = srow
    elif qcode > 0:
        affine = _quat_affine(*q, vox, pix[0])
    else:
        affine = [[vox[0], 0, 0, 0], [0, vox[1], 0, 0], [0, 0, vox[2], 0]]
    code, width = _TYPES[dtype]
    n = dims[0] * dims[1] * dims[2]
    data = array(code)
    data.frombytes(raw[start:start + n * width])
    if len(data) != n:
        raise ValueError(f"{path.name}: el archivo está incompleto")
    if (endian == "<") != (sys.byteorder == "little"):
        data.byteswap()
    s = slope if slope == slope and slope != 0 else 1.0  # NaN o 0 = sin escala
    b = inter if inter == inter else 0.0
    if s != 1.0 or b != 0.0:
        data = array("f", (v * s + b for v in data))
    return Volume(dims, vox, affine, data, dtype)  # type: ignore[arg-type]
