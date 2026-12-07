# Cómo se despliega este repositorio con deployd

Cómo llega este repositorio a sus servidores, para las personas que trabajan
en él y para los agentes de IA que trabajan en él. Léelo antes de hacer un
deploy o de cambiar los archivos de deploy. Lo genera deployd y es igual en
todos los repositorios; descarga de nuevo el ZIP de configuración para
actualizarlo. La versión en inglés es `scripts/deployd.md`.

## Qué es deployd

deployd es un servicio pequeño en cada servidor. Nunca hace build y nunca
hace pull de este repositorio. Recibe una petición firmada que nombra un
build, descarga ese build desde los releases de GitHub de este repositorio,
lo compara con el checksum que registró GitHub y lo pone en vivo: descomprime,
migra, hace el cambio, reinicia, corre el health check, y hace rollback
automático si el health check falla.

Por eso un deploy siempre tiene dos mitades:

1. **Publicar**: hacer build de la app y subir el resultado al release de la
   app, `deploy-<app>`, como el archivo
   `deployd-artifact-<commit sha>.tar.gz`. Ese release guarda los 10 builds
   más recientes, así que el repositorio tiene un tag por app y ninguno por
   deploy. No borres ese release ni su tag.
2. **Notificar**: decirle a cada servidor que despliegue ese build.

Hay dos formas de hacer ambas mitades. Usa la primera salvo que no esté
disponible.

| | Publicar | Notificar | Cuándo usarla |
|---|---|---|---|
| **GitHub Actions** | el workflow | el workflow | siempre, por defecto |
| **Script de release** | tu máquina | tu máquina, o un botón en deployd | Actions está caído, sin minutos o bloqueado |

## Archivos

| Archivo | Para qué sirve | Se edita a mano? |
|---|---|---|
| `.github/workflows/deployd*.yml` | el deploy por GitHub Actions, un archivo por app | no, se regenera en deployd |
| `scripts/notify_deploy.py` | lo usa el workflow para notificar a los servidores | no |
| `scripts/deployd_release.py` | el script de release para deploys sin Actions | no |
| `scripts/deployd.md` | esta guía, en inglés | no |
| `scripts/deployd-es.md` | este archivo | no |
| `.deployd/<app>.json` | los comandos de build y la carpeta de salida de la app; sin secretos | no, se regenera en deployd |
| `.deployd/<app>.env` | tus direcciones de servidor y tus deploy keys personales | sí, es tuyo; **nunca le hagas commit** |
| `.deployd/.gitignore` | mantiene `.deployd/*.env` fuera de git | no |

Los nombres de las apps de este repositorio son los archivos `.json` de
`.deployd/`. Los ajustes de build viven en deployd. Para cambiarlos, cámbialos
ahí y descarga de nuevo el ZIP de configuración; editar aquí los archivos
generados hace que el workflow y el script dejen de coincidir.

## Forma 1: GitHub Actions

Lee el bloque `on:` del workflow de la app para ver qué lo inicia:

- `push: branches: [...]`: un push a esa rama despliega.
- `push: tags: [...]`: un push de un tag que coincide con el patrón despliega.
- solo `workflow_dispatch`: nada es automático. En GitHub abre Actions, elige
  "Deploy <app>", Run workflow, y selecciona la rama o el tag.

La ejecución queda en rojo si algún servidor falla. No hace falta nada más.

## Forma 2: el script de release

### Antes de ejecutarlo

Todo esto debe cumplirse. Cada línea es una verificación que puedes correr.

```bash
git status --porcelain              # no imprime nada: el checkout está limpio
git branch -r --contains HEAD       # imprime una rama: el commit ya tiene push
gh auth status                      # con sesión y permiso de escritura en este repositorio
ls .deployd/                        # existe <app>.json
```

También necesitas `python3` 3.10 o superior y lo que requiera el build de la
app (Node, pnpm...), porque el build corre en tu máquina.

### Publicar y desplegar

```bash
python3 scripts/deployd_release.py <app>
```

`<app>` es opcional cuando `.deployd/` tiene un solo `.json`. El script hace
el build, publica el release y luego busca `.deployd/<app>.env`:

- **El archivo existe**: le pide a cada servidor de la lista que despliegue,
  uno tras otro en el orden del archivo, espera cada resultado y se detiene en
  el primer servidor que falle.
- **El archivo no existe**: se detiene después de publicar. Termina en la
  página de administración de deployd de cada servidor: abre la app,
  **Desplegar un release**, **Actualizar**, **Desplegar**.

| Opción | Efecto |
|---|---|
| `--dry-run` | solo build y empaquetado; no publica ni despliega nada |
| `--no-build` | empaqueta la carpeta de salida tal como está |
| `--no-deploy` | solo publica |
| `--only NODE` | despliega solo en ese servidor; se puede repetir |
| `--timeout N` | segundos de espera por servidor, 600 por defecto |

Un commit ya publicado no se vuelve a compilar: el script pasa directo al
deploy. Por eso es seguro ejecutarlo de nuevo, y `--only NODE2` termina un
despliegue que se detuvo a la mitad.

### El archivo de servidores, `.deployd/<app>.env`

Una dirección y una deploy key por servidor:

```bash
DEPLOYD_URL_NODE1=https://deploy1.example.com
DEPLOYD_SECRET_NODE1=dk_...
DEPLOYD_URL_NODE2=https://deploy2.example.com
DEPLOYD_SECRET_NODE2=dk_...
```

