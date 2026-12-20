from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from PySide6.QtCore import QMimeData, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from ledger.base import REPORT
from ledger.model import HEAD
from ledger.ui import Window


def wechat(path, order="001"):
    book = Workbook()
    sh = book.active
    sh.append(["微信昵称：[小雨]"])
    sh.append(["共1笔记录"])
    sh.append(
        [
            "交易时间",
            "交易类型",
            "交易对方",
            "商品",
            "收/支",
            "金额（元）",
            "支付方式",
            "当前状态",
            "交易单号",
            "商户单号",
            "备注",
        ]
    )
    sh.append(
        ["2026-01-02 10:11:12", "商户消费", "小店", "午餐", "支出", 10, "零钱", "支付成功", order, "/", "/"]
    )
    book.save(path)
    return path


@pytest.fixture
def window(qtbot, tmp_path):
    w = Window(tmp_path / "新账")
    qtbot.addWidget(w)
    w.show()
    wait(qtbot, w)
    return w


def wait(qtbot, w):
    qtbot.waitUntil(lambda: w.worker is None, timeout=10000)


def assign(w, name, row=0):
    def choose():
        d = QApplication.activeModalWidget()
        d.member.setCurrentText(name)
        d.save_button.click()

    QTimer.singleShot(0, choose)
    w.table.cellWidget(row, 3).click()


def test_first_wechat_and_retry(window, qtbot, tmp_path, monkeypatch):
    w = window
    path = wechat(tmp_path / "微信.xlsx")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a: ([str(path)], ""))
    w.select_button.click()
    wait(qtbot, w)
    assert not w.run_button.isEnabled()
    assert "小雨" in w.table.item(0, 0).text()
    assign(w, "甲")
    assert w.run_button.isEnabled()
    assert not (w.root / "config.json").exists()
    w.add_files([tmp_path / "坏文件.xlsx"])
    wait(qtbot, w)
    assert not w.run_button.isEnabled()
    w.table.cellWidget(1, 4).click()
    assert w.run_button.isEnabled()
    original = path.read_bytes()
    path.unlink()
    w.run_button.click()
    wait(qtbot, w)
    assert "甲" in w.table.cellWidget(0, 3).text()
    assert not (w.root / REPORT).exists()
    path.write_bytes(original)
    w.retry_button.click()
    wait(qtbot, w)
    assert w.run_button.isEnabled()
    w.run_button.click()
    wait(qtbot, w)
    assert (w.root / REPORT).is_file(), w.status.text()
    assert w.count.text() == "1"
    assert w.todo_count.text() == "1"
    assert w.stack.currentIndex() == 0
    w.add_files([path, wechat(tmp_path / "新微信.xlsx", "002")])
    wait(qtbot, w)
    assert w.run_button.isEnabled()
    assert "历史映射" in w.table.cellWidget(1, 3).text()


def test_filename_conflict_and_clear(window, qtbot, tmp_path):
    w = window
    w.ledger.ensure_manual(["甲", "乙"])
    path = wechat(tmp_path / "微信.xlsx")
    bill = w.ledger.preview([path])[0]
    w.ledger.run([bill], {bill.digest: ("甲", "", True)})
    w.add_files([wechat(tmp_path / "乙.xlsx", "003")])
    wait(qtbot, w)
    assert not w.run_button.isEnabled()
    assert "文件名" in w.table.cellWidget(0, 3).toolTip()
    w.clear_button.click()
    assert w.table.rowCount() == 0
    assert w.stack.currentIndex() == 0


def test_empty_manual(window, qtbot, monkeypatch):
    w = window
    opened = []
    monkeypatch.setattr("ledger.ui.open_path", lambda path, parent: opened.append(Path(path)))
    w.manual_button.click()
    wait(qtbot, w)
    assert opened[0].exists()
    w.recalc_button.click()
    wait(qtbot, w)
    assert "没有有效输入" in w.status.text()
    assert "载入历史账" in w.status.text()
    assert not w.run_button.isEnabled()


