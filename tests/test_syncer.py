import copy

import pytest

from odoo2moodle.models import CourseInfo, Person
from odoo2moodle.moodle_client import REQUIRED_FUNCTIONS, _flatten
from odoo2moodle.syncer import EmailPolicy, Syncer

CFG = {"course_visible": True}
MANAGER, TEACHER, STUDENT = 1, 3, 5
COURSE = CourseInfo(odoo_id=42, name="Docker oinarriak 2027-03", code="27_001XY",
                    area="Ikerketa / Investigación", start_date="2027-03-02", end_date="2027-03-20")


class FakeMoodle:
    """Moodle en memoria con los métodos de MoodleClient que usa Syncer."""

    def __init__(self, users=(), functions=REQUIRED_FUNCTIONS):
        self.functions = functions
        self.cats = [{"id": 1, "name": "Investigación", "parent": 0, "path": "/1"},
                     {"id": 2, "name": "Cloud", "parent": 1, "path": "/1/2"},
                     {"id": 3, "name": "Otra", "parent": 0, "path": "/3"}]
        self.courses: list[dict] = []
        self.users = {u["username"]: u for u in copy.deepcopy(list(users))}
        self.enrol_roles: dict[tuple[int, int], set[int]] = {}   # (curso, usuario) -> roles
        self.calls: list[tuple] = []

    def check_functions(self):
        missing = REQUIRED_FUNCTIONS - set(self.functions)
        if missing:
            raise PermissionError(f"faltan: {sorted(missing)}")

    def categories(self):
        return copy.deepcopy(self.cats)

    def courses_by_field(self, field, value):
        return [dict(c) for c in self.courses if c.get(field) == value]

    def create_course(self, data):
        c = {**data, "id": 100 + len(self.courses), "categoryname": "Cloud"}
        self.courses.append(c)
        self.calls.append(("create_course", data["idnumber"]))
        return c["id"]

    def course_url(self, cid):
        return f"https://moodle.example/course/view.php?id={cid}"

    def users_by_username(self, names):
        return [dict(self.users[n]) for n in names if n in self.users]

    def create_user(self, data):
        if any(u["email"] == data["email"] for u in self.users.values()):
            raise RuntimeError("Email address already exists")
        u = {**data, "id": 1000 + len(self.users)}
        self.users[data["username"]] = u
        self.calls.append(("create_user", data["username"], data["createpassword"], data["auth"]))
        return u["id"]

    def update_user(self, data):
        u = next(u for u in self.users.values() if u["id"] == data["id"])
        u.update(data)
        self.calls.append(("update_user", u["username"], tuple(sorted(k for k in data if k != "id"))))

    def enrolled_users(self, cid):
        out = []
        for (c, uid), roles in self.enrol_roles.items():
            if c == cid:
                u = next(u for u in self.users.values() if u["id"] == uid)
                out.append({"id": uid, "username": u["username"], "fullname": u["firstname"],
                            "roles": [{"roleid": r, "shortname": str(r)} for r in sorted(roles)]})
        return out

    def enrol(self, cid, uid, role):
        self.enrol_roles.setdefault((cid, uid), set()).add(role)
        self.calls.append(("enrol", uid, role))

    def unenrol(self, cid, uid):
        del self.enrol_roles[(cid, uid)]
        self.calls.append(("unenrol", uid))

    def unassign_role(self, cid, uid, role):
        self.enrol_roles[(cid, uid)].discard(role)
        self.calls.append(("unassign", uid, role))


def person(rol, dni, email=None, first="Ainhoa", last="Etxeberria Alkorta"):
    return Person(rol, dni, first, last, email or f"{dni}@x.eus")


def existing_user(dni, uid, email=None, first="Ainhoa", last="Etxeberria Alkorta"):
    return {"id": uid, "username": dni, "firstname": first, "lastname": last,
            "email": email or f"{dni}@x.eus", "auth": "manual", "suspended": False}


PEOPLE = [person("gestor", "11111111h"), person("profesor", "11111111h"),  # gestor y profesor a la vez
          person("profesor", "22222222j"), person("alumno", "12345678z"),
          person("alumno", "00000000x")]                                    # DNI inválido


def syncer(m, **kw):
    kw.setdefault("choose", lambda options, header: 2)
    kw.setdefault("confirm", lambda q: True)
    return Syncer(m, CFG, **kw)


def test_full_flow_and_idempotency():
    m = FakeMoodle([existing_user("22222222j", 7)])
    r = syncer(m).sync(COURSE, PEOPLE)
    assert m.courses[0]["idnumber"] == "27_001XY" and m.courses[0]["shortname"] == COURSE.name
    assert m.courses[0]["categoryid"] == 2 and "enddate" in m.courses[0]
    roles = {u["username"]: {x["roleid"] for x in u["roles"]} for u in m.enrolled_users(r.course_id)}
    assert roles == {"11111111h": {MANAGER}, "22222222j": {TEACHER}, "12345678z": {STUDENT}}
    assert ("create_user", "11111111h", 1, "manual") in m.calls  # Moodle genera y envía la contraseña
    assert r.ok and r.enrolled == r.expected == 3
    assert [o.dni for o in r.outcomes if o.action == "skipped"] == ["00000000x"]

    m.calls.clear()
    cinfo = CourseInfo(**{**COURSE.__dict__, "moodle_category_id": 2})
    r2 = syncer(m, confirm=lambda q: pytest.fail("no debería preguntar si no hay cambios")
                if "Aplicar" in q else True).sync(cinfo, PEOPLE)
    assert m.calls == []  # segunda ejecución: nada que hacer
    assert r2.ok


