# Instalación en el servidor

Deja el motor de fMRI Copilot en un servidor Linux, para que los PCs de la sala lo usen **solo con el navegador**. Todo queda en una carpeta, `~/fmri-copilot/`, y no hace falta `sudo`.

```
~/fmri-copilot/
├── app/        el proyecto (motor + página)
├── conda/      Miniconda y los entornos bioimg y fmri-motor
├── estudios/   los estudios procesados
└── logs/       registros del motor
```

El servidor hace el **procesamiento rápido**: subir series, FEAT, alineación, resultados, DICOM e informe borrador. No hace fMRIPrep.

> **Solo datos anonimizados.** Sin HTTPS, la clave y las imágenes viajan sin cifrar por la red, y los DICOM que se suben quedan en el servidor con su cabecera. Para usarlo con datos de pacientes hacen falta la autorización de la institución y HTTPS.

**Antes de empezar:** el servidor debe tener FSL 6 con las plantillas MNI152, `git`, y salida a GitHub y a `conda.anaconda.org`. PyPI no hace falta. Corre los comandos **uno por uno** por SSH.

---

## Paso 1 — Miniconda

Crea las carpetas y descarga el instalador:

```bash
mkdir -p ~/fmri-copilot/estudios ~/fmri-copilot/logs
```

```bash
curl -fL -o ~/fmri-copilot/miniconda.sh https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh
```

Instálalo en `~/fmri-copilot/conda` (esa carpeta **no debe existir** todavía). No corras `conda init`:

```bash
bash ~/fmri-copilot/miniconda.sh -b -p ~/fmri-copilot/conda
```

```bash
rm ~/fmri-copilot/miniconda.sh
```

---

## Paso 2 — Entornos

`bioimg`, con dcm2niix:

```bash
~/fmri-copilot/conda/bin/conda create -y -n bioimg --override-channels -c conda-forge dcm2niix
```

`fmri-motor`, el Python del motor (3.12 o más nuevo):

```bash
~/fmri-copilot/conda/bin/conda create -y -n fmri-motor --override-channels -c conda-forge python=3.12 pydicom
```

Comprueba los dos:

```bash
~/fmri-copilot/conda/envs/bioimg/bin/dcm2niix --version
```

```bash
~/fmri-copilot/conda/envs/fmri-motor/bin/python -c "import pydicom; print(pydicom.__version__)"
```

Libera espacio:

```bash
~/fmri-copilot/conda/bin/conda clean -a -y
```

---

## Paso 3 — El proyecto

```bash
git clone --depth 1 -b feature/modo-servidor https://github.com/fiatimago/fmri-copilot.git ~/fmri-copilot/app
```

---

## Paso 4 — Configuración

```bash
cp ~/fmri-copilot/app/engine/deploy/mirai.env.example ~/fmri-copilot/app/engine/.env
```

```bash
chmod 600 ~/fmri-copilot/app/engine/.env
```

```bash
nano ~/fmri-copilot/app/engine/.env
```

- `FMRI_ALLOWED_HOSTS`: cambia `IP_DEL_SERVIDOR` y `NOMBRE_DEL_SERVIDOR` por los reales. El motor rechaza a quien llegue con otra dirección.
- `FMRI_FSLDIR`: la carpeta de FSL, si no es `~/fsl`.

Guarda con `Ctrl+O`, `Enter`, y sal con `Ctrl+X`. El archivo `.env` está ignorado por git.

---

## Paso 5 — Usuario

```bash
cd ~/fmri-copilot/app/engine
```

```bash
~/fmri-copilot/conda/envs/fmri-motor/bin/python -m app.hashpass
```

Pide el usuario y la clave (mínimo 10 caracteres; no se ve al escribir) y muestra una línea `FMRI_USERS=...`. Pégala al final de `.env`. Ahí queda solo el hash, nunca la clave. Para varios usuarios, sepáralos con coma **en la misma línea**.

---

## Paso 6 — Encender

```bash
~/fmri-copilot/app/engine/server.sh start
```

Debe decir `Encendido`, con el PID, el puerto y la dirección. Los demás comandos:

| Comando | Qué hace |
|---|---|
| `server.sh status` | Dice si está encendido |
| `server.sh stop` | Lo apaga. Una serie a medias se retoma al volver a encender |
| `server.sh restart` | Lo reinicia. Hay que volver a iniciar sesión |
| `server.sh logs` | Últimas líneas del registro (`logs -f` las sigue en vivo) |

Si el servidor se reinicia, hay que volver a encenderlo. Para que arranque solo, TI puede usar la plantilla `engine/deploy/fmri-copilot.service`.

---

## Paso 7 — Probar desde otro PC

1. Abre `http://IP_DEL_SERVIDOR:8765` e inicia sesión.
2. Entra a **Procesamiento**. En «Motor del servidor», todos los requisitos deben decir *listo*.
3. Arrastra un estudio **anonimizado** a la zona punteada.
4. Cierra la sesión SSH y recarga la página: el motor debe seguir encendido.

> **Para presentar los videos al paciente** sigue usando la [página publicada](https://fiatimago.github.io/fmri-copilot/). Desde el servidor, sin HTTPS, el navegador no guarda los videos y dependen de la red en cada sesión.

---

## Actualizar

```bash
git -C ~/fmri-copilot/app pull
```

```bash
~/fmri-copilot/app/engine/server.sh restart
```

---

## Liberar espacio

Borra los estudios terminados con la papelera de la lista, en Procesamiento. Cuando el espacio baja del mínimo (`FMRI_MIN_FREE_GB`), la página avisa y el motor no recibe más archivos.

```bash
du -sh ~/fmri-copilot/*
```

---

## Desinstalar

Esto borra también **todos los estudios**:

```bash
~/fmri-copilot/app/engine/server.sh stop
```

```bash
rm -rf ~/fmri-copilot
```

conda puede dejar una lista de entornos fuera de la carpeta, en `~/.conda/environments.txt`. Si en el servidor no hay otro conda, también se puede borrar.

---

## Solución de problemas

| Qué pasa | Qué hacer |
|---|---|
| `server.sh start` dice que falta `FMRI_USERS` | Haz el paso 5 |
| «Host no permitido» en el navegador | Agrega esa dirección a `FMRI_ALLOWED_HOSTS` y reinicia |
| La página no abre desde otro PC | `server.sh status`; si está encendido, el puerto está bloqueado en la red (TI) |
| «El motor necesita Python 3.12» | `~/fmri-copilot/conda/bin/conda install -y -n fmri-motor --override-channels -c conda-forge python=3.12 pydicom` |
| El puerto ya lo usa otro programa | Cambia `FMRI_PORT` en `.env` |
| «FSL (feat)» dice *falta* | Revisa `FMRI_FSLDIR`: `ls ~/fsl/etc/fslconf/fsl.sh` debe existir |
| «dcm2niix» dice *falta* | Revisa `FMRI_CONDA_SH` y el entorno `bioimg` (paso 2) |
| «Demasiados intentos» | Espera 5 minutos |
| «No hay espacio en el servidor» | Borra estudios terminados |
| Una serie dice «En cola: hay N trabajos antes» | Hay otro estudio procesándose: la cola es una sola |
| Otro error | `server.sh logs`, y el registro de cada serie en la página |

El registro de accesos (`~/fmri-copilot/logs/accesos.log`) guarda fecha, IP, usuario, acción y resultado, sin nombres de archivo.
