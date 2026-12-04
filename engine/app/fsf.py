"""Prepara el .fsf final para FEAT sin GUI.

  1. `design_for` + `build_fsf` arman el diseño a partir de la plantilla institucional (100x20 o 150x30),
     igual que docs/js/fsf.js: solo se reescriben los campos que cambian;
  2. `check_against_templates` verifica que el texto salga de una plantilla y difiera solo en esos campos;
  3. `finalize` escribe las rutas reales (feat_files, outputdir), los confounds y el total de voxeles,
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


# FEAT lee el .fsf como Tcl y después pasa las rutas a sh sin comillas: solo se aceptan caracteres seguros.
_PATH_OK = re.compile(r"^[A-Za-z0-9._/+-]+$")


def q(s: str) -> str:
    s = str(s)
    if not _PATH_OK.match(s):
        raise ValueError(f"La ruta {s!r} tiene caracteres que FEAT no acepta (solo letras, números, . _ - + y /)")
    return '"' + s + '"'


# ---- diseño automático (mismo cálculo que docs/js/fsf.js) ------------------------------------

# Códigos de FEAT (guía de procesamiento, paso 10.1).
TASK_CODES = ("MOTOR_DER", "MOTOR_IZQ", "MENV", "MEV", "LH", "LVV")

# Volúmenes de la serie → (bloques, segundos por bloque). Guía de validación, tabla 3.1.
DESIGN_BY_NVOLS = {100: (10, 20), 150: (10, 30), 60: (6, 20)}

# Segundos por bloque → plantilla institucional.
TEMPLATES = {20: "100x20.fsf", 30: "150x30.fsf"}

TEMPLATE_TR = 2.0


def template_seconds(name: str) -> int | None:
    """Segundos por bloque según el nombre de la plantilla (100x20.fsf → 20)."""
    m = re.fullmatch(r"(\d+)x(\d+)\.fsf", name or "")
    return int(m.group(2)) if m and int(m.group(2)) > 0 else None


def design_for(nvols: int, tr: float, template: str | None = None) -> dict:
    """Diseño institucional para una serie, o {'error': motivo} si no corresponde a ninguno.

    Sin `template` se elige por el número de volúmenes. Con `template` (elegida a mano) se usa esa plantilla
    tal cual: los bloques salen de su duración y del largo de la serie; FEAT corre igual que siempre."""
    if template:
        secs = template_seconds(template)
        if secs is None:
            return {"error": f"Plantilla desconocida: {template}"}
        if abs(float(tr) - TEMPLATE_TR) > 0.01:
            return {"error": f"TR de {tr:g} s: las plantillas son de {TEMPLATE_TR:g} s"}
        blocks = int(nvols * TEMPLATE_TR // secs)
        if blocks < 2:
            return {"error": f"{nvols} volúmenes no alcanzan para dos bloques de {secs} s"}
        return {"numBlocks": blocks, "blockSeconds": secs, "npts": nvols, "tr": TEMPLATE_TR,
                "template": template, "manual": True}
    if nvols not in DESIGN_BY_NVOLS:
        return {"error": f"{nvols} volúmenes: no corresponde a 100x20 (100 o 60 vol.) ni a 150x30 (150 vol.)"}
    if abs(float(tr) - TEMPLATE_TR) > 0.01:
        return {"error": f"TR de {tr:g} s: las plantillas son de {TEMPLATE_TR:g} s"}
    blocks, secs = DESIGN_BY_NVOLS[nvols]
    npts = blocks * secs / TEMPLATE_TR
    assert npts == nvols
    return {"numBlocks": blocks, "blockSeconds": secs, "npts": nvols, "tr": TEMPLATE_TR,
            "template": TEMPLATES[secs]}


def build_fsf(template_text: str, design: dict, code: str) -> str:
    """Mismo resultado que FsfGen.buildFsf() con la plantilla exacta (paradigm_hp no cambia)."""
    if code not in TASK_CODES and code != "TAREA":  # TAREA: tareas fuera de la guía (el motor pone la ruta)
        raise ValueError(f"Código de tarea desconocido: {code}")
    t = template_text
    t = set_field(t, "fmri(tr)", f"{design['tr']:.6f}")
    t = set_field(t, "fmri(npts)", str(design["npts"]))
    t = set_field(t, "fmri(ndelete)", "0")
    t = set_field(t, "fmri(off1)", str(design["blockSeconds"]))
    t = set_field(t, "fmri(on1)", str(design["blockSeconds"]))
    t = set_field(t, "fmri(phase1)", "0")  # empieza en reposo
    t = set_field(t, "fmri(stop1)", "-1")
    t = set_field(t, "fmri(outputdir)", q(code))
    t = set_field(t, "feat_files(1)", q("RUTA_AL_BOLD_4D"))
    return t


def fsf_for(fsf_dir: Path, design: dict, code: str) -> str:
    text = build_fsf((fsf_dir / design["template"]).read_text(encoding="utf-8"), design, code)
    check_against_templates(text, fsf_dir)
    return text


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
