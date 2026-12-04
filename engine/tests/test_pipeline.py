from app import pipeline, studies


def series(id_, number, code=None, kind="bold", status="lista"):
    return {"id": id_, "number": number, "time": "", "code": code, "kind": kind, "status": status}


def test_latest_t1_is_used_and_labels_fall_back_to_description():
    meta = {"series": [dict(series("S03", 3, kind="anat"), path="/a"), dict(series("S11", 11, kind="anat"), path="/b"),
                       dict(series("S12", 12, kind="anat", status="llegando"), path="/c")]}
    assert pipeline.valid_t1(meta)["id"] == "S11"
    assert pipeline.label_of({"id": "S07", "code": "LH", "description": "x"}) == "LH"
    assert pipeline.label_of({"id": "S08", "code": None, "description": "ep2d bold grasping"}) == "grasping"
    assert pipeline.label_of({"id": "S09", "code": None, "description": ""}) == "S09"


def test_full_mode_takes_every_bold_and_numbers_repeats(monkeypatch, tmp_path):
    from app.config import settings

    lic = tmp_path / "license.txt"
    lic.write_text("x")
    monkeypatch.setattr(settings, "license_path", lic)
    d100 = {"npts": 100, "tr": 2.0}
    meta = {"series": [dict(series("S03", 3, kind="anat"), path="/t1"),
                       dict(series("S05", 5, "MOTOR_DER"), design=d100), dict(series("S07", 7, "MOTOR_DER"), design=d100),
                       dict(series("S09", 9), description="grasping", design=d100),
                       dict(series("S10", 10), description="corta", design={"error": "47 volúmenes"})]}
    job = pipeline.validate_full(meta, {})
    names = [(t["series"], t["code"], pipeline._bids_name(t)) for t in job["tasks"]]
    assert names == [("S05", "MOTOR_DER_run1", "task-motorder_run-01"), ("S07", "MOTOR_DER_run2", "task-motorder_run-02"),
                     ("S09", "grasping", "task-grasping")]


def test_convert_classifies_and_queues_feat(data_dir, mk_nifti, monkeypatch):
    queued = []
    monkeypatch.setattr(pipeline, "enqueue", lambda sid, kind, series=None, payload=None: queued.append((kind, series)))
    meta = studies.new_study("x")
    sid = meta["id"]
    folder = data_dir / sid / "series" / "S04_lh" / "nifti"
    folder.mkdir(parents=True)
    mk_nifti(folder / "ep2d_bold_lenguaje_historia_101500.nii.gz", (64, 64, 22, 100))
    mk_nifti(folder / "StartFMRI_101500.nii.gz", (16, 16, 1))

    def add(m):
        m["series"].append({"id": "S04", "key": "k", "source": "nifti", "number": 4, "time": "",
                            "description": "ep2d_bold_lenguaje_historia", "folder": "series/S04_lh",
                            "status": "en_cola"})

    studies.mutate(sid, add)
    pipeline.do_convert(sid, "S04", {})
    s = studies.load(sid)["series"][0]
    assert s["kind"] == "bold" and s["code"] == "LH" and s["design"]["template"] == "100x20.fsf"
    assert queued == [("feat", "S04")]


def test_convert_processes_tasks_outside_the_guide(data_dir, mk_nifti, monkeypatch):
    queued = []
    monkeypatch.setattr(pipeline, "enqueue", lambda sid, kind, series=None, payload=None: queued.append((kind, series)))
    sid = studies.new_study("x")["id"]
    for sid_, desc, nv in (("S06", "ep2d_bold_motor_finger_tapping", 150), ("S08", "ep2d_bold_corta", 98)):
        folder = data_dir / sid / "series" / sid_ / "nifti"
        folder.mkdir(parents=True)
        mk_nifti(folder / f"{desc}.nii.gz", (64, 64, 22, nv))
        studies.mutate(sid, lambda m, i=sid_, d=desc: m["series"].append(
            {"id": i, "key": i, "source": "nifti", "number": int(i[1:]), "time": "", "description": d,
             "folder": f"series/{i}", "status": "en_cola"}))
        pipeline.do_convert(sid, sid_, {})
    s6, s8 = studies.load(sid)["series"]
    assert s6["code"] is None and s6["design"]["template"] == "150x30.fsf" and s6["status"] == "en_cola"
    assert s8["status"] == "pendiente" and "98" in s8["note"]
    assert queued == [("feat", "S06")]
