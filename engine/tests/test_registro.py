from app import registro


def test_parse_atlas_outputs():
    assert registro.parse_prob("45% GM Primary motor cortex BA4a L, 44% WM Corticospinal tract L") == [
        (45, "GM Primary motor cortex BA4a L"), (44, "WM Corticospinal tract L")]
    assert registro.clean_juelich("GM Primary motor cortex BA4a L") == "Primary motor cortex BA4a"
    t = registro.parse_talairach("Left Cerebrum.Frontal Lobe.Precentral Gyrus.Gray Matter.Brodmann area 4")
    assert t == {"lobe": "Frontal Lobe", "gyrus": "Precentral Gyrus", "ba": 4}
    assert registro.parse_talairach("*.*.*.*.*") == {"lobe": None, "gyrus": None, "ba": None}
    assert registro.parse_talairach("Right Cerebellum.Anterior Lobe.Nodule.Gray Matter.*")["lobe"] ==         "Cerebellum, Anterior Lobe"
    assert registro.parse_talairach("") == {}


def test_describe_uses_every_atlas(monkeypatch, tmp_path):
    answers = {
        registro.TALAIRACH: "Left Cerebrum.Frontal Lobe.Precentral Gyrus.Gray Matter.Brodmann area 4",
        registro.JUELICH: "44% WM Corticospinal tract L, 33% GM Primary motor cortex BA4p L",
        registro.HO_CORT: "36% Precentral Gyrus, 3% Postcentral Gyrus",
    }
    monkeypatch.setattr(registro, "_query", lambda atlas, mm: answers.get(atlas, ""))
    monkeypatch.setattr(registro, "_coverage", lambda *a: ["Precentral Gyrus", "Postcentral Gyrus"])
    mask = tmp_path / "m.nii.gz"
    mask.write_bytes(b"x")
    d = registro.describe({"index": 4, "voxels": 457, "z_max": 12.6}, [-36, -18, 54], mask, tmp_path)
    assert d["hemi"] == "izq" and d["label"] == "Precentral Gyrus (36 %)" and d["ba"] == 4
    assert d["juelich"] == "Primary motor cortex BA4p (33 %)" and d["covers"][0] == "Precentral Gyrus"


def test_align_script_masks_maps_to_brain():
    from pathlib import Path

    s = registro.align_script(Path("/f.feat"), Path("/t1"), Path("/o"))
    assert "-mas" in s and "MNI152_T1_2mm_brain_mask" in s and "nearestneighbour" in s


def test_atlas_labels_offsets(monkeypatch, tmp_path):
    base = tmp_path / "data" / "atlases"
    base.mkdir(parents=True)
    (base / "HarvardOxford-Cortical.xml").write_text(
        '<atlas><header><type>Probabilistic</type></header><data><label index="6">Precentral Gyrus</label></data></atlas>')
    (base / "Talairach.xml").write_text(
        '<atlas><header><type>Label</type></header><data><label index="4">Left Cerebrum.x</label></data></atlas>')
    monkeypatch.setenv("FSLDIR", str(tmp_path))
    assert registro.atlas_labels("ho-cort") == {7: "Precentral Gyrus"}
    assert registro.atlas_labels("talairach") == {4: "Left Cerebrum.x"}


def test_atlas_endpoint_rejects_unknown_names(api):
    assert api.get("/recursos/atlas/..%2Fetc").status_code == 404
    assert api.get("/recursos/atlas/otro/etiquetas").status_code == 404


def test_align_without_t1_goes_straight_to_mni():
    from pathlib import Path

    s = registro.align_script(Path("/f.feat"), None, Path("/o"))
    assert "-ref /t1" not in s and "T1_brain" not in s
    assert "flirt -in /o/func_brain -ref" in s and "-dof 12 -omat /o/func2MNI.mat" in s
    assert "/o/thresh_MNI" in s and "/o/zstat_MNI" in s and "clusters_MNI" in s
