"""Modo servidor: sesión, origen, página servida por el motor, /health, disco y configuración."""
import http.client
import os
import subprocess
import threading
from pathlib import Path

import pytest

from app import main, pipeline, studies
from app.auth import Auth, check_password, hash_password, parse_users
from app.config import Settings, settings
from app.estaticos import Static
from app.web import access_logger, parse_range, safe_path

from conftest import Client

CLAVE = "clave-de-prueba"
ENGINE = Path(__file__).resolve().parents[1]


class Sesion(Client):
    """Cliente del mismo sitio, con la cookie si ya entró."""
    cookie = None

    def request(self, method, path, headers=None, **kw):
        h = {"Origin": f"http://127.0.0.1:{self.port}", **(headers or {})}
        if self.cookie:
            h.setdefault("Cookie", self.cookie)
        return super().request(method, path, headers={k: v for k, v in h.items() if v is not None}, **kw)

    def login(self, usuario="neuro", clave=CLAVE):
        r = self.post("/login", json={"usuario": usuario, "clave": clave})
        return r


def cookies_de(port, clave=CLAVE):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/login", body='{"usuario":"neuro","clave":"%s"}' % clave,
                 headers={"Origin": f"http://127.0.0.1:{port}"})
    r = conn.getresponse()
    out = [v for k, v in r.getheaders() if k == "Set-Cookie"]
    conn.close()
    return out


@pytest.fixture
def docs(tmp_path):
    d = tmp_path / "docs"
    (d / "css").mkdir(parents=True)
    (d / "index.html").write_text("<h1>inicio</h1>", encoding="utf-8")
    (d / "login.html").write_text("entrar", encoding="utf-8")
    (d / "css" / "style.css").write_text("body{}", encoding="utf-8")
    (d / "v.mp4").write_bytes(bytes(range(256)) * 4)
    (d / ".oculto").write_text("no", encoding="utf-8")
    (tmp_path / "secreto.txt").write_text("secreto", encoding="utf-8")
    return d


@pytest.fixture
def anon(monkeypatch, data_dir, docs, tmp_path):
    monkeypatch.setattr(settings, "mode", "servidor")
    monkeypatch.setattr(settings, "full_mode", False)
    monkeypatch.setattr(settings, "min_free_gb", 0.0)
    monkeypatch.setattr(main, "_tools", lambda: {"feat": True})
    monkeypatch.setattr(main.app, "hosts", {"127.0.0.1", "10.0.0.5"})
    monkeypatch.setattr(main.app, "auth", Auth({"neuro": hash_password(CLAVE, iterations=1000)}))
    monkeypatch.setattr(main.app, "static", Static(docs))
    monkeypatch.setattr(main.app, "access_log", access_logger(tmp_path / "logs"))
    srv = main.app.server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield Sesion(srv.server_address[1])
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def web(anon):
    anon.cookie = cookies_de(anon.port)[0].split(";")[0]
    return anon


# ---------------------------------------------------------------- configuración

def cargar(monkeypatch, **env):
    for k in [k for k in os.environ if k.startswith("FMRI_")]:
        monkeypatch.delenv(k)
    monkeypatch.setattr("app.config._load_dotenv", lambda p: dict(env))
    return Settings.load()


def test_local_sigue_forzado_a_este_equipo(monkeypatch):
    s = cargar(monkeypatch, FMRI_HOST="0.0.0.0", FMRI_ALLOWED_HOSTS="10.0.0.5", FMRI_FULL_MODE="off")
    assert s.mode == "local" and s.host == "127.0.0.1" and s.full_mode is True
    assert s.allowed_hosts == {"127.0.0.1", "localhost", "::1"}
    assert s.bash("feat x") == ["bash", "-lc", "feat x"]
    env = {"PATH": "/usr/bin"}
    s.apply_fsl(env)
    assert env == {"PATH": "/usr/bin"}


def test_servidor_lee_su_configuracion(monkeypatch):
    s = cargar(monkeypatch, FMRI_MODE="servidor", FMRI_ALLOWED_HOSTS="10.0.0.5, Nombre.Local")
    assert s.host == "0.0.0.0" and s.port == 8765 and s.full_mode is False
    assert s.allowed_hosts == {"10.0.0.5", "nombre.local"}
    assert cargar(monkeypatch, FMRI_MODE="servidor", FMRI_HOST="10.0.0.5").host == "10.0.0.5"
    with pytest.raises(ValueError):
        cargar(monkeypatch, FMRI_MODE="Servidor")


