// segundo-plano.js — el video del paciente sigue aunque la consola quede oculta.
// Lo usan session.js (Sesión clínica) e investigacion.js (videos explicativos).
//
// El reproductor de la consola manda: cuando se pausa, la pantalla del paciente también se pausa.
// Pero Chrome pausa por su cuenta los videos sin sonido de una pestaña oculta (otra ventana encima,
// otro programa, la consola minimizada). Esa pausa no es del técnico y no debe llegar al paciente.
//
// Mientras la consola está oculta:
//   - la pausa del navegador se ignora (la pantalla del paciente sigue reproduciendo sola);
//   - el tiempo se lleva con el reloj del sistema, y el final del video se avisa a tiempo con un
//     temporizador en un Web Worker, al que el navegador no frena en segundo plano;
//   - al volver, el reproductor de la consola salta al punto en que va el paciente y sigue.
(function () {
  "use strict";

  window.KeepPlaying = function KeepPlaying(video, { onEnded }) {
    let held = null; // { pos, wall, dur } desde que el navegador pausó la consola oculta
    let resyncing = false;
    let fallbackId = null;
    let worker = null;
    try {
      const src = "let id=null;onmessage=(e)=>{clearTimeout(id);if(e.data>=0)id=setTimeout(()=>postMessage(0),e.data);};";
      worker = new Worker(URL.createObjectURL(new Blob([src], { type: "text/javascript" })));
      worker.onmessage = finish;
    } catch (err) {
      console.warn("Sin Web Worker: el final del video oculto puede avisarse con retraso.", err);
      worker = null;
    }

    function arm(ms) {
      if (worker) worker.postMessage(ms);
      else fallbackId = setTimeout(finish, ms);
    }

    function disarm() {
      if (worker) worker.postMessage(-1);
      clearTimeout(fallbackId);
      fallbackId = null;
    }

    function position() {
      if (!held) return video.currentTime;
      const t = held.pos + (performance.now() - held.wall) / 1000;
      return Number.isFinite(held.dur) ? Math.min(t, held.dur) : t;
    }

    function finish() {
      if (!held) return;
      held = null;
      disarm();
      onEnded();
    }

    // Llamar al principio del manejador de "pause". true = la pausó el navegador (consola oculta):
    // no se debe avisar a la pantalla del paciente ni anotar en el reporte.
    function holdIfHidden() {
      if (!document.hidden || video.ended || held) return !!held;
      held = { pos: video.currentTime, wall: performance.now(), dur: video.duration };
      if (Number.isFinite(held.dur)) arm(Math.max(0, (held.dur - held.pos) * 1000));
      return true;
    }

    document.addEventListener("visibilitychange", () => {
      if (document.hidden || !held) return;
      const pos = position();
      if (Number.isFinite(held.dur) && pos >= held.dur - 0.05) {
        finish();
        return;
      }
      held = null;
      disarm();
      resyncing = true; // este salto lo hace la consola para alcanzar al paciente: no forzarlo allá
      video.currentTime = pos;
      video.play().catch((err) => console.error("No se pudo reanudar al volver:", err));
    });

    return {
      holdIfHidden,
      isHeld: () => !!held,
      position,
      // true si el último "seeked" fue el salto de reanudación (la pantalla del paciente ya va ahí).
      consumeResync() {
        const r = resyncing;
        resyncing = false;
        return r;
      },
      // Al cargar otro video o detener: se olvida la espera.
      release() {
        held = null;
        resyncing = false;
        disarm();
      },
    };
  };
})();
