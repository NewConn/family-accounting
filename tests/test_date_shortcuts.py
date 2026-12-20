import pytest
from openpyxl import load_workbook
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QPushButton

from ledger.date_shortcuts import date_span
from ledger.edition import Edition
from ledger.share import ExportDialog
from ledger.workspace import Workspace


@pytest.mark.parametrize(
    "name,day,lo,hi",
    [
        ("本月", "2024-02-16", "2024-02-01", "2024-02-29"),
        ("上月", "2026-01-31", "2025-12-01", "2025-12-31"),
        ("本季度", "2026-12-21", "2026-10-01", "2026-12-31"),
        ("本年", "2026-01-02", "2026-01-01", "2026-12-31"),
        ("上年", "2025-05-11", "2024-01-01", "2024-12-31"),
        ("近 12 个月", "2026-01-15", "2025-02-01", "2026-01-31"),
    ],
)
def test_bounds(name, day, lo, hi):
    dates = date_span(name, QDate.fromString(day, "yyyy-MM-dd"))
    assert [v.toString("yyyy-MM-dd") for v in dates] == [lo, hi]


def click(page, name):
    matches = [b for b in page.findChildren(QPushButton) if b.isVisible() and b.text() == name]
    assert len(matches) == 1
    matches[0].click()


@pytest.fixture
def window(tmp_path, qtbot):
    book = Edition(tmp_path / "book")
    book.create()
    for name, period, member in (("早", "上年", "甲"), ("午", "本月", "甲"), ("晚", "本月", "乙")):
        d = date_span(period)[1].toString("yyyy-MM-dd")
        book.add([name, d + " 23:59:59", "支出", "家用", 500, member])
    w = Workspace(book.root)
    qtbot.addWidget(w)
    w.resize(1020, 660)
    w.show()
    qtbot.waitUntil(lambda: w.worker is None)
    return w


def test_records_custom_and_clear_dates(window):
    window.show_records()
    r = window.records
    r.member.setCurrentText("甲")
    r.low.setText("3")
    click(r, "本月")
    assert len(r.visible_keys()) == 1 and r.dates.buttons["本月"].isChecked()
    r.end.setDate(r.end.date().addDays(-1))
    assert not r.visible_keys() and not any(b.isChecked() for b in r.dates.buttons.values())
    click(r, "全部日期")
    assert len(r.visible_keys()) == 2 and r.low.text() == "3" and r.member.currentText() == "甲"
    click(r, "上年")
    assert len(r.visible_keys()) == 1
    r.reset_filters()
    assert r.dates.buttons["全部日期"].isChecked() and len(r.visible_keys()) == 3


def test_stats_to_records_and_export(window, qtbot, tmp_path):
    window.statistics()
    s = window.pages.currentWidget()
    s.member.setCurrentText("甲")
    click(s, "本年")
    assert len(s.visible_keys()) == 1
    s.cards[1][1].click()
    assert window.records.dates.buttons["本年"].isChecked()
    assert window.records.visible_keys() == s.visible_keys()
    window.records.go_back()
    assert s.dates.buttons["本年"].isChecked()
    click(s, "全部日期")
    assert len(s.visible_keys()) == 2 and s.member.currentText() == "甲"
    dialog = ExportDialog(window)
    dialog.show()
    dialog.mode.setCurrentIndex(dialog.mode.findData("dates"))
    click(dialog, "上年")
    assert dialog.save.isEnabled() and "1 条" in dialog.summary.toPlainText()
    assert (dialog.a.date(), dialog.b.date()) == date_span("上年")
    assert dialog.o["end"] == dialog.b.date().toString("yyyy-MM-dd")
    dialog.dest = tmp_path / "上年.xlsx"
    dialog.save_file()
    qtbot.waitUntil(lambda: window.worker is None)
    book = load_workbook(dialog.dest)
    try:
        assert book["汇总"].max_row == 2
        assert book["汇总"]["A2"].value == "早"
    finally:
        book.close()


def test_month_and_year_only(window, qtbot):
    home = window.overview_page
    for name in ("上月", "本月"):
        qtbot.waitUntil(
            lambda name=name: any(
                b.isVisible() and b.text() == name for b in home.findChildren(QPushButton)
            )
        )
        click(home, name)
        assert home.month == date_span(name)[0].toString("yyyy-MM")
    window.show_coverage()
    page = window.pages.currentWidget()
    for name in ("上年", "本年"):
        click(page, name)
        assert page.year.value() == date_span(name)[0].year()