def test_fsldir_desde_env(monkeypatch, tmp_path):
    fsl = tmp_path / "mi fsl"
    (fsl / "etc/fslconf").mkdir(parents=True)
    (fsl / "share/fsl/bin").mkdir(parents=True)
    (fsl / "etc/fslconf/fsl.sh").write_text("export DESDE_FSL_SH=si\n")
    feat = fsl / "share/fsl/bin/feat"
    feat.write_text("#!/bin/sh\necho $DESDE_FSL_SH $FSLDIR $FSLOUTPUTTYPE\n")
    feat.chmod(0o755)
    s = cargar(monkeypatch, FMRI_FSLDIR=str(fsl))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    s.apply_fsl(env)
    r = subprocess.run(s.bash("feat"), env=env, capture_output=True, text=True)
    assert r.stdout.strip() == f"si {fsl} NIFTI_GZ"


def test_servidor_no_arranca_sin_usuarios(monkeypatch, data_dir):
    monkeypatch.setattr(settings, "mode", "servidor")
    monkeypatch.setattr(settings, "users", "")
    with pytest.raises(SystemExit, match="FMRI_USERS"):
        main.main()


def correr_start(tmp_path, env_text):
    eng = tmp_path / "engine"
    eng.mkdir()
    (eng / "start.sh").write_text((ENGINE / "start.sh").read_text())
    (eng / "requirements.txt").write_text("")
    (eng / ".env").write_text(env_text)
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    return subprocess.run(["bash", str(eng / "start.sh")], env=env, capture_output=True, text=True, timeout=30)


def guion(path, cuerpo):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + cuerpo)
    path.chmod(0o755)
    return path


def test_start_servidor_usa_el_python_directo(tmp_path):
    guion(tmp_path / "py", 'echo "python $@"\n')
    r = correr_start(tmp_path, "FMRI_MODE=servidor\nFMRI_PYTHON=~/py\n")
    assert r.returncode == 0 and "python -m app.main" in r.stdout
    assert not (tmp_path / ".fmri-copilot").exists()


def test_start_servidor_avisa_si_falta_pydicom(tmp_path):
    guion(tmp_path / "py", 'case "$2" in *pydicom*) exit 1;; esac\n')
    r = correr_start(tmp_path, "FMRI_MODE=servidor\nFMRI_PYTHON=~/py\n")
    assert r.returncode == 1 and "pydicom" in r.stdout


@pytest.mark.parametrize("env", ["FMRI_MODE=servidor\nFMRI_PYTHON=~/viejo/bin/python\n", "FMRI_VENV=~/viejo\n"])
def test_start_pide_python_312(tmp_path, env):
    guion(tmp_path / "viejo/bin/python", 'case "$1" in -V) echo "Python 3.11.9";; -c) exit 1;; *) echo corrio;; esac\n')
    r = correr_start(tmp_path, env)
    assert r.returncode == 1 and "Python 3.12" in r.stdout and "3.11.9" in r.stdout and "corrio" not in r.stdout


def test_start_local_sigue_con_su_entorno(tmp_path):
    guion(tmp_path / "venv/bin/python", 'echo "venv $@ usuarios=$FMRI_USERS"\n')
    guion(tmp_path / "venv/bin/pip", 'echo "pip $@"\n')
    r = correr_start(tmp_path, f"FMRI_VENV={tmp_path}/venv\nFMRI_PYTHON=/no/se/usa\nFMRI_USERS=a:b\n")
    assert "pip install -q -r requirements.txt" in r.stdout and "venv -m app.main usuarios=\n" in r.stdout


# ---------------------------------------------------------------- claves y usuarios

def test_hash_de_la_clave():
    h = hash_password(CLAVE, iterations=1000)
    assert "$" not in h and CLAVE not in h and h != hash_password(CLAVE, iterations=1000)
    assert check_password(CLAVE, h) and not check_password("otra", h) and not check_password(CLAVE, "basura")


def test_usuarios_del_env():
    h = hash_password("x", iterations=1000)
    assert parse_users(f"ana:{h}, luis:{h}") == {"ana": h, "luis": h}
    for malo in ("", "ana:clave-en-texto", f"ana maria:{h}", h):
        with pytest.raises(ValueError):
            parse_users(malo)


def test_hashpass(monkeypatch, capsys):
    from app import hashpass

    monkeypatch.setattr("builtins.input", lambda _: "neuro")
    monkeypatch.setattr(hashpass.getpass, "getpass", lambda _: CLAVE)
    hashpass.main()
    linea = [x for x in capsys.readouterr().out.splitlines() if x.startswith("FMRI_USERS=")][0]
    assert check_password(CLAVE, parse_users(linea.split("=", 1)[1])["neuro"])
    monkeypatch.setattr(hashpass.getpass, "getpass", lambda _: "corta")
    with pytest.raises(SystemExit):
        hashpass.main()


