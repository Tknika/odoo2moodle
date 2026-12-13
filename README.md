# odoo2moodle

Crea en Moodle el curso de una edición de OpenEduCat/Odoo (`op.batch`) y
matricula a las personas: la de "Permisos" como gestor, los profesores como
profesores con permiso de edición y los alumnos admitidos (estado "Hecho")
como estudiantes. Usuario de Moodle = DNI en minúsculas.

Es idempotente: cada ejecución deja las matrículas del curso como dice Odoo.

## Instalación

    git clone https://github.com/Tknika/odoo2moodle.git
    cd odoo2moodle
    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
    cp config.example.toml config.toml        # y rellenar
    .venv/bin/odoo2moodle credentials          # secretos -> llavero del sistema

## Uso

La forma más sencilla es el modo interactivo:

    odoo2moodle

Pregunta qué curso buscar, enseña las ediciones encontradas para elegir una
por número, muestra lo que se va a descargar de Odoo (fechas, gestores,
profesores y alumnos, avisos) y, si se confirma, lo guarda y prepara el plan
de Moodle. Nada cambia en Moodle hasta responder «s» a «¿Aplicar estos
cambios?». Ctrl+C sale en cualquier momento sin modificar nada.

También por comandos:

    odoo2moodle search "<parte del nombre>"     # Odoo: ID, código, inicio y solicitudes por estado
    odoo2moodle export <ID>                     # -> "<Nombre de la edición>/{curso.json,personas.csv}"
    odoo2moodle sync "<Nombre de la edición>"   # SOLO enseña el plan (y prueba la conexión)
    odoo2moodle sync "<Nombre de la edición>" --apply   # enseña el plan, pide confirmación y lo aplica
    odoo2moodle run <ID> [--apply]              # export + sync

Por precaución, `sync` y `run` no modifican Moodle salvo con `--apply`. Para
automatizar sin preguntas: `run <ID> --apply --yes --category <ID>`.

`<ID>` es el número que aparece en la URL de Odoo al abrir la edición
(`...&id=<ID>&view_type=form&model=op.batch`).

`sync` primero lee Moodle sin tocar nada y enseña un plan: si hay que crear el
curso (y en qué categoría), qué usuarios se crean o actualizan, quién se
matricula con qué rol y quién se desmatricula. Solo con `--apply` y tras
confirmarlo:

1. Crea los usuarios que faltan (usuario = DNI en minúsculas, autenticación
   manual). **Moodle genera la contraseña y se la envía por email.** A los que
   ya existen les corrige nombre y email (`--on-email-mismatch ask|overwrite|keep`,
   por defecto `overwrite`).
2. Si el curso no existe, lo crea con nombre largo y corto iguales al de Odoo,
   número de ID = Código de la edición, fechas de inicio y fin de Odoo (la de
   fin no impide a los alumnos seguir entrando) y visible según `config.toml`.
   Si ya existe, enseña sus datos y pregunta antes de sincronizar.
3. Matricula a cada persona una sola vez con su rol de más rango (gestor >
   profesor > alumno) y desmatricula a quien tenga uno de esos roles y ya no
   esté en Odoo. Las matrículas con otros roles no se tocan.
4. Comprueba que los matriculados coinciden con lo esperado y escribe
   `informe_sync.csv`.

Categoría: se buscan en Moodle las categorías cuyo nombre coincide con el
"Área" de Odoo (en euskera o castellano) y se elige una de su rama de una
lista. Con `--category <ID>` no se pregunta. La elección se guarda en
`curso.json`.

Ficheros en la carpeta de cada curso (permisos 600):

- `curso.json`: datos de la edición (nombre, área, fechas de inicio y fin) y,
  cuando exista, la categoría y el curso de Moodle elegidos.
- `personas.csv`: gestor, profesores y alumnos (columna `rol`; quien tiene
  varios roles aparece una vez por rol). Se regenera en cada `export`.
- `informe_sync.csv`: qué se ha hecho con cada persona en la última ejecución.

## Servicio web de Moodle

Hace falta un token de un servicio externo (Administración del sitio →
Servidor → Servicios web) con estas funciones; si falta alguna, `sync` lo dice:

    core_webservice_get_site_info  core_course_get_categories
    core_course_get_courses_by_field  core_course_create_courses
    core_user_get_users_by_field  core_user_create_users  core_user_update_users
    core_enrol_get_enrolled_users  enrol_manual_enrol_users
    enrol_manual_unenrol_users  core_role_unassign_roles

El token se guarda con `odoo2moodle credentials moodle`.

El `.gitignore` es una lista blanca: las carpetas con datos personales y
`config.toml` nunca se suben a git.

## Mantenimiento

Si cambian los campos en Odoo y `export` falla o deja columnas vacías,
`odoo2moodle discover` (no aparece en la ayuda) lista los campos de las
solicitudes (`op.admission`) y de las ediciones (`op.batch`) con su nombre
técnico y su etiqueta en castellano; `odoo2moodle discover <modelo>` hace lo
mismo con cualquier otro modelo (p. ej. al que apuntan los profesores). Con
eso se corrigen las secciones `[odoo.*]` de `config.toml`.

Si `export` no encuentra ninguna solicitud, muestra un diagnóstico: los estados
posibles, cuántas solicitudes tiene la edición en cada estado y otros campos
que enlazan con la edición.
