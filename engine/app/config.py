"""Configuración del motor local. Se lee de engine/.env (ignorado por git) y del entorno.

Nada de rutas personales en el código: todo lo que depende del equipo va en .env.
"""
from __future__ import annotations

import os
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


def _expand(p: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(p)))


@dataclass
class Settings:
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

    @classmethod
    def load(cls) -> "Settings":
        env = {**_load_dotenv(ENGINE_DIR / ".env"), **{k: v for k, v in os.environ.items() if k.startswith("FMRI_")}}
        s = cls()
        mapping = {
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
        }
        # Sin FMRI_CONDA_SH, se usa el conda del entorno de la guía de instalación (CONDA_DIR) si existe.
        conda_dir = os.environ.get("CONDA_DIR")
        if not env.get("FMRI_CONDA_SH") and conda_dir and (Path(conda_dir) / "etc/profile.d/conda.sh").is_file():
            s.conda_sh = Path(conda_dir) / "etc/profile.d/conda.sh"
        for key, (attr, conv) in mapping.items():
            if env.get(key):
                setattr(s, attr, conv(env[key]))
        # El motor solo escucha en la máquina local.
        if s.host not in ("127.0.0.1", "localhost", "::1"):
            s.host = "127.0.0.1"
        return s


settings = Settings.load()
