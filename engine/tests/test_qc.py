import math

from app import qc


def write_feat(d, *, abs_max=0.4, spikes=0, task_motion=False, clusters=True, fit_noise=0.2):
    n = 100
    box = [1.0 if (i // 10) % 2 else 0.0 for i in range(n)]  # 10 bloques de 10 volúmenes (20 s, TR 2)
    (d / "mc").mkdir(parents=True)
    abs_ = [abs_max * (i / (n - 1)) for i in range(n)]
    rel = [0.05] * (n - 1)
    for i in range(spikes):
        rel[10 + i * 5] = 0.9
    (d / "mc" / "prefiltered_func_data_mcf_abs.rms").write_text("\n".join(f"{v}" for v in abs_))
    (d / "mc" / "prefiltered_func_data_mcf_rel.rms").write_text("\n".join(f"{v}" for v in rel))
    par = []
    for i in range(n):
        tz = (0.6 * box[i]) if task_motion else 0.01 * math.sin(i)
        par.append(f"0 0 0 0 0 {tz}")
    (d / "mc" / "prefiltered_func_data_mcf.par").write_text("\n".join(par))
    (d / "design.mat").write_text("/NumWaves 1\n/NumPoints 100\n/PPheights 1\n\n/Matrix\n" +
                                  "\n".join(f"{v - 0.5}" for v in box) + "\n")
    head = ("Cluster Index\tVoxels\tP\t-log10(P)\tZ-MAX\tZ-MAX X (vox)\tZ-MAX Y (vox)\tZ-MAX Z (vox)\t"
            "Z-COG X (vox)\tZ-COG Y (vox)\tZ-COG Z (vox)")
    rows = ["2\t300\t0\t20\t7.5\t30\t20\t10\t30\t20\t10", "1\t50\t0.001\t3\t4.1\t10\t11\t12\t10\t11\t12"]
    (d / "cluster_zstat1.txt").write_text(head + "\n" + ("\n".join(rows) if clusters else "") + "\n")
    (d / "tsplot").mkdir()
    name = "tsplotc_zstat1.txt" if clusters else "tsplot_zstat1.txt"
    lines = [f"{100 + 2 * b + fit_noise * math.sin(7 * i)} {100 + 2 * b} 0 0" for i, b in enumerate(box)]
    (d / "tsplot" / name).write_text("\n".join(lines))
    return d


def test_good_task_is_usable(tmp_path):
    r = qc.evaluate(write_feat(tmp_path / "a.feat"), 1.5)
    assert r["verdict"] == "sirve"
    assert r["signal"]["kind"] == "cluster" and r["signal"]["r"] > 0.9
    assert len(r["motion"]["abs"]) == 100 and r["motion"]["pass"]
    assert r["clusters"][0]["voxels"] == 300 and r["clusters"][0]["vox"] == [30, 20, 10]
    assert len(r["regressor"]) == 100


def test_motion_over_cutoff_means_repeat(tmp_path):
    r = qc.evaluate(write_feat(tmp_path / "a.feat", abs_max=2.0), 1.5)
    assert r["verdict"] == "repetir" and "Movimiento máximo" in r["reason"]


def test_spikes_and_task_motion_mean_review(tmp_path):
    r = qc.evaluate(write_feat(tmp_path / "a.feat", spikes=5), 1.5)
    assert r["verdict"] == "revisar"
    assert next(c for c in r["checks"] if c["key"] == "spikes")["state"] == "warn"
    r = qc.evaluate(write_feat(tmp_path / "b.feat", task_motion=True), 1.5)
    tm = next(c for c in r["checks"] if c["key"] == "task_motion")
    assert tm["state"] == "warn" and "traslación z" in tm["note"]


def test_no_clusters_means_review(tmp_path):
    r = qc.evaluate(write_feat(tmp_path / "a.feat", clusters=False), 1.5)
    assert r["verdict"] == "revisar" and r["clusters"] == []
    assert r["signal"]["kind"] == "pico"


def test_missing_files_do_not_crash(tmp_path):
    (tmp_path / "vacio.feat").mkdir()
    r = qc.evaluate(tmp_path / "vacio.feat", 1.5)
    assert r["verdict"] == "revisar" and r["motion"]["abs"] == []


def test_pearson_and_detrend():
    assert qc.pearson([1, 2, 3], [2, 4, 6]) == 1.0
    assert qc.pearson([1, 1, 1], [1, 2, 3]) is None
    assert max(abs(v) for v in qc.detrend([0, 1, 2, 3, 4])) < 1e-9
