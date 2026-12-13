"""Paso 1: Odoo -> carpeta del curso con curso.json (la edición) y personas.csv
(gestor, profesores y alumnos)."""
from __future__ import annotations

import csv
import time
from pathlib import Path

from .config import Config
from .models import CSV_COLUMNS, ROLES, CourseInfo, Person
from .normalize import dni_is_valid, normalize_dni, normalize_name, parse_date, safe_folder_name
from .odoo_client import OdooClient, m2o_text

CSV_NAME = "personas.csv"
COURSE_NAME = "curso.json"


def resolve_edition(odoo: OdooClient, cfg: Config, edition: str) -> tuple[int, str]:
    """Acepta el ID numérico (el de la URL) o el nombre exacto de la edición."""
    model = cfg.odoo["edition_model"]
    domain = [("id", "=", int(edition))] if edition.isdigit() else [("name", "=", edition)]
    found = odoo.search_read(model, domain, ["id", "name"])
    if len(found) != 1:
        hint = ", ".join(f"{r['id']}={r['name']}" for r in found) or "ninguna"
        raise LookupError(f"Edición '{edition}' no encontrada de forma única ({hint})")
    return found[0]["id"], found[0]["name"]


def _person(rol: str, r: dict, fm: dict[str, str]) -> Person:
    """Construye una persona a partir de un registro de Odoo y del mapa
    columna -> campo técnico de config.toml (los campos vacíos se ignoran)."""
    get = lambda key: m2o_text(r.get(fm[key])) if fm.get(key) else ""
    surnames = " ".join(p for p in (get("middle_name"), get("last_name")) if p)
    return Person(
        rol=rol,
        dni=normalize_dni(get("dni")),
        first_name=normalize_name(get("first_name")),
        last_name=normalize_name(surnames, capitalize_first=False),
        email=get("email").strip().lower(),
        mobile=get("mobile").strip(),
        center=get("center").strip(),
        application_date=get("application_date"),
    )


def _wanted(fm: dict[str, str]) -> list[str]:
    return sorted({v for v in fm.values() if v})


def find_editions(odoo: OdooClient, cfg: Config, text: str) -> list[dict]:
    """Ediciones cuyo nombre contiene `text` (las más nuevas primero), con su
    código, fecha de inicio y número de solicitudes por estado."""
    o, b = cfg.odoo, {"code": "code", **cfg.odoo.get("batch", {})}
    extra = [f for f in (b.get("code"), b.get("start_date")) if f]
    editions = odoo.search_read(o["edition_model"], [("name", "ilike", text)], ["id", "name", *extra],
                                order="id desc")
    counts: dict[int, dict[str, int]] = {e["id"]: {} for e in editions}
    if counts:
        for r in odoo.search_read(o["admission_model"], [(o["edition_field"], "in", list(counts))],
                                  [o["edition_field"], o["state_field"]]):
            c = counts[r[o["edition_field"]][0]]
            c[r[o["state_field"]]] = c.get(r[o["state_field"]], 0) + 1
    return [{"id": e["id"], "name": e["name"],
             "code": m2o_text(e.get(b.get("code"))) if b.get("code") else "",
             "start_date": parse_date(m2o_text(e.get(b.get("start_date")))) if b.get("start_date") else "",
             "counts": counts[e["id"]]} for e in editions]


def fetch_students(odoo: OdooClient, cfg: Config, edition_id: int,
                   states: list[str] | None = None) -> list[Person]:
    domain = [
        (cfg.odoo["edition_field"], "=", edition_id),
        (cfg.odoo["state_field"], "in", states or [cfg.odoo["state_done"]]),
    ]
    records = odoo.search_read(cfg.odoo["admission_model"], domain, _wanted(cfg.field_map))
    return [_person("alumno", r, cfg.field_map) for r in records]


def fetch_course(odoo: OdooClient, cfg: Config, edition_id: int) -> tuple[CourseInfo, dict]:
    """Lee la edición. Devuelve también el registro en bruto, para los profesores."""
    b = {"code": "code", **cfg.odoo.get("batch", {})}  # "code" aunque falte en config.toml
    wanted = {"name", *(v for v in b.values() if v)}
    rec = odoo.read(cfg.odoo["edition_model"], [edition_id], sorted(wanted))[0]
    get = lambda key: m2o_text(rec.get(b[key])) if b.get(key) else ""
    area = get("area")
    if area:  # si es un selection llega la clave técnica: se cambia por la etiqueta
        meta = odoo.fields_get(cfg.odoo["edition_model"], cfg.odoo.get("lang")).get(b["area"], {})
        area = dict(meta.get("selection") or []).get(area, area)
    info = CourseInfo(odoo_id=edition_id, name=rec["name"], code=get("code"), area=area,
                      start_date=parse_date(get("start_date")), end_date=parse_date(get("end_date")),
                      exported_at=time.strftime("%Y-%m-%d %H:%M"))
    return info, rec


