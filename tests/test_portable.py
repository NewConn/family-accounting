from pathlib import Path

import pytest
from openpyxl import load_workbook
from test_flow import month

from ledger import archive
from ledger import database as db
from ledger.portable import Portable


def book(tmp_path):
    app = Portable(tmp_path / "新账")
    app.create()
    return app


def test_refund_after_edit(tmp_path):
    app = book(tmp_path)
    s = app.run(app.preview([month(tmp_path / "原.csv")]))
    key = next(iter(s["entries"]))
    g = "新增支出"
    with pytest.raises(ValueError, match="打开"):
        app.confirm({g: archive.versions(s)[g]})
    app.note_opened(g, archive.versions(s)[g])
    app.confirm({g: archive.versions(s)[g]})
    app.edit(key, [*s["entries"][key][:4], 8000, "甲"])
    files = app.preview([month(tmp_path / "退.csv", True)])
    s = app.run(files)
    assert s["entries"][key][4] == 8000 and key in s["conflicts"]
    assert not any(s["pending"].values())
    s = app.resolve(key, "platform")
    assert s["pending"]["旧账更正"][key][4] == 7000
    s = app.run(files)
    assert not s["conflicts"] and s["batch_info"]["本次新增"] == 0
    assert (app.root / db.REPORT).exists() and (app.root / s["last_report"]).exists()


def test_deleted_reimport(tmp_path):
    app = book(tmp_path)
    files = app.preview([month(tmp_path / "一.csv")])
    s = app.run(files)
    app.delete(list(s["entries"]))
    assert not app.run(files)["entries"]


def test_new_manual_not_linked_to_deleted(tmp_path):
    app = book(tmp_path)
    a = ["午餐", "2026-01-01", "支出", "餐饮", 1000, "甲"]
    s = app.add(a)
    app.delete(list(s["entries"]))
    s = app.add(["早餐", *a[1:]])
    assert len(s["entries"]) == 1 and not s["questions"]


def test_locked_version(tmp_path):
    app = book(tmp_path)
    s = app.add(["早餐", "2026-01-01", "支出", "餐饮", 1000, "甲"])
    token = archive.versions(s)["新增支出"]
    app.note_opened("新增支出", token)
    app.lock_group("新增支出", token)
    app.delete(list(s["entries"]))
    s = app.confirm({"新增支出": token})
    assert list(s["pending"]["旧账更正"].values()) == [None]
    assert app.undo(s["undo"]["confirmation_id"])["pending"]["旧账更正"] == {}


def test_busy_export(tmp_path, monkeypatch):
    app = book(tmp_path)
    original = Path.replace

    def fail(p, t):
        if Path(t) == app.root / db.REPORT:
            raise PermissionError("occupied")
        return original(p, t)

    monkeypatch.setattr(Path, "replace", fail)
    s = app.run(app.preview([month(tmp_path / "原.csv")]))
    assert s["stale"] and len(app.state()["entries"]) == 1
    monkeypatch.undo()
    s = app.retry()
    assert not s["stale"] and load_workbook(app.root / db.REPORT).active["E2"].value == 100


def test_stale_view(tmp_path):
    app = book(tmp_path)
    old = app.revision()
    app.add(["工资", "2026-01-02", "收入", "工作收入", 10000, "乙"])
    with pytest.raises(ValueError, match="变化"):
        app.add(["支出", "2026-01-02", "支出", "其他", 100, "乙"], expected=old)


def test_new_member_import(tmp_path):
    app = book(tmp_path)
    s = app.run(app.preview([month(tmp_path / "原.csv")]), members=["甲"])
    assert s["last_report"] and not s["stale"]


def test_config_cannot_recreate_or_use_stale_settings(tmp_path):
    app = book(tmp_path)
    s = app.state()
    before = (app.root / db.CONFIG).read_bytes()
    with pytest.raises(ValueError, match="变化"):
        app.run(config=s["config"], auto_open=True, expected=100)
    assert (app.root / db.CONFIG).read_bytes() == before
    (app.root / db.CONFIG).unlink()
    with pytest.raises(ValueError, match="config"):
        app.run(config=s["config"], auto_open=True)
    assert not (app.root / db.CONFIG).exists()


def test_restore_requires_actual_open(tmp_path):
    app = book(tmp_path)
    s = app.add(["早餐", "2026-01-01", "支出", "餐饮", 1000, "甲"])
    g = "新增支出"
    token = archive.versions(s)[g]
    app.delete(list(s["entries"]))
    app.restore_group(token)
    with pytest.raises(ValueError, match="打开"):
        app.confirm({g: token})
    app.note_opened(g, token)
    assert app.confirm({g: token})["pending"]["旧账更正"]
