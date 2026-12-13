"""Cliente mínimo de los servicios web REST de Moodle (verificado contra el
código fuente de Moodle 4.5: webservice/lib.php, user/externallib.php,
course/externallib.php, enrol/externallib.php y enrol/manual/externallib.php).

Autenticación: token de un servicio externo (Administración del sitio →
Servidor → Servicios web). El token solo puede usar las funciones añadidas a
ese servicio: REQUIRED_FUNCTIONS."""
from __future__ import annotations

import re

import requests

REQUIRED_FUNCTIONS = {
    "core_webservice_get_site_info",
    "core_course_get_categories",
    "core_course_get_courses_by_field",
    "core_course_create_courses",
    "core_user_get_users_by_field",
    "core_user_create_users",
    "core_user_update_users",
    "core_enrol_get_enrolled_users",
    "enrol_manual_enrol_users",
    "enrol_manual_unenrol_users",
    "core_role_unassign_roles",
}

FIX_TOKEN = "Genera otro en Servidor → Servicios web → Administrar tokens y guárdalo con " \
            "`odoo2moodle credentials moodle`."


class MoodleError(RuntimeError):
    pass


def _flatten(value, prefix: str = "") -> dict[str, str]:
    """{'courses': [{'fullname': 'X'}]} -> {'courses[0][fullname]': 'X'} (formato de PHP)."""
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, (list, tuple)):
        items = enumerate(value)
    else:
        if isinstance(value, bool):
            value = int(value)
        return {prefix: str(value)}
    out: dict[str, str] = {}
    for k, v in items:
        out.update(_flatten(v, f"{prefix}[{k}]" if prefix else str(k)))
    return out


def strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "").strip()


# Textos multilingües de Moodle: filtro multilang2 ({mlang eu}…{mlang}) y
# filtro multilang clásico (<span lang="eu" class="multilang">…</span>).
_MLANG2 = re.compile(r"\{mlang\s+([\w-]+)\}(.*?)\{mlang\}", re.S | re.I)
_MLANG = re.compile(r'<span[^>]*\blang="([\w-]+)"[^>]*class="multilang"[^>]*>(.*?)</span>', re.S | re.I)


def lang_variants(text: str) -> dict[str, str]:
    """{'eu': 'Sareak…', 'other': 'Redes…'}; {} si no es multilingüe."""
    found = _MLANG2.findall(text or "") or _MLANG.findall(text or "")
    return {lang.lower(): strip_tags(t) for lang, t in found}


def clean_name(text: str, lang: str = "es") -> str:
    """Nombre legible en un idioma: el pedido, si no 'other' (el de por defecto),
    si no el primero. Un texto sin marcas de idioma se devuelve tal cual."""
    variants = lang_variants(text)
    if not variants:
        return strip_tags(text)
    return variants.get(lang) or variants.get("other") or next(iter(variants.values()))


def name_variants(text: str) -> list[str]:
    """Todas las formas de un nombre, para compararlo con el Área de Odoo."""
    return [*lang_variants(text).values(), strip_tags(_MLANG2.sub(r"\2 ", text or ""))]


