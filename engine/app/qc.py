"""Indicadores de calidad de una tarea a partir de la carpeta .feat (sin dependencias externas).

Criterios (guía de validación, paso 4, y procesamiento_automatico.md):
  - movimiento máximo (MCFLIRT abs) ≤ 1,5 mm; si no, se repite;
  - movimientos bruscos: volúmenes con desplazamiento relativo > 0,5 mm;
  - movimiento ligado a la tarea: correlación entre los parámetros de movimiento y el regresor de la tarea;
  - la señal sigue el diseño: correlación entre la señal del clúster principal y el ajuste del modelo;
  - activación: clústeres significativos y z máximo.
"""
from __future__ import annotations

import math
from pathlib import Path

SPIKE_MM = 0.5
SPIKES_WARN = 3
TASK_MOTION_R = 0.3
TASK_MOTION_MIN_MM = 0.25  # por debajo de esto la correlación no importa
FIT_R = 0.3
HEAD_RADIUS_MM = 50.0  # para pasar rotaciones a mm (convención de FD)


# ---------------------------------------------------------------- lectura de archivos de FEAT

def read_column(path: Path) -> list[float]:
    """Un número por línea (archivos .rms de MCFLIRT)."""
    if not path.is_file():
        return []
    out = []
    for tok in path.read_text(encoding="utf-8", errors="replace").split():
        try:
            out.append(float(tok))
        except ValueError:
            pass
    return out


def read_table(path: Path) -> list[list[float]]:
    """Filas de números separados por espacios (tsplot, .par)."""
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            vals = [float(x) for x in line.split()]
        except ValueError:
            continue
        if vals:
            rows.append(vals)
    return rows


def read_design_mat(path: Path) -> list[list[float]]:
    """Matriz de diseño de FEAT (después de /Matrix)."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == "/Matrix") + 1
    except StopIteration:
        return []
    return read_table_lines(lines[start:])


def read_table_lines(lines: list[str]) -> list[list[float]]:
    rows = []
    for line in lines:
        try:
            vals = [float(x) for x in line.split()]
        except ValueError:
            continue
        if vals:
            rows.append(vals)
    return rows


def read_clusters(path: Path) -> list[dict]:
    """cluster_zstat1.txt → lista de clústeres (el más grande primero)."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        return []
    head = lines[0].split("\t")
    out = []
    for line in lines[1:]:
        cols = line.split("\t")
        if len(cols) != len(head):
            continue
        row = dict(zip(head, cols))
        try:
            out.append({
                "index": int(row["Cluster Index"]),
                "voxels": int(row["Voxels"]),
                "z_max": float(row["Z-MAX"]),
                "vox": [int(float(row["Z-MAX X (vox)"])), int(float(row["Z-MAX Y (vox)"])),
                        int(float(row["Z-MAX Z (vox)"]))],
            })
        except (KeyError, ValueError):
            continue
    out.sort(key=lambda c: c["voxels"], reverse=True)
    return out


# ---------------------------------------------------------------- estadística mínima

def detrend(x: list[float]) -> list[float]:
    n = len(x)
    if n < 3:
        return list(x)
    mt = (n - 1) / 2
    mx = sum(x) / n
    sxx = sum((i - mt) ** 2 for i in range(n))
    slope = sum((i - mt) * (v - mx) for i, v in enumerate(x)) / sxx
    return [v - mx - slope * (i - mt) for i, v in enumerate(x)]


def pearson(a: list[float], b: list[float]) -> float | None:
    n = min(len(a), len(b))
    if n < 3:
        return None
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va <= 1e-12 or vb <= 1e-12:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def task_motion(par: list[list[float]], regressor: list[float]) -> dict | None:
    """Mayor |r| entre los 6 parámetros de MCFLIRT (sin tendencia) y el regresor de la tarea.

    Solo cuenta si ese parámetro se movió al menos TASK_MOTION_MIN_MM (rotaciones a 50 mm).
    """
    if not par or len(par[0]) < 6 or len(regressor) < 3:
        return None
    names = ["rotación x", "rotación y", "rotación z", "traslación x", "traslación y", "traslación z"]
    best = None
    for j in range(6):
        col = [row[j] * (HEAD_RADIUS_MM if j < 3 else 1.0) for row in par]
        r = pearson(detrend(col), detrend(regressor))
        if r is None:
            continue
        rng = max(col) - min(col)
        item = {"r": round(r, 3), "param": names[j], "range_mm": round(rng, 3)}
        if best is None or abs(r) > abs(best["r"]):
            best = item
    return best


# ---------------------------------------------------------------- evaluación

def _n(v: float, d: int = 2) -> str:
    """Número con coma decimal (la interfaz está en español)."""
    return f"{v:.{d}f}".replace(".", ",")


