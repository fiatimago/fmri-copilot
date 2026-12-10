// procesamiento.js — Página Procesamiento: habla con el motor (engine/).
// Motor local (127.0.0.1, los datos se quedan en este equipo) o el del servidor que sirvió esta página (js/nav.js).
//
// Recorrido: 1 Estudio (carpeta vigilada o arrastrar) → 2 Series (cada una se procesa sola al llegar)
// → 3 Resultados (visor, movimiento, seguimiento de la tarea, indicadores) → 4 Procesamiento completo.
(function () {
  "use strict";

  const SERVIDOR = document.documentElement.dataset.motor === "servidor";
  const MOTOR = (() => {
    const propio = SERVIDOR ? location.origin : "http://127.0.0.1:8765";
    try {
      return localStorage.getItem("fmri-motor-url") || propio;
    } catch (e) {
      return propio;
    }
  })();

  // Estado de la serie → [sello, texto]
  const ESTADO = {
    llegando: ["espera", "Llegando"],
    en_cola: ["espera", "En cola"],
    convirtiendo: ["curso", "Convirtiendo"],
    feat: ["curso", "FEAT"],
    alineando: ["curso", "Alineando"],
    preparando: ["curso", "Preparando T1"],
    lista: ["ok", "Lista"],
    pendiente: ["espera", "Falta un dato"],
    error: ["error", "Error"],
    cancelada: ["pausa", "Detenida"],
    omitida: ["apagado", "No se usa"],
  };
  const VEREDICTO = { sirve: ["ok", "Sirve"], revisar: ["espera", "Revisar"], repetir: ["error", "Repetir"] };
  const ESPACIOS = [["mni", "Atlas MNI"], ["t1", "Anatómica"], ["bold", "BOLD"]];
  const STUDY_SELLO = {
    nuevo: ["apagado", "Sin procesar"],
    en_cola: ["espera", "En cola"],
    procesando: ["curso", "Procesando"],
    terminado: ["ok", "Terminado"],
    error: ["error", "Error"],
    cancelado: ["pausa", "Detenido"],
  };
  const RUNNING = ["llegando", "en_cola", "convirtiendo", "feat", "alineando", "preparando"];

  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  // Coma decimal fija: toLocaleString depende de los datos de idioma del navegador.
  const num = (v, d = 2) => (v == null || Number.isNaN(Number(v)) ? "—" : Number(v).toFixed(d).replace("-", "−").replace(".", ","));

  let motorOk = false;
  let study = null;
  let events = null;
  let lesion = false;
  let clockSkew = 0; // segundos: reloj del motor − reloj del navegador

  let salud = {};       // última respuesta de /health (modo servidor: full, disk, max_upload_mb)

  // ------------------------------------------------------------------ API
  function pedirSesion() {
    location.href = `/login.html?volver=${encodeURIComponent(location.pathname)}`;
  }

  async function api(path, opt = {}) {
    const r = await fetch(MOTOR + path, {
      ...opt,
      headers: opt.body ? { "content-type": "application/json", ...(opt.headers || {}) } : opt.headers,
    });
    if (SERVIDOR && r.status === 401) pedirSesion();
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
  // Requisitos del motor: qué hace cada uno, si es imprescindible y cómo revisarlo o arreglarlo en Ubuntu.
  const REQUISITOS_LOCAL = [
    { key: "feat", label: "FSL (feat)", para: "en caliente", fix: "echo $FSLDIR && which feat",
      ayuda: "FSL no está en el PATH del motor. Revisa que ~/.profile cargue FSL (guía de instalación, paso 7)." },
    { key: "bioimg", label: "dcm2niix y confounds (bioimg)", para: "en caliente", fix: "conda activate bioimg && which dcm2niix",
      ayuda: "Falta el entorno conda bioimg o dcm2niix (guía de instalación, paso 8)." },
    { key: "mni", label: "Plantillas MNI152", para: "en caliente", fix: "ls $FSLDIR/data/standard/MNI152_T1_*",
      ayuda: "Faltan MNI152_T1_1mm/2mm_brain y la máscara en $FSLDIR/data/standard: sin ellas no se alinea al MNI." },
    { key: "atlas", label: "Atlas de FSL", para: "opcional", fix: "ls $FSLDIR/data/atlases",
      ayuda: "Faltan los atlas de etiquetas: se procesa igual, pero sin el nombre de las áreas bajo el cursor ni en el informe." },
    { key: "docker", label: "Docker", para: "completo", fix: "sudo service docker start && docker info",
      ayuda: "Docker no responde: solo hace falta para el procesamiento completo con fMRIPrep (guía, paso 5)." },
    { key: "fmriprep", label: "Imagen de fMRIPrep", para: "completo", fix: (t) => `docker pull ${t.fmriprep_image || "nipreps/fmriprep:latest"}`,
      ayuda: "Falta la imagen de fMRIPrep en Docker (guía, paso 6)." },
    { key: "license", label: "Licencia de FreeSurfer", para: "completo", fix: (t) => `ls -l ${t.license_path || "~/license.txt"}`,
      ayuda: "fMRIPrep necesita license.txt de FreeSurfer en esa ruta (guía, paso 10)." },
  ];
  const DCM2NIIX = { key: "dcm2niix", label: "dcm2niix", para: "en caliente", fix: "./server.sh logs",
    ayuda: "El servidor no encuentra dcm2niix en el entorno bioimg (guía Instalación en el servidor)." };
  // En el servidor solo está el modo rápido: sin fMRIPrep, Docker, licencia ni confounds.
  const REQUISITOS = !SERVIDOR ? REQUISITOS_LOCAL
    : [...REQUISITOS_LOCAL.filter((r) => ["feat", "mni", "atlas"].includes(r.key))
        .map((r) => (r.key === "feat" ? { ...r, fix: "./server.sh logs",
          ayuda: "El servidor no encuentra FSL: revisa FMRI_FSLDIR en engine/.env." } : r)), DCM2NIIX];
  let tools = {};

  function renderRequisitos() {
    const ok = (r) => !!tools[r.key];
    const row = (r) => {
      const estado = ok(r) ? "ok" : r.para === "en caliente" ? "error" : "espera";
      const sello = `<span class="sello" data-estado="${estado}">${ok(r) ? "listo" : "falta"}</span>`;
      if (ok(r)) return `<li><div class="req-fila">${sello}<span>${r.label}</span></div></li>`;
      const cmd = typeof r.fix === "function" ? r.fix(tools) : r.fix;
      return `<li><details class="req-falta"><summary class="req-fila">${sello}<span>${r.label} <span class="hint">· ${r.para}</span></span></summary>
        <p class="hint">${esc(r.ayuda)}</p>
        <div class="req-cmd"><code>${esc(cmd)}</code>
          <button type="button" class="btn-mini" data-copiar="${esc(cmd)}" aria-label="Copiar el comando" title="Copiar">${UI.icon("script")}</button></div>
      </details></li>`;
    };
    const n = (tools.templates || []).length;
    $("motor-tools").innerHTML = REQUISITOS.map(row).join("") +
      `<li><div class="req-fila"><span class="sello" data-estado="${n ? "ok" : "error"}">${n}</span><span>Plantillas .fsf</span></div></li>`;
  }

  $("motor-tools").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-copiar]");
    if (!b) return;
    try {
      await navigator.clipboard.writeText(b.dataset.copiar);
      UI.toast("Comando copiado: pégalo en la terminal de Ubuntu.");
    } catch {
      UI.toast("No se pudo copiar: selecciona el comando a mano.");
    }
  });

  async function checkMotor() {
    $("motor-url").textContent = MOTOR;
    $("motor-url-off").textContent = MOTOR;
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 3000);
      const r = await fetch(MOTOR + "/health", { signal: ctrl.signal });
      if (SERVIDOR && r.status === 401) return pedirSesion();
      const h = await r.json();
      clearTimeout(t);
      const was = motorOk;
      motorOk = true;
      UI.setSello($("motor-sello"), "ok", `Conectado · v${h.version}`);
      $("motor-ok").hidden = false;
      $("motor-off").hidden = true;
      tools = h.tools || {};
      salud = h;
      renderDisco();
      renderRequisitos();
      if (!was) {
        loadStudies();
        if (study) refresh().catch(() => {});
      }
    } catch (e) {
      motorOk = false;
      UI.setSello($("motor-sello"), "error", "No responde", true);
      $("motor-ok").hidden = true;
      $("motor-off").hidden = false;
    }
    setEnabled();
  }

  function renderDisco() {
    const d = salud.disk;
    if (!d) return;
    $("motor-disco").textContent = `${num(d.free_gb, 1)} GB libres.`;
    $("aviso-disco").hidden = !d.low;
    $("aviso-disco-texto").textContent = `Queda poco espacio en el servidor (${num(d.free_gb, 1)} GB libres; mínimo ${num(d.min_gb, 0)} GB). Borra estudios terminados antes de subir otro.`;
  }

  function setEnabled() {
    renderPasos();
    $("dropzone").setAttribute("aria-disabled", String(!motorOk));
    ["btn-carpeta", "btn-archivos", "btn-ruta"].forEach((id) => ($(id).disabled = !motorOk));
    renderFullControls();
  }

  // ------------------------------------------------------------------ pasos: qué falta
  // Franja con el avance del estudio en caliente; el primer paso sin terminar dice qué falta y qué hacer.
  const EN_CURSO = ["llegando", "convirtiendo", "en_cola", "feat", "alineando", "preparando"];

  function pasos() {
    const series = (study && study.series) || [];
    const bolds = series.filter((s) => s.kind === "bold" && s.status !== "omitida");
    const anat = series.filter((s) => s.kind === "anat" && s.status !== "omitida");
    const t1 = (study && study.t1) || {};
    const conPlantilla = bolds.filter((s) => s.design && !s.design.error);
    const conResultado = bolds.filter((s) => s.result);
    const alineadas = conResultado.filter((s) => (s.result.views || {}).mni);
    const faltan = REQUISITOS.filter((r) => r.para === "en caliente" && !tools[r.key]).map((r) => r.label);
    const errores = (list) => list.filter((s) => ["error", "cancelada"].includes(s.status));
    return [
      { titulo: "Motor",
        estado: !motorOk ? "error" : faltan.length ? "error" : "ok",
        falta: !motorOk ? SERVIDOR ? "El servidor no responde. Pulsa Reintentar."
          : "Inicia el motor local (start.bat o ./start.sh) y pulsa Reintentar."
          : `Falta en el motor: ${faltan.join(", ")}. Abre cada requisito en «Motor ${SERVIDOR ? "del servidor" : "local"}» para ver cómo arreglarlo.` },
      { titulo: "Series",
        estado: series.length ? (series.some((s) => s.status === "llegando") ? "curso" : "ok") : "espera",
        falta: series.some((s) => s.status === "llegando") ? "Siguen llegando archivos de syngo.via."
          : SERVIDOR ? "Arrastra las series a la zona punteada."
          : "Escribe la carpeta de exportación de syngo.via y pulsa Vigilar, o arrastra las series." },
      { titulo: "T1",
        // Sin T1 3D no se frena nada: los mapas van directo al MNI (aproximado) y se sigue.
        estado: t1.status === "lista" ? "ok" : errores(anat).length ? "error"
          : t1.status === "preparando" || anat.some((s) => EN_CURSO.includes(s.status)) ? "curso"
          : alineadas.length ? "sin" : "espera",
        falta: errores(anat).length ? `La T1 falló: ${errores(anat)[0].error || "reintenta desde la tabla de Series"}.`
          : anat.length ? "Preparando la T1 (bet y registro al MNI)…"
          : "Falta la anatómica T1 3D (MPRAGE): sin ella los mapas van directo de la BOLD al MNI (aproximado) y no se exportan a DICOM." },
      { titulo: "Plantillas",
        estado: !bolds.length ? "espera" : conPlantilla.length === bolds.length ? "ok" : "error",
        falta: !bolds.length ? "Todavía no llegó ninguna BOLD."
          : `${bolds.length - conPlantilla.length} BOLD sin plantilla de FEAT: revisa el número de volúmenes o elige la tarea en Series.` },
      { titulo: "FEAT",
        estado: !conPlantilla.length ? "espera" : errores(conPlantilla).length ? "error"
          : conResultado.length >= conPlantilla.length ? "ok" : "curso",
        falta: errores(conPlantilla).length ? `${errores(conPlantilla).length} serie(s) con error: reintenta desde la tabla de Series.`
          : `FEAT en ${conResultado.length} de ${conPlantilla.length} BOLD…` },
      { titulo: "Alineación",
        estado: !conResultado.length ? "espera" : alineadas.length === conResultado.length ? "ok" : "curso",
        falta: `Alineando al MNI${t1.status === "lista" ? " con la T1" : ""} (${alineadas.length} de ${conResultado.length})…` },
      { titulo: "Revisión",
        estado: alineadas.length ? "info" : "espera",
        falta: "Revisa cada mapa en Resultados, exporta a DICOM las que sirvan y descarga el informe borrador." },
    ];
  }

  function renderPasos() {
    const nav = $("avance");
    nav.hidden = !study;
    if (!study) return;
    const list = pasos();
    const cur = list.findIndex((p) => !["ok", "sin"].includes(p.estado));
    const TXT = { ok: "listo", curso: "en curso", error: "falta", espera: "pendiente", info: "ahora", sin: "sin T1 3D" };
    $("avance-lista").innerHTML = list.map((p, i) =>
      `<li data-estado="${p.estado}" ${i === cur ? 'aria-current="step"' : ""}>
        <span class="paso-n">${p.estado === "ok" ? UI.icon("check") : i + 1}</span>
        <span>${p.titulo}<small>${TXT[p.estado]}</small></span></li>`).join("");
    const p = list[cur];
    $("avance-falta").innerHTML = p ? `<strong>${p.estado === "info" ? "Siguiente" : "Qué falta"}:</strong> ${esc(p.falta)}` : "";
  }

  // ------------------------------------------------------------------ lista de estudios
  async function loadStudies() {
    if (!motorOk) return;
    try {
      const { studies } = await api("/studies");
      const ul = $("lista-estudios");
      if (!studies.length) {
        ul.innerHTML = `<li class="hint">Todavía no hay estudios en ${SERVIDOR ? "el servidor" : "este equipo"}.</li>`;
        return;
      }
      ul.innerHTML = studies
        .map((s) => {
          const current = study && study.id === s.id;
          return `<li class="${current ? "actual" : ""}">
            <button type="button" class="estudio-btn" data-id="${esc(s.id)}" ${current ? 'aria-current="true"' : ""}>
              <span class="estudio-nombre">${esc(s.label)}</span>
              <span class="estudio-meta">${esc(s.created.replace("T", " ").slice(0, 16))}</span>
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
    $("dlg-borrar-texto").textContent = `Se borra «${label}» con todo lo que el motor guardó: series copiadas, FEAT, alineaciones, fMRIPrep y registros.`;
    $("dlg-borrar").showModal();
  }
  $("dlg-borrar-no").addEventListener("click", () => $("dlg-borrar").close());
  $("dlg-borrar-si").addEventListener("click", async () => {
    const id = pendingDelete;
    $("dlg-borrar").close();
    try {
      if (study && study.id === id) await api(`/studies/${id}/cancel`, { method: "POST" }).catch(() => {});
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
    hot.reset();
    full.reset();
    $("estudio-id").textContent = "";
    $("estudio-etiqueta").value = "";
    $("estudio-etiqueta").disabled = false;
    $("ruta-local").value = "";
    $("registro").textContent = "";
    $("subida").hidden = true;
    ["sec-series", "sec-resultados", "sec-completo"].forEach((id) => ($(id).hidden = true));
    renderWatch();
    setEnabled();
    loadStudies();
  }

  async function ensureStudy() {
    if (study) return study;
    study = await api("/studies", { method: "POST", body: JSON.stringify({ label: $("estudio-etiqueta").value }) });
    $("estudio-id").textContent = study.id;
    $("estudio-etiqueta").disabled = true;
    listen();
    loadStudies();
    return study;
  }

  async function openStudy(id) {
    resetStudy();
    study = await api(`/studies/${id}`);
    $("estudio-etiqueta").value = study.label === study.id ? "" : study.label;
    $("estudio-etiqueta").disabled = true;
    $("estudio-id").textContent = study.id;
    listen();
    renderAll();
  }

  let refreshing = null;
  async function refresh() {
    if (!study) return;
    if (refreshing) return refreshing;
    const id = study.id;
    refreshing = api(`/studies/${id}`)
      .then((s) => {
        if (study && study.id === id) {
          study = s;
          renderAll();
        }
      })
      .finally(() => (refreshing = null));
    return refreshing;
  }

  function renderAll() {
    if (study.live) clockSkew = study.live.now - Date.now() / 1000;
    renderWatch();
    renderSeries();
    renderResults();
    renderFull();
    setEnabled();
  }

  // ------------------------------------------------------------------ eventos en vivo (SSE)
  function listen() {
    if (events) events.close();
    events = new EventSource(`${MOTOR}/studies/${study.id}/events`);
    let pending = null;
    const soon = () => {
      clearTimeout(pending);
      pending = setTimeout(() => refresh().catch(() => {}), 300);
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

  // ------------------------------------------------------------------ 1 · carpeta vigilada
  function renderWatch() {
    const w = study && study.watch;
    const live = study && study.live && study.live.watch;
    const active = !!(w && w.active);
    $("vigilancia").hidden = !active;
    $("ruta-local").closest(".field").hidden = active;
    if (!active) return;
    $("vigila-ruta").textContent = w.path;
    if (live && live.error) {
      UI.setSello($("vigila-sello"), "error", "Sin acceso");
      $("vigila-hint").textContent = live.error;
    } else {
      UI.setSello($("vigila-sello"), "curso", "Vigilando");
      updateWatchHint();
    }
  }

  function updateWatchHint() {
    const live = study && study.live && study.live.watch;
    if (!live || live.error || $("vigilancia").hidden) return;
    const ago = live.last_poll ? Math.max(0, Math.round(Date.now() / 1000 + clockSkew - live.last_poll)) : null;
    const arriving = live.arriving ? ` · ${live.arriving} llegando` : "";
    $("vigila-hint").textContent = ago == null ? "" : `revisada hace ${ago} s${arriving}`;
  }

  $("btn-ruta").addEventListener("click", async () => {
    const path = $("ruta-local").value.trim();
    if (!path) {
      $("ruta-local").focus();
      return;
    }
    try {
      await ensureStudy();
      await api(`/studies/${study.id}/watch`, { method: "POST", body: JSON.stringify({ path }) });
      await refresh();
    } catch (err) {
      UI.toast(err.message);
    }
  });
  $("ruta-local").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("btn-ruta").click();
  });
  $("btn-dejar").addEventListener("click", async () => {
    try {
      await api(`/studies/${study.id}/watch`, { method: "DELETE" });
      $("ruta-local").value = study.watch ? study.watch.path : "";
      await refresh();
    } catch (err) {
      UI.toast(err.message);
    }
  });

  // ------------------------------------------------------------------ 1 · arrastrar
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

  // Un archivo por petición: PUT con el archivo tal cual en el cuerpo (el motor lo guarda en input/<ruta>).
  function putFile(rel, file, onProgress) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("PUT", `${MOTOR}/studies/${study.id}/input/${rel.split("/").map(encodeURIComponent).join("/")}`);
      x.setRequestHeader("Content-Type", "application/octet-stream");
      x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded);
      x.onload = () => {
        if (x.status < 300) return resolve();
        let msg = x.responseText;
        try { msg = JSON.parse(msg).detail; } catch (e) { /* texto tal cual */ }
        reject(new Error(msg || x.status));
      };
      x.onerror = () => reject(new Error("se perdió la conexión con el motor"));
      x.send(file);
    });
  }

  async function upload(entries) {
    entries = entries.filter((e) => !/(^|\/)(\.DS_Store|Thumbs\.db|desktop\.ini)$/i.test(e.path));
    if (!entries.length) return;
    const tope = salud.max_upload_mb ? salud.max_upload_mb * 1e6 : Infinity;
    const grande = entries.find((e) => e.file.size > tope);
    if (grande) {
      UI.toast(`Un archivo pesa ${mb(grande.file.size)} y el máximo es ${mb(tope)}. No se subió nada.`);
      return;
    }
    await ensureStudy();
    // Cada subida va a su propia carpeta: dos series con el mismo nombre de archivo no se pisan.
    const prefix = `subida-${Date.now()}/`;
    const total = entries.reduce((s, e) => s + e.file.size, 0);
    let sent = 0;
    const inFlight = new Map();
    $("subida").hidden = false;
    const show = () => {
      const now = sent + [...inFlight.values()].reduce((a, b) => a + b, 0);
      $("subida-barra").style.width = `${total ? Math.round((now / total) * 100) : 100}%`;
      $("subida-texto").textContent = `Copiando al motor: ${mb(now)} de ${mb(total)}`;
    };
    // Cuatro a la vez: con miles de DICOM pequeños, una por una sería lento.
    let next = 0;
    const worker = async () => {
      while (next < entries.length) {
        const e = entries[next++];
        inFlight.set(e, 0);
        await putFile(prefix + e.path, e.file, (n) => { inFlight.set(e, n); show(); });
        inFlight.delete(e);
        sent += e.file.size;
        show();
      }
    };
    try {
      await Promise.all(Array.from({ length: Math.min(4, entries.length) }, worker));
      $("subida-texto").textContent = "Separando series…";
      const r = await api(`/studies/${study.id}/scan`, { method: "POST" });
      $("subida-texto").textContent = r.series ? `${r.series} serie${r.series === 1 ? "" : "s"} nueva${r.series === 1 ? "" : "s"}.` : "No llegó ninguna serie nueva.";
      setTimeout(() => ($("subida").hidden = true), 4000);
      refresh();
    } catch (err) {
      next = entries.length;  // los demás trabajadores no siguen
      $("subida-texto").textContent = `No se pudo copiar: ${err.message}`;
    }
  }

  function mb(bytes) {
    return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(0.1, bytes / 1e6).toFixed(1)} MB`;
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

  // ------------------------------------------------------------------ 2 · series
  const byNumber = (a, b) => (a.number || 0) - (b.number || 0) || String(a.time).localeCompare(String(b.time)) || a.id.localeCompare(b.id);

  // La cola del servidor es una sola para todos: cuántos trabajos van antes que esta serie.
  function turno(s) {
    const q = SERVIDOR && study.live && study.live.queue.find((j) => j.series === s.id);
    return q && q.ahead ? `: hay ${q.ahead} trabajo${q.ahead === 1 ? "" : "s"} antes` : "";
  }

  function seriesState(s) {
    const r = s.result;
    if (s.status === "lista" && r && r.verdict) {
      const [estado, texto] = VEREDICTO[r.verdict];
      return `<span class="sello" data-estado="${estado}">${texto}</span>`;
    }
    const [estado, texto] = ESTADO[s.status] || ["apagado", s.status];
    const extra = s.status === "llegando" && s.nfiles ? ` · ${s.nfiles}` : s.status === "en_cola" ? turno(s) : "";
    const msg = s.error || (["pendiente", "omitida"].includes(s.status) ? s.note : "");
    const retry = ["error", "cancelada"].includes(s.status)
      ? `<button type="button" class="btn-mini" data-reintentar="${esc(s.id)}" aria-label="Reintentar ${esc(s.id)}" title="Reintentar">${UI.icon("refresh")}</button>`
      : "";
    return `<span class="sello" data-estado="${estado}">${texto}${extra}</span>${retry}${msg ? `<span class="fila-msg">${esc(msg)}</span>` : ""}`;
  }

  function renderSeries() {
    const series = [...(study.series || [])].sort(byNumber);
    $("sec-series").hidden = !series.length;
    const busy = !!(study.live && (study.live.current || study.live.queue.length));
    $("btn-cancelar").hidden = !busy;
    if (!series.length) return;
    const bolds = series.filter((s) => s.kind === "bold" || s.kind === "bold_preproc");
    const done = bolds.filter((s) => s.status === "lista").length;
    $("series-resumen").textContent = `${bolds.length} BOLD · ${done} lista${done === 1 ? "" : "s"}`;
    if (document.activeElement && document.activeElement.matches("#series-body select:not(:disabled)")) return;
    const focused = document.activeElement && document.activeElement.closest("#series-body") ? document.activeElement.dataset.key : null;
    $("series-body").innerHTML = series
      .map((s) => {
        const isBold = s.kind === "bold" || s.kind === "bold_preproc";
        const running = ["convirtiendo", "feat", "alineando", "llegando"].includes(s.status);
        // Solo el tipo: la tarea ya se lee en el nombre de la serie.
        const tipo = isBold ? "BOLD" : s.kind === "anat" ? "Anatómica" : "—";
        const d = s.design;
        const par = s.result && s.result.paradigm;
        const parAviso = par && par.match === false
          ? ` <span class="sello" data-estado="espera" title="El DICOM trae ${esc(par.dicom_text)}; el diseño es ${esc(par.design_text)}">paradigma distinto</span>`
          : "";
        const plantilla = isBold ? `${plantillaSel(s, running)}${parAviso}` : `<span class="hint">—</span>`;
        const vols = s.status === "llegando" ? `<span class="hint">${s.nfiles || 0} arch.</span>` : s.nvols != null ? s.nvols : "—";
        const cls = s.status === "omitida" ? "omitida" : "";
        return `<tr data-id="${esc(s.id)}" class="${cls}">
          <td class="serie-nombre"><strong>${esc(s.id)}</strong> ${esc(s.description || "")}${s.time ? `<small>${esc(fmtTime(s.time))}</small>` : ""}</td>
          <td class="num">${vols}</td>
          <td class="${isBold ? "" : "hint"}">${tipo}</td>
          <td>${plantilla}</td>
          <td class="estado">${seriesState(s)}</td>
        </tr>`;
      })
      .join("");
    if (focused) {
      const el = document.querySelector(`#series-body [data-key="${focused}"]`);
      if (el) el.focus();
    }
  }

  // Plantilla de FEAT: automática por el número de volúmenes, o una elegida a mano (FEAT vuelve a correr).
  function plantillaSel(s, running) {
    const d = s.design || {};
    const auto = !s.template_manual && d.template ? ` (${d.template.replace(".fsf", "")})` : "";
    const names = [...new Set([...(tools.templates || []), ...(s.template_manual ? [s.template_manual] : [])])];
    const opts = [`<option value="">Automática${auto}</option>`]
      .concat(names.map((t) => `<option value="${esc(t)}" ${s.template_manual === t ? "selected" : ""}>${esc(t.replace(".fsf", ""))}</option>`));
    const off = running || !s.nvols || !motorOk;
    return `<select class="sel-plantilla" data-plantilla="${esc(s.id)}" ${off ? "disabled" : ""}
      aria-label="Plantilla de FEAT de ${esc(s.id)}">${opts.join("")}</select>`;
  }

  $("series-body").addEventListener("change", async (e) => {
    const sel = e.target.closest("[data-plantilla]");
    if (!sel) return;
    sel.disabled = true;
    try {
      await api(`/studies/${study.id}/series/${sel.dataset.plantilla}`, {
        method: "PATCH", body: JSON.stringify({ template: sel.value }) });
      UI.toast(sel.value ? `Plantilla ${sel.value.replace(".fsf", "")}: FEAT vuelve a correr.` : "Plantilla automática.");
    } catch (err) {
      UI.toast(err.message);
    }
    sel.blur();
    refresh();
  });

  function fmtTime(t) {
    const s = String(t).replace(/\D/g, "");
    return s.length >= 4 ? `${s.slice(0, 2)}:${s.slice(2, 4)}` : t;
  }

  $("series-body").addEventListener("click", async (e) => {
    const r = e.target.closest("[data-reintentar]");
    try {
      if (r) await api(`/studies/${study.id}/series/${r.dataset.reintentar}/process`, { method: "POST" });
      if (r) refresh();
    } catch (err) {
      UI.toast(err.message);
    }
  });

  $("btn-cancelar").addEventListener("click", async () => {
    try {
      await api(`/studies/${study.id}/cancel`, { method: "POST" });
      UI.toast("Detenido. Puedes reintentar cada serie.");
      refresh();
    } catch (err) {
      UI.toast(err.message);
    }
  });

  // ------------------------------------------------------------------ gráficas (SVG + capa de lectura)
  // Paleta validada con la skill dataviz sobre la superficie oscura (#062b30): azul #338ced, naranja #e76624.
  const W = 560;
  const H = 180;
  const M = { l: 40, r: 10, t: 10, b: 24 };

  // Paso del eje en valores redondos (1, 2 o 5 × 10^k) para unas 3–4 marcas.
  function niceStep(lo, hi) {
    const raw = (hi - lo) / 3;
    const mag = 10 ** Math.floor(Math.log10(raw));
    return [1, 2, 5, 10].map((k) => k * mag).find((v) => v >= raw);
  }

  function lineChart({ series, unit, digits = 2, bands = [], ref = null, label }) {
    const n = Math.max(...series.map((s) => s.values.length));
    if (!n) return `<p class="hint">Sin datos.</p>`;
    const all = series.flatMap((s) => s.values).concat(ref ? [ref.value] : []);
    let lo = Math.min(...all);
    let hi = Math.max(...all);
    if (lo > 0 && unit === "mm") lo = 0;
    if (hi - lo < 1e-9) hi = lo + 1;
    const step = niceStep(lo, hi);
    lo = Math.floor(lo / step) * step;
    hi = Math.ceil(hi / step) * step;
    const x = (i) => M.l + (i / Math.max(1, n - 1)) * (W - M.l - M.r);
    const y = (v) => M.t + (1 - (v - lo) / (hi - lo)) * (H - M.t - M.b);
    const path = (vals) => vals.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
    const ticks = [];
    for (let t = lo; t <= hi + step / 2; t += step) ticks.push(Math.abs(t) < step / 1e6 ? 0 : t);
    const tickDigits = step < 1 ? 1 : 0;
    const bandRects = bands
      .map(([a, b]) => `<rect class="banda" x="${x(a).toFixed(1)}" y="${M.t}" width="${Math.max(1, x(Math.min(b, n - 1)) - x(a)).toFixed(1)}" height="${H - M.t - M.b}"/>`)
      .join("");
    const refLine = ref
      ? `<line class="corte" x1="${M.l}" x2="${W - M.r}" y1="${y(ref.value).toFixed(1)}" y2="${y(ref.value).toFixed(1)}"/>
         <text class="corte-txt" x="${W - M.r - 2}" y="${(y(ref.value) - 5).toFixed(1)}" text-anchor="end">${esc(ref.label)}</text>`
      : "";
    const data = JSON.stringify(series.map((s) => ({ name: s.name, values: s.values })));
    return `<div class="grafico" data-series='${esc(data)}' data-n="${n}" data-unit="${esc(unit)}" data-digits="${digits}">
      <ul class="grafico-leyenda">
        ${series.map((s) => `<li><span class="clave ${s.cls}"></span>${esc(s.name)}</li>`).join("")}
        ${bands.length ? `<li><span class="clave banda"></span>activación</li>` : ""}
      </ul>
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">
        ${bandRects}
        ${ticks.map((t) => `<line class="rejilla" x1="${M.l}" x2="${W - M.r}" y1="${y(t).toFixed(1)}" y2="${y(t).toFixed(1)}"/>
          <text x="${M.l - 6}" y="${(y(t) + 4).toFixed(1)}" text-anchor="end">${num(t, tickDigits)}</text>`).join("")}
        ${refLine}
        ${series.map((s) => `<path class="linea ${s.cls}" d="${path(s.values)}"/>`).join("")}
        <text x="${M.l}" y="${H - 6}">vol. 1</text>
        <text x="${W - M.r}" y="${H - 6}" text-anchor="end">vol. ${n}</text>
        <line class="cursor" x1="0" x2="0" y1="${M.t}" y2="${H - M.b}" visibility="hidden"/>
        <rect class="captura" x="${M.l}" y="0" width="${W - M.l - M.r}" height="${H}" tabindex="0"
          aria-label="Recorrer los volúmenes con las flechas"/>
      </svg>
      <div class="grafico-tip" hidden></div>
    </div>`;
  }

  // Cursor vertical que se ajusta al volumen más cercano; una sola lectura con todas las series.
  function wireCharts(root) {
    root.querySelectorAll(".grafico:not([data-listo])").forEach((g) => {
      g.dataset.listo = "1";
      const svg = g.querySelector("svg");
      const cap = g.querySelector(".captura");
      const cur = g.querySelector(".cursor");
      const tip = g.querySelector(".grafico-tip");
      const series = JSON.parse(g.dataset.series);
      const n = Number(g.dataset.n);
      const unit = g.dataset.unit;
      const digits = Number(g.dataset.digits);
      let idx = null;
      const show = (i) => {
        idx = Math.max(0, Math.min(n - 1, i));
        const px = M.l + (idx / Math.max(1, n - 1)) * (W - M.l - M.r);
        cur.setAttribute("x1", px);
        cur.setAttribute("x2", px);
        cur.setAttribute("visibility", "visible");
        tip.replaceChildren();
        const head = document.createElement("div");
        head.className = "tip-head";
        head.textContent = `Volumen ${idx + 1}`;
        tip.appendChild(head);
        series.forEach((s, k) => {
          const row = document.createElement("div");
          const key = document.createElement("span");
          key.className = `clave ${k === 0 ? "s1" : "s2"}`;
          const val = document.createElement("strong");
          const v = s.values[idx];
          val.textContent = v == null ? "—" : `${num(v, digits)}${unit ? " " + unit : ""}`;
          const name = document.createElement("span");
          name.textContent = s.name;
          row.append(key, val, name);
          tip.appendChild(row);
        });
        tip.hidden = false;
        const rect = svg.getBoundingClientRect();
        const left = (px / W) * rect.width;
        tip.style.left = `${Math.min(rect.width - tip.offsetWidth, Math.max(0, left + 12))}px`;
      };
      const hide = () => {
        cur.setAttribute("visibility", "hidden");
        tip.hidden = true;
      };
      cap.addEventListener("pointermove", (e) => {
        const rect = svg.getBoundingClientRect();
        const sx = ((e.clientX - rect.left) / rect.width) * W;
        show(Math.round(((sx - M.l) / (W - M.l - M.r)) * (n - 1)));
      });
      cap.addEventListener("pointerleave", hide);
      cap.addEventListener("blur", hide);
      cap.addEventListener("keydown", (e) => {
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          e.preventDefault();
          show((idx == null ? 0 : idx) + (e.key === "ArrowRight" ? 1 : -1));
        }
      });
      cap.addEventListener("focus", () => show(idx == null ? 0 : idx));
    });
  }

  function motionChart(r) {
    const m = r.motion || {};
    if (!(m.abs || []).length) return `<p class="hint">FEAT no dejó la estimación de movimiento.</p>`;
    return lineChart({
      series: [
        { name: "absoluto", cls: "s1", values: m.abs },
        { name: "relativo", cls: "s2", values: [null, ...(m.rel || [])].slice(0, m.abs.length).map((v) => (v == null ? 0 : v)) },
      ],
      unit: "mm",
      ref: { value: m.cutoff_mm, label: `límite ${num(m.cutoff_mm, 1)} mm` },
      label: `Movimiento por volumen. Máximo ${num(m.max_abs)} mm; límite ${num(m.cutoff_mm, 1)} mm.`,
    });
  }

  function activationBands(d, n) {
    if (!d || !d.blockSeconds || !d.tr) return [];
    const per = Math.round(d.blockSeconds / d.tr);
    const out = [];
    // FEAT con phase 0: el primer bloque es de reposo.
    for (let start = per; start < n; start += 2 * per) out.push([start, start + per]);
    return out;
  }

  function signalChart(r) {
    const s = r.signal || {};
    if (!(s.data || []).length) return `<p class="hint">FEAT no dejó la serie temporal.</p>`;
    const mean = s.data.reduce((a, b) => a + b, 0) / s.data.length || 1;
    const pct = (v) => ((v - mean) / mean) * 100;
    return lineChart({
      series: [
        { name: s.kind === "pico" ? "señal (vóxel pico)" : "señal del clúster", cls: "s1", values: s.data.map(pct) },
        { name: "modelo", cls: "s2", values: (s.fit || []).map(pct) },
      ],
      unit: "%",
      digits: 2,
      bands: activationBands(r.design, s.data.length),
      label: `Señal frente al modelo de bloques. Correlación ${num(s.r)}.`,
    });
  }

  // ------------------------------------------------------------------ visor
  // Visor propio (js/visor.js): fondo en grises, mapa z en jet desde el umbral, como el visor de WSL2.
  // "map" son los clústeres significativos de FEAT; "stat" es el z sin umbral (resultados nuevos).
  const statOf = (r, view) => view.stat || (view.map.startsWith(`${r.feat_dir}/`) ? `${r.feat_dir}/stats/zstat1.nii.gz` : null);
  const ESPACIO_TXT = { mni: "MNI152 1 mm de FSL", t1: "T1 del paciente", bold: "Imagen funcional (example_func)" };

  // Una vista de resultados (en caliente o completo) con su propio visor.
  function ResultsView(hostId, key) {
    const st = { code: null, pick: {}, space: "mni", viewer: null, loaded: null, sig: null, thr: {}, result: null,
      opacity: 0.85, clus: true, vmax: 6, li: null, opt: null };

    function reset() {
      Object.assign(st, { code: null, pick: {}, sig: null, thr: {}, result: null, viewer: null, loaded: null, li: null, opt: null });
      $(hostId).innerHTML = "";
    }

    // groups: [{ code, options: [{ id, label, result, valid, serie }] }]
    function render(groups) {
      const host = $(hostId);
      if (!groups.length) {
        if (host.innerHTML) reset();
        return;
      }
      if (!groups.some((g) => g.code === st.code)) st.code = groups[0].code;
      const g = groups.find((x) => x.code === st.code);
      if (!g.options.some((o) => o.id === st.pick[g.code])) st.pick[g.code] = (g.options.find((o) => o.valid) || g.options[0]).id;
      const opt = g.options.find((o) => o.id === st.pick[g.code]);
      const r = opt.result;
      const views = r.views || {};
      const space = views[st.space] ? st.space : ESPACIOS.map(([k]) => k).find((k) => views[k]);
      st.result = r;
      st.opt = opt;

      const tabs = `<div class="tabs" role="tablist" aria-label="Tareas">
        ${groups.map((x) => {
          const vo = x.options.find((o) => o.id === st.pick[x.code]) || x.options.find((o) => o.valid) || x.options[0];
          const v = vo.result.verdict;
          return `<button type="button" role="tab" class="tab" data-tab="${esc(x.code)}" aria-selected="${x.code === st.code}"
            tabindex="${x.code === st.code ? 0 : -1}"><span class="punto" data-estado="${v ? VEREDICTO[v][0] : "apagado"}"></span>${esc(x.title || x.code)}</button>`;
        }).join("")}
      </div>`;

      // Solo se redibuja el panel si cambia lo que muestra; así no se corta el arrastre del umbral ni el visor
      // cada vez que termina otra serie (las pestañas se actualizan aparte).
      const sig = JSON.stringify([st.code, opt.id, r.verdict, views, r.peaks && r.peaks.length, r.align_error,
        g.options.length, r.paradigm && r.paradigm.match, r.export, opt.estado]);
      if (sig === st.sig) {
        host.querySelector(".tabs").outerHTML = tabs;
        return;
      }
      st.sig = sig;
      const [vEstado, vTexto] = r.verdict ? VEREDICTO[r.verdict] : ["apagado", "—"];
      const picker = g.options.length > 1
        ? `<label class="selector-serie"><span class="visually-hidden">Serie</span><select data-pick="${esc(g.code)}">
            ${g.options.map((o) => `<option value="${esc(o.id)}" ${o.id === opt.id ? "selected" : ""}>${esc(o.label)}</option>`).join("")}
          </select></label>`
        : `<span class="hint">${esc(opt.label)}</span>`;
      const espacio = `<div class="segmented-options" role="group" aria-label="Fondo del mapa">
        ${ESPACIOS.map(([k, l]) => {
          const ok = !!views[k];
          return `<button type="button" class="seg-btn${k === space ? " active" : ""}" data-espacio="${k}" aria-pressed="${k === space}"
            ${ok ? "" : `disabled title="${k === "bold" ? "" : r.align === "directo" && k === "t1" ? "Necesita una T1 3D (MPRAGE)" : "Se alinea cuando llega la T1"}"`}>${l}</button>`;
        }).join("")}
      </div>`;
      const zt = r.z_thresh || 2.3;
      const thr = st.thr[st.code] || zt;
      const checks = (r.checks || [])
        .map((c) => `<li data-estado="${c.state}">
            <span class="ind-icono" aria-hidden="true">${UI.icon(c.state === "ok" ? "check" : "alert")}</span>
            <span class="ind-nombre">${esc(c.label)}</span>
            <strong class="ind-valor">${esc(c.value)}</strong>
            <span class="ind-nota">${esc(c.note)}</span>
          </li>`)
        .join("");
      const peaks = (r.peaks || []).filter((p) => p.mni);
      const picos = peaks.length ? `<h4 class="sub-titulo">Clústeres</h4><ol class="picos">${peaks.map(clusterItem).join("")}</ol>` : "";
      const viejo = opt.serie && views.t1 && !views.t1.stat && !r.align_error;
      const realinear = viejo
        ? `<p class="hint visor-aviso">${UI.icon("alert")} Este resultado es de antes del umbral libre: en MNI y T1 solo se ven los clústeres de FEAT.
            <button type="button" class="btn-ghost btn-sm" data-realinear="${esc(opt.serie)}">${UI.icon("refresh")} Volver a alinear</button></p>`
        : "";

      const directo = r.align === "directo"
        ? `<p class="hint visor-aviso">${UI.icon("info")} Sin T1 3D (MPRAGE): el mapa se llevó directo de la BOLD al MNI, como FEAT sin imagen estructural. La ubicación en el atlas es aproximada; no hay vista Anatómica ni exportación a DICOM.</p>`
        : "";
      host.innerHTML = `${tabs}
        <div class="res" role="tabpanel">
          <div class="res-head">
            <span class="sello lleno-suave" data-estado="${vEstado}">${vTexto}</span>
            <span class="res-motivo">${esc(r.reason || "")}</span>
            <span class="res-serie">${picker}</span>
          </div>
          ${paradigmNote(r.paradigm)}
          <div class="visor-barra">
            ${espacio}
            <span class="hint visor-estado" id="${key}-estado"></span>
          </div>
          <div class="visor-cuerpo">
            <div id="${key}-visor" aria-label="Mapa z de ${esc(st.code)}, convención radiológica"></div>
            <div class="visor-panel">
              <label class="ctl" for="${key}-umbral"><span>Umbral <i>z</i></span><b id="${key}-thr">${num(thr, 1)}</b></label>
              <input type="range" id="${key}-umbral" min="1.5" max="${Math.max(thr + 1, 8)}" step="0.1" value="${thr}">
              <div class="barra-color"><i style="background:${Visor.JET_CSS}"></i>
                <span><b id="${key}-cmin">${num(thr, 1)}</b><b id="${key}-cmax">—</b></span></div>
              <label class="ctl" for="${key}-opac"><span>Opacidad</span><b id="${key}-opv">${num(st.opacity, 2)}</b></label>
              <input type="range" id="${key}-opac" min="0.1" max="1" step="0.05" value="${st.opacity}">
              <label class="chk"><input type="checkbox" id="${key}-clus" ${st.clus ? "checked" : ""}>
                <span>Solo clústeres significativos de FEAT <span class="hint">(z &gt; ${num(zt, 1)})</span></span></label>
              <div class="li-caja" title="LI = (I − D) / (I + D) con los vóxeles sobre el umbral de todo el hemisferio, en el MNI. +1 = todo a la izquierda.">
                <span class="li-tit">Lateralidad (LI) · hemisferio completo</span>
                <strong class="li-num" id="${key}-li">—</strong>
                <span class="hint" id="${key}-li-txt"></span>
                <div class="li-barra"><s></s><i id="${key}-lim"></i></div>
                <div class="li-ejes"><span>der.</span><span>izq.</span></div>
                <span class="hint">No es específico de lenguaje: cuenta toda la activación, y la visual de ambos lados lo acerca a 0.</span>
              </div>
              <p class="visor-cursor" id="${key}-cursor" aria-live="polite"></p>
            </div>
          </div>
          ${realinear}${directo}
          ${r.align_error ? `<p class="hint">${UI.icon("alert")} ${esc(r.align_error)}</p>` : ""}
          <div class="res-graficos">
            <figure><figcaption>Movimiento</figcaption>${motionChart(r)}</figure>
            <figure><figcaption>Seguimiento de la tarea</figcaption>${signalChart(r)}</figure>
          </div>
          <div class="res-datos">
            <ul class="indicadores">${checks}</ul>
            <div>${picos}
              <div class="fila-acciones res-enlaces">
                <a class="btn-ghost btn-sm" href="${fileUrl(r.report)}" target="_blank" rel="noopener">${UI.icon("external")} Reporte de FEAT</a>
                <a class="btn-ghost btn-sm" href="${fileUrl(r.feat_dir + "/thresh_zstat1.nii.gz")}" download>${UI.icon("download")} thresh_zstat1</a>
                ${exportButtons(r, opt)}
              </div>
            </div>
          </div>
        </div>`;
      wireCharts(host);
      st.loaded = null;
      st.viewer = Visor.create($(`${key}-visor`), {
        onHover: (mm, info) => (mm ? readCursor(mm, info) : readCursor(st.cursor, st.cursorInfo)),
        onCursor: (mm, info) => {
          st.cursor = mm;
          st.cursorInfo = info;
          readCursor(mm, info);
        },
      });
      st.viewer.set({ thr, opacity: st.opacity, soloClusteres: st.clus });
      showMap(r, space);
    }

    async function showMap(r, space) {
      const view = (r.views || {})[space];
      const status = $(`${key}-estado`);
      if (!view || !st.viewer) return;
      const statRel = statOf(r, view);
      const loadKey = `${view.bg}|${view.map}|${statRel}`;
      if (st.loaded === loadKey) return;
      st.loaded = loadKey;
      status.textContent = "Cargando…";
      try {
        const bgUrl = view.bg === "mni" ? `${MOTOR}/recursos/mni?res=1` : fileUrl(view.bg);
        const [bg, mask, stat] = await Promise.all([
          Nifti.load(bgUrl),
          Nifti.load(fileUrl(view.map)),
          statRel ? Nifti.load(fileUrl(statRel)).catch(() => null) : null,
        ]);
        if (st.loaded !== loadKey) return; // cambió mientras cargaba
        const zt = r.z_thresh || 2.3;
        st.vmax = Visor.statMax(stat || mask, zt);
        const range = $(`${key}-umbral`);
        range.max = String(Math.ceil(st.vmax * 10) / 10);
        $(`${key}-cmax`).textContent = num(st.vmax, 1);
        const clus = $(`${key}-clus`);
        clus.disabled = !stat;
        clus.closest(".chk").title = stat ? "" : "Este resultado solo trae los clústeres de FEAT";
        st.viewer.setVolumes({ bg, stat, mask });
        st.viewer.set({ vmax: st.vmax });
        status.textContent = ESPACIO_TXT[space];
        updateLI();
      } catch (err) {
        status.textContent = `No se pudo mostrar: ${err.message}`;
        st.loaded = null;
      }
    }

    // LI sobre el MNI (x < 0 = izquierda), con el mismo umbral y la misma casilla de clústeres que el visor.
    async function updateLI() {
      const r = st.result;
      const out = $(`${key}-li`);
      if (!r || !out) return;
      const mni = (r.views || {}).mni;
      const txt = $(`${key}-li-txt`);
      if (!mni) {
        out.textContent = "—";
        txt.textContent = "se calcula sobre el MNI: falta alinear con la T1";
        $(`${key}-lim`).style.left = "-9px";
        return;
      }
      const statRel = statOf(r, mni);
      const [mask, stat] = await Promise.all([
        Nifti.load(fileUrl(mni.map)),
        statRel ? Nifti.load(fileUrl(statRel)).catch(() => null) : null,
      ]).catch(() => [null, null]);
      if (st.result !== r || !mask) return;
      const thr = st.thr[st.code] || r.z_thresh || 2.3;
      const res = Visor.lateralidad(stat || mask, mask, thr, st.clus || !stat);
      st.li = res;
      const li = res && res.li;
      out.textContent = li == null ? "—" : `${li > 0 ? "+" : ""}${num(li, 2)}`;
      txt.textContent = li == null
        ? "menos de 10 vóxeles sobre el umbral"
        : `${li >= 0.2 ? "izquierda" : li <= -0.2 ? "derecha" : "bilateral"} · ${res.L} izq. / ${res.R} der. vóx.`;
      $(`${key}-lim`).style.left = li == null ? "-9px" : `calc(${((li + 1) / 2) * 100}% - 1px)`;
    }

    // Lectura bajo el cursor: coordenadas, z y, sobre el MNI, el área en los atlas de FSL.
    let hoverSeq = 0;
    async function readCursor(mm, info) {
      const out = $(`${key}-cursor`);
      if (!out || !mm) return;
      const seq = ++hoverSeq;
      const z = info && info.z ? ` · z ${num(info.z, 1)}` : "";
      const coords = mm.map((v) => Math.round(v)).join(", ");
      if (st.space !== "mni") {
        out.textContent = `${coords} mm${z}`;
        out.classList.toggle("activo", !!(info && info.activo));
        return;
      }
      const where = await Atlas.describe(mm);
      if (seq !== hoverSeq) return;
      out.textContent = `MNI (${coords})${z}${where ? ` · ${where}` : ""}`;
      out.classList.toggle("activo", !!(info && info.activo));
    }

    const host = $(hostId);
    host.addEventListener("click", async (e) => {
      const tab = e.target.closest("[data-tab]");
      const esp = e.target.closest("[data-espacio]");
      const re = e.target.closest("[data-realinear]");
      const ex = e.target.closest("[data-exportar]");
      if (tab) {
        st.code = tab.dataset.tab;
        st.sig = null;
        renderResults();
        const t = host.querySelector(`[data-tab="${CSS.escape(st.code)}"]`);
        if (t) t.focus();
      }
      if (esp && !esp.disabled && st.result) {
        st.space = esp.dataset.espacio;
        UI.setPressed(host.querySelectorAll("[data-espacio]"), esp);
        showMap(st.result, st.space);
      }
      try {
        if (re) {
          re.disabled = true;
          await api(`/studies/${study.id}/series/${re.dataset.realinear}/realign`, { method: "POST" });
          UI.toast("Alineando de nuevo. El visor se actualiza al terminar.");
          refresh();
        }
        if (ex) {
          ex.disabled = true;
          await api(`/studies/${study.id}/series/${ex.dataset.exportar}/export`, { method: "POST" });
          UI.toast("Exportando a DICOM. El botón de descarga aparece al terminar.");
          refresh();
        }
      } catch (err) {
        UI.toast(err.message);
        if (re) re.disabled = false;
        if (ex) ex.disabled = false;
      }
    });
    host.addEventListener("keydown", (e) => {
      const tab = e.target.closest("[data-tab]");
      if (!tab || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
      const all = [...host.querySelectorAll("[data-tab]")];
      const i = all.indexOf(tab) + (e.key === "ArrowRight" ? 1 : -1);
      const next = all[(i + all.length) % all.length];
      if (next) next.click();
    });
    host.addEventListener("change", (e) => {
      const pick = e.target.closest("[data-pick]");
      if (pick) {
        st.pick[pick.dataset.pick] = pick.value;
        st.sig = null;
        renderResults();
      }
      if (e.target.id === `${key}-clus` && st.viewer) {
        st.clus = e.target.checked;
        st.viewer.set({ soloClusteres: st.clus });
        updateLI();
      }
    });
    let liTimer = 0;
    host.addEventListener("input", (e) => {
      if (!st.viewer) return;
      if (e.target.id === `${key}-umbral`) {
        const v = Number(e.target.value);
        st.thr[st.code] = v;
        $(`${key}-thr`).textContent = num(v, 1);
        $(`${key}-cmin`).textContent = num(v, 1);
        st.viewer.set({ thr: v, vmax: Math.max(st.vmax, v + 0.5) });
        clearTimeout(liTimer);
        liTimer = setTimeout(updateLI, 60);
      }
      if (e.target.id === `${key}-opac`) {
        st.opacity = Number(e.target.value);
        $(`${key}-opv`).textContent = num(st.opacity, 2);
        st.viewer.set({ opacity: st.opacity });
      }
    });

    return { render, reset };
  }

  // Aviso si el patrón reposo/tarea que guardó el resonador (DICOM de Siemens) no es el del diseño usado.
  function paradigmNote(p) {
    if (!p || p.match !== false) return "";
    return `<div class="aviso" data-tipo="espera">${UI.icon("alert")}
      <span>El paradigma del DICOM (${esc(p.dicom_text)}) no coincide con el diseño (${esc(p.design_text)}).
      FEAT usó el diseño de la plantilla: revisa que la tarea sea la correcta.</span></div>`;
  }

  // Serie DICOM del mapa fusionado sobre la T1 (para Horos o el PACS). Solo en caliente y con la T1 alineada.
  function exportButtons(r, opt) {
    if (!opt.serie) return "";
    const ex = r.export || {};
    if (ex.status === "lista" && ex.zip) {
      return `<a class="btn-ghost btn-sm" href="${fileUrl(ex.zip)}" download>${UI.icon("download")} DICOM (.zip)</a>`;
    }
    if (ex.status === "exportando") return `<button type="button" class="btn-ghost btn-sm" disabled>Exportando a DICOM…</button>`;
    const why = !(r.views || {}).t1 ? "Necesita la T1 3D (MPRAGE) alineada" : !r.t1_dicom ? "La T1 no llegó como DICOM" : "";
    const err = ex.status === "error" ? `<span class="field-error">${esc(ex.error || "No se pudo exportar")}</span>` : "";
    return `<button type="button" class="btn-ghost btn-sm" data-exportar="${esc(opt.serie)}" ${why ? `disabled title="${why}"` : ""}>
      ${UI.icon("upload")} Exportar a DICOM</button>${err}`;
  }

  // Nombre de la serie sin el prefijo de la secuencia (ep2d_bold_motor_mano_derecha → motor_mano_derecha).
  const shortName = (d) => (d || "").replace(/^((ep2d|bold|fmri|epi|func)[_ ]+)+/i, "");

  // Atlas de etiquetas de FSL servidos por el motor (Harvard-Oxford, Talairach, Juelich, cerebelo).
  const Atlas = (() => {
    const names = ["ho-cort", "ho-sub", "talairach", "juelich", "cerebelo"];
    let loading = null;
    const imgs = {};
    function load() {
      if (!loading) {
        loading = Promise.all(names.map(async (n) => {
          try {
            const [img, labels] = await Promise.all([Nifti.load(`${MOTOR}/recursos/atlas/${n}`), api(`/recursos/atlas/${n}/etiquetas`)]);
            imgs[n] = { img, labels };
          } catch {
            /* sin ese atlas: se muestra lo que haya */
          }
        }));
      }
      return loading;
    }
    const label = (n, mm) => {
      const a = imgs[n];
      if (!a) return null;
      const v = Math.round(Nifti.valueAt(a.img, mm));
      return v > 0 ? a.labels[v] || null : null;
    };
    async function describe(mm) {
      await load();
      const ho = label("ho-cort", mm) || label("ho-sub", mm) || label("cerebelo", mm);
      const tal = (label("talairach", mm) || "").split(".");
      const ba = (tal[4] || "").match(/Brodmann area (\d+)/);
      const jue = (label("juelich", mm) || "").replace(/^GM\s+/, "").replace(/\s+[LR]$/, "");
      const parts = [];
      const hemi = mm[0] < -1 ? "Izq." : mm[0] > 1 ? "Der." : "";
      if (ho || (tal[2] && tal[2] !== "*")) parts.push(`${hemi ? hemi + " " : ""}${ho || tal[2]}`);
      if (ba) parts.push(`BA${ba[1]}${BA[ba[1]] ? ` (${BA[ba[1]]})` : ""}`);
      if (jue && !jue.startsWith("WM ")) parts.push(`Juelich: ${jue}`);
      return parts.join(" · ") || (ho === null && !tal[2] ? "fuera de los atlas" : "");
    }
    return { describe };
  })();

  // Áreas de Brodmann más frecuentes en fMRI prequirúrgica (nombre corto en español).
  const BA = {
    1: "somatosensorial primaria", 2: "somatosensorial primaria", 3: "somatosensorial primaria",
    4: "motora primaria", 5: "parietal superior", 6: "premotora / motora suplementaria", 7: "parietal superior",
    8: "campo ocular frontal", 9: "prefrontal dorsolateral", 10: "frontopolar", 11: "orbitofrontal",
    13: "ínsula", 17: "visual primaria", 18: "visual de asociación", 19: "visual de asociación",
    20: "temporal inferior", 21: "temporal medio", 22: "temporal superior (Wernicke)", 23: "cingulado posterior",
    24: "cingulado anterior", 25: "subgenual", 28: "entorrinal", 29: "retroesplenial", 30: "retroesplenial",
    31: "cingulado posterior", 32: "cingulado anterior", 34: "entorrinal", 35: "perirrinal", 36: "parahipocampal",
    37: "fusiforme", 38: "polo temporal", 39: "giro angular", 40: "giro supramarginal",
    41: "auditiva primaria", 42: "auditiva primaria", 43: "gustativa", 44: "Broca (opercular)",
    45: "Broca (triangular)", 46: "prefrontal dorsolateral", 47: "frontal inferior orbital",
  };
  const HEMI = { izq: "Izq.", der: "Der.", "línea media": "Línea media" };

  function clusterItem(p) {
    const giro = p.label || p.gyrus || "sin etiqueta en los atlas";
    const ba = p.ba ? ` · BA${p.ba}${BA[p.ba] ? ` (${BA[p.ba]})` : ""}` : "";
    const extra = [p.juelich ? `Juelich: ${p.juelich}` : "", p.lobe ? p.lobe : "",
      p.covers && p.covers.length ? `cubre: ${p.covers.join(", ")}` : ""].filter(Boolean).join(" · ");
    return `<li><span class="cl-titulo">${esc(HEMI[p.hemi] || "")}${p.hemi ? " · " : ""}${esc(giro)}${esc(ba)}</span>
      ${extra ? `<span class="hint">${esc(extra)}</span>` : ""}
      <span class="hint cl-datos">z ${num(p.z_max, 1)} · ${p.voxels} vóx. · MNI (${p.mni.map((v) => Math.round(v)).join(", ")})</span></li>`;
  }

  const hot = ResultsView("resultados", "caliente");
  const full = ResultsView("resultados-completo", "completo");

  // ------------------------------------------------------------------ 3 · resultados en caliente
  function renderResults() {
    if (!study) return;
    // Una pestaña por serie: puede haber varias de la misma tarea y todas se ven.
    const list = [...(study.series || [])]
      .filter((s) => s.result && s.status !== "feat")
      .sort(byNumber)
      .map((s) => ({ code: s.id, title: `${s.id} · ${shortName(s.description) || s.result.code}`,
        options: [{ id: s.id, label: s.description || s.id, result: s.result, valid: true, serie: s.id, estado: s.status }] }));
    $("sec-resultados").hidden = !list.length;
    $("btn-informe").href = `${MOTOR}/studies/${study.id}/informe`;
    hot.render(list);
    renderFullResults();
  }

  // ------------------------------------------------------------------ 4 · procesamiento completo
  function fullPlan() {
    const series = study ? study.series || [] : [];
    const t1s = series.filter((s) => s.kind === "anat" && s.path && !["omitida", "llegando"].includes(s.status)).sort(byNumber);
    const t1 = t1s[t1s.length - 1];
    const tasks = series.filter((s) => s.kind === "bold" && s.design && !s.design.error).sort(byNumber);
    return { t1, tasks };
  }

  function renderFull() {
    const { t1, tasks } = fullPlan();
    const hasRun = study.status && study.status !== "nuevo";
    $("sec-completo").hidden = (SERVIDOR && !salud.full) || (!tasks.length && !hasRun);
    $("completo-resumen").textContent = tasks.length
      ? `fMRIPrep (paso 8A) → confounds → FEAT con ${t1 ? `la T1 ${t1.id}` : "la T1 (falta)"} y ${tasks.map((s) => `${s.id} ${s.code || s.description || ""}`.trim()).join(", ")}. Tarda de 1 a 2 horas.`
      : "";
    const busy = ["procesando", "en_cola"].includes(study.status);
    const sello = $("estado-sello");
    sello.hidden = !hasRun;
    if (hasRun) {
      const [e, t] = STUDY_SELLO[study.status] || ["apagado", study.status];
      UI.setSello(sello, e, t, false);
    }
    const stages = study.stages || [];
    $("pasos").innerHTML = stages
      .map((s) => `<li class="paso" data-estado="${s.status}">
          <span class="paso-marca" aria-hidden="true"></span>
          <span>${esc(s.label)}${s.error ? `<br><span class="field-error">${esc(s.error)}</span>` : ""}</span>
          <span class="paso-tiempo">${s.status === "corriendo" ? "…" : fmtSecs(s.seconds)}</span>
        </li>`)
      .join("") + (study.error && !stages.some((s) => s.error) ? `<li class="paso" data-estado="error"><span class="paso-marca"></span><span class="field-error">${esc(study.error)}</span><span></span></li>` : "");
    $("btn-procesar").textContent = "";
    $("btn-procesar").insertAdjacentHTML("beforeend", `${UI.icon("play")} ${busy ? "En proceso…" : "Procesar con fMRIPrep"}`);
    renderFullControls();
  }

  function renderFullControls() {
    if (!study) {
      $("btn-procesar").disabled = true;
      return;
    }
    const { t1, tasks } = fullPlan();
    const busy = ["procesando", "en_cola"].includes(study.status);
    if (!$("procesar-error").dataset.api) $("procesar-error").textContent = !lesion && !t1 && tasks.length ? "Falta la anatómica T1." : "";
    $("btn-procesar").disabled = !motorOk || busy || lesion || !t1 || !tasks.length;
  }

  function renderFullResults() {
    const res = study.results || [];
    full.render(res.map((r) => ({ code: r.code, title: r.code, options: [{ id: r.code, label: `${r.series || ""} · fMRIPrep`, result: r, valid: true }] })));
  }

  function fmtSecs(s) {
    if (s == null) return "";
    s = Math.round(s);
    if (s < 60) return `${s} s`;
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const ss = s % 60;
    return h ? `${h} h ${String(m).padStart(2, "0")} min` : `${m} min ${String(ss).padStart(2, "0")} s`;
  }

  const lesionBtns = document.querySelectorAll("[data-lesion]");
  lesionBtns.forEach((b) =>
    b.addEventListener("click", () => {
      lesion = b.dataset.lesion === "si";
      UI.setPressed(lesionBtns, b);
      $("aviso-lesion").hidden = !lesion;
      renderFullControls();
    })
  );

  $("btn-procesar").addEventListener("click", async () => {
    try {
      delete $("procesar-error").dataset.api;
      await api(`/studies/${study.id}/full`, { method: "POST", body: JSON.stringify({ lesion }) });
      refresh();
    } catch (err) {
      $("procesar-error").dataset.api = "1";
      $("procesar-error").textContent = err.message;
    }
  });

  // ------------------------------------------------------------------ inicio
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
  // Mientras se vigila una carpeta: el sello dice cuándo se revisó y se refresca el estado cada 5 s.
  setInterval(updateWatchHint, 1000);
  setInterval(() => {
    const vigila = study && study.watch && study.watch.active;
    // En el servidor, el turno en la cola depende también de los estudios de los demás.
    const espera = SERVIDOR && study && (study.series || []).some((s) => s.status === "en_cola");
    if (motorOk && (vigila || espera) && !document.hidden) refresh().catch(() => {});
  }, 5000);
})();
