from test_flow import month

from ledger.database import DB, REPORT
from ledger.desktop import Desktop


def wait(w, qtbot):
    qtbot.waitUntil(lambda: w.worker is None, timeout=25000)


def test_first_run(tmp_path, qtbot):
    w = Desktop(tmp_path)
    qtbot.addWidget(w)
    w.show()
    wait(w, qtbot)
    assert not (tmp_path / DB).exists()
    assert w.pages.currentWidget() == w.overview_page
    w.commit("create")
    wait(w, qtbot)
    assert (tmp_path / DB).is_file()
    assert w.state["revision"] == 0


def test_import_and_export(tmp_path, qtbot, monkeypatch):
    w = Desktop(tmp_path / "家")
    qtbot.addWidget(w)
    w.show()
    wait(w, qtbot)
    w.add_files([month(tmp_path / "三月.csv")])
    wait(w, qtbot)
    assert w.pages.currentWidget() == w.main
    assert w.run_button.isEnabled()
    w.run_button.click()
    wait(w, qtbot)
    assert (w.root / REPORT).exists(), w.status.text()
    assert len(w.state["entries"]) == 1
    w.show_records()
    assert len(w.records.visible_keys()) == 1
    w.commit("add", ["稿费", "2026-04-12", "收入", "工作收入", 70000, "乙"])
    wait(w, qtbot)
    assert len(w.records.visible_keys()) == 2
    w.commit("backup", tmp_path / "备份.zip")
    wait(w, qtbot)
    assert (tmp_path / "备份.zip").is_file()
    w.open_book(tmp_path / "家")
    wait(w, qtbot)
    assert len(w.state["entries"]) == 2


def test_broken_book(tmp_path, qtbot):
    (tmp_path / "data").mkdir()
    (tmp_path / DB).write_bytes(b"not a database")
    w = Desktop(tmp_path)
    qtbot.addWidget(w)
    w.show()
    wait(w, qtbot)
    assert w.manage_button.isEnabled()
    assert not w.run_button.isEnabled()
    assert (tmp_path / DB).read_bytes() == b"not a database"
