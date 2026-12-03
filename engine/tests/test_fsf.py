from pathlib import Path

import pytest

from app import fsf

FSF_DIR = Path(__file__).resolve().parents[2] / "docs" / "data" / "fsf"


def template(name="100x20.fsf"):
    return (FSF_DIR / name).read_text(encoding="utf-8")


def test_template_check_accepts_allowed_changes():
    t = fsf.set_field(template(), "fmri(outputdir)", '"LH"')
    t = fsf.set_field(t, "fmri(npts)", "60")
    assert fsf.check_against_templates(t, FSF_DIR) == "100x20.fsf"


def test_template_check_rejects_other_changes():
    t = fsf.set_field(template(), "fmri(smooth)", "3.0")
    with pytest.raises(ValueError, match=r"fmri\(smooth\)"):
        fsf.check_against_templates(t, FSF_DIR)


def test_template_check_rejects_unknown():
    with pytest.raises(ValueError):
        fsf.check_against_templates("set fmri(tr) 2\n", FSF_DIR)


def test_finalize_writes_paths_and_confounds():
    out = fsf.finalize(template(), bold_path="/x/bold.nii.gz", outputdir="/x/feat/LH",
                       total_voxels=123, confounds_path="/x/conf.txt")
    f = fsf.parse_fields(out)
    assert f["feat_files(1)"] == '"/x/bold"'
    assert f["fmri(outputdir)"] == '"/x/feat/LH"'
    assert f["fmri(totalVoxels)"] == "123"
    assert f["fmri(confoundevs)"] == "1"
    assert f["confoundev_files(1)"] == '"/x/conf.txt"'
    assert f["fmri(featwatcher_yn)"] == "0"
    base = fsf.parse_fields(template())
    changed = {k for k in base if base[k] != f[k]}
    assert changed == {"feat_files(1)", "fmri(outputdir)", "fmri(totalVoxels)", "fmri(confoundevs)",
                       "fmri(featwatcher_yn)"}


def test_finalize_without_confounds():
    out = fsf.finalize(template(), bold_path="/x/b.nii.gz", outputdir="/x/o", total_voxels=1, confounds_path=None)
    assert "confoundev_files" not in out
    assert fsf.get_field(out, "fmri(confoundevs)") == "0"


def test_tcl_unsafe_paths_are_rejected():
    for bad in ["/x/$HOME/b", "/x/[exec rm]/b", 'a"b', "a\\b"]:
        with pytest.raises(ValueError):
            fsf.finalize(template(), bold_path=bad, outputdir="/x/o", total_voxels=1, confounds_path=None)


def test_injection_lines_and_values_are_rejected():
    base = template()
    extra = base.replace("set fmri(tr) 2.000000", "set fmri(tr) 2.000000\nexec rm -rf /tmp/x", 1)
    with pytest.raises(ValueError):
        fsf.check_against_templates(extra, FSF_DIR)
    for field, value in [("fmri(on1)", "20; exec ls"), ("fmri(npts)", "[exec ls]"),
                         ("fmri(outputdir)", '"$HOME"'), ("feat_files(1)", '"/etc/passwd"')]:
        with pytest.raises(ValueError):
            fsf.check_against_templates(fsf.set_field(base, field, value), FSF_DIR)
    changed_comment = base.replace("# TR(s)", "# TR(s) [exec ls]", 1)
    with pytest.raises(ValueError):
        fsf.check_against_templates(changed_comment, FSF_DIR)


def test_generated_values_are_accepted():
    t = fsf.set_field(template(), "fmri(tr)", "2.500000")
    t = fsf.set_field(t, "fmri(outputdir)", '"MOTOR_IZQ"')
    t = fsf.set_field(t, "feat_files(1)", '"RUTA_AL_BOLD_4D"')
    t = fsf.set_field(t, "fmri(paradigm_hp)", "72")
    assert fsf.check_against_templates(t, FSF_DIR) == "100x20.fsf"