def _ids(value) -> list[int]:
    """many2one -> [id, 'Nombre'] ; x2many -> [id, id, ...] ; vacío -> False."""
    if isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[1], str):
        return [value[0]]
    return list(value or [])


def fetch_staff(odoo: OdooClient, cfg: Config, batch_rec: dict) -> tuple[list[Person], list[str]]:
    """Gestor (pestaña "Permisos") y profesores (pestaña "Profesores") de la edición.
    El campo de op.batch suele apuntar a una tabla intermedia (op.batch.faculty,
    op.batch.administrator); `*_link` es el campo de esa tabla que apunta a la
    persona. Sin `*_link`, el campo apunta directamente a la persona."""
    b = cfg.odoo.get("batch", {})
    people, problems = [], []
    fields_cache: dict[str, dict] = {}

    def relation(model: str, field: str) -> str:
        if model not in fields_cache:
            fields_cache[model] = odoo.fields_get(model)
        return fields_cache[model][field]["relation"]

    for rol, key, section in (("gestor", "manager", "manager_fields"),
                              ("profesor", "teachers", "teacher_fields")):
        field, link, fm = b.get(key), b.get(f"{key}_link"), cfg.odoo.get(section, {})
        if not field or not fm.get("dni"):
            problems.append(f"{rol}: sin configurar ([odoo.batch] {key} y [odoo.{section}] en config.toml)")
            continue
        model, ids = relation(cfg.odoo["edition_model"], field), _ids(batch_rec.get(field))
        if ids and link:  # salto por la tabla intermedia
            rows = odoo.read(model, ids, [link])
            model = relation(model, link)
            ids = list(dict.fromkeys(i for r in rows for i in _ids(r.get(link))))
        if not ids:
            problems.append(f"{rol}: la edición no tiene ninguno en '{field}'")
            continue
        people += [_person(rol, r, fm) for r in odoo.read(model, ids, _wanted(fm))]
    return people, problems


def keep_highest_role(people: list[Person]) -> tuple[list[Person], list[str]]:
    """personas.csv guarda todos los roles de cada persona, pero en Moodle se
    matricula una sola vez, con el de más rango (orden de ROLES)."""
    best: dict[str, Person] = {}
    roles: dict[str, list[str]] = {}
    for p in people:
        if not p.dni:  # sin DNI no se puede agrupar; validate() lo avisa
            best[f"?{id(p)}"] = p
            continue
        roles.setdefault(p.dni, []).append(p.rol)
        if p.dni not in best or ROLES.index(p.rol) < ROLES.index(best[p.dni].rol):
            best[p.dni] = p
    notes = [f"{best[dni].full_name}: {' y '.join(dict.fromkeys(r))} -> en Moodle será {best[dni].rol}"
             for dni, r in roles.items() if len(set(r)) > 1]
    return list(best.values()), notes


def validate(people: list[Person]) -> list[str]:
    problems, seen = [], set()
    for p in people:
        who = f"{p.full_name} ({p.rol})"
        if not p.dni:
            problems.append(f"{who}: sin DNI")
        elif not dni_is_valid(p.dni):
            problems.append(f"{who}: DNI/NIE con formato o letra incorrecta ({p.dni})")
        if p.dni and (p.rol, p.dni) in seen:
            problems.append(f"{who}: DNI duplicado ({p.dni})")
        seen.add((p.rol, p.dni))
        if not p.email:
            problems.append(f"{who}: sin email")
    return problems


