// Short answers to the questions operators actually ask. Keep each answer to a few
// sentences; longer material belongs in the README.
const en = [
  {
    q: 'What does deployd do, in one paragraph?',
    a: 'Your CI builds the app and publishes the output as a GitHub release asset. It then sends one signed HTTPS request to this server with the commit SHA and the artifact checksum. deployd downloads the artifact, verifies it, unpacks it into a new release folder, runs migrations, swaps it live atomically, restarts the app, checks its health, and rolls back if that fails. No SSH, no build tools and no containers on the server.',
  },
  {
    q: 'What happens step by step during a deploy?',
    a: 'download, verify (SHA256), unpack, migrate, before_cutover hook, cutover, restart, health, after_health hook. Anything up to migrate leaves the live release untouched. From cutover on, a failure restores the previous release and restarts it again.',
  },
  {
    q: 'My repository has a frontend and a backend. One app or two?',
    a: 'Two deployd apps, each with its own secret, release folder, restart and health. Download a ZIP for each, rename the workflow per app (deployd-api.yml, deployd-web.yml), add one DEPLOYD_SECRET_<APP> secret per app, and use distinct tag prefixes (api-v*, web-v*) in tag mode.',
  },
  {
    q: 'My app has no website (API, worker, binary). Is it the same?',
    a: 'Yes. Pick Service instead of a static site, set the restart command (for example sudo systemctl restart my-api), a health URL, and a custom build command whose output folder holds the deployable files. Give the deployd user a sudoers line for that one restart command.',
  },
  {
    q: 'Does deployd create the Nginx site, systemd unit or app config?',
    a: 'No. deployd only puts files in the release folder and runs the commands you registered. The app service, its Nginx server block, its environment and secrets must exist before the first deploy. That fixed contract is what keeps a compromised CI from doing anything else on the server.',
  },
  {
    q: 'Can I run my own script after a deploy?',
    a: 'Yes. Set the after_health hook to the script path; it runs in the live release once the health check passed, and a non-zero exit rolls the deploy back. before_cutover runs in the new release before it goes live. If the script needs root, use /usr/bin/sudo as the executable and the script as its argument, with a NOPASSWD sudoers line.',
  },
  {
    q: 'Which environment variables do my commands see?',
    a: 'A clean environment plus DEPLOYD_APP, DEPLOYD_DEPLOY_ID, DEPLOYD_COMMIT_SHA, DEPLOYD_RELEASE_DIR and DEPLOYD_CURRENT. Service secrets never reach them. List any service variable a command needs, such as a database DSN, under Environment variables passed to commands.',
  },
  {
    q: 'Branch trigger or tag trigger?',
    a: 'Branch: deploys come from one branch. Tag: only commits you tag deploy, from any branch, so the tag marks the release. The checkbox underneath only decides automatic versus manual: checked, the push or the tag starts the deploy by itself; unchecked, you press Run workflow in GitHub Actions and pick the branch or tag.',
  },
  {
    q: 'With manual tag mode, how do I deploy?',
    a: 'In GitHub Actions open "Deploy <app>", press Run workflow and choose the tag in the ref picker. Choosing a branch does nothing in tag mode.',
  },
  {
    q: 'Where do I get the workflow for my repository?',
    a: 'App card, GitHub Actions setup tab. Preview workflow shows the file; Save settings and download ZIP gives you .github/workflows/deployd.yml, scripts/notify_deploy.py and instructions. Unzip at the repository root, add the DEPLOYD_URL variable and the DEPLOYD_SECRET_<APP> secret in the repository Actions settings, commit and push.',
  },
  {
    q: 'What does notify_deploy.py do?',
    a: 'It is the CI client. It signs the deploy request with the app secret, posts it to this server, polls the deploy until it finishes, prints each step and fails the workflow if the deploy failed, rolled back, was superseded or cancelled. Standard library only, no tokens of this server involved.',
  },
  {
    q: 'Can anyone download my build artifacts?',
    a: 'Only if the repository is public. For a private repository the release asset needs a token with read access, and deployd verifies the SHA256 before unpacking either way. Keep the server-side GitHub token fine-grained, read-only and scoped to one repository.',
  },
  {
    q: 'Why is there an admin token if the UI is behind a login?',
    a: 'The login protects the browser path. The token protects the API on 127.0.0.1 from local processes, including the apps deployd deploys. Without it, any of them could reconfigure another app. Keep both.',
  },
  {
    q: 'How do I change the login password?',
    a: 'Key icon in the top bar once you are logged in. It changes the Nginx Basic Auth password only; the admin token and app secrets stay. The browser will ask you to sign in again.',
  },
  {
    q: 'GitHub Actions is down or out of minutes. Can I still deploy?',
    a: 'Yes. On your machine, from a clean and pushed checkout, run python3 scripts/deployd_release.py <app>: it builds, packages and publishes the artifact as a release in the repository, with no Actions involved. Then open Deploy a release on the app, press Refresh and Deploy. The artifact still comes only from the app\'s repository and is checked against the checksum GitHub recorded. With several nodes, press Deploy on each one, or use a deploy key so the script does it.',
  },
  {
    q: 'Can one command deploy to every server, without GitHub Actions?',
    a: 'Yes, with a deploy key. Sign in as a member on each server, open the app, Deploy a release, and press Create my deploy key. It shows two lines once: the server address and the key. Save the lines of every server in .deployd/<app>.env in your checkout, then run python3 scripts/deployd_release.py <app>. It publishes the release and deploys it server by server, in the order of the file, and stops at the first that fails. --only NODE2 deploys to one server and --no-deploy only publishes. That file must stay out of git; the setup ZIP brings a .gitignore for it and the script refuses to run otherwise.',
  },
  {
    q: 'What is a deploy key and who can have one?',
    a: 'A personal key a member creates in Deploy a release to start deploys from their own machine. There is one per member on each server, and creating a new one replaces the old one at once. It only works for the apps assigned to that member, and the deploy is recorded under their name. It asks for a release by name, so the artifact and its checksum still come from GitHub. The administrator has none: create a member account for yourself to use one. It is separate from the app\'s signing secret used by GitHub Actions.',
  },
  {
    q: 'How do I revoke a deploy key?',
    a: 'The member can delete or replace it in Deploy a release. The administrator can revoke it in Team access, on the member\'s row. It also stops working when the member is disabled, removed or unassigned from the app. Each server has its own keys, so revoke it on every server where it was created.',
  },
  {
    q: 'How do I roll back?',
    a: 'Manage versions, pick the retained version, Activate. It goes through cutover, restart and health like a deploy, without downloading or migrating. Older code must still work with the current database; use expand/contract migrations.',
  },
  {
    q: 'What do superseded and cancelled mean?',
    a: 'Superseded: a newer deploy for the same app was queued before this one started, so only the newest runs. Cancelled: you cancelled it from the history while it was still queued. Running deploys cannot be cancelled.',
  },
  {
    q: 'What does Freeze do?',
    a: 'A frozen app rejects CI deploys with HTTP 423 until you unfreeze it. Local activation and rollback keep working. Use it during incidents or maintenance windows.',
  },
  {
    q: 'How do I know the new version is really the one serving?',
    a: 'Set a health expectation: a body substring or a header containing {commit_sha}. If the app still answers with the old SHA after restart, the deploy fails and rolls back instead of passing on a 200 from a stale process.',
  },
  {
    q: 'Where is the TLS certificate and how do I use my own?',
    a: 'In /etc/deployd/tls/ on the server: deployd.crt and deployd.key, root-only, generated by the installer for the public domain. The public API answers only on 443 with it and port 80 redirects, which is what Cloudflare Full mode needs. For Full (strict), replace both files with a Cloudflare Origin CA certificate and key, same names, and reload Nginx; the installer leaves a certificate it did not generate alone.',
  },
  {
    q: 'How do I update deployd itself?',
    a: 'On the server run /opt/deployd/deploy/update-ubuntu.sh. It pulls, runs the checks and build before stopping, refuses to stop while a deploy is running, backs up the state database, and restarts. deployd cannot deploy itself through its own queue; the restart would kill the deploy in progress.',
  },
  {
    q: 'The site path was replaced by a folder again. What now?',
    a: 'The Website tab reports it as not connected and offers Fix connection: the folder that replaced the link is moved into /var/lib/deployd-connect (nothing is deleted) and the path becomes a symlink to current again. The status card shows the website path state at all times, every deploy logs a website step that warns when the path is not linked, and deployd check warns too.',
  },
  {
    q: 'Can the website live outside /var/www?',
    a: 'Yes. The root helper connects direct children of the site roots listed in /etc/deployd/site-roots on the server; /var/www is always included. Add a line per extra root (for example /srv/sites), rerun the installer so it checks that root is root-owned and not group or world writable, then use the custom path in the app. The symlink layout is the same: /srv/sites/example.com becomes a link to the app release.',
  },
  {
    q: 'How do I deploy the same app to two mirror servers?',
    a: 'Run deployd on each node and register the app on both, each with its own secret. In the GitHub Actions tab fill Deployment targets with a name per node (node1, node2). The generated workflow publishes the artifact once and a matrix job notifies every node using DEPLOYD_URL_NODE1 and DEPLOYD_SECRET_NODE1 and so on. If one node fails the run goes red; the others still finish.',
  },
  {
    q: 'Does the UI refresh by itself?',
    a: 'It does, every minute while the tab is visible, which keeps the server mostly idle. The Refresh button in the top bar or the r key updates immediately. CI still polls its own deploy until it finishes.',
  },
  {
    q: "Can I edit an app's .env file from here?",
    a: 'Yes, if the server has the .env editor enabled. Edit the app, set Environment file path (for example /etc/apps-env/myapp/myapp.env) and an Environment file tab appears. Values are hidden until you reveal them, and each save keeps the previous version on the server so you can restore it. Before saving you see which variables are added, changed and removed; removing variables asks for the app name. With restart on, a failed restart or health check puts the previous file back by itself. The audit log records which keys changed, never the values. Each server has its own file, so repeat the change on every node.',
  },
  {
    q: 'Can I give a teammate access to only some applications?',
    a: 'Yes. Open Team access in the top bar, add a member and switch on the applications they should have. They sign in with their own username and password, never the admin token. On those applications they can follow and redo deployments, activate an earlier version, pause deploys and edit the .env file. They cannot see other applications, change how an application is configured, manage secrets or add users. Their actions appear in the audit log under their name. Accounts are per server.',
  },
]

