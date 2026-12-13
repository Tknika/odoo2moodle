# odoo2moodle

Crea en Moodle el curso de una edición de OpenEduCat/Odoo (`op.batch`) y
matricula a las personas: la de "Permisos" como gestor, los profesores como
profesores con permiso de edición y los alumnos admitidos (estado "Hecho")
como estudiantes. Usuario de Moodle = DNI en minúsculas.

> **En desarrollo.** Por ahora solo está la parte de Odoo (`search`, `export`).
> La parte de Moodle (`sync`, `run`) llegará cuando esté el token del servicio web.

## Instalación

    git clone https://github.com/Tknika/odoo2moodle.git
    cd odoo2moodle
    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
    cp config.example.toml config.toml        # y rellenar
    .venv/bin/odoo2moodle credentials          # secretos -> llavero del sistema

## Uso

    odoo2moodle search "<parte del nombre>"     # Odoo: ID de la edición y solicitudes por estado
    odoo2moodle export <ID>                     # -> "<Nombre de la edición>/{curso.json,personas.csv}"

`<ID>` es el número que aparece en la URL de Odoo al abrir la edición
(`...&id=<ID>&view_type=form&model=op.batch`).

Ficheros en la carpeta de cada curso (permisos 600):

- `curso.json`: datos de la edición (nombre, área, fechas de inicio y fin) y,
  cuando exista, la categoría y el curso de Moodle elegidos.
- `personas.csv`: gestor, profesores y alumnos (columna `rol`). Se regenera
  en cada `export`.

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
