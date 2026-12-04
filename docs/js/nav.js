// nav.js — la barra de navegación de todas las páginas, en un solo lugar.
// Se carga con <script src="js/nav.js"></script> donde va la barra: se reemplaza a sí mismo (sin parpadeo) y marca
// la página actual. Para agregar una sección, se agrega aquí.
(function () {
  "use strict";
  const LINKS = [
    ["nueva-sesion.html", "Sesión clínica"],
    ["investigacion.html", "Investigación"],
    ["procesamiento.html", "Procesamiento"],
    ["guias.html", "Guías"],
  ];
  const here = location.pathname.split("/").pop() || "index.html";
  const cur = (href) => (href === here ? ' aria-current="page"' : "");
  const html = `<nav class="navbar" aria-label="Principal">
    <div class="nav-left">
      <a href="index.html" class="nav-brand"${cur("index.html")}>
        <img src="assets/logo-128.png" alt="" class="nav-logo" width="28" height="28">
        <span class="nav-brand-text">fMRI Copilot</span>
      </a>
      ${LINKS.map(([href, label]) => `<a href="${href}" class="nav-link${href === here ? " active" : ""}"${cur(href)}>${label}</a>`).join("\n      ")}
    </div>
  </nav>`;
  const me = document.currentScript;
  if (me) me.insertAdjacentHTML("beforebegin", html);
})();
