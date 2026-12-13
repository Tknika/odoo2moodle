from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

# Roles en personas.csv. El orden es el de matriculación en Moodle.
ROLES = ("gestor", "profesor", "alumno")

CSV_COLUMNS = [
    "rol", "dni", "first_name", "last_name", "email", "mobile",
    "center", "application_date",
]


@dataclass
class Person:
    rol: str              # gestor | profesor | alumno
    dni: str              # normalizado: minúsculas, sin espacios ni guiones
    first_name: str       # normalizado: "Ainhoa"
    last_name: str        # normalizado: "Etxeberria Alkorta"
    email: str
    mobile: str = ""
    center: str = ""
    application_date: str = ""   # solo alumnos

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def to_row(self) -> dict[str, str]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, str]) -> "Person":
        names = {f.name for f in fields(cls)}
        return cls(**{k: (row.get(k) or "").strip() for k in names})


@dataclass
class CourseInfo:
    """Datos de la edición (op.batch) que se guardan en curso.json. Los campos
    moodle_* los rellena `sync` para no volver a preguntar en otra ejecución."""
    odoo_id: int
    name: str
    code: str = ""                # "Código" de la edición en Odoo
    area: str = ""
    start_date: str = ""          # AAAA-MM-DD, tal cual viene de Odoo
    end_date: str = ""
    exported_at: str = ""
    moodle_category_id: int | None = None
    moodle_course_id: int | None = None

    def save(self, path: Path) -> Path:
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.chmod(0o600)
        return path

    @classmethod
    def load(cls, path: Path) -> "CourseInfo":
        data = json.loads(path.read_text(encoding="utf-8"))
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})