# ---------------------------------------------------------------- sesión

def test_sin_sesion_no_se_ve_nada(anon):
    for ruta in ("/health", "/studies", "/v.mp4", "/no-existe"):
        assert anon.get(ruta).status_code == 401
    assert anon.post("/studies", json={}).status_code == 401
    r = anon.get("/procesamiento.html", headers={"Accept": "text/html"})
    assert r.status_code == 303 and r.headers["location"] == "/login.html?volver=/procesamiento.html"
    assert anon.get("/login.html").status_code == 200 and anon.get("/css/style.css").status_code == 200


def test_entrar_y_salir(web):
    assert web.get("/studies").status_code == 200
    assert web.post("/studies", json={}).status_code == 200
    assert web.post("/logout").status_code == 200
    assert web.get("/studies").status_code == 401  # la sesión se borra en el motor, no solo la cookie


def test_cookies(anon):
    sesion, marca = cookies_de(anon.port)
    assert sesion.startswith("fmri_sesion=") and "HttpOnly" in sesion and "SameSite=Strict" in sesion
    assert "Max-Age=43200" in sesion and "Secure" not in sesion
    assert marca.startswith(f"fmri_servidor=127.0.0.1:{anon.port};") and "HttpOnly" not in marca
    assert all("; Secure" in c for c in Auth({}, secure=True).cookies("x", "h"))


def test_clave_incorrecta_y_freno(anon):
    assert anon.login("nadie").status_code == 401
    for _ in range(4):
        assert anon.login(clave="mala").status_code == 401
    r = anon.login()  # la correcta también espera
    assert r.status_code == 429 and "set-cookie" not in r.headers


def test_el_freno_se_levanta(monkeypatch):
    from app import auth as mod

    a = Auth({"neuro": hash_password(CLAVE, iterations=1000)})
    t = [1000.0]
    monkeypatch.setattr(mod.time, "time", lambda: t[0])
    for _ in range(5):
        with pytest.raises(mod.AuthError):
            a.login("1.1.1.1", "neuro", "mala")
    with pytest.raises(mod.AuthError) as e:
        a.login("1.1.1.1", "neuro", CLAVE)
    assert e.value.status == 429
    assert a.login("2.2.2.2", "neuro", CLAVE)  # otro equipo no queda bloqueado
    t[0] += mod.BLOCK_S + 1
    tok = a.login("1.1.1.1", "neuro", CLAVE)
    assert a.user(f"fmri_sesion={tok}") == "neuro"
    t[0] += a.seconds + 1
    assert a.user(f"fmri_sesion={tok}") is None  # venció


def test_origen_del_mismo_sitio(web):
    sid = web.post("/studies", json={}).json()["id"]
    for malo in ("https://fiatimago.github.io", "http://localhost:8000", "null", None):
        assert web.post("/studies", json={}, headers={"Origin": malo}).status_code == 403
        assert web.put(f"/studies/{sid}/input/a.dcm", data=b"1", headers={"Origin": malo}).status_code == 403
        assert web.delete(f"/studies/{sid}", headers={"Origin": malo}).status_code == 403
        assert web.post("/login", json={}, headers={"Origin": malo}).status_code == 403
    assert web.get("/studies", headers={"Origin": None}).status_code == 200


def test_host_permitido(web):
    ok = {"Host": "10.0.0.5:8765", "Origin": "http://10.0.0.5:8765"}
    assert web.get("/studies", headers=ok).status_code == 200
    assert web.get("/studies", headers={"Host": "evil.example", "Origin": "http://evil.example"}).status_code == 400


def test_eventos_con_la_cookie(web):
    sid = web.post("/studies", json={}).json()["id"]
    studies.emit(sid, "series", id="S01")
    for cookie, status in ((web.cookie, 200), ("fmri_sesion=falsa", 401)):
        conn = http.client.HTTPConnection("127.0.0.1", web.port, timeout=5)
        conn.request("GET", f"/studies/{sid}/events", headers={"Cookie": cookie})
        assert conn.getresponse().status == status
        conn.close()


# ---------------------------------------------------------------- la página

def test_archivos_de_la_pagina(web):
    r = web.get("/")
    assert "inicio" in r.text and r.headers["content-type"] == "text/html; charset=utf-8"
    assert web.get("/css/style.css").headers["content-type"].startswith("text/css")
    etag = r.headers["etag"]
    assert web.get("/", headers={"If-None-Match": etag}).status_code == 304
    r = web.request("HEAD", "/v.mp4")
    assert r.status_code == 200 and r.headers["content-length"] == "1024" and r.text == ""


