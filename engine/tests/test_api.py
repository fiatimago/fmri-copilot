from fastapi.testclient import TestClient

from app import main


def client(monkeypatch):
    monkeypatch.setattr(main, "_tools", lambda: {"feat": True})
    monkeypatch.setattr(main.pipeline, "start_worker", lambda: None)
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


def test_run_rejects_lesion_in_full_mode(monkeypatch, data_dir):
    c = client(monkeypatch)
    sid = c.post("/studies", json={}).json()["id"]
    r = c.post(f"/studies/{sid}/run", json={"mode": "completo", "lesion": True, "tasks": []})
    assert r.status_code == 422 and "lesión" in r.json()["detail"]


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
    studies.recover_after_restart()
    after = studies.load(meta["id"])
    assert after["status"] == "error" and "reinició" in after["error"]
