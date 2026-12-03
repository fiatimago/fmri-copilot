// fsf.js — Generador de diseños FEAT (.fsf) a partir de las plantillas institucionales.
//
// Regla: se parte SIEMPRE de la plantilla (docs/data/fsf/100x20.fsf o 150x30.fsf) y solo se
// reescriben las líneas `set ...` de los campos que cambian. Todo lo demás queda byte a byte igual.
//
// Funciona en el navegador (window.FsfGen) y en Node (module.exports) para los tests de tests/.
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.FsfGen = api;
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // Plantillas disponibles: duración de bloque (s) → archivo.
  const TEMPLATES = {
    20: { file: "100x20.fsf", npts: 100, blockSeconds: 20 },
    30: { file: "150x30.fsf", npts: 150, blockSeconds: 30 },
  };

  // Código de tarea (guía de procesamiento, paso 10.1) según el id de investigacion-tasks.json.
  const TASK_CODES = {
    muni: { der: "MOTOR_DER", izq: "MOTOR_IZQ" },
    menv: "MENV",
    mev: "MEV",
    lh: "LH",
    lvv: "LVV",
  };

  const FEAT_FILES_MARKER = "RUTA_AL_BOLD_4D";
  const MAX_NPTS = 2000;
  const MAX_BLOCKS = 200;
  // FEAT lee el .fsf como Tcl: dentro de "..." se sustituyen $, [, ] y \.
  const TCL_UNSAFE = /["$[\]\\{}\n\r]/;

  function taskCode(taskId, hand) {
    const c = TASK_CODES[taskId];
    if (!c) return null;
    if (typeof c === "string") return c;
    return c[hand === "izq" ? "izq" : "der"];
  }

  // Elige la plantilla: la de igual duración de bloque; si no hay, la más cercana.
  function pickTemplate(blockSeconds) {
    if (TEMPLATES[blockSeconds]) return { ...TEMPLATES[blockSeconds], exact: true };
    const keys = Object.keys(TEMPLATES).map(Number);
    keys.sort((a, b) => Math.abs(a - blockSeconds) - Math.abs(b - blockSeconds) || a - b);
    return { ...TEMPLATES[keys[0]], exact: false };
  }

  function readField(text, field) {
    const re = new RegExp("^set " + escapeRe(field) + " (.*)$", "m");
    const m = text.match(re);
    return m ? m[1].trim() : null;
  }

  function escapeRe(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  // Reemplaza el valor de una línea `set <field> <valor>` existente. Falla si el campo no está:
  // nunca se agregan campos que la plantilla no tenga.
  function setField(text, field, value) {
    const re = new RegExp("^(set " + escapeRe(field) + " ).*$", "m");
    if (!re.test(text)) throw new Error(`La plantilla no tiene el campo ${field}`);
    return text.replace(re, (_, head) => head + value);
  }

  function formatTr(tr) {
    return Number(tr).toFixed(6); // la plantilla usa 2.000000
  }

  function isInt(n) {
    return Number.isFinite(n) && Math.abs(n - Math.round(n)) < 1e-9;
  }

  // Valida y calcula el diseño. No toca texto.
  //   opts: { taskId, hand, numBlocks, blockSeconds, tr, ndelete }
  // numBlocks = número total de bloques (reposo + activación), igual que en Investigación.
  function computeDesign(opts) {
    const errors = [];
    const warnings = [];
    const numBlocks = Number(opts.numBlocks);
    const blockSeconds = Number(opts.blockSeconds);
    const tr = Number(opts.tr);
    const ndelete = opts.ndelete == null || opts.ndelete === "" ? 0 : Number(opts.ndelete);

    if (!isInt(numBlocks) || numBlocks < 2) errors.push("El número de bloques debe ser un entero ≥ 2.");
    else if (numBlocks > MAX_BLOCKS) errors.push(`Más de ${MAX_BLOCKS} bloques no es un diseño realista.`);
    else if (numBlocks % 2 !== 0) errors.push("El número de bloques debe ser par (pares reposo/activación).");
    if (!(blockSeconds > 0)) errors.push("La duración de bloque debe ser mayor que 0.");
    if (!(tr > 0)) errors.push("El TR debe ser mayor que 0.");
    if (!isInt(ndelete) || ndelete < 0) errors.push("Los volúmenes a descartar deben ser un entero ≥ 0.");

    const code = taskCode(opts.taskId, opts.hand);
    if (!code) errors.push(`La tarea «${opts.taskId}» no tiene código de FEAT definido.`);

    let npts = null;
    let volsPerBlock = null;
    if (blockSeconds > 0 && tr > 0) {
      volsPerBlock = blockSeconds / tr;
      if (!isInt(volsPerBlock)) {
        errors.push(`La duración de bloque (${blockSeconds} s) no es múltiplo del TR (${tr} s): ${round(volsPerBlock)} volúmenes por bloque.`);
      }
    }
    if (isInt(numBlocks) && blockSeconds > 0 && tr > 0) {
      const raw = (numBlocks * blockSeconds) / tr;
      if (!isInt(raw)) errors.push(`n_bloques × duración / TR = ${round(raw)} no es un número entero de volúmenes.`);
      else npts = Math.round(raw) + (isInt(ndelete) && ndelete > 0 ? ndelete : 0);
      if (npts != null && npts > MAX_NPTS) {
        errors.push(`${npts} volúmenes supera el máximo razonable (${MAX_NPTS}). Revisa bloques, duración y TR.`);
        npts = null;
      }
    }

    const template = blockSeconds > 0 ? pickTemplate(blockSeconds) : null;
    if (template && !template.exact) {
      warnings.push(`No hay plantilla de ${blockSeconds} s; se parte de ${template.file} y se ajustan los tiempos del bloque.`);
    }
    if (template && template.exact && tr !== 2) {
      warnings.push(`El TR declarado (${tr} s) difiere del de la plantilla (2 s).`);
    }

    return {
      ok: errors.length === 0,
      errors,
      warnings,
      code,
      template,
      npts,
      volsPerBlock: volsPerBlock != null && isInt(volsPerBlock) ? Math.round(volsPerBlock) : volsPerBlock,
      ndelete: isInt(ndelete) ? ndelete : 0,
      tr,
      numBlocks,
      blockSeconds,
      totalSeconds: (npts != null ? npts : 0) * tr,
      outputdir: code,
    };
  }

  function round(n) {
    return Math.round(n * 1000) / 1000;
  }

  // Genera el texto .fsf a partir del texto de la plantilla.
  //   templateText: contenido de la plantilla elegida por computeDesign().template.file
  //   design: resultado de computeDesign() (ok === true)
  //   paths (opcional, lo usa el motor local): { featFiles, outputdir }
  function buildFsf(templateText, design, paths) {
    if (!design || !design.ok) throw new Error("Diseño inválido: " + (design ? design.errors.join(" ") : ""));
    const p = paths || {};
    let t = templateText;
    t = setField(t, "fmri(tr)", formatTr(design.tr));
    t = setField(t, "fmri(npts)", String(design.npts));
    t = setField(t, "fmri(ndelete)", String(design.ndelete));
    t = setField(t, "fmri(off1)", String(design.blockSeconds));
    t = setField(t, "fmri(on1)", String(design.blockSeconds));
    t = setField(t, "fmri(phase1)", "0"); // la secuencia empieza en reposo (bloques impares = reposo)
    t = setField(t, "fmri(stop1)", "-1");
    t = setField(t, "fmri(outputdir)", quote(p.outputdir || design.outputdir));
    t = setField(t, "feat_files(1)", quote(p.featFiles || FEAT_FILES_MARKER));
    // Filtro pasa-altos: las plantillas usan 1,5 × ciclo (60 s para 20+20, 90 s para 30+30).
    // Solo se recalcula si la duración de bloque no coincide con la de la plantilla.
    if (!design.template.exact) {
      t = setField(t, "fmri(paradigm_hp)", String(1.5 * 2 * design.blockSeconds));
    }
    return t;
  }

  function quote(s) {
    const str = String(s);
    if (TCL_UNSAFE.test(str)) throw new Error(`La ruta «${str}» tiene caracteres que FEAT no acepta ($ [ ] \\ { } " o saltos de línea).`);
    return '"' + str + '"';
  }

  // Compara dos .fsf línea a línea y devuelve los campos `set` que difieren.
  function diffFields(a, b) {
    const parse = (txt) => {
      const m = new Map();
      txt.split(/\r?\n/).forEach((line) => {
        const mm = line.match(/^set (\S+) (.*)$/);
        if (mm) m.set(mm[1], mm[2]);
      });
      return m;
    };
    const ma = parse(a);
    const mb = parse(b);
    const out = [];
    new Set([...ma.keys(), ...mb.keys()]).forEach((k) => {
      if (ma.get(k) !== mb.get(k)) out.push({ field: k, a: ma.get(k), b: mb.get(k) });
    });
    return out;
  }

  function fileName(design) {
    return `${design.code}_${design.numBlocks}x${design.blockSeconds}s_${design.npts}vol.fsf`;
  }

  return {
    TEMPLATES,
    MAX_NPTS,
    TASK_CODES,
    FEAT_FILES_MARKER,
    taskCode,
    pickTemplate,
    computeDesign,
    buildFsf,
    readField,
    setField,
    diffFields,
    fileName,
  };
});