@pytest.mark.parametrize("ruta", ["/../secreto.txt", "/%2e%2e/secreto.txt", "/..%2fsecreto.txt", "/css/%2e%2e/../../secreto.txt",
                                  "/..%5csecreto.txt", "/vendor/fonts/../../secreto.txt", "/.oculto", "/css", "/%00"])
def test_no_se_sale_de_docs(web, ruta):
    r = web.get(ruta)
    assert r.status_code == 404 and "secreto" not in r.text


def test_range(web):
    r = web.get("/v.mp4", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.headers["content-range"] == "bytes 10-19/1024" and len(r.text) == 10
    assert web.get("/v.mp4", headers={"Range": "bytes=1000-"}).headers["content-length"] == "24"
    assert web.get("/v.mp4", headers={"Range": "bytes=5000-"}).status_code == 416
    assert web.get("/v.mp4").headers["accept-ranges"] == "bytes"


def test_parse_range():
    assert parse_range("bytes=-5", 100) == (95, 99)
    assert parse_range("bytes=0-", 100) == (0, 99)
    assert parse_range("bytes=0-500", 100) == (0, 99)
    assert parse_range("bytes=0-1,3-4", 100) is None and parse_range(None, 100) is None


# ---------------------------------------------------------------- solo modo rápido, disco y cola

def test_lo_que_no_hay_en_el_servidor(web, tmp_path):
    sid = web.post("/studies", json={}).json()["id"]
    assert web.post(f"/studies/{sid}/watch", json={"path": str(tmp_path)}).status_code == 403
    assert web.post(f"/studies/{sid}/full", json={}).status_code == 403


def test_health_rapido_sin_docker(monkeypatch):
    llamadas = []

    def run(cmd, **kw):
        llamadas.append(" ".join(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(settings, "full_mode", False)
    monkeypatch.setattr(main, "_health_cache", {})
    monkeypatch.setattr(main.subprocess, "run", run)
    t = main._tools()
    assert t["feat"] and t["dcm2niix"] and not {"docker", "fmriprep", "license", "bioimg"} & set(t)
    assert not any("docker" in c or "confounds" in c for c in llamadas)


def test_espacio_en_disco(web, monkeypatch):
    monkeypatch.setattr(settings, "min_free_gb", 3.0)
    monkeypatch.setattr(main, "_free_gb", lambda: 2.0)
    h = web.get("/health").json()
    assert h["disk"] == {"free_gb": 2.0, "min_gb": 3.0, "low": True} and h["full"] is False
    sid = web.post("/studies", json={}).json()["id"]
    assert web.put(f"/studies/{sid}/input/a.dcm", data=b"1").status_code == 507
    monkeypatch.setattr(main, "_free_gb", lambda: 50.0)
    assert web.put(f"/studies/{sid}/input/a.dcm", data=b"1").status_code == 200
    monkeypatch.setattr(settings, "max_upload_mb", 0)
    assert web.put(f"/studies/{sid}/input/b.dcm", data=b"1").status_code == 413


def test_cola_compartida(monkeypatch):
    job = lambda sid, kind, series: {"sid": sid, "kind": kind, "series": series, "payload": {}}  # noqa: E731
    monkeypatch.setattr(pipeline, "_jobs", {1: job("a", "align", "S1"), 2: job("b", "feat", "S2"), 3: job("a", "convert", "S3")})
    monkeypatch.setitem(pipeline._current, "sid", "c")
    assert pipeline.queued_for("a") == [{"kind": "convert", "series": "S3", "ahead": 1},
                                        {"kind": "align", "series": "S1", "ahead": 3}]


def test_apagar_detiene_el_comando(monkeypatch):
    proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
    monkeypatch.setattr(pipeline, "_closing", threading.Event())
    monkeypatch.setattr(pipeline, "_current", {**pipeline._current, "proc": proc})
    pipeline.shutdown()
    assert proc.poll() is not None


# ---------------------------------------------------------------- registro de accesos

def test_registro_sin_nombres_de_archivo(web, tmp_path):
    sid = web.post("/studies", json={}).json()["id"]
    web.put(f"/studies/{sid}/input/PEREZ_JUAN/1.dcm", data=b"1")
    web.get("/studies?x=PEREZ_JUAN")
    log = (tmp_path / "logs" / "accesos.log").read_text(encoding="utf-8")
    assert f"127.0.0.1 neuro PUT /studies/{sid}/input/… 200" in log and "PEREZ" not in log and CLAVE not in log
    assert "\n" not in safe_path("/a\nb")
