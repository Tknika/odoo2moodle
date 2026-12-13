"""CLI: odoo2moodle {credentials,search,export,sync,run} (+ discover, de mantenimiento).
Sin parámetros arranca el modo interactivo."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import credentials
from .config import load_config
from .exporter import COURSE_NAME, CSV_NAME, export_edition, find_editions, read_csv
from .interactive import print_editions, run_interactive
from .models import CourseInfo
from .syncer import EmailPolicy, Syncer, write_report

PROJECT_ROOT = Path.cwd()


def _odoo(cfg):
    from .odoo_client import OdooClient
    o = cfg.odoo
    return OdooClient(o["url"], o.get("db", ""), o["username"], credentials.get_secret("odoo_password"))


def _moodle(cfg):
    from .moodle_client import MoodleClient
    m = cfg.moodle
    if not m.get("url") or "<" in m["url"]:
        raise ValueError("Falta [moodle] url en config.toml")
    return MoodleClient(m["url"], credentials.get_secret("moodle_token"), m.get("verify_tls", True))


def cmd_search(args, cfg):
    """Busca ediciones por nombre y muestra cuántas solicitudes tiene cada una por estado."""
    editions = find_editions(_odoo(cfg), cfg, args.text)
    if not editions:
        print(f"Ninguna edición contiene '{args.text}'")
        return 1
    print_editions(editions)
    return 0


def cmd_discover(args, cfg):
    """Mantenimiento: lista los campos (nombre técnico, tipo, etiqueta) de los
    modelos indicados; por defecto, las solicitudes y las ediciones. Solo
    nombres de campos, ningún dato."""
    odoo = _odoo(cfg)
    print(f"✔ Conectado a Odoo (base de datos: {odoo.db})")
    models = args.models or [cfg.odoo["admission_model"], cfg.odoo["edition_model"]]
    for model in models:
        print(f"\n== Campos de {model} (nombre técnico, tipo, etiqueta):")
        fields = odoo.fields_get(model, cfg.odoo.get("lang"))
        for name, meta in sorted(fields.items()):
            rel = f" -> {meta['relation']}" if meta.get("relation") else ""
            print(f"   {name:35} {meta['type']:10} {meta['string']}{rel}")
    if not args.models:
        print("\nPara ver los campos de un modelo al que apunta un campo (p. ej. el de los "
              "profesores): odoo2moodle discover <modelo>")


def cmd_export(args, cfg):
    states = args.state.split(",") if args.state else None
    if states:
        print(f"⚠ Usando estado(s) {states} en lugar de '{cfg.odoo['state_done']}' (solo esta ejecución)")
    csv_path, course, problems, notes = export_edition(_odoo(cfg), cfg, args.edition, PROJECT_ROOT, states)
    print(f"✔ {csv_path}")
    print(f"✔ {csv_path.parent / 'curso.json'}  (código: {course.code or '—'}, inicio: {course.start_date or '—'}, "
          f"fin: {course.end_date or '—'}, área: {course.area or '—'})")
    for n in notes:
        print(f"  ℹ {n}")
    for p in problems:
        print(f"  ⚠ {p}")
    return csv_path, course


def sync_folder(cfg, folder: Path, *, apply: bool, yes: bool = False, category: int | None = None,
                email_policy: EmailPolicy = EmailPolicy.OVERWRITE, moodle=None) -> int:
    """Sin apply solo enseña el plan. Con apply lo enseña, pide confirmación
    (salvo yes) y lo aplica."""
    if folder.is_file():
        folder = folder.parent
    course_path, csv_path = folder / COURSE_NAME, folder / CSV_NAME
    if not course_path.exists() or not csv_path.exists():
        raise LookupError(f"En '{folder}' no están {COURSE_NAME} y {CSV_NAME}: ejecuta antes `export`")
    course, people = CourseInfo.load(course_path), read_csv(csv_path)
    print(f"Sincronizando '{course.name}' ({len(people)} filas en {CSV_NAME})"
          + ("" if apply else " [SOLO PLAN: no se modifica nada]"))
    syncer = Syncer(moodle or _moodle(cfg), cfg.moodle, dry_run=not apply, assume_yes=yes,
                    email_policy=email_policy)
    result = syncer.sync(course, people, category)
    if not apply:
        print(f"\nPara aplicarlo: odoo2moodle sync \"{folder}\" --apply")
        return 0
    if not result.applied:
        print("Cancelado. No se ha modificado nada en Moodle.")
        return 1
    course.moodle_course_id, course.moodle_category_id = result.course_id, result.category_id
    course.save(course_path)
    print(f"\nInforme: {write_report(result, folder)}")
    print(f"Curso: {result.course_url}")
    print(f"{'✔' if result.ok else '✘'} Matriculados en Moodle: {result.enrolled} | esperados: {result.expected}")
    for m in result.role_mismatches:
        print(f"  ✘ {m}")
    return 0 if result.ok else 2


def cmd_sync(args, cfg, folder: Path | None = None):
    return sync_folder(cfg, folder or Path(args.folder), apply=args.apply, yes=args.yes,
                       category=args.category, email_policy=EmailPolicy(args.on_email_mismatch))


def cmd_run(args, cfg):
    csv_path, _ = cmd_export(args, cfg)
    print()
    return cmd_sync(args, cfg, csv_path.parent)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="odoo2moodle", description="Sin parámetros: modo interactivo.")
    p.add_argument("-c", "--config", default="config.toml")
    # `discover` existe pero no se anuncia: es una herramienta de mantenimiento (ver README)
    sub = p.add_subparsers(dest="cmd", metavar="{credentials,search,export,sync,run}")

    c = sub.add_parser("credentials", help="Guardar secretos en el llavero del sistema")
    c.add_argument("which", nargs="?", choices=["odoo", "moodle"], help="solo uno de los dos")
    se = sub.add_parser("search", help="Odoo: buscar ediciones por nombre (ID y solicitudes por estado)")
    se.add_argument("text", help="Parte del nombre de la edición")
    d = sub.add_parser("discover")  # mantenimiento: lista campos de modelos de Odoo
    d.add_argument("models", nargs="*")

    export_opts = argparse.ArgumentParser(add_help=False)
    export_opts.add_argument("--state", help="Estado(s) de la solicitud a exportar, separados por comas "
                                             "(por defecto el de config.toml, 'done'). Ej.: --state draft")

    sync_opts = argparse.ArgumentParser(add_help=False)
    sync_opts.add_argument("--apply", action="store_true",
                           help="Aplicar los cambios en Moodle (sin esto solo se enseña el plan)")
    sync_opts.add_argument("--yes", action="store_true",
                           help="Con --apply, no preguntar (para automatizar). Solo reutiliza un curso "
                                "con el nº ID de la edición")
    sync_opts.add_argument("--category", type=int, help="ID de la categoría de Moodle (si no, se elige de una lista)")
    sync_opts.add_argument("--on-email-mismatch", choices=[e.value for e in EmailPolicy], default="overwrite",
                           help="Si el email de Moodle no coincide con el de Odoo (por defecto: overwrite)")

    e = sub.add_parser("export", parents=[export_opts], help="Odoo -> carpeta/{curso.json,personas.csv}")
    e.add_argument("edition", help="ID (el número id= de la URL de Odoo) o nombre exacto de la edición")
    s = sub.add_parser("sync", parents=[sync_opts], help="carpeta del curso -> plan de Moodle (--apply: aplicarlo)")
    s.add_argument("folder", help="Carpeta del curso (la que crea export)")
    r = sub.add_parser("run", parents=[sync_opts, export_opts], help="export + sync")
    r.add_argument("edition")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.cmd == "credentials":
        return credentials.prompt_and_store(args.which)
    try:
        cfg = load_config(args.config)
    except FileNotFoundError as e:
        print(f"✘ {e}", file=sys.stderr)
        return 1
    try:
        if args.cmd is None:
            rc = run_interactive(cfg, _odoo, sync_folder, PROJECT_ROOT)
        else:
            handler = {"search": cmd_search, "discover": cmd_discover, "export": cmd_export,
                       "sync": cmd_sync, "run": cmd_run}[args.cmd]
            rc = handler(args, cfg)
    except (KeyboardInterrupt, EOFError):
        print("\nCancelado.", file=sys.stderr)
        return 130
    except (LookupError, ValueError, PermissionError, RuntimeError) as e:
        print(f"\n✘ {e}", file=sys.stderr)
        return 1
    return rc if isinstance(rc, int) else 0


if __name__ == "__main__":
    sys.exit(main())