class MoodleClient:
    def __init__(self, url: str, token: str, verify_tls: bool = True):
        self.url = url.rstrip("/")
        self.endpoint = self.url + "/webservice/rest/server.php"
        self.token = token
        self.session = requests.Session()
        self.session.verify = verify_tls

    def call(self, function: str, **params):
        data = {"wstoken": self.token, "wsfunction": function, "moodlewsrestformat": "json",
                **_flatten(params)}
        try:
            r = self.session.post(self.endpoint, data=data, timeout=60)
        except requests.ConnectionError as e:
            raise MoodleError(f"No se puede conectar con Moodle ({self.url}): revisa [moodle] url. {e}")
        if r.status_code == 403 and not r.text.strip():
            raise MoodleError("Moodle responde 403: los servicios web o el protocolo REST no están "
                              "habilitados (Servidor → Servicios web → Vista general).")
        if r.status_code == 404:
            raise MoodleError(f"{self.endpoint} no existe: revisa [moodle] url en config.toml.")
        try:
            body = r.json()
        except ValueError:
            raise MoodleError(f"La respuesta no parece de Moodle (HTTP {r.status_code}): revisa [moodle] url. "
                              f"Empieza por: {r.text[:120]!r}")
        if isinstance(body, dict) and "exception" in body:
            raise self._explain(function, body)
        return body

    @staticmethod
    def _explain(function: str, body: dict) -> Exception:
        code, msg = body.get("errorcode", ""), body.get("message", "")
        extra = f" [{body['debuginfo']}]" if body.get("debuginfo") else ""
        if code == "invalidtoken":
            return PermissionError(f"Moodle no reconoce el token (¿mal copiado o borrado?). {FIX_TOKEN}")
        if code == "accessexception":
            return PermissionError(
                f"Moodle deniega el acceso a {function}{extra}. Causas posibles: token caducado, servicio "
                "deshabilitado, tu usuario no está entre los «Usuarios autorizados» del servicio o la "
                f"función no está añadida al servicio. {FIX_TOKEN}")
        if code == "sitemaintenance":
            return MoodleError("Moodle está en modo mantenimiento: inténtalo más tarde.")
        return MoodleError(f"{function}: {msg} ({code}){extra}")

    # --- comprobaciones -------------------------------------------------------
    def site_info(self) -> dict:
        return self.call("core_webservice_get_site_info")

    def check_functions(self) -> dict:
        """Comprueba de una vez que el servicio tiene todas las funciones."""
        try:
            info = self.site_info()
        except PermissionError as e:
            # Moodle no dice el motivo (salvo con depuración activada). Si otra
            # función sí responde, el token es válido y lo que falta es esta.
            try:
                self.categories()
            except Exception:
                raise e from None
            raise PermissionError("El token funciona, pero al servicio le falta la función "
                                  "core_webservice_get_site_info (Servidor → Servicios web → Servicios "
                                  "externos → odoo2moodle → Funciones).") from None
        available = {f["name"] for f in info.get("functions", [])}
        missing = sorted(REQUIRED_FUNCTIONS - available)
        if missing:
            raise PermissionError("Al servicio web le faltan estas funciones (Servidor → Servicios web → "
                                  "Servicios externos → odoo2moodle → Funciones): " + ", ".join(missing))
        return info

    # --- categorías y cursos ----------------------------------------------------
    def categories(self) -> list[dict]:
        return self.call("core_course_get_categories")

    def courses_by_field(self, field: str, value) -> list[dict]:
        return self.call("core_course_get_courses_by_field", field=field, value=value)["courses"]

    def create_course(self, data: dict) -> int:
        return self.call("core_course_create_courses", courses=[data])[0]["id"]

    def course_url(self, course_id: int) -> str:
        return f"{self.url}/course/view.php?id={course_id}"

    # --- usuarios ---------------------------------------------------------------
    def users_by_username(self, usernames: list[str]) -> list[dict]:
        found = []
        for i in range(0, len(usernames), 50):
            found += self.call("core_user_get_users_by_field", field="username",
                               values=usernames[i:i + 50])
        return found

    def create_user(self, data: dict) -> int:
        return self.call("core_user_create_users", users=[data])[0]["id"]

    def update_user(self, data: dict) -> None:
        res = self.call("core_user_update_users", users=[data])
        if isinstance(res, dict) and res.get("warnings"):  # p. ej. email duplicado
            raise MoodleError("; ".join(w.get("message", "") for w in res["warnings"]))

    # --- matrículas -------------------------------------------------------------
    def enrolled_users(self, course_id: int) -> list[dict]:
        return self.call("core_enrol_get_enrolled_users", courseid=course_id)

    def enrol(self, course_id: int, user_id: int, role_id: int) -> None:
        self.call("enrol_manual_enrol_users",
                  enrolments=[{"roleid": role_id, "userid": user_id, "courseid": course_id}])

    def unenrol(self, course_id: int, user_id: int) -> None:
        self.call("enrol_manual_unenrol_users", enrolments=[{"userid": user_id, "courseid": course_id}])

    def unassign_role(self, course_id: int, user_id: int, role_id: int) -> None:
        self.call("core_role_unassign_roles", unassignments=[
            {"roleid": role_id, "userid": user_id, "contextlevel": "course", "instanceid": course_id}])
