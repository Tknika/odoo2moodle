"""Paso 2: curso.json + personas.csv -> Moodle. Primero se prepara un plan
leyendo Moodle (no se modifica nada), se enseña y se pide confirmación; luego:
  1. usuarios: se crean los que faltan (Moodle genera la contraseña y la envía
     por email) y se corrige email y nombre de los existentes
  2. curso: se crea si no existe (número de ID = Código de la edición)
  3. matrículas: cada persona una sola vez, con su rol de más rango
     (gestor > profesor > alumno); se desmatricula a quien ya no está
  4. verificación: matriculados en Moodle == personas esperadas
Es idempotente: ejecutarlo dos veces seguidas no cambia nada la segunda vez."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Callable

from .exporter import keep_highest_role
from .models import ROLES, CourseInfo, Person
from .moodle_client import MoodleClient, clean_name, name_variants
from .normalize import area_variants, dni_is_valid, match_key

DEFAULT_ROLE_IDS = {"gestor": 1, "profesor": 3, "alumno": 5}  # manager, editingteacher, student


class EmailPolicy(str, Enum):
    ASK = "ask"
    OVERWRITE = "overwrite"
    KEEP = "keep"


@dataclass
class Outcome:
    dni: str
    name: str
    rol: str
    action: str
    detail: str = ""


@dataclass
class SyncResult:
    outcomes: list[Outcome] = field(default_factory=list)
    course_id: int | None = None
    category_id: int | None = None
    course_url: str = ""
    enrolled: int | None = None        # matriculados en Moodle al terminar
    expected: int = 0
    role_mismatches: list[str] = field(default_factory=list)
    applied: bool = False

    def log(self, p: Person | None, action: str, detail: str = "", *, dni="", name="", rol="") -> None:
        o = Outcome(p.dni if p else dni, p.full_name if p else name, p.rol if p else rol, action, detail)
        self.outcomes.append(o)
        print(f"  [{action:14}] {o.dni:10} {o.rol:8} {o.name}  {detail}")

    @property
    def ok(self) -> bool:
        return self.enrolled == self.expected and not self.role_mismatches


def course_idnumber(course: CourseInfo) -> str:
    return course.code or f"odoo-batch-{course.odoo_id}"


def to_timestamp(iso: str) -> int:
    return int(datetime.combine(date.fromisoformat(iso), datetime.min.time()).timestamp())


def _fmt_ts(ts) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "—"


def ask_email(p: Person, old: str) -> str:
    """Devuelve 'overwrite' | 'keep' | 'overwrite_all' | 'keep_all'."""
    opts = {"s": "overwrite", "n": "keep", "S": "overwrite_all", "N": "keep_all"}
    while True:
        a = input(f"    Email distinto para {p.full_name}: Moodle='{old}' Odoo='{p.email}'.\n"
                  f"    ¿Sobrescribir? [s]í / [n]o / [S]í a todos / [N]o a todos: ").strip()
        if a in opts:
            return opts[a]


def confirm(question: str) -> bool:
    return input(f"{question} [s/N]: ").strip().lower() in ("s", "si", "sí")


def choose_category(options: list[tuple[int, str]], header: str) -> int:
    print(header)
    for i, (_, path) in enumerate(options, 1):
        print(f"  {i:3}) {path}")
    while True:
        a = input("Número de la categoría (vacío = cancelar): ").strip()
        if not a:
            raise LookupError("Cancelado: no se ha elegido categoría. No se ha modificado nada.")
        if a.isdigit() and 1 <= int(a) <= len(options):
            return options[int(a) - 1][0]


@dataclass
class _UserPlan:
    person: Person
    user: dict | None                       # usuario de Moodle (None = nuevo)
    changes: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


class Syncer:
    def __init__(self, moodle: MoodleClient, cfg_moodle: dict, *, dry_run: bool = False,
                 assume_yes: bool = False, email_policy: EmailPolicy = EmailPolicy.OVERWRITE,
                 ask: Callable[[Person, str], str] = ask_email,
                 confirm: Callable[[str], bool] = confirm,
                 choose: Callable[[list[tuple[int, str]], str], int] = choose_category):
        self.moodle = moodle
        self.cfg = cfg_moodle
        self.dry_run = dry_run
        self.assume_yes = assume_yes
        self.email_policy = email_policy
        self.ask = ask
        self.confirm = confirm
        self.choose = choose
        self.role_ids = {**DEFAULT_ROLE_IDS, **cfg_moodle.get("roles", {})}
        self.managed_roles = set(self.role_ids.values())
        self.category_label = ""
        self.lang = cfg_moodle.get("lang", "es")

    # ------------------------------------------------------------------------
    def sync(self, course: CourseInfo, people: list[Person], category: int | None = None) -> SyncResult:
        if not people:
            raise ValueError("personas.csv está vacío: no se sincroniza nada (evita vaciar el curso por error)")
        self.moodle.check_functions()
        result = SyncResult()

        # a) curso: ¿existe ya?
        existing = self._find_course(course)
        if existing:
            if not self._accept_existing(existing, course):
                raise LookupError("Cancelado. No se ha modificado nada.")
            result.course_id, result.category_id = existing["id"], existing.get("categoryid")
            enrolled = {(u.get("username") or "").lower(): u
                        for u in self.moodle.enrolled_users(existing["id"])}
        else:
            result.category_id = self._resolve_category(course, category)
            enrolled = {}

        # b) personas: una por DNI, con su rol de más rango
        people, _ = keep_highest_role(people)
        valid = []
        for p in people:
            if dni_is_valid(p.dni):
                valid.append(p)
            else:
                result.log(p, "skipped", "DNI vacío o no válido")
        users = {(u.get("username") or "").lower(): u
                 for u in self.moodle.users_by_username([p.dni for p in valid])} if valid else {}
        plans = [self._plan_user(p, users.get(p.dni)) for p in valid]

        # c) bajas: matriculados con un rol gestionado que ya no están en Odoo
        wanted = {p.dni for p in valid}
        leavers = [u for name, u in enrolled.items() if name not in wanted
                   and self._roles(u) & self.managed_roles]

        if not self._show_plan(course, existing, result.category_id, plans, enrolled, leavers):
            return result
        result.applied = True

        # d) aplicar
        ok_users: list[tuple[Person, int]] = []
        for up in plans:
            try:
                ok_users.append((up.person, self._apply_user(up, result)))
            except Exception as e:  # un fallo no detiene al resto; queda en el informe
                result.log(up.person, "error", str(e))
        if not existing:
            result.course_id = self.moodle.create_course(self._course_data(course, result.category_id))
            print(f"✔ Curso creado: {self.moodle.course_url(result.course_id)}")
        result.course_url = self.moodle.course_url(result.course_id)
        for p, user_id in ok_users:
            try:
                self._apply_enrolment(p, user_id, enrolled.get(p.dni), result)
            except Exception as e:
                result.log(p, "error", f"matrícula: {e}")
        for u in leavers:
            try:
                self.moodle.unenrol(result.course_id, u["id"])
                result.log(None, "unenrolled", "ya no está en Odoo", dni=u.get("username", ""),
                           name=u.get("fullname", ""))
            except Exception as e:
                result.log(None, "error", f"desmatricular: {e}", dni=u.get("username", ""))

        # e) verificación
        self._verify(result, {p.dni: self.role_ids[p.rol] for p, _ in ok_users})
        return result

    # --- curso -----------------------------------------------------------------
    def _find_course(self, course: CourseInfo) -> dict | None:
        found = self.moodle.courses_by_field("idnumber", course_idnumber(course))
        if not found:
            found = self.moodle.courses_by_field("shortname", course.name)
        return found[0] if found else None

    def _accept_existing(self, c: dict, course: CourseInfo) -> bool:
        """Enseña el curso que ya existe. Si tiene el número de ID de la edición
        se sigue directamente al plan (la confirmación es la de aplicarlo). Si
        solo coincide el nombre corto, se pregunta antes."""
        ours = c.get("idnumber") == course_idnumber(course)
        labels = {v: k for k, v in self.role_ids.items()}
        roles: dict[str, int] = {}
        for u in self.moodle.enrolled_users(c["id"]):
            for r in u.get("roles") or [{"roleid": None, "shortname": "sin rol"}]:
                name = labels.get(r.get("roleid")) or r.get("shortname", "?")
                roles[name] = roles.get(name, 0) + 1
        print(f"\nEl curso ya existe en Moodle:\n"
              f"    {c.get('fullname')}  (nombre corto: {c.get('shortname')}, nº ID: {c.get('idnumber') or '—'})\n"
              f"    {self.moodle.course_url(c['id'])}\n"
              f"    categoría: {clean_name(c.get('categoryname', ''), self.lang)}"
              f" | visible: {'sí' if c.get('visible') else 'no'}"
              f" | inicio: {_fmt_ts(c.get('startdate'))} | fin: {_fmt_ts(c.get('enddate'))}"
              f" | creado: {_fmt_ts(c.get('timecreated'))}\n"
              f"    matriculados ahora: "
              + (", ".join(f"{n} {r}" for r, n in sorted(roles.items())) or "ninguno"))
        if ours:
            return True
        print(f"    ⚠ Su número de ID no es '{course_idnumber(course)}': no lo ha creado odoo2moodle "
              "para esta edición (coincide el nombre corto).")
        if self.assume_yes:
            raise LookupError("Con --yes solo se reutiliza un curso con el número de ID de la edición.")
        return self.dry_run or self.confirm("¿Usar este curso para la edición?")

    def _resolve_category(self, course: CourseInfo, given: int | None) -> int:
        cats = self.moodle.categories()
        by_id = {c["id"]: c for c in cats}
        path = lambda c: " / ".join(clean_name(by_id[int(i)]["name"], self.lang)
                                    for i in c["path"].strip("/").split("/") if int(i) in by_id)
        for cid, origin in ((given, "--category"), (course.moodle_category_id, "curso.json")):
            if cid:
                if cid not in by_id:
                    raise LookupError(f"La categoría {cid} ({origin}) no existe en Moodle o no tienes acceso.")
                self.category_label = path(by_id[cid])
                print(f"Categoría ({origin}): {self.category_label}")
                return cid
        keys = {match_key(v) for v in area_variants(course.area)}
        parents = [c for c in cats if keys & {match_key(v) for v in name_variants(c["name"])}]
        if parents:
            ids = {p["id"] for p in parents}
            options = [c for c in cats if ids & {int(i) for i in c["path"].strip("/").split("/")}]
            header = f"\nCategorías dentro de '{path(parents[0])}' (área de Odoo):"
        else:
            options = cats
            header = f"\nNo hay ninguna categoría que coincida con el área '{course.area or '—'}'. Todas:"
        options = sorted(((c["id"], path(c)) for c in options), key=lambda o: o[1].lower())
        if self.assume_yes:
            raise LookupError("Falta la categoría: usa --category <ID> " +
                              "(" + "; ".join(f"{i}={p}" for i, p in options[:15]) + ")")
        cid = self.choose(options, header)
        self.category_label = dict(options)[cid]
        return cid

    def _course_data(self, course: CourseInfo, category_id: int) -> dict:
        data = {"fullname": course.name, "shortname": course.name, "categoryid": category_id,
                "idnumber": course_idnumber(course), "visible": int(self.cfg.get("course_visible", True))}
        if course.start_date:
            data["startdate"] = to_timestamp(course.start_date)
        if course.end_date:  # la fecha de fin no impide a los alumnos entrar ni trabajar
            data["enddate"] = to_timestamp(course.end_date)
        return data

    # --- usuarios ---------------------------------------------------------------
    def _plan_user(self, p: Person, u: dict | None) -> _UserPlan:
        up = _UserPlan(p, u)
        if not u:
            return up
        if u.get("suspended"):
            up.notes.append("⚠ usuario suspendido en Moodle")
        if (u.get("firstname") or "") != p.first_name:
            up.changes["firstname"] = p.first_name
        if (u.get("lastname") or "") != p.last_name:
            up.changes["lastname"] = p.last_name
        old = (u.get("email") or "").strip().lower()
        if p.email and old != p.email and self._should_overwrite(p, old):
            up.changes["email"] = p.email
        return up

    def _should_overwrite(self, p: Person, old: str) -> bool:
        if self.email_policy is EmailPolicy.ASK and not self.dry_run:
            answer = self.ask(p, old)
            if answer.endswith("_all"):
                self.email_policy = EmailPolicy(answer.removesuffix("_all"))
            return answer.startswith("overwrite")
        return self.email_policy is not EmailPolicy.KEEP

    def _apply_user(self, up: _UserPlan, result: SyncResult) -> int:
        p = up.person
        if up.user is None:
            uid = self.moodle.create_user({
                "username": p.dni, "auth": "manual", "createpassword": 1,  # Moodle la envía por email
                "firstname": p.first_name, "lastname": p.last_name, "email": p.email})
            result.log(p, "user_created", "Moodle le envía la contraseña por email")
            return uid
        if up.changes:
            self.moodle.update_user({"id": up.user["id"], **up.changes})
            result.log(p, "user_updated", "cambios: " + ", ".join(up.changes) + " ".join(["", *up.notes]))
        elif up.notes:
            result.log(p, "user_ok", " ".join(up.notes))
        return up.user["id"]

    # --- matrículas -------------------------------------------------------------
    @staticmethod
    def _roles(u: dict) -> set[int]:
        return {r["roleid"] for r in u.get("roles") or []}

    def _apply_enrolment(self, p: Person, user_id: int, enrolled: dict | None, result: SyncResult) -> None:
        want = self.role_ids[p.rol]
        have = self._roles(enrolled) if enrolled else set()
        if enrolled and have & self.managed_roles == {want}:
            result.log(p, "unchanged")
            return
        if want not in have:
            self.moodle.enrol(result.course_id, user_id, want)
        for old in (have & self.managed_roles) - {want}:  # p. ej. profesor -> gestor
            self.moodle.unassign_role(result.course_id, user_id, old)
        if not enrolled:
            result.log(p, "enrolled")
        else:
            names = {v: k for k, v in self.role_ids.items()}
            result.log(p, "role_changed", "antes: " + ", ".join(names.get(r, str(r)) for r in sorted(have)))

    # --- plan --------------------------------------------------------------------
    def _show_plan(self, course, existing, category_id, plans, enrolled, leavers) -> bool:
        new = [up for up in plans if up.user is None]
        upd = [up for up in plans if up.changes]
        to_enrol = {r: 0 for r in ROLES}
        changes = 0
        for up in plans:
            e = enrolled.get(up.person.dni)
            want = self.role_ids[up.person.rol]
            if not e:
                to_enrol[up.person.rol] += 1
            elif self._roles(e) & self.managed_roles != {want}:
                changes += 1
        print("\n== Plan" + (" [SOLO PLAN: no se modifica nada]" if self.dry_run else ""))
        if not existing:
            print(f"  · Crear el curso '{course.name}' (nº ID {course_idnumber(course)}) en la categoría "
                  f"'{self.category_label}' ({category_id}), {'visible' if self.cfg.get('course_visible', True) else 'oculto'}, "
                  f"inicio {course.start_date or '—'}, fin {course.end_date or '—'}")
        print(f"  · Usuarios nuevos: {len(new)}  (Moodle les enviará por email su contraseña)")
        for up in new:
            print(f"      + {up.person.dni:10} {up.person.rol:8} {up.person.full_name} <{up.person.email}>")
        print(f"  · Usuarios a actualizar: {len(upd)}")
        for up in upd:
            print(f"      ~ {up.person.dni:10} {up.person.full_name}: " +
                  ", ".join(f"{k} '{(up.user or {}).get(k, '')}' -> '{v}'" for k, v in up.changes.items()))
        print("  · Matricular: " + ", ".join(f"{n} {r}" for r, n in to_enrol.items())
              + f" | cambios de rol: {changes}")
        print(f"  · Desmatricular: {len(leavers)}")
        for u in leavers:
            print(f"      - {u.get('username', ''):10} {u.get('fullname', '')}")
        nothing = existing and not new and not upd and not any(to_enrol.values()) and not changes and not leavers
        if self.dry_run:
            return False
        if nothing:
            print("✔ Moodle ya está al día: no hay nada que hacer.")
            return True  # se sigue para verificar
        return self.assume_yes or self.confirm("\n¿Aplicar estos cambios?")

    # --- verificación ------------------------------------------------------------
    def _verify(self, result: SyncResult, wanted: dict[str, int]) -> None:
        enrolled = {(u.get("username") or "").lower(): u for u in self.moodle.enrolled_users(result.course_id)}
        result.enrolled, result.expected = len(enrolled), len(wanted)
        for dni, role in wanted.items():
            u = enrolled.get(dni)
            if not u:
                result.role_mismatches.append(f"{dni}: no está matriculado")
            elif self._roles(u) & self.managed_roles != {role}:
                result.role_mismatches.append(f"{dni}: roles {sorted(self._roles(u))}, esperado {role}")


def write_report(result: SyncResult, folder: Path) -> Path:
    path = folder / "informe_sync.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dni", "nombre", "rol", "accion", "detalle"])
        w.writerows([o.dni, o.name, o.rol, o.action, o.detail] for o in result.outcomes)
    path.chmod(0o600)
    return path
