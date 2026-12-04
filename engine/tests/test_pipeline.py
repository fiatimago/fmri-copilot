from app import pipeline, studies


def series(id_, number, code=None, kind="bold", status="lista"):
    return {"id": id_, "number": number, "time": "", "code": code, "kind": kind, "status": status}


def test_newest_repeat_is_valid_and_choice_can_override():
    meta = {"series": [series("S05", 5, "LH"), series("S09", 9, "LH"), series("S07", 7, "MENV"),
                       series("S03", 3, kind="anat"), series("S11", 11, "LH", status="error")],
            "valid_choice": {}}
    pipeline.recompute_validity(meta)
    v = {s["id"]: s["valid"] for s in meta["series"]}
    assert v == {"S05": False, "S09": True, "S07": True, "S03": True, "S11": None}
    assert next(s for s in meta["series"] if s["id"] == "S05")["repeats"] == 2
    meta["valid_choice"]["LH"] = "S05"
    pipeline.recompute_validity(meta)
    v = {s["id"]: s["valid"] for s in meta["series"]}
    assert v["S05"] is True and v["S09"] is False


def test_unprocessable_repeat_does_not_displace_good_series():
    meta = {"series": [
        {"id": "S05", "number": 5, "kind": "bold", "code": "LH", "status": "lista", "design": {"npts": 100}},
        {"id": "S07", "number": 7, "kind": "bold", "code": "LH", "status": "pendiente",
         "design": {"error": "47 volúmenes no cuadran"}},
    ]}
    pipeline.recompute_validity(meta)
    assert [s["valid"] for s in meta["series"]] == [True, False]
    meta["valid_choice"] = {"LH": "S07"}  # elegirla a mano sigue siendo posible
    pipeline.recompute_validity(meta)
    assert [s["valid"] for s in meta["series"]] == [False, True]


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
    assert s["valid"] is True and queued == [("feat", "S04")]


def test_convert_asks_when_task_is_unknown(data_dir, mk_nifti, monkeypatch):
    queued = []
    monkeypatch.setattr(pipeline, "enqueue", lambda *a, **k: queued.append(a))
    sid = studies.new_study("x")["id"]
    folder = data_dir / sid / "series" / "S06_x" / "nifti"
    folder.mkdir(parents=True)
    mk_nifti(folder / "ep2d_bold_rostros.nii.gz", (64, 64, 22, 98))
    studies.mutate(sid, lambda m: m["series"].append(
        {"id": "S06", "key": "k", "source": "nifti", "number": 6, "time": "", "description": "ep2d_bold_rostros",
         "folder": "series/S06_x", "status": "en_cola"}))
    pipeline.do_convert(sid, "S06", {})
    s = studies.load(sid)["series"][0]
    assert s["status"] == "pendiente" and s["note"] == "Elige la tarea" and queued == []