def test_drop_duplicate_uses_all_filenames(window, qtbot, tmp_path):
    w = window
    w.ledger.ensure_manual(["甲", "乙"])
    bill = w.ledger.preview([wechat(tmp_path / "微信.xlsx")])[0]
    w.ledger.run([bill], {bill.digest: ("甲", "", True)})
    first = wechat(tmp_path / "新账单.xlsx", "002")
    other = tmp_path / "乙.xlsx"
    other.write_bytes(first.read_bytes())
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(p)) for p in (first, other)])
    event = QDropEvent(
        QPointF(10, 10),
        Qt.DropAction.CopyAction,
        data,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    w.dropEvent(event)
    assert not w.add_button.isEnabled()
    wait(qtbot, w)
    assert event.isAccepted()
    assert w.table.rowCount() == 2
    assert not w.run_button.isEnabled()
    assign(w, "甲")
    assert w.run_button.isEnabled()
    assert "跳过 1" in w.location.text()


def test_history_and_pending(window, qtbot, tmp_path, monkeypatch):
    w = window
    w.ledger.ensure_manual()
    opened = []
    monkeypatch.setattr("ledger.ui.open_path", lambda path, parent: opened.append(Path(path)))
    path = tmp_path / "原账本.xlsx"
    book = Workbook()
    sh = book.active
    sh.title = "汇总"
    sh.append(HEAD)
    sh.append(["早餐", "2025-01-01 10:00:00", "支出", "餐饮", 3, "甲"])
    book.save(path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    w.init_button.click()
    wait(qtbot, w)
    assert w.count.text() == "1", w.status.text()
    assert w.todo_count.text() == "0"
    assert w.init_button.isHidden()
    assert "已载入历史账 1 笔" in w.status.text()
    assert "家庭流水账.xlsx" in w.status.text()
    assert "新增 0" not in w.status.text()
    assert w.output_button.isVisible()
    w.output_button.click()
    w.report_button.click()
    assert opened == [(w.root / REPORT).parent, w.root / REPORT]
    result = load_workbook(opened[-1], read_only=True)
    assert result["汇总"].max_row == 2
    result.close()
    assert not any(w.ledger.state()["pending"].values())
    w.add_files([wechat(tmp_path / "微信.xlsx")])
    wait(qtbot, w)
    assign(w, "甲")
    w.run_button.click()
    wait(qtbot, w)
    assert w.todo_count.text() == "1", w.status.text()

    def confirm():
        dialog = QApplication.activeModalWidget()
        dialog.checks["新增支出"].click()
        dialog.submit.click()

    QTimer.singleShot(0, confirm)
    w.pending_button.click()
    wait(qtbot, w)
    assert w.todo_count.text() == "0"
    assert w.count.text() == "2"


def test_invalid_history_is_visible_and_retryable(window, qtbot, tmp_path, monkeypatch):
    path = tmp_path / "表头错误.xlsx"
    Workbook().save(path)
    messages = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(path), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text: messages.append(text))
    window.init_button.click()
    wait(qtbot, window)
    assert messages and "汇总" in messages[0] and path.name in messages[0]
    assert window.init_button.isEnabled() and window.init_button.isVisible()
    assert not (window.root / REPORT).exists()
    assert not window.output_button.isVisible()


@pytest.mark.parametrize("stale", [False, True])
def test_pending_refresh_after_cancel_or_stale_command(window, qtbot, stale):
    w = window
    before = w.revision

    def dismiss():
        dialog = QApplication.activeModalWidget()
        w.ledger.ensure_manual(["甲"])
        if stale:
            dialog.command = ("confirm", ({"新增支出": "过时版本"},))
            dialog.accept()
        else:
            dialog.reject()

    QTimer.singleShot(0, dismiss)
    w.pending_button.click()
    wait(qtbot, w)
    assert w.revision != before
    assert w.revision == w.ledger.revision()
    if stale:
        assert "操作未完成" in w.status.text()
