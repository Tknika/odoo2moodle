"""CLI: odoo2moodle {credentials,search,export} (+ discover, de mantenimiento).
`sync` y `run` (Moodle) se añadirán cuando esté el token."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import credentials
from .config import load_config
from .exporter import export_edition

PROJECT_ROOT = Path.cwd()


def _odoo(cfg):
    from .odoo_client import OdooClient
    o = cfg.odoo
    return OdooClient(o["url"], o.get("db", ""), o["username"], credentials.get_secret("odoo_password"))


def cmd_search(args, cfg):
    """Busca ediciones por nombre y muestra cuántas solicitudes tiene cada una por estado."""
    o = cfg.odoo
    odoo = _odoo(cfg)
    editions = odoo.search_read(o["edition_model"], [("name", "ilike", args.text)], ["id", "name"],
                                order="id desc")
    if not editions:
        print(f"Ninguna edición contiene '{args.text}'")
        return 1
    counts: dict[int, dict[str, int]] = {e["id"]: {} for e in editions}
    for r in odoo.search_read(o["admission_model"], [(o["edition_field"], "in", list(counts))],
                              [o["edition_field"], o["state_field"]]):
        c = counts[r[o["edition_field"]][0]]
        c[r[o["state_field"]]] = c.get(r[o["state_field"]], 0) + 1
    print(f"{'ID':>6}  {'Edición':50} Solicitudes por estado")
    for e in editions:
        states = "  ".join(f"{k}:{v}" for k, v in sorted(counts[e["id"]].items())) or "—"
        print(f"{e['id']:>6}  {e['name'][:50]:50} {states}")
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


def main(argv=None):
    p = argparse.ArgumentParser(prog="odoo2moodle")
    p.add_argument("-c", "--config", default="config.toml")
    # `discover` existe pero no se anuncia: es una herramienta de mantenimiento (ver README)
    sub = p.add_subparsers(dest="cmd", required=True, metavar="{credentials,search,export}")

    c = sub.add_parser("credentials", help="Guardar secretos en el llavero del sistema")
    c.add_argument("which", nargs="?", choices=["odoo", "moodle"], help="solo uno de los dos")
    se = sub.add_parser("search", help="Odoo: buscar ediciones por nombre (ID y solicitudes por estado)")
    se.add_argument("text", help="Parte del nombre de la edición")
    d = sub.add_parser("discover")  # mantenimiento: lista campos de modelos de Odoo
    d.add_argument("models", nargs="*")

    export_opts = argparse.ArgumentParser(add_help=False)
    export_opts.add_argument("--state", help="Estado(s) de la solicitud a exportar, separados por comas "
                                             "(por defecto el de config.toml, 'done'). Ej.: --state draft")

    e = sub.add_parser("export", parents=[export_opts], help="Odoo -> carpeta/{curso.json,personas.csv}")
    e.add_argument("edition", help="ID (el número id= de la URL de Odoo) o nombre exacto de la edición")

    args = p.parse_args(argv)
    if args.cmd == "credentials":
        return credentials.prompt_and_store(args.which)
    try:
        cfg = load_config(args.config)
    except FileNotFoundError as e:
        print(f"✘ {e}", file=sys.stderr)
        return 1
    handler = {"search": cmd_search, "discover": cmd_discover, "export": cmd_export}[args.cmd]
    try:
        rc = handler(args, cfg)
    except (LookupError, ValueError, PermissionError, RuntimeError) as e:
        print(f"\n✘ {e}", file=sys.stderr)
        return 1
    return rc if isinstance(rc, int) else 0


if __name__ == "__main__":
    sys.exit(main())
