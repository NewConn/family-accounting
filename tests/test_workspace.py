from test_edition import ROW

from ledger.edition import Edition
from ledger.share import ExportDialog
from ledger.workspace import Workspace


def test_pages(qtbot, tmp_path):
    root = tmp_path / "账本"
    app = Edition(root)
    app.create()
    app.add(ROW)
    window = Workspace(root)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    assert not window.broken
    assert not window.pending_button.isVisible()
    for action in (
        window.show_records,
        window.show_import,
        window.review,
        window.history_folder,
        window.go_home,
    ):
        action()
    window.drill(
        {"side": "支出", "category": "家用", "start": "2026-03-01", "end": "2026-03-31"},
        window.overview_page,
    )
    assert len(window.records.visible_keys()) == 1
    window.records.table.setCurrentCell(0, 1)
    assert window.records.panel.isVisible()
    dialog = ExportDialog(window, window.records.visible_keys())
    assert dialog.mode.currentData() == "subset"
    assert dialog.save.isEnabled()
    dialog.mode.setCurrentIndex(dialog.mode.findData("delta"))
    assert "1 条" in dialog.summary.toPlainText()
    dialog.close()
    window.commit("add", [*ROW[:4], 3000, "乙"])
    qtbot.waitUntil(lambda: window.worker is None, timeout=10000)
    assert len(window.records.visible_keys()) == 2
    assert not list(root.rglob("*.xlsx"))


def test_finance_and_share(qtbot, tmp_path):
    from openpyxl import load_workbook

    from ledger.finance import totals

    root = tmp_path / "0.3"
    app = Edition(root)
    app.create()
    app.finance({"op": "product", "id": "bank", "name": "活期", "date": "2025-01-01", "amount": 3000000})
    app.finance({"op": "loan", "id": "a", "name": "周", "date": "2025-01-01", "amount": 500000})
    w = Workspace(root)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    w.show_assets()
    page = w.pages.currentWidget()
    opts = page.export_options()
    assert opts["count"] == 2
    d = ExportDialog(w, finance=opts)
    assert d.save.isEnabled() and d.o["mode"] == "finance"
    d.dest = tmp_path / "盘点.xlsx"
    d.save_file()
    qtbot.waitUntil(lambda: w.worker is None)
    book = load_workbook(d.dest)
    assert "资产明细" in book.sheetnames
    book.close()
    w.show_loans()
    w.commit("finance", {"op": "payment", "loan": "a", "date": "2025-01-05", "amount": 100000})
    qtbot.waitUntil(lambda: w.worker is None)
    assert totals(w.state)["net"] == 3400000
    assert not w.state["entries"]
    assert w.state["exports"][-1]["count"] == 2
    w.show_trend()
    w.go_home()


def test_new_book_and_switch(qtbot, tmp_path):
    root = tmp_path / "A"
    w = Workspace(root)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    assert not w.ledger.exists()
    w.commit("create")
    qtbot.waitUntil(lambda: w.worker is None)
    w.commit("add", ROW)
    qtbot.waitUntil(lambda: w.worker is None)
    w.show_records()
    w.records.search.setText("超市")
    w.show_assets()
    w.pages.currentWidget().search.setText("旧账户")
    app = Edition(tmp_path / "B")
    app.create()
    w.open_book(app.root)
    qtbot.waitUntil(lambda: w.worker is None)
    w.show_assets()
    assert w.pages.currentWidget().search.text() == ""
    w.show_records()
    assert not w.records.visible_keys() and not w.records.search.text()


def test_real_review_flow_on_synthetic_csv(qtbot, tmp_path):
    from test_flow import month

    root = tmp_path / "账本"
    app = Edition(root)
    s = app.run(app.preview([month(tmp_path / "原.csv")]))
    k = next(iter(s["entries"]))
    app.edit(k, [*s["entries"][k][:4], 8000, "甲"])
    app.run(app.preview([month(tmp_path / "退.csv", True)]))
    w = Workspace(root)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    w.review()
    p = w.pages.currentWidget()
    assert len(p.qs) == 1 and "70.00" in p.evidence.toPlainText()
    w.commit("resolve", k, "platform")
    qtbot.waitUntil(lambda: w.worker is None)
    assert not p.qs
    w.last_receipt()
    assert w.state["entries"][k][4] == 7000
    w.history_folder()
    assert w.pages.currentWidget().tabs.count() == 4


