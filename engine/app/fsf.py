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


# Valores aceptados en los campos que cambian. FEAT carga el .fsf como código Tcl, así que
# nada fuera de esta forma puede llegar a `feat`.
_NUM = r"-?\d{1,6}(?:\.\d{1,6})?"
FIELD_RULES = {
    "fmri(tr)": _NUM,
    "fmri(npts)": r"\d{1,5}",
    "fmri(ndelete)": r"\d{1,4}",
    "fmri(off1)": _NUM,
    "fmri(on1)": _NUM,
    "fmri(phase1)": _NUM,
    "fmri(stop1)": _NUM,
    "fmri(paradigm_hp)": _NUM,
    "fmri(outputdir)": r'"[A-Z][A-Z_]{0,30}"',
    "feat_files(1)": r'"RUTA_AL_BOLD_4D"',
}
assert set(FIELD_RULES) == ALLOWED_DIFF


def check_against_templates(text: str, fsf_dir: Path) -> str:
    """Devuelve el nombre de la plantilla de la que sale el diseño o lanza ValueError.

    El texto tiene que ser la plantilla línea por línea: comentarios y líneas idénticos, y solo
    los campos permitidos con valores de la forma esperada (números o el código de la tarea).
    """
    lines = text.replace("\r\n", "\n").split("\n")
    problems = None
    for tpl in sorted(fsf_dir.glob("*.fsf")):
        tlines = tpl.read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")
        if len(tlines) != len(lines):
            continue
        bad = []
        for i, (a, b) in enumerate(zip(tlines, lines), 1):
            if a == b:
                continue
            ma, mb = _SET_RE.match(a), _SET_RE.match(b)
            if not ma or not mb or ma.group(1) != mb.group(1):
                bad.append(f"línea {i}")
                continue
            field = ma.group(1)
            rule = FIELD_RULES.get(field)
            if rule is None:
                bad.append(field)
            elif not re.fullmatch(rule, mb.group(2)):
                bad.append(f"{field} = {mb.group(2)[:40]}")
        if not bad:
            return tpl.name
        if problems is None or len(bad) < len(problems[1]):
            problems = (tpl.name, bad)
    if problems:
        raise ValueError(f"El diseño no coincide con {problems[0]}: {', '.join(problems[1][:6])}")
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
