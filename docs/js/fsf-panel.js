// fsf-panel.js — Panel "Diseño FEAT (.fsf)" de Investigación.
// Toma la tarea configurada en el constructor (bloques y duración), pide TR, volúmenes a
// descartar y, en motor, la mano; muestra el resumen y descarga el .fsf generado desde la
// plantilla institucional (docs/data/fsf/). La lógica vive en fsf.js (con tests en tests/).
(function () {
  "use strict";

  const panel = document.getElementById("fsf-panel");
  const summary = document.getElementById("fsf-summary");
  if (!panel || !window.FsfGen) return;

  const templateCache = {};
  let config = null;

  panel.innerHTML = `
    <p class="hint" id="fsf-empty">Elige una tarea en «Configurar tarea»: el diseño usa sus bloques y su duración.</p>
    <div id="fsf-form" hidden>
      <div class="params-grid">
        <div class="tasks-dropdown">
          <label class="field-label" for="fsf-tr">TR (s)</label>
          <input type="number" id="fsf-tr" value="2" min="0.1" step="0.1">
        </div>
        <div class="tasks-dropdown">
          <label class="field-label" for="fsf-ndelete">Volúmenes a descartar</label>
          <input type="number" id="fsf-ndelete" value="0" min="0" step="1">
        </div>
      </div>
      <div class="segmented" id="fsf-hand-row" hidden>
        <span class="language-label" id="fsf-hand-lbl">Mano</span>
        <div class="segmented-options" role="group" aria-labelledby="fsf-hand-lbl">
          <button type="button" class="seg-btn active" data-hand="der" aria-pressed="true">Derecha</button>
          <button type="button" class="seg-btn" data-hand="izq" aria-pressed="false">Izquierda</button>
        </div>
      </div>
      <p class="hint">Volúmenes a descartar: déjalo en 0 salvo que el 4D conserve los volúmenes iniciales de
        estabilización (con la BOLD de fMRIPrep, 0).</p>
      <dl class="fsf-resumen" id="fsf-resumen"></dl>
      <div id="fsf-msgs"></div>
      <button type="button" class="btn-primary" id="fsf-download" disabled>
        ${UI.icon("download")} Descargar .fsf</button>
      <p class="hint">Se parte de la plantilla institucional y solo cambian TR, volúmenes, tiempos del bloque,
        carpeta de salida (código de la tarea) y el marcador <code>RUTA_AL_BOLD_4D</code>, que se reemplaza al
        cargar los datos en FEAT (o lo llena el motor local).</p>
    </div>`;

  const $ = (id) => document.getElementById(id);
  const handButtons = panel.querySelectorAll("#fsf-hand-row .seg-btn");
  let hand = "der";

  handButtons.forEach((b) =>
    b.addEventListener("click", () => {
      hand = b.dataset.hand;
      UI.setPressed(handButtons, b);
      render();
    })
  );
  ["fsf-tr", "fsf-ndelete"].forEach((id) => $(id).addEventListener("input", render));

  document.addEventListener("investigacion:config", (e) => {
    config = e.detail;
    render();
  });

  function design() {
    if (!config) return null;
    return FsfGen.computeDesign({
      taskId: config.taskId,
      hand,
      numBlocks: config.numBlocks,
      blockSeconds: config.blockSeconds,
      tr: Number($("fsf-tr").value),
      ndelete: $("fsf-ndelete").value === "" ? 0 : Number($("fsf-ndelete").value),
    });
  }

  function clock(s) {
    const t = Math.round(s);
    return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
  }

  function render() {
    $("fsf-empty").hidden = !!config;
    $("fsf-form").hidden = !config;
    if (!config) {
      summary.textContent = "";
      return;
    }
    $("fsf-hand-row").hidden = config.taskId !== "muni";
    const d = design();
    const rows = [
      ["Código", d.code || "—"],
      ["Plantilla", d.template ? d.template.file : "—"],
      ["Volúmenes", d.npts != null ? d.npts : "—"],
      ["Por bloque", d.volsPerBlock != null && Number.isInteger(d.volsPerBlock) ? `${d.volsPerBlock} vol` : "—"],
      ["Duración", d.npts != null ? clock(d.totalSeconds) : "—"],
    ];
    $("fsf-resumen").innerHTML = rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
    const msgs = [];
    if (!config.valid) msgs.push(["error", "Corrige primero la configuración de la tarea (bloques, duración)."]);
    d.errors.forEach((m) => msgs.push(["error", m]));
    d.warnings.forEach((m) => msgs.push(["espera", m]));
    $("fsf-msgs").innerHTML = msgs
      .map(([tipo, m]) => `<div class="aviso" data-tipo="${tipo}">${UI.icon(tipo === "error" ? "alert" : "info")}<span>${m}</span></div>`)
      .join("");
    const ok = d.ok && config.valid;
    $("fsf-download").disabled = !ok;
    summary.textContent = ok ? `${d.code} · ${d.npts} vol` : "revisar";
  }

  async function templateText(file) {
    if (!templateCache[file]) {
      const r = await fetch(`data/fsf/${file}`, { cache: "no-cache" });
      if (!r.ok) throw new Error(`No se pudo leer data/fsf/${file} (${r.status})`);
      templateCache[file] = await r.text();
    }
    return templateCache[file];
  }

  $("fsf-download").addEventListener("click", async () => {
    const d = design();
    if (!d || !d.ok) return;
    try {
      const text = FsfGen.buildFsf(await templateText(d.template.file), d);
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = FsfGen.fileName(d);
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      UI.toast(`Se descargó ${a.download}.`);
    } catch (err) {
      UI.toast(err.message);
    }
  });

  render();
})();
