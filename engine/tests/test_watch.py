import pytest

pydicom = pytest.importorskip("pydicom")
from pydicom.dataset import FileDataset, FileMetaDataset  # noqa: E402
from pydicom.uid import ExplicitVRLittleEndian, generate_uid  # noqa: E402

from app import pipeline, studies, watch  # noqa: E402


def write_dicom(path, uid, number, desc, name="ANONIMO^PRUEBA", sop=None):
    sop = sop or generate_uid()
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = "1.2.840.10008.5.1.4.1.1.4"
    meta.MediaStorageSOPInstanceUID = sop
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=meta, preamble=b"\0" * 128)
    ds.SeriesInstanceUID = uid
    ds.SOPInstanceUID = sop
    ds.SeriesNumber = number
    ds.SeriesDescription = desc
    ds.AcquisitionTime = "101500"
    ds.PatientName = name
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(str(path), enforce_file_format=True)
    return path


@pytest.fixture
def arrived(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "series_arrived", lambda sid, series_id: calls.append(series_id))
    return calls


def test_series_are_grouped_and_wait_until_complete(data_dir, tmp_path, arrived, monkeypatch):
    export = tmp_path / "PACIENTE_X" / "validacion"
    sid = studies.new_study("x")["id"]
    watch.start(sid, export.parent)
    bold, t1 = generate_uid(), generate_uid()
    for i in range(3):
        write_dicom(export / f"IM{i}.dcm", bold, 7, "ep2d_bold_motor_derecha")
    for i in range(2):
        write_dicom(export / "sub" / f"T{i}", t1, 3, "t1_mprage_sag")
    (export / "DICOMDIR").write_bytes(b"\0" * 128 + b"DICM" + b"\0" * 20)
    (export / "notas.txt").write_text("hola")

    assert watch.poll(sid) == 0  # todavía llegando
    meta = studies.load(sid)
    by = {s["id"]: s for s in meta["series"]}
    assert by["S07"]["status"] == "llegando" and by["S07"]["nfiles"] == 3 and by["S07"]["kind"] == "bold"
    assert by["S03"]["kind"] == "anat"

    write_dicom(export / "IM3.dcm", bold, 7, "ep2d_bold_motor_derecha")  # llega un archivo más
    monkeypatch.setattr(watch, "QUIET_S", 0)
    assert watch.poll(sid) == 2
    assert arrived == ["S03", "S07"]  # en orden de adquisición
    s7 = next(s for s in studies.load(sid)["series"] if s["id"] == "S07")
    folder = data_dir / sid / s7["folder"]
    assert folder.name == "S07_ep2d_bold_motor_derecha"
    assert len(list((folder / "dicom").iterdir())) == 4 and s7["nfiles"] == 4

    # Nada se procesa dos veces; una repetición de la misma tarea llega como serie nueva.
    assert watch.poll(sid) == 0
    repeat = generate_uid()
    for i in range(2):
        write_dicom(export / "rep" / f"R{i}.dcm", repeat, 9, "ep2d_bold_motor_derecha")
    assert watch.poll(sid) == 1 and arrived[-1] == "S09"
    # El índice no guarda rutas ni nombres del paciente.
    idx = (data_dir / sid / "watch_index.json").read_text()
    assert "PACIENTE" not in idx and "ANONIMO" not in idx
    assert "ANONIMO" not in (data_dir / sid / "study.json").read_text()


def test_index_survives_restart(data_dir, tmp_path, arrived, monkeypatch):
    export = tmp_path / "exp"
    sid = studies.new_study("x")["id"]
    watch.start(sid, export)
    uid = generate_uid()
    write_dicom(export / "a.dcm", uid, 4, "ep2d_bold_lh")
    monkeypatch.setattr(watch, "QUIET_S", 0)
    assert watch.poll(sid) == 1
    watch._states.clear()  # como si el motor se reiniciara
    assert watch.poll(sid) == 0


def test_upload_scan_takes_nifti_without_waiting(data_dir, arrived, mk_nifti):
    sid = studies.new_study("x")["id"]
    inp = data_dir / sid / "input" / "func"
    inp.mkdir(parents=True)
    mk_nifti(inp / "sub-01_task-lh_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz", (91, 109, 91, 100))
    (inp / "sub-01_task-lh_desc-confounds_timeseries.tsv").write_text("a\n" + "0\n" * 100)
    assert watch.poll(sid, force=True) == 1
    meta = studies.load(sid)
    assert meta["series"][0]["source"] == "nifti"
    assert meta["confounds_files"][0].endswith("_desc-confounds_timeseries.tsv")


def test_missing_folder_is_reported(data_dir, tmp_path):
    sid = studies.new_study("x")["id"]
    watch.start(sid, tmp_path / "no_existe")
    watch.poll(sid)
    assert "No encuentro" in watch.status(sid)["error"]


def test_reexport_replaces_instead_of_duplicating(data_dir, tmp_path, arrived, monkeypatch):
    export = tmp_path / "exp"
    sid = studies.new_study("x")["id"]
    watch.start(sid, export)
    uid, sops = generate_uid(), [generate_uid() for _ in range(3)]
    for i, sop in enumerate(sops):
        write_dicom(export / "a" / f"IM{i}.dcm", uid, 7, "ep2d_bold_lh", sop=sop)
    monkeypatch.setattr(watch, "QUIET_S", 0)
    assert watch.poll(sid) == 1
    for i, sop in enumerate(sops):  # syngo exporta la misma serie otra vez, en otra carpeta
        write_dicom(export / "b" / f"IM{i}.dcm", uid, 7, "ep2d_bold_lh", sop=sop)
    assert watch.poll(sid) == 1
    s7 = studies.load(sid)["series"][0]
    assert len(list((data_dir / sid / s7["folder"] / "dicom").iterdir())) == 3 and s7["nfiles"] == 3


def test_forced_scan_does_not_rush_series_from_scanner(data_dir, tmp_path, arrived, mk_nifti):
    export = tmp_path / "exp"
    sid = studies.new_study("x")["id"]
    watch.start(sid, export)
    write_dicom(export / "IM0.dcm", generate_uid(), 9, "ep2d_bold_lh")  # todavía exportándose
    inp = data_dir / sid / "input"
    inp.mkdir(parents=True, exist_ok=True)
    mk_nifti(inp / "t1.nii.gz", (20, 20, 20))
    assert watch.poll(sid, force=True) == 1  # solo lo subido
    assert [s["status"] for s in studies.load(sid)["series"] if s["number"] == 9] == ["llegando"]


def test_copied_nifti_names_are_shell_safe(data_dir, arrived, mk_nifti):
    sid = studies.new_study("x")["id"]
    inp = data_dir / sid / "input"
    inp.mkdir(parents=True, exist_ok=True)
    mk_nifti(inp / "sub-01_task-lh_x;touch pwn;`id`.nii.gz", (8, 8, 8, 12))
    (inp / "sub-01_task-lh_x;touch pwn;`id`.json").write_text("{}")
    assert watch.poll(sid, force=True) == 1
    s = studies.load(sid)["series"][0]
    names = sorted(p.name for p in (data_dir / sid / s["folder"] / "nifti").iterdir())
    assert names == ["sub-01_task-lh_x_touch_pwn_id.json", "sub-01_task-lh_x_touch_pwn_id.nii.gz"]
