import io
import zipfile

import pytest

from app import exportar
from app.nifti import read_volume
from test_lateralidad import write_volume

pydicom = pytest.importorskip("pydicom")

# T1 sintética de 4×3×2 vóxeles de 1 mm en RAS (i → derecha, j → adelante, k → arriba).
SHAPE = (4, 3, 2)
SROW = [[1, 0, 0, -10], [0, 1, 0, 20], [0, 0, 1, 30]]


def source_dicom(path):
    from pydicom.dataset import Dataset, FileMetaDataset
    from pydicom.uid import ExplicitVRLittleEndian, generate_uid

    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.4"
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.PatientName = "Prueba^Sintetica"
    ds.PatientID = "X1"
    ds.StudyInstanceUID = generate_uid()
    ds.FrameOfReferenceUID = generate_uid()
    ds.SOPClassUID = meta.MediaStorageSOPClassUID
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    pydicom.dcmwrite(str(path), ds, enforce_file_format=True)
    return ds


def test_geometria_axial_radiologica(tmp_path):
    t1 = read_volume(write_volume(tmp_path / "t1.nii.gz", SHAPE, [0.0] * 24, srow=SROW))
    row_dir, col_dir, spacing, thick = exportar.orientation(t1)
    assert row_dir == [1.0, 0.0, 0.0]   # las columnas crecen hacia la izquierda del paciente
    assert col_dir == [0.0, 1.0, 0.0]   # las filas crecen hacia atrás
    assert spacing == [1.0, 1.0] and thick == 1.0
    k, rows, cols, pix, ipp = next(exportar.slices(t1, bytes(24 * 3)))
    # primer píxel = vóxel más a la derecha (i = 3) y más adelante (j = 2): RAS (-7, 22, 30) → LPS (7, -22, 30)
    assert (k, rows, cols, ipp) == (0, 3, 4, [7.0, -22.0, 30.0])


def test_reverse_pixels():
    assert exportar._reverse_pixels(bytes([1, 2, 3, 4, 5, 6])) == bytes([4, 5, 6, 1, 2, 3])


def test_fuse_colorea_solo_el_mapa():
    gray = bytes([100, 100])
    rgb = exportar.fuse(gray, bytes([0, 255]), opacity=1.0)
    assert rgb[:3] == bytes([100, 100, 100])
    assert rgb[3:] == bytes(exportar.JET[255])


def test_export_series(tmp_path):
    t1_vals = [float(10 * n) for n in range(24)]
    z = [0.0] * 24
    z[0] = 5.0  # vóxel (0,0,0): el más a la izquierda de la imagen... del lado derecho del paciente
    write_volume(tmp_path / "t1.nii.gz", SHAPE, t1_vals, srow=SROW)
    write_volume(tmp_path / "z.nii.gz", SHAPE, z, srow=SROW)
    src = source_dicom(tmp_path / "src.dcm")
    out = tmp_path / "out" / "fmri.zip"
    summary = exportar.export_series(tmp_path / "t1.nii.gz", tmp_path / "z.nii.gz", tmp_path / "src.dcm", out,
                                     thr=2.3, description="fMRI motor", series_number=9501)
    assert summary["slices"] == 2 and summary["series_number"] == 9501
    with zipfile.ZipFile(out) as zf:
        names = sorted(zf.namelist())
        assert names == ["fmri/IM0001.dcm", "fmri/IM0002.dcm"]
        ds = pydicom.dcmread(io.BytesIO(zf.read(names[0])))
    assert ds.PatientName == src.PatientName and ds.StudyInstanceUID == src.StudyInstanceUID
    assert ds.FrameOfReferenceUID == src.FrameOfReferenceUID
    assert ds.SeriesNumber == 9501 and ds.Rows == 3 and ds.Columns == 4
    assert ds.PhotometricInterpretation == "RGB" and ds.SamplesPerPixel == 3
    px = ds.PixelData
    # vóxel (0,0,0) → columna 3 (invertida), fila 2 (invertida): coloreado; el resto en grises
    o = (2 * 4 + 3) * 3
    r, g, b = px[o:o + 3]
    assert not (r == g == b)
    assert px[0] == px[1] == px[2]


def test_export_rechaza_otra_rejilla(tmp_path):
    write_volume(tmp_path / "t1.nii.gz", SHAPE, [0.0] * 24, srow=SROW)
    write_volume(tmp_path / "z.nii.gz", (2, 2, 2), [0.0] * 8)
    source_dicom(tmp_path / "src.dcm")
    with pytest.raises(ValueError):
        exportar.export_series(tmp_path / "t1.nii.gz", tmp_path / "z.nii.gz", tmp_path / "src.dcm",
                               tmp_path / "o.zip", thr=2.3, description="x", series_number=1)
