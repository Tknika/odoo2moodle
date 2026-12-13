"""Modo interactivo (`odoo2moodle` sin parámetros):
buscar -> elegir edición -> vista previa de Odoo -> guardar -> plan de Moodle -> aplicar.
Cancelar en cualquier paso no modifica nada en Moodle."""
from __future__ import annotations

from pathlib import Path

from .exporter import course_folder, fetch_edition, find_editions, save_edition
from .models import ROLES, CourseInfo, Person
from .syncer import confirm

PLURAL = {"gestor": "Gestores", "profesor": "Profesores", "alumno": "Alumnos"}


def print_editions(editions: list[dict], numbered: bool = False) -> None:
    first = f"{'Nº':>3}  " if numbered else ""
    print(f"{first}{'ID':>6}  {'Código':10} {'Inicio':10}  {'Edición':45} Solicitudes por estado")
    for i, e in enumerate(editions, 1):
        states = "  ".join(f"{k}:{v}" for k, v in sorted(e["counts"].items())) or "—"
        num = f"{i:>3}  " if numbered else ""
        print(f"{num}{e['id']:>6}  {e['code'][:10] or '—':10} {e['start_date'] or '—':10}  "
              f"{e['name'][:45]:45} {states}")


def choose_edition(odoo, cfg) -> dict | None:
    while True:
        text = input("\n¿Qué curso buscas? (parte del nombre; vacío = salir): ").strip()
        if not text:
            return None
        editions = find_editions(odoo, cfg, text)
        if not editions:
            print(f"Ninguna edición contiene '{text}'.")
            continue
        print()
        print_editions(editions, numbered=True)
        while True:
            a = input("\nNúmero de la edición (vacío = buscar otra vez): ").strip()
            if not a:
                break
            if a.isdigit() and 1 <= int(a) <= len(editions):
                return editions[int(a) - 1]
            print(f"Escribe un número entre 1 y {len(editions)}.")


def show_preview(course: CourseInfo, people: list[Person], problems: list[str], notes: list[str]) -> None:
    print(f"\n== Datos de Odoo (todavía no se ha guardado nada)\n"
          f"  Edición: {course.name}\n"
          f"  Código: {course.code or '—'} | Área: {course.area or '—'}\n"
          f"  Inicio: {course.start_date or '—'} | Fin: {course.end_date or '—'}")
    for rol in ROLES:
        group = [p for p in people if p.rol == rol]
        print(f"\n  {PLURAL[rol]} ({len(group)}):")
        for p in sorted(group, key=lambda p: p.last_name):
            print(f"    {p.dni:10} {p.full_name:40} {p.email}")
    if notes or problems:
        print()
    for n in notes:
        print(f"  ℹ {n}")
    for p in problems:
        print(f"  ⚠ {p}")


def run_interactive(cfg, odoo_factory, sync_folder, base_dir: Path) -> int:
    """sync_folder(cfg, folder, apply=True) hace el plan, pide confirmación y aplica."""
    print("odoo2moodle — modo interactivo (Ctrl+C para salir en cualquier momento)")
    odoo = odoo_factory(cfg)
    edition = choose_edition(odoo, cfg)
    if not edition:
        print("Hasta luego. No se ha modificado nada.")
        return 0
    course, people, problems, notes = fetch_edition(odoo, cfg, str(edition["id"]))
    show_preview(course, people, problems, notes)
    folder = course_folder(course, base_dir)
    if not confirm(f"\n¿Guardar estos datos en '{folder.name}/' y preparar el plan de Moodle?"):
        print("Cancelado. No se ha guardado ni modificado nada.")
        return 1
    csv_path = save_edition(course, people, base_dir)
    print(f"✔ Guardado en {csv_path.parent}\n")
    return sync_folder(cfg, csv_path.parent, apply=True)