def test_all_sections_activate_in_one_window(qtbot, tmp_path):
    root = tmp_path / "家用 便携"
    app = Edition(root)
    app.add(ROW)
    w = Workspace(root)
    qtbot.addWidget(w)
    w.resize(1020, 660)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    for button in [
        w.dash_button,
        w.home_button,
        w.list_button,
        w.review_nav,
        w.assets_nav,
        w.loans_nav,
        w.config_button,
        w.history_button,
        w.cover_nav,
        w.stat_button,
    ]:
        button.click()
        assert w.routes[w.pages.currentWidget()] is button
        assert w.pages.currentWidget().isVisible()
        assert w.pages.currentWidget().geometry().width() == w.pages.width()
    stats = w.pages.currentWidget()
    w.drill({"side": "支出", "member": "甲", "start": "2026-03-01", "end": "2026-03-31"}, stats)
    assert len(w.records.visible_keys()) == 1
    assert w.records.back.isVisible()
    w.records.back.click()
    assert w.pages.currentWidget() is stats


def test_write_error_keeps_draft(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from ledger import vault
    from ledger.finance_inventory import Inventory

    root = tmp_path / "家庭账"
    app = Edition(root)
    app.create()
    app.finance({"op": "product", "id": "p", "name": "活期", "date": "2025-01-01", "amount": 500})
    w = Workspace(root)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    w.show_assets()
    page = w.pages.currentWidget()
    dialog = Inventory(page, "2025-05-03")
    dialog.show()
    dialog.table.item(0, 3).setText("199.00")

    def failed(*args, **kwargs):
        raise OSError("模拟备份位置不可写")

    monkeypatch.setattr(vault, "backup", failed)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: QMessageBox.Ok)
    dialog.save_draft()
    qtbot.waitUntil(lambda: w.worker is None)
    assert dialog.isVisible() and dialog.values() == {"p": 19900}
    dialog.dirty = False
    dialog.close()
    assert not app.state()["finance"]["drafts"]


def test_dialog_commit_once(qtbot, tmp_path):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from ledger.records import EntryDialog

    root = tmp_path / "家庭账"
    app = Edition(root)
    app.create()
    w = Workspace(root)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)

    def fill():
        d = QApplication.activeModalWidget()
        assert isinstance(d, EntryDialog)
        QTimer.singleShot(3000, d, d.reject)
        d.desc.setText("晚饭")
        d.amount.setText("22.50")
        d.member.setCurrentText("甲")
        d.category.setCurrentText("餐饮")
        assert d.save.isEnabled()
        d.save.click()
        d.save.click()

    QTimer.singleShot(30, fill)
    w.records.new_entry()
    assert len(w.state["entries"]) == 1
    assert next(iter(w.state["entries"].values()))[4] == 2250


def test_coverage_import_and_return(qtbot, tmp_path):
    from test_flow import month

    root = tmp_path / "个人版"
    app = Edition(root)
    app.run(app.preview([month(tmp_path / "一.csv")]))
    w = Workspace(root)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    w.show_coverage()
    p = w.pages.currentWidget()
    p.year.setValue(2026)
    p.table.setCurrentCell(0, 2)
    w.import_from_coverage(p, "甲 · 3 月")
    assert w.origin_button.isVisible() and "3 月" in w.step.text()
    w.origin_button.click()
    assert w.pages.currentWidget() is p and p.table.currentColumn() == 2 and p.year.value() == 2026
    assert not w.step.toolTip() and not w.step.wordWrap()


def test_coverage_context_isolated_between_visits_and_books(qtbot, tmp_path):
    from PySide6.QtWidgets import QPushButton
    from test_flow import month

    a, b = Edition(tmp_path / "A"), Edition(tmp_path / "B")
    a.run(a.preview([month(tmp_path / "一.csv")]))
    b.create()
    w = Workspace(a.root)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    w.show_coverage()
    p = w.pages.currentWidget()
    p.year.setValue(2026)
    p.table.setCurrentCell(0, 2)
    p.import_button.click()
    assert "甲" in w.step.toolTip()
    w.commit("run", bills=a.preview([month(tmp_path / "二.csv", True)]))
    qtbot.waitUntil(lambda: w.worker is None)
    assert w.pages.currentWidget() is w.receipt
    back = next(
        b for b in w.receipt.findChildren(QPushButton) if b.text() == "返回账单完整性" and b.isVisible()
    )
    back.click()
    assert w.pages.currentWidget() is p and p.table.currentColumn() == 2

    def assert_clean():
        assert w.import_origin is None and w.origin_button.isHidden()
        assert not w.step.toolTip() and not w.step.wordWrap() and "补导" not in w.step.text()

    p.import_button.click()
    w.list_button.click()
    w.home_button.click()
    assert_clean()
    w.show_coverage()
    p.import_button.click()
    assert "甲" in w.step.toolTip()
    w.open_book(b.root)
    qtbot.waitUntil(lambda: w.worker is None)
    assert w.root == b.root
    w.show_import()
    assert_clean()
