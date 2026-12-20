import sqlite3
from pathlib import Path

import pytest
from test_flow import month

from ledger import database as db
from ledger.books import write_list
from ledger.edition import Edition
from ledger.inputs import ORIGINALS
from ledger.workspace import Workspace


def fail_save(*args):
    raise sqlite3.OperationalError("模拟写入失败")


@pytest.mark.parametrize("existing", [False, True])
def test_export_save_failure(tmp_path, monkeypatch, existing):
    app = Edition(tmp_path / "账本")
    before = app.create()
    dest = tmp_path / "副本.xlsx"
    if existing:
        dest.write_bytes(b"original")
    with monkeypatch.context() as patch:
        patch.setattr(db, "save", fail_save)
        with pytest.raises(sqlite3.OperationalError):
            app.export(dest)
    assert app.state() == before
    if existing:
        assert dest.read_bytes() == b"original"
    else:
        assert not dest.exists()
    app.export(dest)
    assert dest.read_bytes().startswith(b"PK")
    assert len(app.state()["exports"]) == 1


def test_export_recovery_file_survives_failed_restore(tmp_path, monkeypatch):
    app = Edition(tmp_path / "账本")
    app.create()
    dest = tmp_path / "副本.xlsx"
    dest.write_bytes(b"original")

    def fail_restore(*args):
        def blocked(*args):
            raise PermissionError()

        monkeypatch.setattr(Path, "replace", blocked)
        fail_save()

    monkeypatch.setattr(db, "save", fail_restore)
    with pytest.raises(RuntimeError, match="原文件保存在") as err:
        app.export(dest)
    backup = next(tmp_path.rglob("原文件.xlsx"))
    assert str(backup) in str(err.value) and backup.read_bytes() == b"original"


def history(path, cents):
    write_list(path, {"h": ["工资", "2001-02-01 11:00:00", "收入", "工作收入", cents, "乙"]})
    return path


@pytest.mark.parametrize("existing", [False, True])
def test_failed_import_only_removes_created_copies(tmp_path, monkeypatch, existing):
    app = Edition(tmp_path / "账本")
    before = app.create()
    source = history(tmp_path / "历史.xlsx", 300)
    template = history(tmp_path / "补录.xlsx", 500)
    bills = app.preview([month(tmp_path / "账单.csv")])
    originals = app.root / ORIGINALS
    copy = originals / "历史账" / source.name
    data = source.read_bytes()
    if existing:
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)
    with monkeypatch.context() as patch:
        patch.setattr(db, "save", fail_save)
        with pytest.raises(sqlite3.OperationalError):
            app.run(bills, history=source, template=template)
    assert app.state() == before
    assert source.read_bytes() == data
    assert [p for p in originals.rglob("*") if p.is_file()] == ([copy] if existing else [])
    if existing:
        assert copy.read_bytes() == data
    else:
        history(source, 400)
    result = app.run(history=source)
    assert next(iter(result["entries"].values()))[4] == (300 if existing else 400)
    assert copy.read_bytes() == source.read_bytes()


@pytest.mark.parametrize("chosen", ["", "2000-09"])
def test_first_month_after_empty_book(tmp_path, qtbot, chosen):
    window = Workspace(tmp_path / "账本")
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window.worker is None)
    window.commit("create")
    qtbot.waitUntil(lambda: window.worker is None)
    page = window.overview_page
    if chosen:
        page.change(chosen)
    window.commit("run", history=history(tmp_path / "旧账.xlsx", 300))
    qtbot.waitUntil(lambda: window.worker is None)
    window.go_home()
    assert window.state["entries"]
    assert page.month == (chosen or "2001-02")
