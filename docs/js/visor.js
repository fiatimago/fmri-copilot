// visor.js — Visor propio de mapas fMRI (sin WebGL ni librerías): lector NIfTI y tres cortes en canvas 2D.
//
// Nifti.load(url)  → { dims, vox, affine, inv, data }   (NIfTI-1/2, .nii o .nii.gz, primer volumen)
// Visor.create(el) → visor con axial grande + coronal + sagital, convención radiológica (R a la izquierda),
//                    rueda = corte, clic/arrastre = cruz. El mapa va en jet desde el umbral, como el visor de
//                    WSL2: cada vóxel se busca por su posición en mm, así el fondo y el mapa no necesitan la
//                    misma rejilla (MNI 1 mm de fondo con mapa a 2 mm, T1 del paciente, BOLD).
// Visor.lateralidad(stat, mask, thr, soloClusteres) → { L, R, li } contando vóxeles por hemisferio (x < 0 = izq.).
(function (root) {
  "use strict";

  // ------------------------------------------------------------------ NIfTI
  const TIPOS = {
    2: [Uint8Array, 1], 4: [Int16Array, 2], 8: [Int32Array, 4], 16: [Float32Array, 4], 64: [Float64Array, 8],
    256: [Int8Array, 1], 512: [Uint16Array, 2], 768: [Uint32Array, 4],
  };
  const GETTER = {
    2: "getUint8", 4: "getInt16", 8: "getInt32", 16: "getFloat32", 64: "getFloat64",
    256: "getInt8", 512: "getUint16", 768: "getUint32",
  };

  async function gunzip(buf) {
    const u = new Uint8Array(buf, 0, 2);
    if (u[0] !== 0x1f || u[1] !== 0x8b) return buf;
    const stream = new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"));
    return new Response(stream).arrayBuffer();
  }

  function quatAffine(b, c, d, qx, qy, qz, px, py, pz, qfac) {
    const a = Math.sqrt(Math.max(0, 1 - (b * b + c * c + d * d)));
    const R = [
      [a * a + b * b - c * c - d * d, 2 * (b * c - a * d), 2 * (b * d + a * c)],
      [2 * (b * c + a * d), a * a + c * c - b * b - d * d, 2 * (c * d - a * b)],
      [2 * (b * d - a * c), 2 * (c * d + a * b), a * a + d * d - c * c - b * b],
    ];
    const s = [px, py, (qfac < 0 ? -1 : 1) * pz];
    return [
      [R[0][0] * s[0], R[0][1] * s[1], R[0][2] * s[2], qx],
      [R[1][0] * s[0], R[1][1] * s[1], R[1][2] * s[2], qy],
      [R[2][0] * s[0], R[2][1] * s[1], R[2][2] * s[2], qz],
    ];
  }

  function invert(A) {
    const [a, b, c] = A[0], [d, e, f] = A[1], [g, h, i] = A[2];
    const det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g);
    if (!det) throw new Error("matriz de orientación no invertible");
    const M = [
      [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
      [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
      [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det],
    ];
    const t = [A[0][3], A[1][3], A[2][3]];
    return M.map((r) => [r[0], r[1], r[2], -(r[0] * t[0] + r[1] * t[1] + r[2] * t[2])]);
  }

  // Cabecera y primer volumen, con la escala (scl_slope/inter) aplicada.
  function parse(buf) {
    const dv = new DataView(buf);
    let le = true;
    let size = dv.getInt32(0, true);
    if (size !== 348 && size !== 540) {
      le = false;
      size = dv.getInt32(0, false);
    }
    if (size !== 348 && size !== 540) throw new Error("no es un NIfTI");
    const v2 = size === 540;
    const i16 = (o) => dv.getInt16(o, le);
    const f32 = (o) => dv.getFloat32(o, le);
    const f64 = (o) => dv.getFloat64(o, le);
    const i64 = (o) => Number(dv.getBigInt64(o, le));
    let dim, pix, type, off, slope, inter, qcode, scode, q, srow;
    if (!v2) {
      dim = [...Array(8)].map((_, k) => i16(40 + 2 * k));
      pix = [...Array(8)].map((_, k) => f32(76 + 4 * k));
      type = i16(70);
      off = f32(108);
      slope = f32(112);
      inter = f32(116);
      qcode = i16(252);
      scode = i16(254);
      q = [256, 260, 264, 268, 272, 276].map(f32);
      srow = [280, 296, 312].map((o) => [0, 1, 2, 3].map((k) => f32(o + 4 * k)));
    } else {
      dim = [...Array(8)].map((_, k) => i64(16 + 8 * k));
      pix = [...Array(8)].map((_, k) => f64(104 + 8 * k));
      type = i16(12);
      off = i64(168);
      slope = f64(176);
      inter = f64(184);
      qcode = dv.getInt32(344, le);
      scode = dv.getInt32(348, le);
      q = [352, 360, 368, 376, 384, 392].map(f64);
      srow = [400, 432, 464].map((o) => [0, 1, 2, 3].map((k) => f64(o + 8 * k)));
    }
    const dims = [dim[1], dim[2] || 1, dim[3] || 1];
    const vox = [Math.abs(pix[1]) || 1, Math.abs(pix[2]) || 1, Math.abs(pix[3]) || 1];
    let affine;
    if (scode > 0) affine = srow;
    else if (qcode > 0) affine = quatAffine(q[0], q[1], q[2], q[3], q[4], q[5], vox[0], vox[1], vox[2], pix[0]);
    else affine = [[vox[0], 0, 0, 0], [0, vox[1], 0, 0], [0, 0, vox[2], 0]];
    const tipo = TIPOS[type];
    if (!tipo) throw new Error(`tipo de dato NIfTI ${type} no soportado`);
    const n = dims[0] * dims[1] * dims[2];
    const start = Math.max(Math.round(off), v2 ? 544 : 352);
    if (start + n * tipo[1] > buf.byteLength) throw new Error("el archivo NIfTI está incompleto");
    const data = new Float32Array(n);
    if (le && start % tipo[1] === 0) {
      data.set(new tipo[0](buf, start, n));
    } else {
      const g = GETTER[type];
      for (let k = 0; k < n; k++) data[k] = dv[g](start + k * tipo[1], le);
    }
    const s = slope && Number.isFinite(slope) ? slope : 1;
    const b = Number.isFinite(inter) ? inter : 0;
    if (s !== 1 || b !== 0) for (let k = 0; k < n; k++) data[k] = data[k] * s + b;
    return { dims, vox, affine, inv: invert(affine), data };
  }

  const cache = new Map();
  function load(url) {
    if (!cache.has(url)) {
      const p = fetch(url)
        .then((r) => {
          if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
          return r.arrayBuffer();
        })
        .then(gunzip)
        .then(parse);
      p.catch(() => cache.delete(url));
      cache.set(url, p);
      // Los volúmenes pesan (MNI de 1 mm ≈ 29 MB): se guardan los últimos 10.
      while (cache.size > 10) cache.delete(cache.keys().next().value);
    }
    return cache.get(url);
  }

  // Valor en una posición en mm (vóxel más cercano); 0 fuera del volumen.
  function valueAt(vol, mm) {
    if (!vol) return 0;
    const M = vol.inv;
    const i = Math.round(M[0][0] * mm[0] + M[0][1] * mm[1] + M[0][2] * mm[2] + M[0][3]);
    const j = Math.round(M[1][0] * mm[0] + M[1][1] * mm[1] + M[1][2] * mm[2] + M[1][3]);
    const k = Math.round(M[2][0] * mm[0] + M[2][1] * mm[1] + M[2][2] * mm[2] + M[2][3]);
    const [nx, ny, nz] = vol.dims;
    if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) return 0;
    return vol.data[(k * ny + j) * nx + i];
  }

  function toMm(vol, i, j, k) {
    const A = vol.affine;
    return [0, 1, 2].map((r) => A[r][0] * i + A[r][1] * j + A[r][2] * k + A[r][3]);
  }

  // Caja en mm que ocupa el volumen (las 8 esquinas).
  function bounds(vol) {
    const [nx, ny, nz] = vol.dims;
    const lo = [Infinity, Infinity, Infinity];
    const hi = [-Infinity, -Infinity, -Infinity];
    for (const i of [0, nx - 1]) for (const j of [0, ny - 1]) for (const k of [0, nz - 1]) {
      const p = toMm(vol, i, j, k);
      for (let a = 0; a < 3; a++) {
        lo[a] = Math.min(lo[a], p[a]);
        hi[a] = Math.max(hi[a], p[a]);
      }
    }
    return { lo, hi };
  }

  // Percentil sobre una muestra (rápido aunque el volumen tenga millones de vóxeles).
  function percentile(vals, p) {
    if (!vals.length) return null;
    const s = Float32Array.from(vals).sort();
    return s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))];
  }

  function sample(vol, keep, max = 200000) {
    const step = Math.max(1, Math.floor(vol.data.length / max));
    const out = [];
    for (let k = 0; k < vol.data.length; k += step) if (keep(vol.data[k])) out.push(vol.data[k]);
    return out;
  }

  // Ventana de grises del fondo: percentiles 1 y 99,5 de lo que no es cero.
  function grayWindow(vol) {
    const v = sample(vol, (x) => x > 0);
    const lo = percentile(v, 1) || 0;
    const hi = percentile(v, 99.5) || 1;
    return [lo, hi > lo ? hi : lo + 1];
  }

  // Escala alta del mapa: percentil 99,5 de lo que supera el umbral (no lo fija un vóxel suelto).
  function statMax(vol, thr) {
    const v = sample(vol, (x) => x > thr);
    return Math.max(thr + 0.5, percentile(v, 99.5) || thr + 4);
  }

  // Posición del máximo del mapa (para abrir el visor sobre la activación más fuerte).
  function peak(vol, mask) {
    let best = -Infinity;
    let at = -1;
    const d = vol.data;
    for (let k = 0; k < d.length; k++) {
      if (d[k] > best && (!mask || mask.data[k] > 0)) {
        best = d[k];
        at = k;
      }
    }
    if (at < 0 || best <= 0) return null;
    const [nx, ny] = vol.dims;
    return toMm(vol, at % nx, Math.floor(at / nx) % ny, Math.floor(at / (nx * ny)));
  }

  // jet, como el visor de WSL2: azul oscuro → azul → cian → amarillo → rojo → rojo oscuro
  const JET_STOPS = [[0, 0, 0.56], [0, 0, 1], [0, 1, 1], [1, 1, 0], [1, 0, 0], [0.5, 0, 0]];
  const JET = new Uint8Array(256 * 3);
  for (let n = 0; n < 256; n++) {
    const t = (n / 255) * 5;
    const i = Math.min(4, Math.floor(t));
    const f = t - i;
    for (let c = 0; c < 3; c++) JET[n * 3 + c] = Math.round(255 * (JET_STOPS[i][c] + (JET_STOPS[i + 1][c] - JET_STOPS[i][c]) * f));
  }
  const JET_CSS = `linear-gradient(90deg, ${JET_STOPS.map((c) => `rgb(${c.map((v) => Math.round(v * 255)).join(",")})`).join(", ")})`;

  // ------------------------------------------------------------------ lateralidad
  // LI = (I − D) / (I + D) con los vóxeles sobre el umbral; +1 = todo a la izquierda. Necesita el mapa en MNI
  // (x < 0 es el hemisferio izquierdo). Con menos de 10 vóxeles no se calcula.
  function lateralidad(stat, mask, thr, soloClusteres) {
    if (!stat) return null;
    const [nx, ny, nz] = stat.dims;
    const A = stat.affine;
    const same = mask && mask.dims.every((v, i) => v === stat.dims[i]);
    let L = 0;
    let R = 0;
    for (let k = 0; k < nz; k++) {
      for (let j = 0; j < ny; j++) {
        const base = (k * ny + j) * nx;
        const xb = A[0][1] * j + A[0][2] * k + A[0][3];
        for (let i = 0; i < nx; i++) {
          const v = stat.data[base + i];
          if (!(v >= thr)) continue;
          if (soloClusteres && mask) {
            const m = same ? mask.data[base + i] : valueAt(mask, toMm(stat, i, j, k));
            if (!(m > 0)) continue;
          }
          const x = A[0][0] * i + xb;
          if (x < -0.5) L++;
          else if (x > 0.5) R++;
        }
      }
    }
    const n = L + R;
    return { L, R, li: n >= 10 ? (L - R) / n : null };
  }

  // ------------------------------------------------------------------ visor
  const VISTAS = [
    // h/v: eje en mm que recorren columnas/filas y su sentido (−1 = de mayor a menor), n: eje del corte
    { id: "ax", nombre: "Axial", h: 0, v: 1, n: 2, letras: ["R", "L"] },
    { id: "co", nombre: "Coronal", h: 0, v: 2, n: 1, letras: ["R", "L"] },
    { id: "sa", nombre: "Sagital", h: 1, v: 2, n: 0, letras: ["A", "P"] },
  ];

  function create(host, opts = {}) {
    host.classList.add("visor3");
    host.innerHTML = VISTAS.map((v) => `<div class="visor3-vista visor3-${v.id}">
        <canvas tabindex="0" aria-label="Corte ${v.nombre.toLowerCase()}: rueda o flechas para cambiar de corte, clic para mover la cruz"></canvas>
        <span class="visor3-letra izq">${v.letras[0]}</span><span class="visor3-letra der">${v.letras[1]}</span>
        <span class="visor3-nombre">${v.nombre}</span>
      </div>`).join("");
    const st = {
      bg: null, stat: null, mask: null, win: [0, 1], box: null, step: 1, cur: [0, 0, 0],
      thr: 2.3, vmax: 6, opacity: 0.85, soloClusteres: true, raf: 0,
    };
    const views = VISTAS.map((v, idx) => {
      const el = host.children[idx];
      const canvas = el.querySelector("canvas");
      // Tamaño en píxeles: w × h2 (h y v son los ejes de la vista: no se pisan).
      return { ...v, canvas, ctx: canvas.getContext("2d"), w: 0, h2: 0, img: null };
    });

    // Columna/fila → mm. Convención radiológica: la derecha del paciente (x mayor) a la izquierda.
    const pixToMm = (v, c, r) => {
      const p = st.cur.slice();
      p[v.h] = st.box.hi[v.h] - c * st.step;
      p[v.v] = st.box.hi[v.v] - r * st.step;
      return p;
    };
    const mmToPix = (v) => [(st.box.hi[v.h] - st.cur[v.h]) / st.step, (st.box.hi[v.v] - st.cur[v.v]) / st.step];

    function layout() {
      for (const v of views) {
        v.w = Math.max(1, Math.round((st.box.hi[v.h] - st.box.lo[v.h]) / st.step) + 1);
        v.h2 = Math.max(1, Math.round((st.box.hi[v.v] - st.box.lo[v.v]) / st.step) + 1);
        v.canvas.width = v.w;
        v.canvas.height = v.h2;
        v.img = v.ctx.createImageData(v.w, v.h2);
      }
    }

    function drawView(v) {
      const d = v.img.data;
      const [g0, g1] = st.win;
      const gs = 255 / (g1 - g0);
      const a = st.opacity;
      const span = st.vmax - st.thr;
      const p = st.cur.slice();
      for (let r = 0; r < v.h2; r++) {
        p[v.v] = st.box.hi[v.v] - r * st.step;
        for (let c = 0; c < v.w; c++) {
          p[v.h] = st.box.hi[v.h] - c * st.step;
          let g = (valueAt(st.bg, p) - g0) * gs;
          g = g < 0 ? 0 : g > 255 ? 255 : g;
          let R = g;
          let G = g;
          let B = g;
          if (st.stat) {
            const z = valueAt(st.stat, p);
            if (z >= st.thr && (!st.soloClusteres || !st.mask || valueAt(st.mask, p) > 0)) {
              let t = span > 0 ? (z - st.thr) / span : 1;
              t = t > 1 ? 1 : t;
              const n = Math.round(t * 255) * 3;
              R = R * (1 - a) + JET[n] * a;
              G = G * (1 - a) + JET[n + 1] * a;
              B = B * (1 - a) + JET[n + 2] * a;
            }
          }
          const o = (r * v.w + c) * 4;
          d[o] = R;
          d[o + 1] = G;
          d[o + 2] = B;
          d[o + 3] = 255;
        }
      }
      v.ctx.putImageData(v.img, 0, 0);
      const [px, py] = mmToPix(v);
      v.ctx.strokeStyle = "rgba(126, 199, 217, 0.6)";
      v.ctx.lineWidth = Math.max(0.6, v.w / 300);
      v.ctx.beginPath();
      v.ctx.moveTo(px + 0.5, 0);
      v.ctx.lineTo(px + 0.5, v.h2);
      v.ctx.moveTo(0, py + 0.5);
      v.ctx.lineTo(v.w, py + 0.5);
      v.ctx.stroke();
    }

    function draw() {
      if (!st.bg) return;
      if (st.raf) return;
      st.raf = requestAnimationFrame(() => {
        st.raf = 0;
        views.forEach(drawView);
        if (opts.onCursor) opts.onCursor(st.cur.slice(), info(st.cur));
      });
    }

    function info(mm) {
      const z = st.stat ? valueAt(st.stat, mm) : 0;
      const enMascara = !st.mask || valueAt(st.mask, mm) > 0;
      return { z, activo: z >= st.thr && (!st.soloClusteres || enMascara) };
    }

    // Píxel del canvas bajo el ratón (el canvas se escala con object-fit: contain).
    function pixelAt(v, e) {
      const r = v.canvas.getBoundingClientRect();
      const sc = Math.min(r.width / v.w, r.height / v.h2);
      const ox = (r.width - v.w * sc) / 2;
      const oy = (r.height - v.h2 * sc) / 2;
      const c = Math.floor((e.clientX - r.left - ox) / sc);
      const rr = Math.floor((e.clientY - r.top - oy) / sc);
      if (c < 0 || rr < 0 || c >= v.w || rr >= v.h2) return null;
      return [c, rr];
    }

    function moveSlice(v, dir) {
      const ax = v.n;
      st.cur[ax] = Math.max(st.box.lo[ax], Math.min(st.box.hi[ax], st.cur[ax] + dir * st.step));
      draw();
    }

    for (const v of views) {
      let drag = false;
      const set = (e) => {
        const px = pixelAt(v, e);
        if (!px || !st.bg) return;
        st.cur = pixToMm(v, px[0], px[1]);
        draw();
      };
      v.canvas.addEventListener("pointerdown", (e) => {
        drag = true;
        v.canvas.setPointerCapture(e.pointerId);
        set(e);
      });
      v.canvas.addEventListener("pointerup", () => (drag = false));
      v.canvas.addEventListener("pointercancel", () => (drag = false));
      v.canvas.addEventListener("pointermove", (e) => {
        if (drag) return set(e);
        const px = pixelAt(v, e);
        if (px && st.bg && opts.onHover) {
          const mm = pixToMm(v, px[0], px[1]);
          opts.onHover(mm, info(mm));
        }
      });
      v.canvas.addEventListener("pointerleave", () => opts.onHover && opts.onHover(null));
      v.canvas.addEventListener("wheel", (e) => {
        if (!st.bg) return;
        e.preventDefault();
        moveSlice(v, e.deltaY < 0 ? 1 : -1);
      }, { passive: false });
      v.canvas.addEventListener("keydown", (e) => {
        if (!st.bg) return;
        const k = { ArrowUp: 1, PageUp: 1, ArrowRight: 1, ArrowDown: -1, PageDown: -1, ArrowLeft: -1 }[e.key];
        if (k) {
          e.preventDefault();
          moveSlice(v, k);
        }
      });
    }

    return {
      // Fondo (obligatorio), mapa z sin umbral (stat) y mapa de clústeres de FEAT (mask). Sin stat se usa mask.
      setVolumes({ bg, stat = null, mask = null }) {
        const nuevoFondo = bg !== st.bg;
        st.bg = bg;
        st.stat = stat || mask;
        st.mask = stat ? mask : null;
        if (nuevoFondo) {
          st.win = grayWindow(bg);
          st.box = bounds(bg);
          st.step = Math.min(1, ...bg.vox);
          layout();
          const pk = st.stat ? peak(st.stat, st.mask) : null;
          st.cur = pk || st.box.lo.map((lo, a) => (lo + st.box.hi[a]) / 2);
        }
        draw();
      },
      set(o) {
        Object.assign(st, o);
        draw();
      },
      tieneClusteres: () => !!st.mask,
      draw,
    };
  }

  const api = { load, parse, gunzip, valueAt, lateralidad, statMax, JET_CSS };
  root.Nifti = api;
  root.Visor = { create, lateralidad, statMax, JET_CSS };
  if (typeof module !== "undefined" && module.exports) module.exports = { ...api, create };
})(typeof window !== "undefined" ? window : globalThis);
