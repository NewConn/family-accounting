from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QDate, Qt

from ledger.insights import Coverage, Stats, share


def host():
    return SimpleNamespace(
        state={
            "entries": {
                "a": ["饭", "2026-03-18 11:00", "支出", "餐饮", 7000, "甲"],
                "b": ["书", "2026-03-07 20:00", "支出", "学习", 3000, "甲"],
                "c": ["薪", "2026-04-02 00:00", "收入", "工作", 80000, "未标明"],
                "d": ["茶", "2026-04-03 09:00", "支出", "餐饮", 500, "乙"],
            },
            "omitted": {"x": ["茶", "2026-04-03 09:00", "支出", "餐饮", 500, "甲"]},
            "config": {"成员": []},
            "sources": [],
        },
        drill=Mock(),
        show_trend=Mock(),
        export_dialog=Mock(),
        show_import=Mock(),
    )


def test_stats_intersection_and_return(qtbot):
    h = host()
    s = Stats(h)
    qtbot.addWidget(s)
    s.resize(832, 628)
    s.reload()
    s.show()
    assert s.minimumSizeHint().width() <= 832
    for i in range(s.tabs.count()):
        s.tabs.setCurrentIndex(i)
        s.tree.expandAll()
        assert not s.grab().isNull()
    s.start.setDate(QDate(2026, 3, 12))
    s.end.setDate(QDate(2026, 4, 2))
    assert set(s.visible_keys()) == {"a", "c"}
    s.member.setCurrentText("甲")
    assert set(s.visible_keys()) == {"a"}
    s.tabs.setCurrentIndex(4)
    year = s.tree.topLevelItem(0)
    year.setExpanded(True)
    march = year.child(0)
    assert march.text(2) == "−70.00"
    s.tree.itemClicked.emit(march, 2)
    h.drill.assert_called_once_with(
        {"start": "2026-03-12", "end": "2026-03-31", "member": "甲", "side": "支出"}, s
    )
    h.state["entries"]["a"][4] = 2000
    s.reload()
    year = s.tree.topLevelItem(0)
    assert year.isExpanded() and year.child(0).text(2) == "−20.00"
    s.tabs.setCurrentIndex(1)
    row = s.tree.topLevelItem(0)
    assert row.text(4) == "100.0%"
    s.tree.itemClicked.emit(row, 0)
    h.drill.assert_called_with(
        {"start": "2026-03-12", "end": "2026-04-02", "member": "甲", "side": "支出", "category": "餐饮"}, s
    )
    s.member.setCurrentText("未标明")
    assert s.visible_keys() == ["c"]
    s.tabs.setCurrentIndex(0)
    s.grain.setCurrentIndex(1)
    s.tree.itemClicked.emit(s.tree.topLevelItem(0), 1)
    h.drill.assert_called_with(
        {"start": "2026-04-02", "end": "2026-04-02", "member": "未标明", "side": "收入"}, s
    )
    assert share(0, 0) == "—"


def test_coverage_matrix(qtbot):
    h = host()

    def bill(a, b):
        return {
            "平台": "微信",
            "文件名": "账单.xlsx",
            "文件摘要": a,
            "成员": "甲",
            "账户编号": "A",
            "完整": True,
            "范围": "全部",
            "声明笔数": 0,
            "起始时间": f"2020-03-{a} 00:00:00",
            "终止时间": f"2020-03-{b} 23:59:59",
        }

    h.state["sources"] = [bill("01", "11"), bill("19", "31")]
    h.state["config"]["成员"] = [{"姓名": "乙", "账户": [{"平台": "微信", "编号": "B"}]}]
    p = Coverage(h)
    qtbot.addWidget(p)
    p.resize(832, 628)
    p.reload()
    p.show()
    assert p.minimumSizeHint().width() <= 832
    assert not p.grab().isNull()
    p.year.setValue(2020)
    p.only_gaps.setChecked(True)
    assert p.table.rowCount() == 1
    assert p.table.item(0, 2).text() == "缺 7 天"
    qtbot.mouseClick(
        p.table.viewport(), Qt.LeftButton, pos=p.table.visualItemRect(p.table.item(0, 2)).center()
    )
    assert "03-12" in p.detail.toPlainText()
    p.import_button.click()
    h.show_import.assert_called_once_with()
    h.import_from_coverage = Mock()
    p.import_button.click()
    page, hint = h.import_from_coverage.call_args.args
    assert (
        page is p and "甲 · 微信" in hint and "A" in hint and "2020 年 3 月" in hint and "缺 7 天" in hint
    )
    h.state["sources"].append(bill("01", "31"))
    p.reload()
    assert p.table.item(0, 2).text() == "重叠已覆盖"
    p.member.setCurrentText("乙")
    assert p.table.rowCount() == 0
    p.start.setDate(QDate(2020, 1, 1))
    p.custom.setChecked(True)
    assert p.table.item(0, 2).text() == "未导入"


def test_selection_scroll_and_totals(qtbot):
    h = host()
    s = Stats(h)
    qtbot.addWidget(s)
    s.resize(832, 500)
    s.reload()
    s.show()
    s.reset()
    assert s.cards[1][1].text() == "−105.00"
    assert s.cards[0][1].text() == "+800.00"
    s.tabs.setCurrentIndex(1)
    assert s.tree.topLevelItem(0).text(4) == "71.4%"
    s.tabs.setCurrentIndex(4)
    s.tree.expandAll()
    s.tree.setCurrentItem(s.periods["2026-03"])
    s.grab()
    s.tree.verticalScrollBar().setValue(2)
    s.reload()
    s.grab()
    assert s.tree.verticalScrollBar().value() == 2
    assert s.tree.currentItem().text(0) == "2026-03"
    s.end.setDate(QDate(2024, 1, 1))
    assert not s.visible_keys()
    assert s.cards[0][1].text() == "0.00"


def test_all_dates_recompute_on_return(qtbot):
    h = host()
    s = Stats(h)
    qtbot.addWidget(s)
    s.reload()
    s.reset()
    s.member.setCurrentText("甲")
    h.state["entries"]["a"][1] = "2026-05-01 08:00"
    h.state["entries"]["e"] = ["补记", "2025-01-02 08:00", "支出", "餐饮", 900, "甲"]
    s.reload()
    assert s.filters == {"start": "2025-01-02", "end": "2026-05-01", "member": "甲"}
    assert set(s.visible_keys()) == {"a", "b", "e"}
    assert s.cards[1][1].text() == "−109.00"
    s.start.setDate(QDate(2026, 1, 1))
    h.state["entries"]["a"][1] = "2026-05-02 08:00"
    s.reload()
    assert s.filters == {"start": "2026-01-01", "end": "2026-05-01", "member": "甲"}
    assert s.visible_keys() == ["b"]
