"""Configuración del motor. Se lee de engine/.env (ignorado por git) y del entorno.

Nada de rutas personales en el código: todo lo que depende del equipo va en .env.
Dos modos (FMRI_MODE): "local" (por defecto, solo este equipo) y "servidor" (toda la red, con inicio de sesión).
"""
from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = ENGINE_DIR.parent
VERSION = "0.1.0"


def _load_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip().strip('"').strip("'")
        values[key.strip()] = val
    return values


def _on(v: str) -> bool:
    if v.lower() in ("on", "1", "si", "sí", "true"):
        return True
    if v.lower() in ("off", "0", "no", "false"):
        return False
    raise ValueError(f"se esperaba on u off, no {v!r}")


def _mode(v: str) -> str:
    if v not in ("local", "servidor"):
        raise ValueError(f"FMRI_MODE debe ser local o servidor, no {v!r}")
    return v


def _hosts(v: str) -> set[str]:
    return {h.strip().lower() for h in v.split(",") if h.strip()}


def _expand(p: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(p)))


@dataclass
class Settings:
    mode: str = "local"
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: Path = field(default_factory=lambda: _expand("~/fmri-copilot/estudios"))
    fsf_dir: Path = field(default_factory=lambda: REPO_DIR / "docs" / "data" / "fsf")
    conda_sh: Path = field(default_factory=lambda: _expand("~/programas/miniconda3/etc/profile.d/conda.sh"))
    bioimg_env: str = "bioimg"
    fmriprep_image: str = "nipreps/fmriprep:latest"
    validator_image: str = "bids/validator:latest"
    license_path: Path = field(default_factory=lambda: _expand("~/license.txt"))
    templateflow_home: Path = field(default_factory=lambda: _expand("~/.cache/templateflow"))
    fmriprep_ncpus: int = max(1, (os.cpu_count() or 2) - 1)
    fmriprep_mem_mb: int = 8000
    motion_cutoff_mm: float = 1.5
    fsldir: Path | None = None      # FSL fijo (sin depender de ~/.profile)
    full_mode: bool = True          # modo completo (fMRIPrep); en el servidor, apagado por defecto
    allowed_hosts: set[str] = field(default_factory=lambda: {"127.0.0.1", "localhost", "::1"})
    users: str = ""                 # usuario:hash separados por comas (app/auth.py)
    session_hours: float = 12.0
    cookie_secure: bool = False     # encender cuando haya HTTPS
    max_upload_mb: int = 4096       # por archivo
    min_free_gb: float = 3.0        # espacio libre mínimo en data_dir
    log_dir: Path = field(default_factory=lambda: _expand("~/fmri-copilot/logs"))

    @property
    def server(self) -> bool:
        return self.mode == "servidor"

    def bash(self, cmd: str) -> list[str]:
        """Orden para correr `cmd`. Con FMRI_FSLDIR se carga ese FSL; si no, el de la sesión de login."""
        if self.fsldir:
            return ["bash", "-c", f". {shlex.quote(str(self.fsldir / 'etc/fslconf/fsl.sh'))}; {cmd}"]
        return ["bash", "-lc", cmd]

    def apply_fsl(self, env) -> None:
        """Deja FSL en el entorno (el motor puede haberse lanzado con nohup, sin ~/.bashrc)."""
        if not self.fsldir:
            return
        env["FSLDIR"] = str(self.fsldir)
        env["FSLOUTPUTTYPE"] = "NIFTI_GZ"
        wrappers = self.fsldir / "share" / "fsl" / "bin"  # FSL ≥ 6.0.6; antes, bin/
        env["PATH"] = f"{wrappers if wrappers.is_dir() else self.fsldir / 'bin'}:{env.get('PATH', '')}"

    @classmethod
    def load(cls) -> "Settings":
        env = {**_load_dotenv(ENGINE_DIR / ".env"), **{k: v for k, v in os.environ.items() if k.startswith("FMRI_")}}
        s = cls()
        mapping = {
            "FMRI_MODE": ("mode", _mode),
            "FMRI_HOST": ("host", str),
            "FMRI_PORT": ("port", int),
            "FMRI_DATA_DIR": ("data_dir", _expand),
            "FMRI_FSF_DIR": ("fsf_dir", _expand),
            "FMRI_CONDA_SH": ("conda_sh", _expand),
            "FMRI_BIOIMG_ENV": ("bioimg_env", str),
            "FMRI_FMRIPREP_IMAGE": ("fmriprep_image", str),
            "FMRI_VALIDATOR_IMAGE": ("validator_image", str),
            "FMRI_LICENSE_PATH": ("license_path", _expand),
            "FMRI_TEMPLATEFLOW_HOME": ("templateflow_home", _expand),
            "FMRI_FMRIPREP_NCPUS": ("fmriprep_ncpus", int),
            "FMRI_FMRIPREP_MEM": ("fmriprep_mem_mb", int),
            "FMRI_MOTION_CUTOFF_MM": ("motion_cutoff_mm", float),
            "FMRI_FSLDIR": ("fsldir", _expand),
            "FMRI_FULL_MODE": ("full_mode", _on),
            "FMRI_ALLOWED_HOSTS": ("allowed_hosts", _hosts),
            "FMRI_USERS": ("users", str),
            "FMRI_SESSION_HOURS": ("session_hours", float),
            "FMRI_COOKIE_SECURE": ("cookie_secure", _on),
            "FMRI_MAX_UPLOAD_MB": ("max_upload_mb", int),
            "FMRI_MIN_FREE_GB": ("min_free_gb", float),
            "FMRI_LOG_DIR": ("log_dir", _expand),
        }
        # Sin FMRI_CONDA_SH, se usa el conda del entorno de la guía de instalación (CONDA_DIR) si existe.
        conda_dir = os.environ.get("CONDA_DIR")
        if not env.get("FMRI_CONDA_SH") and conda_dir and (Path(conda_dir) / "etc/profile.d/conda.sh").is_file():
            s.conda_sh = Path(conda_dir) / "etc/profile.d/conda.sh"
        for key, (attr, conv) in mapping.items():
            if env.get(key):
                setattr(s, attr, conv(env[key]))
        if s.server:
            s.host = env.get("FMRI_HOST") or "0.0.0.0"
            if not env.get("FMRI_FULL_MODE"):
                s.full_mode = False
            return s
        # En modo local el motor solo escucha en este equipo y atiende por su nombre local.
        s.allowed_hosts = {"127.0.0.1", "localhost", "::1"}
        s.full_mode = True
        if s.host not in ("127.0.0.1", "localhost", "::1"):
            s.host = "127.0.0.1"
        return s


settings = Settings.load()
settings.apply_fsl(os.environ)
os.environ.pop("FMRI_USERS", None)  # los comandos que lanza el motor no reciben las claves