const es = [
  {
    q: 'Qué hace deployd, en un párrafo?',
    a: 'Tu CI compila la app y publica la salida como asset de un release de GitHub. Luego envía una sola solicitud HTTPS firmada a este servidor con el SHA del commit y el checksum del artefacto. deployd descarga el artefacto, lo verifica, lo descomprime en una carpeta de release nueva, ejecuta migraciones, lo pone en vivo con un cambio atómico, reinicia la app, revisa su salud y hace rollback si falla. Sin SSH, sin herramientas de build ni contenedores en el servidor.',
  },
  {
    q: 'Qué pasa paso a paso durante un deploy?',
    a: 'download, verify (SHA256), unpack, migrate, hook before_cutover, cutover, restart, health, hook after_health. Hasta migrate el release vivo no se toca. Desde cutover en adelante, un fallo restaura el release anterior y lo reinicia de nuevo.',
  },
  {
    q: 'Mi repositorio tiene frontend y backend. Una app o dos?',
    a: 'Dos apps de deployd, cada una con su secreto, carpeta de releases, restart y salud. Descarga un ZIP para cada una, renombra el workflow por app (deployd-api.yml, deployd-web.yml), agrega un secreto DEPLOYD_SECRET_<APP> por app y usa prefijos de tag distintos (api-v*, web-v*) en modo tag.',
  },
  {
    q: 'Mi app no tiene sitio (API, worker, binario). Es igual?',
    a: 'Sí. Elige Servicio en vez de sitio estático, define el comando de restart (por ejemplo sudo systemctl restart my-api), una URL de salud y un comando de build personalizado cuya carpeta de salida contenga los archivos a desplegar. Dale al usuario deployd una línea de sudoers para ese único comando de restart.',
  },
  {
    q: 'deployd crea el sitio de Nginx, la unidad de systemd o la configuración de la app?',
    a: 'No. deployd solo deja archivos en la carpeta de releases y ejecuta los comandos que registraste. El servicio de la app, su server block de Nginx, su entorno y sus secretos deben existir antes del primer deploy. Ese contrato fijo es lo que impide que un CI comprometido haga otra cosa en el servidor.',
  },
  {
    q: 'Puedo ejecutar mi propio script después de un deploy?',
    a: 'Sí. Pon la ruta del script en el hook after_health; corre en el release vivo cuando el health check pasó, y una salida distinta de cero hace rollback. before_cutover corre en el release nuevo antes de ponerlo en vivo. Si el script necesita root, usa /usr/bin/sudo como ejecutable y el script como argumento, con una línea NOPASSWD en sudoers.',
  },
  {
    q: 'Qué variables de entorno ven mis comandos?',
    a: 'Un entorno limpio más DEPLOYD_APP, DEPLOYD_DEPLOY_ID, DEPLOYD_COMMIT_SHA, DEPLOYD_RELEASE_DIR y DEPLOYD_CURRENT. Los secretos del servicio nunca les llegan. Lista cualquier variable del servicio que un comando necesite, como el DSN de la base de datos, en Variables de entorno que reciben los comandos.',
  },
  {
    q: 'Disparador por rama o por tag?',
    a: 'Rama: los deploys salen de una rama. Tag: solo despliegan los commits que etiquetes, desde cualquier rama, así el tag marca el release. La casilla de abajo solo decide automático o manual: marcada, el push o el tag inician el deploy solos; sin marcar, presionas Run workflow en GitHub Actions y eliges la rama o el tag.',
  },
  {
    q: 'En modo tag manual, cómo despliego?',
    a: 'En GitHub Actions abre "Deploy <app>", presiona Run workflow y elige el tag en el selector de ref. Elegir una rama no hace nada en modo tag.',
  },
  {
    q: 'De dónde saco el workflow para mi repositorio?',
    a: 'Tarjeta de la app, pestaña Configuración de GitHub Actions. Previsualizar workflow muestra el archivo; Guardar ajustes y descargar ZIP te da .github/workflows/deployd.yml, scripts/notify_deploy.py e instrucciones. Descomprime en la raíz del repositorio, agrega la variable DEPLOYD_URL y el secreto DEPLOYD_SECRET_<APP> en los ajustes de Actions del repositorio, haz commit y push.',
  },
  {
    q: 'Qué hace notify_deploy.py?',
    a: 'Es el cliente de CI. Firma la solicitud de deploy con el secreto de la app, la envía a este servidor, consulta el deploy hasta que termina, imprime cada paso y hace fallar el workflow si el deploy falló, hizo rollback, fue reemplazado o cancelado. Solo librería estándar, sin tokens de este servidor.',
  },
  {
    q: 'Cualquiera puede descargar mis artefactos?',
    a: 'Solo si el repositorio es público. En un repositorio privado el asset del release exige un token con acceso de lectura, y deployd verifica el SHA256 antes de descomprimir en cualquier caso. Mantén el token de GitHub del servidor granular, de solo lectura y limitado a un repositorio.',
  },
  {
    q: 'Por qué hay un token de administración si la UI tiene login?',
    a: 'El login protege el camino del navegador. El token protege la API en 127.0.0.1 de los procesos locales, incluidas las apps que deployd despliega. Sin él, cualquiera de ellas podría reconfigurar a otra. Conserva los dos.',
  },
  {
    q: 'Cómo cambio la contraseña de acceso?',
    a: 'Ícono de llave en la barra superior una vez que iniciaste sesión. Solo cambia la contraseña de Basic Auth de Nginx; el token de administración y los secretos de las apps no cambian. El navegador te pedirá ingresar de nuevo.',
  },
  {
    q: 'GitHub Actions está caído o sin minutos. Puedo desplegar igual?',
    a: 'Sí. En tu máquina, desde un checkout limpio y ya subido, ejecuta python3 scripts/deployd_release.py <app>: hace el build, empaqueta y publica el artefacto como release en el repositorio, sin usar Actions. Luego abre Desplegar un release en la app, presiona Actualizar y Desplegar. El artefacto sigue viniendo solo del repositorio de la app y se compara con el checksum que registró GitHub. Con varios nodos, presiona Desplegar en cada uno, o usa una deploy key para que el script lo haga.',
  },
  {
    q: 'Puede un solo comando desplegar en todos los servidores, sin GitHub Actions?',
    a: 'Sí, con una deploy key. Inicia sesión como miembro en cada servidor, abre la app, Desplegar un release, y presiona Crear mi deploy key. Muestra dos líneas una sola vez: la dirección del servidor y la key. Guarda las líneas de cada servidor en .deployd/<app>.env dentro de tu checkout y ejecuta python3 scripts/deployd_release.py <app>. Publica el release y lo despliega servidor por servidor, en el orden del archivo, y se detiene en el primero que falle. --only NODE2 despliega en un solo servidor y --no-deploy solo publica. Ese archivo debe quedar fuera de git; el ZIP de configuración trae un .gitignore para eso y el script se niega a correr si no es así.',
  },
  {
    q: 'Qué es una deploy key y quién puede tener una?',
    a: 'Una key personal que un miembro crea en Desplegar un release para iniciar deploys desde su propia máquina. Hay una por miembro en cada servidor, y crear una nueva reemplaza la anterior de inmediato. Solo funciona para las apps asignadas a ese miembro, y el deploy queda registrado con su nombre. Pide un release por nombre, así que el artefacto y su checksum siguen viniendo de GitHub. El administrador no tiene una: crea una cuenta de miembro para ti si quieres usarla. Es independiente del secreto de firma de la app que usa GitHub Actions.',
  },
  {
    q: 'Cómo revoco una deploy key?',
    a: 'El miembro puede eliminarla o reemplazarla en Desplegar un release. El administrador puede revocarla en Acceso del equipo, en la fila del miembro. También deja de funcionar cuando el miembro se deshabilita, se elimina o pierde la asignación de la app. Cada servidor tiene sus propias keys, así que revócala en cada servidor donde se creó.',
  },
  {
    q: 'Cómo hago rollback?',
    a: 'Administrar versiones, elige la versión retenida, Activar. Pasa por cutover, restart y salud como un deploy, sin descargar ni migrar. El código viejo debe seguir funcionando con la base actual; usa migraciones expand/contract.',
  },
  {
    q: 'Qué significan superseded y cancelled?',
    a: 'Superseded: un deploy más nuevo de la misma app entró en cola antes de que este empezara, así que solo corre el más nuevo. Cancelled: lo cancelaste desde el historial mientras seguía en cola. Los deploys en ejecución no se cancelan.',
  },
  {
    q: 'Qué hace Congelar?',
    a: 'Una app congelada rechaza los deploys de CI con HTTP 423 hasta que la descongeles. La activación local y el rollback siguen funcionando. Úsalo en incidentes o ventanas de mantenimiento.',
  },
  {
    q: 'Cómo sé que la versión nueva es la que realmente sirve?',
    a: 'Configura una expectativa de salud: una subcadena del cuerpo o un header que contenga {commit_sha}. Si la app sigue respondiendo con el SHA viejo tras el restart, el deploy falla y hace rollback en vez de pasar con un 200 de un proceso viejo.',
  },
  {
    q: 'Dónde está el certificado TLS y cómo uso el mío?',
    a: 'En /etc/deployd/tls/ en el servidor: deployd.crt y deployd.key, solo root, generados por el instalador para el dominio público. La API pública responde solo en el 443 con ese certificado y el puerto 80 redirige, que es lo que necesita el modo Full de Cloudflare. Para Full (strict), reemplaza ambos archivos por un certificado y clave de Cloudflare Origin CA con los mismos nombres y recarga Nginx; el instalador no toca un certificado que no generó.',
  },
  {
    q: 'Cómo actualizo deployd?',
    a: 'En el servidor ejecuta /opt/deployd/deploy/update-ubuntu.sh. Trae los cambios, corre las pruebas y el build antes de detener, se niega a detener mientras hay un deploy en ejecución, respalda la base de estado y reinicia. deployd no puede desplegarse a sí mismo por su propia cola; el restart mataría el deploy en curso.',
  },
  {
    q: 'La ruta del sitio volvió a ser una carpeta. Qué hago?',
    a: 'La pestaña Sitio lo reporta como sin conexión y ofrece Reparar conexión: la carpeta que reemplazó el enlace se mueve a /var/lib/deployd-connect (no se borra nada) y la ruta vuelve a ser un enlace a current. La tarjeta de estado muestra siempre el estado de la ruta del sitio, cada deploy registra un paso website que avisa cuando la ruta no está enlazada, y deployd check también avisa.',
  },
  {
    q: 'El sitio puede vivir fuera de /var/www?',
    a: 'Sí. El helper root conecta hijos directos de las raíces de sitios listadas en /etc/deployd/site-roots en el servidor; /var/www siempre está incluido. Agrega una línea por raíz extra (por ejemplo /srv/sites), vuelve a ejecutar el instalador para que verifique que esa raíz es de root y no es escribible por grupo u otros, y usa la ruta personalizada en la app. El enlace es el mismo: /srv/sites/example.com pasa a ser un link al release de la app.',
  },
  {
    q: 'Cómo despliego la misma app en dos servidores espejo?',
    a: 'Ejecuta deployd en cada nodo y registra la app en ambos, cada uno con su propio secreto. En la pestaña de GitHub Actions llena Destinos de despliegue con un nombre por nodo (node1, node2). El workflow generado publica el artefacto una vez y un job matriz notifica a cada nodo usando DEPLOYD_URL_NODE1 y DEPLOYD_SECRET_NODE1 y así sucesivamente. Si un nodo falla la ejecución queda en rojo; los demás terminan igual.',
  },
  {
    q: 'La UI se actualiza sola?',
    a: 'Sí, cada minuto mientras la pestaña está visible, lo que mantiene el servidor casi en reposo. El botón Actualizar de la barra superior o la tecla r actualizan de inmediato. CI sigue consultando su propio deploy hasta que termina.',
  },
  {
    q: 'Puedo editar el archivo .env de una app desde aquí?',
    a: 'Sí, si el servidor tiene habilitado el editor de .env. Edita la app, define Ruta del archivo de entorno (por ejemplo /etc/apps-env/myapp/myapp.env) y aparece la pestaña Archivo de entorno. Los valores están ocultos hasta que los muestres, y cada guardado conserva la versión anterior en el servidor para poder restaurarla. Antes de guardar ves qué variables se agregan, cambian y eliminan; eliminar variables pide el nombre de la app. Con el restart activo, si el restart o el health check falla se vuelve a poner el archivo anterior automáticamente. El audit log registra qué claves cambiaron, nunca los valores. Cada servidor tiene su propio archivo, así que repite el cambio en cada nodo.',
  },
  {
    q: 'Puedo darle a alguien del equipo acceso solo a algunas aplicaciones?',
    a: 'Sí. Abre Acceso del equipo en la barra superior, agrega un miembro y activa las aplicaciones que debe tener. Inicia sesión con su propio usuario y contraseña, nunca con el token de administración. En esas aplicaciones puede seguir y repetir deploys, activar una versión anterior, congelar deploys y editar el archivo .env. No puede ver otras aplicaciones, cambiar cómo está configurada una aplicación, manejar secrets ni agregar usuarios. Sus acciones quedan en el audit log con su nombre. Las cuentas son por servidor.',
  },
]

export const HELP = { en, es }