def evaluate(feat_dir: Path, cutoff_mm: float) -> dict:
    """Lee la carpeta .feat y devuelve series para las gráficas, indicadores y veredicto."""
    mc = feat_dir / "mc"
    abs_ = read_column(mc / "prefiltered_func_data_mcf_abs.rms")
    rel = read_column(mc / "prefiltered_func_data_mcf_rel.rms")
    par = read_table(mc / "prefiltered_func_data_mcf.par")
    design = read_design_mat(feat_dir / "design.mat")
    ev1 = [row[0] for row in design] if design else []
    ts_file = feat_dir / "tsplot" / "tsplotc_zstat1.txt"
    ts_kind = "cluster"
    if not ts_file.is_file():
        ts_file, ts_kind = feat_dir / "tsplot" / "tsplot_zstat1.txt", "pico"
    ts = read_table(ts_file)
    clusters = read_clusters(feat_dir / "cluster_zstat1.txt")

    checks: list[dict] = []
    max_abs = max(abs_) if abs_ else None
    if max_abs is None:
        checks.append({"key": "motion", "label": "Movimiento máximo", "value": "sin datos", "state": "warn",
                       "note": "FEAT no dejó el registro de MCFLIRT"})
    else:
        ok = max_abs <= cutoff_mm
        checks.append({"key": "motion", "label": "Movimiento máximo", "value": f"{_n(max_abs)} mm",
                       "state": "ok" if ok else "fail",
                       "note": f"límite {_n(cutoff_mm, 1)} mm"})

    spikes = sum(1 for v in rel if v > SPIKE_MM)
    if rel:
        checks.append({"key": "spikes", "label": "Movimientos bruscos", "value": f"{spikes} vol.",
                       "state": "ok" if spikes <= SPIKES_WARN else "warn",
                       "note": f"saltos > {_n(SPIKE_MM, 1)} mm entre volúmenes"})

    tm = task_motion(par, ev1)
    if tm is not None:
        linked = abs(tm["r"]) > TASK_MOTION_R and tm["range_mm"] >= TASK_MOTION_MIN_MM
        checks.append({"key": "task_motion", "label": "Movimiento ligado a la tarea", "value": f"r = {_n(tm['r'])}",
                       "state": "warn" if linked else "ok",
                       "note": (f"{tm['param']} sigue los bloques: posible activación falsa" if linked
                                else "el movimiento no sigue los bloques")})

    fit_r = None
    if ts and len(ts[0]) >= 2:
        fit_r = pearson([r[0] for r in ts], [r[1] for r in ts])
    if not clusters:
        checks.append({"key": "fit", "label": "Señal sigue el diseño", "value": "—", "state": "warn",
                       "note": "sin clúster significativo para medirla"})
    elif fit_r is not None:
        checks.append({"key": "fit", "label": "Señal sigue el diseño", "value": f"r = {_n(fit_r)}",
                       "state": "ok" if fit_r >= FIT_R else "warn",
                       "note": "señal del clúster principal frente al modelo"})

    if clusters:
        zmax = max(c["z_max"] for c in clusters)
        checks.append({"key": "activation", "label": "Activación",
                       "value": f"{len(clusters)} clúster{'es' if len(clusters) != 1 else ''} · z máx. {_n(zmax, 1)}",
                       "state": "ok", "note": f"{sum(c['voxels'] for c in clusters)} vóxeles"})
    else:
        checks.append({"key": "activation", "label": "Activación", "value": "sin clústeres", "state": "warn",
                       "note": "no hay activación significativa (z > 2,3, p < 0,01)"})

    verdict, reason = "sirve", "Movimiento bajo y activación presente."
    fails = [c for c in checks if c["state"] == "fail"]
    warns = [c for c in checks if c["state"] == "warn"]
    if fails:
        verdict, reason = "repetir", f"{fails[0]['label']}: {fails[0]['value']} ({fails[0]['note']})."
    elif warns:
        verdict, reason = "revisar", f"{warns[0]['label']}: {warns[0]['note']}."

    return {
        "verdict": verdict,
        "reason": reason,
        "checks": checks,
        "motion": {"abs": [round(v, 4) for v in abs_], "rel": [round(v, 4) for v in rel],
                   "max_abs": round(max_abs, 4) if max_abs is not None else None,
                   "cutoff_mm": cutoff_mm, "pass": max_abs is not None and max_abs <= cutoff_mm},
        "signal": {"kind": ts_kind if ts else None,
                   "data": [round(r[0], 3) for r in ts], "fit": [round(r[1], 3) for r in ts if len(r) > 1],
                   "r": round(fit_r, 3) if fit_r is not None else None},
        "regressor": [round(v, 4) for v in ev1],
        "clusters": clusters[:5],
    }
