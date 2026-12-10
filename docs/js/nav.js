// nav.js — la barra de navegación de todas las páginas, en un solo lugar.
// Se carga con <script src="js/nav.js"></script> donde va la barra: se reemplaza a sí mismo (sin parpadeo) y marca
// la página actual. Para agregar una sección, se agrega aquí.
(function () {
  "use strict";
  // ¿La página la sirvió el motor en modo servidor? La marca la pone el motor al iniciar sesión (engine/app/auth.py)
  // con su host: en GitHub Pages o en otro puerto de este equipo no coincide. <html data-motor="servidor"> muestra u
  // oculta lo que lleva data-solo="servidor" | "local".
  const marca = document.cookie.split("; ").find((c) => c.startsWith("fmri_servidor="));
  const servidor = !!marca && marca.slice("fmri_servidor=".length) === location.host;
  if (servidor) document.documentElement.dataset.motor = "servidor";

  const LINKS = [
    ["nueva-sesion.html", "Sesión clínica"],
    ["investigacion.html", "Investigación"],
    ["procesamiento.html", "Procesamiento"],
    ["guias.html", "Guías"],
  ];
  const here = location.pathname.split("/").pop() || "index.html";
  const cur = (href) => (href === here ? ' aria-current="page"' : "");
  // Sin HTTPS el navegador no guarda los videos: para presentar al paciente conviene la página publicada.
  const estimulos = ["nueva-sesion.html", "investigacion.html"].includes(here);
  const extra = !servidor ? "" : `
      <span class="nav-fin">${estimulos && !window.isSecureContext
        ? '<a class="nav-aviso" href="https://fiatimago.github.io/fmri-copilot/" title="Desde el servidor los videos dependen de la red en cada sesión">Con paciente, usa la página publicada</a>' : ""}
        <button type="button" class="btn-ghost btn-sm" id="btn-salir">Cerrar sesión</button></span>`;
  const html = `<nav class="navbar" aria-label="Principal">
    <div class="nav-left">
      <a href="index.html" class="nav-brand"${cur("index.html")}>
        <img src="assets/logo-128.png" alt="" class="nav-logo" width="28" height="28">
        <span class="nav-brand-text">fMRI Copilot</span>
      </a>
      ${LINKS.map(([href, label]) => `<a href="${href}" class="nav-link${href === here ? " active" : ""}"${cur(href)}>${label}</a>`).join("\n      ")}${extra}
    </div>
  </nav>`;
  const me = document.currentScript;
  if (me) me.insertAdjacentHTML("beforebegin", html);
  const salir = document.getElementById("btn-salir");
  if (salir) salir.addEventListener("click", async () => {
    try {
      const r = await fetch("/logout", { method: "POST" });
      if (r.ok || r.status === 401) location.href = "/login.html";
      else throw new Error();
    } catch (e) {
      salir.textContent = "No se pudo cerrar";
    }
  });
})();
