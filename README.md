# fMRI Copilot

Herramienta web para presentar, desde el computador de la sala de control del resonador, los paradigmas que el paciente realiza durante un estudio de resonancia magnética funcional (fMRI): videos explicativos, videos de las tareas y secuencias de imágenes por bloques. Genera el diseño FEAT (.fsf) de cada tarea, procesa el estudio en el mismo equipo con un **motor local** (FEAT, o fMRIPrep + FEAT) e incluye las guías del equipo para preparar el entorno, entrevistar al paciente, validar en el equipo y procesar los estudios.

Reemplaza el flujo de transportar un computador hasta el resonador: todo corre en el navegador del equipo ya instalado en la sala.

Publicada en: **https://fiatimago.github.io/fmri-copilot/**

![Status](https://img.shields.io/badge/status-en%20desarrollo-yellow)

---

## Alcance y limitaciones

- Es una **herramienta interna de presentación de estímulos y apoyo al procesamiento**. No es un dispositivo médico ni software de diagnóstico.
- El sitio no guarda datos de pacientes. El **motor local** procesa los estudios en el mismo equipo (escucha solo en `127.0.0.1`) y guarda sus archivos fuera del repositorio; nada sale del equipo. En el **modo servidor** (opcional), los estudios se suben al servidor donde corre el motor.
- **El inicio de cada tarea es manual** (botón ▶ o barra espaciadora). No se sincroniza con el pulso de disparo del resonador.
- **Si se pausa una tarea durante la adquisición, sus tiempos dejan de coincidir con el diseño del análisis** (archivo `.fsf` de FEAT). El reporte de la sesión deja constancia de cada pausa con la hora y el segundo del paradigma en que ocurrió.

---

## Páginas

| Página | Para qué sirve |
|---|---|
| **Inicio** (`index.html`) | Lanzador de las cuatro secciones. |
| **Sesión clínica** (`nueva-sesion.html`) | Arma y reproduce la secuencia clínica de paradigmas en video. |
| **Investigación** (`investigacion.html`) | Arma y reproduce paradigmas como secuencias de imágenes por bloques, con número de bloques, duración y estímulos por bloque configurables. Genera el diseño FEAT (`.fsf`) de cada tarea. |
| **Procesamiento** (`procesamiento.html`) | Habla con el motor local: arrastras el estudio, revisas las series y el motor corre FEAT (modo rápido) o fMRIPrep + FEAT (modo completo), con progreso en vivo, visor del mapa y control de movimiento. |
| **Pantalla del paciente** (`pantalla.html`) | Ventana sin controles (ni cursor) que muestra al paciente lo mismo que la ventana de control. Se abre desde Sesión clínica e Investigación. |
| **Guías** (`guias.html`) | Guías del equipo, escritas en markdown: instalación del entorno, entrevista al paciente, validación en el equipo, procesamiento fMRI y procesamiento automático. |

---

## Características

### Diseño
- **Tema oscuro y sobrio** pensado para la sala de control con poca luz, con la paleta institucional: fondo petróleo profundo, texto marfil y oro solo para lo que está sonando ahora y la acción principal. Cada modo tiene su color en la navegación (Sesión oro, Investigación lavanda, Procesamiento cielo, Guías lima). Botones de pastilla compactos y tipografía Atkinson Hyperlegible Next y Mono (autoalojada).
- **Consolas en tres columnas:** a la izquierda los parámetros y la secuencia (la tarea actual en oro, las completadas en verde; subir, bajar y quitar aparecen al pasar por la fila); al centro el estado, el reloj, lo que ve el paciente y los controles; a la derecha el guion de la tarea actual (en Investigación: configurar tarea y diseño FEAT).
- **Íconos incrustados** (`js/icons.js`): se ven aunque la página se abra con doble clic, sin servidor.
- **Estado de la tarea:** una etiqueta dice si está *lista*, *en curso*, *pausada*, *en espera* (pantalla negra) o *completa*.
- Navegación por teclado y foco visible. Todo funciona sin conexión: no hay CDNs.

### Sesión clínica e Investigación
- **Secuencia de tareas:** se agregan con **+** (o arrastrándolas, en Sesión clínica) y se reordenan con ▲▼. Al armar la secuencia se carga la primera tarea de la lista. En Investigación, mientras la sesión no haya empezado, el escenario sigue a la primera aunque se reordene la lista.
- **Idioma (Español/English), lateralidad (diestro/zurdo) y videos explicativos** activables. La lateralidad solo cambia el explicativo de MENV.
- **Controles:** Anterior, ▶/⏸ y Siguiente, más la **barra espaciadora**. Todo lo que se reproduce arranca siempre con ▶. Si un botón tiene el foco por teclado, Espacio pulsa ese botón; con el ratón, la barra espaciadora siempre controla la reproducción, salvo en las pantallas negras, donde se avanza con el botón o Enter. En las pantallas negras, **Enter** pulsa "Continuar a la tarea" o "Siguiente tarea".
- **Quitar una tarea** muestra un aviso con **Deshacer**.
- **Pantallas negras entre momentos:**
  - al terminar el explicativo, la tarea queda en pausa detrás de **"Continuar a la tarea"**;
  - al terminar la tarea, aparece **"Siguiente tarea"**.
- **Bloqueo:** la tarea que se está reproduciendo no se puede mover ni quitar.
- **Pantalla del paciente:** se sincroniza por `BroadcastChannel`, va silenciada (el audio sale de la ventana de control) y se pone en negro en las pausas y si se cierra la ventana de control.
- **Videos sin conexión:** al agregar una tarea, sus videos se descargan completos al navegador y quedan guardados para las siguientes sesiones. Cada tarea muestra "listo sin conexión" cuando su video está descargado.
- **Reporte de la sesión (.txt):** incluye la configuración, la secuencia programada y el registro de lo que realmente pasó: hora de inicio y fin de cada video o secuencia, tiempo efectivo, pausas y si terminó completo o se interrumpió.
- **Protección de la sesión:** mientras haya una sesión armada, los enlaces de la barra se abren en otra pestaña y el navegador pide confirmación antes de recargar o cerrar.

### Solo en Sesión clínica
- **Todo en una pantalla:** al centro la tarea actual (nombre, mano, explicativo o tarea y posición), el reloj, el reproductor y los controles; a los lados, con su propio scroll, **Parámetros** y **Secuencia** (izquierda) y **Guion** (derecha). Cada panel plegable recuerda si quedó abierto o plegado.
- **Tareas repetibles:** la misma tarea puede agregarse varias veces (#1, #2…). El explicativo va solo en la primera; en las repeticiones se puede activar con el botón **Explicativo** de la fila.
- **Mano en la tarea motora:** cada tarea motora tiene su selector Der./Izq. (la segunda se propone con la mano que falta). El video es el mismo; cambian el guion y el reporte.
- **Guion al paciente:** el texto de la tarea cargada, tomado de `docs/guias/entrevista_paciente.md` (la entrevista inicial está en la guía de Guías). Dice la mano elegida en motor y muestra la versión diestro o zurdo de MENV. Las **activaciones esperadas** van en una sección plegada. En English no se muestra, porque todavía no hay guion en inglés.
- **Indicador de la pantalla del paciente:** "conectada" o "no abierta" (también en Investigación).
- **Tareas auditivas** (ícono de audífonos), para pacientes que no pueden ver la pantalla: lenguaje historia, lenguaje visoverbal y memoria episódica verbal en audio. Van en su propio grupo de botones, debajo de las visuales, y se pueden combinar con ellas en la misma secuencia. En la secuencia, la tarea actual y el reporte se marcan como auditivas. Por ahora solo existen en español.
- **Videos pendientes de subir:** si una tarea está en `tasks.json` pero su video todavía no está en `docs/videos/`, su botón aparece deshabilitado ("video pendiente de subir"). Si lo que falta es el explicativo, la tarea se carga sin él. Al subir el archivo, la tarea se habilita sola.

### Solo en Investigación
- **Configuración por tarea:** número de bloques (par, al menos 6: pares reposo/activación), duración de cada bloque y estímulos por bloque. Si algo no cuadra, "Agregar" se deshabilita y dice por qué. Si se piden más imágenes de las que hay, se repiten en orden (loop) o aleatorizadas (random), sin mezclar reposo con activación.
- **El reporte incluye el detalle de imágenes por bloque** en el orden mostrado y el vector de clasificación de cada una: 0 = el paciente permanece quieto, 1 = el paciente mueve el dedo.
- **El reloj de la secuencia corre en un Web Worker**, así que la secuencia sigue a tiempo aunque la ventana de control quede oculta o tapada.
- **Diseño FEAT (.fsf):** el panel toma la tarea configurada (bloques y duración), el TR y los volúmenes a descartar (y la mano, en motor) y descarga el `.fsf` partiendo de la plantilla institucional (`docs/data/fsf/100x20.fsf` o `150x30.fsf`). Solo cambian TR, volúmenes, volúmenes descartados, tiempos del bloque, carpeta de salida con el código de la tarea (MOTOR_DER, MOTOR_IZQ, MENV, MEV, LH, LVV) y `feat_files(1)`, que queda como el marcador `RUTA_AL_BOLD_4D`. Valida que los volúmenes sean enteros y coherentes con el TR, y muestra el resumen antes de descargar.

### Solo en Procesamiento
- **Motor local:** detecta si el motor responde en `http://127.0.0.1:8765` y, si no, explica cómo iniciarlo.
- **Datos:** se arrastra la carpeta del estudio (o se eligen archivos), o se indica una carpeta que ya está en el equipo para no copiarla. Los DICOM se convierten con dcm2niix.
- **Series detectadas:** BOLD (cruda o preprocesada en MNI), anatómica y confounds, con la tarea y el diseño propuestos. Si el diseño no da los volúmenes de la serie, no deja procesar.
- **Modo rápido:** BOLD preprocesada + confounds (`fmri-confounds-extract`) → FEAT. Con BOLD sin preprocesar corre la validación en caliente (FEAT sin confounds).
- **Modo completo:** DICOM/NIfTI → BIDS → fMRIPrep (paso 8A de la guía) → confounds → FEAT. Con lesión no aplica: la página explica el paso ANTs manual.
- **Progreso en vivo** por etapa, con tiempos y el registro de comandos; se puede cancelar.
- **Avance del estudio:** una franja de 7 pasos (motor, series, T1, plantillas, FEAT, alineación, revisión) dice qué falta y qué hacer. Cada requisito del motor que falta se abre con la explicación y un comando para copiar.
- **Resultados:** visor propio (`js/visor.js`, en canvas) con tres cortes en convención radiológica, el mapa z de FEAT en jet desde el umbral sobre el MNI, la T1 o la BOLD; umbral, opacidad y "solo clústeres" en vivo, **índice de lateralidad** (LI = (I − D)/(I + D) en MNI) que se recalcula al mover el umbral, y el área de los atlas de FSL bajo el cursor. Además: gráfica de movimiento frente al corte de 1,5 mm, enlace al reporte de FEAT y botón para **borrar el estudio** del equipo.
- **Paradigma del DICOM:** en los Siemens se lee el paradigma del protocolo (reposo/tarea) y se compara con el diseño de la plantilla; si no coincide, la serie pasa a **Revisar** (solo avisa, FEAT no cambia).
- **Exportar a DICOM:** por serie, el mapa fusionado sobre la T1 como serie Secondary Capture RGB con la geometría y los datos del estudio de la T1 original, para Horos o el PACS (un `.zip`).
- **Informe borrador:** un `.txt` con Técnica / Hallazgos / Opinión armado con el control de calidad, el paradigma, el LI y los clústeres con su área de Brodmann; lo que decide el radiólogo queda como `[completar]`.

---

## Cómo usarlo en la sala

1. Entra a **Sesión clínica** (o **Investigación**) y elige idioma, lateralidad y si van los videos explicativos.
2. Agrega las tareas y ordénalas. **Espera a que todas marquen "listo sin conexión"** antes de empezar.
3. Haz clic en **Pantalla del paciente**, arrastra esa ventana al monitor del paciente y ponla en pantalla completa con **F11**.
4. Reproduce el explicativo con **▶**. Al terminar, haz clic en **Continuar a la tarea** y, cuando el paciente y el resonador estén listos, arranca la tarea con **▶**.
5. Al terminar la tarea, haz clic en **Siguiente tarea** y repite.
6. **Descarga el reporte antes de cerrar la página:** el registro solo vive mientras la página está abierta.

---

## Stack técnico

Intencionalmente simple: **HTML, CSS y JavaScript puro**, sin frameworks ni build steps, alojado como sitio estático en **GitHub Pages** (carpeta `docs/`). Cada sección es un archivo HTML real con su propia URL.

| Pieza | Tecnología |
|---|---|
| Reproducción de video | Elemento `<video>` del navegador, con archivos propios en `docs/videos/` |
| Descarga previa y caché de videos | Cache Storage del navegador (`js/video-cache.js`) |
| Pantalla del paciente | `BroadcastChannel` entre ventanas del mismo sitio |
| Reloj de Investigación | Web Worker |
| Guías | Markdown convertido por `docs/js/markdown.js` (propio, con tests) |
| Visor de resultados | `docs/js/visor.js` (propio: lee NIfTI con `DecompressionStream` y dibuja en canvas) |
| Tipografía | Atkinson Hyperlegible Next y Mono (OFL), en `docs/vendor/fonts/` |
| Generador .fsf | `docs/js/fsf.js` (navegador y Node), con tests en `tests/` |
| Motor local | Python con la biblioteca estándar (`http.server`) en `engine/`, más `pydicom` para exportar; corre en WSL Ubuntu con FSL, Docker (fMRIPrep) y el entorno conda `bioimg` |
| Hosting | GitHub Pages |

El sitio no usa CDNs ni librerías de terceros: lo único externo son las fuentes en `docs/vendor/fonts/`, así funciona sin conexión en la sala de control.

---

## Estructura del repositorio

```
fmri-copilot/
├── private/                      # Configuración sensible (ignorada por git, salvo .gitkeep)
├── docs/                         # Raíz servida por GitHub Pages
│   ├── index.html                # Inicio
│   ├── nueva-sesion.html         # Sesión clínica con videos
│   ├── investigacion.html        # Paradigmas por imágenes y diseño .fsf
│   ├── procesamiento.html        # Motor local: FEAT / fMRIPrep + FEAT
│   ├── pantalla.html             # Pantalla del paciente
│   ├── guias.html                # Visor de guías
│   ├── css/style.css             # Tokens y componentes del tema oscuro
│   ├── js/
│   │   ├── icons.js              # Sprite de íconos incrustado (funciona sin servidor)
│   │   ├── nav.js                # Barra de navegación de todas las páginas
│   │   ├── markdown.js           # Markdown → HTML para las guías
│   │   ├── visor.js              # Visor NIfTI (cortes, jet, lateralidad)
│   │   ├── ui.js                 # Íconos, sellos de estado, avisos (compartido)
│   │   ├── session.js            # Lógica de Sesión clínica
│   │   ├── guion.js              # Guion al paciente (lee la guía de entrevista)
│   │   ├── investigacion.js      # Lógica de Investigación
│   │   ├── fsf.js                # Generador de .fsf (también lo usan los tests)
│   │   ├── fsf-panel.js          # Panel "Diseño FEAT" de Investigación
│   │   ├── procesamiento.js      # Página Procesamiento
│   │   ├── pantalla.js           # Lógica de la pantalla del paciente
│   │   └── video-cache.js        # Descarga, caché y duración de los videos
│   ├── data/
│   │   ├── tasks.json            # Videos de cada tarea (idioma, lateralidad)
│   │   ├── investigacion-tasks.json  # Tareas por imágenes y sus etiquetas 0/1
│   │   └── fsf/                  # Plantillas institucionales 100x20.fsf y 150x30.fsf
│   ├── videos/                   # MP4 de tareas y explicativos
│   ├── images/<tarea>/           # Imágenes de las tareas de Investigación
│   ├── guias/
│   │   ├── guias.json            # Índice de las guías
│   │   ├── *.md                  # Contenido de cada guía
│   │   └── img/                  # Imágenes de las guías
│   ├── assets/                   # logo y favicon
│   ├── vendor/fonts/             # Fuentes (sin CDN)
│   └── version.json
├── engine/                       # Motor local (Python, WSL)
│   ├── app/                      # Servidor (web.py), API (main.py), series, pipeline, exportar e informe
│   ├── tests/                    # pytest
│   ├── start.sh / start.bat      # Iniciar el motor
│   └── .env.example              # Copiar a .env (ignorado) y ajustar rutas
├── tests/                        # Tests de .fsf, visor y markdown (node --test tests/)
├── .gitignore
└── README.md
```

**Barra de navegación:** la escribe `docs/js/nav.js` en cada página (`<script src="js/nav.js"></script>` donde va la barra). Para cambiar el logo, un enlace o el nombre de la herramienta, se cambia solo ese archivo.

---

## Mantener el contenido

### Agregar o reemplazar un video
1. El video debe ser **MP4 con video H.264 y audio AAC** (Chrome y Edge no reproducen WMV), pesar **menos de 100 MB** (límite de GitHub por archivo) y tener el índice al inicio del archivo (*faststart*). Para dejarlo así con ffmpeg, desde Ubuntu:
   ```bash
   # MP4 que ya está en H.264: solo mover el índice al inicio, sin recomprimir
   ffmpeg -i original.mp4 -c copy -movflags +faststart nuevo.mp4
   # WMV u otro formato: convertir a MP4
   ffmpeg -i original.wmv -vf "scale=trunc(iw/2)*2:trunc(ih/2)*2" -c:v libx264 -crf 20 -pix_fmt yuv420p -c:a aac -b:a 128k -movflags +faststart nuevo.mp4
   ```
2. Guárdalo en `docs/videos/` con el nombre `tarea_idioma[_lateralidad]_tipo.mp4`, por ejemplo `muni_es_tarea.mp4` o `menv_es_zurdo_explicativo.mp4`.
3. Pon su ruta en `docs/data/tasks.json`. La duración se lee del archivo, no hay que escribirla.
   ```json
   {
     "id": "muni",
     "title": "Tarea motora unilateral",
     "es": { "video": "videos/muni_es_tarea.mp4", "explainerVideo": "videos/muni_es_explicativo.mp4" },
     "en": { "video": "videos/muni_en_tarea.mp4", "explainerVideo": null }
   }
   ```
   `explainerVideo: null` significa que no hay explicativo en ese idioma: la tarea se carga directamente. Las tareas con variante por lateralidad (MENV) usan `"variants": { "diestro": {...}, "zurdo": {...} }`.
   `"video": null` significa que la tarea no existe en ese idioma: su botón aparece deshabilitado. `"modalidad": "auditiva"` pone la tarea en el grupo de tareas auditivas (por defecto es `"visual"`).
4. Sube **cada video en su versión final**: si después se reemplaza, git guarda también la versión anterior en el historial y el repo crece.

### Video del paradigma visual caleidoscopio
Tarea `vcal` (150x30): `docs/videos/vcal_es_tarea.mp4`; explicativo opcional `vcal_es_explicativo.mp4`. Solo en español.

### Videos de las tareas auditivas
Ya están configuradas en `tasks.json`; solo falta poner los archivos en `docs/videos/` con estos nombres (mismas reglas de formato de arriba):

| Tarea | Tarea | Explicativo |
|---|---|---|
| Lenguaje historia (audio) | `lh_aud_es_tarea.mp4` | `lh_aud_es_explicativo.mp4` |
| Lenguaje visoverbal (audio) | `lvv_aud_es_tarea.mp4` | `lvv_aud_es_explicativo.mp4` |
| Memoria episódica verbal (audio) | `mev_aud_es_tarea.mp4` | `mev_aud_es_explicativo.mp4` |

Lo que se vea en el video es lo que verá la pantalla del paciente (por ejemplo, pantalla negra o una cruz de fijación). El audio sale del computador de la sala de control, igual que en las tareas visuales. El guion de cada una va en `docs/guias/entrevista_paciente.md`, en las secciones `## Paradigma auditivo ...`.

### Imágenes de Investigación
- Ruta: `docs/images/<prefijo>/<prefijo>_b<N>_<r|a><i>[_<0|1>].png`. Los bloques impares (`b1`, `b3`…) son reposo (`r`) y los pares son activación (`a`). `i` es la posición de la imagen dentro del bloque, y el sufijo `_0`/`_1` es su etiqueta. `lh` no lleva etiqueta.
- `docs/data/investigacion-tasks.json` define cada tarea: `prefijo`, `duracionEstandarBloque` (segundos), `standardNumBlocks` (estándar clínico) y `bloques`, con los arreglos de etiquetas de `reposo` y `activacion`.
- El sitio es estático y **no puede descubrir archivos por sí solo**: el nombre de cada imagen tiene que coincidir con lo que dice el JSON. Si falta alguna, la página lo avisa al cargar la tarea y la consola del navegador (F12) indica cuál es.

### Guion de Sesión clínica
El guion sale de `docs/guias/entrevista_paciente.md`: para cambiar lo que dice, se edita esa guía. Cada tarea de `tasks.json` dice con qué título empieza su sección (`"guion": { "seccion": "Paradigma motor unilateral" }`), y MENV además qué subsección corresponde a cada lateralidad (`subseccionPorLateralidad`). En las tareas con `"manoSeleccionable": true`, el texto `derecha/izquierda` de la guía se reemplaza por la mano elegida. Si se cambia el título de una sección en la guía, hay que actualizarlo también en `tasks.json`.

### Agregar o editar una guía
1. Escribe o edita el `.md` en `docs/guias/` (las imágenes van en `docs/guias/img/`).
2. Si es una guía nueva, agrégala a `docs/guias/guias.json`:
   ```json
   { "id": "procesamiento", "grupo": "Después del estudio", "titulo": "Procesamiento fMRI",
     "archivo": "procesamiento_fmri.md", "version": "v2", "fecha": "2026-10" }
   ```
3. Al cambiar el contenido de una guía, sube su `version` y su `fecha`: es lo que aparece bajo el título.

---

## Correrlo en local

No se puede abrir con doble clic (`file://`), porque el navegador bloquea las lecturas de archivos con `fetch()`. Necesitas un servidor local:

**Opción A: VS Code con Live Server (recomendada).** Haz clic derecho sobre `docs/index.html` y elige **Open with Live Server**.

**Opción B: terminal con Python**
```bash
cd docs
python3 -m http.server 8000
```
Luego abre `http://localhost:8000`.

En local, el navegador puede no conservar los videos descargados de una sesión a otra. En GitHub Pages sí quedan guardados.

---

## Motor local (Procesamiento)

Requisitos: lo de la guía de instalación (WSL Ubuntu, FSL, Docker con `nipreps/fmriprep` y `bids/validator`, entorno conda `bioimg`, licencia de FreeSurfer). El motor carga el mismo entorno (`~/programas/config/entorno.sh`).

**Iniciar:** doble clic en `engine/start.bat` (Windows) o, en Ubuntu:

```bash
cd engine
./start.sh
```

La primera vez crea su entorno de Python en `~/.fmri-copilot/venv`. Escucha en `http://127.0.0.1:8765`; la página Procesamiento lo detecta sola. Deja la ventana abierta mientras procesas (`Ctrl+C` para apagarlo).

**Configurar:** copia `engine/.env.example` a `engine/.env` (ignorado por git) y ajusta rutas, núcleos y memoria. Los estudios se guardan en `~/fmri-copilot/estudios/` (fuera del repo; se cambia con `FMRI_DATA_DIR`).

**Seguridad (modo local):** solo escucha en `127.0.0.1` y solo acepta peticiones de `https://fiatimago.github.io` y `http://localhost:*` / `http://127.0.0.1:*`. La primera vez Chrome puede pedir permiso para que la página use la red local: hay que permitirlo.

### Modo servidor

Con `FMRI_MODE=servidor` en `engine/.env`, el motor corre en un servidor Linux y los PCs lo usan solo con el navegador: el mismo puerto entrega la página y la API, y todo pide **iniciar sesión**. Hace únicamente el modo rápido (sin fMRIPrep ni carpeta vigilada: las series se arrastran).

- **Encender y apagar:** `engine/server.sh start | stop | restart | status | logs`, sin `sudo`.
- **Usuarios:** en `.env`, con la clave en hash (`python -m app.hashpass`).
- **Seguridad:** solo atiende las direcciones de `FMRI_ALLOWED_HOSTS`, rechaza peticiones de otros sitios y frena los intentos fallidos. Es http sin cifrar: **solo datos anonimizados** hasta tener HTTPS y autorización.
- **Instalación:** guía **Instalación en el servidor** (en Guías).

La guía **Procesamiento automático** (en Guías) explica el uso paso a paso y las diferencias con la guía manual.

---

## Tests

```bash
# Generador .fsf, visor y markdown (Node 18+)
node --test tests/

# Motor (en WSL)
cd engine
~/.fmri-copilot/venv/bin/pip install -r requirements-dev.txt
~/.fmri-copilot/venv/bin/python -m pytest
```

---

## Flujo de trabajo (Git)

Este repo sigue **GitHub Flow**:

- `main` siempre es la versión estable y publicada.
- Todo cambio se hace en una rama descriptiva, `feature/lo-que-hace`, y entra a `main` por **Pull Request**.
- Después de fusionar, la rama se puede borrar o conservar. Si se conserva, hay que ponerla al día con `main` antes de volver a usarla.

```bash
git switch main
git pull origin main
git switch -c feature/nombre-descriptivo

# ... trabajar y hacer commits ...

git push -u origin feature/nombre-descriptivo
# abrir Pull Request en GitHub hacia main
```

### Trabajar desde varios computadores
- **Antes de editar, trae lo último** con `git pull` (o **Sync** en VS Code). Si dos computadores hacen commits sobre la misma rama sin traer los del otro, la rama diverge.
- Configura una vez en cada computador `git config pull.rebase false`, para que `git pull` pueda mezclar ramas divergentes.
- Revisa que el autor de los commits sea el correcto (`git config user.name` y `git config user.email`), sobre todo en equipos compartidos.

### Ver qué tiene una rama que `main` no tiene
```bash
git fetch origin
git log --oneline origin/main..origin/NOMBRE-RAMA
```
O en GitHub: `https://github.com/fiatimago/fmri-copilot/compare/main...NOMBRE-RAMA`

### Puntos de restauración
Antes de fusionar cambios grandes, se marca el estado anterior de `main` con un tag:

```bash
git fetch origin
git tag nombre-del-punto origin/main
git push origin nombre-del-punto
```

Para volver a ese punto:

```bash
git switch -c hotfix/restaurar nombre-del-punto
git push -u origin hotfix/restaurar
# abrir PR hacia main
```

| Tag | Estado que guarda |
|---|---|
| `esquema-una-pagina` | El sitio como una sola página con vistas ocultas por JavaScript, antes de dividirlo en páginas HTML reales |
| `antes-de-controles-nativos-yt` | Antes de pasar a los controles nativos de YouTube |
| `antes-de-idioma-en` | Antes de agregar el idioma inglés |
| `antes-de-videos-propios` | Antes de reemplazar YouTube por videos propios |
| `antes-de-guias` | Antes de agregar la página de guías |
| `pre-investigacion-merge`, `v0.1.0` | Tags anteriores del repo |

---

## Autores

Desarrollado por el equipo de imágenes diagnósticas (Fiat Imago) para uso interno.
