import gzip
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def write_nifti(path: Path, shape, pixdim=(2.0, 2.0, 2.0, 2.0)):
    """NIfTI-1 mínimo (cabecera + algo de datos) para probar la detección."""
    dim = [len(shape)] + list(shape) + [1] * (7 - len(shape))
    hdr = bytearray(352)
    struct.pack_into("<i", hdr, 0, 348)
    struct.pack_into("<8h", hdr, 40, *dim)
    struct.pack_into("<h", hdr, 70, 16)  # float32
    struct.pack_into("<h", hdr, 72, 32)
    struct.pack_into("<8f", hdr, 76, 1.0, *pixdim, 0, 0, 0)
    struct.pack_into("<f", hdr, 108, 352.0)
    struct.pack_into("<B", hdr, 123, 2 | 8)  # mm, s
    hdr[344:348] = b"n+1\0"
    data = bytes(hdr) + bytes(4000)
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "wb") as fh:
        fh.write(data)
    return path


@pytest.fixture
def mk_nifti():
    return write_nifti


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path / "estudios")
    settings.data_dir.mkdir()
    return settings.data_dir
