// procesamiento.js — Página Procesamiento: habla con el motor local (engine/, FastAPI en WSL).
// El motor escucha solo en 127.0.0.1; los datos se suben a este mismo equipo y no salen de él.
(function () {
  "use strict";

  const MOTOR = (() => {
    try {
      return localStorage.getItem("fmri-motor-url") || "http://127.0.0.1:8765";
    } catch (e) {
      return "http://127.0.0.1:8765";
    }
  })();

  // Código de FEAT (guía de procesamiento, 10.1) → tarea de investigacion-tasks.json.
  const TAREAS = [
    { value: "muni:der", taskId: "muni", hand: "der", label: "Motor mano derecha (MOTOR_DER)" },
    { value: "muni:izq", taskId: "muni", hand: "izq", label: "Motor mano izquierda (MOTOR_IZQ)" },
    { value: "menv", taskId: "menv", label: "Memoria episódica no verbal (MENV)" },
    { value: "mev", taskId: "mev", label: "Memoria episódica verbal (MEV)" },
    { value: "lh", taskId: "lh", label: "Lenguaje historia (LH)" },
    { value: "lvv", taskId: "lvv", label: "Lenguaje visoverbal (LVV)" },
  ];
  const KIND_LABEL = {
    bold: "BOLD sin preprocesar",
    bold_preproc: "BOLD MNI preprocesada",
    bold_preproc_otro: "BOLD preprocesada (otro espacio)",
    anat: "Anatómica",
    confounds_tsv: "Confounds fMRIPrep",
    confounds_txt: "Confounds extraídos",
    otro: "Otra",
    error: "No se pudo leer",
  };
  const STATUS_SELLO = {
    nuevo: ["apagado", "Sin datos"],
    listo: ["info", "Listo"],
    en_cola: ["espera", "En cola"],
    procesando: ["curso", "Procesando"],
    terminado: ["ok", "Terminado"],
    error: ["error", "Error"],
    cancelado: ["pausa", "Cancelado"],
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  let motorOk = false;
  let study = null; // meta del estudio abierto
  let events = null; // EventSource
  let lesion = false;
  let standards = {}; // taskId → { numBlocks, blockSeconds } desde investigacion-tasks.json
  const templates = {};
  const viewers = [];
  let runTimer = null;

  // ------------------------------------------------------------------ API
  async function api(path, opt = {}) {
    const r = await fetch(MOTOR + path, {
      ...opt,
      headers: opt.body && !(opt.body instanceof FormData) ? { "content-type": "application/json", ...(opt.headers || {}) } : opt.headers,
    });
    const text = await r.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch (e) {
      data = { detail: text };
    }
    if (!r.ok) throw new Error((data && data.detail) || `${r.status} ${r.statusText}`);
    return data;
  }

  const fileUrl = (rel) => `${MOTOR}/studies/${study.id}/files/${rel.split("/").map(encodeURIComponent).join("/")}`;

  // ------------------------------------------------------------------ motor
  const TOOL_LABEL = {
    feat: "FSL (feat)",
    bioimg: "dcm2niix y confounds (bioimg)",
    docker: "Docker",
    fmriprep: "Imagen de fMRIPrep",
    license: "Licencia de FreeSurfer",
  };

  async function checkMotor() {
    $("motor-url").textContent = MOTOR;
    $("motor-url-off").textContent = MOTOR;
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 3000);
      const h = await fetch(MOTOR + "/health", { signal: ctrl.signal }).then((r) => r.json());
      clearTimeout(t);
      motorOk = true;
      UI.setSello($("motor-sello"), "ok", `Conectado · v${h.version}`);
      $("motor-ok").hidden = false;
      $("motor-off").hidden = true;
      const tools = h.tools || {};
      $("motor-tools").innerHTML = Object.keys(TOOL_LABEL)
        .map((k) => `<li><span class="sello" data-estado="${tools[k] ? "ok" : "error"}">${tools[k] ? "listo" : "falta"}</span> ${TOOL_LABEL[k]}</li>`)
        .join("") + `<li><span class="sello" data-estado="${(tools.templates || []).length ? "ok" : "error"}">${(tools.templates || []).length}</span> Plantillas .fsf</li>`;
      loadStudies();
    } catch (e) {
      motorOk = false;
      UI.setSello($("motor-sello"), "error", "No responde", true);
      $("motor-ok").hidden = true;
      $("motor-off").hidden = false;
    }
    setEnabled();
  }

  function setEnabled() {
    const busy = study && ["procesando", "en_cola"].includes(study.status);
    $("dropzone").setAttribute("aria-disabled", String(!motorOk || busy));
    ["btn-carpeta", "btn-archivos", "btn-ruta"].forEach((id) => ($(id).disabled = !motorOk || busy));
    validateRun();
  }

  // ------------------------------------------------------------------ lista de estudios
  async function loadStudies() {
    if (!motorOk) return;
    try {
      const { studies } = await api("/studies");
      const ul = $("lista-estudios");
      if (!studies.length) {
        ul.innerHTML = `<li class="hint">Todavía no hay estudios en este equipo.</li>`;
        return;
      }
      ul.innerHTML = studies
        .map((s) => {
          const [estado, texto] = STATUS_SELLO[s.status] || ["apagado", s.status];
          const current = study && study.id === s.id;
          return `<li class="${current ? "actual" : ""}">
            <button type="button" class="estudio-btn" data-id="${esc(s.id)}" ${current ? 'aria-current="true"' : ""}>
              <span class="estudio-nombre">${esc(s.label)}</span>
              <span class="estudio-meta"><span class="sello" data-estado="${estado}">${texto}</span> ${esc(s.created.replace("T", " ").slice(0, 16))}</span>
            </button>
            <button type="button" class="btn-mini danger" data-borrar="${esc(s.id)}" data-label="${esc(s.label)}" aria-label="Borrar ${esc(s.label)}">
              ${UI.icon("trash")}</button>
          </li>`;
        })
        .join("");
    } catch (e) {
      /* el aviso del motor ya lo explica */
    }
  }

  $("lista-estudios").addEventListener("click", (e) => {
    const open = e.target.closest("[data-id]");
    const del = e.target.closest("[data-borrar]");
    if (open) openStudy(open.dataset.id);
    if (del) askDelete(del.dataset.borrar, del.dataset.label);
  });
  $("btn-refrescar").addEventListener("click", loadStudies);
  $("btn-nuevo").addEventListener("click", () => resetStudy());

  // ------------------------------------------------------------------ borrar
  let pendingDelete = null;
  function askDelete(id, label) {
    pendingDelete = id;
    $("dlg-borrar-texto").textContent = `Se borra «${label}» con todo lo que el motor guardó: datos subidos, conversiones, fMRIPrep, FEAT y registros.`;
    $("dlg-borrar").showModal();
  }
  $("dlg-borrar-no").addEventListener("click", () => $("dlg-borrar").close());
  $("dlg-borrar-si").addEventListener("click", async () => {
    const id = pendingDelete;
    $("dlg-borrar").close();
    try {
      await api(`/studies/${id}`, { method: "DELETE" });
      UI.toast("Estudio borrado.");
      if (study && study.id === id) resetStudy();
      loadStudies();
    } catch (e) {
      UI.toast(`No se pudo borrar: ${e.message}`);
    }
  });

  // ------------------------------------------------------------------ estudio
  function resetStudy() {
    if (events) events.close();
    events = null;
    study = null;
    clearInterval(runTimer);
    viewers.splice(0).forEach((v) => {
      try {
        v.gl && v.gl.getExtension("WEBGL_lose_context") && v.gl.getExtension("WEBGL_lose_context").loseContext();
      } catch (e) { /* nada */ }
    });
    $("estudio-id").textContent = "";
    $("estudio-etiqueta").value = "";
    $("fuentes").innerHTML = "";
    $("registro").textContent = "";
    ["sec-series", "sec-procesar", "sec-progreso", "sec-resultados"].forEach((id) => ($(id).hidden = true));
    $("resultados").innerHTML = "";
    setEnabled();
    loadStudies();
  }

  async function ensureStudy() {
    if (study) return study;
    study = await api("/studies", { method: "POST", body: JSON.stringify({ label: $("estudio-etiqueta").value }) });
    $("estudio-id").textContent = study.id;
    listen();
    return study;
  }

  async function openStudy(id) {
    resetStudy();
    study = await api(`/studies/${id}`);
    $("estudio-etiqueta").value = study.label === study.id ? "" : study.label;
    $("estudio-id").textContent = study.id;
    listen();
    renderAll();
  }

  async function refresh() {
    if (!study) return;
    study = await api(`/studies/${study.id}`);
    renderAll();
  }

  function renderAll() {
    renderSources();
    renderSeries();
    renderProgress();
    renderResults();
    setEnabled();
    loadStudies();
  }

  function renderSources() {
    const src = (study.sources || []).map((s) => `<li>${UI.icon("folder")}<code>${esc(s)}</code> <span class="hint">(se lee en su lugar)</span></li>`);
    $("fuentes").innerHTML = src.join("");
  }

  // ------------------------------------------------------------------ eventos en vivo (SSE)
  function listen() {
    if (events) events.close();
    events = new EventSource(`${MOTOR}/studies/${study.id}/events`);
    let pending = null;
    const soon = () => {
      clearTimeout(pending);
      pending = setTimeout(() => refresh().catch(() => {}), 250);
    };
    events.onmessage = (m) => {
      const ev = JSON.parse(m.data);
      if (ev.kind === "log") appendLog(ev.lines);
      else if (ev.kind === "cmd") appendLog([`$ ${ev.cmd}`]);
      else soon();
    };
  }

  const MAX_LOG = 600;
  function appendLog(lines) {
    const pre = $("registro");
    const atEnd = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 8;
    const all = (pre.textContent ? pre.textContent.split("\n") : []).concat(lines);
    pre.textContent = all.slice(-MAX_LOG).join("\n");
    if (atEnd) pre.scrollTop = pre.scrollHeight;
  }

  // ------------------------------------------------------------------ subir datos
  async function filesFromDrop(dt) {
    const out = [];
    const items = [...(dt.items || [])].map((i) => (i.webkitGetAsEntry ? i.webkitGetAsEntry() : null)).filter(Boolean);
    if (!items.length) return [...dt.files].map((f) => ({ file: f, path: f.name }));
    async function walk(entry, prefix) {
      if (entry.isFile) {
        const file = await new Promise((res, rej) => entry.file(res, rej));
        out.push({ file, path: prefix + entry.name });
      } else if (entry.isDirectory) {
        const reader = entry.createReader();
        for (;;) {
          const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
          if (!batch.length) break;
          for (const e of batch) await walk(e, prefix + entry.name + "/");
        }
      }
    }
    for (const it of items) await walk(it, "");
    return out;
  }

  function xhrUpload(fd, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("POST", `${MOTOR}/studies/${study.id}/files`);
      x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded);
      x.onload = () => (x.status < 300 ? resolve() : reject(new Error(x.responseText || x.status)));
      x.onerror = () => reject(new Error("se perdió la conexión con el motor"));
      x.send(fd);
    });
  }

  async function upload(entries) {
    entries = entries.filter((e) => !/(^|\/)(\.DS_Store|Thumbs\.db|desktop\.ini)$/i.test(e.path));
    if (!entries.length) return;
    await ensureStudy();
    const total = entries.reduce((s, e) => s + e.file.size, 0);
    let sent = 0;
    $("subida").hidden = false;
    const show = (extra) => {
      $("subida-barra").style.width = `${total ? Math.round((sent + extra) / total * 100) : 100}%`;
      $("subida-texto").textContent = `Copiando al motor: ${mb(sent + extra)} de ${mb(total)} · ${entries.length} archivos`;
    };
    // Lotes de hasta 200 archivos o 256 MB
    let batch = [];
    let size = 0;
    const flush = async () => {
      if (!batch.length) return;
      const fd = new FormData();
      batch.forEach((e) => {
        fd.append("files", e.file, e.file.name);
        fd.append("paths", e.path);
      });
      await xhrUpload(fd, show);
      sent += size;
      batch = [];
      size = 0;
      show(0);
    };
    try {
      for (const e of entries) {
        batch.push(e);
        size += e.file.size;
        if (batch.length >= 200 || size >= 256 * 1024 * 1024) await flush();
      }
      await flush();
      $("subida-texto").textContent = `Copiados ${entries.length} archivos (${mb(total)}). Detectando series…`;
      await scan();
    } catch (err) {
      $("subida-texto").textContent = `No se pudo copiar: ${err.message}`;
    }
  }

  function mb(bytes) {
    return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(0.1, bytes / 1e6).toFixed(1)} MB`;
  }

  async function scan() {
    await api(`/studies/${study.id}/scan`, { method: "POST" });
    $("sec-progreso").hidden = false;
    refresh();
  }

  const dz = $("dropzone");
  ["dragenter", "dragover"].forEach((t) =>
    dz.addEventListener(t, (e) => {
      e.preventDefault();
      if (dz.getAttribute("aria-disabled") !== "true") dz.classList.add("sobre");
    })
  );
  ["dragleave", "drop"].forEach((t) => dz.addEventListener(t, () => dz.classList.remove("sobre")));
  dz.addEventListener("drop", async (e) => {
    e.preventDefault();
    if (dz.getAttribute("aria-disabled") === "true") return;
    upload(await filesFromDrop(e.dataTransfer));
  });
  dz.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target === dz) {
      e.preventDefault();
      $("input-carpeta").click();
    }
  });
  $("btn-carpeta").addEventListener("click", () => $("input-carpeta").click());
  $("btn-archivos").addEventListener("click", () => $("input-archivos").click());
  ["input-carpeta", "input-archivos"].forEach((id) =>
    $(id).addEventListener("change", (e) => {
      const files = [...e.target.files].map((f) => ({ file: f, path: f.webkitRelativePath || f.name }));
      e.target.value = "";
      upload(files);
    })
  );
  $("btn-ruta").addEventListener("click", async () => {
    const path = $("ruta-local").value.trim();
    if (!path) return;
    try {
      await ensureStudy();
      await api(`/studies/${study.id}/sources`, { method: "POST", body: JSON.stringify({ path }) });
      $("ruta-local").value = "";
      await scan();
    } catch (err) {
      UI.toast(err.message);
    }
  });

  // ------------------------------------------------------------------ series
  function defaultDesign(s, taskId) {
    if (s.design) return s.design;
    return standards[taskId] || { numBlocks: 10, blockSeconds: 20 };
  }

  function renderSeries() {
    const series = study.series || [];
    if (!series.length) {
      $("sec-series").hidden = true;
      $("sec-procesar").hidden = true;
      return;
    }
    $("sec-series").hidden = false;
    $("sec-procesar").hidden = false;
    const bolds = series.filter((s) => s.kind && s.kind.startsWith("bold"));
    const anats = series.filter((s) => s.kind === "anat");
    const others = series.length - bolds.length - anats.length;
    $("series-resumen").textContent = `${bolds.length} BOLD · ${anats.length} anatómica(s)`;
    $("series-otras").textContent = others ? `${others} archivo(s) más (confounds, series cortas u otras) no se muestran como tareas.` : "";
    const tbody = $("series-body");
    const prev = readRows();
    tbody.innerHTML = bolds
      .map((s) => {
        const p = prev[s.id];
        const guess = s.task ? (s.task === "muni" ? `muni:${s.hand || "der"}` : s.task) : "";
        const tval = p ? p.tarea : guess;
        const t = TAREAS.find((x) => x.value === tval);
        const d = p ? p : defaultDesign(s, t ? t.taskId : null);
        const include = p ? p.include : s.kind !== "bold_preproc_otro" && !!t;
        const conf = s.confounds ? s.confounds.split("/").pop() : null;
        return `<tr data-id="${s.id}">
          <td><input type="checkbox" class="inc" aria-label="Procesar ${esc(s.name)}" ${include ? "checked" : ""}></td>
          <td class="serie-nombre" title="${esc(s.path)}">${esc(s.description || s.name)}<small>${esc(s.name)}</small></td>
          <td>${KIND_LABEL[s.kind] || s.kind}</td>
          <td class="num">${s.nvols}</td>
          <td class="num">${s.tr ? s.tr + " s" : "—"}</td>
          <td><select class="tarea" aria-label="Tarea de ${esc(s.name)}">
            <option value="">Elegir…</option>
            ${TAREAS.map((x) => `<option value="${x.value}" ${x.value === tval ? "selected" : ""}>${x.label}</option>`).join("")}
          </select></td>
          <td class="diseno"><input type="number" class="nb" min="2" step="2" value="${d.numBlocks}" aria-label="Bloques"> ×
            <input type="number" class="bs" min="1" step="0.5" value="${d.blockSeconds}" aria-label="Segundos por bloque"> s
            <span class="fila-msg"></span></td>
          <td>${conf ? `<span title="${esc(s.confounds)}">${esc(conf)}</span>` : s.kind === "bold" ? '<span class="hint">no aplica</span>' : '<span class="field-error">falta</span>'}</td>
        </tr>`;
      })
      .join("") || `<tr><td colspan="8" class="hint">No se encontró ninguna BOLD (4D con al menos 10 volúmenes).</td></tr>`;
    const prevAnat = $("anat-select").value;
    $("anat-select").innerHTML = anats.map((a) => `<option value="${a.id}">${esc(a.description || a.name)}</option>`).join("") || '<option value="">No se encontró anatómica</option>';
    if (anats.some((a) => a.id === prevAnat)) $("anat-select").value = prevAnat;
    validateRun();
  }

  function readRows() {
    const out = {};
    document.querySelectorAll("#series-body tr[data-id]").forEach((tr) => {
      out[tr.dataset.id] = {
        include: tr.querySelector(".inc").checked,
        tarea: tr.querySelector(".tarea").value,
        numBlocks: Number(tr.querySelector(".nb").value),
        blockSeconds: Number(tr.querySelector(".bs").value),
      };
    });
    return out;
  }

  $("series-body").addEventListener("change", (e) => {
    const tr = e.target.closest("tr");
    if (e.target.classList.contains("tarea") && tr) {
      const t = TAREAS.find((x) => x.value === e.target.value);
      const s = study.series.find((x) => x.id === tr.dataset.id);
      if (t && s) {
        const d = defaultDesign(s, t.taskId);
        tr.querySelector(".nb").value = d.numBlocks;
        tr.querySelector(".bs").value = d.blockSeconds;
        tr.querySelector(".inc").checked = true;
      }
    }
    validateRun();
  });
  $("series-body").addEventListener("input", validateRun);
  document.querySelectorAll('input[name="modo"]').forEach((r) => r.addEventListener("change", validateRun));

  const lesionBtns = document.querySelectorAll("[data-lesion]");
  lesionBtns.forEach((b) =>
    b.addEventListener("click", () => {
      lesion = b.dataset.lesion === "si";
      UI.setPressed(lesionBtns, b);
      $("aviso-lesion").hidden = !lesion;
      validateRun();
    })
  );

  const mode = () => document.querySelector('input[name="modo"]:checked').value;

  // Arma las tareas a procesar y explica lo que falta. Devuelve { tasks, errors }.
  function buildTasks() {
    const errors = [];
    const tasks = [];
    if (!study) return { tasks, errors: ["Agrega los datos del estudio."] };
    const m = mode();
    const rows = readRows();
    const codes = new Set();
    for (const s of (study.series || []).filter((x) => x.kind && x.kind.startsWith("bold"))) {
      const r = rows[s.id];
      const tr = document.querySelector(`#series-body tr[data-id="${s.id}"]`);
      const msg = tr && tr.querySelector(".fila-msg");
      if (msg) msg.textContent = "";
      if (!r || !r.include) continue;
      const t = TAREAS.find((x) => x.value === r.tarea);
      const fail = (text) => {
        errors.push(`${s.description || s.name}: ${text}`);
        if (msg) msg.textContent = text;
      };
      if (!t) { fail("elige la tarea"); continue; }
      const d = FsfGen.computeDesign({ taskId: t.taskId, hand: t.hand, numBlocks: r.numBlocks, blockSeconds: r.blockSeconds, tr: s.tr || 2 });
      if (!d.ok) { fail(d.errors[0]); continue; }
      if (d.npts !== s.nvols) { fail(`el diseño da ${d.npts} volúmenes y la serie tiene ${s.nvols}`); continue; }
      if (codes.has(d.code)) { fail(`${d.code} está dos veces`); continue; }
      if (m === "rapido" && s.kind === "bold_preproc_otro") { fail("usa la BOLD en espacio MNI152NLin6Asym_res-2"); continue; }
      if (m === "rapido" && s.kind === "bold_preproc" && !s.confounds) { fail("faltan los confounds de esta BOLD"); continue; }
      if (m === "completo" && s.kind !== "bold") { fail("el modo completo necesita la BOLD sin preprocesar"); continue; }
      codes.add(d.code);
      tasks.push({ series: s.id, code: d.code, taskId: t.taskId, design: d, confounds: m === "rapido" ? s.confounds || null : null });
    }
    if (!tasks.length && !errors.length) errors.push("Marca al menos una BOLD y elige su tarea.");
    if (m === "completo") {
      if (lesion) errors.push("Con lesión el modo completo no aplica (ver aviso).");
      if (!$("anat-select").value) errors.push("El modo completo necesita una anatómica T1.");
    }
    return { tasks, errors };
  }

  function validateRun() {
    $("anat-field").hidden = mode() !== "completo";
    const busy = study && ["procesando", "en_cola"].includes(study.status);
    const { tasks, errors } = buildTasks();
    $("procesar-error").textContent = study && (study.series || []).length ? errors.join(" ") : "";
    $("btn-procesar").disabled = !motorOk || busy || !tasks.length || errors.length > 0;
    $("btn-cancelar").hidden = !busy;
    return { tasks, errors };
  }

  async function templateText(file) {
    if (!templates[file]) {
      const r = await fetch(`data/fsf/${file}`, { cache: "no-cache" });
      if (!r.ok) throw new Error(`No se pudo leer data/fsf/${file}`);
      templates[file] = await r.text();
    }
    return templates[file];
  }

  $("btn-procesar").addEventListener("click", async () => {
    const { tasks, errors } = validateRun();
    if (errors.length || !tasks.length) return;
    try {
      const payload = {
        mode: mode(),
        lesion,
        anat: mode() === "completo" ? $("anat-select").value : null,
        tasks: await Promise.all(tasks.map(async (t) => ({
          series: t.series,
          code: t.code,
          taskId: t.taskId,
          confounds: t.confounds,
          fsf: FsfGen.buildFsf(await templateText(t.design.template.file), t.design),
        }))),
      };
      $("registro").textContent = "";
      await api(`/studies/${study.id}/run`, { method: "POST", body: JSON.stringify(payload) });
      $("sec-progreso").hidden = false;
      $("sec-progreso").scrollIntoView({ behavior: "smooth", block: "start" });
      refresh();
    } catch (err) {
      $("procesar-error").textContent = err.message;
    }
  });

  $("btn-cancelar").addEventListener("click", async () => {
    try {
      const r = await api(`/studies/${study.id}/cancel`, { method: "POST" });
      UI.toast(r.cancelled ? "Cancelando…" : "Este estudio ya no está en proceso.");
      refresh();
    } catch (err) {
      UI.toast(err.message);
    }
  });

  // ------------------------------------------------------------------ progreso
  function fmtSecs(s) {
    if (s == null) return "";
    s = Math.round(s);
    if (s < 60) return `${s} s`;
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const ss = s % 60;
    return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min ${String(ss).padStart(2, "0")} s`;
  }

  function renderProgress() {
    const stages = study.stages || [];
    const [estado, texto] = STATUS_SELLO[study.status] || ["apagado", study.status];
    UI.setSello($("estado-sello"), estado, texto, study.status === "procesando");
    if (!stages.length && !["procesando", "en_cola"].includes(study.status)) {
      $("sec-progreso").hidden = !study.error;
    } else {
      $("sec-progreso").hidden = false;
    }
    const ol = $("pasos");
    ol.innerHTML = stages
      .map((s) => `<li class="paso" data-estado="${s.status}" data-inicio="${s.status === "corriendo" ? esc(s.started) : ""}">
          <span class="paso-marca" aria-hidden="true"></span>
          <span>${esc(s.label)}${s.error ? `<br><span class="field-error">${esc(s.error)}</span>` : ""}</span>
          <span class="paso-tiempo">${s.status === "corriendo" ? "…" : fmtSecs(s.seconds)}</span>
        </li>`)
      .join("") + (study.error && !stages.some((s) => s.error) ? `<li class="paso" data-estado="error"><span class="paso-marca"></span><span class="field-error">${esc(study.error)}</span><span></span></li>` : "");
    const run = study.run;
    $("tiempo-total").textContent = run && run.seconds != null ? `Tiempo total del procesamiento: ${fmtSecs(run.seconds)}.` : "";
    clearInterval(runTimer);
    if (stages.some((s) => s.status === "corriendo")) {
      runTimer = setInterval(() => {
        document.querySelectorAll('.paso[data-estado="corriendo"]').forEach((li) => {
          const t0 = Date.parse(li.dataset.inicio);
          if (t0) li.querySelector(".paso-tiempo").textContent = fmtSecs((Date.now() - t0) / 1000);
        });
      }, 1000);
    }
  }

  // ------------------------------------------------------------------ resultados
  function motionChart(qc) {
    const w = 640;
    const h = 150;
    const pad = 28;
    const abs = qc.abs || [];
    const rel = qc.rel || [];
    if (!abs.length) return `<p class="hint">FEAT no dejó la estimación de movimiento (mc/).</p>`;
    const ymax = Math.max(qc.cutoff_mm * 1.2, ...abs, ...rel);
    const x = (i, n) => pad + (i / Math.max(1, n - 1)) * (w - pad - 8);
    const y = (v) => h - pad + 4 - (v / ymax) * (h - pad - 8);
    const line = (arr) => arr.map((v, i) => `${x(i, arr.length).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    const yc = y(qc.cutoff_mm).toFixed(1);
    return `<svg class="grafico-mov" viewBox="0 0 ${w} ${h}" role="img"
        aria-label="Desplazamiento por volumen: máximo absoluto ${qc.max_abs} mm, corte ${qc.cutoff_mm} mm">
      <line x1="${pad}" y1="${h - pad + 4}" x2="${w - 8}" y2="${h - pad + 4}" class="eje"/>
      <line x1="${pad}" y1="${yc}" x2="${w - 8}" y2="${yc}" class="corte"/>
      <text x="${w - 10}" y="${Number(yc) - 5}" text-anchor="end" class="corte-txt">corte ${qc.cutoff_mm} mm</text>
      <polyline points="${line(abs)}" class="serie-abs"/>
      <polyline points="${line(rel)}" class="serie-rel"/>
      <text x="${pad - 6}" y="${y(0) + 4}" text-anchor="end">0</text>
      <text x="${pad - 6}" y="${y(ymax) + 10}" text-anchor="end">${ymax.toFixed(1)}</text>
      <text x="${pad}" y="${h - 6}">vol 1</text>
      <text x="${w - 8}" y="${h - 6}" text-anchor="end">vol ${abs.length}</text>
    </svg>
    <p class="leyenda"><span class="ley-abs"></span> absoluto (mm) <span class="ley-rel"></span> relativo al volumen anterior (mm)</p>`;
  }

  function renderResults() {
    const res = study.results || [];
    $("sec-resultados").hidden = !res.length;
    const host = $("resultados");
    const have = new Set([...host.querySelectorAll("[data-feat]")].map((el) => el.dataset.feat));
    if (res.length === have.size && res.every((r) => have.has(r.feat_dir))) return; // ya dibujados
    viewers.splice(0);
    host.innerHTML = res.map((r, i) => {
      const qc = r.qc || {};
      const pass = qc.pass;
      const z = r.zstat || {};
      const fp = qc.fmriprep;
      return `<article class="resultado" data-code="${esc(r.code)}" data-feat="${esc(r.feat_dir)}">
        <header class="resultado-head">
          <h3>${esc(r.code)}</h3>
          <span class="sello${pass ? "" : " lleno"}" data-estado="${pass ? "ok" : "error"}">
            ${pass ? "movimiento dentro del corte" : "movimiento sobre el corte"}</span>
          <span class="hint">${esc(r.series)} · ${esc(r.space)}${r.confounds ? " · con confounds" : " · sin confounds"}</span>
        </header>
        <dl class="fsf-resumen">
          <div><dt>Desplaz. máx.</dt><dd>${qc.max_abs != null ? qc.max_abs.toFixed(2) + " mm" : "—"}</dd></div>
          <div><dt>Relativo medio</dt><dd>${qc.mean_rel != null ? qc.mean_rel.toFixed(2) + " mm" : "—"}</dd></div>
          ${fp ? `<div><dt>FD fMRIPrep</dt><dd>${fp.fd_mean} / ${fp.fd_max} mm</dd></div>` : ""}
          <div><dt>z máx.</dt><dd>${z.z_max != null ? z.z_max.toFixed(1) : "—"}</dd></div>
          <div><dt>Voxeles z > 2.3</dt><dd>${z.voxels != null ? z.voxels : "—"}</dd></div>
        </dl>
        ${motionChart(qc)}
        ${z.voxels === 0 ? `<div class="aviso" data-tipo="espera">${UI.icon("info")}<span>Sin activación significativa tras el umbral de FEAT. Revisa en el reporte que la señal siga el diseño de bloques y que la tarea y el diseño sean los correctos.</span></div>` : ""}
        <div class="visor">
          <canvas id="visor-${i}" aria-label="Mapa z de ${esc(r.code)} sobre ${r.background === "mni" ? "MNI152 2 mm" : "la imagen funcional"}"></canvas>
          <p class="hint visor-estado" id="visor-estado-${i}">Cargando visor…</p>
        </div>
        <div class="fila-acciones">
          <a class="btn-secondary" href="${fileUrl(r.report)}" target="_blank" rel="noopener">${UI.icon("external")} Reporte de FEAT</a>
          <a class="btn-ghost" href="${fileUrl(r.thresh_zstat)}" download>${UI.icon("download")} thresh_zstat1.nii.gz</a>
        </div>
      </article>`;
    }).join("") + `<div class="fila-acciones borrar-fila">
        <button type="button" class="btn-danger" id="btn-borrar-actual">${UI.icon("trash")} Borrar estudio</button>
        <span class="hint">Borra del equipo todo lo que el motor guardó de este estudio.</span>
      </div>`;
    $("btn-borrar-actual").addEventListener("click", () => askDelete(study.id, study.label));
    res.forEach((r, i) => showViewer(r, i));
  }

  async function showViewer(r, i) {
    const status = $(`visor-estado-${i}`);
    const wait = async () => {
      for (let n = 0; n < 50 && !window.niivue; n++) await new Promise((res) => setTimeout(res, 100));
    };
    await wait();
    if (!window.niivue) {
      status.textContent = "No se pudo cargar el visor (vendor/niivue).";
      return;
    }
    try {
      const nv = new niivue.Niivue({ backColor: [0.03, 0.07, 0.06, 1], show3Dcrosshair: false, isColorbar: true, crosshairColor: [0.42, 0.79, 0.75, 1] });
      await nv.attachTo(`visor-${i}`);
      const bg = r.background === "mni" ? { url: `${MOTOR}/recursos/mni`, name: "MNI152_T1_2mm_brain.nii.gz" } : { url: fileUrl(r.background), name: "example_func.nii.gz" };
      const zmax = r.zstat && r.zstat.z_max > 2.3 ? r.zstat.z_max : 6;
      await nv.loadVolumes([
        { ...bg, colormap: "gray" },
        { url: fileUrl(r.thresh_zstat), name: "thresh_zstat1.nii.gz", colormap: "warm", cal_min: 2.3, cal_max: zmax, opacity: 0.9 },
      ]);
      nv.setSliceType(nv.sliceTypeMultiplanar);
      viewers.push(nv);
      status.textContent = `Fondo: ${r.background === "mni" ? "MNI152 2 mm de FSL" : "example_func de FEAT"} · mapa z umbralizado (2,3 a ${zmax.toLocaleString("es-CO", { maximumFractionDigits: 1 })}). Clic para mover el cursor.`;
    } catch (err) {
      status.textContent = `No se pudo mostrar el visor: ${err.message}`;
    }
  }

  // ------------------------------------------------------------------ inicio
  fetch("data/investigacion-tasks.json")
    .then((r) => r.json())
    .then((d) => {
      d.tasks.forEach((t) => (standards[t.id] = { numBlocks: t.standardNumBlocks, blockSeconds: t.duracionEstandarBloque }));
    })
    .catch(() => {});

  $("motor-retry").addEventListener("click", checkMotor);
  checkMotor();
  // Sin motor se reintenta cada 8 s; con motor se confirma cada 20 s que siga vivo.
  let lastCheck = 0;
  setInterval(() => {
    const now = Date.now();
    if (!motorOk || now - lastCheck > 20000) {
      lastCheck = now;
      checkMotor();
    }
  }, 8000);
})();
