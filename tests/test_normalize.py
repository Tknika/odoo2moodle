from odoo2moodle.normalize import (area_variants, dni_is_valid, match_key, normalize_dni,
                                   normalize_name, parse_date, safe_folder_name)


def test_names():
    assert normalize_name("aINHOA  ETXEBERRIA alkorta") == "Ainhoa Etxeberria Alkorta"
    assert normalize_name("jose-mari ibáñez") == "Jose-Mari Ibáñez"
    assert normalize_name("MIREN o'neill") == "Miren O'Neill"


def test_dni():
    assert normalize_dni(" 12.345.678-Z") == "12345678z"
    assert dni_is_valid("12345678z")
    assert not dni_is_valid("12345678a")
    assert dni_is_valid("x1234567l")


def test_area_matching():
    area = "Ikerketa eta garapena / Investigación y desarrollo"
    keys = {match_key(v) for v in area_variants(area)}
    assert match_key("Investigación  y Desarrollo") in keys
    assert area_variants("") == []
    assert area_variants("Solo uno") == ["Solo uno"]


def test_folder():
    assert safe_folder_name("Docker oinarriak 2027-03") == "Docker oinarriak 2027-03"
    assert safe_folder_name("A/B: C") == "A_B_ C"


def test_particles():
    assert normalize_name("MARÍA DEL CARMEN") == "María del Carmen"
    assert normalize_name("de la fuente ruiz", capitalize_first=False) == "de la Fuente Ruiz"
    assert normalize_name("ortega y gasset", capitalize_first=False) == "Ortega y Gasset"
    assert normalize_name("DE LA FUENTE") == "De la Fuente"


def test_dates():
    assert parse_date("2027-03-20") == parse_date("20/03/2027") == parse_date("2027-03-20 00:00:00") == "2027-03-20"
    assert parse_date("") == parse_date("pronto") == ""