def test_dry_run_changes_nothing():
    m = FakeMoodle([existing_user("22222222j", 7, email="viejo@x.eus")])
    r = syncer(m, dry_run=True).sync(COURSE, PEOPLE)
    assert m.calls == [] and not r.applied


def test_role_upgrade_and_leaver():
    m = FakeMoodle([existing_user("11111111h", 5), existing_user("33333333p", 6)])
    m.courses.append({"id": 100, "idnumber": "27_001XY", "shortname": COURSE.name, "fullname": COURSE.name})
    m.enrol_roles = {(100, 5): {TEACHER}, (100, 6): {STUDENT}}
    r = syncer(m).sync(COURSE, [person("gestor", "11111111h")])
    assert m.enrol_roles == {(100, 5): {MANAGER}}
    assert ("unassign", 5, TEACHER) in m.calls and ("unenrol", 6) in m.calls
    assert r.ok


def test_users_with_other_roles_are_left_alone():
    m = FakeMoodle([existing_user("11111111h", 5), existing_user("33333333p", 6)])
    m.courses.append({"id": 100, "idnumber": "27_001XY", "shortname": COURSE.name, "fullname": COURSE.name})
    m.enrol_roles = {(100, 6): {4}}  # profesor sin permiso de edición puesto a mano
    syncer(m).sync(COURSE, [person("alumno", "11111111h")])
    assert (100, 6) in m.enrol_roles


def test_existing_course_goes_straight_to_plan():
    m = FakeMoodle()
    m.courses.append({"id": 100, "idnumber": "27_001XY", "shortname": COURSE.name, "fullname": COURSE.name})
    questions = []
    r = syncer(m, confirm=lambda q: questions.append(q) or False).sync(COURSE, PEOPLE)
    assert questions == ["\n¿Aplicar estos cambios?"]  # una sola pregunta, con el plan delante
    assert not r.applied and m.calls == []


def test_same_shortname_other_idnumber_asks_first():
    m = FakeMoodle()
    m.courses.append({"id": 100, "idnumber": "OTRO", "shortname": COURSE.name, "fullname": COURSE.name})
    with pytest.raises(LookupError, match="Cancelado"):
        syncer(m, confirm=lambda q: False).sync(COURSE, PEOPLE)
    assert m.calls == []


def test_multilang_category_names():
    m = FakeMoodle()
    m.cats[0]["name"] = "{mlang eu}Ikerketa{mlang}{mlang other}Investigación{mlang}"
    seen = {}
    syncer(m, choose=lambda options, header: seen.setdefault("o", options)[1][0]).sync(COURSE, PEOPLE[:1])
    assert [p for _, p in seen["o"]] == ["Investigación", "Investigación / Cloud"]


def test_same_shortname_other_idnumber_not_reused_with_yes():
    m = FakeMoodle()
    m.courses.append({"id": 100, "idnumber": "OTRO", "shortname": COURSE.name, "fullname": COURSE.name})
    with pytest.raises(LookupError, match="--yes"):
        syncer(m, assume_yes=True).sync(COURSE, PEOPLE)


def test_email_and_name_updated():
    m = FakeMoodle([existing_user("12345678z", 9, email="viejo@x.eus", first="AINHOA")])
    syncer(m).sync(COURSE, [person("alumno", "12345678z")])
    u = m.users["12345678z"]
    assert (u["email"], u["firstname"]) == ("12345678z@x.eus", "Ainhoa")


def test_email_keep_policy():
    m = FakeMoodle([existing_user("12345678z", 9, email="viejo@x.eus")])
    syncer(m, email_policy=EmailPolicy.KEEP).sync(COURSE, [person("alumno", "12345678z")])
    assert m.users["12345678z"]["email"] == "viejo@x.eus"


def test_one_failure_does_not_stop_the_rest():
    m = FakeMoodle([existing_user("99999999r", 9, email="dup@x.eus")])
    r = syncer(m).sync(COURSE, [person("alumno", "12345678z", email="dup@x.eus"), person("alumno", "22222222j")])
    actions = {o.dni: o.action for o in r.outcomes}
    assert actions["12345678z"] == "error" and actions["22222222j"] == "enrolled"
    assert r.ok  # el que falla no cuenta como esperado; queda en el informe


def test_category_from_area_lists_only_its_subtree():
    m = FakeMoodle()
    seen = {}
    syncer(m, choose=lambda options, header: seen.setdefault("o", options)[1][0]).sync(COURSE, PEOPLE[:1])
    assert [p for _, p in seen["o"]] == ["Investigación", "Investigación / Cloud"]


def test_yes_without_category_fails_before_touching_anything():
    m = FakeMoodle()
    with pytest.raises(LookupError, match="--category"):
        syncer(m, assume_yes=True).sync(COURSE, PEOPLE)
    assert m.calls == []


def test_missing_functions_explained():
    m = FakeMoodle(functions=REQUIRED_FUNCTIONS - {"core_role_unassign_roles"})
    with pytest.raises(PermissionError, match="core_role_unassign_roles"):
        syncer(m).sync(COURSE, PEOPLE)


def test_empty_people_stops():
    with pytest.raises(ValueError):
        syncer(FakeMoodle()).sync(COURSE, [])


def test_flatten_php_style():
    assert _flatten({"courses": [{"fullname": "X", "visible": True}]}) == \
        {"courses[0][fullname]": "X", "courses[0][visible]": "1"}
