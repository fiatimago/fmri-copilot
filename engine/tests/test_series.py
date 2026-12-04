from app.nifti import read_header, strip_ext
from app.series import guess_task, scan_niftis


def test_header_4d(tmp_path, mk_nifti):
    p = mk_nifti(tmp_path / "bold.nii.gz", (64, 64, 30, 100))
    h = read_header(p)
    assert h["nvols"] == 100 and h["tr"] == 2.0 and h["shape"] == [64, 64, 30, 100]
    assert h["total_voxels"] == 64 * 64 * 30 * 100


def test_strip_ext():
    assert strip_ext("/a/b.nii.gz") == "/a/b"
    assert strip_ext("/a/b.nii") == "/a/b"


def test_guess_task():
    assert guess_task("ep2d_bold_MOTOR_IZQ") == ("muni", "izq")
    assert guess_task("ep2d_bold_motor") == ("muni", "der")
    assert guess_task("sub-01_task-lvv_space-MNI") == ("lvv", None)
    assert guess_task("fMRI_MENV") == ("menv", None)
    assert guess_task("serie_sin_pista") == (None, None)
    assert guess_task("ep2d_bold_motor_mano_derecha_finger_tapping") == (None, None)
    assert guess_task("ep2d_bold_grasping") == (None, None)


def test_scan_pairs_confounds_and_design(tmp_path, mk_nifti):
    f = tmp_path / "func"
    f.mkdir()
    mk_nifti(f / "sub-01_task-lh_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz", (91, 109, 91, 100))
    mk_nifti(f / "sub-01_task-lh_space-T1w_desc-preproc_bold.nii.gz", (60, 70, 50, 100))
    (f / "sub-01_task-lh_desc-confounds_timeseries.tsv").write_text(
        "trans_x\tframewise_displacement\n" + "0\tn/a\n" + "0\t0.1\n" * 99)
    mk_nifti(tmp_path / "T1w.nii.gz", (176, 256, 256), (1.0, 1.0, 1.0, 0))
    items = scan_niftis([tmp_path])
    by = {i["name"]: i for i in items}
    mni = by["sub-01_task-lh_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz"]
    assert mni["kind"] == "bold_preproc"
    assert mni["task"] == "lh"
    assert mni["design"] == {"numBlocks": 10, "blockSeconds": 20}
    assert mni["confounds"].endswith("sub-01_task-lh_desc-confounds_timeseries.tsv")
    assert by["sub-01_task-lh_space-T1w_desc-preproc_bold.nii.gz"]["kind"] == "bold_preproc_otro"
    assert by["T1w.nii.gz"]["kind"] == "anat"
    assert by["sub-01_task-lh_desc-confounds_timeseries.tsv"]["nvols"] == 100
    assert all(i["id"].startswith("s") for i in items)


def test_t1_2d_is_skipped_with_a_note(tmp_path, mk_nifti):
    from app.series import classify_nifti

    p = mk_nifti(tmp_path / "t1_se_tra.nii.gz", (256, 232, 24), pixdim=(0.9, 0.9, 6.0, 1.0))
    item = classify_nifti(p)
    assert item["kind"] == "otro" and "T1 en 2D (cortes de 6.0 mm)" in item["skip_note"]
