import gzip
import struct
from pathlib import Path

from app import lateralidad
from app.nifti import read_volume


def write_volume(path: Path, shape, values, srow=None, datatype=16):
    """NIfTI-1 con datos y sform (por omisión 2 mm con el origen en el centro, como el MNI)."""
    nx, ny, nz = shape
    srow = srow or [[2, 0, 0, -(nx - 1)], [0, 2, 0, -(ny - 1)], [0, 0, 2, -(nz - 1)]]
    hdr = bytearray(352)
    struct.pack_into("<i", hdr, 0, 348)
    struct.pack_into("<8h", hdr, 40, 3, nx, ny, nz, 1, 1, 1, 1)
    code, width = {16: ("f", 4), 4: ("h", 2), 2: ("B", 1)}[datatype]
    struct.pack_into("<hh", hdr, 70, datatype, width * 8)
    struct.pack_into("<8f", hdr, 76, 1, 2, 2, 2, 1, 0, 0, 0)
    struct.pack_into("<3f", hdr, 108, 352.0, 1.0, 0.0)
    struct.pack_into("<2h", hdr, 252, 0, 1)
    for r, o in enumerate((280, 296, 312)):
        struct.pack_into("<4f", hdr, o, *srow[r])
    hdr[344:348] = b"n+1\0"
    data = struct.pack(f"<{len(values)}{code}", *values)
    with (gzip.open if str(path).endswith(".gz") else open)(path, "wb") as fh:
        fh.write(bytes(hdr) + data)
    return path


def test_read_volume_affine_and_data(tmp_path):
    vals = [float(i) for i in range(4 * 3 * 2)]
    p = write_volume(tmp_path / "v.nii.gz", (4, 3, 2), vals)
    v = read_volume(p)
    assert v.dims == (4, 3, 2)
    assert list(v.data) == vals
    assert v.mm(0, 0, 0) == (-3.0, -2.0, -1.0)
    assert v.mm(3, 2, 1) == (3.0, 2.0, 1.0)


def test_lateralidad_cuenta_por_hemisferio(tmp_path):
    nx, ny, nz = 11, 3, 3  # x = -10 … +10 mm; la columna central (x = 0) no cuenta
    vals = [0.0] * (nx * ny * nz)
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                if i < 5:
                    vals[(k * ny + j) * nx + i] = 4.0   # izquierda (x < 0): 5 × 9 = 45 vóxeles
                elif i == 9:
                    vals[(k * ny + j) * nx + i] = 3.0   # derecha: 9 vóxeles
                elif i == 5:
                    vals[(k * ny + j) * nx + i] = 9.0   # línea media
    v = read_volume(write_volume(tmp_path / "z.nii.gz", (nx, ny, nz), vals))
    res = lateralidad.compute(v, 2.3)
    assert (res["left"], res["right"]) == (45, 9)
    assert res["li"] == round(36 / 54, 3)
    # Con el umbral sobre 3, la derecha desaparece
    assert lateralidad.compute(v, 3.5)["li"] == 1.0
    assert lateralidad.label(0.5) == "izquierda" and lateralidad.label(-0.3) == "derecha"
    assert lateralidad.label(0.1) == "bilateral" and "no valorable" in lateralidad.label(None)


def test_lateralidad_pocos_voxeles_y_mascara(tmp_path):
    nx, ny, nz = 5, 1, 1
    stat = read_volume(write_volume(tmp_path / "s.nii", (nx, ny, nz), [5, 5, 0, 5, 5]))
    assert lateralidad.compute(stat, 2.3)["li"] is None  # menos de 10
    mask = read_volume(write_volume(tmp_path / "m.nii", (nx, ny, nz), [1, 0, 0, 0, 0]))
    res = lateralidad.compute(stat, 2.3, mask)
    assert (res["left"], res["right"]) == (1, 0)


def test_from_files_usa_umbral_de_feat(tmp_path):
    # thresh interpolado: bordes con z bajo que no deben contar
    thresh = write_volume(tmp_path / "t.nii.gz", (21, 1, 1), [3.0] * 10 + [0.0] + [1.0] * 10)
    zstat = write_volume(tmp_path / "z.nii.gz", (21, 1, 1), [3.0] * 10 + [0.0] + [1.0] * 10)
    res = lateralidad.from_files(thresh, zstat, 2.3)
    assert (res["left"], res["right"], res["li"]) == (10, 0, 1.0)
    assert lateralidad.from_files(tmp_path / "no-existe.nii.gz") is None
