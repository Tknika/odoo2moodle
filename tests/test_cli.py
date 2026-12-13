import builtins
import json

import pytest

from odoo2moodle.cli import build_parser, sync_folder
from odoo2moodle.exporter import export_edition
from odoo2moodle.interactive import run_interactive
from test_exporter import CFG, FakeOdoo
from test_syncer import FakeMoodle


class SearchableOdoo(FakeOdoo):
    """Odoo falso que además responde a la búsqueda de ediciones y al recuento por estado."""

    def search_read(self, model, domain, fields, **kw):
        if model == "op.admission" and "state" in fields and "vat" not in fields:
            return [{"batch_id": [42, "x"], "state": "done"}]
        return super().search_read(model, domain, fields, **kw)


def feed(monkeypatch, answers):
    it = iter(answers)

    def fake_input(prompt=""):
        try:
            return next(it)
        except StopIteration:
            pytest.fail(f"pregunta inesperada: {prompt!r}")
    monkeypatch.setattr(builtins, "input", fake_input)


MODIFYING = {"create_course", "create_user", "update_user", "enrol", "unenrol", "unassign"}


def test_sync_without_apply_changes_nothing(tmp_path, monkeypatch):
    csv_path, *_ = export_edition(FakeOdoo(), CFG, "42", tmp_path)
    m = FakeMoodle()
    feed(monkeypatch, ["2"])  # solo la categoría; no debe preguntar si aplicar
    assert sync_folder(CFG, csv_path.parent, apply=False, moodle=m) == 0
    assert not {c[0] for c in m.calls} & MODIFYING


def test_sync_apply_asks_before_first_change(tmp_path, monkeypatch):
    csv_path, *_ = export_edition(FakeOdoo(), CFG, "42", tmp_path)
    m = FakeMoodle()
    feed(monkeypatch, ["2", "n"])  # categoría, y NO aplicar
    assert sync_folder(CFG, csv_path.parent, apply=True, moodle=m) == 1
    assert m.calls == []


def test_apply_yes_with_category_is_unattended(tmp_path, monkeypatch):
    csv_path, *_ = export_edition(FakeOdoo(), CFG, "42", tmp_path)
    m = FakeMoodle()
    feed(monkeypatch, [])  # no debe preguntar nada
    assert sync_folder(CFG, csv_path.parent, apply=True, yes=True, category=2, moodle=m) == 0
    data = json.loads((csv_path.parent / "curso.json").read_text())
    assert (data["moodle_category_id"], data["moodle_course_id"]) == (2, m.courses[0]["id"])


def test_apply_flag_parsing():
    p = build_parser()
    assert p.parse_args(["sync", "carpeta"]).apply is False
    assert p.parse_args(["run", "42", "--apply", "--yes"]).apply is True
    assert p.parse_args([]).cmd is None  # sin parámetros -> modo interactivo


def run(tmp_path, m):
    return run_interactive(CFG, lambda cfg: SearchableOdoo(),
                           lambda cfg, folder, apply: sync_folder(cfg, folder, apply=apply, moodle=m), tmp_path)


def test_interactive_full_flow(tmp_path, monkeypatch, capsys):
    m = FakeMoodle()
    # buscar, elegir la 1, guardar, categoría nº 2 (Cloud), aplicar
    feed(monkeypatch, ["docker", "1", "s", "2", "s"])
    assert run(tmp_path, m) == 0
    out = capsys.readouterr().out
    assert "DOCK-27-03" in out  # código de la edición en la lista
    assert "Gestores (1)" in out and "Alumnos (1)" in out
    assert m.courses and m.courses[0]["categoryid"] == 2
    assert (tmp_path / "Docker oinarriak 2027-03" / "informe_sync.csv").exists()


def test_interactive_cancel_before_saving(tmp_path, monkeypatch):
    m = FakeMoodle()
    feed(monkeypatch, ["docker", "1", "n"])
    assert run(tmp_path, m) == 1
    assert not any(tmp_path.iterdir()) and m.calls == []


def test_interactive_cancel_at_apply(tmp_path, monkeypatch):
    m = FakeMoodle()
    feed(monkeypatch, ["docker", "1", "s", "2", "n"])
    assert run(tmp_path, m) == 1
    assert m.calls == []


def test_interactive_empty_search_exits(tmp_path, monkeypatch):
    feed(monkeypatch, [""])
    assert run(tmp_path, FakeMoodle()) == 0
