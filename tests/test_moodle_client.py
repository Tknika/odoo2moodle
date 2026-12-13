import pytest

from odoo2moodle.moodle_client import MoodleClient, MoodleError, clean_name, name_variants


class FakeResponse:
    def __init__(self, status=200, json_body=None, text=""):
        self.status_code, self._json, self.text = status, json_body, text

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


def client_returning(resp):
    c = MoodleClient("https://moodle.example", "tok")
    c.session.post = lambda url, data, timeout: resp
    return c


def test_invalid_token():
    c = client_returning(FakeResponse(json_body={"exception": "moodle_exception", "errorcode": "invalidtoken"}))
    with pytest.raises(PermissionError, match="credentials moodle"):
        c.site_info()


def test_access_exception_lists_causes():
    c = client_returning(FakeResponse(json_body={"exception": "webservice_access_exception",
                                                 "errorcode": "accessexception"}))
    with pytest.raises(PermissionError, match="Usuarios autorizados"):
        c.categories()


def test_rest_disabled_and_wrong_url():
    with pytest.raises(MoodleError, match="REST"):
        client_returning(FakeResponse(403)).site_info()
    with pytest.raises(MoodleError, match="url"):
        client_returning(FakeResponse(200, text="<html>login</html>")).site_info()


def test_missing_functions():
    c = client_returning(FakeResponse(json_body={"functions": [{"name": "core_webservice_get_site_info"}]}))
    with pytest.raises(PermissionError, match="enrol_manual_enrol_users"):
        c.check_functions()


def test_site_info_missing_but_token_valid():
    c = MoodleClient("https://moodle.example", "tok")

    def post(url, data, timeout):
        if data["wsfunction"] == "core_webservice_get_site_info":
            return FakeResponse(json_body={"exception": "x", "errorcode": "accessexception"})
        return FakeResponse(json_body=[])
    c.session.post = post
    with pytest.raises(PermissionError, match="le falta la función core_webservice_get_site_info"):
        c.check_functions()


def test_clean_name_multilang():
    mlang2 = "{mlang eu}Sareak{mlang}{mlang other}Redes{mlang}"
    assert clean_name(mlang2) == "Redes"            # no hay 'es' -> 'other'
    assert clean_name(mlang2, "eu") == "Sareak"
    span = '<span lang="eu" class="multilang">Kaixo</span><span lang="es" class="multilang">Hola</span>'
    assert clean_name(span) == "Hola"
    assert clean_name("Sin idiomas") == "Sin idiomas"
    assert {"Sareak", "Redes"} <= set(name_variants(mlang2))
