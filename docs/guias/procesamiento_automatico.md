# Procesamiento automático con el motor local

## Para qué sirve esta guía

La página **Procesamiento** hace en este equipo, sin pegar comandos, lo mismo que la [Guía de procesamiento fMRI](#procesamiento) y la [Guía de validación](#validacion):

- **Modo rápido:** toma la BOLD ya preprocesada por fMRIPrep y sus confounds, y corre FEAT con el diseño institucional. Si le das una BOLD **sin preprocesar** (DICOM o NIfTI de la validación en caliente), corre FEAT directo, sin confounds, como en la guía de validación.
- **Modo completo:** DICOM o NIfTI → BIDS → fMRIPrep (paso 8A) → confounds → FEAT.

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

## Paso 2 — Cargar los datos

1. Escribe una **etiqueta** del estudio. Usa un código, **no el nombre del paciente**.
2. Arrastra la carpeta del estudio a la zona punteada, o usa **Elegir carpeta**.
   - Si los datos ya están en el equipo, abre **"O usar una carpeta que ya está en el equipo"** y pega la ruta (sirve `C:\...` o `/home/...`). Así no se copia nada.
3. El motor convierte los DICOM con dcm2niix (mismos parámetros que la guía de validación) y muestra las **series detectadas**.

### Qué datos poner según el modo

| Modo | Qué arrastrar |
|---|---|
| Rápido | La carpeta `fmriprep_output/sub-01/func/` (las `..._space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz` con sus `..._desc-confounds_timeseries.tsv`). |
| Rápido (validación en caliente) | Las BOLD exportadas de syngo.via (DICOM) o ya convertidas a NIfTI. |
| Completo | El export de syngo.via con la **anatómica T1** y las **BOLD**. |

---

## Paso 3 — Revisar las series

Para cada BOLD revisa:

- **Tarea:** se adivina por el nombre de la serie; corrígela si hace falta. El código (MOTOR_DER, MOTOR_IZQ, MENV, MEV, LH, LVV) es el mismo de la guía de procesamiento.
- **Diseño:** bloques × segundos. Se propone según los volúmenes (100 → 10 × 20 s, 150 → 10 × 30 s, 60 → 6 × 20 s). Si el diseño no da los mismos volúmenes que la serie, la fila lo dice y no deja procesar.
- **Confounds:** en el modo rápido con BOLD preprocesada son obligatorios; el motor los empareja solos si los cargas junto con la BOLD (mismo `sub-..._task-...`).

En el modo completo elige también la **anatómica T1**.

---

## Paso 4 — Procesar

1. Elige **Rápido** o **Completo**.
2. Elige **Sin lesión** o **Con lesión**.
   - **Con lesión** el modo completo no aplica: la segmentación y el registro ANTs (pasos 5–7 de la guía de procesamiento) son manuales, y fMRIPrep va con el bloque 8B. Después usa el modo rápido con esa salida.
3. Clic en **Procesar**.

En **Progreso** aparece cada etapa con su tiempo, y en **Registro de comandos** lo que el motor está ejecutando. Puedes **Cancelar** en cualquier momento.

### Tiempos medidos

Medidos en un portátil con WSL (8 núcleos, 11 GB de RAM para Ubuntu) con datos públicos anonimizados (OpenNeuro ds000114, tarea motora recortada a 100 volúmenes, TR 2 s), una tarea:

| Modo | Etapa | Tiempo |
|---|---|---|
| Rápido, BOLD de fMRIPrep (MNI 2 mm) | confounds | 1 s |
| | FEAT | 7 min 34 s |
| | **total por tarea** | **≈ 7,5 min** |
| Rápido, validación en caliente (BOLD sin preprocesar, 64 × 64 × 30) | FEAT | 52 s |
| Completo | BIDS + validador | 2 s |
| | fMRIPrep (8A) | ≈ 2 h de trabajo efectivo* |
| | confounds + FEAT | ≈ 7,5 min por tarea |

\* La corrida de prueba marcó 8 h 45 min porque el equipo se suspendió durante la noche: **si el equipo se suspende, fMRIPrep se detiene**. Para el modo completo, desactiva la suspensión mientras procesa.

Con varias tareas, las de FEAT se procesan una tras otra: calcula unos 7,5 minutos por cada una.

---

## Paso 5 — Revisar los resultados

Para cada tarea:

1. **Movimiento:** la gráfica muestra el desplazamiento absoluto y relativo (MCFLIRT de FEAT) frente al **corte de 1,5 mm**. Con datos de fMRIPrep también aparece el FD (framewise displacement). El sello dice si pasó.
2. **Mapa:** el visor muestra `thresh_zstat1` sobre el MNI152 de 2 mm (o sobre la imagen funcional en la validación en caliente). Haz clic para mover el cursor.
3. **Reporte de FEAT:** ábrelo y revisa, como siempre, que no haya errores, que la señal siga el diseño de bloques y que las activaciones sean las esperadas.

Si una tarea **no pasa**, avisa al radiólogo y al tecnólogo (si el paciente sigue en el equipo) para decidir si se repite.

Los archivos quedan en la carpeta del motor:

```
~/fmri-copilot/estudios/<id>/
├── input/              ← lo que subiste
├── nifti/              ← DICOM convertidos
├── bids_output/        ← (modo completo)
├── fmriprep_output/    ← (modo completo)
├── confounds/
├── feat/MOTOR_DER.feat/  ← report.html, thresh_zstat1.nii.gz…
└── logs/               ← un registro por etapa
```

La **conversión a DICOM** y el envío a syngo.via / AGFA siguen el paso 11 de la guía de procesamiento.

---

## Paso 6 — Borrar el estudio

Cuando termines (y hayas guardado lo que va a InvesNeuro), usa **Borrar estudio** en la página. Pide confirmación y **no se puede deshacer**. Solo borra lo que guardó el motor: las carpetas usadas "sin copiar" no se tocan.

---

## Diferencias con la guía manual

El motor sigue la guía; estos cambios son solo los necesarios para correr sin terminal ni ventanas:

- **BIDS:** en lugar de bidscoin (necesita su ventana), el motor copia la T1 y las BOLD elegidas a `bids_output/sub-01/` y escribe en el JSON el nombre de la tarea y el TR. La etiqueta BIDS es el código sin guion bajo (MOTOR_DER → `motorder`). También escribe `dataset_description.json` y el `.bidsignore` del paso 6, y corre el validador BIDS del paso 4: los avisos no lo detienen, los errores sí.
- **Docker:** sin `-ti`, con un nombre para poder cancelar, y con `PYTHONUNBUFFERED=1` para ver el progreso en vivo. Los permisos se devuelven con un contenedor de la misma imagen de fMRIPrep (`chown`) en vez de `sudo chown`.
- **FEAT:** se escribe el `.fsf` final con las rutas reales y se corre `feat archivo.fsf`, sin la ventana de seguimiento.

---

## Solución de problemas

| Síntoma | Qué hacer |
|---|---|
| La página dice **No responde** | Revisa que la ventana del motor siga abierta. Si Chrome bloqueó el acceso a la red local, permítelo en el candado de la barra de direcciones. |
| Una herramienta dice **falta** | FSL: revisa que el entorno de la guía de instalación se cargue y que `echo $FSLDIR` muestre la ruta. bioimg: `FMRI_CONDA_SH` en `engine/.env`. fMRIPrep: `docker images`. |
| "el diseño da X volúmenes y la serie tiene Y" | Elegiste otra serie o el diseño equivocado (misma regla de la guía de validación, paso 3.4). |
| fMRIPrep falla | Abre **Registro de comandos** y el archivo `logs/fmriprep.log` del estudio. Lo primero: reiniciar WSL (ver la guía de procesamiento). |
