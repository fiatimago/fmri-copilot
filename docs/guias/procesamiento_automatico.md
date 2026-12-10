# Procesamiento automático con el motor local

## Para qué sirve esta guía

La página **Procesamiento** hace en este equipo, sin pegar comandos, lo mismo que la [Guía de procesamiento fMRI](#procesamiento) y la [Guía de validación](#validacion):

- **En caliente (mientras el paciente está en el equipo):** vigila la carpeta donde exportas las series de syngo.via, separa cada serie, corre FEAT con la plantilla institucional (100x20 o 150x30) y muestra el mapa, el movimiento y si la señal siguió la tarea.
- **Procesamiento completo:** con todas las BOLD procesables, BIDS → fMRIPrep (paso 8A) → confounds → FEAT.

Los datos **no salen del equipo**: el motor corre en Ubuntu (WSL) y solo escucha en `127.0.0.1`.

> **Esto no reemplaza la revisión.** El reporte de FEAT, el control de movimiento y la conversión a DICOM (paso 11 de la guía de procesamiento) siguen siendo responsabilidad de quien procesa.

---

## Antes de empezar (una sola vez por equipo)

El motor usa lo que ya instalaste con la [Guía de instalación](#instalacion): FSL, Docker con las imágenes `nipreps/fmriprep` y `bids/validator`, el entorno `bioimg` (dcm2niix y `fmri-confounds-extract`) y la licencia de FreeSurfer en `~/license.txt`. Carga el mismo entorno de la guía (`~/programas/config/entorno.sh`).

Si algo está en otra ruta, copia la configuración de ejemplo y edítala:

```bash
cd ~/ruta/al/repo/fmri-copilot/engine
cp .env.example .env
nano .env
```

Lo más común de ajustar:

| Variable | Para qué |
|---|---|
| `FMRI_DATA_DIR` | Dónde guarda el motor cada estudio. Por defecto `~/fmri-copilot/estudios`. |
| `FMRI_CONDA_SH` | Script de conda (`.../miniconda3/etc/profile.d/conda.sh`). |
| `FMRI_FMRIPREP_NCPUS` y `FMRI_FMRIPREP_MEM` | Núcleos y memoria (MB) para fMRIPrep. |
| `FMRI_LICENSE_PATH` | Licencia de FreeSurfer. |

`engine/.env` no se sube a git.

---

## Paso 1 — Iniciar el motor

**Desde Windows:** abre la carpeta `engine` del repositorio y haz doble clic en **`start.bat`**.

**Desde Ubuntu:**

```bash
cd ~/ruta/al/repo/fmri-copilot/engine
./start.sh
```

La primera vez crea su entorno de Python (un par de minutos). Cuando diga `Motor de fMRI Copilot en http://127.0.0.1:8765`, está listo. **Deja esa ventana abierta** mientras proceses; para apagarlo, `Ctrl+C` (se cierra en unos segundos).

Abre la página **Procesamiento**. Arriba debe decir **Conectado** y cada herramienta **listo**. Si Chrome pregunta si la página puede conectarse a dispositivos de tu red local, responde **Permitir**: es la forma en que la página habla con el motor de este mismo equipo.

---

## Paso 2 — Vigilar la carpeta de exportación

Esta es la validación en caliente de la [Guía de validación](#validacion), pero sin terminal: cada serie se procesa sola apenas llega, mientras el paciente sigue en el equipo.

1. Abre **Nuevo estudio** y escribe una **etiqueta**. Usa un código, **no el nombre del paciente**.
2. En **Carpeta de exportación de syngo.via** pega la ruta donde exportas las series (la misma del paso 0 de la guía de validación, `C:\Users\TU_USUARIO\Documents\estudios\fmri\NAME\validacion`) y pulsa **Vigilar**.
3. Desde syngo.via exporta cada serie a esa carpeta **a medida que se adquiere**: la T1 y cada BOLD. No hace falta separarlas en carpetas: el motor las separa solo.

El sello **Vigilando** dice cuándo revisó la carpeta por última vez. El motor nunca escribe ni borra nada en esa carpeta.

> **También puedes arrastrar** series o carpetas a la zona punteada (por ejemplo, si exportaste a otra parte o si traes la BOLD de fMRIPrep con sus confounds). Entran por el mismo camino.

### Qué hace el motor con cada serie

1. **Espera a que termine de llegar.** Lee solo la cabecera DICOM de cada archivo (número y descripción de la serie, sin el nombre del paciente). Cuando pasan 15 segundos sin archivos nuevos de esa serie, la da por completa.
2. **La separa** en su propia carpeta: `series/S07_ep2d_bold_motor_mano_derecha/`.
3. **La convierte** con dcm2niix, con los mismos parámetros de la guía de validación.
4. **Reconoce la tarea** por el nombre de la serie y **elige la plantilla** por el número de volúmenes (tabla 3.1 de la guía de validación): 100 → `100x20.fsf`, 150 → `150x30.fsf`, 60 → `100x20.fsf` con 6 bloques.
5. **Corre FEAT** con la plantilla institucional. El resultado sobre la BOLD está listo en cerca de 1 minuto.
6. **Alinea** el mapa a la T1 del paciente y al MNI152 (ver "Diferencias con la guía manual"). Con la T1, esto toma unos segundos por tarea.

Las series que ya se procesaron **no se repiten**. Si llega una serie nueva mientras corre FEAT, espera su turno.

---

## Paso 3 — Revisar las series

La tabla **Series** muestra cada serie con su estado: *Llegando → En cola → Convirtiendo → FEAT → Alineando → Lista*. Cuando una BOLD está lista, el estado pasa a su veredicto: **Sirve**, **Revisar** o **Repetir**.

- **Plantilla:** por omisión es **Automática**, por el número de volúmenes: 100 → 100x20, 150 → 150x30, 60 → 100x20 con 6 bloques. En el menú de la fila se puede elegir otra plantilla a mano (por ejemplo, si la serie tiene otro número de volúmenes): FEAT vuelve a correr con esa plantilla, sin otros cambios. El TR tiene que ser 2 s (guía de validación, paso 3.4).
- **Sin T1 3D:** si el estudio no tiene MPRAGE (por ejemplo, solo una T1 TSE en 2D, con cortes gruesos, que no sirve para alinear), cada mapa se lleva directo de la BOLD al MNI152 con 12 grados de libertad, como hace FEAT sin imagen estructural. Así igual hay vista MNI, atlas, lateralidad e informe, con ubicación aproximada; no hay vista Anatómica ni exportación a DICOM. Si después llega una T1 3D, todo se vuelve a alinear con ella.
- **Tipo:** BOLD o Anatómica. La tarea se lee en el nombre de la serie; todas las BOLD se procesan, estén o no en la guía (grasping, finger tapping…). Internamente, la carpeta de FEAT lleva el código de la guía si el nombre lo trae (MOTOR_DER, LH…) o, si no, el nombre de la serie.
- **Varias series de la misma tarea:** se procesan todas y cada una tiene su pestaña en Resultados. Nada se descarta.
- **Error o detenida:** pulsa el botón de reintentar de la fila. **Detener** (arriba a la derecha) para lo que esté corriendo de este estudio.
- **Paradigma distinto:** en los Siemens, el motor lee el paradigma guardado en el protocolo de la serie (bloques de reposo y tarea) y lo compara con el diseño de la plantilla. Si no coincide, la fila lo marca y la serie pasa a **Revisar**. Solo es un aviso: FEAT siempre usa la plantilla.

Arriba de todo, la franja **Avance del estudio** muestra los 7 pasos (motor, series, T1, plantillas, FEAT, alineación, revisión) y, debajo, **qué falta** para seguir. Si al motor le falta algo (FSL, plantillas MNI, Docker…), ábrelo en **Motor local**: explica para qué sirve y trae un comando para copiar en la terminal de Ubuntu.

---

## Paso 4 — Revisar los resultados

Hay una pestaña por serie, con su nombre (por ejemplo, *S07 · motor_mano_derecha* o *S27 · motor_mano_derecha_grasping*).

1. **Visor.** Tres cortes del mismo tamaño (axial, coronal y sagital) en **convención radiológica**, como el reporte de FEAT: la **R** (derecha del paciente) queda a la izquierda. El mapa z umbralizado de FEAT se ve sobre:
   - **Atlas MNI**: el MNI152 de FSL;
   - **Anatómica**: la T1 del paciente;
   - **BOLD**: la imagen funcional (disponible apenas termina FEAT, como en la guía de validación).

   El mapa se recorta al cerebro (máscara de la T1 o del MNI), así no aparecen manchas por fuera del borde. Al lado del visor están el **umbral z** (se arrastra: súbelo para dejar solo la activación más fuerte), la **opacidad** del color y **Solo clústeres de FEAT**: marcada, se ven solo los clústeres significativos, como en el reporte de FEAT; desmarcada, el mapa z completo con el umbral que elijas. Haz clic, arrastra o usa la rueda y las flechas para moverte por los cortes; el visor abre en el pico de activación.

   **Lateralidad (LI).** Con el mapa en MNI, el panel muestra LI = (I − D) / (I + D) con los vóxeles activos de cada hemisferio (x < 0 es el izquierdo) y se recalcula al mover el umbral. Desde +0,2 es izquierda, hasta −0,2 derecha y en medio bilateral; con menos de 10 vóxeles no se calcula. En motor debe salir del lado contrario a la mano. Es un LI de **hemisferio completo**: cuenta toda la activación, no solo la de las áreas de interés. En tareas de lenguaje, la activación visual de ambos lados lo acerca a 0, así que un «bilateral» no descarta dominancia: mira los clústeres frontales y temporales.

   Con el fondo **Atlas MNI**, al pasar el cursor por el mapa aparece debajo del visor qué hay en ese punto: coordenadas MNI, z, hemisferio y giro (Harvard-Oxford), área de Brodmann (Talairach) y área de Juelich. Por ejemplo: *MNI (−36, −18, 54) · z 12,3 · Izq. Precentral Gyrus · BA4 (motora primaria) · Juelich: Primary motor cortex BA4a*.
2. **Movimiento.** Desplazamiento absoluto y relativo de cada volumen (MCFLIRT de FEAT) frente al **límite de 1,5 mm**.
3. **Seguimiento de la tarea.** La señal del clúster principal frente al modelo de bloques. Las franjas claras son los bloques de activación. Debe subir en cada bloque, igual que la gráfica temporal del reporte de FEAT.
4. **Indicadores y veredicto:**

| Indicador | Qué mide | Cuándo avisa |
|---|---|---|
| Movimiento máximo | Desplazamiento absoluto mayor | > 1,5 mm → **Repetir** |
| Movimientos bruscos | Volúmenes con salto > 0,5 mm respecto al anterior | más de 3 → Revisar |
| Movimiento ligado a la tarea | Correlación entre el movimiento y los bloques | \|r\| > 0,3 con más de 0,25 mm → Revisar (puede crear activación falsa) |
| Señal sigue el diseño | Correlación entre la señal del clúster principal y el modelo | r < 0,3 o sin clúster → Revisar |
| Activación | Clústeres significativos (z > 2,3, p < 0,01) y z máximo | sin clústeres → Revisar |

Debajo aparecen los **clústeres** (los 5 más grandes), para confirmar que la activación está donde se espera para el paradigma (ver la guía de entrevista). De cada uno:

| Dato | Atlas de FSL | Ejemplo |
|---|---|---|
| Hemisferio y giro del pico | Harvard-Oxford (cortical, subcortical; cerebelo si aplica) | Izq. · Precentral Gyrus (36 %) |
| Área de Brodmann y lóbulo | Talairach Daemon | BA4 (motora primaria) · Frontal Lobe |
| Área citoarquitectónica | Juelich | Primary motor cortex BA4a (45 %) |
| Qué estructuras cubre el clúster | Harvard-Oxford sobre todo el clúster | cubre: Precentral Gyrus, Postcentral Gyrus |

El porcentaje es la probabilidad del atlas en ese punto. Los atlas de FSL rotulan giros y áreas, no surcos: un pico en el borde entre dos giros suele estar en el surco que los separa (por ejemplo, entre precentral y postcentral, el surco central).

El veredicto es una ayuda, no reemplaza mirar el mapa. Si una tarea sale en **Repetir** o **Revisar**, avisa al radiólogo y al tecnólogo mientras el paciente sigue en el equipo. Si se repite, solo exporta la nueva serie a la misma carpeta.

**Reporte de FEAT** abre el reporte completo, como siempre.

### Exportar a DICOM e informe borrador

- **Exportar a DICOM** (en cada pestaña, con la T1 alineada y llegada como DICOM): arma una serie con un corte por cada corte de la T1, el mapa en color sobre los grises, con la posición, la orientación y los datos del estudio de la T1 original. Se descarga como `.zip`; se abre en Horos o se manda al PACS, donde queda dentro del mismo estudio y se puede cruzar con las demás series. Es una imagen de apoyo: la descripción de la serie lo dice.
- **Informe borrador** (arriba de Resultados): un `.txt` con Técnica, Hallazgos y Opinión. Trae lo que el motor ya midió (control de calidad, movimiento, paradigma, LI, clústeres con su área de Brodmann) y deja como `[completar]` lo que decide el radiólogo. Requiere revisión y firma.

---

## Paso 5 — Procesamiento completo (opcional)

Al final del estudio, **Procesamiento completo** corre fMRIPrep (paso 8A) → confounds → FEAT con la T1 más reciente y todas las BOLD que se pudieron procesar. Si una tarea se repitió, BIDS las numera (`run-01`, `run-02`). Los resultados se ven igual, en espacio MNI.

- **Con lesión** no aplica: la segmentación y el registro ANTs (pasos 5–7 de la guía de procesamiento) son manuales, y fMRIPrep va con el bloque 8B. Después arrastra a la página la BOLD de fMRIPrep con sus confounds.
- Tarda de 1 a 2 horas. Si el equipo se suspende, fMRIPrep se detiene: desactiva la suspensión mientras procesa.

### Tiempos medidos

Portátil con WSL (8 núcleos, 11 GB de RAM para Ubuntu), datos públicos anonimizados (OpenNeuro ds000114, BOLD de 100 volúmenes, 64 × 64 × 30):

| Etapa | Tiempo |
|---|---|
| FEAT sobre la BOLD (validación en caliente) | ≈ 55 s por tarea |
| Preparar la T1 (una vez por estudio) | ≈ 30 s |
| Alinear cada tarea a la T1 y al MNI | ≈ 5–10 s |
| Modo completo: fMRIPrep (8A) | ≈ 2 h de trabajo efectivo |
| Modo completo: confounds + FEAT en MNI | ≈ 7,5 min por tarea |

Los archivos quedan en la carpeta del motor:

```
~/fmri-copilot/estudios/<id>/
├── series/
│   ├── S03_t1_mprage_sag/        ← dicom/, nifti/, logs/
│   └── S07_ep2d_bold_motor.../   ← dicom/, nifti/, feat/MOTOR_DER.feat, reg/, logs/
├── reg/S03/                      ← T1 preparada y su paso al MNI
├── bids_output/  fmriprep_output/  feat/   ← (modo completo)
└── logs/
```

La **conversión a DICOM** y el envío a syngo.via / AGFA siguen el paso 11 de la guía de procesamiento.

---

## Paso 6 — Borrar el estudio

Cuando termines (y hayas guardado lo que va a InvesNeuro), borra el estudio con el icono de papelera en **Estudios en este equipo**. Pide confirmación y **no se puede deshacer**. Solo borra lo que guardó el motor: la carpeta de exportación no se toca.

---

## Diferencias con la guía manual

El motor sigue la guía; estos cambios son solo los necesarios para correr sin terminal ni ventanas:

- **Separación de series:** en lugar de exportar cada serie a mano a su carpeta, el motor las agrupa por su identificador DICOM y copia cada una a la suya. Los archivos se renombran (`00001.dcm`…) para que el nombre del paciente no quede en las rutas.
- **FEAT:** se escribe el `.fsf` final a partir de la plantilla institucional, con las rutas reales, y se corre `feat archivo.fsf`, sin la ventana de seguimiento. Solo cambian los campos que cambia la GUI al cargar la BOLD.
- **Alineación para el visor (no está en la guía):** para ver el mapa sobre la T1 y el MNI, después de FEAT se hace lo mínimo:
  - una vez por estudio: `fslreorient2std`, `robustfov`, `bet` y `flirt` de la T1 al MNI152 de 2 mm (12 grados de libertad);
  - por tarea: `bet` de `example_func`, `flirt` a la T1 (6 grados de libertad) y `flirt -applyxfm` del mapa `thresh_zstat1` a la T1 y al MNI, recortado con `fslmaths -mas` a la máscara de cerebro.

  El análisis de FEAT no cambia: corre en el espacio de la BOLD, como en la guía de validación. Es una alineación lineal pensada para revisar en caliente; el resultado clínico sale del procesamiento completo.
- **Indicadores y veredicto:** se calculan con los archivos que deja FEAT (`mc/`, `design.mat`, `tsplot/`, `cluster_zstat1.txt`). La ubicación de los clústeres usa `img2stdcoord` y `atlasquery` con Harvard-Oxford, Talairach Daemon, Juelich y el atlas del cerebelo.
- **BIDS (modo completo):** en lugar de bidscoin (necesita su ventana), el motor copia la T1 y las BOLD a `bids_output/sub-01/` y escribe en el JSON el nombre de la tarea y el TR. La etiqueta BIDS es el código sin guion bajo (MOTOR_DER → `motorder`) o la descripción (grasping → `grasping`); las repetidas llevan `run-01`, `run-02`. También escribe `dataset_description.json` y el `.bidsignore` del paso 6, y corre el validador BIDS del paso 4: los avisos no lo detienen, los errores sí.
- **Docker:** sin `-ti`, con un nombre para poder cancelar, y con `PYTHONUNBUFFERED=1` para ver el progreso en vivo. Los permisos se devuelven con un contenedor de la misma imagen de fMRIPrep (`chown`) en vez de `sudo chown`.

---

## Solución de problemas

| Síntoma | Qué hacer |
|---|---|
| La página dice **No responde** | Revisa que la ventana del motor siga abierta. Si Chrome bloqueó el acceso a la red local, permítelo en el candado de la barra de direcciones. |
| El sello dice **Sin acceso** | La ruta no existe o se movió. Pulsa **Dejar de vigilar** y vuelve a pegarla. |
| Una serie se queda en **Llegando** | syngo.via sigue exportando, o la exportación se cortó. Cuando pasen 15 s sin archivos nuevos, continúa sola. |
| Una herramienta dice **falta** | FSL: revisa que el entorno de la guía de instalación se cargue y que `echo $FSLDIR` muestre la ruta. bioimg: `FMRI_CONDA_SH` en `engine/.env`. fMRIPrep: `docker images`. |
| "N volúmenes: no corresponde a 100x20…" | La serie se cortó o no es una tarea institucional (misma regla de la guía de validación, paso 3.4). Repite la serie o descártala. |
| No aparecen **Atlas MNI** ni **Anatómica** | Falta exportar la T1, o su preparación falló: reintenta desde su fila. El resultado sobre la BOLD sigue sirviendo. |
| fMRIPrep falla | Abre **Registro de comandos** y el archivo `logs/fmriprep.log` del estudio. Lo primero: reiniciar WSL (ver la guía de procesamiento). |
