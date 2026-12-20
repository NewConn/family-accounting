from PySide6.QtWidgets import QWidget

from ledger import finance as f
from ledger import finance_ui as ui


class Host(QWidget):
    def __init__(self):
        super().__init__()
        self.state = {"finance": {}, "book_id": "book"}

    def commit(self, method, command):
        assert method == "finance"
        f.apply(self.state, command)

    def export_dialog(self):
        pass

    def show_loans(self):
        pass


def test_pages_and_draft(qtbot):
    h = Host()
    qtbot.addWidget(h)
    d = "2025-01-01"
    for i in range(2):
        h.commit(
            "finance",
            {
                "op": "product",
                "name": "产品" + str(i),
                "id": str(i),
                "date": d,
                "amount": i * 500,
                "member": "家庭" + str(i),
            },
        )
    h.commit("finance", {"op": "loan", "name": "小李", "id": "x", "date": d, "amount": 1000})
    assets = ui.Assets(h)
    loans = ui.Loans(h)
    for page in [assets, loans]:
        qtbot.addWidget(page)
        page.reload()
        page.show()
        assert page.minimumSizeHint().width() < 820
    assert assets.export_options()["count"] == 3
    assets.search.setText("产品1")
    assert assets.export_options()["count"] == 1
    assert loans.export_options()["count"] == 1
    loans.search.setText("其他")
    assert loans.export_options()["count"] == 0
    dialog = ui.Inventory(assets, d)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.table.item(1, 3).setText("0")
    assert dialog.values() == {"1": 0}
    dialog.save_draft()
    assert h.state["finance"]["drafts"][d]["values"] == {"1": 0}
    h.commit("finance", {"op": "snapshot", "date": d, "values": {"1": 0}, "carry": True})
    assets.reload()
    assets.show_history()
    assert assets.export_options()["count"] == 1
    assets.show_trend()
    assert assets.export_options()["kind"] == "snapshots"


def test_editors_and_charts(qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    from ledger import finance_forms as forms

    def unexpected(*args):
        raise AssertionError(args[-1])

    monkeypatch.setattr(forms, "verify", lambda *args: True)
    monkeypatch.setattr("ledger.finance_inventory.verify", lambda *args: True)
    monkeypatch.setattr(QMessageBox, "warning", unexpected)
    h = Host()
    qtbot.addWidget(h)
    assets = ui.Assets(h)
    loans = ui.Loans(h)
    for page in [assets, loans]:
        qtbot.addWidget(page)
        page.reload()
        page.show()
    editor = forms.product(assets)
    editor.show()
    editor.fields["name"][1].setText("工资卡")
    editor.fields["amount"][1].setText("100")
    editor.fields["date"][1].setDate(forms.QDate(2025, 1, 1))
    editor.submit()
    product = next(iter(h.state["finance"]["products"].values()))
    editor = forms.balance(assets, product)
    editor.show()
    editor.fields["amount"][1].setText("120")
    editor.fields["date"][1].setDate(forms.QDate(2025, 2, 1))
    editor.submit()
    assert f.totals(h.state)["net"] == 12000
    assets.reload()
    for idx in range(3):
        assets.group.setCurrentIndex(idx)
        assert len(assets.items) == 1
        assets.tree.setCurrentItem(assets.items[product["id"]][0])
        assert assets.detail.isVisible()
        assets.grab()
    editor = forms.loan(loans, "应收")
    editor.show()
    editor.fields["name"][1].setText("小陈")
    editor.fields["amount"][1].setText("100")
    editor.submit()
    r = f.loans(h.state)[0]
    editor = forms.repayment(loans, r)
    editor.show()
    editor.fields["amount"][1].setText("45.01")
    editor.submit()
    assert f.totals(h.state)["receivable"] == 5499
    loans.reload()
    loans.tree.setCurrentItem(loans.items[r["id"]][0])
    loans.grab()
    for d in ["2025-01-02", "2025-02-05"]:
        dialog = ui.Inventory(assets, d)
        dialog.show()
        dialog.table.selectAll()
        dialog.confirm()
        dialog.complete()
    assets.reload()
    assets.show_trend()
    assets.grab()
    for row, _ in assets.items.values():
        row.setCheckState(0, Qt.CheckState.Checked)
    assets.comparison()
    assert len(assets.export_options()["sheets"]) == 3


def test_export_only_active_side(qtbot, tmp_path):
    from openpyxl import load_workbook

    from ledger import finance_excel as excel

    h = Host()
    qtbot.addWidget(h)
    for side, n in [("资产", 100), ("负债", 200)]:
        h.commit(
            "finance",
            {"op": "product", "date": "2025-01-01", "name": "共同" + side, "side": side, "amount": n},
        )
    page = ui.Assets(h)
    qtbot.addWidget(page)
    page.reload()
    for idx, query, count in [(0, "共同", 1), (1, "共同", 1), (1, "共同资产", 0)]:
        page.tabs.setCurrentIndex(idx)
        page.search.setText(query)
        opts = page.export_options()
        assert opts["count"] == len(page.items) == count
        path = tmp_path / "筛选.xlsx"
        excel.write(path, h.state, opts)
        wb = load_workbook(path)
        assert wb.worksheets[1 - idx].max_row == 1
        assert wb.worksheets[idx].max_row == count + 1


def test_inventory_safe_template(qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from ledger import finance_excel as excel

    h = Host()
    h.root = tmp_path
    qtbot.addWidget(h)
    h.commit("finance", {"op": "product", "name": "现金", "date": "2025-01-01", "amount": 100})
    page = ui.Assets(h)
    qtbot.addWidget(page)
    dialog = ui.Inventory(page, "2025-01-02")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(path), ""))
    for rel in ("data/ledger.db", "data/原始账单/原件.xlsx"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"old")
        dialog.template()
        assert path.read_bytes() == b"old"
    assert len(warnings) == 2
    path = tmp_path / "盘点.xlsx"
    dialog.template()
    old = path.read_bytes()

    def fail(target, *args):
        target.write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(excel, "template", fail)
    dialog.template()
    assert path.read_bytes() == old and len(warnings) == 3
