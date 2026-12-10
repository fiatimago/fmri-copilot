"""Borrador de informe (texto) con lo que el motor ya midió: control de calidad, paradigma, lateralidad y
ubicación de los clústeres en los atlas. Lo que solo puede decir el radiólogo queda como [completar].

Formato Técnica / Hallazgos / Opinión, como el borrador del pipeline de WSL2.
"""
from __future__ import annotations

import datetime

from . import lateralidad, studies

VEREDICTO = {"sirve": "sirve", "revisar": "revisar", "repetir": "repetir"}
HEMI = {"izq": "izquierdo", "der": "derecho", "línea media": "línea media"}
BA = {
    1: "somatosensorial primaria", 2: "somatosensorial primaria", 3: "somatosensorial primaria",
    4: "motora primaria", 5: "parietal superior", 6: "premotora / motora suplementaria", 7: "parietal superior",
    8: "campo ocular frontal", 9: "prefrontal dorsolateral", 10: "frontopolar", 11: "orbitofrontal",
    13: "ínsula", 17: "visual primaria", 18: "visual de asociación", 19: "visual de asociación",
    20: "temporal inferior", 21: "temporal medio", 22: "temporal superior (Wernicke)", 23: "cingulado posterior",
    24: "cingulado anterior", 32: "cingulado anterior", 37: "fusiforme", 38: "polo temporal", 39: "giro angular",
    40: "giro supramarginal", 41: "auditiva primaria", 42: "auditiva primaria", 44: "Broca (opercular)",
    45: "Broca (triangular)", 46: "prefrontal dorsolateral", 47: "frontal inferior orbital",
}


def _n(v, d: int = 2) -> str:
    return "—" if v is None else f"{v:.{d}f}".replace(".", ",").replace("-", "−")


def _li_text(li: dict | None) -> str:
    if not li:
        return "no calculado (el mapa todavía no está en MNI: falta alinear con la T1)"
    if li.get("li") is None:
        return lateralidad.label(None)
    v = li["li"]
    return (f"{'+' if v > 0 else ''}{_n(v)} ({lateralidad.label(v)}; {li['left']} vóxeles izq. / {li['right']} der.; "
            f"{li.get('umbral', 'clústeres de FEAT')})")


def _li_for(sid: str, res: dict) -> dict | None:
    """El LI guardado o, en resultados anteriores, calculado ahora con los mapas en MNI."""
    if res.get("li"):
        return res["li"]
    mni = (res.get("views") or {}).get("mni")
    if not mni:
        return None
    d = studies.study_dir(sid)
    stat = mni.get("stat")
    return lateralidad.from_files(d / mni["map"], d / stat if stat else None, float(res.get("z_thresh") or 2.3))


def _cluster(p: dict) -> str:
    where = p.get("label") or p.get("gyrus") or "sin etiqueta en los atlas"
    ba = f" · BA{p['ba']}{f' ({BA[p['ba']]})' if p['ba'] in BA else ''}" if p.get("ba") else ""
    hemi = HEMI.get(p.get("hemi"), "")
    mni = ", ".join(str(round(v)) for v in p.get("mni") or [])
    return f"hemisferio {hemi}: {where}{ba} · z máx. {_n(p.get('z_max'), 1)} · {p.get('voxels')} vóxeles · MNI ({mni})"


def _task(sid: str, title: str, res: dict) -> list[str]:
    L = [title]
    design = res.get("design") or {}
    if design:
        L.append(f"   Diseño: {design.get('numBlocks')} bloques de {design.get('blockSeconds')} s, TR {_n(design.get('tr'), 1)} s, "
                 f"{design.get('npts')} volúmenes ({str(design.get('template', '')).replace('.fsf', '')}).")
    m = res.get("motion") or {}
    L.append(f"   Control de calidad: {VEREDICTO.get(res.get('verdict'), '—')}. {res.get('reason') or ''}".rstrip())
    if m.get("max_abs") is not None:
        L.append(f"   Movimiento máximo {_n(m['max_abs'])} mm (límite {_n(m.get('cutoff_mm'), 1)} mm).")
    par = res.get("paradigm")
    if par:
        L.append(f"   Paradigma del DICOM: {'coincide con el diseño' if par['match'] else 'NO coincide con el diseño'} "
                 f"({par['dicom_text']}).")
    L.append(f"   Lateralidad (LI de hemisferio completo): {_li_text(_li_for(sid, res))}.")
    peaks = [p for p in res.get("peaks") or [] if p.get("mni")]
    if peaks:
        L.append("   Activación (clústeres de FEAT, ubicación automática y aproximada, verificar sobre la imagen):")
        L += [f"     - {_cluster(p)}" for p in peaks]
    elif res.get("clusters"):
        L.append(f"   Activación: {len(res['clusters'])} clúster(es); ubicación en atlas pendiente de la alineación.")
    else:
        L.append("   Activación: sin clústeres significativos.")
    L.append("   Hallazgos: [completar]")
    return L


def build(meta: dict) -> str:
    hoy = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    bolds = sorted((s for s in meta.get("series", []) if s.get("result") and s.get("kind") in ("bold", "bold_preproc")),
                   key=lambda s: (s.get("number") or 0, s["id"]))
    z = next((s["result"].get("z_thresh") for s in bolds if s["result"].get("z_thresh")), 2.3)
    L = [
        "BORRADOR DE INFORME · RM FUNCIONAL (fMRI)",
        f"Generado por fMRI Copilot el {hoy}. Documento de apoyo: requiere revisión y firma del médico radiólogo.",
        f"Estudio: {meta.get('label') or meta['id']}",
        "",
        "TÉCNICA",
        f"Resonancia magnética funcional BOLD con {len(bolds)} serie(s) de paradigmas en bloques y adquisición "
        "volumétrica potenciada en T1. Análisis con FSL FEAT (modelo lineal general, corrección de movimiento "
        f"MCFLIRT, umbral por clúster z > {_n(z, 1)}). Corregistro a la T1 del paciente y al MNI152 (FLIRT). "
        "Ubicación de los clústeres con los atlas Harvard-Oxford, Talairach y Juelich. "
        "Lateralidad: LI = (I − D) / (I + D) con los vóxeles de los clústeres significativos "
        "de todo el hemisferio en MNI; en tareas de lenguaje, la activación visual bilateral lo acerca a 0.",
        "",
        "HALLAZGOS",
        "Estudio morfológico: [completar]",
        "",
        "Series funcionales:",
    ]
    for n, s in enumerate(bolds, 1):
        L += _task(meta["id"], f"{n}. {s['id']} · {s.get('description') or s['result'].get('code')}", s["result"])
        L.append("")
    full = meta.get("results") or []
    if full:
        L.append("Procesamiento completo (fMRIPrep + FEAT):")
        for n, r in enumerate(full, 1):
            L += _task(meta["id"], f"{n}. {r.get('code')} ({r.get('series', '')})", r)
            L.append("")
    if not bolds and not full:
        L += ["   Todavía no hay series procesadas.", ""]
    L += ["OPINIÓN", "[completar]", ""]
    return "\n".join(L)
