"""Reglas de normalización: nombres, DNI y comparación de nombres de categoría."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime

_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
_NIE_PREFIX = {"x": "0", "y": "1", "z": "2"}


def normalize_dni(raw: str) -> str:
    """'12.345.678-Z ' -> '12345678z'. También admite NIE (X1234567L)."""
    return re.sub(r"[^0-9a-zA-Z]", "", raw or "").lower()


def dni_is_valid(dni: str) -> bool:
    """Comprueba la letra de control de DNI/NIE (ya normalizado)."""
    m = re.fullmatch(r"([xyz]?)(\d{7,8})([a-z])", dni)
    if not m:
        return False
    prefix, digits, letter = m.groups()
    number = int(_NIE_PREFIX.get(prefix, "") + digits)
    return _DNI_LETTERS[number % 23].lower() == letter


def _cap_word(word: str) -> str:
    # Capitaliza también tras guion o apóstrofo: "jose-mari" -> "Jose-Mari"
    return re.sub(r"(^|[-'’])(\w)", lambda m: m.group(1) + m.group(2).upper(), word.lower())


# Partículas que van en minúscula dentro de un nombre: "María del Carmen",
# "Ana de la Fuente", "Ortega y Gasset", "Puig i Cadafalch".
PARTICLES = {"de", "del", "la", "las", "los", "y", "i", "e", "da", "das", "do", "dos",
             "van", "von", "der", "di"}


def normalize_name(raw: str, capitalize_first: bool = True) -> str:
    """'aINHOA  ETXEBERRIA alkorta' -> 'Ainhoa Etxeberria Alkorta'.
    Las partículas van en minúscula salvo la primera palabra si capitalize_first
    (nombre de pila). Para apellidos se usa capitalize_first=False, porque en el
    nombre completo nunca van en primera posición: 'Ana de la Fuente Ruiz'."""
    words = (raw or "").split()
    out = []
    for i, w in enumerate(words):
        is_last = i == len(words) - 1
        if w.lower() in PARTICLES and not is_last and (i > 0 or not capitalize_first):
            out.append(w.lower())
        else:
            out.append(_cap_word(w))
    return " ".join(out)


def match_key(text: str) -> str:
    """Clave para comparar nombres sin importar mayúsculas, tildes ni espacios."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def area_variants(area: str) -> list[str]:
    """El "Área" de Odoo viene en euskera y castellano: 'Euskaraz / En castellano'.
    Devuelve el texto completo y cada parte, para buscarlas en Moodle."""
    parts = [p.strip() for p in (area or "").split(" / ") if p.strip()]
    return list(dict.fromkeys([area.strip(), *parts])) if parts else []


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y")


def parse_date(raw: str) -> str:
    """Fecha de Odoo -> 'AAAA-MM-DD', o '' si no se reconoce. Algunos campos de
    fecha son de texto libre (p. ej. batch_end_date_odt), de ahí los formatos."""
    text = (raw or "").strip().split(" ")[0].split("T")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return ""


def safe_folder_name(edition_name: str) -> str:
    """Nombre de carpeta seguro conservando el nombre legible de la edición."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", edition_name).strip(" .")
