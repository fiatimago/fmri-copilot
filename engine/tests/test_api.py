from fastapi.testclient import TestClient

from app import main


def client(monkeypatch):
    monkeypatch.setattr(main, "_tools", lambda: {"feat": True})
    monkeypatch.setattr(main.pipeline, "start_worker", lambda: None)
    monkeypatch.setattr(main.watch, "start_thread", lambda: None)
    return TestClient(main.app)


def test_health(monkeypatch, data_dir):
    r = client(monkeypatch).get("/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_cors_allows_pages_and_blocks_others(monkeypatch, data_dir):
    c = client(monkeypatch)
    ok = c.get("/health", headers={"Origin": "https://fiatimago.github.io"})
    assert ok.headers.get("access-control-allow-origin") == "https://fiatimago.github.io"
    assert c.get("/health", headers={"Origin": "http://localhost:8000"}).status_code == 200
    assert c.post("/studies", headers={"Origin": "https://otro.example"}, json={}).status_code == 403


def test_private_network_preflight(monkeypatch, data_dir):
    r = client(monkeypatch).options("/studies", headers={
        "Origin": "https://fiatimago.github.io",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Private-Network": "true",
    })
    assert r.headers.get("access-control-allow-private-network") == "true"


def test_study_lifecycle_upload_and_delete(monkeypatch, data_dir, mk_nifti, tmp_path):
    c = client(monkeypatch)
    sid = c.post("/studies", json={"label": "prueba anonima"}).json()["id"]
    p = mk_nifti(tmp_path / "b.nii.gz", (8, 8, 8, 100))
    r = c.post(f"/studies/{sid}/files", files=[("files", ("b.nii.gz", p.read_bytes()))],
               data={"paths": ["x/b.nii.gz"]})
    assert r.json()["saved"] == 1
    assert (data_dir / sid / "input" / "x" / "b.nii.gz").is_file()
    r = c.post(f"/studies/{sid}/files", files=[("files", ("b", b"1"))], data={"paths": ["../fuera"]})
    assert r.status_code == 400
    assert c.get(f"/studies/{sid}/files/..%2Fstudy.json").status_code in (400, 404)
    assert c.delete(f"/studies/{sid}").status_code == 200
    assert not (data_dir / sid).exists()
    assert c.get(f"/studies/{sid}").status_code == 404


def test_full_mode_rejects_lesion_and_missing_t1(monkeypatch, data_dir):
    c = client(monkeypatch)
    sid = c.post("/studies", json={}).json()["id"]
    r = c.post(f"/studies/{sid}/full", json={"lesion": True})
    assert r.status_code == 422 and "lesión" in r.json()["detail"]
    r = c.post(f"/studies/{sid}/full", json={})
    assert r.status_code == 422 and "T1" in r.json()["detail"]


def test_watch_rejects_bad_folders(monkeypatch, data_dir, tmp_path):
    c = client(monkeypatch)
    monkeypatch.setattr(main.watch, "poll", lambda *a, **k: 0)
    sid = c.post("/studies", json={}).json()["id"]
    assert c.post(f"/studies/{sid}/watch", json={"path": str(tmp_path / "no")}).status_code == 400
    assert c.post(f"/studies/{sid}/watch", json={"path": ""}).status_code == 400
    assert c.post(f"/studies/{sid}/watch", json={"path": str(data_dir)}).status_code == 400
    r = c.post(f"/studies/{sid}/watch", json={"path": str(tmp_path)})
    assert r.status_code == 200 and r.json()["watch"]["active"] is True
    assert c.get(f"/studies/{sid}").json()["live"]["watch"]["active"] is True
    assert c.delete(f"/studies/{sid}/watch").json()["watch"]["active"] is False


def test_series_edit_and_validity(monkeypatch, data_dir):
    from app import studies

    c = client(monkeypatch)
    queued = []
    monkeypatch.setattr(main.pipeline, "enqueue", lambda sid, kind, series=None, payload=None: queued.append((kind, series)))
    sid = c.post("/studies", json={}).json()["id"]
    base = {"kind": "bold", "nvols": 100, "tr": 2.0, "path": "/x.nii.gz", "time": "", "status": "lista",
            "code": "LH", "design": {"npts": 100}}

    def add(m):
        m["series"] += [{**base, "id": "S05", "number": 5}, {**base, "id": "S08", "number": 8},
                        {**base, "id": "S09", "number": 9, "code": None, "status": "pendiente", "note": "Elige la tarea"}]
        main.pipeline.recompute_validity(m)

    studies.mutate(sid, add)
    assert c.patch(f"/studies/{sid}/series/S99", json={"valid": True}).status_code == 404
    r = c.patch(f"/studies/{sid}/series/S05", json={"valid": True})
    assert r.status_code == 200 and r.json()["valid"] is True
    assert next(s for s in c.get(f"/studies/{sid}").json()["series"] if s["id"] == "S08")["valid"] is False
    assert c.patch(f"/studies/{sid}/series/S09", json={"code": "ROSTROS"}).status_code == 422
    r = c.patch(f"/studies/{sid}/series/S09", json={"code": "MENV"})
    assert r.json()["status"] == "en_cola" and queued == [("feat", "S09")]
    assert c.post(f"/studies/{sid}/series/S05/process").status_code == 200

    # Mientras una serie se procesa no se cambia su tarea; una T1 descartada no se prepara.
    def more(m):
        m["series"] += [{**base, "id": "S10", "number": 10, "status": "alineando"},
                        {"id": "S03", "number": 3, "kind": "anat", "path": "/t1.nii.gz", "status": "error", "time": ""},
                        {"id": "S11", "number": 11, "kind": "anat", "path": "/t1b.nii.gz", "status": "lista", "time": ""}]
        main.pipeline.recompute_validity(m)

    studies.mutate(sid, more)
    assert c.patch(f"/studies/{sid}/series/S10", json={"code": "MENV"}).status_code == 409
    queued.clear()
    r = c.post(f"/studies/{sid}/series/S03/process")
    assert r.json() == {"queued": False} and queued == []


def test_delete_busy_study_keeps_watching(monkeypatch, data_dir, tmp_path):
    c = client(monkeypatch)
    monkeypatch.setattr(main.watch, "poll", lambda *a, **k: 0)
    sid = c.post("/studies", json={}).json()["id"]
    c.post(f"/studies/{sid}/watch", json={"path": str(tmp_path)})
    monkeypatch.setattr(main.pipeline, "busy_with", lambda: sid)
    assert c.delete(f"/studies/{sid}").status_code == 409
    assert c.get(f"/studies/{sid}").json()["live"]["watch"]["active"] is True


def test_mni_resolution_is_checked(monkeypatch, data_dir):
    assert client(monkeypatch).get("/recursos/mni?res=7").status_code == 400


def test_windows_path_conversion():
    assert str(main._to_wsl_path(r"C:\Users\x\estudio")) == "/mnt/c/Users/x/estudio"


def test_untrusted_host_is_rejected(monkeypatch, data_dir):
    c = client(monkeypatch)
    assert c.get("/studies", headers={"Host": "evil.example"}).status_code == 400
    assert c.get("/studies", headers={"Host": "127.0.0.1:8765"}).status_code == 200


def test_recover_after_restart(monkeypatch, data_dir):
    from app import studies
    meta = studies.new_study("x")
    studies.update(meta["id"], status="procesando")
    studies.mutate(meta["id"], lambda m: m["series"].extend([{"id": "S04", "status": "feat"},
                                                             {"id": "S05", "status": "lista"}]))
    jobs = studies.recover_after_restart()
    after = studies.load(meta["id"])
    assert after["status"] == "error" and "reinició" in after["error"]
    assert jobs == [(meta["id"], "S04", "feat")]
