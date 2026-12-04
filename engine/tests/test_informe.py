from app import informe

RESULT = {
    "code": "motor_mano_derecha", "verdict": "sirve", "reason": "Movimiento bajo.", "z_thresh": 2.3,
    "design": {"numBlocks": 10, "blockSeconds": 20, "tr": 2.0, "npts": 100, "template": "100x20.fsf"},
    "motion": {"max_abs": 0.41, "cutoff_mm": 3.0},
    "paradigm": {"match": True, "dicom_text": "10 reposo / 10 tarea"},
    "li": {"left": 300, "right": 100, "li": 0.5, "umbral": "z ≥ 2,3"},
    "peaks": [{"hemi": "izq", "label": "Giro precentral", "ba": 4, "z_max": 7.84, "voxels": 812,
               "mni": [-38.2, -22.0, 56.4]}],
}


def test_informe_borrador(data_dir):
    meta = {"id": "S1", "label": "Prueba", "series": [
        {"id": "S7", "number": 7, "kind": "bold", "description": "ep2d_bold_motor", "result": RESULT},
        {"id": "S2", "number": 2, "kind": "anat", "description": "t1"},
    ], "results": []}
    txt = informe.build(meta)
    for part in ("TÉCNICA", "HALLAZGOS", "OPINIÓN", "Documento de apoyo", "z > 2,3", "1. S7 · ep2d_bold_motor",
                 "Control de calidad: sirve", "0,41 mm", "coincide con el diseño", "+0,50", "300 vóxeles izq.",
                 "hemisferio izquierdo: Giro precentral · BA4 (motora primaria) · z máx. 7,8 · 812 vóxeles · MNI (-38, -22, 56)",
                 "[completar]"):
        assert part in txt, part
    assert "S2" not in txt


def test_informe_sin_series_ni_alineacion(data_dir):
    assert "Todavía no hay series procesadas" in informe.build({"id": "S1", "series": []})
    res = {**RESULT, "li": None, "peaks": [], "clusters": [{"index": 1}], "paradigm": {"match": False, "dicom_text": "x"}}
    txt = informe.build({"id": "S1", "series": [{"id": "S3", "kind": "bold", "result": res}]})
    assert "falta alinear con la T1" in txt
    assert "NO coincide" in txt
    assert "1 clúster(es)" in txt
