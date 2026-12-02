// Tests del generador .fsf: node --test tests/
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Fsf = require("../docs/js/fsf.js");

const FSF_DIR = path.join(__dirname, "..", "docs", "data", "fsf");
const tpl = (f) => fs.readFileSync(path.join(FSF_DIR, f), "utf8");

function gen(opts) {
  const d = Fsf.computeDesign(opts);
  assert.equal(d.ok, true, d.errors.join(" "));
  return { d, text: Fsf.buildFsf(tpl(d.template.file), d), base: tpl(d.template.file) };
}

test("100x20 estándar (motor derecha): solo cambian outputdir y feat_files", () => {
  const { d, text, base } = gen({ taskId: "muni", hand: "der", numBlocks: 10, blockSeconds: 20, tr: 2 });
  assert.equal(d.template.file, "100x20.fsf");
  assert.equal(d.npts, 100);
  assert.equal(d.totalSeconds, 200);
  const diff = Fsf.diffFields(base, text).map((x) => x.field).sort();
  assert.deepEqual(diff, ["feat_files(1)", "fmri(outputdir)"]);
  assert.equal(Fsf.readField(text, "fmri(outputdir)"), '"MOTOR_DER"');
  assert.equal(Fsf.readField(text, "feat_files(1)"), '"RUTA_AL_BOLD_4D"');
  // el resto del archivo (comentarios incluidos) queda idéntico línea a línea
  const a = base.split("\n"), b = text.split("\n");
  assert.equal(a.length, b.length);
  a.forEach((l, i) => { if (!/^set (fmri\(outputdir\)|feat_files\(1\))/.test(l)) assert.equal(b[i], l, `línea ${i + 1}`); });
});

test("150x30 estándar (LVV): solo cambian outputdir y feat_files", () => {
  const { d, text, base } = gen({ taskId: "lvv", numBlocks: 10, blockSeconds: 30, tr: 2 });
  assert.equal(d.template.file, "150x30.fsf");
  assert.equal(d.npts, 150);
  assert.equal(d.totalSeconds, 300);
  assert.deepEqual(Fsf.diffFields(base, text).map((x) => x.field).sort(), ["feat_files(1)", "fmri(outputdir)"]);
  assert.equal(Fsf.readField(text, "fmri(outputdir)"), '"LVV"');
});

test("motor izquierda usa MOTOR_IZQ", () => {
  const { text } = gen({ taskId: "muni", hand: "izq", numBlocks: 10, blockSeconds: 20, tr: 2 });
  assert.equal(Fsf.readField(text, "fmri(outputdir)"), '"MOTOR_IZQ"');
});

test("MEV con 6 bloques de 20 s: 60 volúmenes sobre 100x20", () => {
  const { d, text } = gen({ taskId: "mev", numBlocks: 6, blockSeconds: 20, tr: 2 });
  assert.equal(d.npts, 60);
  assert.equal(Fsf.readField(text, "fmri(npts)"), "60");
  assert.equal(Fsf.readField(text, "fmri(off1)"), "20");
});

test("más bloques que el estándar recalcula npts", () => {
  const { text } = gen({ taskId: "menv", numBlocks: 14, blockSeconds: 20, tr: 2 });
  assert.equal(Fsf.readField(text, "fmri(npts)"), "140");
});

test("TR distinto se escribe con 6 decimales", () => {
  const { d, text } = gen({ taskId: "lh", numBlocks: 10, blockSeconds: 20, tr: 2.5 });
  assert.equal(d.npts, 80);
  assert.equal(Fsf.readField(text, "fmri(tr)"), "2.500000");
  assert.ok(d.warnings.length > 0);
});

test("volúmenes descartados se suman a npts", () => {
  const { text } = gen({ taskId: "lh", numBlocks: 10, blockSeconds: 20, tr: 2, ndelete: 4 });
  assert.equal(Fsf.readField(text, "fmri(npts)"), "104");
  assert.equal(Fsf.readField(text, "fmri(ndelete)"), "4");
});

test("duración sin plantilla: parte de la más cercana, avisa y ajusta tiempos y pasa-altos", () => {
  const { d, text } = gen({ taskId: "lh", numBlocks: 10, blockSeconds: 24, tr: 2 });
  assert.equal(d.template.file, "100x20.fsf");
  assert.equal(d.template.exact, false);
  assert.equal(Fsf.readField(text, "fmri(on1)"), "24");
  assert.equal(Fsf.readField(text, "fmri(paradigm_hp)"), "72");
  assert.ok(d.warnings.some((w) => w.includes("No hay plantilla")));
});

test("npts no entero → error y no se genera", () => {
  const d = Fsf.computeDesign({ taskId: "lh", numBlocks: 10, blockSeconds: 20, tr: 3 });
  assert.equal(d.ok, false);
  assert.ok(d.errors.some((e) => e.includes("múltiplo del TR")));
  assert.throws(() => Fsf.buildFsf(tpl("100x20.fsf"), d));
});

test("bloques impares → error", () => {
  const d = Fsf.computeDesign({ taskId: "lh", numBlocks: 9, blockSeconds: 20, tr: 2 });
  assert.equal(d.ok, false);
});

test("tarea sin código → error", () => {
  const d = Fsf.computeDesign({ taskId: "xyz", numBlocks: 10, blockSeconds: 20, tr: 2 });
  assert.equal(d.ok, false);
});

test("rutas reales del motor reemplazan el marcador", () => {
  const d = Fsf.computeDesign({ taskId: "lh", numBlocks: 10, blockSeconds: 20, tr: 2 });
  const text = Fsf.buildFsf(tpl("100x20.fsf"), d, { featFiles: "/data/x/bold.nii.gz", outputdir: "/data/x/LH" });
  assert.equal(Fsf.readField(text, "feat_files(1)"), '"/data/x/bold.nii.gz"');
  assert.equal(Fsf.readField(text, "fmri(outputdir)"), '"/data/x/LH"');
});

test("nunca agrega campos que la plantilla no tenga", () => {
  assert.throws(() => Fsf.setField(tpl("100x20.fsf"), "fmri(inventado)", "1"));
});

test("valores no numéricos o enormes → error", () => {
  for (const nb of [NaN, "abc", -4, 1e12]) {
    assert.equal(Fsf.computeDesign({ taskId: "lh", numBlocks: nb, blockSeconds: 20, tr: 2 }).ok, false, String(nb));
  }
  assert.equal(Fsf.computeDesign({ taskId: "lh", numBlocks: 10, blockSeconds: 20, tr: 0.001 }).ok, false);
});

test("rutas con caracteres de Tcl se rechazan", () => {
  const d = Fsf.computeDesign({ taskId: "lh", numBlocks: 10, blockSeconds: 20, tr: 2 });
  for (const bad of ["/x/$HOME/b", "/x/[exec rm]/b", 'a"b', "a\\b"]) {
    assert.throws(() => Fsf.buildFsf(tpl("100x20.fsf"), d, { featFiles: bad }), /no acepta/);
  }
});
