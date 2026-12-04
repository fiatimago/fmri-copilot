"""Paradigma reposo/tarea que guardó el resonador Siemens en el DICOM de la BOLD, para compararlo con el diseño.

No cambia el análisis: FEAT siempre usa el diseño de la plantilla. Si el patrón del DICOM no coincide, la serie
queda marcada para revisar (¿se eligió la tarea correcta?, ¿el protocolo del equipo tiene otro paradigma?).

Dónde lo guarda Siemens:
  - XA (Enhanced MR): en el protocolo Phoenix, `<ParamArray.""paradigm"">` con `paradigm_size` elementos.
    Cada elemento es { ""baseline"" }, { ""active"" }, { ""ignore"" } o { } (vacío = el valor <Default>).
  - VE/VB: la secuencia privada (0021,1110) → (0021,1012) → (0021,1031) con (0021,1019) = 0/1 por volumen.
"""
from __future__ import annotations

import re
from pathlib import Path

_ARRAY = re.compile(r'ParamArray\.""paradigm"">\s*\{\s*<Default>\s*<ParamChoice\.""[^>]*>\s*\{(.*?)<Limit>\s*\{[^}]*\}\s*\}',
                    re.S)
_DEFAULT = re.compile(r'<Default>\s*""(\w+)""')
_SIZE = re.compile(r'ParamLong\.""paradigm_size"">\s*\{\s*(\d+)\s*\}')
_ITEM = re.compile(r'\{\s*(?:""(\w*)"")?\s*\}')
_CODE = {"baseline": 0, "active": 1, "ignore": None}


def parse_phoenix(text: str) -> list[int | None] | None:
    """Patrón de un ciclo (0 reposo, 1 tarea, None ignorar) a partir del texto del protocolo Phoenix."""
    m = _ARRAY.search(text)
    if not m:
        return None
    d = _DEFAULT.search(m.group(1))
    default = d.group(1) if d else "active"
    size = _SIZE.search(text)
    items = _ITEM.findall(text, m.end())
    n = int(size.group(1)) if size else len(items)
    out = []
    for v in items[:n]:
        lab = v or default
        if lab not in _CODE:
            return None
        out.append(_CODE[lab])
    return out or None


def _private_texts(ds, out: list[str]) -> list[str]:
    for el in ds:
        if el.VR == "SQ":
            for it in el.value:
                _private_texts(it, out)
        elif el.tag.is_private and isinstance(el.value, (bytes, bytearray)) and len(el.value) > 2000:
            out.append(el.value.decode("latin1", "ignore"))
    return out


def from_dicom(path: str | Path) -> dict | None:
    """{'pattern': [...], 'source': ...} leído de un archivo DICOM de la serie, o None si no lo trae."""
    import pydicom

    try:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True)
    except Exception:  # noqa: BLE001 — cualquier archivo raro: simplemente no hay paradigma
        return None
    sq = ds.get((0x0021, 0x1110))
    if sq is not None:
        try:
            c = sq.value[0][(0x0021, 0x1012)].value[0]
            pat = [int(round(float(x[(0x0021, 0x1019)].value))) for x in c[(0x0021, 0x1031)].value]
            if pat and 0 < sum(pat) < len(pat):
                return {"pattern": pat, "source": "secuencia privada de Siemens"}
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            pass
    for text in _private_texts(ds, []):
        pat = parse_phoenix(text)
        if pat and 0 < sum(p for p in pat if p) < len([p for p in pat if p is not None]):
            return {"pattern": pat, "source": "protocolo Phoenix de Siemens"}
    return None


def runs(pattern: list[int | None]) -> list[tuple[int, int]]:
    """[(etiqueta, largo), ...] sin los volúmenes a ignorar."""
    out: list[tuple[int, int]] = []
    for v in pattern:
        if v is None:
            continue
        if out and out[-1][0] == v:
            out[-1] = (v, out[-1][1] + 1)
        else:
            out.append((v, 1))
    return out


def describe(pattern: list[int | None]) -> str:
    r = runs(pattern)
    ign = sum(1 for v in pattern if v is None)
    txt = " / ".join(f"{n} {'tarea' if v else 'reposo'}" for v, n in r)
    return txt + (f" (+{ign} a ignorar)" if ign else "")


def compare(found: dict | None, design: dict | None) -> dict | None:
    """Compara el ciclo del DICOM con el del diseño (bloques de blockSeconds, empieza en reposo)."""
    if not found or not design or design.get("error"):
        return None
    per = round(design["blockSeconds"] / design["tr"])
    pattern = found["pattern"]
    r = runs(pattern)
    ignored = sum(1 for v in pattern if v is None)
    # Coincide si empieza en reposo, no descarta volúmenes y todos los bloques duran lo mismo que en el diseño
    # (el último puede quedar corto si el patrón del DICOM cubre toda la serie).
    match = (bool(r) and r[0][0] == 0 and ignored == 0
             and all(n == per for _, n in r[:-1]) and 0 < r[-1][1] <= per)
    return {
        "match": match,
        "source": found["source"],
        "dicom": "".join("x" if v is None else str(v) for v in pattern),
        "dicom_text": describe(pattern),
        "design_text": f"{per} reposo / {per} tarea (bloques de {design['blockSeconds']:g} s, TR {design['tr']:g} s)",
    }


def check(cmp: dict | None) -> dict | None:
    """Indicador para la lista de control de calidad del resultado."""
    if not cmp:
        return None
    if cmp["match"]:
        return {"key": "paradigm", "label": "Paradigma del DICOM", "value": "coincide", "state": "ok",
                "note": f"{cmp['dicom_text']} por ciclo, igual que el diseño"}
    return {"key": "paradigm", "label": "Paradigma del DICOM", "value": "no coincide", "state": "warn",
            "note": f"el equipo guardó {cmp['dicom_text']}; el diseño es {cmp['design_text']}"}
