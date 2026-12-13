import csv
import json

from odoo2moodle.config import Config
from odoo2moodle.exporter import export_edition

CFG = Config(odoo={
    "edition_model": "op.batch", "admission_model": "op.admission", "edition_field": "batch_id",
    "state_field": "state", "state_done": "done",
    "fields": {"first_name": "name", "last_name": "last_name", "email": "email", "dni": "vat"},
    "batch": {"code": "code", "area": "area_id", "start_date": "start_date", "end_date": "end_date",
              "teachers": "batch_faculty_ids", "teachers_link": "faculty_id",
              "manager": "op_administrator_ids", "manager_link": "user_id"},
    "teacher_fields": {"first_name": "name", "last_name": "last_name", "email": "email", "dni": "vat"},
    "manager_fields": {"first_name": "name", "last_name": "last_name", "email": "email", "dni": "vat"},
}, moodle={}, path=None)

PEOPLE = {  # datos inventados
    "op.batch.faculty": {70: {"faculty_id": [7, "Jon"]}, 71: {"faculty_id": [7, "Jon"]}},
    "op.batch.administrator": {30: {"user_id": [3, "Ane"]}},
    "op.faculty": {7: {"name": "JON", "last_name": "agirre", "email": "Jon@x.eus", "vat": "12345678Z"}},
    "res.users": {3: {"name": "ane", "last_name": "DE LA FUENTE", "email": "ane@x.eus", "vat": "11111111H"}},
}


class FakeOdoo:
    def search_read(self, model, domain, fields, **kw):
        if model == "op.batch":
            return [{"id": 42, "name": "Docker oinarriak 2027-03"}]
        return [{"name": "ainhoa", "last_name": "etxeberria", "email": "a@x.eus", "vat": "22222222-J"}]

    def read(self, model, ids, fields):
        if model == "op.batch":
            return [{"name": "Docker oinarriak 2027-03", "code": "DOCK-27-03", "area_id": "its",
                     "start_date": "2027-03-02", "end_date": "20/03/2027",
                     "batch_faculty_ids": [70, 71], "op_administrator_ids": [30]}]
        return [PEOPLE[model][i] for i in ids]

    def fields_get(self, model, lang=None):
        return {"op.batch": {"batch_faculty_ids": {"relation": "op.batch.faculty"},
                             "op_administrator_ids": {"relation": "op.batch.administrator"},
                             "area_id": {"type": "selection", "selection": [["its", "Eu / Es"]]}},
                "op.batch.faculty": {"faculty_id": {"relation": "op.faculty"}},
                "op.batch.administrator": {"user_id": {"relation": "res.users"}}}[model]


def test_export_writes_course_and_people(tmp_path):
    csv_path, course, problems, notes = export_edition(FakeOdoo(), CFG, "42", tmp_path)
    assert problems == []
    rows = list(csv.DictReader(csv_path.open()))
    assert [(r["rol"], r["dni"], r["last_name"]) for r in rows] == [
        ("gestor", "11111111h", "de la Fuente"), ("profesor", "12345678z", "Agirre"),
        ("alumno", "22222222j", "Etxeberria")]
    data = json.loads((csv_path.parent / "curso.json").read_text())
    assert data["code"] == "DOCK-27-03"
    assert (data["odoo_id"], data["area"], data["start_date"], data["end_date"]) == \
        (42, "Eu / Es", "2027-03-02", "2027-03-20")
    assert oct(csv_path.stat().st_mode)[-3:] == "600"


def test_export_keeps_moodle_choices(tmp_path):
    csv_path, _, _, _ = export_edition(FakeOdoo(), CFG, "42", tmp_path)
    f = csv_path.parent / "curso.json"
    f.write_text(f.read_text().replace('"moodle_category_id": null', '"moodle_category_id": 9'))
    export_edition(FakeOdoo(), CFG, "42", tmp_path)
    assert json.loads(f.read_text())["moodle_category_id"] == 9


def test_staff_not_configured_is_reported(tmp_path):
    cfg = Config(odoo={**CFG.odoo, "batch": {"start_date": "start_date"}}, moodle={}, path=None)
    _, _, problems, _ = export_edition(FakeOdoo(), cfg, "42", tmp_path)
    assert any(p.startswith("gestor: sin configurar") for p in problems)
    assert any(p.startswith("profesor: sin configurar") for p in problems)


def test_highest_role_wins():
    from odoo2moodle.exporter import keep_highest_role
    from odoo2moodle.models import Person
    p = lambda rol, dni: Person(rol, dni, "Ane", "Agirre", "a@x.eus")
    people, notes = keep_highest_role([p("profesor", "11111111h"), p("alumno", "11111111h"),
                                       p("gestor", "11111111h"), p("alumno", "12345678z")])
    assert sorted((x.rol, x.dni) for x in people) == [("alumno", "12345678z"), ("gestor", "11111111h")]
    assert notes == ["Ane Agirre: profesor y alumno y gestor -> en Moodle será gestor"]


def test_csv_keeps_every_role(tmp_path):
    PEOPLE["res.users"][3]["vat"] = "12345678Z"  # el gestor también es el profesor
    try:
        csv_path, _, problems, notes = export_edition(FakeOdoo(), CFG, "42", tmp_path)
    finally:
        PEOPLE["res.users"][3]["vat"] = "11111111H"
    rows = [(r["rol"], r["dni"]) for r in csv.DictReader(csv_path.open())]
    assert ("gestor", "12345678z") in rows and ("profesor", "12345678z") in rows
    assert problems == [] and len(notes) == 1
