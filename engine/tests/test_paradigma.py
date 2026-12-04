from app import paradigma
from app.pipeline import add_paradigm

# Fragmento del protocolo Phoenix de un Siemens XA: 10 "baseline" y 10 vacíos (= <Default> "active").
PHOENIX = (
    '<ParamLong.""paradigm_size""> { 20 } <ParamArray.""paradigm""> { <Default> <ParamChoice.""""> '
    '{ <Visible> ""true"" <Default> ""active"" <Limit> { ""ignore"" ""active"" ""baseline"" } } '
    + '{ ""baseline"" } ' * 10 + "{ } " * 10
    + '} <ParamBool.""t-test""> { } <ParamBool.""glm""> { ""true"" }'
)
DESIGN = {"numBlocks": 10, "blockSeconds": 20, "tr": 2.0, "npts": 100, "template": "100x20.fsf"}


def test_parse_phoenix_usa_el_default_en_los_vacios():
    assert paradigma.parse_phoenix(PHOENIX) == [0] * 10 + [1] * 10
    assert paradigma.parse_phoenix("sin paradigma") is None


def test_ignore_y_descripcion():
    text = PHOENIX.replace('{ ""baseline"" } ', '{ ""ignore"" } ', 2)
    pat = paradigma.parse_phoenix(text)
    assert pat[:2] == [None, None]
    assert paradigma.describe(pat) == "8 reposo / 10 tarea (+2 a ignorar)"


def test_compare():
    found = {"pattern": [0] * 10 + [1] * 10, "source": "x"}
    assert paradigma.compare(found, DESIGN)["match"] is True
    # todo el patrón de la serie, con el último bloque completo
    assert paradigma.compare({"pattern": ([0] * 10 + [1] * 10) * 5, "source": "x"}, DESIGN)["match"] is True
    other = paradigma.compare({"pattern": [0] * 15 + [1] * 15, "source": "x"}, DESIGN)
    assert other["match"] is False and "15 reposo / 15 tarea" in other["dicom_text"]
    assert paradigma.compare({"pattern": [1] * 10 + [0] * 10, "source": "x"}, DESIGN)["match"] is False
    assert paradigma.compare(None, DESIGN) is None
    assert paradigma.compare(found, {"error": "x"}) is None


def test_add_paradigm_pasa_a_revisar_si_no_coincide():
    res = {"verdict": "sirve", "reason": "ok", "checks": [{"key": "motion", "state": "ok"}]}
    add_paradigm(res, {"pattern": [0] * 15 + [1] * 15, "source": "x"}, DESIGN)
    assert res["verdict"] == "revisar" and res["paradigm"]["match"] is False
    assert res["checks"][-1]["key"] == "paradigm"
    ok = {"verdict": "sirve", "checks": []}
    add_paradigm(ok, {"pattern": [0] * 10 + [1] * 10, "source": "x"}, DESIGN)
    assert ok["verdict"] == "sirve" and ok["checks"][0]["state"] == "ok"
    none = {"verdict": "sirve", "checks": []}
    add_paradigm(none, None, DESIGN)
    assert none["paradigm"] is None and none["checks"] == []
