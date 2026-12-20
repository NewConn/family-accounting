from PySide6.QtCore import QDate, QTimer
from PySide6.QtWidgets import QApplication, QMainWindow

from ledger.database import fresh
from ledger.records import EntryDialog, Records, RefundDialog


class Host(QMainWindow):
    def __init__(self):
        super().__init__()
        self.calls = []

    def commit(self, *args, **kwargs):
        self.calls.append((args, kwargs))

    def export_dialog(self):
        self.exported = self.records.visible_keys()


def sample():
    s = fresh()
    s["entries"] = {
        "a": ["超市", "2026-03-30 18:20:45", "支出", "家用", 8000, "甲"],
        "b": ["补贴", "2026-04-01 00:00:01", "收入", "其他收入", 50000, "乙"],
    }
    s["details"] = [
        {"事件编号": "a", "平台": "微信", "订单标识": "Order234"},
        {"事件编号": "b", "平台": "手工"},
    ]
    s["conflicts"]["a"] = {"original": 10000, "refunded": 3000, "net": 7000, "current": 8000, "new": 3000}
    s["archived"]["a"] = [*s["entries"]["a"][:4], 10000, "甲"]
    return s


def test_edit_and_filter(qtbot):
    host = Host()
    qtbot.addWidget(host)
    page = host.records = Records(host)
    host.setCentralWidget(page)
    page.reload(sample())
    assert page.visible_keys() == ["b", "a"]
    page.table.selectAll()
    assert set(page.selected()) == {"a", "b"}
    page.search.setText("ORDER234")
    assert page.visible_keys() == ["a"]
    assert not page.selected()
    assert "80.00" in page.totals.text()
    page.search.clear()
    page.source.setCurrentText("手工")
    assert page.visible_keys() == ["b"]
    page.source.setCurrentIndex(0)
    page.end.setDate(QDate(2026, 3, 30))
    assert page.visible_keys() == ["a"]
    page.export.click()
    assert host.exported == ["a"]

    def save():
        d = QApplication.activeModalWidget()
        assert isinstance(d, EntryDialog)
        d.side.setCurrentText("收入")
        assert not d.save.isEnabled()
        d.category.setCurrentText("工作收入")
        d.amount.setText("50.01")
        assert not d.confirm.isChecked()
        d.confirm.setChecked(True)
        d.save.click()

    QTimer.singleShot(0, save)
    page.edit_entry("a")
    assert host.calls == [
        (("edit", "a", ["超市", "2026-03-30 18:20:45", "收入", "工作收入", 5001, "甲"]), {"confirm": True})
    ]


def test_refund_preview(qtbot):
    s = sample()
    d = RefundDialog(s, "a")
    qtbot.addWidget(d)
    assert not d.save.isEnabled()
    d.platform.click()
    assert "100.00" in d.preview.text() and "70.00" in d.preview.text()
    assert "30.00" in d.preview.text() or "10.00" in d.preview.text()
    d.custom.click()
    for bad in ("0", "-1", "1.012", "x"):
        d.amount.setText(bad)
        assert not d.save.isEnabled()
    d.amount.setText("50.01")
    assert d.save.isEnabled() and d.result_values() == ("custom", 5001)
    s["conflicts"]["a"].update(net=0, refunded=10000, new=10000)
    full = RefundDialog(s, "a")
    qtbot.addWidget(full)
    full.platform.click()
    assert "移除" in full.preview.text()
    assert full.result_values() == ("platform", None)


def test_shortcut_and_batch(qtbot, monkeypatch):
    from PySide6.QtWidgets import QComboBox, QMessageBox, QPushButton

    host = Host()
    qtbot.addWidget(host)
    host.state = sample()
    page = Records(host)
    host.setCentralWidget(page)

    def add():
        d = QApplication.activeModalWidget()
        d.desc.setText("茶")
        d.amount.setText("8.01")
        d.member.setCurrentText("乙")
        d.category.setCurrentText("餐饮")
        d.save.click()

    QTimer.singleShot(0, add)
    page.new_entry()
    assert host.calls[-1][0][1][2:] == ["支出", "餐饮", 801, "乙"]
    page.all.click()

    def change():
        d = QApplication.activeModalWidget()
        for w in d.findChildren(QComboBox):
            w.setCurrentText("餐饮" if w.findText("餐饮") >= 0 else "工作收入")
        d.findChild(QPushButton, "primary").click()

    QTimer.singleShot(0, change)
    page.batch(3)
    assert host.calls[-1][0][0] == "edit_many"
    edits = host.calls[-1][0][1]
    assert edits["a"][3] == "餐饮" and edits["b"][3] == "工作收入"
    assert host.state["entries"]["a"][3] == "家用"

    def refuse(parent, title, text, *args):
        assert "2 笔" in text and "500.00" in text and "80.00" in text and "已归档 1 笔" in text
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", refuse)
    page.delete()
    assert len(host.calls) == 2
    host.state = fresh()
    assert page.visible_keys() == []