def write_csv(people: list[Person], folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / CSV_NAME
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        w.writerows(p.to_row() for p in sorted(people, key=lambda p: (ROLES.index(p.rol), p.last_name)))
    path.chmod(0o600)  # datos personales
    return path


def read_csv(path: Path) -> list[Person]:
    with path.open(newline="", encoding="utf-8") as f:
        return [Person.from_row(r) for r in csv.DictReader(f)]


def diagnose_empty(odoo: OdooClient, cfg: Config, edition_id: int) -> None:
    """Explica por qué no se ha encontrado ninguna solicitud. Solo muestra
    recuentos y nombres de campos: ningún dato personal."""
    o = cfg.odoo
    adm, state_f = o["admission_model"], o["state_field"]
    fields = odoo.fields_get(adm, o.get("lang"))
    print(f"\n🔎 Diagnóstico: 0 solicitudes con {o['edition_field']} = {edition_id} "
          f"y {state_f} = '{o['state_done']}'")

    print(f"\n  Valores posibles de '{state_f}' (técnico -> en pantalla):")
    for key, label in fields.get(state_f, {}).get("selection") or []:
        print(f"     {key:15} {label}")

    def by_state(domain):
        counts: dict[str, int] = {}
        for r in odoo.search_read(adm, domain, [state_f]):
            counts[r[state_f]] = counts.get(r[state_f], 0) + 1
        return counts

    print(f"\n  Solicitudes por estado con {o['edition_field']} = {edition_id}: "
          f"{by_state([(o['edition_field'], '=', edition_id)]) or 'ninguna'}")

    # ¿Hay otros caminos de op.admission a la edición?
    print("\n  Otros caminos posibles hacia la edición:")
    for name, meta in sorted(fields.items()):
        if meta["type"] != "many2one" or name == o["edition_field"]:
            continue
        if meta.get("relation") == o["edition_model"]:
            print(f"     {name}: {by_state([(name, '=', edition_id)]) or 'ninguna'}")
            continue
        try:  # un salto intermedio, p. ej. register_id.batch_id
            sub = odoo.fields_get(meta["relation"])
        except Exception:
            continue
        for sub_name, sub_meta in sub.items():
            if sub_meta["type"] == "many2one" and sub_meta.get("relation") == o["edition_model"]:
                path = f"{name}.{sub_name}"
                print(f"     {path}: {by_state([(path, '=', edition_id)]) or 'ninguna'}")


def fetch_edition(odoo: OdooClient, cfg: Config, edition: str, states: list[str] | None = None
                  ) -> tuple[CourseInfo, list[Person], list[str], list[str]]:
    """Lee la edición de Odoo sin escribir nada.
    Devuelve (datos del curso, personas, problemas, notas informativas)."""
    edition_id, _ = resolve_edition(odoo, cfg, edition)
    course, batch_rec = fetch_course(odoo, cfg, edition_id)
    students = fetch_students(odoo, cfg, edition_id, states)
    if not students:
        diagnose_empty(odoo, cfg, edition_id)
        raise LookupError(f"Ninguna solicitud encontrada para '{course.name}': no se escribe nada")
    staff, problems = fetch_staff(odoo, cfg, batch_rec)
    people = staff + students
    _, notes = keep_highest_role(people)  # solo para avisar; personas.csv lo guarda todo
    if not course.code:
        problems.append("la edición no tiene código ([odoo.batch] code)")
    if not course.start_date:
        problems.append("la edición no tiene fecha de inicio (o no se reconoce su formato)")
    if not course.end_date:
        problems.append("la edición no tiene fecha de fin (o no se reconoce su formato)")
    return course, people, problems + validate(people), notes


def course_folder(course: CourseInfo, base_dir: Path) -> Path:
    return base_dir / safe_folder_name(course.name)


def save_edition(course: CourseInfo, people: list[Person], base_dir: Path) -> Path:
    """Escribe personas.csv y curso.json; devuelve la ruta de personas.csv."""
    folder = course_folder(course, base_dir)
    csv_path = write_csv(people, folder)
    course_path = folder / COURSE_NAME
    if course_path.exists():  # conserva lo que ya decidió `sync` (categoría, curso)
        old = CourseInfo.load(course_path)
        course.moodle_category_id, course.moodle_course_id = old.moodle_category_id, old.moodle_course_id
    course.save(course_path)
    return csv_path


def export_edition(odoo: OdooClient, cfg: Config, edition: str, base_dir: Path,
                   states: list[str] | None = None) -> tuple[Path, CourseInfo, list[str], list[str]]:
    """Devuelve (personas.csv, datos del curso, problemas, notas informativas)."""
    course, people, problems, notes = fetch_edition(odoo, cfg, edition, states)
    return save_edition(course, people, base_dir), course, problems, notes
