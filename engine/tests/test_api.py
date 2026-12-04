from app import main


def test_health(monkeypatch, data_dir, api):
    r = api.get("/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_cors_allows_pages_and_blocks_others(monkeypatch, data_dir, api):
    c = api
    ok = c.get("/health", headers={"Origin": "https://fiatimago.github.io"})
    assert ok.headers.get("access-control-allow-origin") == "https://fiatimago.github.io"
    assert c.get("/health", headers={"Origin": "http://localhost:8000"}).status_code == 200
    assert c.post("/studies", headers={"Origin": "https://otro.example"}, json={}).status_code == 403


def test_private_network_preflight(monkeypatch, data_dir, api):
    r = api.options("/studies", headers={
        "Origin": "https://fiatimago.github.io",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Private-Network": "true",
    })
    assert r.headers.get("access-control-allow-private-network") == "true"


def test_study_lifecycle_upload_and_delete(monkeypatch, data_dir, mk_nifti, tmp_path, api):
    c = api
    sid = c.post("/studies", json={"label": "prueba anonima"}).json()["id"]
    p = mk_nifti(tmp_path / "b.nii.gz", (8, 8, 8, 100))
    r = c.put(f"/studies/{sid}/input/x/b%20c.nii.gz", data=p.read_bytes())
    assert r.json() == {"saved": 1, "bytes": p.stat().st_size}
    assert (data_dir / sid / "input" / "x" / "b c.nii.gz").read_bytes() == p.read_bytes()
    assert c.put(f"/studies/{sid}/input/..%2Ffuera", data=b"1").status_code == 400
    assert c.put(f"/studies/{sid}/input/x/..%2F..%2Ffuera", data=b"1").status_code == 400
    assert not (data_dir / sid / "fuera").exists()
    assert c.get(f"/studies/{sid}/files/..%2Fstudy.json").status_code in (400, 404)
    assert c.delete(f"/studies/{sid}").status_code == 200
    assert not (data_dir / sid).exists()
    assert c.get(f"/studies/{sid}").status_code == 404


def test_full_mode_rejects_lesion_and_missing_t1(monkeypatch, data_dir, api):
    c = api
    sid = c.post("/studies", json={}).json()["id"]
    r = c.post(f"/studies/{sid}/full", json={"lesion": True})
    assert r.status_code == 422 and "lesión" in r.json()["detail"]
    r = c.post(f"/studies/{sid}/full", json={})
    assert r.status_code == 422 and "T1" in r.json()["detail"]


def test_watch_rejects_bad_folders(monkeypatch, data_dir, tmp_path, api):
    c = api
    monkeypatch.setattr(main.watch, "poll", lambda *a, **k: 0)
    sid = c.post("/studies", json={}).json()["id"]
    assert c.post(f"/studies/{sid}/watch", json={"path": str(tmp_path / "no")}).status_code == 400
    assert c.post(f"/studies/{sid}/watch", json={"path": ""}).status_code == 400
    assert c.post(f"/studies/{sid}/watch", json={"path": str(data_dir)}).status_code == 400
    r = c.post(f"/studies/{sid}/watch", json={"path": str(tmp_path)})
    assert r.status_code == 200 and r.json()["watch"]["active"] is True
    assert c.get(f"/studies/{sid}").json()["live"]["watch"]["active"] is True
    assert c.delete(f"/studies/{sid}/watch").json()["watch"]["active"] is False


def test_series_task_edit(monkeypatch, data_dir, api):
    from app import studies

    c = api
    queued = []
    monkeypatch.setattr(main.pipeline, "enqueue", lambda sid, kind, series=None, payload=None: queued.append((kind, series)))
    sid = c.post("/studies", json={}).json()["id"]
    base = {"kind": "bold", "nvols": 100, "tr": 2.0, "path": "/x.nii.gz", "time": "", "status": "lista",
            "code": "LH", "design": {"npts": 100}}
    studies.mutate(sid, lambda m: m["series"].extend([
        {**base, "id": "S05", "number": 5}, {**base, "id": "S10", "number": 10, "status": "alineando"},
        {"id": "S03", "number": 3, "kind": "anat", "path": "/t1.nii.gz", "status": "error", "time": ""},
        {"id": "S11", "number": 11, "kind": "anat", "path": "/t1b.nii.gz", "status": "lista", "time": ""}]))
    assert c.patch(f"/studies/{sid}/series/S99", json={"code": "LH"}).status_code == 404
    assert c.patch(f"/studies/{sid}/series/S05", json={"code": "ROSTROS"}).status_code == 422
    r = c.patch(f"/studies/{sid}/series/S05", json={"code": ""})  # otra tarea: se usa la descripción
    assert r.json()["code"] is None and r.json()["status"] == "en_cola" and queued == [("feat", "S05")]
    assert c.patch(f"/studies/{sid}/series/S10", json={"code": "MENV"}).status_code == 409
    queued.clear()
    # Con varias T1 se prepara la más reciente; reintentar una anterior no la prepara.
    assert c.post(f"/studies/{sid}/series/S03/process").json() == {"queued": False} and queued == []
    assert c.post(f"/studies/{sid}/series/S11/process").json() == {"queued": True} and queued == [("t1", "S11")]


def test_delete_busy_study_keeps_watching(monkeypatch, data_dir, tmp_path, api):
    c = api
    monkeypatch.setattr(main.watch, "poll", lambda *a, **k: 0)
    sid = c.post("/studies", json={}).json()["id"]
    c.post(f"/studies/{sid}/watch", json={"path": str(tmp_path)})
    monkeypatch.setattr(main.pipeline, "busy_with", lambda: sid)
    assert c.delete(f"/studies/{sid}").status_code == 409
    assert c.get(f"/studies/{sid}").json()["live"]["watch"]["active"] is True


def test_mni_resolution_is_checked(monkeypatch, data_dir, api):
    assert api.get("/recursos/mni?res=7").status_code == 400


def test_windows_path_conversion():
    assert str(main._to_wsl_path(r"C:\Users\x\estudio")) == "/mnt/c/Users/x/estudio"


def test_untrusted_host_is_rejected(monkeypatch, data_dir, api):
    c = api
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


def test_events_stream_and_informe(api, data_dir):
    import http.client

    from app import studies

    sid = api.post("/studies", json={}).json()["id"]
    studies.emit(sid, "series", id="S01")
    conn = http.client.HTTPConnection("127.0.0.1", api.port, timeout=5)
    conn.request("GET", f"/studies/{sid}/events", headers={"Origin": "http://localhost:8000"})
    r = conn.getresponse()
    assert r.status == 200 and r.getheader("Content-Type").startswith("text/event-stream")
    assert r.getheader("Access-Control-Allow-Origin") == "http://localhost:8000"
    got = b""
    while b"data:" not in got:
        got += r.fp.readline()
    assert b'"S01"' in r.fp.readline() + got
    conn.close()
    inf = api.get(f"/studies/{sid}/informe")
    assert inf.status_code == 200 and "attachment" in inf.headers["content-disposition"]
    assert "BORRADOR DE INFORME" in inf.text


def test_errors_are_json(api, data_dir):
    sid = api.post("/studies", json={}).json()["id"]
    r = api.post(f"/studies/{sid}/watch", data=b"{no es json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json()["detail"] == "JSON inválido"
    assert api.get("/no-existe").status_code == 404
    assert api.request("PUT", "/health").status_code == 405


def test_template_can_be_chosen_by_hand(monkeypatch, data_dir, api):
    from app import studies
    from app.config import settings

    fsf = data_dir.parent / "fsf"
    fsf.mkdir()
    for n in ("100x20.fsf", "150x30.fsf"):
        (fsf / n).write_text("x")
    monkeypatch.setattr(settings, "fsf_dir", fsf)
    queued = []
    monkeypatch.setattr(main.pipeline, "enqueue", lambda sid, kind, series=None, payload=None: queued.append((kind, series)))
    sid = api.post("/studies", json={}).json()["id"]
    studies.mutate(sid, lambda m: m["series"].append(
        {"id": "S07", "number": 7, "kind": "bold", "nvols": 120, "tr": 2.0, "path": "/x.nii.gz", "time": "",
         "status": "pendiente", "code": "LH", "design": {"error": "120 volúmenes"}, "note": "120 volúmenes"}))
    assert api.patch(f"/studies/{sid}/series/S07", json={"template": "otra.fsf"}).status_code == 422
    r = api.patch(f"/studies/{sid}/series/S07", json={"template": "150x30.fsf"}).json()
    assert r["template_manual"] == "150x30.fsf" and r["design"]["numBlocks"] == 8 and r["status"] == "en_cola"
    assert r["code"] == "LH" and queued == [("feat", "S07")]
    # volver a la automática: 120 vol. no tienen plantilla, queda pendiente con el motivo
    r = api.patch(f"/studies/{sid}/series/S07", json={"template": ""}).json()
    assert r["template_manual"] is None and r["status"] == "pendiente" and "error" in r["design"]
