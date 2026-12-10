// Pruebas del lector NIfTI y de la lateralidad del visor propio (node --test tests/).
const test = require("node:test");
const assert = require("node:assert");
const zlib = require("node:zlib");
const V = require("../docs/js/visor.js");

function nifti({ shape, values, srow, datatype = 16, slope = 1, inter = 0 }) {
  const [nx, ny, nz] = shape;
  srow = srow || [[2, 0, 0, -(nx - 1)], [0, 2, 0, -(ny - 1)], [0, 0, 2, -(nz - 1)]];
  const width = { 2: 1, 4: 2, 16: 4 }[datatype];
  const buf = Buffer.alloc(352 + values.length * width);
  buf.writeInt32LE(348, 0);
  [3, nx, ny, nz, 1, 1, 1, 1].forEach((v, i) => buf.writeInt16LE(v, 40 + 2 * i));
  buf.writeInt16LE(datatype, 70);
  buf.writeInt16LE(width * 8, 72);
  [1, 2, 2, 2, 1, 0, 0, 0].forEach((v, i) => buf.writeFloatLE(v, 76 + 4 * i));
  buf.writeFloatLE(352, 108);
  buf.writeFloatLE(slope, 112);
  buf.writeFloatLE(inter, 116);
  buf.writeInt16LE(1, 254); // sform_code
  srow.forEach((row, r) => row.forEach((v, c) => buf.writeFloatLE(v, 280 + 16 * r + 4 * c)));
  buf.write("n+1\0", 344, "latin1");
  values.forEach((v, i) => {
    if (datatype === 16) buf.writeFloatLE(v, 352 + 4 * i);
    else if (datatype === 4) buf.writeInt16LE(v, 352 + 2 * i);
    else buf.writeUInt8(v, 352 + i);
  });
  return buf;
}

const ab = (b) => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);

test("lee NIfTI comprimido con su matriz vóxel → mm", async () => {
  const vals = Array.from({ length: 24 }, (_, i) => i);
  const gz = zlib.gzipSync(nifti({ shape: [4, 3, 2], values: vals }));
  const vol = V.parse(await V.gunzip(ab(gz)));
  assert.deepStrictEqual(vol.dims, [4, 3, 2]);
  assert.deepStrictEqual(Array.from(vol.data), vals);
  assert.strictEqual(V.valueAt(vol, [-3, -2, -1]), 0);
  assert.strictEqual(V.valueAt(vol, [3, 2, 1]), 23);
  assert.strictEqual(V.valueAt(vol, [50, 0, 0]), 0); // fuera del volumen
});

test("aplica scl_slope y scl_inter", () => {
  const vol = V.parse(ab(nifti({ shape: [2, 1, 1], values: [10, 20], datatype: 4, slope: 0.5, inter: 1 })));
  assert.deepStrictEqual(Array.from(vol.data), [6, 11]);
});

test("lateralidad: izquierda = x < 0, con umbral y máscara", () => {
  // 11 columnas: x = -10 … +10 mm
  const nx = 11;
  const ny = 3;
  const vals = [];
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) vals.push(i < 5 ? 4 : i === 9 ? 3 : i === 5 ? 9 : 0);
  const stat = V.parse(ab(nifti({ shape: [nx, ny, 1], values: vals })));
  const r = V.lateralidad(stat, null, 2.3, false);
  assert.deepStrictEqual([r.L, r.R], [15, 3]);
  assert.strictEqual(r.li, 12 / 18);
  assert.strictEqual(V.lateralidad(stat, null, 3.5, false).li, 1);
  const mask = V.parse(ab(nifti({ shape: [nx, ny, 1], values: vals.map((v, k) => (k % nx === 9 ? 1 : 0)) })));
  const m = V.lateralidad(stat, mask, 2.3, true);
  assert.deepStrictEqual([m.L, m.R, m.li], [0, 3, null]); // menos de 10 vóxeles
});

// Visor con un DOM mínimo: lo que se dibuja en cada panel y su tamaño.
function visorDePrueba(t) {
  const raf = global.requestAnimationFrame;
  global.requestAnimationFrame = (fn) => { fn(); return 0; };
  t.after(() => { global.requestAnimationFrame = raf; });
  const nada = () => {};
  const canvases = [0, 1, 2].map(() => {
    const c = { on: {}, addEventListener: (ev, fn) => { c.on[ev] = fn; } };
    const ctx = { createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }), putImageData: (img) => (c.img = img),
      beginPath: nada, moveTo: nada, lineTo: nada, stroke: nada };
    c.getContext = () => ctx;
    return c;
  });
  const host = { classList: { add: nada }, children: canvases.map((c) => ({ querySelector: () => c })) };
  const cur = [];
  return { viewer: V.create(host, { onCursor: (mm) => cur.push(mm) }), canvases, cur };
}

test("cada panel muestra su plano: axial x·y, coronal x·z, sagital y·z", (t) => {
  // 5 × 7 × 9 vóxeles de 2 mm; el brillo crece hacia adelante (y) para reconocer la orientación del sagital.
  const [nx, ny, nz] = [5, 7, 9];
  const vals = [];
  for (let k = 0; k < nz; k++) for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) vals.push(10 + j);
  const { viewer, canvases, cur } = visorDePrueba(t);
  viewer.setVolumes({ bg: V.parse(ab(nifti({ shape: [nx, ny, nz], values: vals }))) });
  const tam = canvases.map((c) => [c.width, c.height]);
  const mm = (n) => 2 * (n - 1) + 1;
  assert.deepStrictEqual(tam, [[mm(nx), mm(ny)], [mm(nx), mm(nz)], [mm(ny), mm(nz)]]);
  const [, , sa] = canvases;
  const fila = (x) => sa.img.data[x * 4];
  assert.ok(fila(0) > fila(sa.width - 1)); // anterior (A) a la izquierda, posterior (P) a la derecha
  // La rueda sobre el sagital cambia de corte en x.
  const antes = cur.at(-1);
  sa.on.wheel({ deltaY: -1, preventDefault() {} });
  assert.deepStrictEqual(cur.at(-1), [antes[0] + 1, antes[1], antes[2]]);
});
