"""Serie DICOM del mapa fMRI fusionado sobre la T1, para verla en Horos o mandarla al PACS.

Como el "rgb_volumen" del pipeline de WSL2: un corte axial por cada corte de la T1, en color (jet desde el umbral
de FEAT) sobre los grises de la T1, con la geometría de la T1 (posición, orientación y FrameOfReferenceUID), así el
visor puede hacer MPR y cruzarla con las demás series del estudio.

  - Solo los clústeres significativos de FEAT (thresh_T1), igual que el reporte de FEAT.
  - Sin numpy: la T1 y el mapa se leen con nifti.read_volume y se escriben con pydicom.
  - Los datos del paciente y del estudio se copian tal cual del DICOM original de la T1 (el PACS los necesita
    para archivar la serie en su estudio); el motor no los lee para nada más ni los guarda en study.json.
  - Es un documento de apoyo: la descripción de la serie y los comentarios lo dicen.
"""
from __future__ import annotations

import datetime
import io
import re
import zipfile
from pathlib import Path

from .nifti import Volume, read_volume

SC_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.7"  # Secondary Capture Image Storage
OPACITY = 0.85
COPY_TAGS = (
    "PatientName", "PatientID", "PatientBirthDate", "PatientSex", "PatientAge", "PatientWeight",
    "StudyInstanceUID", "StudyDate", "StudyTime", "StudyID", "AccessionNumber", "ReferringPhysicianName",
    "StudyDescription", "InstitutionName", "FrameOfReferenceUID",
)

# jet, el mismo del visor (js/visor.js)
_STOPS = [(0, 0, 0.56), (0, 0, 1), (0, 1, 1), (1, 1, 0), (1, 0, 0), (0.5, 0, 0)]


def _jet(n: int) -> tuple[int, int, int]:
    t = n / 255 * 5
    i = min(4, int(t))
    f = t - i
    return tuple(round(255 * (_STOPS[i][c] + (_STOPS[i + 1][c] - _STOPS[i][c]) * f)) for c in range(3))  # type: ignore[return-value]


JET = [_jet(n) for n in range(256)]


