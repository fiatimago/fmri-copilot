// ui.js — piezas de interfaz compartidas por las consolas (sin dependencias).
// Íconos del sprite, sellos de estado, avisos con "Deshacer" y botones con aria-pressed.
(function () {
  "use strict";

  const SPRITE = "assets/icons.svg";

  function icon(name, extraClass = "") {
    return `<svg class="icon ${extraClass}" aria-hidden="true" focusable="false"><use href="${SPRITE}#${name}"/></svg>`;
  }

  // Sello de estado: estado ∈ curso | espera | pausa | ok | error | info | apagado
  function setSello(el, estado, texto, lleno = false) {
    if (!el) return;
    el.dataset.estado = estado;
    el.classList.toggle("lleno", lleno);
    el.textContent = texto;
  }

  // Grupo de botones excluyentes: marca el activo con .active y aria-pressed.
  function setPressed(buttons, active) {
    buttons.forEach((b) => {
      const on = b === active;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  // Un clic con el ratón deja el foco en el botón; se quita para que la barra
  // espaciadora siga controlando la reproducción. Con teclado (detail === 0)
  // el foco se queda donde está.
  function releaseMouseFocus(event, el) {
    if (event && event.detail > 0 && el) el.blur();
  }

  // Avisos breves abajo a la derecha. action: { label, onClick }
  let host = null;
  function toast(message, { action = null, timeout = 7000 } = {}) {
    if (!host) {
      host = document.createElement("div");
      host.className = "toasts";
      host.setAttribute("role", "status");
      host.setAttribute("aria-live", "polite");
      document.body.appendChild(host);
    }
    const el = document.createElement("div");
    el.className = "toast";
    const text = document.createElement("span");
    text.textContent = message;
    el.appendChild(text);
    let timer = null;
    const close = () => {
      clearTimeout(timer);
      el.remove();
    };
    if (action) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn-ghost";
      b.textContent = action.label;
      b.addEventListener("click", () => {
        close();
        action.onClick();
      });
      el.appendChild(b);
    }
    host.appendChild(el);
    timer = setTimeout(close, timeout);
    return close;
  }

  // Conserva el foco de teclado cuando una lista se vuelve a dibujar:
  // antes de redibujar se guarda qué control (data-focus-key) tenía el foco.
  function captureFocus(container) {
    const a = document.activeElement;
    if (!a || !container.contains(a)) return null;
    return a.dataset.focusKey || null;
  }

  function restoreFocus(container, key) {
    if (!key) return;
    let el = container.querySelector(`[data-focus-key="${CSS.escape(key)}"]`);
    if (el && el.disabled) {
      // si el mismo botón quedó deshabilitado (p. ej. ▲ en la primera fila), se busca su hermano
      const sib = key.replace(/:(up|down)$/, (m, d) => (d === "up" ? ":down" : ":up"));
      el = container.querySelector(`[data-focus-key="${CSS.escape(sib)}"]`);
    }
    if (el && !el.disabled) el.focus();
  }

  function clock(totalSeconds) {
    if (!(totalSeconds >= 0) || !Number.isFinite(totalSeconds)) return "–:––";
    const t = Math.floor(totalSeconds);
    return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
  }

  window.UI = { icon, setSello, setPressed, releaseMouseFocus, toast, captureFocus, restoreFocus, clock };
})();
