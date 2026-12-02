"""Prepara el .fsf final para FEAT sin GUI.

El diseño lo genera la página (docs/js/fsf.js) a partir de la plantilla institucional. Aquí solo:
  1. se verifica que el texto recibido salga de una plantilla y que difiera solo en los campos permitidos;
  2. se escriben las rutas reales (feat_files, outputdir), los confounds y el total de voxeles,
     igual que haría la GUI de FEAT al cargar los datos.
"""
from __future__ import annotations

import re
from pathlib import Path

ALLOWED_DIFF = {
    "fmri(tr)", "fmri(npts)", "fmri(ndelete)", "fmri(off1)", "fmri(on1)", "fmri(phase1)",
    "fmri(stop1)", "fmri(outputdir)", "feat_files(1)", "fmri(paradigm_hp)",
}

_SET_RE = re.compile(r"^set (\S+) (.*)$")


def parse_fields(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _SET_RE.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def get_field(text: str, field: str) -> str | None:
    return parse_fields(text).get(field)


def set_field(text: str, field: str, value: str) -> str:
    rx = re.compile(r"^(set " + re.escape(field) + r" ).*$", re.M)
    if not rx.search(text):
        raise ValueError(f"La plantilla no tiene el campo {field}")
    return rx.sub(lambda m: m.group(1) + value, text, count=1)


def check_against_templates(text: str, fsf_dir: Path) -> str:
    """Devuelve el nombre de la plantilla de la que sale el diseño o lanza ValueError."""
    fields = parse_fields(text)
    best = None
    for tpl in sorted(fsf_dir.glob("*.fsf")):
        tf = parse_fields(tpl.read_text(encoding="utf-8"))
        if set(tf) != set(fields):
            continue
        diff = {k for k in tf if tf[k] != fields[k]}
        if diff <= ALLOWED_DIFF:
            return tpl.name
        best = (tpl.name, sorted(diff - ALLOWED_DIFF))
    if best:
        raise ValueError(f"El diseño cambia campos no permitidos respecto a {best[0]}: {', '.join(best[1])}")
    raise ValueError("El diseño no corresponde a ninguna plantilla institucional")


# FEAT lee el .fsf como Tcl: dentro de "..." se sustituyen $, [, ] y \.
_TCL_UNSAFE = re.compile(r'["$\[\]\\{}\n\r]')


def q(s: str) -> str:
    s = str(s)
    if _TCL_UNSAFE.search(s):
        raise ValueError(f"La ruta {s!r} tiene caracteres que FEAT no acepta ($ [ ] \\ {{ }} \" o saltos de línea)")
    return '"' + s + '"'


def finalize(text: str, *, bold_path: str, outputdir: str, total_voxels: int, confounds_path: str | None) -> str:
    """Escribe rutas reales y confounds. bold_path sin extensión, como lo guarda la GUI."""
    from .nifti import strip_ext

    t = set_field(text, "feat_files(1)", q(strip_ext(bold_path)))
    t = set_field(t, "fmri(outputdir)", q(outputdir))
    t = set_field(t, "fmri(totalVoxels)", str(int(total_voxels)))
    # No abrir ventanas de seguimiento: FEAT corre sin GUI.
    t = set_field(t, "fmri(featwatcher_yn)", "0")
    if confounds_path:
        t = set_field(t, "fmri(confoundevs)", "1")
        line = f"set confoundev_files(1) {q(confounds_path)}"
        if re.search(r"^set confoundev_files\(1\) ", t, re.M):
            t = re.sub(r"^set confoundev_files\(1\) .*$", line, t, count=1, flags=re.M)
        else:
            # Mismo formato y posición que escribe la GUI de FEAT: justo después de fmri(confoundevs).
            t = re.sub(
                r"^(set fmri\(confoundevs\) 1)$",
                lambda m: m.group(1) + "\n\n# Confound EVs text file for analysis 1\n" + line,
                t, count=1, flags=re.M,
            )
    return t