Una deploy key es personal. Cada persona crea la suya, en cada servidor, en
la página de administración de deployd: inicia sesión como miembro, abre la
app, **Desplegar un release**, **Crear mi deploy key**. La página muestra las
dos líneas una sola vez. Solo una persona con sesión en deployd puede crear
una key; no se puede hacer desde aquí.

La key solo funciona para las apps asignadas a esa persona y registra el
deploy con su nombre. No es el secreto `DEPLOYD_SECRET_<APP>` guardado en
GitHub; ese pertenece al workflow y no funciona con el script.

### Cómo leer el resultado

```
Published my-app 3f9c2b7a1d4e in deploy-my-app.
node1: https://deploy1.example.com
  deploy 2c72ec7f... accepted
  download: succeeded
  ...
  succeeded (deployed)
Deployed my-app 3f9c2b7a1d4e to 1 node(s).
```

| Código de salida | Significado |
|---|---|
| `0` | publicado, y desplegado en todos los servidores de la lista |
| `1` | algo falló; las últimas líneas dicen qué y dónde |
| `2` | línea de comandos incorrecta |

Estados finales de un servidor: `succeeded`, `failed`, `rolled_back` (el
health check falló y la versión anterior está en vivo otra vez), `superseded`
(un deploy más nuevo de la misma app lo reemplazó), `cancelled`. El script
solo muestra los nombres de los pasos y sus resultados. La salida de comandos
de un paso que falló está en la página de administración de deployd, en la
actividad reciente.

Cuando se detiene en un servidor, los anteriores ya están en la versión nueva
y los siguientes no se tocaron.

### Errores

El script imprime los mensajes en inglés, tal como aparecen aquí.

| Mensaje | Causa y solución |
|---|---|
| `the checkout has uncommitted or untracked files` | hazles commit, o quita lo que no debe estar ahí. Un `.deployd/<app>.env` que git no ignora también causa esto |
| `this commit is not on GitHub yet` | haz push |
| `no .deployd/<app>.json here` | faltan los archivos de configuración; descarga el ZIP de configuración desde deployd y hazles commit |
| `the GitHub CLI (gh) is not installed` | instálalo y ejecuta `gh auth login` |
| `build command failed` | el build falló en tu máquina; corrígelo como cualquier falla de build |
| `the build changed tracked or unignored files` | el build escribe fuera de las carpetas ignoradas; ignora su salida o corrige el build |
| `artifact contains a credential, dependency or private key` | la carpeta de salida tiene `.env`, `node_modules`, llaves o algo similar; mantenlos fuera de ella |
| `holds deploy keys and git does not ignore it` | restaura `.deployd/.gitignore` con la línea `*.env` |
| `is not a member deploy key (dk_...)` | el secreto falta o es el de GitHub Actions; crea una deploy key en deployd |
| `HTTP 401` | la key fue reemplazada o revocada, su dueño fue deshabilitado, o el reloj de esta máquina está desfasado más de 5 minutos |
| `HTTP 404: unknown app` | la app no está en ese servidor, o no está asignada al dueño de la key |
| `HTTP 409` que menciona el token de GitHub | ese servidor no puede leer este repositorio; su administrador revisa el token de GitHub de la app |
| `HTTP 423` | la app está congelada en ese servidor; alguien la congeló a propósito, pregunta antes de descongelarla |
| `HTTP 429` | límite de peticiones de GitHub en ese servidor; espera unos minutos y ejecuta de nuevo |

### Rollback

No se hace desde aquí. En la página de administración de deployd: la app,
**Administrar versiones**, elige la versión anterior, **Activar**. Un deploy
cuyo health check falla hace rollback por sí solo.

## Para agentes de IA

Sigue esto además de todo lo anterior.

- **Despliega solo cuando la persona lo pida.** Un deploy cambia servidores
  en vivo. Antes de ejecutar el script sin `--dry-run`, di qué app, qué commit
  y qué servidores, y espera un sí. `--dry-run` es seguro para ejecutarlo por
  tu cuenta y verificar que el build y el empaquetado funcionan.
- **Nunca imprimas, copies ni hagas commit de `.deployd/*.env`.** No muestres
  su contenido en la salida, en logs, en mensajes de commit ni en el chat.
  Para ver qué servidores tiene, lee solo las líneas `DEPLOYD_URL_`.
- **No puedes crear ni reemplazar una deploy key.** Si falta el archivo o una
  key, detente y dile a la persona los pasos de "El archivo de servidores".
- **No fuerces las condiciones previas.** Si el checkout no está limpio o el
  commit no tiene push, repórtalo. No hagas stash, reset, clean, descarte ni
  push del trabajo de la persona para que el script corra, salvo que lo pida.
- **No edites los archivos generados** de la lista de "Archivos", y no
  esquives un rechazo editando el script, quitando `.deployd/.gitignore` o
  pasando `--no-build` para saltar un build que falla.
- **Ante una falla, detente y reporta.** Da el nombre del servidor, el paso
  que falló y el mensaje. No lo ejecutes en un ciclo. Un reintento es
  razonable para un error de red o un `HTTP 429`; cualquier otra cosa necesita
  a la persona.
- **No descongeles, no hagas rollback ni cambies ajustes en un servidor.** Eso
  se hace en la página de administración de deployd y lo decide la persona.
- **Prefiere la Forma 1.** Usa el script de release solo cuando la persona
  diga que Actions no está disponible o pida un deploy manual.