def _percentiles(data, lo_p: float, hi_p: float, max_n: int = 200_000) -> tuple[float, float]:
    step = max(1, len(data) // max_n)
    vals = sorted(v for v in data[::step] if v > 0)
    if not vals:
        return 0.0, 1.0
    lo = vals[min(len(vals) - 1, int(lo_p / 100 * len(vals)))]
    hi = vals[min(len(vals) - 1, int(hi_p / 100 * len(vals)))]
    return float(lo), float(hi if hi > lo else lo + 1)


def gray_bytes(t1: Volume) -> bytes:
    """T1 a 0–255 con la ventana de los percentiles 1 y 99,5 (lo mismo que el visor)."""
    lo, hi = _percentiles(t1.data, 1, 99.5)
    k = 255.0 / (hi - lo)
    return bytes(0 if v <= lo else 255 if v >= hi else int((v - lo) * k) for v in t1.data)


def map_index(zmap: Volume, thr: float, vmax: float) -> bytes:
    """0 = sin activación; 1–255 = posición en el jet entre el umbral y vmax."""
    span = max(vmax - thr, 1e-6)
    out = bytearray(len(zmap.data))
    for n, v in enumerate(zmap.data):
        if v >= thr:
            out[n] = 1 + min(254, int((v - thr) / span * 254))
    return bytes(out)


def _geometry(vol: Volume):
    """Ejes de la imagen DICOM a partir de la matriz de la T1 (RAS) pasada a LPS, como espera DICOM.

    Devuelve (eje de columnas, eje de filas, eje de cortes, invertir columnas, invertir filas) en índices de vóxel,
    eligiendo una presentación axial estándar: columnas hacia la izquierda del paciente y filas hacia atrás."""
    A = vol.affine
    lps = [[-A[0][a], -A[1][a], A[2][a]] for a in range(3)]  # dirección de cada eje de vóxel, en LPS
    s_ax = max(range(3), key=lambda a: abs(lps[a][2]) / (sum(x * x for x in lps[a]) ** 0.5 or 1))
    rest = [a for a in range(3) if a != s_ax]
    c_ax = max(rest, key=lambda a: abs(lps[a][0]))
    r_ax = rest[0] if rest[1] == c_ax else rest[1]
    return lps, c_ax, r_ax, s_ax, lps[c_ax][0] < 0, lps[r_ax][1] < 0


def _reverse_pixels(line: bytes) -> bytes:
    """Invierte el orden de los píxeles RGB de una fila (al invertir los bytes queda BGR: se devuelven R y B)."""
    rev = bytearray(line[::-1])
    rev[0::3], rev[2::3] = rev[2::3], rev[0::3]
    return bytes(rev)


def slices(vol: Volume, rgb: bytes):
    """Genera (índice de corte, filas, columnas, píxeles RGB del corte, posición del primer píxel) por corte."""
    nx, ny, nz = vol.dims
    lps, c_ax, r_ax, s_ax, flip_c, flip_r = _geometry(vol)
    n = vol.dims
    strides = (1, nx, nx * ny)
    A = vol.affine
    fast = (c_ax, r_ax, s_ax) == (0, 1, 2)
    for k in range(n[s_ax]):
        cols, rows = n[c_ax], n[r_ax]
        if fast:
            plane = rgb[k * nx * ny * 3:(k + 1) * nx * ny * 3]
            lines = [plane[j * nx * 3:(j + 1) * nx * 3] for j in range(ny)]
            if flip_c:
                lines = [_reverse_pixels(line) for line in lines]
            if flip_r:
                lines.reverse()
            pix = b"".join(lines)
        else:  # orientación poco habitual: se arma vóxel por vóxel
            buf = bytearray(rows * cols * 3)
            for r in range(rows):
                rr = rows - 1 - r if flip_r else r
                for c in range(cols):
                    cc = cols - 1 - c if flip_c else c
                    idx = [0, 0, 0]
                    idx[c_ax], idx[r_ax], idx[s_ax] = cc, rr, k
                    src = (idx[0] * strides[0] + idx[1] * strides[1] + idx[2] * strides[2]) * 3
                    o = (r * cols + c) * 3
                    buf[o:o + 3] = rgb[src:src + 3]
            pix = bytes(buf)
        first = [0, 0, 0]
        first[c_ax] = cols - 1 if flip_c else 0
        first[r_ax] = rows - 1 if flip_r else 0
        first[s_ax] = k
        ras = [A[r][0] * first[0] + A[r][1] * first[1] + A[r][2] * first[2] + A[r][3] for r in range(3)]
        yield k, rows, cols, pix, [-ras[0], -ras[1], ras[2]]


def orientation(vol: Volume):
    lps, c_ax, r_ax, s_ax, flip_c, flip_r = _geometry(vol)

    def unit(v, flip):
        n = sum(x * x for x in v) ** 0.5 or 1
        return [(-x if flip else x) / n for x in v]

    row_dir = unit(lps[c_ax], flip_c)   # hacia donde crecen las columnas
    col_dir = unit(lps[r_ax], flip_r)   # hacia donde crecen las filas
    spacing = [sum(x * x for x in lps[r_ax]) ** 0.5, sum(x * x for x in lps[c_ax]) ** 0.5]
    thick = sum(x * x for x in lps[s_ax]) ** 0.5
    return row_dir, col_dir, spacing, thick


def fuse(gray: bytes, idx: bytes, opacity: float = OPACITY) -> bytes:
    """RGB intercalado: grises de la T1 y, donde hay mapa, el jet con la opacidad dada."""
    n = len(gray)
    rgb = bytearray(n * 3)
    rgb[0::3] = gray
    rgb[1::3] = gray
    rgb[2::3] = gray
    for m in re.finditer(rb"[^\x00]", idx):
        p = m.start()
        g = gray[p]
        c = JET[idx[p]]
        o = p * 3
        rgb[o] = round(g * (1 - opacity) + c[0] * opacity)
        rgb[o + 1] = round(g * (1 - opacity) + c[1] * opacity)
        rgb[o + 2] = round(g * (1 - opacity) + c[2] * opacity)
    return bytes(rgb)


def export_series(t1_path: Path, map_path: Path, source_dicom: Path, out_zip: Path, *, thr: float,
                  description: str, series_number: int) -> dict:
    """Escribe el .zip con un DICOM por corte. Devuelve un resumen (cortes, rango del color)."""
    import pydicom
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    t1 = read_volume(t1_path)
    zmap = read_volume(map_path)
    if zmap.dims != t1.dims:
        raise ValueError("El mapa no está en la rejilla de la T1")
    vals = [v for v in zmap.data if v >= thr]
    vmax = max(thr + 0.5, _percentiles(vals, 0, 99.5)[1]) if vals else thr + 1
    rgb = fuse(gray_bytes(t1), map_index(zmap, thr, vmax))
    row_dir, col_dir, spacing, thick = orientation(t1)

    src = pydicom.dcmread(str(source_dicom), stop_before_pixels=True)
    series_uid = generate_uid()
    now = datetime.datetime.now()
    desc = f"{description} z>{thr:g} (FEAT)"[:64]
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_zip.with_suffix(".tmp")
    n = 0
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for k, rows, cols, pix, ipp in slices(t1, rgb):
            meta = FileMetaDataset()
            meta.MediaStorageSOPClassUID = SC_SOP_CLASS
            meta.MediaStorageSOPInstanceUID = generate_uid()
            meta.TransferSyntaxUID = ExplicitVRLittleEndian
            ds = Dataset()
            ds.file_meta = meta
            ds.SpecificCharacterSet = "ISO_IR 192"  # UTF-8: los textos se vuelven a codificar al escribir
            for tag in COPY_TAGS:
                if tag in src:
                    setattr(ds, tag, src.data_element(tag).value)
            if "FrameOfReferenceUID" not in ds:
                ds.FrameOfReferenceUID = generate_uid()
            ds.SOPClassUID = SC_SOP_CLASS
            ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
            ds.SeriesInstanceUID = series_uid
            ds.SeriesNumber = series_number
            ds.SeriesDescription = desc
            ds.Modality = "MR"
            ds.ConversionType = "WSD"
            ds.ImageType = ["DERIVED", "SECONDARY", "FMRI"]
            ds.SeriesDate = ds.ContentDate = now.strftime("%Y%m%d")
            ds.SeriesTime = ds.ContentTime = now.strftime("%H%M%S")
            ds.InstanceNumber = k + 1
            ds.ImagePositionPatient = [round(v, 4) for v in ipp]
            ds.ImageOrientationPatient = [round(v, 6) for v in row_dir + col_dir]
            ds.PixelSpacing = [round(v, 6) for v in spacing]
            ds.SliceThickness = round(thick, 6)
            ds.Rows, ds.Columns = rows, cols
            ds.SamplesPerPixel = 3
            ds.PhotometricInterpretation = "RGB"
            ds.PlanarConfiguration = 0
            ds.BitsAllocated = ds.BitsStored = 8
            ds.HighBit = 7
            ds.PixelRepresentation = 0
            ds.BurnedInAnnotation = "NO"
            ds.ImageComments = (f"Mapa z de FEAT (clústeres significativos, z {thr:g}–{vmax:.1f}, jet) sobre la T1. "
                                "Documento de apoyo: requiere revisión por el radiólogo.")
            ds.PixelData = pix
            buf = io.BytesIO()
            pydicom.dcmwrite(buf, ds, enforce_file_format=True)
            zf.writestr(f"fmri/IM{k + 1:04d}.dcm", buf.getvalue())
            n += 1
    tmp.replace(out_zip)
    return {"slices": n, "z_min": thr, "z_max": round(vmax, 2), "series_number": series_number, "description": desc}
